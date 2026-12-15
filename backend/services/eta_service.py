"""Dynamic moving-average wait-time estimator based on historical service durations."""

from datetime import datetime
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.models import QueueToken, ServiceCounter, TokenStatus, utc_now
from backend.schemas import EtaStatsResponse


def _strip_tz(dt: datetime) -> datetime:
    return dt.replace(tzinfo=None) if dt.tzinfo is not None else dt


def compute_counter_eta_stats(
    session: Session,
    counter: ServiceCounter,
    window_size: int | None = None,
) -> EtaStatsResponse:
    """Compute moving-average service time and remaining active-service time for a counter."""
    settings = get_settings()
    resolved_window = window_size if window_size is not None else settings.moving_avg_window

    durations_stmt = (
        select(QueueToken.service_duration_seconds)
        .where(
            QueueToken.counter_id == counter.id,
            QueueToken.status == TokenStatus.COMPLETED.value,
            QueueToken.service_duration_seconds.is_not(None),
        )
        .order_by(QueueToken.completed_at.desc(), QueueToken.id.desc())
        .limit(resolved_window)
    )
    recent_seconds = list(session.scalars(durations_stmt).all())

    if recent_seconds:
        avg_minutes = round(
            sum(float(sec) / 60.0 for sec in recent_seconds) / len(recent_seconds),
            2,
        )
        estimation_source = "moving_average"
    else:
        avg_minutes = round(float(counter.default_service_minutes), 2)
        estimation_source = "default_fallback"

    active_called_stmt = (
        select(QueueToken.called_at)
        .where(
            QueueToken.counter_id == counter.id,
            QueueToken.status == TokenStatus.CALLED.value,
        )
        .order_by(QueueToken.called_at.desc(), QueueToken.id.desc())
        .limit(1)
    )
    called_at = session.scalar(active_called_stmt)

    in_service_remaining = 0.0
    if called_at is not None:
        elapsed_minutes = max(
            0.0,
            (utc_now() - _strip_tz(called_at)).total_seconds() / 60.0,
        )
        in_service_remaining = round(max(0.0, avg_minutes - elapsed_minutes), 2)

    return EtaStatsResponse(
        avg_service_minutes=avg_minutes,
        sample_count=len(recent_seconds),
        window_size=resolved_window,
        estimation_source=estimation_source,  # type: ignore[arg-type]
        in_service_remaining_minutes=in_service_remaining,
    )


def estimate_wait_minutes(queue_position: int, eta_stats: EtaStatsResponse) -> float:
    """Calculate estimated wait minutes for a 1-based WAITING queue position."""
    tokens_ahead = max(0, queue_position - 1)
    estimated = eta_stats.in_service_remaining_minutes + (
        tokens_ahead * eta_stats.avg_service_minutes
    )
    return round(estimated, 2)
