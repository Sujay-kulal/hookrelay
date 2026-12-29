from uuid import UUID, uuid4

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_api_key
from app.models.api_key import APIKey


async def _register_and_login(client: AsyncClient, prefix: str) -> str:
    email = f"{prefix}_{uuid4().hex[:8]}@example.com"
    password = "strong-password-123"
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password},
    )
    assert reg.status_code == 201
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert login.status_code == 200
    return login.json()["access_token"]


async def test_api_keys_require_valid_bearer_token(client: AsyncClient) -> None:
    assert (await client.get("/api/v1/api-keys")).status_code == 401
    assert (
        await client.post("/api/v1/api-keys", json={"name": "test"})
    ).status_code == 401
    assert (await client.delete(f"/api/v1/api-keys/{uuid4()}")).status_code == 401
    assert (
        await client.get(
            "/api/v1/api-keys",
            headers={"Authorization": "Bearer invalid.jwt.token"},
        )
    ).status_code == 401


async def test_create_list_and_revoke_api_key(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    token = await _register_and_login(client, "keys")
    headers = {"Authorization": f"Bearer {token}"}

    created = await client.post(
        "/api/v1/api-keys",
        headers=headers,
        json={"name": "prod-backend", "rate_limit_per_min": 120},
    )
    assert created.status_code == 201
    payload = created.json()
    raw_key = payload["api_key"]
    assert raw_key.startswith("hr_live_")
    assert len(raw_key) == 40
    assert payload["name"] == "prod-backend"
    assert payload["key_prefix"] == raw_key[:12]
    assert payload["rate_limit_per_min"] == 120
    assert "key_hash" not in payload

    result = await db_session.execute(select(APIKey).where(APIKey.id == UUID(payload["id"])))
    db_key = result.scalar_one()
    assert db_key.key_hash == hash_api_key(raw_key)
    assert db_key.key_hash != raw_key
    assert db_key.revoked_at is None

    listed = await client.get("/api/v1/api-keys", headers=headers)
    assert listed.status_code == 200
    items = listed.json()
    assert len(items) == 1
    assert items[0]["id"] == payload["id"]
    assert items[0]["key_prefix"] == payload["key_prefix"]
    assert items[0]["revoked_at"] is None
    assert "api_key" not in items[0]
    assert "key_hash" not in items[0]

    revoked = await client.delete(f"/api/v1/api-keys/{payload['id']}", headers=headers)
    assert revoked.status_code == 204

    await db_session.refresh(db_key)
    assert db_key.revoked_at is not None

    listed_after = await client.get("/api/v1/api-keys", headers=headers)
    assert listed_after.status_code == 200
    assert listed_after.json()[0]["revoked_at"] is not None


async def test_api_key_isolation_across_users(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    token_a = await _register_and_login(client, "user_a")
    token_b = await _register_and_login(client, "user_b")

    create_a = await client.post(
        "/api/v1/api-keys",
        headers={"Authorization": f"Bearer {token_a}"},
        json={"name": "alice-key"},
    )
    assert create_a.status_code == 201
    key_id = create_a.json()["id"]

    list_b = await client.get(
        "/api/v1/api-keys",
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert list_b.status_code == 200
    assert list_b.json() == []

    delete_b = await client.delete(
        f"/api/v1/api-keys/{key_id}",
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert delete_b.status_code == 404

    result = await db_session.execute(select(APIKey).where(APIKey.id == UUID(key_id)))
    assert result.scalar_one().revoked_at is None


async def test_create_api_key_rejects_invalid_input(client: AsyncClient) -> None:
    token = await _register_and_login(client, "bad_key")
    headers = {"Authorization": f"Bearer {token}"}

    blank_name = await client.post(
        "/api/v1/api-keys",
        headers=headers,
        json={"name": "   ", "rate_limit_per_min": 60},
    )
    assert blank_name.status_code == 422

    bad_rate = await client.post(
        "/api/v1/api-keys",
        headers=headers,
        json={"name": "valid-name", "rate_limit_per_min": 0},
    )
    assert bad_rate.status_code == 422
