from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import decrypt_secret
from app.models.endpoint import Endpoint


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


@pytest.fixture(autouse=True)
def _mock_public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _fake_validate(url: str, *, allow_http: bool = False, resolver=None) -> list[str]:
        from app.core.ssrf import validate_endpoint_url

        def _public_resolver(_host: str, port: int, type: int = 0):  # noqa: A002
            import socket

            return [(socket.AF_INET, type, 0, "", ("93.184.216.34", port))]

        return validate_endpoint_url(url, allow_http=allow_http, resolver=_public_resolver)

    monkeypatch.setattr("app.api.v1.endpoints.validate_endpoint_url_async", _fake_validate)


async def test_endpoints_require_valid_jwt(client: AsyncClient) -> None:
    assert (await client.get("/api/v1/endpoints")).status_code == 401
    assert (
        await client.post("/api/v1/endpoints", json={"url": "https://hooks.example.com/hook"})
    ).status_code == 401
    assert (
        await client.patch(f"/api/v1/endpoints/{uuid4()}", json={"is_active": False})
    ).status_code == 401
    assert (await client.delete(f"/api/v1/endpoints/{uuid4()}")).status_code == 401


async def test_create_list_update_and_soft_delete_endpoint(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    token = await _register_and_login(client, "ep")
    headers = {"Authorization": f"Bearer {token}"}

    created = await client.post(
        "/api/v1/endpoints",
        headers=headers,
        json={"url": "https://hooks.example.com/billing", "description": "Billing hook"},
    )
    assert created.status_code == 201
    data = created.json()
    raw_secret = data["signing_secret"]
    assert raw_secret.startswith("whsec_")
    assert data["is_active"] is True
    assert "signing_secret_enc" not in data

    result = await db_session.execute(select(Endpoint).where(Endpoint.id == UUID(data["id"])))
    db_ep = result.scalar_one()
    assert db_ep.signing_secret_enc != raw_secret
    assert decrypt_secret(db_ep.signing_secret_enc, get_settings().fernet_key) == raw_secret
    assert db_ep.deleted_at is None

    listed = await client.get("/api/v1/endpoints", headers=headers)
    assert listed.status_code == 200
    items = listed.json()
    assert len(items) == 1
    assert items[0]["id"] == data["id"]
    assert "signing_secret" not in items[0]
    assert "signing_secret_enc" not in items[0]

    patched = await client.patch(
        f"/api/v1/endpoints/{data['id']}",
        headers=headers,
        json={"description": "Updated hook", "is_active": False},
    )
    assert patched.status_code == 200
    assert patched.json()["description"] == "Updated hook"
    assert patched.json()["is_active"] is False

    bad_null = await client.patch(
        f"/api/v1/endpoints/{data['id']}",
        headers=headers,
        json={"url": None},
    )
    assert bad_null.status_code == 422

    deleted = await client.delete(f"/api/v1/endpoints/{data['id']}", headers=headers)
    assert deleted.status_code == 204

    await db_session.refresh(db_ep)
    assert db_ep.deleted_at is not None
    assert db_ep.is_active is False

    listed_after = await client.get("/api/v1/endpoints", headers=headers)
    assert listed_after.status_code == 200
    assert listed_after.json() == []

    assert (
        await client.patch(
            f"/api/v1/endpoints/{data['id']}",
            headers=headers,
            json={"is_active": True},
        )
    ).status_code == 404
    assert (
        await client.delete(f"/api/v1/endpoints/{data['id']}", headers=headers)
    ).status_code == 404


async def test_endpoint_ssrf_blocked_on_create_and_patch(client: AsyncClient) -> None:
    token = await _register_and_login(client, "ssrf")
    headers = {"Authorization": f"Bearer {token}"}

    blocked_urls = [
        "http://hooks.example.com/hook",
        "https://127.0.0.1/hook",
        "https://169.254.169.254/latest/meta-data/",
        "https://localhost/hook",
        "https://10.0.0.5/hook",
        "https://[::1]/hook",
    ]
    for bad_url in blocked_urls:
        resp = await client.post(
            "/api/v1/endpoints",
            headers=headers,
            json={"url": bad_url},
        )
        assert resp.status_code == 422, f"Expected 422 for {bad_url}, got {resp.status_code}"
        assert resp.json() == {"detail": "Endpoint URL blocked by SSRF policy"}

    valid = await client.post(
        "/api/v1/endpoints",
        headers=headers,
        json={"url": "https://hooks.example.com/ok"},
    )
    assert valid.status_code == 201
    ep_id = valid.json()["id"]

    patch_blocked = await client.patch(
        f"/api/v1/endpoints/{ep_id}",
        headers=headers,
        json={"url": "https://169.254.169.254/latest/meta-data/"},
    )
    assert patch_blocked.status_code == 422
    assert patch_blocked.json() == {"detail": "Endpoint URL blocked by SSRF policy"}


async def test_endpoint_isolation_across_users(client: AsyncClient) -> None:
    token_a = await _register_and_login(client, "ep_a")
    token_b = await _register_and_login(client, "ep_b")

    create_a = await client.post(
        "/api/v1/endpoints",
        headers={"Authorization": f"Bearer {token_a}"},
        json={"url": "https://hooks.example.com/alice"},
    )
    assert create_a.status_code == 201
    ep_id = create_a.json()["id"]

    list_b = await client.get(
        "/api/v1/endpoints",
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert list_b.status_code == 200
    assert list_b.json() == []

    patch_b = await client.patch(
        f"/api/v1/endpoints/{ep_id}",
        headers={"Authorization": f"Bearer {token_b}"},
        json={"is_active": False},
    )
    assert patch_b.status_code == 404

    delete_b = await client.delete(
        f"/api/v1/endpoints/{ep_id}",
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert delete_b.status_code == 404
