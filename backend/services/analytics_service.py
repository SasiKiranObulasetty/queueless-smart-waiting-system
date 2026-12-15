"""Wait-time, service duration, and throughput analytics service."""

from datetime import datetime
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.models import PriorityTier, QueueToken, ServiceCounter, TokenStatus, utc_now
from backend.schemas import AnalyticsResponse, CounterAnalyticsEntry
from backend.services.eta_service import compute_counter_eta_stats


def _strip_tz(dt: datetime) -> datetime:
    return dt.replace(tzinfo=None) if dt.tzinfo is not None else dt


def compute_analytics(session: Session) -> AnalyticsResponse:
    """Compute system-wide and per-counter wait-time, throughput, and priority metrics."""
    now = utc_now()
    counters = list(
        session.scalars(select(ServiceCounter).order_by(ServiceCounter.id.asc())).all()
    )
    all_tokens = list(
        session.scalars(
            select(QueueToken)
            .options(selectinload(QueueToken.counter))
            .order_by(QueueToken.created_at.asc(), QueueToken.id.asc())
        ).all()
    )

    priority_breakdown: dict[str, int] = {tier.value: 0 for tier in PriorityTier}
    for token in all_tokens:
        priority_breakdown[token.priority_tier] = (
            priority_breakdown.get(token.priority_tier, 0) + 1
        )

    counter_entries: list[CounterAnalyticsEntry] = []
    all_wait_minutes: list[float] = []
    all_service_minutes: list[float] = []
    all_completed_times: list[datetime] = []

    for counter in counters:
        c_tokens = [t for t in all_tokens if t.counter_id == counter.id]
        waiting = sum(1 for t in c_tokens if t.status == TokenStatus.WAITING.value)
        completed_list = [
            t for t in c_tokens if t.status == TokenStatus.COMPLETED.value
        ]
        no_show = sum(1 for t in c_tokens if t.status == TokenStatus.NO_SHOW.value)
        cancelled = sum(1 for t in c_tokens if t.status == TokenStatus.CANCELLED.value)

        waits = [
            max(0.0, (_strip_tz(t.called_at) - _strip_tz(t.created_at)).total_seconds() / 60.0)
            for t in c_tokens
            if t.called_at is not None
        ]
        services = [
            float(t.service_duration_seconds) / 60.0
            for t in completed_list
            if t.service_duration_seconds is not None
        ]

        all_wait_minutes.extend(waits)
        all_service_minutes.extend(services)
        for t in completed_list:
            if t.completed_at is not None:
                all_completed_times.append(_strip_tz(t.completed_at))

        avg_wait = round(sum(waits) / len(waits), 2) if waits else 0.0
        avg_service = (
            round(sum(services) / len(services), 2)
            if services
            else round(counter.default_service_minutes, 2)
        )

        # Throughput per hour based on observed active span (minimum 1 hour window)
        c_completed_times = [
            _strip_tz(t.completed_at)
            for t in completed_list
            if t.completed_at is not None
        ]
        if c_completed_times:
            earliest = min(c_completed_times)
            span_hours = max(1.0, (now - earliest).total_seconds() / 3600.0)
            throughput = round(len(c_completed_times) / span_hours, 2)
        else:
            throughput = 0.0

        resolved_total = len(completed_list) + no_show + cancelled
        completion_rate = (
            round((len(completed_list) / resolved_total) * 100.0, 1)
            if resolved_total > 0
            else 0.0
        )

        eta = compute_counter_eta_stats(session, counter)
        counter_entries.append(
            CounterAnalyticsEntry(
                counter_code=counter.code,
                counter_name=counter.name,
                status=counter.status,
                waiting_count=waiting,
                completed_count=len(completed_list),
                no_show_count=no_show,
                cancelled_count=cancelled,
                avg_wait_minutes=avg_wait,
                avg_service_minutes=avg_service,
                moving_avg_service_minutes=eta.avg_service_minutes,
                estimation_source=eta.estimation_source,
                sample_count=eta.sample_count,
                throughput_per_hour=throughput,
                completion_rate_pct=completion_rate,
            )
        )

    overall_wait = (
        round(sum(all_wait_minutes) / len(all_wait_minutes), 2)
        if all_wait_minutes
        else 0.0
    )
    overall_service = (
        round(sum(all_service_minutes) / len(all_service_minutes), 2)
        if all_service_minutes
        else 0.0
    )
    if all_completed_times:
        span_hours = max(1.0, (now - min(all_completed_times)).total_seconds() / 3600.0)
        overall_throughput = round(len(all_completed_times) / span_hours, 2)
    else:
        overall_throughput = 0.0

    completed_tokens = [
        t
        for t in all_tokens
        if t.status == TokenStatus.COMPLETED.value
        and t.completed_at is not None
        and t.service_duration_seconds is not None
    ]
    completed_tokens.sort(
        key=lambda t: (_strip_tz(t.completed_at), t.id),  # type: ignore[arg-type]
        reverse=True,
    )
    recent_durations = [
        {
            "token_number": t.token_number,
            "counter_code": t.counter.code,
            "priority_tier": t.priority_tier,
            "duration_minutes": round(float(t.service_duration_seconds or 0.0) / 60.0, 2),
            "completed_at": t.completed_at.isoformat() if t.completed_at else None,
        }
        for t in completed_tokens[:12]
    ]

    return AnalyticsResponse(
        generated_at=now,
        total_tokens=len(all_tokens),
        waiting_tokens=sum(1 for t in all_tokens if t.status == TokenStatus.WAITING.value),
        called_tokens=sum(1 for t in all_tokens if t.status == TokenStatus.CALLED.value),
        completed_tokens=sum(
            1 for t in all_tokens if t.status == TokenStatus.COMPLETED.value
        ),
        no_show_tokens=sum(1 for t in all_tokens if t.status == TokenStatus.NO_SHOW.value),
        cancelled_tokens=sum(
            1 for t in all_tokens if t.status == TokenStatus.CANCELLED.value
        ),
        overall_avg_wait_minutes=overall_wait,
        overall_avg_service_minutes=overall_service,
        overall_throughput_per_hour=overall_throughput,
        priority_breakdown=priority_breakdown,
        counters=counter_entries,
        recent_durations=recent_durations,
    )
