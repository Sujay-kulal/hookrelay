import asyncio
import ipaddress
import socket
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

_BLOCKED_HOSTNAMES = {
    "localhost",
    "metadata.google.internal",
    "metadata.goog",
}

_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal")

_IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
ResolverFunc = Callable[..., list[Any]]


class SSRFValidationError(ValueError):
    """Raised when a webhook target URL fails SSRF safety checks."""


def _is_public_ip(addr: _IPAddress) -> bool:
    """Return True only when an IP address is globally routable and public."""
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped

    return (
        addr.is_global
        and not addr.is_private
        and not addr.is_loopback
        and not addr.is_link_local
        and not addr.is_multicast
        and not addr.is_reserved
        and not addr.is_unspecified
    )


def _parse_ip_literal(hostname: str) -> _IPAddress | None:
    try:
        return ipaddress.ip_address(hostname)
    except ValueError:
        return None


def _default_port_for_scheme(scheme: str) -> int:
    return 443 if scheme == "https" else 80


def validate_endpoint_url(
    url: str,
    *,
    allow_http: bool = False,
    resolver: ResolverFunc | None = None,
) -> list[str]:
    """Validate a webhook endpoint URL against SSRF policy.

    Checks scheme, embedded credentials, hostname blocklist, IP literals, and every
    DNS-resolved address. Returns deduplicated validated IP strings suitable for
    connection pinning in the Phase 3 delivery worker.
    """
    if not url or any(ch.isspace() or ord(ch) < 32 for ch in url):
        raise SSRFValidationError("Endpoint URL must not be empty or contain whitespace")

    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    allowed_schemes = {"https", "http"} if allow_http else {"https"}
    if scheme not in allowed_schemes:
        raise SSRFValidationError(f"URL scheme '{scheme or 'missing'}' is not allowed")

    if parts.username is not None or parts.password is not None:
        raise SSRFValidationError("Embedded credentials in endpoint URL are not allowed")

    hostname = (parts.hostname or "").rstrip(".").lower()
    if not hostname:
        raise SSRFValidationError("Endpoint URL must include a hostname")

    try:
        port = parts.port if parts.port is not None else _default_port_for_scheme(scheme)
    except ValueError as exc:
        raise SSRFValidationError("Endpoint URL contains an invalid port") from exc

    if hostname in _BLOCKED_HOSTNAMES or hostname.endswith(_BLOCKED_SUFFIXES):
        raise SSRFValidationError("Endpoint hostname is blocked by SSRF policy")

    ip_literal = _parse_ip_literal(hostname)
    if ip_literal is not None:
        if not _is_public_ip(ip_literal):
            raise SSRFValidationError("Endpoint IP address is blocked by SSRF policy")
        return [str(ip_literal)]

    resolve = resolver or socket.getaddrinfo
    try:
        addr_infos = resolve(hostname, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise SSRFValidationError("Could not resolve endpoint hostname") from exc

    if not addr_infos:
        raise SSRFValidationError("Could not resolve endpoint hostname")

    validated_ips: list[str] = []
    seen: set[str] = set()
    for info in addr_infos:
        sockaddr = info[4]
        raw_ip = str(sockaddr[0]).split("%", maxsplit=1)[0]
        try:
            addr = ipaddress.ip_address(raw_ip)
        except ValueError as exc:
            raise SSRFValidationError("DNS returned an invalid IP address") from exc

        if not _is_public_ip(addr):
            raise SSRFValidationError("Endpoint resolves to a non-public IP address")

        ip_text = str(addr)
        if ip_text not in seen:
            seen.add(ip_text)
            validated_ips.append(ip_text)

    return validated_ips


async def validate_endpoint_url_async(
    url: str,
    *,
    allow_http: bool = False,
    resolver: ResolverFunc | None = None,
) -> list[str]:
    """Run SSRF validation without blocking the asyncio event loop on DNS lookups."""
    return await asyncio.to_thread(
        validate_endpoint_url,
        url,
        allow_http=allow_http,
        resolver=resolver,
    )
