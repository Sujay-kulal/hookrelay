import time
from dataclasses import dataclass
from functools import lru_cache
from uuid import UUID

from redis.asyncio import Redis, from_url

RATE_LIMIT_WINDOW_SECONDS = 60


@dataclass(frozen=True)
class RateLimitResult:
    """Outcome of a fixed-window API key rate limit check."""

    allowed: bool
    limit: int
    remaining: int
    retry_after: int


@lru_cache(maxsize=1)
def get_redis_client() -> Redis:
    """Return the cached async Redis client configured for Upstash Redis."""
    from urllib.parse import urlsplit

    from app.core.config import get_settings

    settings = get_settings()
    raw_url = settings.redis_url.strip()
    scheme = urlsplit(raw_url).scheme
    if scheme not in {"redis", "rediss", "unix"}:
        raise ValueError(
            "Invalid REDIS_URL scheme; expected redis://, rediss://, or unix://"
        )
    return from_url(
        raw_url,
        decode_responses=True,
        socket_timeout=5.0,
        socket_connect_timeout=5.0,
    )


async def close_redis_client() -> None:
    """Dispose the cached Redis client if it was initialized."""
    if get_redis_client.cache_info().currsize > 0:
        client = get_redis_client()
        await client.aclose()
        get_redis_client.cache_clear()


async def check_rate_limit(
    redis: Redis,
    api_key_id: UUID,
    limit_per_min: int,
    *,
    window_seconds: int = RATE_LIMIT_WINDOW_SECONDS,
    now_epoch: float | None = None,
) -> RateLimitResult:
    """Enforce an atomic Redis fixed-window rate limit for one API key.

    Uses INCR + EXPIRE NX inside a MULTI/EXEC pipeline so the counter always
    expires at the end of the window without leaving immortal keys on crash.
    """
    current_time = int(time.time() if now_epoch is None else now_epoch)
    window_bucket = current_time // window_seconds
    retry_after = max(1, window_seconds - (current_time % window_seconds))
    redis_key = f"hookrelay:rl:{api_key_id}:{window_bucket}"

    async with redis.pipeline(transaction=True) as pipe:
        pipe.incr(redis_key)
        pipe.expire(redis_key, window_seconds, nx=True)
        results = await pipe.execute()

    count = int(results[0])
    allowed = count <= limit_per_min
    remaining = max(0, limit_per_min - count)
    return RateLimitResult(
        allowed=allowed,
        limit=limit_per_min,
        remaining=remaining,
        retry_after=retry_after,
    )
