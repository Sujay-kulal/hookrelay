import asyncio
import logging
import math
import re
from collections.abc import Sequence
from typing import Protocol

from app.models.delivery_attempt import DeliveryAttempt

logger = logging.getLogger(__name__)

SUMMARY_SYSTEM_PROMPT = (
    "You are an SRE assistant for a webhook delivery platform. "
    "Respond in plain text ONLY: do not use Markdown, asterisks (**), bold, italics, "
    "headings (#), or backticks. "
    "Start with 1-2 short sentences naming the latest delivery attempt's HTTP status "
    "(if present) and likely root cause. "
    "Then put a blank line and 1-2 concise remediation steps, each numbered on its own line "
    "(e.g. '1. ...' newline '2. ...'). "
    "Always match the HTTP status from latest_http_status when describing the current failure. "
    "Never ask for or invent payload contents, secrets, or headers."
)

_REDACTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer [REDACTED]"),
    (re.compile(r"(?i)\bBasic\s+[A-Za-z0-9+/=]+"), "Basic [REDACTED]"),
    (re.compile(r"\bhr_live_[A-Za-z0-9_]+"), "hr_live_[REDACTED]"),
    (re.compile(r"\bwhsec_[A-Za-z0-9_]+"), "whsec_[REDACTED]"),
    (re.compile(r"\bAIza[A-Za-z0-9_-]{20,}"), "[REDACTED_KEY]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"), "[REDACTED_KEY]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"), "[REDACTED_JWT]"),
    (re.compile(r"(https?://)[^/\s:@]+:[^/\s@]+@"), r"\1[REDACTED]@"),
    (
        re.compile(
            r'(?i)(["\']?(?:api[_-]?key|x-api-key|secret|token|password|passwd|'
            r'authorization|cookie|set-cookie|signature|signing_secret)["\']?\s*[:=]\s*)'
            r'(?:"[^"]*"|\'[^\']*\'|[^\s,;&}]+)'
        ),
        r"\1[REDACTED]",
    ),
)


class AIError(Exception):
    """Base error for optional AI features (never raised inside delivery worker)."""


class AINotConfiguredError(AIError):
    """Raised when GEMINI_API_KEY is missing or blank."""


class AIQuotaExceededError(AIError):
    """Raised when Gemini returns rate-limit / quota exhaustion (HTTP 429)."""


class AIProviderError(AIError):
    """Raised on transient Gemini errors, timeouts, or invalid responses."""


class AIServiceProtocol(Protocol):
    """Interface implemented by GeminiAIService and test doubles."""

    summary_model: str
    embedding_model: str

    async def summarize_error(self, error_context: str) -> str: ...

    async def embed_error(self, error_context: str) -> list[float]: ...


def sanitize_error_text(raw: str | None, max_len: int = 512) -> str | None:
    """Redact potential credentials, tokens, or secrets before sending text to Gemini."""
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    for pattern, replacement in _REDACTION_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    # Collapse control characters / excessive whitespace
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", cleaned)
    if len(cleaned) > max_len:
        cleaned = f"{cleaned[: max_len - 3]}..."
    return cleaned


def normalize_plain_text_summary(raw: str) -> str:
    """Strip stray Markdown markers and place numbered steps on separate lines."""
    text = raw.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return ""
    # Strip paired bold/italic/code markers and headings while keeping readable text.
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text, flags=re.DOTALL)
    text = re.sub(r"__(.+?)__", r"\1", text, flags=re.DOTALL)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"(?m)^#{1,6}\s+", "", text)
    text = text.replace("**", "").replace("__", "").replace("`", "")
    # Break inline numbered steps ("... failure. 1. Check ... 2. Replay ...") onto new lines,
    # without splitting HTTP status codes like "HTTP 503. Next".
    text = re.sub(r"([.!?:;])\s+(?=[1-9]\.\s+)", r"\1\n", text)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    normalized = "\n".join(lines)
    normalized = re.sub(r"\n{3,}", "\n\n", normalized)
    return normalized.strip()


def build_sanitized_error_context(
    *,
    event_type: str,
    status: str,
    retry_count: int,
    max_attempts: int,
    last_error: str | None,
    attempts: Sequence[DeliveryAttempt],
) -> str | None:
    """Build a minimal error-only prompt context for Gemini.

    Intentionally excludes event payloads, signing secrets, API keys, and
    request/response headers. Returns None if no failure details exist.
    """
    failed_attempts = [
        att
        for att in attempts
        if att.error_message
        or (att.response_status is not None and not (200 <= att.response_status < 300))
    ]
    sanitized_last_error = sanitize_error_text(last_error, max_len=300)

    if not sanitized_last_error and not failed_attempts:
        return None

    lines = [
        f"event_type: {sanitize_error_text(event_type, max_len=128) or 'unknown'}",
        f"status: {sanitize_error_text(status, max_len=32) or 'unknown'}",
        f"retry_budget: {retry_count}/{max_attempts}",
    ]
    if attempts:
        latest = attempts[-1]
        lines.append(f"latest_attempt_number: {latest.attempt_number}")
        if latest.response_status is not None:
            lines.append(f"latest_http_status: {latest.response_status}")
        latest_err = sanitize_error_text(latest.error_message, max_len=240)
        if latest_err:
            lines.append(f"latest_error: {latest_err}")
    if sanitized_last_error:
        lines.append(f"last_error: {sanitized_last_error}")

    if failed_attempts:
        lines.append("failed_attempts:")
        for att in failed_attempts[-5:]:
            parts = [f"attempt={att.attempt_number}"]
            if att.response_status is not None:
                parts.append(f"http_status={att.response_status}")
            if att.duration_ms is not None:
                parts.append(f"duration_ms={att.duration_ms}")
            err = sanitize_error_text(att.error_message, max_len=240)
            if err:
                parts.append(f"error={err}")
            snippet = sanitize_error_text(att.response_body_snippet, max_len=240)
            if snippet:
                parts.append(f"response_excerpt={snippet}")
            lines.append("  - " + " | ".join(parts))

    return "\n".join(lines)


def l2_normalize(vector: list[float]) -> list[float]:
    """L2-normalize an embedding vector (required for gemini-embedding-001 < 3072 dims)."""
    norm = math.sqrt(sum(v * v for v in vector))
    if math.isclose(norm, 0.0, abs_tol=1e-12):
        return vector
    return [v / norm for v in vector]


def _classify_provider_error(exc: Exception) -> AIError:
    status_code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    msg = str(exc).lower()
    if status_code == 429 or "resource_exhausted" in msg or "quota" in msg or "rate limit" in msg:
        return AIQuotaExceededError("Gemini quota or rate limit exceeded. Please try again later.")
    return AIProviderError("AI analysis is temporarily unavailable.")


class GeminiAIService:
    """Thin async wrapper around the official google-genai SDK."""

    def __init__(
        self,
        *,
        api_key: str | None,
        summary_model: str = "gemini-3.5-flash-lite",
        embedding_model: str = "gemini-embedding-001",
        embedding_dimensions: int = 768,
        timeout_seconds: float = 20.0,
    ) -> None:
        self._api_key = (api_key or "").strip() or None
        self.summary_model = summary_model
        self.embedding_model = embedding_model
        self.embedding_dimensions = embedding_dimensions
        self.timeout_seconds = timeout_seconds

    def _require_client(self):
        if not self._api_key:
            raise AINotConfiguredError("AI features are not configured on this server.")
        from google import genai

        return genai.Client(api_key=self._api_key)

    def _summarize_sync(self, error_context: str) -> str:
        client = self._require_client()
        try:
            interaction = client.interactions.create(
                model=self.summary_model,
                system_instruction=SUMMARY_SYSTEM_PROMPT,
                input=error_context,
                store=False,
                timeout=self.timeout_seconds,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Gemini summary call failed (%s)", type(exc).__name__)
            raise _classify_provider_error(exc) from exc

        text = normalize_plain_text_summary(getattr(interaction, "output_text", None) or "")
        if not text:
            raise AIProviderError("AI returned an empty summary.")
        return text

    def _embed_sync(self, error_context: str) -> list[float]:
        from google.genai import types

        client = self._require_client()
        try:
            response = client.models.embed_content(
                model=self.embedding_model,
                contents=error_context,
                config=types.EmbedContentConfig(
                    task_type="SEMANTIC_SIMILARITY",
                    output_dimensionality=self.embedding_dimensions,
                ),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Gemini embedding call failed (%s)", type(exc).__name__)
            raise _classify_provider_error(exc) from exc

        embeddings = getattr(response, "embeddings", None) or []
        if not embeddings or not embeddings[0].values:
            raise AIProviderError("AI returned an empty embedding.")
        values = [float(v) for v in embeddings[0].values]
        if len(values) != self.embedding_dimensions:
            raise AIProviderError("AI returned an unexpected embedding dimensionality.")
        return l2_normalize(values)

    async def summarize_error(self, error_context: str) -> str:
        return await asyncio.to_thread(self._summarize_sync, error_context)

    async def embed_error(self, error_context: str) -> list[float]:
        return await asyncio.to_thread(self._embed_sync, error_context)
