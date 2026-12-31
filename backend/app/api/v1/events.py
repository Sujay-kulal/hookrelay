import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from fastapi.responses import JSONResponse
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_api_key, get_current_user, get_redis
from app.core.config import Settings, get_settings
from app.core.rate_limit import check_rate_limit
from app.db.session import get_db
from app.models.api_key import APIKey
from app.models.delivery_attempt import DeliveryAttempt
from app.models.endpoint import Endpoint
from app.models.event import Event
from app.models.user import User
from app.schemas.event import (
    DeliveryAttemptResponse,
    EventDetailResponse,
    EventIngestRequest,
    EventIngestResponse,
    EventListResponse,
    EventReplayResponse,
    EventStatusLiteral,
    EventSummaryResponse,
)
from app.services.gemini_ai import normalize_plain_text_summary
from app.worker.retry_scheduler import remove_scheduled_retry

logger = logging.getLogger(__name__)
MAX_IDEMPOTENCY_KEY_LENGTH = 255

router = APIRouter(prefix="/events", tags=["events"])


async def _enqueue_delivery(redis: Redis, settings: Settings, event_id: str) -> None:
    """Enqueue a newly persisted or replayed event ID onto the Redis delivery stream."""
    try:
        await redis.xadd(
            settings.redis_stream_key,
            {"event_id": event_id},
            maxlen=settings.redis_stream_maxlen,
            approximate=True,
        )
    except (RedisError, OSError) as exc:
        # PostgreSQL is the source of truth; recovery sweep catches rare enqueue gaps.
        logger.warning("Failed to enqueue event to Redis stream (%s)", type(exc).__name__)


def _normalize_idempotency_key(raw_key: str | None) -> str | None:
    if raw_key is None:
        return None
    stripped = raw_key.strip()
    if not stripped:
        return None
    if len(stripped) > MAX_IDEMPOTENCY_KEY_LENGTH:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Idempotency-Key must not exceed {MAX_IDEMPOTENCY_KEY_LENGTH} characters",
        )
    return stripped


@router.post("", response_model=EventIngestResponse, status_code=status.HTTP_202_ACCEPTED)
async def ingest_event(
    payload: EventIngestRequest,
    api_key: Annotated[APIKey, Depends(get_api_key)],
    db: Annotated[AsyncSession, Depends(get_db)],
    redis: Annotated[Redis, Depends(get_redis)],
    settings: Annotated[Settings, Depends(get_settings)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Response:
    """Persist an incoming webhook event, rate-limit, deduplicate, and enqueue via XADD."""
    try:
        limit_result = await check_rate_limit(redis, api_key.id, api_key.rate_limit_per_min)
    except (RedisError, OSError) as exc:
        logger.warning("Redis rate limiter unavailable: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Rate limiter unavailable",
        ) from exc

    if not limit_result.allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded",
            headers={"Retry-After": str(limit_result.retry_after)},
        )

    normalized_key = _normalize_idempotency_key(idempotency_key)

    endpoint_result = await db.execute(
        select(Endpoint.id).where(
            Endpoint.id == payload.endpoint_id,
            Endpoint.user_id == api_key.user_id,
            Endpoint.is_active.is_(True),
            Endpoint.deleted_at.is_(None),
        )
    )
    if endpoint_result.scalar_one_or_none() is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Endpoint not found, inactive, or deleted",
        )

    if normalized_key is None:
        event = Event(
            user_id=api_key.user_id,
            endpoint_id=payload.endpoint_id,
            event_type=payload.event_type,
            idempotency_key=None,
            payload=payload.payload,
            status="pending",
        )
        db.add(event)
        await db.commit()
        await db.refresh(event)
        await _enqueue_delivery(redis, settings, str(event.id))
        body = EventIngestResponse(
            id=event.id,
            status=event.status,
            idempotency_key=None,
            deduplicated=False,
        )
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content=body.model_dump(mode="json"),
        )

    insert_stmt = (
        pg_insert(Event)
        .values(
            user_id=api_key.user_id,
            endpoint_id=payload.endpoint_id,
            event_type=payload.event_type,
            idempotency_key=normalized_key,
            payload=payload.payload,
            status="pending",
        )
        .on_conflict_do_nothing(
            index_elements=["user_id", "idempotency_key"],
            index_where=Event.idempotency_key.is_not(None),
        )
        .returning(Event.id, Event.status, Event.idempotency_key)
    )
    inserted = (await db.execute(insert_stmt)).one_or_none()
    await db.commit()

    if inserted is not None:
        await _enqueue_delivery(redis, settings, str(inserted.id))
        body = EventIngestResponse(
            id=inserted.id,
            status=inserted.status,
            idempotency_key=inserted.idempotency_key,
            deduplicated=False,
        )
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content=body.model_dump(mode="json"),
        )

    existing_result = await db.execute(
        select(Event.id, Event.status, Event.idempotency_key).where(
            Event.user_id == api_key.user_id,
            Event.idempotency_key == normalized_key,
        )
    )
    existing = existing_result.one()
    body = EventIngestResponse(
        id=existing.id,
        status=existing.status,
        idempotency_key=existing.idempotency_key,
        deduplicated=True,
    )
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=body.model_dump(mode="json"),
    )


@router.get("", response_model=EventListResponse)
async def list_events(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    event_status: Annotated[EventStatusLiteral | None, Query(alias="status")] = None,
    endpoint_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> EventListResponse:
    """List paginated events owned by the authenticated user (including deleted endpoints)."""
    filters = [Event.user_id == current_user.id]
    if event_status is not None:
        filters.append(Event.status == event_status)
    if endpoint_id is not None:
        filters.append(Event.endpoint_id == endpoint_id)

    total = int(
        (await db.execute(select(func.count(Event.id)).where(*filters))).scalar_one()
    )

    rows = (
        await db.execute(
            select(Event, Endpoint.url, Endpoint.deleted_at)
            .join(Endpoint, Endpoint.id == Event.endpoint_id)
            .where(*filters)
            .order_by(Event.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()

    items = [
        EventSummaryResponse(
            id=ev.id,
            endpoint_id=ev.endpoint_id,
            endpoint_url=ep_url,
            endpoint_deleted=ep_deleted_at is not None,
            event_type=ev.event_type,
            status=ev.status,
            retry_count=ev.retry_count,
            max_attempts=ev.max_attempts,
            total_attempts=ev.total_attempts,
            next_retry_at=ev.next_retry_at,
            last_error=ev.last_error,
            created_at=ev.created_at,
            updated_at=ev.updated_at,
        )
        for ev, ep_url, ep_deleted_at in rows
    ]
    return EventListResponse(items=items, total=total, limit=limit, offset=offset)


@router.get("/{event_id}", response_model=EventDetailResponse)
async def get_event_detail(
    event_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> EventDetailResponse:
    """Return full event details and ordered delivery attempts for the owning user."""
    row = (
        await db.execute(
            select(Event, Endpoint.url, Endpoint.deleted_at)
            .join(Endpoint, Endpoint.id == Event.endpoint_id)
            .where(Event.id == event_id, Event.user_id == current_user.id)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Event not found",
        )

    ev, ep_url, ep_deleted_at = row
    attempts = (
        await db.execute(
            select(DeliveryAttempt)
            .where(DeliveryAttempt.event_id == event_id)
            .order_by(DeliveryAttempt.attempt_number.asc())
        )
    ).scalars().all()

    return EventDetailResponse(
        id=ev.id,
        endpoint_id=ev.endpoint_id,
        endpoint_url=ep_url,
        endpoint_deleted=ep_deleted_at is not None,
        event_type=ev.event_type,
        status=ev.status,
        retry_count=ev.retry_count,
        max_attempts=ev.max_attempts,
        total_attempts=ev.total_attempts,
        next_retry_at=ev.next_retry_at,
        last_error=ev.last_error,
        created_at=ev.created_at,
        updated_at=ev.updated_at,
        payload=ev.payload,
        ai_summary=normalize_plain_text_summary(ev.ai_summary) if ev.ai_summary else None,
        delivery_attempts=[
            DeliveryAttemptResponse(
                id=att.id,
                attempt_number=att.attempt_number,
                response_status=att.response_status,
                response_body_snippet=att.response_body_snippet,
                error_message=att.error_message,
                duration_ms=att.duration_ms,
                created_at=att.created_at,
            )
            for att in attempts
        ],
    )


@router.post(
    "/{event_id}/replay",
    response_model=EventReplayResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def replay_event(
    event_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    redis: Annotated[Redis, Depends(get_redis)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> EventReplayResponse:
    """Reset retry budget (keeping total_attempts monotonic) and re-enqueue event."""
    lookup = (
        await db.execute(
            select(Event.status, Endpoint.deleted_at)
            .join(Endpoint, Endpoint.id == Event.endpoint_id)
            .where(Event.id == event_id, Event.user_id == current_user.id)
        )
    ).one_or_none()
    if lookup is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Event not found",
        )
    if lookup.deleted_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot replay event for a deleted endpoint",
        )
    if lookup.status == "delivering":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Event is currently delivering",
        )

    updated = (
        await db.execute(
            text(
                """
                UPDATE events
                SET status = 'pending',
                    retry_count = 0,
                    next_retry_at = NULL,
                    last_error = NULL,
                    updated_at = now()
                WHERE id = :event_id
                  AND user_id = :user_id
                  AND status != 'delivering'
                RETURNING id, status, retry_count, total_attempts
                """
            ),
            {"event_id": event_id, "user_id": current_user.id},
        )
    ).mappings().one_or_none()

    if updated is None:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Event is currently delivering",
        )

    await db.commit()

    # Best-effort ZREM clears any stale scheduled retry before re-enqueuing.
    try:
        await remove_scheduled_retry(redis, settings.redis_retry_zset_key, event_id)
    except (RedisError, OSError) as exc:
        logger.warning(
            "Failed to ZREM stale retry for replayed event %s (%s)",
            event_id,
            type(exc).__name__,
        )

    await _enqueue_delivery(redis, settings, str(event_id))
    return EventReplayResponse(
        id=updated["id"],
        status=updated["status"],
        retry_count=int(updated["retry_count"]),
        total_attempts=int(updated["total_attempts"]),
    )
