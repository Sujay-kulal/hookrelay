import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.models.delivery_attempt import DeliveryAttempt
from app.models.endpoint import Endpoint
from app.models.event import Event
from app.models.user import User
from app.schemas.ai import EventSummarizeResponse, SimilarEventItem, SimilarEventsResponse
from app.services.gemini_ai import (
    AIError,
    AINotConfiguredError,
    AIProviderError,
    AIQuotaExceededError,
    AIServiceProtocol,
    GeminiAIService,
    build_sanitized_error_context,
    normalize_plain_text_summary,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/events", tags=["ai"])


def get_ai_service(settings: Annotated[Settings, Depends(get_settings)]) -> AIServiceProtocol:
    """Provide the configured Gemini AI service (safe even when API key is unset)."""
    return GeminiAIService(
        api_key=settings.gemini_api_key,
        summary_model=settings.gemini_summary_model,
        embedding_model=settings.gemini_embedding_model,
        embedding_dimensions=settings.gemini_embedding_dimensions,
        timeout_seconds=settings.gemini_timeout_seconds,
    )


def _map_ai_http_error(exc: AIError) -> HTTPException:
    if isinstance(exc, AINotConfiguredError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        )
    if isinstance(exc, AIQuotaExceededError):
        return HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
        )
    if isinstance(exc, AIProviderError):
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        )
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail="AI analysis failed.",
    )


async def _load_owned_event_and_attempts(
    db: AsyncSession,
    event_id: UUID,
    user_id: UUID,
) -> tuple[Event, list[DeliveryAttempt]]:
    event = (
        await db.execute(
            select(Event).where(Event.id == event_id, Event.user_id == user_id)
        )
    ).scalar_one_or_none()
    if event is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Event not found",
        )
    attempts = (
        await db.execute(
            select(DeliveryAttempt)
            .where(DeliveryAttempt.event_id == event_id)
            .order_by(DeliveryAttempt.attempt_number.asc())
        )
    ).scalars().all()
    return event, list(attempts)


@router.post("/{event_id}/summarize", response_model=EventSummarizeResponse)
async def summarize_event_failure(
    event_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    ai_service: Annotated[AIServiceProtocol, Depends(get_ai_service)],
    refresh: Annotated[bool, Query()] = False,
) -> EventSummarizeResponse:
    """Summarize delivery failure using sanitized error details only (never payloads/secrets)."""
    event, attempts = await _load_owned_event_and_attempts(db, event_id, current_user.id)

    if event.ai_summary and not refresh:
        return EventSummarizeResponse(
            event_id=event.id,
            ai_summary=normalize_plain_text_summary(event.ai_summary),
            cached=True,
            model=ai_service.summary_model,
            embedding_stored=event.error_embedding is not None,
        )

    error_context = build_sanitized_error_context(
        event_type=event.event_type,
        status=event.status,
        retry_count=event.retry_count,
        max_attempts=event.max_attempts,
        last_error=event.last_error,
        attempts=attempts,
    )
    if error_context is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Event has no delivery errors to summarize",
        )

    try:
        raw_summary = await ai_service.summarize_error(error_context)
    except AIError as exc:
        raise _map_ai_http_error(exc) from exc

    summary = normalize_plain_text_summary(raw_summary)
    if not summary:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AI returned an empty summary.",
        )

    embedding_stored = event.error_embedding is not None
    if not embedding_stored or refresh:
        try:
            event.error_embedding = await ai_service.embed_error(error_context)
            embedding_stored = True
        except AIError as exc:
            # Summary still succeeds even if embedding quota/call fails.
            logger.warning("Skipping embedding storage after AI error (%s)", type(exc).__name__)

    event.ai_summary = summary
    await db.commit()

    return EventSummarizeResponse(
        event_id=event.id,
        ai_summary=summary,
        cached=False,
        model=ai_service.summary_model,
        embedding_stored=embedding_stored,
    )


@router.get("/{event_id}/similar", response_model=SimilarEventsResponse)
async def find_similar_errors(
    event_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    ai_service: Annotated[AIServiceProtocol, Depends(get_ai_service)],
    limit: Annotated[int, Query(ge=1, le=10)] = 5,
) -> SimilarEventsResponse:
    """Return top-K similar failed events owned by the same user via pgvector cosine distance."""
    event, attempts = await _load_owned_event_and_attempts(db, event_id, current_user.id)

    target_vec = event.error_embedding
    if target_vec is None:
        error_context = build_sanitized_error_context(
            event_type=event.event_type,
            status=event.status,
            retry_count=event.retry_count,
            max_attempts=event.max_attempts,
            last_error=event.last_error,
            attempts=attempts,
        )
        if error_context is None:
            return SimilarEventsResponse(event_id=event.id, items=[])
        try:
            target_vec = await ai_service.embed_error(error_context)
        except AIError as exc:
            raise _map_ai_http_error(exc) from exc
        event.error_embedding = target_vec
        await db.commit()

    distance_expr = Event.error_embedding.cosine_distance(target_vec)
    rows = (
        await db.execute(
            select(
                Event.id,
                Event.event_type,
                Event.status,
                Endpoint.url,
                Endpoint.deleted_at,
                Event.last_error,
                Event.created_at,
                distance_expr.label("distance"),
            )
            .join(Endpoint, Endpoint.id == Event.endpoint_id)
            .where(
                Event.user_id == current_user.id,
                Event.id != event.id,
                Event.error_embedding.is_not(None),
            )
            .order_by(distance_expr.asc())
            .limit(limit)
        )
    ).all()

    items = [
        SimilarEventItem(
            event_id=row.id,
            event_type=row.event_type,
            status=row.status,
            endpoint_url=row.url,
            endpoint_deleted=row.deleted_at is not None,
            last_error=row.last_error,
            similarity=round(max(0.0, min(1.0, 1.0 - float(row.distance))), 4),
            created_at=row.created_at,
        )
        for row in rows
    ]
    return SimilarEventsResponse(event_id=event.id, items=items)
