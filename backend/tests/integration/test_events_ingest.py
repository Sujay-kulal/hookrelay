import asyncio
import time
from collections.abc import AsyncGenerator
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.api.deps import get_redis
from app.core.config import Settings, get_settings
from app.core.rate_limit import get_redis_client
from app.core.security import (
    encrypt_secret,
    generate_api_key,
    generate_signing_secret,
    hash_password,
)
from app.db.session import get_db
from app.main import app
from app.models.api_key import APIKey
from app.models.endpoint import Endpoint
from app.models.event import Event
from app.models.user import User


async def _setup_user_key_endpoint(
    client: AsyncClient,
    prefix: str,
    *,
    rate_limit_per_min: int = 60,
) -> tuple[str, str, str]:
    email = f"{prefix}_{uuid4().hex[:8]}@example.com"
    password = "strong-password-123"
    reg = await client.post("/api/v1/auth/register", json={"email": email, "password": password})
    assert reg.status_code == 201
    login = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200
    token = login.json()["access_token"]
    jwt_headers = {"Authorization": f"Bearer {token}"}

    key_resp = await client.post(
        "/api/v1/api-keys",
        headers=jwt_headers,
        json={"name": f"{prefix}-key", "rate_limit_per_min": rate_limit_per_min},
    )
    assert key_resp.status_code == 201
    raw_api_key = key_resp.json()["api_key"]

    ep_resp = await client.post(
        "/api/v1/endpoints",
        headers=jwt_headers,
        json={"url": "https://93.184.216.34/webhooks"},
    )
    assert ep_resp.status_code == 201
    endpoint_id = ep_resp.json()["id"]
    return token, raw_api_key, endpoint_id


class _NoopRedis:
    """Test double isolating non-rate-limit ingest tests from Redis command quotas."""

    def __init__(self) -> None:
        self.enqueued: list[tuple[str, dict[str, str], int | None, bool]] = []

    def pipeline(self, transaction: bool = True) -> "_NoopPipeline":
        return _NoopPipeline()

    async def xadd(
        self,
        stream: str,
        fields: dict[str, str],
        maxlen: int | None = None,
        approximate: bool = True,
    ) -> str:
        self.enqueued.append((stream, fields, maxlen, approximate))
        return f"{len(self.enqueued)}-0"


class _NoopPipeline:
    async def __aenter__(self) -> "_NoopPipeline":
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None

    def incr(self, _key: str) -> None:
        return None

    def expire(self, _key: str, _seconds: int, nx: bool = False) -> None:
        return None

    async def execute(self) -> list[object]:
        return [1, True]


async def test_ingest_requires_valid_active_api_key(client: AsyncClient) -> None:
    app.dependency_overrides[get_redis] = lambda: _NoopRedis()
    try:
        token, raw_key, endpoint_id = await _setup_user_key_endpoint(client, "auth_ev")
        body = {
            "endpoint_id": endpoint_id,
            "event_type": "invoice.paid",
            "payload": {"invoice_id": "inv_1"},
        }

        missing = await client.post("/api/v1/events", json=body)
        assert missing.status_code == 401
        assert missing.json() == {"detail": "Invalid or revoked API key"}

        invalid = await client.post(
            "/api/v1/events",
            headers={"X-API-Key": "hr_live_invalid"},
            json=body,
        )
        assert invalid.status_code == 401

        keys = await client.get(
            "/api/v1/api-keys",
            headers={"Authorization": f"Bearer {token}"},
        )
        key_id = keys.json()[0]["id"]
        revoke = await client.delete(
            f"/api/v1/api-keys/{key_id}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert revoke.status_code == 204

        revoked = await client.post(
            "/api/v1/events",
            headers={"X-API-Key": raw_key},
            json=body,
        )
        assert revoked.status_code == 401
    finally:
        app.dependency_overrides.pop(get_redis, None)


async def test_ingest_rejects_missing_other_user_inactive_and_deleted_endpoint(
    client: AsyncClient,
) -> None:
    app.dependency_overrides[get_redis] = lambda: _NoopRedis()
    try:
        token_a, raw_key_a, endpoint_a = await _setup_user_key_endpoint(client, "ep_own_a")
        _, _, endpoint_b = await _setup_user_key_endpoint(client, "ep_own_b")
        api_headers = {"X-API-Key": raw_key_a}
        jwt_headers = {"Authorization": f"Bearer {token_a}"}

        missing = await client.post(
            "/api/v1/events",
            headers=api_headers,
            json={"endpoint_id": str(uuid4()), "event_type": "x", "payload": {}},
        )
        assert missing.status_code == 404

        other = await client.post(
            "/api/v1/events",
            headers=api_headers,
            json={"endpoint_id": endpoint_b, "event_type": "x", "payload": {}},
        )
        assert other.status_code == 404

        pause = await client.patch(
            f"/api/v1/endpoints/{endpoint_a}",
            headers=jwt_headers,
            json={"is_active": False},
        )
        assert pause.status_code == 200
        paused = await client.post(
            "/api/v1/events",
            headers=api_headers,
            json={"endpoint_id": endpoint_a, "event_type": "x", "payload": {}},
        )
        assert paused.status_code == 404

        resume = await client.patch(
            f"/api/v1/endpoints/{endpoint_a}",
            headers=jwt_headers,
            json={"is_active": True},
        )
        assert resume.status_code == 200
        delete_ep = await client.delete(f"/api/v1/endpoints/{endpoint_a}", headers=jwt_headers)
        assert delete_ep.status_code == 204
        deleted = await client.post(
            "/api/v1/events",
            headers=api_headers,
            json={"endpoint_id": endpoint_a, "event_type": "x", "payload": {}},
        )
        assert deleted.status_code == 404
    finally:
        app.dependency_overrides.pop(get_redis, None)


async def test_ingest_persists_event_and_deduplicates_idempotency_key(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    fake_redis = _NoopRedis()
    app.dependency_overrides[get_redis] = lambda: fake_redis
    try:
        _, raw_key, endpoint_id = await _setup_user_key_endpoint(client, "ingest")
        _, raw_key_other, endpoint_other = await _setup_user_key_endpoint(client, "ingest_b")
        idem = f"evt_{uuid4().hex[:12]}"
        body = {
            "endpoint_id": endpoint_id,
            "event_type": "invoice.paid",
            "payload": {"invoice_id": "inv_99", "amount_cents": 2500},
        }

        first = await client.post(
            "/api/v1/events",
            headers={"X-API-Key": raw_key, "Idempotency-Key": idem},
            json=body,
        )
        assert first.status_code == 202
        first_data = first.json()
        assert first_data["status"] == "pending"
        assert first_data["idempotency_key"] == idem
        assert first_data["deduplicated"] is False

        second = await client.post(
            "/api/v1/events",
            headers={"X-API-Key": raw_key, "Idempotency-Key": idem},
            json=body,
        )
        assert second.status_code == 200
        second_data = second.json()
        assert second_data["id"] == first_data["id"]
        assert second_data["deduplicated"] is True

        # Idempotency key is scoped per user
        other_user = await client.post(
            "/api/v1/events",
            headers={"X-API-Key": raw_key_other, "Idempotency-Key": idem},
            json={"endpoint_id": endpoint_other, "event_type": "invoice.paid", "payload": {}},
        )
        assert other_user.status_code == 202
        assert other_user.json()["id"] != first_data["id"]

        # Blank Idempotency-Key treated as omitted; over-long rejected
        blank = await client.post(
            "/api/v1/events",
            headers={"X-API-Key": raw_key, "Idempotency-Key": "   "},
            json=body,
        )
        assert blank.status_code == 202
        assert blank.json()["idempotency_key"] is None

        too_long = await client.post(
            "/api/v1/events",
            headers={"X-API-Key": raw_key, "Idempotency-Key": "k" * 256},
            json=body,
        )
        assert too_long.status_code == 422

        oversized = await client.post(
            "/api/v1/events",
            headers={"X-API-Key": raw_key},
            json={
                "endpoint_id": endpoint_id,
                "event_type": "invoice.paid",
                "payload": {"blob": "x" * 270_000},
            },
        )
        assert oversized.status_code == 422

        row = (
            await db_session.execute(select(Event).where(Event.id == UUID(first_data["id"])))
        ).scalar_one()
        assert row.status == "pending"
        assert row.retry_count == 0
        assert row.total_attempts == 0
        assert row.max_attempts == 8

        # XADD called only for the 3 newly inserted events, never the 200 duplicate.
        enqueued_ids = [fields["event_id"] for _s, fields, _m, _a in fake_redis.enqueued]
        assert enqueued_ids == [
            first_data["id"],
            other_user.json()["id"],
            blank.json()["id"],
        ]
    finally:
        app.dependency_overrides.pop(get_redis, None)


@pytest.mark.asyncio
async def test_concurrent_duplicate_events_insert_only_once(async_engine: AsyncEngine) -> None:
    """Fire 10 truly concurrent PostgreSQL transactions with the same Idempotency-Key."""
    from app.core.config import get_settings

    session_factory = async_sessionmaker(bind=async_engine, expire_on_commit=False)
    user_id: UUID | None = None
    endpoint_id: UUID | None = None

    async with session_factory() as setup_db:
        user = User(
            email=f"conc_{uuid4().hex[:10]}@example.com",
            password_hash=hash_password("strong-password-123"),
        )
        setup_db.add(user)
        await setup_db.flush()
        user_id = user.id

        raw_key, key_prefix, key_hash = generate_api_key()
        api_key = APIKey(
            user_id=user.id,
            name="concurrent-key",
            key_prefix=key_prefix,
            key_hash=key_hash,
            rate_limit_per_min=100,
        )
        endpoint = Endpoint(
            user_id=user.id,
            url="https://93.184.216.34/webhooks",
            description="Concurrent test",
            signing_secret_enc=encrypt_secret(generate_signing_secret(), get_settings().fernet_key),
            is_active=True,
        )
        setup_db.add_all([api_key, endpoint])
        await setup_db.commit()
        endpoint_id = endpoint.id

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_redis] = lambda: _NoopRedis()
    idem_key = f"conc_evt_{uuid4().hex[:12]}"
    payload = {
        "endpoint_id": str(endpoint_id),
        "event_type": "order.created",
        "payload": {"order_id": "ord_42"},
    }

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
            responses = await asyncio.gather(
                *[
                    ac.post(
                        "/api/v1/events",
                        headers={"X-API-Key": raw_key, "Idempotency-Key": idem_key},
                        json=payload,
                    )
                    for _ in range(10)
                ]
            )

        statuses = [r.status_code for r in responses]
        bodies = [r.json() for r in responses]
        unique_ids = {b["id"] for b in bodies}

        assert statuses.count(202) == 1, f"Expected 1 x 202, got {statuses}"
        assert statuses.count(200) == 9, f"Expected 9 x 200, got {statuses}"
        assert len(unique_ids) == 1
        assert sum(1 for b in bodies if b["deduplicated"] is False) == 1
        assert sum(1 for b in bodies if b["deduplicated"] is True) == 9

        async with session_factory() as verify_db:
            row_count = (
                await verify_db.execute(
                    select(func.count(Event.id)).where(
                        Event.user_id == user_id,
                        Event.idempotency_key == idem_key,
                    )
                )
            ).scalar_one()
        assert row_count == 1
    finally:
        app.dependency_overrides.clear()
        if user_id is not None:
            async with session_factory() as cleanup_db:
                await cleanup_db.execute(delete(Event).where(Event.user_id == user_id))
                if endpoint_id is not None:
                    await cleanup_db.execute(delete(Endpoint).where(Endpoint.id == endpoint_id))
                await cleanup_db.execute(delete(APIKey).where(APIKey.user_id == user_id))
                await cleanup_db.execute(delete(User).where(User.id == user_id))
                await cleanup_db.commit()


async def test_rate_limiting_live_redis_and_xadd(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    """Verify real Upstash Redis rate limiting returns 429 + Retry-After and XADDs new events."""
    token, raw_key, endpoint_id = await _setup_user_key_endpoint(
        client,
        "rl_live",
        rate_limit_per_min=3,
    )
    keys_resp = await client.get(
        "/api/v1/api-keys",
        headers={"Authorization": f"Bearer {token}"},
    )
    api_key_id = keys_resp.json()[0]["id"]

    test_stream = f"hookrelay:test_ingest:{uuid4().hex[:8]}"
    base_settings = get_settings()
    test_settings = Settings(
        database_url=base_settings.database_url,
        redis_url=base_settings.redis_url,
        jwt_secret_key=base_settings.jwt_secret_key,
        fernet_key=base_settings.fernet_key,
        redis_stream_key=test_stream,
    )
    app.dependency_overrides[get_settings] = lambda: test_settings
    redis = get_redis_client()

    try:
        seconds_left = 60 - (time.time() % 60)
        if seconds_left < 15:
            await asyncio.sleep(seconds_left + 0.5)

        responses = []
        for idx in range(5):
            resp = await client.post(
                "/api/v1/events",
                headers={"X-API-Key": raw_key},
                json={
                    "endpoint_id": endpoint_id,
                    "event_type": "payment.succeeded",
                    "payload": {"seq": idx},
                },
            )
            responses.append(resp)

        assert [r.status_code for r in responses] == [202, 202, 202, 429, 429]
        for limited in responses[3:]:
            assert limited.json() == {"detail": "Rate limit exceeded"}
            retry_after = int(limited.headers["Retry-After"])
            assert 1 <= retry_after <= 60

        stream_len = await redis.xlen(test_stream)
        assert stream_len == 3
        print(
            f"\nLive rate-limit statuses: {[r.status_code for r in responses]}, "
            f"Retry-After: {[r.headers.get('Retry-After') for r in responses[3:]]}, "
            f"xadd_stream_len={stream_len}"
        )
    finally:
        app.dependency_overrides.pop(get_settings, None)
        await redis.delete(test_stream)
        rl_keys = [k async for k in redis.scan_iter(match=f"hookrelay:rl:{api_key_id}:*")]
        if rl_keys:
            await redis.delete(*rl_keys)
