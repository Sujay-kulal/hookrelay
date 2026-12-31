from datetime import datetime
from uuid import UUID

from pydantic import BaseModel


class EventSummarizeResponse(BaseModel):
    """Response returned by POST /api/v1/events/{event_id}/summarize."""

    event_id: UUID
    ai_summary: str
    cached: bool
    model: str
    embedding_stored: bool


class SimilarEventItem(BaseModel):
    """Single similar failed event returned by pgvector cosine search."""

    event_id: UUID
    event_type: str
    status: str
    endpoint_url: str
    endpoint_deleted: bool
    last_error: str | None
    similarity: float
    created_at: datetime


class SimilarEventsResponse(BaseModel):
    """Response returned by GET /api/v1/events/{event_id}/similar."""

    event_id: UUID
    items: list[SimilarEventItem]
