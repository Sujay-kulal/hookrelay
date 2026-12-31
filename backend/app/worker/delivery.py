import ssl
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin

import httpcore
import httpx
from httpcore._backends.anyio import AnyIOBackend

from app.core.ssrf import SSRFValidationError, validate_endpoint_url_async

MAX_RESPONSE_SNIPPET_CHARS = 2048
MAX_RESPONSE_READ_BYTES = 8192
REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})

URLValidator = Callable[..., Awaitable[list[str]]]
TransportFactory = Callable[[str], httpx.AsyncBaseTransport]


@dataclass(frozen=True)
class DeliveryResult:
    """Outcome of one outbound webhook delivery attempt."""

    ok: bool
    response_status: int | None
    response_body_snippet: str | None
    error_message: str | None
    duration_ms: int
    validated_ips: tuple[str, ...] = ()


class PinnedNetworkBackend(httpcore.AsyncNetworkBackend):
    """Network backend that always connects TCP to a pre-validated IP address.

    This prevents DNS rebinding between SSRF validation and socket connection
    while letting httpcore keep the original Host header and TLS SNI hostname.
    """

    def __init__(
        self,
        pinned_ip: str,
        inner: httpcore.AsyncNetworkBackend | None = None,
    ) -> None:
        self._pinned_ip = pinned_ip
        self._inner = inner or AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        return await self._inner.connect_tcp(
            host=self._pinned_ip,
            port=port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        raise SSRFValidationError("Unix socket connections are blocked by SSRF policy")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


class _CoreResponseStream(httpx.AsyncByteStream):
    """Adapt an httpcore response byte stream to httpx.AsyncByteStream."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for chunk in self._inner:
            yield chunk

    async def aclose(self) -> None:
        await self._inner.aclose()


class PinnedAsyncTransport(httpx.AsyncBaseTransport):
    """httpx transport pinning outbound TCP connections to one validated IP."""

    def __init__(self, pinned_ip: str) -> None:
        self._pinned_ip = pinned_ip
        ssl_context = ssl.create_default_context()
        ssl_context.check_hostname = True
        ssl_context.verify_mode = ssl.CERT_REQUIRED
        self._pool = httpcore.AsyncConnectionPool(
            network_backend=PinnedNetworkBackend(pinned_ip),
            ssl_context=ssl_context,
            max_connections=1,
            max_keepalive_connections=0,
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        core_req = httpcore.Request(
            method=request.method,
            url=httpcore.URL(
                scheme=request.url.raw_scheme,
                host=request.url.raw_host,
                port=request.url.port,
                target=request.url.raw_path,
            ),
            headers=request.headers.raw,
            content=request.stream,
            extensions=request.extensions,
        )
        core_resp = await self._pool.handle_async_request(core_req)
        return httpx.Response(
            status_code=core_resp.status,
            headers=core_resp.headers,
            stream=_CoreResponseStream(core_resp.stream),
            extensions=core_resp.extensions,
        )

    async def aclose(self) -> None:
        await self._pool.aclose()


def _sanitize_snippet(raw_bytes: bytes) -> str:
    text = raw_bytes.decode("utf-8", errors="replace").replace("\x00", "")
    return text[:MAX_RESPONSE_SNIPPET_CHARS]


async def _read_bounded_body(response: httpx.Response) -> str:
    chunks: list[bytes] = []
    total = 0
    async for chunk in response.aiter_bytes():
        remaining = MAX_RESPONSE_READ_BYTES - total
        if remaining <= 0:
            break
        piece = chunk[:remaining]
        chunks.append(piece)
        total += len(piece)
        if total >= MAX_RESPONSE_READ_BYTES:
            break
    return _sanitize_snippet(b"".join(chunks))


def _safe_error_message(exc: Exception, timeout_seconds: float) -> str:
    if isinstance(exc, SSRFValidationError):
        return f"Blocked by SSRF policy: {exc}"
    if isinstance(exc, httpx.TimeoutException):
        return f"Request timed out after {timeout_seconds:.1f}s"
    if isinstance(exc, ssl.SSLError):
        return "TLS verification or handshake failed"
    if isinstance(exc, httpx.ConnectError):
        if isinstance(exc.__cause__, ssl.SSLError):
            return "TLS verification or handshake failed"
        return "Connection failed"
    if isinstance(exc, httpx.HTTPError):
        return f"HTTP delivery error: {type(exc).__name__}"
    return f"Delivery failed: {type(exc).__name__}"


def _elapsed_ms(start: float) -> int:
    return int((time.monotonic() - start) * 1000)


async def deliver_webhook(
    url: str,
    raw_body: bytes,
    headers: dict[str, str],
    *,
    allow_http: bool = False,
    timeout_seconds: float = 10.0,
    max_redirects: int = 3,
    url_validator: URLValidator | None = None,
    transport_factory: TransportFactory | None = None,
) -> DeliveryResult:
    """Deliver one signed webhook POST with SSRF re-checks, IP pinning, and manual redirects."""
    validate = url_validator or validate_endpoint_url_async
    make_transport = transport_factory or PinnedAsyncTransport
    start = time.monotonic()
    current_url = url
    last_validated_ips: tuple[str, ...] = ()

    for hop in range(max_redirects + 1):
        try:
            validated_ips = await validate(current_url, allow_http=allow_http)
        except SSRFValidationError as exc:
            return DeliveryResult(
                ok=False,
                response_status=None,
                response_body_snippet=None,
                error_message=_safe_error_message(exc, timeout_seconds),
                duration_ms=_elapsed_ms(start),
                validated_ips=last_validated_ips,
            )

        if not validated_ips:
            return DeliveryResult(
                ok=False,
                response_status=None,
                response_body_snippet=None,
                error_message="Blocked by SSRF policy: no validated IP addresses",
                duration_ms=_elapsed_ms(start),
                validated_ips=last_validated_ips,
            )

        last_validated_ips = tuple(validated_ips)
        response_status: int | None = None
        response_snippet: str | None = None
        redirect_location: str | None = None
        last_exc: Exception | None = None

        for ip_addr in validated_ips:
            transport = make_transport(ip_addr)
            try:
                async with (
                    httpx.AsyncClient(
                        transport=transport,
                        follow_redirects=False,
                        timeout=httpx.Timeout(timeout_seconds),
                    ) as client,
                    client.stream("POST", current_url, content=raw_body, headers=headers) as resp,
                ):
                    response_status = resp.status_code
                    if response_status in REDIRECT_STATUS_CODES:
                        redirect_location = resp.headers.get("location")
                    else:
                        response_snippet = await _read_bounded_body(resp)
                    last_exc = None
                    break
            except httpx.ConnectError as exc:
                last_exc = exc
                continue
            except Exception as exc:  # noqa: BLE001
                return DeliveryResult(
                    ok=False,
                    response_status=None,
                    response_body_snippet=None,
                    error_message=_safe_error_message(exc, timeout_seconds),
                    duration_ms=_elapsed_ms(start),
                    validated_ips=last_validated_ips,
                )

        if last_exc is not None:
            return DeliveryResult(
                ok=False,
                response_status=None,
                response_body_snippet=None,
                error_message=_safe_error_message(last_exc, timeout_seconds),
                duration_ms=_elapsed_ms(start),
                validated_ips=last_validated_ips,
            )

        if response_status in REDIRECT_STATUS_CODES:
            if not redirect_location:
                return DeliveryResult(
                    ok=False,
                    response_status=response_status,
                    response_body_snippet=None,
                    error_message="Redirect response missing Location header",
                    duration_ms=_elapsed_ms(start),
                    validated_ips=last_validated_ips,
                )
            if hop >= max_redirects:
                return DeliveryResult(
                    ok=False,
                    response_status=response_status,
                    response_body_snippet=None,
                    error_message=f"Too many redirects (max {max_redirects})",
                    duration_ms=_elapsed_ms(start),
                    validated_ips=last_validated_ips,
                )
            current_url = urljoin(current_url, redirect_location.strip())
            continue

        is_success = response_status is not None and 200 <= response_status < 300
        return DeliveryResult(
            ok=is_success,
            response_status=response_status,
            response_body_snippet=response_snippet,
            error_message=None if is_success else f"Receiver returned HTTP {response_status}",
            duration_ms=_elapsed_ms(start),
            validated_ips=last_validated_ips,
        )

    return DeliveryResult(
        ok=False,
        response_status=None,
        response_body_snippet=None,
        error_message=f"Too many redirects (max {max_redirects})",
        duration_ms=_elapsed_ms(start),
        validated_ips=last_validated_ips,
    )
