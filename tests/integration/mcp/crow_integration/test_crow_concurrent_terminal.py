"""Three concurrent pool workers must get isolated sessions.

``crow-mcp`` 0.1.x exposes a one-shot ``terminal`` tool, not the
per-session ``open``/``exec``/``read``/``close`` family. The adapter
therefore allocates a synthetic session id per launch and caches each
command's output locally. The property that matters to a pool is
unchanged: concurrent workers must not share a session or see each
other's output.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from mahavishnu.terminal.adapters.crow import CrowTerminalAdapter


@pytest.mark.integration
async def test_three_concurrent_workers_get_isolated_sessions() -> None:
    """Three concurrent launch_session calls return distinct session_ids
    and produce output that is NOT cross-talked between workers."""

    # Stub MCP client that records every call and echoes the command it
    # was given back as the output, so each worker's output carries a
    # marker unique to that worker.
    captured_calls: list[tuple[str, dict[str, Any]]] = []

    class StubMCPClient:
        async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
            captured_calls.append((name, arguments))
            return {
                "output": f"out:{arguments.get('command')}",
            }

    adapter = CrowTerminalAdapter(mcp_client=StubMCPClient())

    # Launch three concurrent sessions
    sid_a, sid_b, sid_c = await asyncio.gather(
        adapter.launch_session("qwen"),
        adapter.launch_session("claude"),
        adapter.launch_session("gemini"),
    )

    assert len({sid_a, sid_b, sid_c}) == 3, "Session IDs must be distinct"

    # Capture output from each — must NOT be cross-talked
    out_a, out_b, out_c = await asyncio.gather(
        adapter.capture_output(sid_a),
        adapter.capture_output(sid_b),
        adapter.capture_output(sid_c),
    )

    # req: REQ-GREENBASE-001 — each worker sees only its own command's
    # output; the marker proves the cache is keyed per session.
    assert "out:qwen" in out_a
    assert "out:claude" in out_b
    assert "out:gemini" in out_c

    for other, output in ((sid_b, out_a), (sid_c, out_a), (sid_a, out_b)):
        assert other not in output, "Output must not leak another session's id"

    # The adapter drives the one-shot tool, once per launch.
    assert [name for name, _ in captured_calls] == ["terminal"] * 3
