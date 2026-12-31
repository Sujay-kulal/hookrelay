import math
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.config import Settings
from app.services.gemini_ai import (
    AINotConfiguredError,
    AIProviderError,
    AIQuotaExceededError,
    GeminiAIService,
    _classify_provider_error,
    build_sanitized_error_context,
    l2_normalize,
    normalize_plain_text_summary,
    sanitize_error_text,
)


def test_sanitize_error_text_redacts_secrets_and_truncates() -> None:
    raw = (
        "Failed auth Bearer secret.jwt.token Basic dXNlcjpwYXNz "
        "key=hr_live_abc123whsec whsec_xyz999 AIzaSyD12345678901234567890 "
        "sk-1234567890abcdef1234 eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig123 "
        'https://alice:hunter2@api.example.com/hook {"password":"my-secret-value","token":"tok"}'
    )
    cleaned = sanitize_error_text(raw, max_len=500)
    assert cleaned is not None
    for leaked in (
        "secret.jwt.token",
        "dXNlcjpwYXNz",
        "hr_live_abc123whsec",
        "whsec_xyz999",
        "AIzaSyD12345678901234567890",
        "sk-1234567890abcdef1234",
        "eyJhbGciOiJIUzI1NiJ9",
        "hunter2",
        "my-secret-value",
        '"tok"',
    ):
        assert leaked not in cleaned

    truncated = sanitize_error_text("x" * 100, max_len=20)
    assert truncated is not None
    assert len(truncated) == 20
    assert truncated.endswith("...")


def test_build_sanitized_error_context_returns_none_for_healthy_event() -> None:
    healthy_attempt = SimpleNamespace(
        attempt_number=1,
        response_status=200,
        duration_ms=110,
        error_message=None,
        response_body_snippet="ok",
    )
    assert (
        build_sanitized_error_context(
            event_type="invoice.paid",
            status="delivered",
            retry_count=1,
            max_attempts=8,
            last_error=None,
            attempts=[healthy_attempt],
        )
        is None
    )


def test_build_sanitized_error_context_sanitizes_failure_details() -> None:
    failed_attempt = SimpleNamespace(
        attempt_number=2,
        response_status=503,
        duration_ms=420,
        error_message="Upstream error with Bearer super-secret-bearer-token",
        response_body_snippet='{"api_key":"do-not-send","error":"db pool exhausted"}',
    )
    ctx = build_sanitized_error_context(
        event_type="invoice.paid",
        status="retrying",
        retry_count=2,
        max_attempts=8,
        last_error="Receiver returned HTTP 503",
        attempts=[failed_attempt],
    )
    assert ctx is not None
    assert "invoice.paid" in ctx
    assert "http_status=503" in ctx
    assert "db pool exhausted" in ctx
    assert "super-secret-bearer-token" not in ctx
    assert "do-not-send" not in ctx


def test_l2_normalize_and_provider_error_classification() -> None:
    normed = l2_normalize([3.0, 4.0])
    assert normed == pytest.approx([0.6, 0.8])
    assert math.sqrt(sum(v * v for v in normed)) == pytest.approx(1.0)
    assert l2_normalize([0.0, 0.0]) == [0.0, 0.0]

    class _QuotaErr(Exception):
        code = 429

    assert isinstance(_classify_provider_error(_QuotaErr("too many")), AIQuotaExceededError)
    assert isinstance(
        _classify_provider_error(RuntimeError("RESOURCE_EXHAUSTED")),
        AIQuotaExceededError,
    )
    assert isinstance(_classify_provider_error(RuntimeError("timeout")), AIProviderError)


async def test_gemini_service_unconfigured_and_default_models() -> None:
    settings = Settings(
        database_url="postgresql://user:pass@localhost/db",
        redis_url="redis://localhost:6379",
        jwt_secret_key="x" * 32,
        fernet_key="fake-key",
    )
    assert settings.gemini_summary_model == "gemini-3.5-flash-lite"
    assert settings.gemini_embedding_model == "gemini-embedding-001"
    assert settings.gemini_embedding_dimensions == 768

    svc = GeminiAIService(api_key=None)
    with pytest.raises(AINotConfiguredError):
        await svc.summarize_error("http_status=500")
    with pytest.raises(AINotConfiguredError):
        await svc.embed_error("http_status=500")


def test_delivery_worker_does_not_depend_on_ai_module() -> None:
    worker_dir = Path(__file__).resolve().parents[2] / "app" / "worker"
    for filename in ("consumer.py", "delivery.py", "retry_scheduler.py", "main.py"):
        src = (worker_dir / filename).read_text(encoding="utf-8")
        assert "gemini_ai" not in src
        assert "google.genai" not in src


def test_normalize_plain_text_summary_strips_markdown_and_breaks_steps() -> None:
    raw = (
        "### Failure Summary\n"
        "The **latest attempt** returned `HTTP 503`. "
        "1. Check the **upstream service** logs. 2. Replay the event once healthy."
    )
    cleaned = normalize_plain_text_summary(raw)
    assert "**" not in cleaned
    assert "`" not in cleaned
    assert "###" not in cleaned
    assert cleaned.splitlines() == [
        "Failure Summary",
        "The latest attempt returned HTTP 503.",
        "1. Check the upstream service logs.",
        "2. Replay the event once healthy.",
    ]


def test_build_sanitized_error_context_highlights_latest_attempt_http_status() -> None:
    older_attempt = SimpleNamespace(
        attempt_number=1,
        response_status=500,
        duration_ms=250,
        error_message="Receiver returned HTTP 500",
        response_body_snippet="internal error",
    )
    latest_attempt = SimpleNamespace(
        attempt_number=2,
        response_status=429,
        duration_ms=110,
        error_message="Receiver returned HTTP 429",
        response_body_snippet="rate limited",
    )
    ctx = build_sanitized_error_context(
        event_type="invoice.paid",
        status="retrying",
        retry_count=2,
        max_attempts=8,
        last_error="Receiver returned HTTP 429",
        attempts=[older_attempt, latest_attempt],
    )
    assert ctx is not None
    assert "latest_attempt_number: 2" in ctx
    assert "latest_http_status: 429" in ctx
    assert "latest_error: Receiver returned HTTP 429" in ctx
