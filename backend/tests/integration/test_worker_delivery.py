import json
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.core.config import get_settings
from app.core.security import (
    encrypt_secret,
    generate_signing_secret,
    hash_password,
    verify_webhook_signature,
)
from app.models.delivery_attempt import DeliveryAttempt
from app.models.endpoint import Endpoint
from app.models.event import Event
from app.models.user import User
from app.worker.consumer import _atomic_claim_event, process_stream_message


class _FakeRedisAck:
    def __init__(self) -> None:
        self.acked: list[tuple[str, str, str]] = []
        self.zset: dict[str, dict[str, float]] = {}

    async def xack(self, stream_key: str, group_name: str, message_id: str) -> int:
        self.acked.append((stream_key, group_name, message_id))
        return 1

    async def zadd(self, key: str, mapping: dict[str, float]) -> int:
        bucket = self.zset.setdefault(key, {})
        bucket.update(mapping)
        return len(mapping)


async def _create_fixture_event(
    session_factory: async_sessionmaker,
    *,
    status: str = "pending",
    updated_at: datetime | None = None,
    deleted_endpoint: bool = False,
) -> tuple[UUID, UUID, UUID, str]:
    settings = get_settings()
    raw_secret = generate_signing_secret()
    async with session_factory() as db:
        user = User(
            email=f"wk_{uuid4().hex[:10]}@example.com",
            password_hash=hash_password("strong-password-123"),
        )
        db.add(user)
        await db.flush()

        endpoint = Endpoint(
            user_id=user.id,
            url="https://hooks.example.com/receiver",
            description="Worker test endpoint",
            signing_secret_enc=encrypt_secret(raw_secret, settings.fernet_key),
            is_active=not deleted_endpoint,
            deleted_at=datetime.now(UTC) if deleted_endpoint else None,
        )
        db.add(endpoint)
        await db.flush()

        event = Event(
            user_id=user.id,
            endpoint_id=endpoint.id,
            event_type="invoice.paid",
            payload={"invoice_id": "inv_123", "amount_cents": 5000},
            status=status,
        )
        if updated_at is not None:
            event.updated_at = updated_at
        db.add(event)
        await db.commit()
        return user.id, endpoint.id, event.id, raw_secret


async def _cleanup_fixture(session_factory: async_sessionmaker, user_id: UUID) -> None:
    async with session_factory() as db:
        ev_ids = (
            await db.execute(select(Event.id).where(Event.user_id == user_id))
        ).scalars().all()
        if ev_ids:
            await db.execute(delete(DeliveryAttempt).where(DeliveryAttempt.event_id.in_(ev_ids)))
        await db.execute(delete(Event).where(Event.user_id == user_id))
        await db.execute(delete(Endpoint).where(Endpoint.user_id == user_id))
        await db.execute(delete(User).where(User.id == user_id))
        await db.commit()


async def test_worker_delivers_signed_webhook_records_attempt_and_xacks(
    async_engine: AsyncEngine,
) -> None:
    settings = get_settings()
    session_factory = async_sessionmaker(bind=async_engine, expire_on_commit=False)
    user_id, _ep_id, event_id, raw_secret = await _create_fixture_event(session_factory)
    fake_redis = _FakeRedisAck()
    captured: dict[str, object] = {}

    async def _validator(url: str, *, allow_http: bool = False) -> list[str]:
        return ["93.184.216.34"]

    def _transport(ip: str) -> httpx.AsyncBaseTransport:
        def _handler(request: httpx.Request) -> httpx.Response:
            captured["ip"] = ip
            captured["body"] = request.content
            captured["headers"] = dict(request.headers)
            return httpx.Response(200, text='{"received":true}')

        return httpx.MockTransport(_handler)

    try:
        outcome = await process_stream_message(
            redis=fake_redis,
            session_factory=session_factory,
            settings=settings,
            stream_key="hookrelay:test",
            group_name="workers",
            message_id="1-0",
            fields={"event_id": str(event_id)},
            url_validator=_validator,
            transport_factory=_transport,
        )
        assert outcome == "delivered"
        assert fake_redis.acked == [("hookrelay:test", "workers", "1-0")]
        assert captured["ip"] == "93.184.216.34"

        body = captured["body"]
        headers = captured["headers"]
        assert isinstance(body, bytes)
        assert isinstance(headers, dict)
        assert json.loads(body) == {"invoice_id": "inv_123", "amount_cents": 5000}
        assert headers["x-hookrelay-event-id"] == str(event_id)
        assert headers["x-hookrelay-delivery-attempt"] == "1"
        assert (
            verify_webhook_signature(body, raw_secret, headers["x-hookrelay-signature"]) is True
        )

        async with session_factory() as db:
            ev = (await db.execute(select(Event).where(Event.id == event_id))).scalar_one()
            assert ev.status == "delivered"
            assert ev.retry_count == 1
            assert ev.total_attempts == 1
            assert ev.last_error is None

            attempts = (
                await db.execute(
                    select(DeliveryAttempt).where(DeliveryAttempt.event_id == event_id)
                )
            ).scalars().all()
            assert len(attempts) == 1
            assert attempts[0].attempt_number == 1
            assert attempts[0].response_status == 200
            assert attempts[0].response_body_snippet == '{"received":true}'
            assert raw_secret not in json.dumps(attempts[0].request_headers)
    finally:
        await _cleanup_fixture(session_factory, user_id)


async def test_worker_xack_rules_active_stale_terminal_and_missing(
    async_engine: AsyncEngine,
) -> None:
    settings = get_settings()
    session_factory = async_sessionmaker(bind=async_engine, expire_on_commit=False)

    # 1. Fresh 'delivering' claim -> MUST NOT XACK
    fresh_user, _ep1, fresh_ev, _s1 = await _create_fixture_event(
        session_factory,
        status="delivering",
        updated_at=datetime.now(UTC),
    )
    # 2. Stale 'delivering' claim (> 60s old) -> reclaims atomically, delivers, XACKs
    stale_user, _ep2, stale_ev, _s2 = await _create_fixture_event(
        session_factory,
        status="delivering",
        updated_at=datetime.now(UTC) - timedelta(seconds=90),
    )
    # 3. Already 'delivered' -> XACKs without re-sending
    done_user, _ep3, done_ev, _s3 = await _create_fixture_event(
        session_factory,
        status="delivered",
    )

    async def _validator(url: str, *, allow_http: bool = False) -> list[str]:
        return ["93.184.216.34"]

    def _ok_transport(_ip: str) -> httpx.AsyncBaseTransport:
        return httpx.MockTransport(lambda req: httpx.Response(200, text="ok"))

    try:
        redis_fresh = _FakeRedisAck()
        assert (
            await process_stream_message(
                redis=redis_fresh,
                session_factory=session_factory,
                settings=settings,
                stream_key="hookrelay:test",
                group_name="workers",
                message_id="10-0",
                fields={"event_id": str(fresh_ev)},
                url_validator=_validator,
                transport_factory=_ok_transport,
            )
            == "skipped_active_claim"
        )
        assert redis_fresh.acked == []

        redis_stale = _FakeRedisAck()
        assert (
            await process_stream_message(
                redis=redis_stale,
                session_factory=session_factory,
                settings=settings,
                stream_key="hookrelay:test",
                group_name="workers",
                message_id="11-0",
                fields={"event_id": str(stale_ev)},
                url_validator=_validator,
                transport_factory=_ok_transport,
            )
            == "delivered"
        )
        assert redis_stale.acked == [("hookrelay:test", "workers", "11-0")]

        redis_done = _FakeRedisAck()
        assert (
            await process_stream_message(
                redis=redis_done,
                session_factory=session_factory,
                settings=settings,
                stream_key="hookrelay:test",
                group_name="workers",
                message_id="12-0",
                fields={"event_id": str(done_ev)},
                url_validator=_validator,
                transport_factory=_ok_transport,
            )
            == "acked_missing_or_terminal"
        )
        assert redis_done.acked == [("hookrelay:test", "workers", "12-0")]

        redis_missing = _FakeRedisAck()
        assert (
            await process_stream_message(
                redis=redis_missing,
                session_factory=session_factory,
                settings=settings,
                stream_key="hookrelay:test",
                group_name="workers",
                message_id="13-0",
                fields={"event_id": str(uuid4())},
                url_validator=_validator,
                transport_factory=_ok_transport,
            )
            == "acked_missing_or_terminal"
        )
        assert redis_missing.acked == [("hookrelay:test", "workers", "13-0")]
    finally:
        await _cleanup_fixture(session_factory, fresh_user)
        await _cleanup_fixture(session_factory, stale_user)
        await _cleanup_fixture(session_factory, done_user)


async def test_worker_failure_records_attempt_and_stale_claim_does_not_overwrite(
    async_engine: AsyncEngine,
) -> None:
    settings = get_settings()
    session_factory = async_sessionmaker(bind=async_engine, expire_on_commit=False)
    user_id, _ep_id, event_id, _secret = await _create_fixture_event(session_factory)
    del_user_id, _del_ep_id, del_event_id, _del_secret = await _create_fixture_event(
        session_factory,
        deleted_endpoint=True,
    )

    async def _validator(url: str, *, allow_http: bool = False) -> list[str]:
        return ["93.184.216.34"]

    def _fail_transport(_ip: str) -> httpx.AsyncBaseTransport:
        return httpx.MockTransport(lambda req: httpx.Response(503, text="service unavailable"))

    try:
        # 1. Non-2xx failure records attempt with status='retrying', next_retry_at set & ZADD called
        redis_fail = _FakeRedisAck()
        assert (
            await process_stream_message(
                redis=redis_fail,
                session_factory=session_factory,
                settings=settings,
                stream_key="hookrelay:test",
                group_name="workers",
                message_id="20-0",
                fields={"event_id": str(event_id)},
                url_validator=_validator,
                transport_factory=_fail_transport,
            )
            == "retrying_scheduled"
        )
        assert redis_fail.acked == [("hookrelay:test", "workers", "20-0")]
        assert str(event_id) in redis_fail.zset.get(settings.redis_retry_zset_key, {})

        async with session_factory() as db:
            ev = (await db.execute(select(Event).where(Event.id == event_id))).scalar_one()
            assert ev.status == "retrying"
            assert ev.next_retry_at is not None
            assert ev.retry_count == 1
            assert ev.total_attempts == 1
            assert ev.last_error == "Receiver returned HTTP 503"

        # 2. Simulate optimistic conflict: re-claim updates updated_at mid-flight
        async def _reclaim_mid_flight(url: str, *, allow_http: bool = False) -> list[str]:
            async with session_factory() as db:
                await _atomic_claim_event(db, event_id, claim_timeout_seconds=0)
            return ["93.184.216.34"]

        redis_stale = _FakeRedisAck()
        assert (
            await process_stream_message(
                redis=redis_stale,
                session_factory=session_factory,
                settings=settings,
                stream_key="hookrelay:test",
                group_name="workers",
                message_id="21-0",
                fields={"event_id": str(event_id)},
                url_validator=_reclaim_mid_flight,
                transport_factory=_fail_transport,
            )
            == "acked_stale_claim"
        )
        assert redis_stale.acked == [("hookrelay:test", "workers", "21-0")]

        async with session_factory() as db:
            attempts = (
                await db.execute(
                    select(DeliveryAttempt).where(DeliveryAttempt.event_id == event_id)
                )
            ).scalars().all()
            assert len(attempts) == 1  # Stale worker did NOT write a conflicting attempt

        # 3. Soft-deleted endpoint records failed attempt without connecting
        redis_del = _FakeRedisAck()
        assert (
            await process_stream_message(
                redis=redis_del,
                session_factory=session_factory,
                settings=settings,
                stream_key="hookrelay:test",
                group_name="workers",
                message_id="22-0",
                fields={"event_id": str(del_event_id)},
                url_validator=_validator,
            )
            == "retrying_scheduled"
        )
        assert redis_del.acked == [("hookrelay:test", "workers", "22-0")]
    finally:
        await _cleanup_fixture(session_factory, user_id)
        await _cleanup_fixture(session_factory, del_user_id)
