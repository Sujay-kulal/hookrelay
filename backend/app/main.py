from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, status
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.router import router as v1_router
from app.db.session import get_db, get_engine


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    """Manage startup and graceful shutdown of shared database resources."""
    try:
        yield
    finally:
        if get_engine.cache_info().currsize > 0:
            await get_engine().dispose()


app = FastAPI(
    title="HookRelay API",
    version="0.1.0",
    lifespan=lifespan,
)
app.include_router(v1_router, prefix="/api/v1")


@app.get("/health", tags=["health"])
async def health_check(db: Annotated[AsyncSession, Depends(get_db)]) -> JSONResponse:
    """Verify PostgreSQL connectivity for liveness/readiness checks."""
    try:
        await db.execute(text("SELECT 1"))
    except (SQLAlchemyError, OSError):
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "degraded", "postgres": "error"},
        )
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={"status": "ok", "postgres": "ok"},
    )
