import socket
from typing import Any

import pytest

from app.core.ssrf import SSRFValidationError, validate_endpoint_url


def _fake_resolver(ips: list[str]):
    def _resolve(
        host: str,
        port: int,
        type: int = 0,  # noqa: A002
    ) -> list[Any]:
        results = []
        for ip in ips:
            family = socket.AF_INET6 if ":" in ip else socket.AF_INET
            sockaddr = (ip, port, 0, 0) if family == socket.AF_INET6 else (ip, port)
            results.append((family, type, 0, "", sockaddr))
        return results

    return _resolve


def test_allows_public_https_hostname_and_deduplicates_ips() -> None:
    ips = validate_endpoint_url(
        "https://hooks.example.com/webhook",
        resolver=_fake_resolver(["93.184.216.34", "93.184.216.34"]),
    )
    assert ips == ["93.184.216.34"]


def test_allows_public_ip_literal() -> None:
    assert validate_endpoint_url("https://93.184.216.34/webhook") == ["93.184.216.34"]


def test_http_blocked_by_default_and_allowed_when_opted_in() -> None:
    with pytest.raises(SSRFValidationError):
        validate_endpoint_url(
            "http://hooks.example.com/webhook",
            resolver=_fake_resolver(["93.184.216.34"]),
        )

    assert validate_endpoint_url(
        "http://hooks.example.com/webhook",
        allow_http=True,
        resolver=_fake_resolver(["93.184.216.34"]),
    ) == ["93.184.216.34"]


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "https://hooks.example.com/with space",
        "ftp://hooks.example.com/file",
        "file:///etc/passwd",
        "gopher://127.0.0.1:6379/_INFO",
        "javascript:alert(1)",
        "hooks.example.com/no-scheme",
        "https://user:pass@hooks.example.com/webhook",
        "https://user@hooks.example.com/webhook",
        "https://localhost/webhook",
        "https://api.localhost/webhook",
        "https://metadata.google.internal/computeMetadata/v1/",
        "https://printer.local/webhook",
        "https://service.internal/webhook",
        "https://127.0.0.1/webhook",
        "https://127.0.0.2:8080/webhook",
        "https://10.0.0.1/webhook",
        "https://172.16.0.10/webhook",
        "https://192.168.1.1/webhook",
        "https://169.254.169.254/latest/meta-data/",
        "https://100.64.0.1/webhook",
        "https://0.0.0.0/webhook",
        "https://224.0.0.1/webhook",
        "https://[::1]/webhook",
        "https://[fc00::1]/webhook",
        "https://[fe80::1]/webhook",
        "https://[::ffff:127.0.0.1]/webhook",
        "https://[::ffff:169.254.169.254]/webhook",
    ],
)
def test_blocks_unsafe_urls_and_non_public_ips(url: str) -> None:
    with pytest.raises(SSRFValidationError):
        validate_endpoint_url(url, resolver=_fake_resolver(["93.184.216.34"]))


def test_blocks_dual_dns_record_with_private_ip() -> None:
    with pytest.raises(SSRFValidationError):
        validate_endpoint_url(
            "https://dual.example.com/webhook",
            resolver=_fake_resolver(["93.184.216.34", "10.0.0.5"]),
        )


def test_fails_closed_on_dns_error_or_empty_result() -> None:
    def _raise_gaierror(*_args: Any, **_kwargs: Any) -> list[Any]:
        raise socket.gaierror("name resolution failed")

    with pytest.raises(SSRFValidationError):
        validate_endpoint_url("https://unresolvable.example.com/hook", resolver=_raise_gaierror)

    with pytest.raises(SSRFValidationError):
        validate_endpoint_url("https://empty.example.com/hook", resolver=_fake_resolver([]))
