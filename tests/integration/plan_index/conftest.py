"""Shared fixtures for plan_index e2e tests.

Exercises the five ``plan_*`` MCP tools through a real FastMCP server
constructed in-process, with a ``FakeMCP``-backed :class:`PlanIndexStore`
injected via the ``store_provider`` DI parameter on
``register_plan_tools``. The conftest mirrors the integration-test pattern
already used in ``tests/unit/test_goal_team_tools.py``: build a real
FastMCP, register the tools, then call them via the standard
``mcp.call_tool(...)`` coroutine (the same path a JSON-RPC client at
``/mcp`` exercises in production).

Why in-process rather than a subprocess boot of ``mahavishnu mcp start``
as the brief's header suggests:

1. ``mahavishnu mcp start`` does NOT accept ``--profile``; the CLI's
   ``mcp start`` command exposes only ``--host``/``--port``.
2. The production wire that mounts ``register_plan_tools`` into any
   ``PROFILE_REGISTRATIONS[ToolProfile.*]`` list is Task 12 work; until
   that ships, ``mcp start`` registers zero plan_index tools regardless
   of profile.
3. The env vars the brief header assumes — ``MAHAVISHNU_PLAN_INDEX_MCP_URL``
   and ``MAHAVISHNU_DEV_BYPASS_TOKEN`` — are not implemented anywhere in
   this repo (verified by grep).
4. ``tests/integration/jot/test_read_e2e.py`` documents the same
   subprocess path as unreliable and marks it ``@pytest.mark.slow`` /
   skipped in CI.

In-process FastMCP reaches the EXACT same wiring: ``register_plan_tools``
runs its ``@mcp.tool(name=...)`` decorator on the real ``FastMCP``
instance, the ``require_mcp_auth`` decorator wraps each tool body, and
the JSON-RPC layer presents them at ``/mcp``. That is the §4 gate the
brief is after.

The harness itself -- the permissive RBAC fake and the envelope-unwrapping
call helper -- lives in ``tests/integration/mcp_tool_harness.py``, because
the execution-index e2e test has to sit at the ``tests/integration/`` root
(the ``audit_mcp_tool_e2e.py`` scan does not recurse) and could not reach a
helper defined one directory deeper. One implementation of "build a server,
call a tool, unwrap the envelope", shared by both suites.
"""

from __future__ import annotations

from typing import Any

from fastmcp import FastMCP
import pytest

from mahavishnu.mcp.tools.plan_tools import register_plan_tools
from mahavishnu.plan_index.store import PlanIndexStore
from mahavishnu.plan_index.testing import FakeMCP
from tests.integration import mcp_tool_harness
from tests.integration.mcp_tool_harness import FakeRBAC


@pytest.fixture
def store() -> PlanIndexStore:
    """A fresh ``FakeMCP``-backed :class:`PlanIndexStore` for each test.

    Using ``FakeMCP`` (not a real MCP subprocess) means each test
    starts with a clean substrate — no rebuilder cycles, no last_rebuild,
    no records. The Round-2 tests at the bottom of the suite depend on
    that contract.
    """
    return PlanIndexStore(FakeMCP())


@pytest.fixture
def rbac() -> FakeRBAC:
    """A fresh permissive fake RBAC manager for each test."""
    return FakeRBAC()


@pytest.fixture
def mcp(store: PlanIndexStore, rbac: FakeRBAC) -> FastMCP:
    """A real FastMCP server with the ``plan_*`` tools registered.

    ``register_plan_tools`` requires a keyword-only ``store_provider`` —
    we pass the per-test ``store`` fixture so any tools written by one
    test are visible to that same test only. A :class:`FakeRBAC`
    manager is wired by default so the auth gate fires
    ``check_permission`` (Task 11.7). Tests that want to exercise the
    missing-rbac-manager path build their own server inline.
    """
    server = FastMCP("plan_index-test")
    # The plan-index surfaces need the fleet credential as well as the
    # RBAC grant (REQ-EXECIDX-014). These suites stand in for a fleet
    # client, so they present one.
    mcp_tool_harness.present_the_fleet_credential(server)

    def provider() -> PlanIndexStore:
        return store

    register_plan_tools(server, store_provider=provider, rbac_manager=rbac)
    return server


@pytest.fixture
def call_tool(mcp: FastMCP) -> Any:
    """Async-style callable: ``await call_tool('mahavishnu_plan_list', {'status': 'active'})``.

    Exposed as a fixture (rather than a pytest-asyncio helper) to avoid
    a fixture-loop with pytest-asyncio's ``@pytest.mark.asyncio`` wiring
    and to keep the call-site signature short.
    """

    async def _bound(
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        user_id: str | None = "test-user",
    ) -> Any:
        # Through the module, not the bare name: this fixture is called
        # ``call_tool`` too, and the bare name inside this body would
        # resolve to the fixture rather than to the harness helper.
        return await mcp_tool_harness.call_tool(
            mcp, tool_name, arguments, user_id=user_id
        )

    return _bound
