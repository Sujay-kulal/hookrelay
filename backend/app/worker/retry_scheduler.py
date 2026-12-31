import asyncio
import logging
import random
import time
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings

logger = logging.getLogger(__name__)

# Atomic Lua script: move candidate event IDs from the retry Sorted Set to the
# delivery Stream only if ZREM succeeds, preventing duplicate enqueues when two
# workers race on the same due retry.
# KEYS[1] = retry ZSET key (hookrelay:retries)
# KEYS[2] = delivery stream key (hookrelay:deliveries)
# ARGV[1] = approximate stream MAXLEN
# ARGV[2..] = candidate event_id strings
MOVE_DUE_RETRIES_LUA = """
local moved = 0
for i = 2, #ARGV do
  if redis.call('ZREM', KEYS[1], ARGV[i]) == 1 then
    redis.call('XADD', KEYS[2], 'MAXLEN', '~', ARGV[1], '*', 'event_id', ARGV[i])
    moved = moved + 1
  end
end
return moved
"""


@dataclass(frozen=True)
class RecoverySweepStats:
    """Counters describing what one DB-to-Redis reconciliation sweep repaired."""

    unscheduled_retrying: int = 0
    exhausted_retrying_dead_lettered: int = 0
    stuck_pending_enqueued: int = 0
    stuck_delivering_enqueued: int = 0
    overdue_retrying_enqueued: int = 0
    future_retrying_healed: int = 0


def calculate_backoff_seconds(
    retry_count: int,
    *,
    base_seconds: float = 60.0,
    cap_seconds: float = 3600.0,
    rng: random.Random | None = None,
) -> float:
    """Return exponential backoff delay with full jitter.

    Formula: uniform(0, min(cap_seconds, base_seconds * 2**(retry_count - 1))).
    """
    if retry_count < 1:
        raise ValueError("retry_count must be >= 1")
    if base_seconds < 0 or cap_seconds < 0:
        raise ValueError("base_seconds and cap_seconds must be >= 0")

    max_delay = min(cap_seconds, base_seconds * (2 ** (retry_count - 1)))
    if max_delay == 0:
        return 0.0
    chooser = rng if rng is not None else random
    return float(chooser.uniform(0.0, max_delay))


async def schedule_retry(
    redis: Redis,
    zset_key: str,
    event_id: UUID | str,
    next_retry_at: datetime,
) -> None:
    """Index a retrying event in the Redis Sorted Set scored by Unix epoch seconds."""
    await redis.zadd(zset_key, {str(event_id): next_retry_at.timestamp()})


async def remove_scheduled_retry(
    redis: Redis,
    zset_key: str,
    event_id: UUID | str,
) -> int:
    """Remove an event ID from the retry Sorted Set if present."""
    return int(await redis.zrem(zset_key, str(event_id)))


async def move_due_retries(
    redis: Redis,
    zset_key: str,
    stream_key: str,
    *,
    now_epoch: float | None = None,
    batch_size: int = 50,
    maxlen: int = 10_000,
) -> int:
    """Move due retry IDs from the Sorted Set to the delivery Stream.

    Issues a single ZRANGEBYSCORE check first; when nothing is due, returns 0
    immediately without invoking Lua to preserve Upstash command budget.
    """
    cutoff = time.time() if now_epoch is None else now_epoch
    due_ids = await redis.zrangebyscore(
        zset_key,
        min="-inf",
        max=cutoff,
        start=0,
        num=batch_size,
    )
    if not due_ids:
        return 0

    candidates = [str(eid) for eid in due_ids]
    script = redis.register_script(MOVE_DUE_RETRIES_LUA)
    moved = await script(
        keys=[zset_key, stream_key],
        args=[str(maxlen), *candidates],
    )
    return int(moved)


async def reclaim_pending_messages(
    redis: Redis,
    *,
    stream_key: str,
    group_name: str,
    consumer_id: str,
    min_idle_ms: int,
    count: int = 10,
) -> list[tuple[str, dict[str, Any]]]:
    """Claim idle PEL messages left by crashed workers using XAUTOCLAIM."""
    raw = await redis.xautoclaim(
        stream_key,
        group_name,
        consumer_id,
        min_idle_time=min_idle_ms,
        start_id="0-0",
        count=count,
    )
    # redis-py returns (next_start_id, messages, deleted_ids) on Redis 7+
    messages: list[tuple[str, dict[str, Any]]] = raw[1]
    if len(raw) >= 3 and raw[2]:
        logger.warning(
            "XAUTOCLAIM encountered %d trimmed/deleted message ID(s) on %s",
            len(raw[2]),
            stream_key,
        )
    return messages


async def _schedule_unscheduled_retrying(
    redis: Redis,
    session: AsyncSession,
    settings: Settings,
    *,
    ref_now: datetime,
    batch_size: int,
) -> tuple[int, int]:
    """Schedule existing 'retrying' rows that have next_retry_at IS NULL.

    Also transitions any such row whose retry_count already reached max_attempts
    directly to 'dead_letter'.
    """
    scheduled_count = 0
    dead_lettered_count = 0

    while True:
        rows = (
            await session.execute(
                text(
                    """
                    SELECT id, retry_count, max_attempts
                    FROM events
                    WHERE status = 'retrying'
                      AND next_retry_at IS NULL
                    ORDER BY updated_at ASC
                    LIMIT :batch_size
                    """
                ),
                {"batch_size": batch_size},
            )
        ).mappings().all()

        if not rows:
            break

        zset_mapping: dict[str, float] = {}
        progressed = 0

        for row in rows:
            event_id = row["id"]
            retry_count = int(row["retry_count"])
            max_attempts = int(row["max_attempts"])

            if retry_count >= max_attempts:
                updated = (
                    await session.execute(
                        text(
                            """
                            UPDATE events
                            SET status = 'dead_letter',
                                next_retry_at = NULL,
                                updated_at = now()
                            WHERE id = :id
                              AND status = 'retrying'
                              AND next_retry_at IS NULL
                            RETURNING id
                            """
                        ),
                        {"id": event_id},
                    )
                ).scalar_one_or_none()
                if updated is not None:
                    dead_lettered_count += 1
                    progressed += 1
                continue

            delay = calculate_backoff_seconds(
                max(1, retry_count),
                base_seconds=settings.retry_base_seconds,
                cap_seconds=settings.retry_cap_seconds,
            )
            scheduled_at = ref_now + timedelta(seconds=delay)
            updated = (
                await session.execute(
                    text(
                        """
                        UPDATE events
                        SET next_retry_at = :next_retry_at,
                            updated_at = now()
                        WHERE id = :id
                          AND status = 'retrying'
                          AND next_retry_at IS NULL
                        RETURNING id
                        """
                    ),
                    {"id": event_id, "next_retry_at": scheduled_at},
                )
            ).scalar_one_or_none()
            if updated is not None:
                zset_mapping[str(event_id)] = scheduled_at.timestamp()
                scheduled_count += 1
                progressed += 1

        await session.commit()
        if zset_mapping:
            await redis.zadd(settings.redis_retry_zset_key, zset_mapping)

        if len(rows) < batch_size or progressed == 0:
            break

    return scheduled_count, dead_lettered_count


async def run_db_recovery_sweep(
    redis: Redis,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    batch_size: int = 100,
    now: datetime | None = None,
) -> RecoverySweepStats:
    """Reconcile PostgreSQL source-of-truth state back into Redis.

    Runs once on worker startup and every 15 minutes (900s) so Neon can
    scale to zero between sweeps while still healing Redis restarts, missed
    XADD/ZADD calls, and legacy 'retrying' rows with next_retry_at = NULL.
    """
    ref_now = now if now is not None else datetime.now(UTC)
    stale_cutoff = ref_now - timedelta(seconds=settings.worker_claim_timeout_seconds)
    stream_key = settings.redis_stream_key
    zset_key = settings.redis_retry_zset_key
    maxlen = settings.redis_stream_maxlen

    async with session_factory() as session:
        # 1. Existing 'retrying' events with next_retry_at IS NULL
        unscheduled_retrying, dead_lettered = await _schedule_unscheduled_retrying(
            redis,
            session,
            settings,
            ref_now=ref_now,
            batch_size=batch_size,
        )

        # 2. Stuck 'pending' events older than claim timeout
        pending_ids = (
            await session.execute(
                text(
                    """
                    SELECT id
                    FROM events
                    WHERE status = 'pending'
                      AND updated_at < :stale_cutoff
                    ORDER BY updated_at ASC
                    LIMIT :batch_size
                    """
                ),
                {"stale_cutoff": stale_cutoff, "batch_size": batch_size},
            )
        ).scalars().all()

        # 3. Stuck 'delivering' events older than claim timeout
        delivering_ids = (
            await session.execute(
                text(
                    """
                    SELECT id
                    FROM events
                    WHERE status = 'delivering'
                      AND updated_at < :stale_cutoff
                    ORDER BY updated_at ASC
                    LIMIT :batch_size
                    """
                ),
                {"stale_cutoff": stale_cutoff, "batch_size": batch_size},
            )
        ).scalars().all()

        # 4. Overdue 'retrying' events (missing from ZSET or mover fell behind)
        overdue_ids = (
            await session.execute(
                text(
                    """
                    SELECT id
                    FROM events
                    WHERE status = 'retrying'
                      AND next_retry_at IS NOT NULL
                      AND next_retry_at <= :ref_now
                    ORDER BY next_retry_at ASC
                    LIMIT :batch_size
                    """
                ),
                {"ref_now": ref_now, "batch_size": batch_size},
            )
        ).scalars().all()

        # 5. Future 'retrying' events (self-heal ZSET after Redis restart/data loss)
        future_rows = (
            await session.execute(
                text(
                    """
                    SELECT id, next_retry_at
                    FROM events
                    WHERE status = 'retrying'
                      AND next_retry_at IS NOT NULL
                      AND next_retry_at > :ref_now
                    ORDER BY next_retry_at ASC
                    LIMIT :batch_size
                    """
                ),
                {"ref_now": ref_now, "batch_size": batch_size},
            )
        ).mappings().all()

    for event_id in pending_ids:
        await redis.xadd(
            stream_key,
            {"event_id": str(event_id)},
            maxlen=maxlen,
            approximate=True,
        )

    for event_id in delivering_ids:
        await redis.xadd(
            stream_key,
            {"event_id": str(event_id)},
            maxlen=maxlen,
            approximate=True,
        )

    for event_id in overdue_ids:
        await redis.zrem(zset_key, str(event_id))
        await redis.xadd(
            stream_key,
            {"event_id": str(event_id)},
            maxlen=maxlen,
            approximate=True,
        )

    if future_rows:
        future_mapping = {
            str(row["id"]): row["next_retry_at"].timestamp() for row in future_rows
        }
        await redis.zadd(zset_key, future_mapping)

    stats = RecoverySweepStats(
        unscheduled_retrying=unscheduled_retrying,
        exhausted_retrying_dead_lettered=dead_lettered,
        stuck_pending_enqueued=len(pending_ids),
        stuck_delivering_enqueued=len(delivering_ids),
        overdue_retrying_enqueued=len(overdue_ids),
        future_retrying_healed=len(future_rows),
    )
    if any(
        (
            stats.unscheduled_retrying,
            stats.exhausted_retrying_dead_lettered,
            stats.stuck_pending_enqueued,
            stats.stuck_delivering_enqueued,
            stats.overdue_retrying_enqueued,
            stats.future_retrying_healed,
        )
    ):
        logger.info("DB recovery sweep repaired state: %s", stats)
    return stats


async def run_retry_mover_loop(
    *,
    redis: Redis,
    settings: Settings,
    stop_event: asyncio.Event | None = None,
) -> None:
    """Poll the Redis retry Sorted Set every 15s and move due IDs to the Stream."""
    shutdown = stop_event or asyncio.Event()
    interval = settings.retry_check_interval_seconds
    logger.info(
        "Retry mover loop started (zset=%s, stream=%s, interval=%.2fs)",
        settings.redis_retry_zset_key,
        settings.redis_stream_key,
        interval,
    )

    while not shutdown.is_set():
        try:
            moved = await move_due_retries(
                redis,
                settings.redis_retry_zset_key,
                settings.redis_stream_key,
                batch_size=settings.retry_batch_size,
                maxlen=settings.redis_stream_maxlen,
            )
            if moved:
                logger.info("Moved %d due retry event(s) to stream", moved)
        except (RedisError, OSError) as exc:
            logger.warning("Retry mover Redis error (%s)", type(exc).__name__)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Unhandled error in retry mover loop: %s", type(exc).__name__)

        with suppress(TimeoutError):
            await asyncio.wait_for(shutdown.wait(), timeout=interval)

    logger.info("Retry mover loop stopped")


async def run_recovery_sweep_loop(
    *,
    redis: Redis,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    stop_event: asyncio.Event | None = None,
) -> None:
    """Run DB-to-Redis reconciliation immediately at startup and every 15 minutes."""
    shutdown = stop_event or asyncio.Event()
    interval = settings.recovery_sweep_interval_seconds
    logger.info("DB recovery sweep loop started (interval=%.2fs)", interval)

    while not shutdown.is_set():
        try:
            await run_db_recovery_sweep(redis, session_factory, settings)
        except Exception as exc:  # noqa: BLE001
            logger.exception("DB recovery sweep failed: %s", type(exc).__name__)

        with suppress(TimeoutError):
            await asyncio.wait_for(shutdown.wait(), timeout=interval)

    logger.info("DB recovery sweep loop stopped")
