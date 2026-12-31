import json
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

MAX_EVENT_PAYLOAD_BYTES = 262_144  # 256 KB
EventStatusLiteral = Literal["pending", "delivering", "delivered", "retrying", "dead_letter"]


class EventIngestRequest(BaseModel):
    """Request body for POST /api/v1/events."""

    endpoint_id: UUID
    event_type: str = Field(min_length=1, max_length=128)
    payload: dict[str, Any]

    @field_validator("event_type")
    @classmethod
    def validate_event_type(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("event_type must not be blank")
        return stripped

    @field_validator("payload")
    @classmethod
    def validate_payload_size(cls, value: dict[str, Any]) -> dict[str, Any]:
        encoded = json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        if len(encoded) > MAX_EVENT_PAYLOAD_BYTES:
            raise ValueError(f"payload exceeds maximum size of {MAX_EVENT_PAYLOAD_BYTES} bytes")
        return value


class EventIngestResponse(BaseModel):
    """Response returned on event ingestion (202 new, 200 deduplicated)."""

    id: UUID
    status: str
    idempotency_key: str | None
    deduplicated: bool


class EventReplayResponse(BaseModel):
    """Response returned on manual event replay (202 Accepted)."""

    id: UUID
    status: str
    retry_count: int
    total_attempts: int


class DeliveryAttemptResponse(BaseModel):
    """Serialized delivery attempt returned in event detail responses."""

    id: UUID
    attempt_number: int
    response_status: int | None
    response_body_snippet: str | None
    error_message: str | None
    duration_ms: int | None
    created_at: datetime


class EventSummaryResponse(BaseModel):
    """Event row returned in GET /api/v1/events."""

    id: UUID
    endpoint_id: UUID
    endpoint_url: str
    endpoint_deleted: bool
    event_type: str
    status: str
    retry_count: int
    max_attempts: int
    total_attempts: int
    next_retry_at: datetime | None
    last_error: str | None
    created_at: datetime
    updated_at: datetime


class EventListResponse(BaseModel):
    """Paginated response returned by GET /api/v1/events."""

    items: list[EventSummaryResponse]
    total: int
    limit: int
    offset: int


class EventDetailResponse(EventSummaryResponse):
    """Full event detail plus ordered delivery attempts."""

    payload: dict[str, Any]
    ai_summary: str | None = None
    delivery_attempts: list[DeliveryAttemptResponse]
