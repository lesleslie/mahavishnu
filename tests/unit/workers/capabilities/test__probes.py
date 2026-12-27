"""Tests for ``resolve_probe_endpoint`` after the Bifrost retirement.

Probes always target the direct provider endpoint in ``PROVIDER_PROBES``;
no gateway routing is consulted.
"""

from __future__ import annotations

import pytest

from mahavishnu.workers.capabilities._probes import (
    PROVIDER_PROBES,
    _check_endpoint_scheme,
    _probe_auth_headers,
    resolve_probe_endpoint,
)


def test_direct_probe_keeps_the_bearer_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """Direct providers use ``Authorization: Bearer``."""
    monkeypatch.setenv("MINIMAX_API_KEY", "upstream-provider-key")

    headers, reason = _probe_auth_headers(
        "minimax", "MINIMAX_API_KEY", "https://api.minimax.io/v1/models"
    )

    assert reason == ""
    assert headers == {"Authorization": "Bearer upstream-provider-key"}


def test_missing_credential_reports_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MINIMAX_API_KEY", raising=False)
    headers, reason = _probe_auth_headers(
        "minimax", "MINIMAX_API_KEY", "https://api.minimax.io/v1/models"
    )
    assert headers is None
    assert reason == "missing"


def test_loopback_http_is_allowed_to_carry_a_secret() -> None:
    """Loopback traffic never leaves the machine, so plain http is safe there."""
    assert (
        _check_endpoint_scheme("http://127.0.0.1:8081/v1/models", has_secret=True)
        is None
    )
    assert (
        _check_endpoint_scheme("http://localhost:8471/v1/models", has_secret=True)
        is None
    )


def test_remote_http_still_rejects_a_secret() -> None:
    """The exemption is loopback-only; it must not weaken remote endpoints."""
    assert _check_endpoint_scheme("http://evil.example/v1/models", has_secret=True) == (
        "insecure_endpoint"
    )
    assert (
        _check_endpoint_scheme("http://api.minimax.io/v1/models", has_secret=True)
        == "insecure_endpoint"
    )


class TestResolveProbeEndpoint:
    """``resolve_probe_endpoint`` returns the direct provider endpoint."""

    @pytest.mark.parametrize("provider", ["minimax", "anthropic", "openai", "qwen"])
    def test_probe_returns_direct_provider_endpoint(self, provider: str) -> None:
        assert resolve_probe_endpoint(provider) == PROVIDER_PROBES[provider][1]

    def test_minimax_endpoint_is_direct(self) -> None:
        assert resolve_probe_endpoint("minimax") == "https://api.minimax.io/v1/models"

    def test_probe_raises_keyerror_for_unknown_provider(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Unknown providers propagate ``KeyError`` — caller bug."""
        with pytest.raises(KeyError):
            resolve_probe_endpoint("not-a-real-provider")
