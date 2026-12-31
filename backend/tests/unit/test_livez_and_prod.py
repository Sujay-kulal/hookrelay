from pathlib import Path

import yaml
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
    data = yaml.safe_load(render_yaml.read_text(encoding="utf-8"))

    assert isinstance(data, dict)
    services = {svc["name"]: svc for svc in data["services"]}
    assert set(services) == {"hookrelay-api", "hookrelay-web"}

    api = services["hookrelay-api"]
    assert api["type"] == "web"
    assert api["runtime"] == "python"
    assert api["plan"] == "free"
    assert api["region"] == "singapore"
    assert api["healthCheckPath"] == "/livez"
    assert (
        api["buildCommand"]
        == "pip install --only-binary :all: --require-hashes --no-deps -r requirements.txt"
    )
    assert "alembic upgrade head" in api["startCommand"]

    api_env = {entry["key"]: entry for entry in api["envVars"]}
    assert api_env["ENVIRONMENT"]["value"] == "production"
    assert api_env["ALLOW_HTTP_WEBHOOKS"]["value"] == "false"
    assert api_env["RUN_EMBEDDED_WORKER"]["value"] == "true"

    # Secret keys must be sync: false (never hardcoded values)
    for secret_key in (
        "DATABASE_URL",
        "REDIS_URL",
        "JWT_SECRET_KEY",
        "FERNET_KEY",
        "GEMINI_API_KEY",
    ):
        entry = api_env[secret_key]
        assert entry.get("sync") is False
        assert "value" not in entry

    web = services["hookrelay-web"]
    assert web["type"] == "web"
    assert web["runtime"] == "static"
    assert web["buildCommand"] == "npm ci --ignore-scripts && npm run build"
    assert web["staticPublishPath"] == "dist"

    web_env = {entry["key"]: entry["value"] for entry in web["envVars"]}
    assert web_env["VITE_USE_MOCK"] == "false"

    # Rewrite ordering: /api/* and /health MUST target real backend and precede SPA fallback /*
    routes = web["routes"]
    api_idx = next(i for i, r in enumerate(routes) if r["source"] == "/api/*")
    health_idx = next(i for i, r in enumerate(routes) if r["source"] == "/health")
    spa_idx = next(
        i for i, r in enumerate(routes) if r["source"] == "/*" and r["destination"] == "/index.html"
    )
    assert routes[api_idx]["destination"] == "https://hookrelay-api-c5wb.onrender.com/api/*"
    assert routes[health_idx]["destination"] == "https://hookrelay-api-c5wb.onrender.com/health"
    assert api_idx < spa_idx
    assert health_idx < spa_idx
