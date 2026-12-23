"""Unit tests for DLQ config-to-construction propagation.

Covers the wiring gap closed in
``docs/plans/2026-07-16-dlq-fail-closed-wiring.md`` (Phase 1):
``create_dlq_integration`` must forward
``MahavishnuSettings.dlq.fail_on_opensearch_unavailable`` and
``MahavishnuSettings.dlq.max_size`` into the constructed ``DeadLetterQueue``.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

import mahavishnu.core.dead_letter_queue as dlq_module
import mahavishnu.core.dlq_integration as dlq_integration_module
from mahavishnu.core.dlq_integration import DLQ_STATE_PATH, create_dlq_integration
from mahavishnu.core.errors import ExternalServiceError


def _make_app(*, fail_closed: bool, max_size: int) -> Any:
    """Minimal app stub: just the attributes create_dlq_integration reads."""
    config = SimpleNamespace(
        dlq=SimpleNamespace(
            fail_on_opensearch_unavailable=fail_closed,
            max_size=max_size,
        ),
        # create_dlq_integration also reads dlq_integration_strategy (defaults
        # to 'automatic' in the function, so this is never actually accessed).
    )
    return SimpleNamespace(
        config=config,
        opensearch_integration=None,  # opensearch_client falls through to None
        observability=None,
        dlq=None,  # force construction
    )


def test_fail_closed_flag_propagates_from_config() -> None:
    """When config.dlq.fail_on_opensearch_unavailable=True, the DLQ must
    reflect that so ``enqueue`` honors the opt-in at runtime."""
    app = _make_app(fail_closed=True, max_size=10000)
    create_dlq_integration(app)
    assert app.dlq is not None
    assert app.dlq._fail_on_opensearch_unavailable is True


def test_fail_closed_flag_propagates_default_false() -> None:
    """Back-compat: when config says False, the DLQ stays in legacy
    silent-fallback mode (the existing 4 unit tests assume this default)."""
    app = _make_app(fail_closed=False, max_size=10000)
    create_dlq_integration(app)
    assert app.dlq is not None
    assert app.dlq._fail_on_opensearch_unavailable is False


def test_max_size_propagates_from_config() -> None:
    """dlq_integration previously read a non-existent flat ``dlq_max_size``
    attr (always defaulting to 10000). Confirm the nested-config read works."""
    app = _make_app(fail_closed=False, max_size=42)
    create_dlq_integration(app)
    assert app.dlq is not None
    assert app.dlq._max_size == 42


def test_state_path_is_shared_dlq_state_path() -> None:
    """The constructed DLQ must persist to the shared CLI/server state path."""
    app = _make_app(fail_closed=False, max_size=10000)
    create_dlq_integration(app)
    assert app.dlq is not None
    assert app.dlq._state_path == DLQ_STATE_PATH
    assert app.dlq._state_path.is_absolute()


def test_opensearch_client_comes_from_analytics_client() -> None:
    """OpenSearchIntegration exposes its client through ``analytics``."""
    fake_client = SimpleNamespace(index=AsyncMock())
    app = _make_app(fail_closed=False, max_size=10000)
    app.opensearch_integration = SimpleNamespace(
        analytics=SimpleNamespace(client=fake_client)
    )
    create_dlq_integration(app)
    assert app.dlq is not None
    assert app.dlq._opensearch is fake_client


@pytest.mark.asyncio
async def test_mock_opensearch_integration_is_not_written(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A mock OpenSearchIntegration yields a mock client treated as absent."""
    monkeypatch.setattr(
        dlq_integration_module, "DLQ_STATE_PATH", tmp_path / "tasks.json"
    )
    monkeypatch.setattr(dlq_module, "OPENSEARCH_AVAILABLE", True)
    app = _make_app(fail_closed=False, max_size=10000)
    integration = MagicMock()
    app.opensearch_integration = integration
    create_dlq_integration(app)

    assert app.dlq is not None
    mock_client = integration.analytics.client
    assert app.dlq._has_opensearch_client() is False
    await app.dlq.enqueue(
        task_id="wf_mock_client",
        task={"type": "test"},
        repos=["/repo"],
        error="boom",
    )
    mock_client.index.assert_not_called()
    assert len(await app.dlq.list_tasks()) == 1


@pytest.mark.asyncio
async def test_mock_opensearch_integration_fails_closed(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        dlq_integration_module, "DLQ_STATE_PATH", tmp_path / "tasks.json"
    )
    monkeypatch.setattr(dlq_module, "OPENSEARCH_AVAILABLE", True)
    app = _make_app(fail_closed=True, max_size=10000)
    integration = MagicMock()
    app.opensearch_integration = integration
    create_dlq_integration(app)

    assert app.dlq is not None
    with pytest.raises(ExternalServiceError):
        await app.dlq.enqueue(
            task_id="wf_mock_closed",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
        )
    integration.analytics.client.index.assert_not_called()
