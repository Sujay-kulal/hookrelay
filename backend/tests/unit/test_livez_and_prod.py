from pathlib import Path

from httpx import ASGITransport, AsyncClient

from app.api.deps import get_redis
from app.db.session import get_db
from app.main import app


async def test_livez_does_not_touch_postgres_or_redis() -> None:
    async def _fail_db() -> None:
        raise AssertionError("get_db must not be called by /livez")

    def _fail_redis() -> None:
        raise AssertionError("get_redis must not be called by /livez")

    app.dependency_overrides[get_db] = _fail_db
    app.dependency_overrides[get_redis] = _fail_redis
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.get("/livez")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok"}
    finally:
        app.dependency_overrides.clear()


def test_render_blueprint_settings_and_no_secrets() -> None:
    render_yaml = Path(__file__).resolve().parents[3] / "render.yaml"
    content = render_yaml.read_text(encoding="utf-8")

    # Region, free tier, health check, production HTTPS-only settings
    assert "region: singapore" in content
    assert "plan: free" in content
    assert "healthCheckPath: /livez" in content
    assert 'value: "production"' in content
    assert 'value: "false"' in content  # ALLOW_HTTP_WEBHOOKS & VITE_USE_MOCK
    assert 'value: "true"' in content  # RUN_EMBEDDED_WORKER
    assert "alembic upgrade head" in content
    assert "npm ci --ignore-scripts && npm run build" in content

    # Secret keys must be sync: false (never hardcoded)
    for secret_key in ("DATABASE_URL", "REDIS_URL", "JWT_SECRET_KEY", "FERNET_KEY"):
        assert f"key: {secret_key}" in content
    assert content.count("sync: false") == 4

    # Rewrite ordering: /api/* and /health MUST precede SPA fallback /*
    api_idx = content.index("source: /api/*")
    health_idx = content.index("source: /health")
    spa_idx = content.index("destination: /index.html")
    assert api_idx < spa_idx
    assert health_idx < spa_idx
