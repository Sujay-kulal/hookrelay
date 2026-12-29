import ssl
from collections.abc import AsyncGenerator
from functools import lru_cache
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings

_SUPPORTED_SCHEMES = {"postgres", "postgresql", "postgresql+asyncpg"}
_LIBPQ_ONLY_PARAMS = {
    "sslmode",
    "ssl",
    "channel_binding",
    "sslcert",
    "sslkey",
    "sslrootcert",
    "sslcrl",
    "gssencmode",
}


def build_async_engine_config(database_url: str) -> tuple[str, dict[str, Any]]:
    """Convert a postgresql:// DSN into an asyncpg SQLAlchemy URL and SSL connect_args."""
    raw = database_url.strip()
    if not raw:
        raise ValueError("DATABASE_URL must not be empty")

    parts = urlsplit(raw)
    if parts.scheme not in _SUPPORTED_SCHEMES:
        raise ValueError(f"Unsupported database URL scheme: {parts.scheme}")

    query_pairs = parse_qsl(parts.query, keep_blank_values=True)
    param_map = {k.lower(): v for k, v in query_pairs}
    remaining_params = [(k, v) for k, v in query_pairs if k.lower() not in _LIBPQ_ONLY_PARAMS]

    ssl_mode = param_map.get("sslmode", "").lower()
    ssl_flag = param_map.get("ssl", "").lower()

    connect_args: dict[str, Any] = {}
    if ssl_mode == "disable" or ssl_flag in {"disable", "false", "0"}:
        connect_args["ssl"] = False
    elif ssl_mode in {"allow", "prefer"}:
        connect_args["ssl"] = ssl_mode
    elif ssl_mode == "verify-ca":
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        connect_args["ssl"] = ctx
    else:
        connect_args["ssl"] = ssl.create_default_context()

    async_url = urlunsplit(
        (
            "postgresql+asyncpg",
            parts.netloc,
            parts.path,
            urlencode(remaining_params),
            parts.fragment,
        )
    )
    return async_url, connect_args


@lru_cache(maxsize=1)
def get_engine() -> AsyncEngine:
    """Return the cached async SQLAlchemy engine configured for Neon PostgreSQL."""
    settings = get_settings()
    async_url, connect_args = build_async_engine_config(settings.database_url)
    return create_async_engine(
        async_url,
        connect_args=connect_args,
        pool_pre_ping=True,
        pool_recycle=300,
        pool_size=5,
        max_overflow=5,
    )


@lru_cache(maxsize=1)
def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Return the cached async session factory."""
    return async_sessionmaker(
        bind=get_engine(),
        class_=AsyncSession,
        expire_on_commit=False,
    )


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency yielding an async database session."""
    session_factory = get_session_factory()
    async with session_factory() as session:
        yield session
