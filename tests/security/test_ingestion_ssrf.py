"""Security tests for ContentIngester URL validation (SSRF protection).

Exercises the shared address policy in ``mahavishnu.mcp.crow.path_security``
through ``ContentIngester._validate_url``:

1. Public IPv4 and IPv6 targets are allowed.
2. Non-http(s) schemes are rejected.
3. Missing hostnames and blocked hostnames are rejected.
4. Private, loopback, link-local, CGNAT, multicast, reserved, and internal
   IPv6 ranges (including IPv4-mapped IPv6) are rejected.
5. Dual-homed hostnames are rejected when any resolved address is blocked.
6. DNS resolution failures surface as ``ValueError``.
"""

from __future__ import annotations

import socket
from typing import Any
from unittest.mock import patch

import pytest

from mahavishnu.ingesters.content_ingester import ContentIngester

pytestmark = pytest.mark.req(["REQ-INGEST-001", "REQ-INGEST-005"])

GETADDRINFO_TARGET = "mahavishnu.mcp.crow.path_security.socket.getaddrinfo"


def _make_ingester() -> ContentIngester:
    """Build a ContentIngester without running ``__init__``."""
    return ContentIngester.__new__(ContentIngester)


def _resolved(
    address: str,
    *,
    family: int | None = None,
) -> list[tuple[Any, ...]]:
    """Build a ``socket.getaddrinfo`` result for a single address."""
    if family is None:
        family = socket.AF_INET6 if ":" in address else socket.AF_INET
    if family == socket.AF_INET6:
        sockaddr: tuple[Any, ...] = (address, 443, 0, 0)
    else:
        sockaddr = (address, 443)
    return [(family, socket.SOCK_STREAM, 6, "", sockaddr)]


class TestContentIngesterSsrf:
    """SSRF guard behaviour in ``ContentIngester._validate_url``."""

    def test_public_ipv4_allowed(self) -> None:
        ing = _make_ingester()
        with patch(GETADDRINFO_TARGET, return_value=_resolved("93.184.216.34")):
            ing._validate_url("https://example.com")

    def test_public_ipv6_allowed(self) -> None:
        ing = _make_ingester()
        with patch(
            GETADDRINFO_TARGET,
            return_value=_resolved("2606:2800:220:1:248:1893:25c8:1946"),
        ):
            ing._validate_url("https://example.com")

    @pytest.mark.parametrize(
        "url",
        [
            "ftp://example.com/file",
            "file:///etc/passwd",
            "gopher://localhost/",
        ],
    )
    def test_blocked_schemes(self, url: str) -> None:
        ing = _make_ingester()
        with pytest.raises(ValueError, match="Blocked scheme"):
            ing._validate_url(url)

    def test_missing_hostname(self) -> None:
        ing = _make_ingester()
        with pytest.raises(ValueError, match="no hostname"):
            ing._validate_url("http://")

    @pytest.mark.parametrize(
        "hostname",
        [
            "localhost",
            "metadata.google.internal",
            "kubernetes.default",
            "sub.localhost",
        ],
    )
    def test_blocked_hostnames(self, hostname: str) -> None:
        ing = _make_ingester()
        with pytest.raises(ValueError, match="Blocked hostname"):
            ing._validate_url(f"http://{hostname}/path")

    @pytest.mark.parametrize(
        "address",
        [
            "10.0.0.1",
            "172.16.0.1",
            "192.168.1.1",
            "127.0.0.1",
            "169.254.169.254",
            "0.0.0.0",
            "224.0.0.1",
            "240.0.0.1",
            "100.64.0.1",
            "::1",
            "fe80::1",
            "fc00::1",
            "fd12:3456:789a::1",
            "::",
            "::ffff:127.0.0.1",
        ],
    )
    def test_blocked_ip_ranges(self, address: str) -> None:
        ing = _make_ingester()
        with patch(GETADDRINFO_TARGET, return_value=_resolved(address)):
            with pytest.raises(ValueError, match="Blocked IP range"):
                ing._validate_url("https://evil.example.com")

    def test_dual_homed_host_blocked(self) -> None:
        ing = _make_ingester()
        results = _resolved("93.184.216.34") + _resolved("10.0.0.1")
        with patch(GETADDRINFO_TARGET, return_value=results):
            with pytest.raises(ValueError, match="Blocked IP range"):
                ing._validate_url("https://dual-homed.example.com")

    def test_dns_resolution_failure(self) -> None:
        ing = _make_ingester()
        with (
            patch(
                GETADDRINFO_TARGET,
                side_effect=socket.gaierror("DNS failed"),
            ),
            pytest.raises(ValueError, match="DNS resolution failed"),
        ):
            ing._validate_url("https://nonexistent.invalid")

    def test_invalid_port_rejected(self) -> None:
        ing = _make_ingester()
        with pytest.raises(ValueError, match="Port out of range"):
            ing._validate_url("https://example.com:99999/")
