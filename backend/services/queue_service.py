"""Core queue management, priority ordering, and strict token state machine."""

from datetime import datetime
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from backend.config import get_settings
from backend.models import (
    PRIORITY_WEIGHTS,
    CounterStatus,
    EventType,
    PriorityTier,
    QueueToken,
    ServiceCounter,
    ServiceEventLog,
    TokenStatus,
    utc_now,
)
from backend.schemas import (
    CounterBoardEntry,
    CounterCreateRequest,
    CounterSummaryResponse,
    CounterUpdateRequest,
    EtaStatsResponse,
    QueueBoardResponse,
    ServiceEventResponse,
    TokenActionRequest,
    TokenBookRequest,
    TokenResponse,
)
from backend.services.eta_service import compute_counter_eta_stats, estimate_wait_minutes


class DomainError(Exception):
    """Base domain error mapped to HTTP status codes by the API layer."""

    status_code: int = 400

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        if status_code is not None:
            self.status_code = status_code


class NotFoundError(DomainError):
    status_code = 404


class ValidationError(DomainError):
    status_code = 400


class ConflictError(DomainError):
    status_code = 409


def _strip_tz(dt: datetime) -> datetime:
    return dt.replace(tzinfo=None) if dt.tzinfo is not None else dt


def get_counter_by_code(session: Session, counter_code: str) -> ServiceCounter:
    """Fetch a service counter by its uppercase code or raise NotFoundError."""
    normalized = counter_code.strip().upper()
    counter = session.scalar(
        select(ServiceCounter).where(ServiceCounter.code == normalized)
    )
    if counter is None:
        raise NotFoundError(f"Service counter '{normalized}' not found")
    return counter


def get_token_by_ref(session: Session, token_ref: str) -> QueueToken:
    """Resolve a token by token_number (e.g. CL-001) or numeric ID."""
    cleaned = token_ref.strip()
    stmt = (
        select(QueueToken)
        .options(
            selectinload(QueueToken.counter),
            selectinload(QueueToken.events),
        )
        .execution_options(populate_existing=True)
    )
    if cleaned.isdigit():
        token = session.scalar(stmt.where(QueueToken.id == int(cleaned)))
    else:
        token = session.scalar(
            stmt.where(QueueToken.token_number == cleaned.upper())
        )
    if token is None:
        raise NotFoundError(f"Queue token '{token_ref}' not found")
    return token


def get_ordered_waiting_tokens(
    session: Session, counter_id: int
) -> list[QueueToken]:
    """Return all WAITING tokens for a counter ordered by priority tier DESC, then FIFO."""
    stmt = (
        select(QueueToken)
        .options(selectinload(QueueToken.counter), selectinload(QueueToken.events))
        .where(
            QueueToken.counter_id == counter_id,
            QueueToken.status == TokenStatus.WAITING.value,
        )
        .order_by(
            QueueToken.priority_rank.desc(),
            QueueToken.created_at.asc(),
            QueueToken.id.asc(),
        )
    )
    return list(session.scalars(stmt).all())


def _build_token_response(
    token: QueueToken,
    counter: ServiceCounter,
    eta_stats: EtaStatsResponse,
    waiting_ids_ordered: list[int] | None = None,
    idempotent: bool = False,
    include_events: bool = False,
) -> TokenResponse:
    queue_position: int | None = None
    tokens_ahead: int | None = None
    estimated_wait_minutes: float | None = None

    if token.status == TokenStatus.WAITING.value and waiting_ids_ordered is not None:
        try:
            idx = waiting_ids_ordered.index(token.id)
            queue_position = idx + 1
            tokens_ahead = idx
            estimated_wait_minutes = estimate_wait_minutes(queue_position, eta_stats)
        except ValueError:
            pass

    events: list[ServiceEventResponse] = []
    if include_events:
        events = [
            ServiceEventResponse.model_validate(evt)
            for evt in sorted(token.events, key=lambda e: e.id)
        ]

    return TokenResponse(
        id=token.id,
        token_number=token.token_number,
        counter_id=counter.id,
        counter_code=counter.code,
        counter_name=counter.name,
        citizen_name=token.citizen_name,
        citizen_contact=token.citizen_contact,
        reason=token.reason,
        priority_tier=PriorityTier(token.priority_tier),
        priority_rank=token.priority_rank,
        status=TokenStatus(token.status),
        queue_position=queue_position,
        tokens_ahead=tokens_ahead,
        estimated_wait_minutes=estimated_wait_minutes,
        avg_service_minutes=eta_stats.avg_service_minutes,
        estimation_source=eta_stats.estimation_source,
        created_at=token.created_at,
        called_at=token.called_at,
        completed_at=token.completed_at,
        cancelled_at=token.cancelled_at,
        service_duration_seconds=token.service_duration_seconds,
        notes=token.notes,
        idempotent=idempotent,
        events=events,
    )


def build_counter_summary(
    session: Session, counter: ServiceCounter
) -> CounterSummaryResponse:
    """Build counter status, active serving token, counts, and moving-average ETA."""
    eta_stats = compute_counter_eta_stats(session, counter)
    waiting_tokens = get_ordered_waiting_tokens(session, counter.id)
    waiting_ids = [t.id for t in waiting_tokens]

    status_counts_rows = session.execute(
        select(QueueToken.status, func.count(QueueToken.id))
        .where(QueueToken.counter_id == counter.id)
        .group_by(QueueToken.status)
    ).all()
    counts = {row[0]: int(row[1]) for row in status_counts_rows}

    called_token = session.scalar(
        select(QueueToken)
        .options(selectinload(QueueToken.events))
        .where(
            QueueToken.counter_id == counter.id,
            QueueToken.status == TokenStatus.CALLED.value,
        )
        .order_by(QueueToken.called_at.desc(), QueueToken.id.desc())
        .limit(1)
    )

    currently_serving = (
        _build_token_response(
            called_token,
            counter,
            eta_stats,
            waiting_ids_ordered=waiting_ids,
            include_events=False,
        )
        if called_token is not None
        else None
    )

    priority_waiting = sum(1 for t in waiting_tokens if t.priority_rank > 0)

    return CounterSummaryResponse(
        id=counter.id,
        code=counter.code,
        name=counter.name,
        description=counter.description,
        location=counter.location,
        status=CounterStatus(counter.status),
        default_service_minutes=counter.default_service_minutes,
        token_prefix=counter.token_prefix,
        active_staff_name=counter.active_staff_name,
        waiting_count=len(waiting_tokens),
        priority_waiting_count=priority_waiting,
        completed_count=counts.get(TokenStatus.COMPLETED.value, 0),
        no_show_count=counts.get(TokenStatus.NO_SHOW.value, 0),
        cancelled_count=counts.get(TokenStatus.CANCELLED.value, 0),
        currently_serving=currently_serving,
        eta=eta_stats,
    )


def list_counters(session: Session) -> list[CounterSummaryResponse]:
    """Return all service counters with live queue metrics."""
    counters = list(
        session.scalars(select(ServiceCounter).order_by(ServiceCounter.id.asc())).all()
    )
    return [build_counter_summary(session, counter) for counter in counters]


def create_counter(
    session: Session, payload: CounterCreateRequest
) -> CounterSummaryResponse:
    """Create a new service counter with unique code and prefix."""
    existing = session.scalar(
        select(ServiceCounter).where(ServiceCounter.code == payload.code)
    )
    if existing is not None:
        raise ValidationError(f"Service counter '{payload.code}' already exists")

    counter = ServiceCounter(
        code=payload.code,
        name=payload.name,
        description=payload.description,
        location=payload.location,
        status=CounterStatus.OPEN.value,
        default_service_minutes=payload.default_service_minutes,
        token_prefix=payload.token_prefix,
        next_sequence=1,
        active_staff_name=payload.active_staff_name,
    )
    session.add(counter)
    session.commit()
    session.refresh(counter)
    return build_counter_summary(session, counter)


def update_counter(
    session: Session, counter_code: str, payload: CounterUpdateRequest
) -> CounterSummaryResponse:
    """Update counter operational status, active staff, or fallback service time."""
    counter = get_counter_by_code(session, counter_code)
    if payload.status is not None:
        counter.status = payload.status.value
    if payload.active_staff_name is not None:
        cleaned = payload.active_staff_name.strip()
        counter.active_staff_name = cleaned or None
    if payload.default_service_minutes is not None:
        counter.default_service_minutes = payload.default_service_minutes

    session.commit()
    session.refresh(counter)
    return build_counter_summary(session, counter)


def book_token(session: Session, payload: TokenBookRequest) -> TokenResponse:
    """Book a new token into a counter's priority queue."""
    counter = get_counter_by_code(session, payload.counter_code)
    if counter.status != CounterStatus.OPEN.value:
        raise ValidationError(
            f"Counter '{counter.code}' is currently {counter.status} and not accepting new bookings"
        )

    token_number = f"{counter.token_prefix}-{counter.next_sequence:03d}"
    counter.next_sequence += 1

    tier = payload.priority_tier.value
    now = utc_now()
    token = QueueToken(
        token_number=token_number,
        counter_id=counter.id,
        citizen_name=payload.citizen_name,
        citizen_contact=payload.citizen_contact,
        reason=payload.reason,
        priority_tier=tier,
        priority_rank=PRIORITY_WEIGHTS[tier],
        status=TokenStatus.WAITING.value,
        created_at=now,
    )
    session.add(token)
    session.flush()

    session.add(
        ServiceEventLog(
            token_id=token.id,
            counter_id=counter.id,
            event_type=EventType.BOOKED.value,
            actor="citizen",
            detail=f"Token booked in {tier} tier",
            created_at=now,
        )
    )
    session.commit()

    # Reload with relationships and compute live position & ETA
    reloaded = get_token_by_ref(session, token.token_number)
    return build_token_detail_response(session, reloaded)


def build_token_detail_response(
    session: Session,
    token: QueueToken,
    idempotent: bool = False,
) -> TokenResponse:
    """Return full token state including live queue position, ETA, and audit events."""
    counter = token.counter
    eta_stats = compute_counter_eta_stats(session, counter)
    waiting_ids: list[int] | None = None
    if token.status == TokenStatus.WAITING.value:
        waiting_ids = [t.id for t in get_ordered_waiting_tokens(session, counter.id)]
    return _build_token_response(
        token=token,
        counter=counter,
        eta_stats=eta_stats,
        waiting_ids_ordered=waiting_ids,
        idempotent=idempotent,
        include_events=True,
    )


def get_token_status(session: Session, token_ref: str) -> TokenResponse:
    """Look up a token's live queue position, ETA, and event timeline."""
    token = get_token_by_ref(session, token_ref)
    return build_token_detail_response(session, token)


def list_tokens(
    session: Session,
    counter_code: str | None = None,
    status: TokenStatus | None = None,
    priority_tier: PriorityTier | None = None,
    limit: int = 100,
) -> list[TokenResponse]:
    """List tokens with optional filters, computing live positions for WAITING tokens."""
    stmt = select(QueueToken).options(
        selectinload(QueueToken.counter),
        selectinload(QueueToken.events),
    )

    if counter_code:
        counter = get_counter_by_code(session, counter_code)
        stmt = stmt.where(QueueToken.counter_id == counter.id)
    if status is not None:
        stmt = stmt.where(QueueToken.status == status.value)
    if priority_tier is not None:
        stmt = stmt.where(QueueToken.priority_tier == priority_tier.value)

    stmt = stmt.order_by(
        QueueToken.priority_rank.desc(),
        QueueToken.created_at.asc(),
        QueueToken.id.asc(),
    ).limit(max(1, min(limit, 500)))

    tokens = list(session.scalars(stmt).all())
    eta_cache: dict[int, EtaStatsResponse] = {}
    waiting_cache: dict[int, list[int]] = {}

    results: list[TokenResponse] = []
    for token in tokens:
        cid = token.counter_id
        if cid not in eta_cache:
            eta_cache[cid] = compute_counter_eta_stats(session, token.counter)
        if token.status == TokenStatus.WAITING.value and cid not in waiting_cache:
            waiting_cache[cid] = [
                t.id for t in get_ordered_waiting_tokens(session, cid)
            ]
        results.append(
            _build_token_response(
                token=token,
                counter=token.counter,
                eta_stats=eta_cache[cid],
                waiting_ids_ordered=waiting_cache.get(cid),
                include_events=False,
            )
        )
    return results


def call_next_token(
    session: Session, counter_code: str, action: TokenActionRequest | None = None
) -> TokenResponse:
    """Call the highest-priority (and earliest FIFO within tier) WAITING token."""
    counter = get_counter_by_code(session, counter_code)
    if counter.status != CounterStatus.OPEN.value:
        raise ValidationError(
            f"Counter '{counter.code}' is {counter.status}; reopen counter before calling next token"
        )

    active_called = session.scalar(
        select(QueueToken).where(
            QueueToken.counter_id == counter.id,
            QueueToken.status == TokenStatus.CALLED.value,
        )
    )
    if active_called is not None:
        raise ConflictError(
            f"Counter '{counter.code}' is currently serving token '{active_called.token_number}'. "
            "Complete, cancel, or mark no-show before calling the next token."
        )

    waiting = get_ordered_waiting_tokens(session, counter.id)
    if not waiting:
        raise NotFoundError(f"No waiting tokens in queue for counter '{counter.code}'")

    next_token = waiting[0]
    now = utc_now()
    next_token.status = TokenStatus.CALLED.value
    next_token.called_at = now
    if action and action.notes:
        next_token.notes = action.notes

    actor = action.actor if action else "staff"
    session.add(
        ServiceEventLog(
            token_id=next_token.id,
            counter_id=counter.id,
            event_type=EventType.CALLED.value,
            actor=actor,
            detail=f"Called to {counter.name}",
            created_at=now,
        )
    )
    session.commit()
    reloaded = get_token_by_ref(session, next_token.token_number)
    return build_token_detail_response(session, reloaded)


def complete_token(
    session: Session, token_ref: str, action: TokenActionRequest | None = None
) -> TokenResponse:
    """Mark a CALLED token as COMPLETED (idempotent if already COMPLETED)."""
    token = get_token_by_ref(session, token_ref)

    if token.status == TokenStatus.COMPLETED.value:
        return build_token_detail_response(session, token, idempotent=True)

    if token.status != TokenStatus.CALLED.value:
        raise ConflictError(
            f"Invalid state transition: cannot COMPLETE token '{token.token_number}' "
            f"from status '{token.status}' (must be CALLED)"
        )

    now = utc_now()
    if action and action.actual_duration_minutes is not None:
        duration_seconds = round(float(action.actual_duration_minutes) * 60.0, 2)
    elif token.called_at is not None:
        elapsed = (now - _strip_tz(token.called_at)).total_seconds()
        duration_seconds = round(max(1.0, elapsed), 2)
    else:
        duration_seconds = round(token.counter.default_service_minutes * 60.0, 2)

    token.status = TokenStatus.COMPLETED.value
    token.completed_at = now
    token.service_duration_seconds = duration_seconds
    if action and action.notes:
        token.notes = action.notes

    actor = action.actor if action else "staff"
    session.add(
        ServiceEventLog(
            token_id=token.id,
            counter_id=token.counter_id,
            event_type=EventType.COMPLETED.value,
            actor=actor,
            detail=f"Service completed in {duration_seconds / 60.0:.2f} min",
            created_at=now,
        )
    )
    session.commit()
    reloaded = get_token_by_ref(session, token.token_number)
    return build_token_detail_response(session, reloaded)


def mark_no_show(
    session: Session, token_ref: str, action: TokenActionRequest | None = None
) -> TokenResponse:
    """Mark a CALLED token as NO_SHOW (idempotent if already NO_SHOW)."""
    token = get_token_by_ref(session, token_ref)

    if token.status == TokenStatus.NO_SHOW.value:
        return build_token_detail_response(session, token, idempotent=True)

    if token.status != TokenStatus.CALLED.value:
        raise ConflictError(
            f"Invalid state transition: cannot mark token '{token.token_number}' "
            f"as NO_SHOW from status '{token.status}' (must be CALLED)"
        )

    now = utc_now()
    token.status = TokenStatus.NO_SHOW.value
    if action and action.notes:
        token.notes = action.notes

    actor = action.actor if action else "staff"
    session.add(
        ServiceEventLog(
            token_id=token.id,
            counter_id=token.counter_id,
            event_type=EventType.NO_SHOW.value,
            actor=actor,
            detail="Citizen did not respond when called",
            created_at=now,
        )
    )
    session.commit()
    reloaded = get_token_by_ref(session, token.token_number)
    return build_token_detail_response(session, reloaded)


def cancel_token(
    session: Session, token_ref: str, action: TokenActionRequest | None = None
) -> TokenResponse:
    """Cancel a WAITING or CALLED token (idempotent if already CANCELLED)."""
    token = get_token_by_ref(session, token_ref)

    if token.status == TokenStatus.CANCELLED.value:
        return build_token_detail_response(session, token, idempotent=True)

    if token.status in {TokenStatus.COMPLETED.value, TokenStatus.NO_SHOW.value}:
        raise ConflictError(
            f"Invalid state transition: cannot CANCEL token '{token.token_number}' "
            f"from terminal status '{token.status}'"
        )

    now = utc_now()
    previous_status = token.status
    token.status = TokenStatus.CANCELLED.value
    token.cancelled_at = now
    if action and action.notes:
        token.notes = action.notes

    actor = action.actor if action else "citizen"
    session.add(
        ServiceEventLog(
            token_id=token.id,
            counter_id=token.counter_id,
            event_type=EventType.CANCELLED.value,
            actor=actor,
            detail=f"Token cancelled from {previous_status}",
            created_at=now,
        )
    )
    session.commit()
    reloaded = get_token_by_ref(session, token.token_number)
    return build_token_detail_response(session, reloaded)


def get_queue_board(session: Session) -> QueueBoardResponse:
    """Assemble the complete live Queue Board payload across all counters."""
    settings = get_settings()
    counters = list(
        session.scalars(select(ServiceCounter).order_by(ServiceCounter.id.asc())).all()
    )

    board_entries: list[CounterBoardEntry] = []
    total_waiting = 0
    total_in_service = 0
    total_completed = 0

    for counter in counters:
        summary = build_counter_summary(session, counter)
        waiting_tokens = get_ordered_waiting_tokens(session, counter.id)
        waiting_ids = [t.id for t in waiting_tokens]

        waiting_responses = [
            _build_token_response(
                token=t,
                counter=counter,
                eta_stats=summary.eta,
                waiting_ids_ordered=waiting_ids,
                include_events=False,
            )
            for t in waiting_tokens
        ]

        recent_completed_tokens = list(
            session.scalars(
                select(QueueToken)
                .where(
                    QueueToken.counter_id == counter.id,
                    QueueToken.status == TokenStatus.COMPLETED.value,
                )
                .order_by(QueueToken.completed_at.desc(), QueueToken.id.desc())
                .limit(5)
            ).all()
        )
        recent_completed = [
            _build_token_response(
                token=t,
                counter=counter,
                eta_stats=summary.eta,
                waiting_ids_ordered=None,
                include_events=False,
            )
            for t in recent_completed_tokens
        ]

        total_waiting += summary.waiting_count
        total_in_service += 1 if summary.currently_serving is not None else 0
        total_completed += summary.completed_count

        board_entries.append(
            CounterBoardEntry(
                counter=summary,
                waiting_queue=waiting_responses,
                recent_completed=recent_completed,
            )
        )

    return QueueBoardResponse(
        generated_at=utc_now(),
        refresh_interval_seconds=settings.board_refresh_seconds,
        total_waiting=total_waiting,
        total_in_service=total_in_service,
        total_completed=total_completed,
        counters=board_entries,
    )
