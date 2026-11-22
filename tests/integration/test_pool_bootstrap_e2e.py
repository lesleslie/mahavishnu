"""End-to-end integration test for the pool bootstrap flow.

Verifies the wiring contract from docs/plans/2026-10-09-pool-bootstrap-mcp-tool.md
Commit 2: simulate the SessionStart hook calling mcp__mahavishnu__mahavishnu_pool_bootstrap
via JSON-RPC 2.0, confirm the registry goes from 0 pools to 1 pool.

The client here speaks the same wire protocol the repo's production
clients speak (``.claude/hooks/_bodai_mcp_client.py``,
``mahavishnu/_main_cli.py``, ``scripts/check_mcp_tool_surface.py``):
FastMCP's streamable-HTTP transport is stateful, so a bare ``tools/call``
without the ``initialize`` handshake is answered with HTTP 400
"Missing session ID", and successful calls come back SSE-framed.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from typing import TYPE_CHECKING, Any

import httpx
import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = pytest.mark.integration

# FastMCP's streamable-HTTP transport lives at /mcp (not /tools/<name>).
# See fastmcp/settings.py:201 and mahavishnu/mcp/crow/raw_jsonrpc.py:234.
MCP_PATH = "/mcp"

_HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json, text/event-stream",
}


def _mcp_url() -> str:
    return os.environ.get("MAHAVISHNU_MCP_URL", "http://localhost:8680")


def _is_mcp_reachable() -> bool:
    """Skip the test if the MCP server isn't running locally."""
    try:
        with httpx.Client(timeout=1.0) as client:
            response = client.get(f"{_mcp_url()}/health")
            return response.status_code in (200, 503)
    except Exception:  # best-effort operation — broad catch is the documented contract  # best-effort operation — broad catch is the documented contract  # noqa: BLE001, RUF100
        return False


def _jsonrpc(method: str, params: dict[str, object]) -> dict[str, object]:
    """Build a JSON-RPC 2.0 request body."""
    return {
        "jsonrpc": "2.0",
        "id": str(uuid.uuid4()),
        "method": method,
        "params": params,
    }


def _parse_body(text: str) -> dict[str, Any]:
    """Decode a JSON-RPC response, SSE-framed or plain JSON.

    FastMCP's streamable-HTTP transport answers with
    ``event: message\\ndata: {...}``; some transports answer with plain
    JSON. Accept either.
    """
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("data:"):
            continue
        payload = stripped[len("data:") :].strip()
        if not payload or payload == "[DONE]":
            continue
        try:
            parsed = json.loads(payload)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise RuntimeError(f"unexpected JSON-RPC body: {parsed!r}")
    return parsed


def _init_session(client: httpx.Client) -> str:
    """Run the ``initialize`` handshake and return the session id.

    The server issues an ``mcp-session-id`` header that every subsequent
    request on the logical session must echo.
    """
    body = _jsonrpc(
        "initialize",
        {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "mahavishnu-pool-bootstrap-e2e", "version": "1"},
        },
    )
    response = client.post(f"{_mcp_url()}{MCP_PATH}", json=body, headers=_HEADERS, timeout=10.0)
    response.raise_for_status()
    session_id = response.headers.get("mcp-session-id", "")

    notify = client.post(
        f"{_mcp_url()}{MCP_PATH}",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        headers={**_HEADERS, "mcp-session-id": session_id},
        timeout=10.0,
    )
    notify.raise_for_status()
    return session_id


def _call_tool(
    client: httpx.Client,
    name: str,
    session_id: str,
    arguments: dict[str, object] | None = None,
) -> dict[str, object]:
    """Invoke a tool via FastMCP's JSON-RPC 2.0 tools/call endpoint.

    Returns the unwrapped result dict. Raises on JSON-RPC error.
    """
    envelope = _jsonrpc("tools/call", {"name": name, "arguments": arguments or {}})
    response = client.post(
        f"{_mcp_url()}{MCP_PATH}",
        json=envelope,
        headers={**_HEADERS, "mcp-session-id": session_id},
        timeout=5.0,
    )
    response.raise_for_status()
    body = _parse_body(response.text)
    if "error" in body:
        raise RuntimeError(f"JSON-RPC error: {body['error']}")
    result = body.get("result", {})
    if isinstance(result, dict) and "structuredContent" in result:
        return result["structuredContent"]
    if isinstance(result, dict) and "content" in result and result["content"]:
        first = result["content"][0]
        if isinstance(first, dict) and "text" in first:
            return json.loads(first["text"])
    if isinstance(result, dict):
        return result
    raise RuntimeError(f"unexpected JSON-RPC result shape: {result!r}")


@pytest.fixture
def _session() -> Iterator[tuple[httpx.Client, str]]:
    """An MCP client with the stateful handshake already done."""
    with httpx.Client(timeout=5.0) as client:
        yield client, _init_session(client)


@pytest.mark.skipif(
    not _is_mcp_reachable(),
    reason="MCP server not reachable; start it with `mahavishnu mcp start`",
)
def test_pool_bootstrap_e2e_spawns_from_empty_then_is_a_no_op(_session) -> None:
    """pool_bootstrap spawns from an empty registry and no-ops once populated.

    Both halves assert on the same server-side pool registry — one expects
    it empty, the other expects it populated — so they cannot be two
    separate tests. The repo runs pytest with ``-n auto`` and the default
    ``load`` scheduler, which ignores ``xdist_group`` markers, so two tests
    landed on different workers and raced: one closed the pools the other
    had just created. Keeping them in one test keeps them in one ordered
    flow against one registry.

    req: REQ-GREENBASE-001
    """
    client, session_id = _session
    # 1. Close any existing pools to get a clean state (best-effort)
    try:
        _call_tool(client, "mahavishnu_pool_close_all", session_id)
        time.sleep(0.5)
    except Exception:  # best-effort operation — broad catch is the documented contract  # best-effort operation — broad catch is the documented contract  # noqa: BLE001, RUF100
        pass  # OK if pool_close_all doesn't exist or registry is already empty

    # 2. Verify empty
    health = _call_tool(client, "mahavishnu_pool_health", session_id)
    assert health.get("pools_active", -1) == 0, (
        f"setup failed: registry not empty: {health}"
    )

    # 3. Bootstrap
    result = _call_tool(client, "mahavishnu_pool_bootstrap", session_id)
    assert result["status"] in ("spawned", "warning"), (
        f"unexpected status: {result}"
    )

    # 4. Confirm the pool is now in the registry
    health_after = _call_tool(client, "mahavishnu_pool_health", session_id)
    assert health_after.get("pools_active", 0) >= 1, (
        f"bootstrap did not add a pool: {health_after}"
    )

    # 5. With the registry populated, a second bootstrap is a no-op
    again = _call_tool(client, "mahavishnu_pool_bootstrap", session_id)
    assert again["status"] == "skipped", f"expected skipped, got: {again}"
    assert again["pools_active_before"] >= 1
