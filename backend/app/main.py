import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress
from typing import Annotated

from fastapi import Depends, FastAPI, status
from fastapi.responses import JSONResponse
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_redis
from app.api.v1.router import router as v1_router
from app.core.config import get_settings
from app.core.rate_limit import close_redis_client, create_redis_client
from app.db.session import get_db, get_engine, get_session_factory
from app.worker.consumer import run_worker


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    """Manage startup and graceful shutdown of shared DB, Redis, and optional worker."""
    settings = get_settings()
    stop_event: asyncio.Event | None = None
    worker_task: asyncio.Task[None] | None = None
    worker_redis: Redis | None = None

    if settings.run_embedded_worker:
        stop_event = asyncio.Event()
        block_timeout = (settings.worker_block_ms / 1000.0) + 10.0
        worker_redis = create_redis_client(
            settings.redis_url,
            socket_timeout=block_timeout,
            socket_connect_timeout=5.0,
        )
        worker_task = asyncio.create_task(
            run_worker(
                redis=worker_redis,
                session_factory=get_session_factory(),
                settings=settings,
                stop_event=stop_event,
            )
        )

    try:
        yield
    finally:
        if stop_event is not None:
            stop_event.set()
        if worker_task is not None:
            worker_task.cancel()
            with suppress(asyncio.CancelledError):
                await worker_task
        if worker_redis is not None:
            await worker_redis.aclose()
        await close_redis_client()
        if get_engine.cache_info().currsize > 0:
            await get_engine().dispose()


app = FastAPI(
    title="HookRelay API",
    version="0.1.0",
    lifespan=lifespan,
)
app.include_router(v1_router, prefix="/api/v1")


@app.get("/livez", tags=["health"])
async def liveness_check() -> dict[str, str]:
    """Lightweight liveness probe with no PostgreSQL or Redis calls."""
    return {"status": "ok"}


@app.get("/health", tags=["health"])
async def health_check(
    db: Annotated[AsyncSession, Depends(get_db)],
    redis: Annotated[Redis, Depends(get_redis)],
) -> JSONResponse:
    """Verify PostgreSQL and Redis connectivity for liveness/readiness checks."""
    postgres_status = "ok"
    redis_status = "ok"

    try:
        await db.execute(text("SELECT 1"))
    except (SQLAlchemyError, OSError):
        postgres_status = "error"

    try:
        await redis.ping()
    except (RedisError, OSError):
        redis_status = "error"

    healthy = postgres_status == "ok" and redis_status == "ok"
    return JSONResponse(
        status_code=status.HTTP_200_OK if healthy else status.HTTP_503_SERVICE_UNAVAILABLE,
        content={
            "status": "ok" if healthy else "degraded",
            "postgres": postgres_status,
            "redis": redis_status,
        },
    )
