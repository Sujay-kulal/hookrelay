import ssl
from typing import Any

import httpx
import pytest

from app.core.security import sign_webhook_payload, verify_webhook_signature
from app.core.ssrf import SSRFValidationError
from app.worker.delivery import PinnedAsyncTransport, PinnedNetworkBackend, deliver_webhook


def test_hmac_sign_and_verify_round_trip() -> None:
    body = b'{"invoice_id":"inv_99","amount_cents":2500}'
    secret = "whsec_0123456789abcdef0123456789abcdef"
    ts, header = sign_webhook_payload(body, secret, timestamp=1_700_000_000)

    assert ts == 1_700_000_000
    assert header.startswith("t=1700000000,v1=")
    assert (
        verify_webhook_signature(
            body,
            secret,
            header,
            tolerance_seconds=300,
            now_epoch=1_700_000_120,
        )
        is True
    )
    assert (
        verify_webhook_signature(
            b'{"invoice_id":"inv_99","amount_cents":9999}',
            secret,
            header,
            now_epoch=1_700_000_120,
        )
        is False
    )
    assert (
        verify_webhook_signature(
            body,
            "whsec_wrong",
            header,
            now_epoch=1_700_000_120,
        )
        is False
    )
    assert (
        verify_webhook_signature(
            body,
            secret,
            header,
            tolerance_seconds=300,
            now_epoch=1_700_000_400,
        )
        is False
    )
    assert verify_webhook_signature(body, secret, "malformed-header") is False


async def test_pinned_network_backend_connects_to_validated_ip_and_blocks_unix() -> None:
    recorded: list[tuple[str, int]] = []

    class _FakeInnerBackend:
        async def connect_tcp(
            self,
            host: str,
            port: int,
            timeout: float | None = None,
            local_address: str | None = None,
            socket_options: Any = None,
        ) -> Any:
            recorded.append((host, port))
            return object()

        async def sleep(self, seconds: float) -> None:
            return None

    backend = PinnedNetworkBackend("93.184.216.34", inner=_FakeInnerBackend())
    await backend.connect_tcp(host="attacker.example.com", port=443)
    assert recorded == [("93.184.216.34", 443)]

    with pytest.raises(SSRFValidationError):
        await backend.connect_unix_socket("/var/run/docker.sock")


async def test_pinned_async_transport_builds_valid_httpcore_request() -> None:
    captured: list[object] = []

    class _FakePool:
        async def handle_async_request(self, req: Any) -> Any:
            captured.append(req)

            class _Resp:
                status = 200
                headers = [(b"content-type", b"text/plain")]
                extensions: dict[str, Any] = {}

                class _Stream:
                    async def __aiter__(self):
                        yield b"ok"

                    async def aclose(self) -> None:
                        return None

                stream = _Stream()

            return _Resp()

        async def aclose(self) -> None:
            return None

    transport = PinnedAsyncTransport("93.184.216.34")
    assert transport._pool._ssl_context.verify_mode == ssl.CERT_REQUIRED
    assert transport._pool._ssl_context.check_hostname is True
    transport._pool = _FakePool()  # type: ignore[assignment]
    try:
        req = httpx.Request("POST", "https://hooks.example.com/hook", content=b'{"a":1}')
        resp = await transport.handle_async_request(req)
        assert resp.status_code == 200
        assert (await resp.aread()) == b"ok"
        assert len(captured) == 1
    finally:
        await transport.aclose()


async def test_deliver_webhook_rechecks_ssrf_and_pins_ip() -> None:
    pinned_targets: list[str] = []

    def _make_transport(pinned_ip: str) -> httpx.AsyncBaseTransport:
        pinned_targets.append(pinned_ip)

        def _handler(request: httpx.Request) -> httpx.Response:
            assert request.headers["host"] == "hooks.example.com"
            return httpx.Response(200, content=b"ok\x00" + b"a" * 3000)

        return httpx.MockTransport(_handler)

    async def _validator(url: str, *, allow_http: bool = False) -> list[str]:
        return ["93.184.216.34"]

    res = await deliver_webhook(
        "https://hooks.example.com/hook",
        b'{"ok":true}',
        {"Content-Type": "application/json"},
        url_validator=_validator,
        transport_factory=_make_transport,
    )
    assert res.ok is True
    assert res.response_status == 200
    assert pinned_targets == ["93.184.216.34"]
    assert res.response_body_snippet is not None
    assert "\x00" not in res.response_body_snippet
    assert len(res.response_body_snippet) == 2048

    # Send-time SSRF failure never constructs transport
    called_transport = False

    def _should_not_connect(_ip: str) -> httpx.AsyncBaseTransport:
        nonlocal called_transport
        called_transport = True
        raise AssertionError("Transport should not be created when SSRF check fails")

    async def _blocked_validator(url: str, *, allow_http: bool = False) -> list[str]:
        raise SSRFValidationError("Endpoint resolves to a non-public IP address")

    blocked = await deliver_webhook(
        "https://rebind.example.com/hook",
        b'{"ok":true}',
        {},
        url_validator=_blocked_validator,
        transport_factory=_should_not_connect,
    )
    assert blocked.ok is False
    assert blocked.response_status is None
    assert blocked.error_message is not None
    assert "SSRF" in blocked.error_message
    assert called_transport is False


async def test_deliver_webhook_follows_redirects_and_blocks_ssrf_hop() -> None:
    visited: list[tuple[str, str]] = []

    async def _validator(url: str, *, allow_http: bool = False) -> list[str]:
        if "169.254.169.254" in url:
            raise SSRFValidationError("Endpoint IP address is blocked by SSRF policy")
        if "hop2.example.com" in url:
            return ["198.51.100.20"]
        return ["93.184.216.34"]

    def _make_transport(pinned_ip: str) -> httpx.AsyncBaseTransport:
        def _handler(request: httpx.Request) -> httpx.Response:
            visited.append((str(request.url), pinned_ip))
            if request.url.host == "start.example.com":
                return httpx.Response(302, headers={"Location": "https://hop2.example.com/final"})
            if request.url.host == "hop2.example.com":
                return httpx.Response(201, text="accepted")
            raise AssertionError(f"Unexpected host: {request.url}")

        return httpx.MockTransport(_handler)

    ok_res = await deliver_webhook(
        "https://start.example.com/hook",
        b'{"x":1}',
        {},
        url_validator=_validator,
        transport_factory=_make_transport,
    )
    assert ok_res.ok is True
    assert ok_res.response_status == 201
    assert visited == [
        ("https://start.example.com/hook", "93.184.216.34"),
        ("https://hop2.example.com/final", "198.51.100.20"),
    ]

    # Redirect to metadata IP must be blocked before connecting to second hop
    metadata_visited: list[str] = []

    def _meta_transport(pinned_ip: str) -> httpx.AsyncBaseTransport:
        def _handler(request: httpx.Request) -> httpx.Response:
            metadata_visited.append(str(request.url))
            return httpx.Response(
                307,
                headers={"Location": "https://169.254.169.254/latest/meta-data/"},
            )

        return httpx.MockTransport(_handler)

    ssrf_redirect = await deliver_webhook(
        "https://start.example.com/evil",
        b'{"x":1}',
        {},
        url_validator=_validator,
        transport_factory=_meta_transport,
    )
    assert ssrf_redirect.ok is False
    assert ssrf_redirect.error_message is not None
    assert "SSRF" in ssrf_redirect.error_message
    assert metadata_visited == ["https://start.example.com/evil"]


async def test_deliver_webhook_enforces_max_redirects_and_missing_location() -> None:
    async def _validator(url: str, *, allow_http: bool = False) -> list[str]:
        return ["93.184.216.34"]

    def _loop_transport(_ip: str) -> httpx.AsyncBaseTransport:
        return httpx.MockTransport(
            lambda req: httpx.Response(302, headers={"Location": "https://loop.example.com/next"})
        )

    too_many = await deliver_webhook(
        "https://loop.example.com/start",
        b"{}",
        {},
        max_redirects=3,
        url_validator=_validator,
        transport_factory=_loop_transport,
    )
    assert too_many.ok is False
    assert too_many.error_message == "Too many redirects (max 3)"

    def _missing_loc_transport(_ip: str) -> httpx.AsyncBaseTransport:
        return httpx.MockTransport(lambda req: httpx.Response(302))

    missing_loc = await deliver_webhook(
        "https://loop.example.com/start",
        b"{}",
        {},
        url_validator=_validator,
        transport_factory=_missing_loc_transport,
    )
    assert missing_loc.ok is False
    assert missing_loc.error_message == "Redirect response missing Location header"


async def test_deliver_webhook_timeout_and_ip_fallback() -> None:
    async def _validator(url: str, *, allow_http: bool = False) -> list[str]:
        return ["198.51.100.1", "198.51.100.2"]

    def _timeout_transport(_ip: str) -> httpx.AsyncBaseTransport:
        def _handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timed out with https://secret-url.example")

        return httpx.MockTransport(_handler)

    timed_out = await deliver_webhook(
        "https://slow.example.com/hook",
        b"{}",
        {},
        timeout_seconds=1.5,
        url_validator=_validator,
        transport_factory=_timeout_transport,
    )
    assert timed_out.ok is False
    assert timed_out.error_message == "Request timed out after 1.5s"

    attempted: list[str] = []

    def _fallback_transport(ip: str) -> httpx.AsyncBaseTransport:
        attempted.append(ip)

        def _handler(request: httpx.Request) -> httpx.Response:
            if ip == "198.51.100.1":
                raise httpx.ConnectError("refused")
            return httpx.Response(200, text="recovered")

        return httpx.MockTransport(_handler)

    recovered = await deliver_webhook(
        "https://multi.example.com/hook",
        b"{}",
        {},
        url_validator=_validator,
        transport_factory=_fallback_transport,
    )
    assert recovered.ok is True
    assert recovered.response_status == 200
    assert attempted == ["198.51.100.1", "198.51.100.2"]
