"""The shared in-process FastMCP harness for the plan-tool e2e tests.

Two suites exercise the ``plan_*`` tools, and they live at different
depths:

- ``tests/integration/plan_index/`` — the five store-backed tools.
- ``tests/integration/test_mahavishnu_plan_execution_e2e.py`` — the
  execution-index tool, which walks the corpus rather than the store.

The second one has to live at the ``tests/integration/`` **root**:
``scripts/audit_mcp_tool_e2e.py`` sets
``INTEGRATION_DIR = Path("tests") / "integration"`` and looks for
``test_{stem}_e2e.py`` there **without recursing**. A file one level
deeper is invisible to the audit, which is why the five plan tools are
baselined e2e gaps.

So the harness cannot live in the ``plan_index`` conftest -- the root
file could not reach it. It lives here instead, and both suites import
it. One implementation of "build a server, call a tool, unwrap the
envelope", so the two suites cannot drift in how they talk to FastMCP.

Why in-process rather than a subprocess boot of ``mahavishnu mcp start``:

1. ``mahavishnu mcp start`` does NOT accept ``--profile``; the CLI's
   ``mcp start`` command exposes only ``--host``/``--port``.
2. ``mcp start`` registers zero plan_index tools regardless of profile
   until the profile wiring ships.
3. The env vars a subprocess boot would assume --
   ``MAHAVISHNU_PLAN_INDEX_MCP_URL`` and ``MAHAVISHNU_DEV_BYPASS_TOKEN``
   -- are not implemented anywhere in this repo (verified by grep).
4. ``tests/integration/jot/test_read_e2e.py`` documents the same
   subprocess path as unreliable and marks it ``@pytest.mark.slow`` /
   skipped in CI.

In-process FastMCP reaches the EXACT same wiring: ``register_plan_tools``
runs its ``@mcp.tool(name=...)`` decorator on the real ``FastMCP``
instance, the ``require_mcp_auth`` decorator wraps each tool body, and
the JSON-RPC layer presents them at ``/mcp``.

Two things the suites need from that wiring, and why:

* **The fleet credential.** ``READ_PLAN_INDEX`` is satisfied only when
  the request also presents the credential (REQ-EXECIDX-014), so the
  servers here carry
  :func:`present_the_fleet_credential` — the in-process stand-in for a
  client that has already presented one.
* **A session.** The calls go through FastMCP's in-memory
  :class:`fastmcp.Client` rather than ``mcp.call_tool()`` directly,
  because ``set_state`` refuses to write without a session and the
  middleware needs one to record the credential. The client is also
  the real client-to-server path, so the suites exercise the same
  middleware chain production does.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from fastmcp import Client
from fastmcp.exceptions import ToolError
from mcp_common.fastmcp import Middleware

from mahavishnu.core.permissions import Permission
from mahavishnu.mcp.fleet_auth import FLEET_CREDENTIAL_STATE_KEY

if TYPE_CHECKING:
    from fastmcp import FastMCP
    from fastmcp.server.middleware.middleware import CallNext, MiddlewareContext

logger = logging.getLogger(__name__)


class _PresentsTheFleetCredential(Middleware):
    """Records the fleet credential's verification in Context state.

    The production middleware (:class:`mahavishnu.mcp.middleware.
    auth_context.AuthContextMiddleware`) reads the credential out of the
    HTTP ``Authorization`` header and records what it verified in
    Context state. There is no HTTP request in-process, so this stands
    in for a client that has already presented one: it records the
    same Context-state flag, which is what the auth gate reads.

    The plan-index surfaces are gated on ``READ_PLAN_INDEX``, which is
    satisfied only when the request also presents the credential
    (REQ-EXECIDX-014) -- so a suite that stands in for a fleet client
    has to present one.
    """

    async def on_call_tool(
        self, context: MiddlewareContext[Any], call_next: CallNext[Any, Any]
    ) -> Any:
        fastmcp_ctx = getattr(context, "fastmcp_context", None)
        if fastmcp_ctx is not None:
            try:
                await fastmcp_ctx.set_state(FLEET_CREDENTIAL_STATE_KEY, True)
            except Exception as exc:  # noqa: BLE001, RUF100
                # Best-effort: the gate reads the flag and denies when
                # it is absent, which is the same answer as a client
                # that presented no credential.
                logger.debug("could not record the fleet credential: %s", exc)
        return await call_next(context)


def present_the_fleet_credential(mcp: FastMCP) -> FastMCP:
    """Attach the credential-presenting middleware to ``mcp``.

    Args:
        mcp: The server to attach the middleware to.

    Returns:
        The same server, so the call can be chained.
    """
    mcp.add_middleware(_PresentsTheFleetCredential())
    return mcp


class FakeRBAC:
    """Permissive fake RBAC manager for the plan-tool e2e suites.

    Default-deny with a wildcard grant for callers the suite treats as
    trusted (the ``test-user`` default and a few named accounts used by
    negative tests). Tests that want to exercise the PERMISSION_DENIED
    path pass a user_id NOT in the grant map.
    """

    def __init__(self) -> None:
        # (user_id, repo, permission) -> allowed
        self.grants: dict[tuple[str, str, str], bool] = {
            ("test-user", "*", Permission.READ_PLAN_INDEX.value): True,
            ("alice", "*", Permission.READ_PLAN_INDEX.value): True,
        }
        self.calls: list[tuple[str, str, Permission]] = []

    async def check_permission(
        self, user_id: str, repo: str, permission: Permission
    ) -> bool:
        self.calls.append((user_id, repo, permission))
        return bool(self.grants.get((user_id, repo, permission.value)))


async def call_tool(
    mcp: FastMCP,
    tool_name: str,
    arguments: dict[str, Any] | None = None,
    *,
    user_id: str | None = "test-user",
) -> Any:
    """Invoke a tool by name and unwrap the MCP ``ToolResult`` envelope.

    Tool functions registered by ``plan_tools`` return either:

      * a ``dict`` (the read tools), or
      * a ``list[dict]`` (``plan_search``), or
      * a ``dict`` ``{"status": "error", "error_code": "AUTH_REQUIRED", ...}``
        when ``require_mcp_auth`` denies a missing-``user_id`` call.

    When the tool body raises (``PlanNotFoundError``, ``ValueError``,
    etc.), FastMCP re-raises as ``fastmcp.exceptions.ToolError`` with the
    original message in the exception text. The helper catches that
    and converts it into a synthetic envelope dict whose ``"error"``
    field carries the original exception text -- tests that drive the
    error path can assert on the class-name substring.

    FastMCP's ``call_tool`` returns a ``ToolResult`` whose
    ``structured_content`` is wrapped under the bare key ``"result"`` for
    schema-less tools (our case -- none of the tools declare an
    ``output_schema``). Tests that want the raw return value therefore
    need to unwrap ``structured_content["result"]`` for happy paths, or
    return the whole envelope when the error path is in play.

    ``user_id`` is forwarded by default -- the ``require_mcp_auth``
    decorator returns the ``AUTH_REQUIRED`` envelope when omitted
    (REQ-PLAN-010; verified by ``tests/unit/mcp/test_plan_tools_auth_gate.py``).
    Tests that intentionally exercise the missing-user-id path call
    ``call_tool(..., user_id=None)`` to inspect the envelope shape.

    The server must carry
    :func:`present_the_fleet_credential`: the plan-index surfaces need
    the credential as well as the RBAC grant, and a server without it
    answers every call with ``AUTH_CREDENTIAL_REQUIRED``.
    """
    args: dict[str, Any] = dict(arguments or {})
    if user_id is not None:
        args["user_id"] = user_id

    try:
        # The in-memory client, not ``mcp.call_tool()`` directly: the
        # raw call path has no session, and FastMCP's ``set_state``
        # refuses to write without one. The client opens a session, so
        # the middleware can record the credential verification in
        # Context state exactly as it does over HTTP — and the tool
        # reads it back through the same channel the gate uses.
        async with Client(mcp) as client:
            result = await client.call_tool(tool_name, args)
    except ToolError as exc:
        # FastMCP wraps the original exception as ToolError("Error calling
        # tool {name!r}: {exc}"). Preserve the textual message so tests
        # can grep for the original exception class name.
        return {"status": "error", "error": str(exc), "error_code": "TOOL_ERROR"}

    structured = getattr(result, "structured_content", None)
    if structured is None:
        # Fall back to parsing the text content payload.
        if getattr(result, "content", None):
            import json

            text = result.content[0].text
            try:
                return json.loads(text)
            except ValueError, TypeError:
                return text
        return result

    # Auth-gate envelopes are returned as-is (no "result" wrapper).
    if isinstance(structured, dict) and set(structured).issuperset(
        {"status", "error_code"}
    ):
        return structured

    # Tools without an output_schema get wrapped as ``{"result": <value>}``.
    if isinstance(structured, dict) and "result" in structured and len(structured) == 1:
        return structured["result"]

    return structured
