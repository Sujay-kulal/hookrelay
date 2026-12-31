from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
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
from app.core.rate_limit import close_redis_client
from app.db.session import get_db, get_engine


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    """Manage startup and graceful shutdown of shared database and Redis resources."""
    try:
        yield
    finally:
        await close_redis_client()
        if get_engine.cache_info().currsize > 0:
            await get_engine().dispose()


app = FastAPI(
    title="HookRelay API",
    version="0.1.0",
    lifespan=lifespan,
)
app.include_router(v1_router, prefix="/api/v1")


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
