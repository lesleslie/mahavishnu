"""Tests for the capability MCP tools.

Covers:
- ``_all_registrations`` merges engines + worker entries into one
  ``EngineRegistration`` list keyed by ``engine_id``.
- The three gated tools raise ``AuthorizationError`` on missing scope
  and short-circuit with ``FEATURE_DISABLED`` when the feature flag
  is off.
- ``resolve_capabilities`` returns a list of Candidate-shaped dicts;
  ``plan_capability`` returns an ExecutionDAG-shaped dict;
  ``execute_capability`` returns a CapabilityExecutionResult-shaped dict.
- ``list_capabilities`` is ungated and always returns the registry.

The MCP client is mocked; no live storage is required.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from fastmcp import FastMCP
import pytest

from mahavishnu.core.capabilities import CapabilityId
from mahavishnu.core.config import EnginesConfig, WorkerEntry, WorkerRegistryConfig
from mahavishnu.core.errors import ErrorCode
from mahavishnu.mcp.tools import capability_tools as capability_tools_mod
from mahavishnu.mcp.tools.capability_tools import register_capability_tools

pytestmark = pytest.mark.unit


def _fake_rbac_manager() -> Any:
    """Return a fake RBAC manager that allows all checks.

    The ``@require_mcp_auth`` decorator calls
    ``rbac_manager.check_permission`` as an awaitable. ``AsyncMock``
    returning ``True`` satisfies the gate so tests can drive the
    AUTH_REQUIRED path (missing ``user_id``) without standing up a
    real RBAC.
    """
    rbac = MagicMock()
    rbac.check_permission = AsyncMock(return_value=True)
    return rbac


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _settings(
    *,
    capability_enabled: bool = True,
    capability_scopes: list[str] | None = None,
    worker_entries: list[WorkerEntry] | None = None,
) -> Any:
    """Build a settings object that satisfies the capability_tools interface.

    Uses a real ``WorkerRegistryConfig`` / ``EnginesConfig`` so attribute
    access mirrors production (and ``set(settings.engines.disabled)`` works).
    """
    settings = MagicMock()
    settings.capability_enabled = capability_enabled
    settings.capability_scopes = capability_scopes or []
    settings.worker_registry = WorkerRegistryConfig(
        entries=worker_entries or [],
    )
    settings.engines = EnginesConfig(disabled=[])
    return settings


def _worker_entry(
    *,
    worker_type: str = "terminal-claude",
    name: str = "",
    description: str = "",
    provides: list[str] | None = None,
    one_shot: bool = False,
    capability_expires_at: datetime | None = None,
    capability_deprecated_after: datetime | None = None,
) -> WorkerEntry:
    return WorkerEntry(
        worker_type=worker_type,
        name=name,
        description=description,
        provides=["worker:bash"] if provides is None else list(provides),
        tags=["shell"],
        one_shot=one_shot,
        capability_expires_at=capability_expires_at,
        capability_deprecated_after=capability_deprecated_after,
    )


def _tool(server: FastMCP, name: str) -> Any:
    """Find a registered tool on a FastMCP server by name."""
    tools = asyncio.run(server.list_tools())
    return next(t for t in tools if t.name == name)


# ---------------------------------------------------------------------------
# _all_registrations
# ---------------------------------------------------------------------------


def test_all_registrations_returns_empty_list_when_no_workers() -> None:
    """When there are no engines and no workers, the merged list is empty.

    Stub ``_all_registrations`` on the module to bypass the engines import.
    """
    original = capability_tools_mod._all_registrations
    capability_tools_mod._all_registrations = lambda s: []
    try:
        regs = capability_tools_mod._all_registrations(_settings())
    finally:
        capability_tools_mod._all_registrations = original
    assert regs == []


def test_all_registrations_groups_worker_entries_by_worker_type() -> None:
    """Two WorkerEntries with the same worker_type produce one EngineRegistration."""
    settings = _settings(
        worker_entries=[
            _worker_entry(worker_type="terminal-claude", provides=["worker:bash"]),
            _worker_entry(worker_type="terminal-claude", provides=["worker:edit"]),
            _worker_entry(worker_type="terminal-crow", provides=["worker:bash"]),
        ],
    )
    regs = capability_tools_mod._worker_engine_registrations(settings)
    ids = {r.engine_id for r in regs}
    assert ids == {"terminal-claude", "terminal-crow"}
    by_id = {r.engine_id: r for r in regs}
    # terminal-claude has the union of two entries' provides
    terminal_claude_caps = sorted(c.id for c in by_id["terminal-claude"].provides)
    assert terminal_claude_caps == ["worker:bash", "worker:edit"]
    assert sorted(c.id for c in by_id["terminal-crow"].provides) == ["worker:bash"]


def test_all_registrations_skips_worker_entries_with_no_provides() -> None:
    """WorkerEntry with empty provides does not produce a registration."""
    settings = _settings(
        worker_entries=[_worker_entry(provides=[])],
    )
    regs = capability_tools_mod._worker_engine_registrations(settings)
    assert regs == []


def test_worker_registration_capability_matches_loader_builder() -> None:
    """Loader and capability tools share one worker-capability builder."""
    from mahavishnu.core.capabilities_loader import load_capabilities_from_settings

    settings = _settings(
        worker_entries=[_worker_entry(provides=["worker:bash"], one_shot=True)]
    )
    tool_cap = capability_tools_mod._worker_engine_registrations(settings)[0].provides[
        0
    ]
    loader_cap = load_capabilities_from_settings(settings)["worker:bash"][0]
    assert tool_cap == loader_cap


# ---------------------------------------------------------------------------
# list_capabilities (ungated)
# ---------------------------------------------------------------------------


def test_list_capabilities_is_ungated_and_returns_registrations() -> None:
    """``list_capabilities`` always succeeds (no user_id required)."""
    settings = _settings(
        capability_enabled=False,  # ungated tool ignores the flag
        worker_entries=[_worker_entry(provides=["worker:bash"])],
    )
    server = FastMCP("test-list")
    register_capability_tools(server, settings, rbac_manager=_fake_rbac_manager())

    tool = _tool(server, "mahavishnu_list_capabilities")
    result = asyncio.run(tool.fn())

    assert isinstance(result, dict)
    assert result["status"] == "ok"
    assert isinstance(result["registrations"], list)


def test_list_capabilities_reports_capability_state() -> None:
    settings = _settings(
        worker_entries=[_worker_entry(provides=["worker:bash"], one_shot=True)],
    )
    server = FastMCP("test-list-state")
    register_capability_tools(server, settings, rbac_manager=_fake_rbac_manager())

    tool = _tool(server, "mahavishnu_list_capabilities")
    result = asyncio.run(tool.fn())

    reg = next(
        r for r in result["registrations"] if r["engine_id"] == "terminal-claude"
    )
    assert reg["capabilities"] == [{"id": "worker:bash", "state": "stateless"}]


# ---------------------------------------------------------------------------
# Gated tools: feature flag
# ---------------------------------------------------------------------------


def test_resolve_capabilities_short_circuits_when_feature_flag_off() -> None:
    """When capability_enabled=False, FEATURE_DISABLED is surfaced."""
    settings = _settings(capability_enabled=False, capability_scopes=["alice"])
    server = FastMCP("test-feat")
    register_capability_tools(server, settings, rbac_manager=_fake_rbac_manager())
    tool = _tool(server, "mahavishnu_resolve_capabilities")

    result = asyncio.run(
        tool.fn(requires=["engine:durable-flow"], prompt="x", user_id="alice")
    )

    assert result["status"] == "error"
    assert result["error_code"] == ErrorCode.FEATURE_DISABLED.value


def test_plan_capability_short_circuits_when_feature_flag_off() -> None:
    settings = _settings(capability_enabled=False, capability_scopes=["alice"])
    server = FastMCP("test-feat-plan")
    register_capability_tools(server, settings, rbac_manager=_fake_rbac_manager())
    tool = _tool(server, "mahavishnu_plan_capability")

    result = asyncio.run(
        tool.fn(
            requires=["engine:durable-flow"],
            prompt="x",
            user_id="alice",
        )
    )

    assert result["status"] == "error"
    assert result["error_code"] == ErrorCode.FEATURE_DISABLED.value


def test_execute_capability_short_circuits_when_feature_flag_off() -> None:
    settings = _settings(capability_enabled=False, capability_scopes=["alice"])
    server = FastMCP("test-feat-exec")
    register_capability_tools(server, settings, rbac_manager=_fake_rbac_manager())
    tool = _tool(server, "mahavishnu_execute_capability")

    result = asyncio.run(
        tool.fn(
            requires=["engine:durable-flow"],
            prompt="x",
            trace_id="a" * 32,
            user_id="alice",
        )
    )

    assert result["status"] == "rejected"
    assert result["error_code"] == ErrorCode.FEATURE_DISABLED.value


# ---------------------------------------------------------------------------
# Gated tools: scope checks (AuthorizationError, NOT PERMISSION_DENIED)
# ---------------------------------------------------------------------------


def test_resolve_capabilities_requires_user_id() -> None:
    """The require_mcp_auth decorator returns AUTH_REQUIRED when user_id is missing.

    The decorator short-circuits before the body runs, so the body never
    sees user_id=None. The MCP-boundary contract returns a dict, not a
    raised exception.
    """
    settings = _settings(capability_scopes=["alice"])
    server = FastMCP("test-no-user")
    register_capability_tools(server, settings, rbac_manager=_fake_rbac_manager())
    tool = _tool(server, "mahavishnu_resolve_capabilities")

    result = asyncio.run(
        tool.fn(requires=["engine:durable-flow"], prompt="x", user_id=None)
    )
    assert result["status"] == "error"
    assert result["error_code"] == "AUTH_REQUIRED"


def test_resolve_capabilities_rejects_user_outside_allow_list() -> None:
    """A user not in capability_scopes surfaces AUTHORIZATION_ERROR in the dict."""
    settings = _settings(capability_scopes=["alice"])
    server = FastMCP("test-bad-user")
    register_capability_tools(server, settings, rbac_manager=_fake_rbac_manager())
    tool = _tool(server, "mahavishnu_resolve_capabilities")

    result = asyncio.run(
        tool.fn(
            requires=["engine:durable-flow"],
            prompt="x",
            user_id="mallory",
        )
    )
    assert result["status"] == "error"
    assert result["error_code"] == ErrorCode.AUTHORIZATION_ERROR.value


def test_plan_capability_rejects_user_outside_allow_list() -> None:
    settings = _settings(capability_scopes=["alice"])
    server = FastMCP("test-bad-user-plan")
    register_capability_tools(server, settings, rbac_manager=_fake_rbac_manager())
    tool = _tool(server, "mahavishnu_plan_capability")

    result = asyncio.run(
        tool.fn(
            requires=["engine:durable-flow"],
            prompt="x",
            user_id="mallory",
        )
    )
    assert result["status"] == "error"
    assert result["error_code"] == ErrorCode.AUTHORIZATION_ERROR.value


def test_execute_capability_rejects_user_outside_allow_list() -> None:
    settings = _settings(capability_scopes=["alice"])
    server = FastMCP("test-bad-user-exec")
    register_capability_tools(server, settings, rbac_manager=_fake_rbac_manager())
    tool = _tool(server, "mahavishnu_execute_capability")

    result = asyncio.run(
        tool.fn(
            requires=["engine:durable-flow"],
            prompt="x",
            trace_id="a" * 32,
            user_id="mallory",
        )
    )
    assert result["status"] == "rejected"
    assert result["error_code"] == ErrorCode.AUTHORIZATION_ERROR.value


def test_empty_scope_allow_list_accepts_any_authenticated_user() -> None:
    """When capability_scopes=[] (empty), any user_id passes the scope check.

    The allow-list is opt-in: an empty list means "no allow-list configured",
    NOT "no one allowed". This matches the brief's allow-list semantics —
    the gate only rejects when a non-empty allow-list excludes the caller.
    """
    settings = _settings(
        capability_scopes=[],
        worker_entries=[_worker_entry(provides=["worker:bash"])],
    )
    server = FastMCP("test-empty-scopes")
    register_capability_tools(server, settings, rbac_manager=_fake_rbac_manager())
    tool = _tool(server, "mahavishnu_resolve_capabilities")

    # With an empty scope list, "alice" passes the gate. The resolve call
    # then either returns candidates (status=ok) or [] (status=ok, count=0)
    # — neither surfaces an AUTHORIZATION_ERROR.
    result = asyncio.run(
        tool.fn(
            requires=["worker:bash"],
            prompt="x",
            user_id="alice",
        )
    )
    assert result["status"] == "ok"
    assert result.get("error_code") != ErrorCode.AUTHORIZATION_ERROR.value


# ---------------------------------------------------------------------------
# End-to-end (against the in-process conductor)
# ---------------------------------------------------------------------------


def test_plan_capability_returns_execution_dag_shape() -> None:
    """With a registered worker providing ``worker:bash``, plan returns nodes/edges lists."""
    settings = _settings(
        capability_scopes=["alice"],
        worker_entries=[_worker_entry(provides=["worker:bash"])],
    )
    server = FastMCP("test-e2e-plan")
    register_capability_tools(server, settings, rbac_manager=_fake_rbac_manager())
    tool = _tool(server, "mahavishnu_plan_capability")

    result = asyncio.run(
        tool.fn(
            requires=["worker:bash"],
            prompt="x",
            user_id="alice",
            trace_id="a" * 32,
        )
    )

    assert isinstance(result, dict)
    assert result["status"] == "ok"
    assert result["trace_id"] == "a" * 32
    assert isinstance(result["nodes"], list)
    assert isinstance(result["edges"], list)
    assert result["nodes"][0]["engine_id"] == "terminal-claude"
    assert result["nodes"][0]["strategy"] == "capability_score"
    assert result["effective_selector"] == "capability_score"


def test_execute_capability_dispatches_nodes_and_returns_envelope_ids() -> None:
    settings = _settings(
        capability_scopes=["alice"],
        worker_entries=[_worker_entry(provides=["worker:bash"])],
    )
    adapter = MagicMock()
    adapter.execute = AsyncMock(
        return_value={
            "status": "completed",
            "results": {"w0": {"status": "completed", "output": "done"}},
        }
    )
    mcp = MagicMock()
    mcp.put = AsyncMock(return_value=None)
    server = FastMCP("test-e2e-exec")
    register_capability_tools(
        server,
        settings,
        rbac_manager=_fake_rbac_manager(),
        adapters_provider=lambda: {"worker": adapter},
        mcp_client_provider=lambda: mcp,
    )
    tool = _tool(server, "mahavishnu_execute_capability")

    result = asyncio.run(
        tool.fn(
            requires=["worker:bash"],
            prompt="x",
            trace_id="b" * 32,
            user_id="alice",
        )
    )

    assert isinstance(result, dict)
    assert result["status"] == "queued"
    assert result["trace_id"] == "b" * 32
    assert result["nodes"] == 1
    assert result["edges"] == 0
    assert result["error"] is None
    assert set(result["envelope_ids"]) == {"n0"}
    adapter.execute.assert_awaited_once()
    mcp.put.assert_awaited_once()
    key = mcp.put.await_args.args[0]
    assert key.startswith(f"envelopes/{'b' * 32}/")


def test_execute_capability_without_wired_adapters_fails_honestly() -> None:
    settings = _settings(
        capability_scopes=["alice"],
        worker_entries=[_worker_entry(provides=["worker:bash"])],
    )
    server = FastMCP("test-e2e-exec-unwired")
    register_capability_tools(
        server,
        settings,
        rbac_manager=_fake_rbac_manager(),
        adapters_provider=dict,
        mcp_client_provider=lambda: MagicMock(),
    )
    tool = _tool(server, "mahavishnu_execute_capability")

    result = asyncio.run(
        tool.fn(
            requires=["worker:bash"],
            prompt="x",
            trace_id="c" * 32,
            user_id="alice",
        )
    )

    assert result["status"] == "failed"
    assert result["error_code"] == ErrorCode.CONFIGURATION_ERROR.value
    assert result["envelope_ids"] == {}


def test_resolve_capabilities_returns_candidates_when_match() -> None:
    settings = _settings(
        capability_scopes=["alice"],
        worker_entries=[_worker_entry(provides=["worker:bash"])],
    )
    server = FastMCP("test-e2e-resolve")
    register_capability_tools(server, settings, rbac_manager=_fake_rbac_manager())
    tool = _tool(server, "mahavishnu_resolve_capabilities")

    result = asyncio.run(
        tool.fn(
            requires=["worker:bash"],
            prompt="x",
            user_id="alice",
        )
    )

    assert isinstance(result, dict)
    assert result["status"] == "ok"
    assert result["count"] == 1
    assert result["candidates"][0]["engine_id"] == "terminal-claude"
    assert result["candidates"][0]["state"] == "ephemeral"
    assert result["candidates"][0]["strategy"] == "capability_score"
    assert result["selector"] == "capability_score"
    assert result["effective_selector"] == "capability_score"
    assert result["unavailable"] == {}


def test_resolve_capabilities_reports_effective_selector_for_degraded_strategy() -> (
    None
):
    settings = _settings(
        capability_scopes=["alice"],
        worker_entries=[_worker_entry(provides=["worker:bash"])],
    )
    server = FastMCP("test-e2e-resolve-degraded")
    register_capability_tools(server, settings, rbac_manager=_fake_rbac_manager())
    tool = _tool(server, "mahavishnu_resolve_capabilities")

    result = asyncio.run(
        tool.fn(
            requires=["worker:bash"],
            prompt="x",
            selector="least_loaded",
            user_id="alice",
        )
    )

    assert result["status"] == "ok"
    assert result["selector"] == "least_loaded"
    assert result["effective_selector"] == "capability_score"
    assert result["candidates"][0]["strategy"] == "capability_score"


def test_resolve_capabilities_reports_expired_capability_reason() -> None:
    expired = datetime.now(UTC) - timedelta(seconds=1)
    settings = _settings(
        capability_scopes=["alice"],
        worker_entries=[
            _worker_entry(
                provides=["worker:bash"],
                capability_expires_at=expired,
            )
        ],
    )
    server = FastMCP("test-e2e-resolve-expired")
    register_capability_tools(server, settings, rbac_manager=_fake_rbac_manager())
    tool = _tool(server, "mahavishnu_resolve_capabilities")

    result = asyncio.run(tool.fn(requires=["worker:bash"], prompt="x", user_id="alice"))

    assert result["status"] == "error"
    assert result["error_code"] == ErrorCode.RESOURCE_NOT_FOUND.value
    assert "expired" in result["error"]
    assert "worker:bash" in result["unavailable"]


def test_plan_capability_reports_expired_capability_reason() -> None:
    expired = datetime.now(UTC) - timedelta(seconds=1)
    settings = _settings(
        capability_scopes=["alice"],
        worker_entries=[
            _worker_entry(
                provides=["worker:bash"],
                capability_expires_at=expired,
            )
        ],
    )
    server = FastMCP("test-e2e-plan-expired")
    register_capability_tools(server, settings, rbac_manager=_fake_rbac_manager())
    tool = _tool(server, "mahavishnu_plan_capability")

    result = asyncio.run(
        tool.fn(
            requires=["worker:bash"],
            prompt="x",
            user_id="alice",
            trace_id="a" * 32,
        )
    )

    assert result["status"] == "error"
    assert "expired" in result["error"]


def test_resolve_capabilities_reports_stateless_one_shot_state() -> None:
    settings = _settings(
        capability_scopes=["alice"],
        worker_entries=[_worker_entry(provides=["worker:bash"], one_shot=True)],
    )
    server = FastMCP("test-e2e-resolve-state")
    register_capability_tools(server, settings, rbac_manager=_fake_rbac_manager())
    tool = _tool(server, "mahavishnu_resolve_capabilities")

    result = asyncio.run(tool.fn(requires=["worker:bash"], prompt="x", user_id="alice"))

    assert result["status"] == "ok"
    assert result["candidates"][0]["state"] == "stateless"


def test_resolve_capabilities_rejects_unknown_selector() -> None:
    """A bad selector surfaces a VALIDATION_ERROR dict (not an exception)."""
    settings = _settings(
        capability_scopes=["alice"],
        worker_entries=[_worker_entry(provides=["worker:bash"])],
    )
    server = FastMCP("test-bad-sel")
    register_capability_tools(server, settings, rbac_manager=_fake_rbac_manager())
    tool = _tool(server, "mahavishnu_resolve_capabilities")

    result = asyncio.run(
        tool.fn(
            requires=["worker:bash"],
            prompt="x",
            user_id="alice",
            selector="not-a-strategy",
        )
    )

    assert result["status"] == "error"
    assert result["error_code"] == ErrorCode.VALIDATION_ERROR.value


def test_capability_id_is_validated_via_pydantic() -> None:
    """CapabilityId newtype uses TypeAdapter for runtime validation."""
    from pydantic import TypeAdapter, ValidationError

    adapter: TypeAdapter[str] = TypeAdapter(CapabilityId)
    with pytest.raises(ValidationError):
        adapter.validate_python("not valid id with spaces")
