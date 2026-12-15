"""SQLAlchemy ORM models and domain constants for QueueLess."""

from datetime import datetime, timezone
from enum import Enum

from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utc_now() -> datetime:
    """Return current UTC timestamp as naive datetime for consistent SQLite storage."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class CounterStatus(str, Enum):
    OPEN = "OPEN"
    PAUSED = "PAUSED"
    CLOSED = "CLOSED"


class PriorityTier(str, Enum):
    NORMAL = "NORMAL"
    SENIOR = "SENIOR"
    PWD = "PWD"
    EMERGENCY = "EMERGENCY"


PRIORITY_WEIGHTS: dict[str, int] = {
    PriorityTier.NORMAL.value: 0,
    PriorityTier.SENIOR.value: 1,
    PriorityTier.PWD.value: 2,
    PriorityTier.EMERGENCY.value: 3,
}


class TokenStatus(str, Enum):
    WAITING = "WAITING"
    CALLED = "CALLED"
    COMPLETED = "COMPLETED"
    NO_SHOW = "NO_SHOW"
    CANCELLED = "CANCELLED"


class EventType(str, Enum):
    BOOKED = "BOOKED"
    CALLED = "CALLED"
    COMPLETED = "COMPLETED"
    NO_SHOW = "NO_SHOW"
    CANCELLED = "CANCELLED"


class Base(DeclarativeBase):
    """Base declarative class for all QueueLess ORM models."""


class ServiceCounter(Base):
    """Represents a physical or virtual service counter (e.g., Clinic, Admin, Fees)."""

    __tablename__ = "service_counters"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(20), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    location: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=CounterStatus.OPEN.value
    )
    default_service_minutes: Mapped[float] = mapped_column(
        Float, nullable=False, default=5.0
    )
    token_prefix: Mapped[str] = mapped_column(String(8), nullable=False)
    next_sequence: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    active_staff_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now
    )

    tokens: Mapped[list["QueueToken"]] = relationship(
        back_populates="counter", cascade="all, delete-orphan"
    )
    events: Mapped[list["ServiceEventLog"]] = relationship(
        back_populates="counter", cascade="all, delete-orphan"
    )


class QueueToken(Base):
    """Represents a booked queue ticket with priority rank and lifecycle timestamps."""

    __tablename__ = "queue_tokens"
    __table_args__ = (
        Index(
            "ix_queue_ordering",
            "counter_id",
            "status",
            "priority_rank",
            "created_at",
            "id",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    token_number: Mapped[str] = mapped_column(
        String(24), unique=True, nullable=False, index=True
    )
    counter_id: Mapped[int] = mapped_column(
        ForeignKey("service_counters.id", ondelete="CASCADE"), nullable=False, index=True
    )
    citizen_name: Mapped[str] = mapped_column(String(100), nullable=False)
    citizen_contact: Mapped[str | None] = mapped_column(String(100), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    priority_tier: Mapped[str] = mapped_column(
        String(20), nullable=False, default=PriorityTier.NORMAL.value
    )
    priority_rank: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=TokenStatus.WAITING.value, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now
    )
    called_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    service_duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    notes: Mapped[str | None] = mapped_column(String(255), nullable=True)

    counter: Mapped["ServiceCounter"] = relationship(back_populates="tokens")
    events: Mapped[list["ServiceEventLog"]] = relationship(
        back_populates="token",
        cascade="all, delete-orphan",
        order_by="ServiceEventLog.id.asc()",
    )


class ServiceEventLog(Base):
    """Immutable audit log of token lifecycle transitions."""

    __tablename__ = "service_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    token_id: Mapped[int] = mapped_column(
        ForeignKey("queue_tokens.id", ondelete="CASCADE"), nullable=False, index=True
    )
    counter_id: Mapped[int] = mapped_column(
        ForeignKey("service_counters.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_type: Mapped[str] = mapped_column(String(30), nullable=False)
    actor: Mapped[str] = mapped_column(String(60), nullable=False, default="system")
    detail: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now
    )

    token: Mapped["QueueToken"] = relationship(back_populates="events")
    counter: Mapped["ServiceCounter"] = relationship(back_populates="events")
