from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import decode_access_token
from app.models.user import User


async def test_health_returns_postgres_and_redis_ok(client: AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "postgres": "ok", "redis": "ok"}


async def test_register_persists_lowercase_email_and_argon2id_hash(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    email = f"Dev_{uuid4().hex[:8]}@Example.com"
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "strong-password-123"},
    )

    assert response.status_code == 201
    data = response.json()
    assert data["email"] == email.lower()
    assert "id" in data
    assert "created_at" in data
    assert "password" not in data
    assert "password_hash" not in data

    result = await db_session.execute(select(User).where(User.email == email.lower()))
    user = result.scalar_one()
    assert user.password_hash.startswith("$argon2id$")


async def test_register_duplicate_email_case_insensitive_returns_409(
    client: AsyncClient,
) -> None:
    slug = uuid4().hex[:8]
    first = await client.post(
        "/api/v1/auth/register",
        json={"email": f"dup_{slug}@example.com", "password": "strong-password-123"},
    )
    assert first.status_code == 201

    second = await client.post(
        "/api/v1/auth/register",
        json={"email": f"DUP_{slug}@Example.com", "password": "another-password-123"},
    )
    assert second.status_code == 409
    assert second.json() == {"detail": "Email already registered"}


async def test_register_rejects_short_password_and_invalid_email(
    client: AsyncClient,
) -> None:
    bad_email = await client.post(
        "/api/v1/auth/register",
        json={"email": "not-an-email", "password": "strong-password-123"},
    )
    assert bad_email.status_code == 422

    short_pw = await client.post(
        "/api/v1/auth/register",
        json={"email": f"short_{uuid4().hex[:8]}@example.com", "password": "short"},
    )
    assert short_pw.status_code == 422


async def test_login_issues_valid_jwt_and_rejects_bad_credentials(
    client: AsyncClient,
) -> None:
    email = f"login_{uuid4().hex[:8]}@example.com"
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "strong-password-123"},
    )
    assert reg.status_code == 201
    user_id = reg.json()["id"]

    login_ok = await client.post(
        "/api/v1/auth/login",
        json={"email": email.upper(), "password": "strong-password-123"},
    )
    assert login_ok.status_code == 200
    body = login_ok.json()
    assert body["token_type"] == "bearer"

    settings = get_settings()
    claims = decode_access_token(
        body["access_token"],
        secret_key=settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )
    assert claims["sub"] == user_id

    wrong_pw = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "wrong-password-123"},
    )
    assert wrong_pw.status_code == 401
    assert wrong_pw.json() == {"detail": "Invalid email or password"}

    unknown_user = await client.post(
        "/api/v1/auth/login",
        json={"email": f"missing_{uuid4().hex[:8]}@example.com", "password": "strong-password-123"},
    )
    assert unknown_user.status_code == 401
    assert unknown_user.json() == {"detail": "Invalid email or password"}
