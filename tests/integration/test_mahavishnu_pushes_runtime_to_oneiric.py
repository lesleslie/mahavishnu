"""Integration test: Mahavishnu pushes runtime facts to Oneiric.

Three scenarios, each guarded so the suite skips cleanly when the Oneiric
MCP endpoint is offline or the ``mahavishnu`` service token has not been
provisioned yet (token provisioning is Plan #16 Task 14):

* ``test_mahavishnu_boot_pushes_runtime_to_oneiric`` — drive the real
  :meth:`MahavishnuApp.report_runtime_facts` (one ``CommonMCPClient``
  session, five report arguments, service token) against the live Oneiric
  endpoint, assert every adapter reports ``status=ok``, then poll
  ``oneiric_list_adapters`` until the reported engine entries appear.

* ``test_mahavishnu_list_adapters_preserves_legacy_wire_shape`` — call
  the ``list_adapters`` path via ``RuntimeFactsBuilder``, assert the
  response has legacy keys ``adapters``, ``count``, ``available_names``
  and that each ``adapters[*]`` row has the legacy sub-keys ``enabled``,
  ``health``, ``type``, ``features``.

* ``test_mahavishnu_second_push_reports_every_adapter`` — invoke
  :meth:`MahavishnuApp.report_runtime_facts` a second time to simulate an
  explicit reconfigure tick and assert every adapter is accepted again.

Follow-up (not asserted here): the 5 s watcher in
``MahavishnuApp.start_runtime_facts_watcher`` still probes Oneiric with a
raw un-handshaken ``tools/call`` POST, which the post-rollout server can
answer with HTTP 400 and leave the watcher disabled, and it reads
``cycles_total`` from the raw JSON-RPC body rather than
``structuredContent``. Watcher-driven pushes are therefore not expected
until that probe is migrated to ``CommonMCPClient``.

Marked with ``@pytest.mark.integration`` AND ``@pytest.mark.slow`` per
project conventions. asyncio_mode is ``auto`` per project pyproject, so
no ``@pytest.mark.asyncio`` decorator.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

from mcp_common.auth.exceptions import (
    LocalTokenFilePermissionError,
    LocalTokenNotFoundError,
)
from mcp_common.auth.local_token import resolve_service_token
from mcp_common.clients.common_mcp_client import (
    CommonMCPClient,
    MCPClientError,
    tool_result_payload,
)
import pytest

from mahavishnu.core.app import MahavishnuApp
from mahavishnu.core.resilience import CircuitBreaker

pytestmark = [pytest.mark.integration, pytest.mark.slow]

ONEIRIC_MCP_URL = "http://127.0.0.1:8681/mcp"
PUSH_TIMEOUT_SECONDS = 5.0
REGISTRY_PROPAGATION_TIMEOUT_SECONDS = 30.0
REGISTRY_POLL_INTERVAL_SECONDS = 1.0
EXPECTED_ADAPTERS: tuple[str, ...] = ("prefect", "llamaindex", "agno", "worker")
LEGACY_TOP_LEVEL_KEYS: tuple[str, ...] = ("adapters", "count", "available_names")
LEGACY_ADAPTER_KEYS: tuple[str, ...] = ("enabled", "health", "type", "features")
PUSH_LOGGER = "mahavishnu.app.report_runtime_facts"


class _StubAdapter:
    """Minimal stand-in for an OrchestratorAdapter."""

    def __init__(self, key: str) -> None:
        self.provider = key
        self.version = "1.0.0"
        self.capabilities = [f"{key}.execute"]
        self.enabled = True
        self.metadata: dict[str, Any] = {"adapter_key": key}


def _resolve_token_or_skip() -> str:
    """Return the mahavishnu service token, or skip when it is absent."""
    try:
        return resolve_service_token("mahavishnu")
    except (LocalTokenNotFoundError, LocalTokenFilePermissionError) as exc:
        pytest.skip(
            "mahavishnu service token unavailable "
            f"({type(exc).__name__}); provision it before running this test"
        )


async def _call_tool(
    token: str, name: str, arguments: dict[str, Any]
) -> tuple[bool, dict[str, Any]]:
    """Call one Oneiric tool over a fresh ``CommonMCPClient`` session."""
    async with CommonMCPClient(
        ONEIRIC_MCP_URL, timeout=PUSH_TIMEOUT_SECONDS, token=token
    ) as client:
        result = await client.call_tool(name, arguments, timeout=PUSH_TIMEOUT_SECONDS)
        return tool_result_payload(result)


async def _oneiric_reachable(token: str) -> bool:
    """Probe the Oneiric MCP endpoint with a cheap health call."""
    try:
        ok, _payload = await _call_tool(token, "oneiric_get_health", {})
    except MCPClientError, OSError:
        return False
    return ok


def _build_app() -> MahavishnuApp:
    """Bare ``MahavishnuApp`` carrying the four canonical engine adapters."""
    app = MahavishnuApp.__new__(MahavishnuApp)
    app.adapters = {name: _StubAdapter(name) for name in EXPECTED_ADAPTERS}
    app.runtime_facts_lock = asyncio.Lock()
    app.circuit_breaker = CircuitBreaker(threshold=5, timeout=60)
    return app


def _registry_mentions(payload: dict[str, Any], key: str) -> bool:
    """True when a listed adapter entry carries ``key``."""
    entries = payload.get("adapters")
    if not isinstance(entries, list):
        return False
    return any(
        isinstance(entry, dict) and key in json.dumps(entry, sort_keys=True)
        for entry in entries
    )


async def _wait_for_registry(token: str) -> list[str]:
    """Poll ``oneiric_list_adapters``; return the adapters still missing."""
    deadline = time.monotonic() + REGISTRY_PROPAGATION_TIMEOUT_SECONDS
    missing = list(EXPECTED_ADAPTERS)
    while time.monotonic() < deadline:
        ok, payload = await _call_tool(token, "oneiric_list_adapters", {})
        if ok:
            missing = [
                name
                for name in EXPECTED_ADAPTERS
                if not _registry_mentions(payload, name)
            ]
            if not missing:
                return []
        await asyncio.sleep(REGISTRY_POLL_INTERVAL_SECONDS)
    return missing


async def test_mahavishnu_boot_pushes_runtime_to_oneiric(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """After ``report_runtime_facts``, Oneiric lists all 4 engine adapters."""
    token = _resolve_token_or_skip()
    if not await _oneiric_reachable(token):
        pytest.skip("Oneiric MCP endpoint unreachable on 127.0.0.1:8681")

    app = _build_app()
    with caplog.at_level(logging.INFO, logger=PUSH_LOGGER):
        await app.report_runtime_facts()

    for adapter in EXPECTED_ADAPTERS:
        assert f"adapter={adapter} status=ok" in caplog.text, (
            f"adapter={adapter} was not accepted by Oneiric"
        )

    missing = await _wait_for_registry(token)
    assert not missing, (
        f"Oneiric did not reflect adapters {missing} within "
        f"{REGISTRY_PROPAGATION_TIMEOUT_SECONDS}s"
    )


async def test_mahavishnu_list_adapters_preserves_legacy_wire_shape() -> None:
    """``list_adapters`` MUST return the legacy wire shape.

    Pins the v3 contract: response has legacy top-level keys
    ``adapters``, ``count``, ``available_names``; each ``adapters[*]``
    row carries the legacy sub-keys ``enabled``, ``health``, ``type``,
    ``features``. The Oneiric report arguments MUST NOT leak into this
    tool — they are assembled only inside ``report_runtime_facts``.
    """
    from mahavishnu.core.runtime_facts import RuntimeFactsBuilder

    app = _build_app()
    payload = RuntimeFactsBuilder(app).build_all()

    # Top-level shape: exactly the legacy keys.
    assert set(payload.keys()) == set(LEGACY_TOP_LEVEL_KEYS), (
        f"unexpected top-level keys; got {set(payload.keys())}, "
        f"want {set(LEGACY_TOP_LEVEL_KEYS)}"
    )
    assert payload["count"] == len(EXPECTED_ADAPTERS), (
        f"count={payload['count']} but {len(EXPECTED_ADAPTERS)} adapters exist"
    )
    assert sorted(payload["available_names"]) == sorted(EXPECTED_ADAPTERS), (
        f"available_names={payload['available_names']} mismatch"
    )

    # Per-adapter shape: legacy sub-keys only.
    for name in EXPECTED_ADAPTERS:
        row = payload["adapters"].get(name)
        assert row is not None, f"adapter {name} missing from payload"
        assert set(row.keys()) == set(LEGACY_ADAPTER_KEYS), (
            f"adapter {name} sub-keys {set(row.keys())} != {set(LEGACY_ADAPTER_KEYS)}"
        )
        assert isinstance(row["enabled"], bool)
        assert isinstance(row["health"], str)
        assert isinstance(row["type"], str)
        assert isinstance(row["features"], list)

    # Negative assertion: report-shaped keys MUST NOT leak.
    forbidden_keys = {"success", "registry", "runtime", "domain", "caller_component"}
    leaked = forbidden_keys & set(payload.keys())
    assert not leaked, f"report keys {leaked} leaked into list_adapters response"


async def test_mahavishnu_second_push_reports_every_adapter(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A second explicit ``report_runtime_facts`` call is accepted again.

    This is an explicit call, not a watcher tick: the 5 s watcher's raw
    probe is a recorded follow-up (see the module docstring).
    """
    token = _resolve_token_or_skip()
    if not await _oneiric_reachable(token):
        pytest.skip("Oneiric MCP endpoint unreachable on 127.0.0.1:8681")

    app = _build_app()
    await app.report_runtime_facts()

    caplog.clear()
    with caplog.at_level(logging.INFO, logger=PUSH_LOGGER):
        await app.report_runtime_facts()

    for adapter in EXPECTED_ADAPTERS:
        assert f"adapter={adapter} status=ok" in caplog.text, (
            f"second push did not accept adapter={adapter}"
        )
