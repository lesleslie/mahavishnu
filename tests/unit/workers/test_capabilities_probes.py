from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from mahavishnu.workers.capabilities._probes import (
    _probe_provider_request,
)

if TYPE_CHECKING:
    import pytest


def test_provider_request_rejects_insecure_http(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_probe_provider_request refuses http:// URLs when an API key is set."""
    monkeypatch.setenv("MINIMAX_API_KEY", "sk-test12345678abcdef")

    check = asyncio.run(
        _probe_provider_request(
            "minimax", "MINIMAX_API_KEY", "http://api.minimax.io/v1/models"
        )
    )

    assert check.status == "fail"
    assert check.safe_reason == "insecure_endpoint"


def test_provider_request_returns_missing_when_no_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When no API key is set, _probe_provider_request returns 'missing' (not insecure_endpoint)."""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    check = asyncio.run(
        _probe_provider_request(
            "openai", "OPENAI_API_KEY", "http://api.openai.com/v1/models"
        )
    )

    assert check.status == "fail"
    assert check.safe_reason == "missing"
    # No insecure_endpoint error when no token was configured.
    assert check.safe_reason != "insecure_endpoint"


def test_provider_request_accepts_https_with_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_probe_provider_request accepts https:// URLs when an API key is set (no scheme error)."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test12345678abcdef")

    check = asyncio.run(
        _probe_provider_request(
            "anthropic", "ANTHROPIC_API_KEY", "https://api.anthropic.com/v1/models"
        )
    )

    # The request will likely fail because the network is unavailable in tests,
    # but the failure reason must NOT be insecure_endpoint (the scheme check
    # must have passed).
    assert check.safe_reason != "insecure_endpoint"
