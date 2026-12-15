"""Database engine, session management, and idempotent seed loader."""

from collections.abc import Generator
from datetime import timedelta
import json
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker

from backend.config import Settings, get_settings
from backend.models import (
    PRIORITY_WEIGHTS,
    Base,
    EventType,
    QueueToken,
    ServiceCounter,
    ServiceEventLog,
    TokenStatus,
    utc_now,
)

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None
_configured_db_path: Path | None = None


def _attach_sqlite_pragmas(engine: Engine) -> None:
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()


def configure_engine(db_path: Path | None = None) -> Engine:
    """Create or reconfigure the SQLAlchemy engine for the given SQLite path."""
    global _engine, _session_factory, _configured_db_path
    settings = get_settings()
    resolved_path = Path(db_path) if db_path is not None else settings.db_path
    resolved_path.parent.mkdir(parents=True, exist_ok=True)

    if _engine is not None and _configured_db_path == resolved_path:
        return _engine

    if _engine is not None:
        _engine.dispose()

    db_url = f"sqlite:///{resolved_path.as_posix()}"
    _engine = create_engine(
        db_url,
        connect_args={"check_same_thread": False},
        future=True,
    )
    _attach_sqlite_pragmas(_engine)
    _session_factory = sessionmaker(
        bind=_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    _configured_db_path = resolved_path
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    """Return the active sessionmaker, initializing defaults if needed."""
    if _session_factory is None:
        configure_engine()
    assert _session_factory is not None
    return _session_factory


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a scoped SQLAlchemy session."""
    factory = get_session_factory()
    db = factory()
    try:
        yield db
    finally:
        db.close()


def init_db(
    db_path: Path | None = None,
    auto_seed: bool | None = None,
    seed_sample_tokens: bool | None = None,
) -> None:
    """Create database tables and optionally seed initial counters and samples."""
    settings: Settings = get_settings()
    engine = configure_engine(db_path or settings.db_path)
    Base.metadata.create_all(bind=engine)

    should_seed = settings.auto_seed if auto_seed is None else auto_seed
    include_samples = (
        settings.seed_sample_tokens if seed_sample_tokens is None else seed_sample_tokens
    )
    if should_seed and settings.seed_path.exists():
        factory = get_session_factory()
        with factory() as session:
            _seed_from_file(session, settings.seed_path, include_samples=include_samples)


def _seed_from_file(
    session: Session, seed_path: Path, include_samples: bool = True
) -> None:
    """Idempotently populate counters and optional synthetic sample history."""
    existing_counter = session.scalar(select(ServiceCounter.id).limit(1))
    if existing_counter is not None:
        return

    payload = json.loads(seed_path.read_text(encoding="utf-8"))
    now = utc_now()
    counters_by_code: dict[str, ServiceCounter] = {}

    for item in payload.get("counters", []):
        counter = ServiceCounter(
            code=item["code"].upper(),
            name=item["name"],
            description=item.get("description", ""),
            location=item.get("location", ""),
            status=item.get("status", "OPEN").upper(),
            default_service_minutes=float(item.get("default_service_minutes", 5.0)),
            token_prefix=item["token_prefix"].upper(),
            next_sequence=1,
            active_staff_name=item.get("active_staff_name"),
            created_at=now - timedelta(hours=3),
        )
        session.add(counter)
        counters_by_code[counter.code] = counter

    session.flush()

    if not include_samples:
        session.commit()
        return

    # Seed realistic completed samples in the past 90 minutes for analytics & moving average
    completed_samples = payload.get("completed_samples", [])
    for idx, sample in enumerate(completed_samples):
        counter = counters_by_code.get(sample["counter_code"].upper())
        if counter is None:
            continue
        token_num = f"{counter.token_prefix}-{counter.next_sequence:03d}"
        counter.next_sequence += 1

        duration_min = float(sample.get("service_duration_minutes", 5.0))
        wait_min = float(sample.get("wait_minutes", 3.0))
        completed_at = now - timedelta(minutes=max(5, 70 - idx * 9))
        called_at = completed_at - timedelta(minutes=duration_min)
        created_at = called_at - timedelta(minutes=wait_min)
        tier = sample.get("priority_tier", "NORMAL").upper()

        token = QueueToken(
            token_number=token_num,
            counter_id=counter.id,
            citizen_name=sample["citizen_name"],
            citizen_contact=sample.get("citizen_contact"),
            reason=sample.get("reason"),
            priority_tier=tier,
            priority_rank=PRIORITY_WEIGHTS[tier],
            status=TokenStatus.COMPLETED.value,
            created_at=created_at,
            called_at=called_at,
            completed_at=completed_at,
            service_duration_seconds=round(duration_min * 60.0, 2),
        )
        session.add(token)
        session.flush()

        session.add_all(
            [
                ServiceEventLog(
                    token_id=token.id,
                    counter_id=counter.id,
                    event_type=EventType.BOOKED.value,
                    actor="citizen",
                    detail=f"Booked with priority {tier}",
                    created_at=created_at,
                ),
                ServiceEventLog(
                    token_id=token.id,
                    counter_id=counter.id,
                    event_type=EventType.CALLED.value,
                    actor="staff",
                    detail=f"Called to {counter.name}",
                    created_at=called_at,
                ),
                ServiceEventLog(
                    token_id=token.id,
                    counter_id=counter.id,
                    event_type=EventType.COMPLETED.value,
                    actor="staff",
                    detail=f"Completed in {duration_min:.1f} min",
                    created_at=completed_at,
                ),
            ]
        )

    # Seed active queue samples (CALLED / WAITING)
    active_samples = payload.get("active_queue_samples", [])
    for idx, sample in enumerate(active_samples):
        counter = counters_by_code.get(sample["counter_code"].upper())
        if counter is None:
            continue
        token_num = f"{counter.token_prefix}-{counter.next_sequence:03d}"
        counter.next_sequence += 1

        tier = sample.get("priority_tier", "NORMAL").upper()
        status = sample.get("status", TokenStatus.WAITING.value).upper()
        created_at = now - timedelta(minutes=max(1, 12 - idx * 2))
        called_at = now - timedelta(minutes=2) if status == TokenStatus.CALLED.value else None

        token = QueueToken(
            token_number=token_num,
            counter_id=counter.id,
            citizen_name=sample["citizen_name"],
            citizen_contact=sample.get("citizen_contact"),
            reason=sample.get("reason"),
            priority_tier=tier,
            priority_rank=PRIORITY_WEIGHTS[tier],
            status=status,
            created_at=created_at,
            called_at=called_at,
        )
        session.add(token)
        session.flush()

        session.add(
            ServiceEventLog(
                token_id=token.id,
                counter_id=counter.id,
                event_type=EventType.BOOKED.value,
                actor="citizen",
                detail=f"Booked with priority {tier}",
                created_at=created_at,
            )
        )
        if status == TokenStatus.CALLED.value and called_at is not None:
            session.add(
                ServiceEventLog(
                    token_id=token.id,
                    counter_id=counter.id,
                    event_type=EventType.CALLED.value,
                    actor="staff",
                    detail=f"Called to {counter.name}",
                    created_at=called_at,
                )
            )

    session.commit()
