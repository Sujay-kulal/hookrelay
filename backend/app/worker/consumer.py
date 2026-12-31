import asyncio
import json
import logging
import os
import socket
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError, ResponseError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.security import decrypt_secret, sign_webhook_payload
from app.models.delivery_attempt import DeliveryAttempt
from app.worker.delivery import DeliveryResult, TransportFactory, URLValidator, deliver_webhook
from app.worker.retry_scheduler import (
    calculate_backoff_seconds,
    reclaim_pending_messages,
    run_recovery_sweep_loop,
    run_retry_mover_loop,
    schedule_retry,
)

logger = logging.getLogger(__name__)

TERMINAL_STATUSES = frozenset({"delivered", "dead_letter"})


def build_consumer_id() -> str:
    """Build a unique consumer name for Redis Streams consumer group membership."""
    return f"{socket.gethostname()}-{os.getpid()}"


async def ensure_consumer_group(redis: Redis, stream_key: str, group_name: str) -> None:
    """Ensure the Redis Streams consumer group exists (idempotent on BUSYGROUP)."""
    try:
        await redis.xgroup_create(stream_key, group_name, id="0", mkstream=True)
    except ResponseError as exc:
        if "BUSYGROUP" not in str(exc):
            raise


async def _atomic_claim_event(
    session: AsyncSession,
    event_id: UUID,
    claim_timeout_seconds: int,
) -> dict[str, Any] | None:
    claim_sql = text(
        """
        UPDATE events
        SET status = 'delivering', updated_at = now()
        WHERE id = :id
          AND (
            status IN ('pending', 'retrying')
            OR (
              status = 'delivering'
              AND updated_at < now() - make_interval(secs => :claim_timeout)
            )
          )
        RETURNING
          id,
          endpoint_id,
          event_type,
          payload,
          retry_count,
          total_attempts,
          max_attempts,
          updated_at
        """
    )
    row = (
        await session.execute(
            claim_sql,
            {"id": event_id, "claim_timeout": claim_timeout_seconds},
        )
    ).mappings().one_or_none()
    if row is None:
        await session.rollback()
        return None
    await session.commit()
    return dict(row)


async def _lookup_event_status(session: AsyncSession, event_id: UUID) -> str | None:
    result = await session.execute(
        text("SELECT status FROM events WHERE id = :id"),
        {"id": event_id},
    )
    return result.scalar_one_or_none()


async def _lookup_endpoint(
    session: AsyncSession,
    endpoint_id: UUID,
) -> dict[str, Any] | None:
    result = await session.execute(
        text(
            """
            SELECT url, signing_secret_enc, deleted_at
            FROM endpoints
            WHERE id = :id
            """
        ),
        {"id": endpoint_id},
    )
    row = result.mappings().one_or_none()
    return dict(row) if row is not None else None


async def _commit_delivery_outcome(
    session: AsyncSession,
    *,
    event_id: UUID,
    claim_ts: datetime,
    attempt_number: int,
    retry_count: int,
    max_attempts: int,
    retry_base_seconds: float,
    retry_cap_seconds: float,
    request_headers: dict[str, str],
    result: DeliveryResult,
) -> tuple[bool, str, datetime | None]:
    """Commit attempt record and next status only if this worker still owns the claim.

    - 2xx -> 'delivered', next_retry_at = NULL
    - Failure & (retry_count + 1) >= max_attempts -> 'dead_letter', next_retry_at = NULL
    - Failure & (retry_count + 1) < max_attempts -> 'retrying', next_retry_at = now + backoff
    """
    new_retry_count = retry_count + 1
    if result.ok:
        next_status = "delivered"
        next_retry_at: datetime | None = None
        last_error: str | None = None
    elif new_retry_count >= max_attempts:
        next_status = "dead_letter"
        next_retry_at = None
        last_error = result.error_message
    else:
        delay = calculate_backoff_seconds(
            new_retry_count,
            base_seconds=retry_base_seconds,
            cap_seconds=retry_cap_seconds,
        )
        next_status = "retrying"
        next_retry_at = datetime.now(UTC) + timedelta(seconds=delay)
        last_error = result.error_message

    update_sql = text(
        """
        UPDATE events
        SET status = :next_status,
            retry_count = retry_count + 1,
            total_attempts = total_attempts + 1,
            next_retry_at = :next_retry_at,
            last_error = :last_error,
            updated_at = now()
        WHERE id = :id
          AND status = 'delivering'
          AND updated_at = :claim_ts
        RETURNING id
        """
    )
    updated_id = (
        await session.execute(
            update_sql,
            {
                "id": event_id,
                "claim_ts": claim_ts,
                "next_status": next_status,
                "next_retry_at": next_retry_at,
                "last_error": last_error,
            },
        )
    ).scalar_one_or_none()

    if updated_id is None:
        await session.rollback()
        return False, "", None

    attempt = DeliveryAttempt(
        event_id=event_id,
        attempt_number=attempt_number,
        request_headers=request_headers,
        response_status=result.response_status,
        response_body_snippet=result.response_body_snippet,
        error_message=result.error_message,
        duration_ms=result.duration_ms,
    )
    session.add(attempt)
    await session.commit()
    return True, next_status, next_retry_at


async def process_stream_message(
    *,
    redis: Redis,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    stream_key: str,
    group_name: str,
    message_id: str,
    fields: dict[str, Any],
    url_validator: URLValidator | None = None,
    transport_factory: TransportFactory | None = None,
) -> str:
    """Process one stream entry following atomic claim and exact XACK rules.

    Returns a short outcome label for observability and tests.
    """
    raw_event_id = fields.get("event_id")
    if not raw_event_id:
        await redis.xack(stream_key, group_name, message_id)
        return "acked_malformed"

    try:
        event_id = UUID(str(raw_event_id))
    except ValueError:
        await redis.xack(stream_key, group_name, message_id)
        return "acked_invalid_uuid"

    async with session_factory() as session:
        claimed = await _atomic_claim_event(
            session,
            event_id,
            settings.worker_claim_timeout_seconds,
        )
        if claimed is None:
            current_status = await _lookup_event_status(session, event_id)
            if current_status is None or current_status in TERMINAL_STATUSES:
                await redis.xack(stream_key, group_name, message_id)
                return "acked_missing_or_terminal"
            # Another worker holds a fresh 'delivering' claim (< 60s): leave in PEL.
            return "skipped_active_claim"

        claim_ts: datetime = claimed["updated_at"]
        attempt_number = int(claimed["total_attempts"]) + 1
        endpoint = await _lookup_endpoint(session, claimed["endpoint_id"])

    if endpoint is None or endpoint["deleted_at"] is not None:
        result = DeliveryResult(
            ok=False,
            response_status=None,
            response_body_snippet=None,
            error_message="Endpoint not found or deleted",
            duration_ms=0,
        )
        request_headers: dict[str, str] = {
            "X-HookRelay-Event-Id": str(event_id),
            "X-HookRelay-Delivery-Attempt": str(attempt_number),
        }
    else:
        try:
            signing_secret = decrypt_secret(endpoint["signing_secret_enc"], settings.fernet_key)
        except ValueError:
            result = DeliveryResult(
                ok=False,
                response_status=None,
                response_body_snippet=None,
                error_message="Unable to decrypt endpoint signing secret",
                duration_ms=0,
            )
            request_headers = {
                "X-HookRelay-Event-Id": str(event_id),
                "X-HookRelay-Delivery-Attempt": str(attempt_number),
            }
        else:
            raw_body = json.dumps(
                claimed["payload"],
                separators=(",", ":"),
                ensure_ascii=False,
            ).encode("utf-8")
            _, signature = sign_webhook_payload(raw_body, signing_secret)
            request_headers = {
                "Content-Type": "application/json",
                "User-Agent": "HookRelay/1.0",
                "X-HookRelay-Event-Id": str(event_id),
                "X-HookRelay-Event-Type": str(claimed["event_type"]),
                "X-HookRelay-Delivery-Attempt": str(attempt_number),
                "X-HookRelay-Signature": signature,
            }
            allow_http = (
                settings.allow_http_webhooks and settings.environment.lower() != "production"
            )
            result = await deliver_webhook(
                endpoint["url"],
                raw_body,
                request_headers,
                allow_http=allow_http,
                timeout_seconds=settings.delivery_timeout_seconds,
                max_redirects=settings.delivery_max_redirects,
                url_validator=url_validator,
                transport_factory=transport_factory,
            )

    async with session_factory() as session:
        committed, next_status, next_retry_at = await _commit_delivery_outcome(
            session,
            event_id=event_id,
            claim_ts=claim_ts,
            attempt_number=attempt_number,
            retry_count=int(claimed["retry_count"]),
            max_attempts=int(claimed["max_attempts"]),
            retry_base_seconds=settings.retry_base_seconds,
            retry_cap_seconds=settings.retry_cap_seconds,
            request_headers=request_headers,
            result=result,
        )

    if not committed:
        await redis.xack(stream_key, group_name, message_id)
        return "acked_stale_claim"

    outcome = next_status
    if next_status == "retrying" and next_retry_at is not None:
        try:
            await schedule_retry(
                redis,
                settings.redis_retry_zset_key,
                event_id,
                next_retry_at,
            )
            outcome = "retrying_scheduled"
        except (RedisError, OSError) as exc:
            # Postgres holds the authoritative next_retry_at; DB sweep heals ZSET.
            logger.warning(
                "Failed to ZADD retry for event %s (%s); DB sweep will recover",
                event_id,
                type(exc).__name__,
            )
            outcome = "retrying_zadd_failed"

    await redis.xack(stream_key, group_name, message_id)
    return outcome


async def _bounded_process_message(
    *,
    semaphore: asyncio.Semaphore,
    redis: Redis,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    stream_key: str,
    group_name: str,
    msg_id: str,
    msg_fields: dict[str, Any],
    url_validator: URLValidator | None = None,
    transport_factory: TransportFactory | None = None,
) -> None:
    async with semaphore:
        try:
            outcome = await process_stream_message(
                redis=redis,
                session_factory=session_factory,
                settings=settings,
                stream_key=stream_key,
                group_name=group_name,
                message_id=msg_id,
                fields=msg_fields,
                url_validator=url_validator,
                transport_factory=transport_factory,
            )
            logger.info("Processed message %s: %s", msg_id, outcome)
        except Exception as exc:  # noqa: BLE001
            logger.exception(
                "Unhandled error processing message %s: %s",
                msg_id,
                type(exc).__name__,
            )


async def run_consumer_loop(
    *,
    redis: Redis,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    stop_event: asyncio.Event | None = None,
    consumer_id: str | None = None,
    semaphore: asyncio.Semaphore | None = None,
    url_validator: URLValidator | None = None,
    transport_factory: TransportFactory | None = None,
) -> None:
    """Continuously read and deliver events via blocking XREADGROUP."""
    stream_key = settings.redis_stream_key
    group_name = settings.redis_consumer_group
    active_consumer = consumer_id or build_consumer_id()
    active_semaphore = semaphore or asyncio.Semaphore(settings.worker_max_concurrency)
    shutdown = stop_event or asyncio.Event()

    await ensure_consumer_group(redis, stream_key, group_name)
    logger.info(
        "Worker consumer started (stream=%s, group=%s, consumer=%s)",
        stream_key,
        group_name,
        active_consumer,
    )

    in_flight: set[asyncio.Task[None]] = set()
    try:
        while not shutdown.is_set():
            try:
                entries = await redis.xreadgroup(
                    groupname=group_name,
                    consumername=active_consumer,
                    streams={stream_key: ">"},
                    count=10,
                    block=settings.worker_block_ms,
                )
            except (RedisError, OSError) as exc:
                logger.warning("Redis XREADGROUP error (%s); retrying shortly", type(exc).__name__)
                with suppress(TimeoutError):
                    await asyncio.wait_for(shutdown.wait(), timeout=2.0)
                continue

            if not entries:
                continue

            for _stream_name, messages in entries:
                for msg_id, msg_fields in messages:
                    task = asyncio.create_task(
                        _bounded_process_message(
                            semaphore=active_semaphore,
                            redis=redis,
                            session_factory=session_factory,
                            settings=settings,
                            stream_key=stream_key,
                            group_name=group_name,
                            msg_id=msg_id,
                            msg_fields=msg_fields,
                            url_validator=url_validator,
                            transport_factory=transport_factory,
                        )
                    )
                    in_flight.add(task)
                    task.add_done_callback(in_flight.discard)
    finally:
        if in_flight:
            await asyncio.gather(*in_flight, return_exceptions=True)
        logger.info("Worker consumer stopped (consumer=%s)", active_consumer)


async def run_xautoclaim_loop(
    *,
    redis: Redis,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    stop_event: asyncio.Event | None = None,
    consumer_id: str | None = None,
    semaphore: asyncio.Semaphore | None = None,
    url_validator: URLValidator | None = None,
    transport_factory: TransportFactory | None = None,
) -> None:
    """Periodically reclaim idle PEL entries via XAUTOCLAIM and reprocess them."""
    stream_key = settings.redis_stream_key
    group_name = settings.redis_consumer_group
    active_consumer = consumer_id or build_consumer_id()
    active_semaphore = semaphore or asyncio.Semaphore(settings.worker_max_concurrency)
    shutdown = stop_event or asyncio.Event()
    interval = settings.xautoclaim_interval_seconds

    logger.info(
        "XAUTOCLAIM loop started (stream=%s, group=%s, consumer=%s, idle_ms=%d, interval=%.2fs)",
        stream_key,
        group_name,
        active_consumer,
        settings.xautoclaim_idle_ms,
        interval,
    )

    in_flight: set[asyncio.Task[None]] = set()
    try:
        while not shutdown.is_set():
            try:
                await asyncio.wait_for(shutdown.wait(), timeout=interval)
                break
            except TimeoutError:
                pass

            try:
                messages = await reclaim_pending_messages(
                    redis,
                    stream_key=stream_key,
                    group_name=group_name,
                    consumer_id=active_consumer,
                    min_idle_ms=settings.xautoclaim_idle_ms,
                    count=10,
                )
            except (RedisError, OSError) as exc:
                logger.warning("Redis XAUTOCLAIM error (%s)", type(exc).__name__)
                continue

            if not messages:
                continue

            logger.info("XAUTOCLAIM reclaimed %d idle message(s)", len(messages))
            for msg_id, msg_fields in messages:
                task = asyncio.create_task(
                    _bounded_process_message(
                        semaphore=active_semaphore,
                        redis=redis,
                        session_factory=session_factory,
                        settings=settings,
                        stream_key=stream_key,
                        group_name=group_name,
                        msg_id=msg_id,
                        msg_fields=msg_fields,
                        url_validator=url_validator,
                        transport_factory=transport_factory,
                    )
                )
                in_flight.add(task)
                task.add_done_callback(in_flight.discard)
    finally:
        if in_flight:
            await asyncio.gather(*in_flight, return_exceptions=True)
        logger.info("XAUTOCLAIM loop stopped (consumer=%s)", active_consumer)


async def run_worker(
    *,
    redis: Redis,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    stop_event: asyncio.Event | None = None,
    consumer_id: str | None = None,
    url_validator: URLValidator | None = None,
    transport_factory: TransportFactory | None = None,
) -> None:
    """Run all worker loops: consumer, retry mover, XAUTOCLAIM, and DB sweep."""
    shutdown = stop_event or asyncio.Event()
    active_consumer = consumer_id or build_consumer_id()
    semaphore = asyncio.Semaphore(settings.worker_max_concurrency)

    await ensure_consumer_group(redis, settings.redis_stream_key, settings.redis_consumer_group)

    tasks = [
        asyncio.create_task(
            run_consumer_loop(
                redis=redis,
                session_factory=session_factory,
                settings=settings,
                stop_event=shutdown,
                consumer_id=active_consumer,
                semaphore=semaphore,
                url_validator=url_validator,
                transport_factory=transport_factory,
            ),
            name="hookrelay-consumer",
        ),
        asyncio.create_task(
            run_retry_mover_loop(
                redis=redis,
                settings=settings,
                stop_event=shutdown,
            ),
            name="hookrelay-retry-mover",
        ),
        asyncio.create_task(
            run_xautoclaim_loop(
                redis=redis,
                session_factory=session_factory,
                settings=settings,
                stop_event=shutdown,
                consumer_id=active_consumer,
                semaphore=semaphore,
                url_validator=url_validator,
                transport_factory=transport_factory,
            ),
            name="hookrelay-xautoclaim",
        ),
        asyncio.create_task(
            run_recovery_sweep_loop(
                redis=redis,
                session_factory=session_factory,
                settings=settings,
                stop_event=shutdown,
            ),
            name="hookrelay-recovery-sweep",
        ),
    ]

    try:
        await asyncio.gather(*tasks)
    finally:
        shutdown.set()
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
