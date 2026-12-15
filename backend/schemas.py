"""Pydantic request and response schemas with strict validation."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.models import CounterStatus, PriorityTier, TokenStatus


class CounterCreateRequest(BaseModel):
    code: str = Field(..., min_length=2, max_length=20, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = Field(..., min_length=2, max_length=100)
    description: str = Field(default="", max_length=255)
    location: str = Field(default="", max_length=100)
    default_service_minutes: float = Field(default=5.0, gt=0.1, le=240.0)
    token_prefix: str = Field(..., min_length=1, max_length=8, pattern=r"^[A-Za-z0-9]+$")
    active_staff_name: str | None = Field(default=None, max_length=100)

    @field_validator("code", "token_prefix")
    @classmethod
    def normalize_upper(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("name", "description", "location")
    @classmethod
    def strip_text(cls, value: str) -> str:
        return value.strip()


class CounterUpdateRequest(BaseModel):
    status: CounterStatus | None = None
    active_staff_name: str | None = Field(default=None, max_length=100)
    default_service_minutes: float | None = Field(default=None, gt=0.1, le=240.0)


class TokenBookRequest(BaseModel):
    counter_code: str = Field(..., min_length=2, max_length=20)
    citizen_name: str = Field(..., min_length=2, max_length=100)
    citizen_contact: str | None = Field(default=None, max_length=100)
    priority_tier: PriorityTier = PriorityTier.NORMAL
    reason: str | None = Field(default=None, max_length=255)

    @field_validator("counter_code")
    @classmethod
    def normalize_counter_code(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("citizen_name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if len(cleaned) < 2:
            raise ValueError("citizen_name must contain at least 2 non-space characters")
        return cleaned

    @field_validator("citizen_contact", "reason")
    @classmethod
    def clean_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class TokenActionRequest(BaseModel):
    actor: str = Field(default="staff", min_length=1, max_length=60)
    notes: str | None = Field(default=None, max_length=255)
    actual_duration_minutes: float | None = Field(
        default=None,
        gt=0.0,
        le=240.0,
        description="Optional actual service duration override for completion.",
    )

    @field_validator("actor")
    @classmethod
    def clean_actor(cls, value: str) -> str:
        return value.strip() or "staff"

    @field_validator("notes")
    @classmethod
    def clean_notes(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class ServiceEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    event_type: str
    actor: str
    detail: str | None
    created_at: datetime


class EtaStatsResponse(BaseModel):
    avg_service_minutes: float
    sample_count: int
    window_size: int
    estimation_source: Literal["moving_average", "default_fallback"]
    in_service_remaining_minutes: float


class TokenResponse(BaseModel):
    id: int
    token_number: str
    counter_id: int
    counter_code: str
    counter_name: str
    citizen_name: str
    citizen_contact: str | None
    reason: str | None
    priority_tier: PriorityTier
    priority_rank: int
    status: TokenStatus
    queue_position: int | None
    tokens_ahead: int | None
    estimated_wait_minutes: float | None
    avg_service_minutes: float
    estimation_source: str
    created_at: datetime
    called_at: datetime | None
    completed_at: datetime | None
    cancelled_at: datetime | None
    service_duration_seconds: float | None
    notes: str | None
    idempotent: bool = False
    events: list[ServiceEventResponse] = Field(default_factory=list)


class CounterSummaryResponse(BaseModel):
    id: int
    code: str
    name: str
    description: str
    location: str
    status: CounterStatus
    default_service_minutes: float
    token_prefix: str
    active_staff_name: str | None
    waiting_count: int
    priority_waiting_count: int
    completed_count: int
    no_show_count: int
    cancelled_count: int
    currently_serving: TokenResponse | None
    eta: EtaStatsResponse


class CounterBoardEntry(BaseModel):
    counter: CounterSummaryResponse
    waiting_queue: list[TokenResponse]
    recent_completed: list[TokenResponse]


class QueueBoardResponse(BaseModel):
    generated_at: datetime
    refresh_interval_seconds: int
    total_waiting: int
    total_in_service: int
    total_completed: int
    counters: list[CounterBoardEntry]


class CounterAnalyticsEntry(BaseModel):
    counter_code: str
    counter_name: str
    status: str
    waiting_count: int
    completed_count: int
    no_show_count: int
    cancelled_count: int
    avg_wait_minutes: float
    avg_service_minutes: float
    moving_avg_service_minutes: float
    estimation_source: str
    sample_count: int
    throughput_per_hour: float
    completion_rate_pct: float


class AnalyticsResponse(BaseModel):
    generated_at: datetime
    total_tokens: int
    waiting_tokens: int
    called_tokens: int
    completed_tokens: int
    no_show_tokens: int
    cancelled_tokens: int
    overall_avg_wait_minutes: float
    overall_avg_service_minutes: float
    overall_throughput_per_hour: float
    priority_breakdown: dict[str, int]
    counters: list[CounterAnalyticsEntry]
    recent_durations: list[dict[str, object]]
