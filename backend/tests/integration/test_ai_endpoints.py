from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.ai import get_ai_service
from app.core.config import get_settings
from app.core.security import (
    create_access_token,
    encrypt_secret,
    generate_signing_secret,
    hash_password,
)
from app.main import app
from app.models.delivery_attempt import DeliveryAttempt
from app.models.endpoint import Endpoint
from app.models.event import Event
from app.models.user import User
from app.services.gemini_ai import AINotConfiguredError, AIQuotaExceededError


def _auth_headers(user_id: str) -> dict[str, str]:
    settings = get_settings()
    token = create_access_token(
        user_id,
        secret_key=settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )
    return {"Authorization": f"Bearer {token}"}


def _basis_vec(
    primary_idx: int,
    secondary_idx: int | None = None,
    secondary_weight: float = 0.0,
) -> list[float]:
    vec = [0.0] * 768
    vec[primary_idx] = 1.0
    if secondary_idx is not None:
        vec[secondary_idx] = secondary_weight
    norm = sum(v * v for v in vec) ** 0.5
    return [v / norm for v in vec]


class _FakeAIService:
    summary_model = "gemini-3.5-flash-lite"
    embedding_model = "gemini-embedding-001"

    def __init__(self) -> None:
        self.summary_prompts: list[str] = []
        self.embed_prompts: list[str] = []
        self.summary_exc: Exception | None = None
        self.embed_exc: Exception | None = None
        self.next_vec = _basis_vec(0)

    async def summarize_error(self, error_context: str) -> str:
        self.summary_prompts.append(error_context)
        if self.summary_exc is not None:
            raise self.summary_exc
        return "Receiver returned HTTP 503 due to upstream overload. Check pool limits and replay."

    async def embed_error(self, error_context: str) -> list[float]:
        self.embed_prompts.append(error_context)
        if self.embed_exc is not None:
            raise self.embed_exc
        return list(self.next_vec)


async def _seed_failed_event(
    db: AsyncSession,
    user: User,
    *,
    event_type: str = "invoice.paid",
    status: str = "dead_letter",
    last_error: str | None = "Receiver returned HTTP 503",
    error_message: str | None = "Upstream DB error with Bearer top-secret-token",
    response_status: int = 503,
    payload: dict[str, object] | None = None,
    embedding: list[float] | None = None,
) -> Event:
    settings = get_settings()
    endpoint = Endpoint(
        user_id=user.id,
        url="https://hooks.example.com/receiver",
        description="AI test endpoint",
        signing_secret_enc=encrypt_secret(generate_signing_secret(), settings.fernet_key),
        is_active=True,
    )
    db.add(endpoint)
    await db.flush()

    ev = Event(
        user_id=user.id,
        endpoint_id=endpoint.id,
        event_type=event_type,
        payload=payload or {"ssn": "DO-NOT-SEND-9999", "card_last4": "4242"},
        status=status,
        retry_count=1 if status == "delivered" else 8,
        total_attempts=1 if status == "delivered" else 8,
        max_attempts=8,
        last_error=last_error,
        error_embedding=embedding,
    )
    db.add(ev)
    await db.flush()

    attempt = DeliveryAttempt(
        event_id=ev.id,
        attempt_number=1,
        request_headers={"X-HookRelay-Signature": "t=123,v1=supersecret-sig"},
        response_status=response_status,
        response_body_snippet='{"secret":"redact-me","reason":"service unavailable"}',
        error_message=error_message,
        duration_ms=350,
    )
    db.add(attempt)
    await db.flush()
    return ev


async def test_ai_endpoints_require_jwt(client: AsyncClient) -> None:
    eid = uuid4()
    assert (await client.post(f"/api/v1/events/{eid}/summarize")).status_code == 401
    assert (await client.get(f"/api/v1/events/{eid}/similar")).status_code == 401


async def test_summarize_sanitizes_caches_and_handles_ai_errors(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    alice = User(
        email=f"ai_alice_{uuid4().hex[:8]}@example.com",
        password_hash=hash_password("strong-password-123"),
    )
    bob = User(
        email=f"ai_bob_{uuid4().hex[:8]}@example.com",
        password_hash=hash_password("strong-password-123"),
    )
    db_session.add_all([alice, bob])
    await db_session.flush()

    failed_ev = await _seed_failed_event(db_session, alice)
    healthy_ev = await _seed_failed_event(
        db_session,
        alice,
        status="delivered",
        last_error=None,
        error_message=None,
        response_status=200,
    )

    fake_ai = _FakeAIService()
    app.dependency_overrides[get_ai_service] = lambda: fake_ai
    try:
        alice_h = _auth_headers(str(alice.id))
        bob_h = _auth_headers(str(bob.id))

        # Cross-user isolation
        assert (
            await client.post(f"/api/v1/events/{failed_ev.id}/summarize", headers=bob_h)
        ).status_code == 404

        # Healthy event has no errors to summarize
        assert (
            await client.post(f"/api/v1/events/{healthy_ev.id}/summarize", headers=alice_h)
        ).status_code == 400

        # First call invokes Gemini with sanitized error context ONLY
        r1 = await client.post(f"/api/v1/events/{failed_ev.id}/summarize", headers=alice_h)
        assert r1.status_code == 200
        body1 = r1.json()
        assert body1["cached"] is False
        assert body1["embedding_stored"] is True
        assert body1["model"] == "gemini-3.5-flash-lite"
        assert "503" in body1["ai_summary"]

        prompt = fake_ai.summary_prompts[0]
        assert "DO-NOT-SEND-9999" not in prompt
        assert "supersecret-sig" not in prompt
        assert "top-secret-token" not in prompt
        assert "redact-me" not in prompt
        assert "service unavailable" in prompt

        # Second call uses cached ai_summary (no extra Gemini call)
        r2 = await client.post(f"/api/v1/events/{failed_ev.id}/summarize", headers=alice_h)
        assert r2.status_code == 200
        assert r2.json()["cached"] is True
        assert len(fake_ai.summary_prompts) == 1

        # GET event detail also includes persisted ai_summary
        r_det = await client.get(f"/api/v1/events/{failed_ev.id}", headers=alice_h)
        assert r_det.status_code == 200
        assert r_det.json()["ai_summary"] == body1["ai_summary"]

        # Quota error on refresh returns 429 cleanly
        fake_ai.summary_exc = AIQuotaExceededError("quota hit")
        assert (
            await client.post(
                f"/api/v1/events/{failed_ev.id}/summarize?refresh=true", headers=alice_h
            )
        ).status_code == 429

        # Refresh succeeds -> replaces cached summary and strips Markdown/inline steps
        fake_ai.summary_exc = None

        async def _markdown_summary(_ctx: str) -> str:
            if fake_ai.summary_exc is not None:
                raise fake_ai.summary_exc
            return "Updated **HTTP 503** summary. 1. Fix upstream. 2. Replay."

        fake_ai.summarize_error = _markdown_summary  # type: ignore[method-assign]
        r_refresh = await client.post(
            f"/api/v1/events/{failed_ev.id}/summarize?refresh=true", headers=alice_h
        )
        assert r_refresh.status_code == 200
        refreshed_text = r_refresh.json()["ai_summary"]
        assert r_refresh.json()["cached"] is False
        assert "**" not in refreshed_text
        assert "\n1. Fix upstream.\n2. Replay." in refreshed_text

        # Subsequent non-refresh GET and POST return the replaced normalized summary
        r_det_after = await client.get(f"/api/v1/events/{failed_ev.id}", headers=alice_h)
        assert r_det_after.status_code == 200
        assert r_det_after.json()["ai_summary"] == refreshed_text

        r_cached_after = await client.post(
            f"/api/v1/events/{failed_ev.id}/summarize", headers=alice_h
        )
        assert r_cached_after.status_code == 200
        assert r_cached_after.json()["cached"] is True
        assert r_cached_after.json()["ai_summary"] == refreshed_text

        # Unconfigured error returns 503 cleanly
        fake_ai.summary_exc = AINotConfiguredError("not configured")
        assert (
            await client.post(
                f"/api/v1/events/{failed_ev.id}/summarize?refresh=true", headers=alice_h
            )
        ).status_code == 503

        # Embedding failure does NOT block returning/storing summary
        ev2 = await _seed_failed_event(db_session, alice)
        # Restore FakeAIService summarize_error and verify latest attempt HTTP status matching
        ev2.last_error = "Receiver returned HTTP 404"
        latest_att = DeliveryAttempt(
            event_id=ev2.id,
            attempt_number=2,
            request_headers={"X-HookRelay-Signature": "t=124,v1=sig2"},
            response_status=404,
            response_body_snippet="not found",
            error_message="Receiver returned HTTP 404",
            duration_ms=120,
        )
        db_session.add(latest_att)
        await db_session.flush()

        status_prompts: list[str] = []

        async def _status_aware_summary(ctx: str) -> str:
            status_prompts.append(ctx)
            return "Latest attempt returned HTTP 404.\n\n1. Verify endpoint URL.\n2. Replay."

        fake_ai.summarize_error = _status_aware_summary  # type: ignore[method-assign]
        fake_ai.summary_exc = None
        fake_ai.embed_exc = AIQuotaExceededError("embed quota")
        r3 = await client.post(f"/api/v1/events/{ev2.id}/summarize", headers=alice_h)
        assert r3.status_code == 200
        assert r3.json()["embedding_stored"] is False
        assert "latest_attempt_number: 2" in status_prompts[0]
        assert "latest_http_status: 404" in status_prompts[0]
        assert "404" in r3.json()["ai_summary"]
    finally:
        app.dependency_overrides.pop(get_ai_service, None)


async def test_similar_errors_pgvector_ranking_and_user_isolation(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    alice = User(
        email=f"sim_alice_{uuid4().hex[:8]}@example.com",
        password_hash=hash_password("strong-password-123"),
    )
    bob = User(
        email=f"sim_bob_{uuid4().hex[:8]}@example.com",
        password_hash=hash_password("strong-password-123"),
    )
    db_session.add_all([alice, bob])
    await db_session.flush()

    target_ev = await _seed_failed_event(
        db_session, alice, last_error="HTTP 503 db timeout", embedding=_basis_vec(0)
    )
    close_ev = await _seed_failed_event(
        db_session,
        alice,
        event_type="charge.failed",
        last_error="HTTP 503 connection pool exhausted",
        embedding=_basis_vec(0, 1, 0.2),
    )
    far_ev = await _seed_failed_event(
        db_session,
        alice,
        event_type="dns.failed",
        last_error="DNS lookup failed",
        embedding=_basis_vec(1),
    )
    bob_identical_ev = await _seed_failed_event(
        db_session,
        bob,
        last_error="Bob identical secret error",
        embedding=_basis_vec(0),
    )

    fake_ai = _FakeAIService()
    app.dependency_overrides[get_ai_service] = lambda: fake_ai
    try:
        alice_h = _auth_headers(str(alice.id))
        bob_h = _auth_headers(str(bob.id))

        # Bob cannot search similarity on Alice's event
        assert (
            await client.get(f"/api/v1/events/{target_ev.id}/similar", headers=bob_h)
        ).status_code == 404

        # Alice gets close_ev ranked above far_ev, never herself, never Bob's identical vector
        resp = await client.get(f"/api/v1/events/{target_ev.id}/similar", headers=alice_h)
        assert resp.status_code == 200
        items = resp.json()["items"]
        ids = [i["event_id"] for i in items]
        assert str(target_ev.id) not in ids
        assert str(bob_identical_ev.id) not in ids
        assert ids == [str(close_ev.id), str(far_ev.id)]
        assert items[0]["similarity"] > items[1]["similarity"]
        assert items[0]["similarity"] > 0.9
        assert items[1]["similarity"] < 0.1
    finally:
        app.dependency_overrides.pop(get_ai_service, None)
