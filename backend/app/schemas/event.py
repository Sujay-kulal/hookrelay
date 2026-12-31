import json
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

MAX_EVENT_PAYLOAD_BYTES = 262_144  # 256 KB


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
