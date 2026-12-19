"""Concurrent pool workers must not see each other's terminal output.

The crow-mcp server (0.1.x) exposes a **one-shot** ``terminal`` tool:
each call runs a fresh ``bash -c`` and returns that command's output
inline. There is no server-side persistent shell to attach to, so
``CrowTerminalAdapter`` keeps the ``TerminalAdapter`` session-shaped
interface stable by minting a local UUID per ``launch_session`` call and
caching that call's output under it.

The property this file protects is **isolation between concurrent
workers**: three workers running at once must each read back their own
output, and no worker's session identifier may reach the server — the
one-shot tool takes a command and nothing else, so a leaked handle would
let one worker name another's session.

This file previously asserted a per-session ``crow_terminal_open`` /
``_exec`` / ``_read`` / ``_close`` family that the installed server does
not expose. The adapter was moved to the one-shot tool in ``b892ab46``
("fix(crow): switch adapter to one-shot terminal tool + wire live
demo"); the tests were left behind and are rewritten here against the
contract the adapter actually implements.
"""

from __future__ import annotations

import asyncio
from uuid import UUID

import pytest

from mahavishnu.terminal.adapters.crow import CrowTerminalAdapter


@pytest.mark.integration
async def test_three_concurrent_workers_get_isolated_sessions() -> None:
    """Three concurrent launch_session calls stay isolated from each other.

    Each session must read back its own output rather than a sibling's,
    and the three upstream calls must carry three distinct commands.
    """
    captured_commands: list[str] = []

    class OneShotMCPClient:
        """Stub for the one-shot ``terminal`` tool.

        The real tool takes a command and returns that command's output
        inline; it has no session handle to key on.
        """

        async def call_tool(self, name: str, arguments: dict) -> dict:
            assert name == "terminal", f"unexpected tool {name!r}"
            command = arguments["command"]
            captured_commands.append(command)
            return {"output": f"out:{command}"}

    adapter = CrowTerminalAdapter(mcp_client=OneShotMCPClient())

    # Launch three concurrent sessions
    sid_a, sid_b, sid_c = await asyncio.gather(
        adapter.launch_session("cmd-A"),
        adapter.launch_session("cmd-B"),
        adapter.launch_session("cmd-C"),
    )

    assert len({sid_a, sid_b, sid_c}) == 3, "Session IDs must be distinct"

    # Capture output from each — must NOT be cross-talked
    out_a, out_b, out_c = await asyncio.gather(
        adapter.capture_output(sid_a),
        adapter.capture_output(sid_b),
        adapter.capture_output(sid_c),
    )

    # req: REQ-GREENBASE-001 — each worker sees only its own command's
    # output; kept from the version of this test already on main.
    assert out_a == "out:cmd-A", f"worker A read {out_a!r}"
    assert out_b == "out:cmd-B", f"worker B read {out_b!r}"
    assert out_c == "out:cmd-C", f"worker C read {out_c!r}"

    # Every worker's command reached the server, once each.
    assert sorted(captured_commands) == ["cmd-A", "cmd-B", "cmd-C"]


@pytest.mark.integration
async def test_session_ids_are_local_and_never_sent_to_the_server() -> None:
    """The session id is a local cache key, not a server-side handle.

    The one-shot ``terminal`` tool has no session to address, so the
    adapter must not put a handle in an upstream call: a leaked id would
    let one worker name another's session. The id the adapter returns is
    a UUID it minted locally, and it is the key the output is cached
    under.
    """
    captured_arguments: list[dict] = []

    class RecordingMCPClient:
        """Stub that records every upstream argument dictionary."""

        async def call_tool(self, name: str, arguments: dict) -> dict:
            captured_arguments.append(arguments)
            return {"output": "ok"}

    adapter = CrowTerminalAdapter(mcp_client=RecordingMCPClient())

    sid = await adapter.launch_session("cmd-A")

    assert UUID(sid).version == 4, f"expected a UUID4 session id, got {sid!r}"

    # No handle may leak into an upstream call.
    for arguments in captured_arguments:
        assert "session_id" not in arguments, f"leaked session_id in {arguments!r}"
        assert "handle" not in arguments, f"leaked handle in {arguments!r}"

    # The id is the local cache key, and it lists as a tracked session.
    sessions = await adapter.list_sessions()
    assert [entry["id"] for entry in sessions] == [sid]
    assert sessions[0]["command"] == "cmd-A"
