"""The jot MCP tool surface covers every former ``/jot`` subcommand.

The ``/jot`` slash command was a 1:1 wrapper over the jot CLI: every one
of its subcommand bodies read "Run ``mahavishnu jot X`` and display the
output verbatim". The command file is gone — the fifteen
``mahavishnu_jot_*`` MCP tools are the portable API.

This file used to pin the markdown of ``mahavishnu/commands/jot.md``, a
stale duplicate inside the package directory that no production code read
and that only this test kept alive. It now asserts the MCP tool surface
instead: every former ``/jot`` subcommand has a registered
``mahavishnu_jot_<sub>`` tool.

Two surfaces are checked, because the server has two dispatch paths:

* the FastMCP registration itself (``register_jot_tools`` on a bare
  server) — what a client sees in ``tools/list``;
* ``REGISTRATION_MAP`` — the canonical W0 dispatch table the server walks
  when it applies a tool profile.
"""

from __future__ import annotations

from fastmcp import FastMCP
import pytest

from mahavishnu.mcp.tools.jot_tools import register as register_jot_tools
from mahavishnu.mcp.tools.profiles import REGISTRATION_MAP

# The ten subcommands the deleted `/jot` command exposed.
JOT_SUBCOMMANDS = (
    "vitals",
    "drain",
    "add",
    "list",
    "show",
    "edit",
    "done",
    "reopen",
    "search",
    "resurface",
)

pytestmark = pytest.mark.integration


async def _registered_jot_tool_names() -> set[str]:
    """Enumerate the tool names the jot group registers on a FastMCP server."""
    mcp = FastMCP(name="test-jot-mcp-surface")
    register_jot_tools(mcp)
    return {tool.name for tool in await mcp.list_tools()}


async def test_every_jot_subcommand_has_an_mcp_tool() -> None:
    """Every former ``/jot`` subcommand has a registered ``mahavishnu_jot_*`` tool."""
    tool_names = await _registered_jot_tool_names()
    missing = {
        sub for sub in JOT_SUBCOMMANDS if f"mahavishnu_jot_{sub}" not in tool_names
    }
    assert not missing, f"jot subcommands with no MCP tool: {sorted(missing)}"


async def test_jot_tools_are_in_the_server_dispatch_map() -> None:
    """Every former ``/jot`` subcommand is wired on the server's dispatch path.

    ``REGISTRATION_MAP`` is what ``apply_tool_profile`` walks; a tool that
    registers on a FastMCP instance but is missing here is absent at
    runtime.
    """
    missing = {
        sub
        for sub in JOT_SUBCOMMANDS
        if f"mahavishnu_jot_{sub}" not in REGISTRATION_MAP
    }
    assert not missing, f"jot subcommands not in REGISTRATION_MAP: {sorted(missing)}"


async def test_the_five_undocumented_jot_tools_are_registered() -> None:
    """The tools the old command never exposed are registered too.

    ``defer``, ``delete``, ``dispatch``, ``retry`` and ``export_markdown``
    had no ``/jot`` subcommand; they are reachable only through MCP.
    """
    tool_names = await _registered_jot_tool_names()
    expected = {
        "mahavishnu_jot_defer",
        "mahavishnu_jot_delete",
        "mahavishnu_jot_dispatch",
        "mahavishnu_jot_retry",
        "mahavishnu_jot_export_markdown",
    }
    assert expected <= tool_names, (
        f"jot tools missing from the MCP surface: {sorted(expected - tool_names)}"
    )
