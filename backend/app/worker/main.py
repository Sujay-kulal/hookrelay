import asyncio
import logging
import signal
from contextlib import suppress

from app.core.config import get_settings
from app.core.rate_limit import create_redis_client
from app.db.session import get_engine, get_session_factory
from app.worker.consumer import run_consumer_loop

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)


async def main() -> None:
    """Standalone worker entrypoint (python -m app.worker.main)."""
    settings = get_settings()
    block_timeout = (settings.worker_block_ms / 1000.0) + 10.0
    redis = create_redis_client(
        settings.redis_url,
        socket_timeout=block_timeout,
        socket_connect_timeout=5.0,
    )
    session_factory = get_session_factory()
    stop_event = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        # Windows event loops do not support add_signal_handler.
        with suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop_event.set)

    try:
        await run_consumer_loop(
            redis=redis,
            session_factory=session_factory,
            settings=settings,
            stop_event=stop_event,
        )
    finally:
        await redis.aclose()
        if get_engine.cache_info().currsize > 0:
            await get_engine().dispose()


if __name__ == "__main__":
    asyncio.run(main())
