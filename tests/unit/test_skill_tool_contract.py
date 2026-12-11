"""Guard the MCP tool and CLI contracts named by the repo's skills.

A skill that names an MCP tool or a CLI command which does not exist has a
broken contract: its activation table can never fire and its examples cannot
run. The ``auto-coordinate`` skill sat that way for months — it triggered on
``coord_create_issue`` and friends, tools that were never registered on the
running server — and nothing caught it because the skill was untracked.

This test scans every skill under ``.claude/skills/`` and asserts that each
MCP tool name resolves against the fleet's checked-in ``tools/list`` snapshot
and each ``mahavishnu <group> <command>`` resolves against a real CLI
subcommand.

The live surface comes from checked-in fixtures, so the guard needs no
running server.

The guard is only as good as the names it can read. It looks for the
literal ``mcp__``; a skill that escapes its underscores (``mcp\\_\\_server``)
is invisible to it, and was: ``task-orchestration-review`` escaped every
underscore in its tool table, so the guard reported green on the one file
that named 11 tools no server serves. The vacuity tests below exist so that
blind spot stays closed.
"""

from __future__ import annotations

import json
from pathlib import Path
import re

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SKILLS_DIR = REPO_ROOT / ".claude/skills"
MAHAVISHNU_FIXTURE = REPO_ROOT / "tests/fixtures/full/tool_names.json"
SURFACE_FIXTURE = REPO_ROOT / "tests/fixtures/mcp_surface/tools_list.json"
COORDINATION_CLI = REPO_ROOT / "mahavishnu/cli/coordination_cli.py"

# The fleet's servers, and the checked-in snapshot of their ``tools/list``.
# This snapshot covers all five fleet servers in every clone, so the guard
# is not blind on a machine that has no sibling checkouts.
FLEET_SERVERS = ("akosha", "crackerjack", "mahavishnu", "oneiric", "session-buddy")

# Sibling repos that own the tool surface a skill may reference. Their
# fixture is only present on a developer checkout, so a missing sibling
# contributes nothing rather than failing the guard.
SIBLING_REPOS = {
    "session-buddy": "session-buddy",
    "akosha": "akosha",
    "crackerjack": "crackerjack",
}

# References another in-flight change owns. Each entry names the work that
# resolves it; the reference is allowed to be stale until then. Entries are
# only a bridge — the named work should remove them.
KNOWN_STALE_TOOL_REFS = {
    "mcp__mahavishnu__pool_execute": (
        "renamed to pool_route_execute by "
        "docs/plans/2026-11-07-mcp-tool-disambiguation.md Phase 3; the "
        "feat/component-prefix-sweep branch already carries the fix"
    ),
}

MCP_TOOL_PATTERN = re.compile(r"mcp__([a-z][a-z0-9-]*)__([a-z_0-9]+)")
CLI_COMMAND_PATTERN = re.compile(
    r"\bmahavishnu\s+([a-z][a-z0-9-]*)\s+([a-z][a-z0-9-]*)"
)

# The skill whose contract this guard was blind to. Pinned by name because
# "the guard is not vacuous" is only meaningful for a known file.
REVIEW_SKILL = SKILLS_DIR / "task-orchestration-review" / "SKILL.md"


def _skill_files() -> list[Path]:
    """Every tracked skill document under ``.claude/skills``."""
    if not SKILLS_DIR.is_dir():
        return []
    return sorted(SKILLS_DIR.glob("*/SKILL.md"))


def _mcp_tools_in(text: str) -> set[str]:
    """Fully qualified ``mcp__server__tool`` names mentioned in ``text``."""
    return {f"mcp__{server}__{tool}" for server, tool in MCP_TOOL_PATTERN.findall(text)}


def _surface_snapshot() -> dict[str, set[str]]:
    """The checked-in fleet ``tools/list``, by server name.

    This is the same snapshot ``tests/unit/test_config_validator_mcp.py``
    pins the validator's allowlist against, so the two guards judge the
    skill estate against one surface rather than two.
    """
    if not SURFACE_FIXTURE.is_file():
        return {}
    payload = json.loads(SURFACE_FIXTURE.read_text(encoding="utf-8"))
    return {
        server: {tool["name"] for tool in entry.get("tools", [])}
        for server, entry in payload.get("servers", {}).items()
    }


def _live_tools_for(server: str) -> set[str] | None:
    """The live tool names for ``server``, or None when nothing is known.

    Two sources are unioned:

    * ``tests/fixtures/mcp_surface/tools_list.json`` — the checked-in
      snapshot of the fleet's ``tools/list``. It is present in every clone
      and covers all five fleet servers.
    * the sibling repository's own fixture, when that checkout is present.
      The akosha fixture in the sibling repo is a partial snapshot (14 of
      the 39 tools the server serves), so trusting it alone would flag 25
      live tools as unknown.
    """
    names: set[str] = set()
    known = False

    snapshot = _surface_snapshot()
    if server in snapshot:
        names |= snapshot[server]
        known = True

    if server == "mahavishnu":
        fixture: Path | None = MAHAVISHNU_FIXTURE
    else:
        repo = SIBLING_REPOS.get(server)
        fixture = (
            REPO_ROOT.parent / repo / "tests/fixtures/full/tool_names.json"
            if repo
            else None
        )
    if fixture is not None and fixture.is_file():
        names |= set(json.loads(fixture.read_text(encoding="utf-8")))
        known = True

    return names if known else None


def _coord_cli_commands() -> set[str]:
    """The subcommands the ``mahavishnu coord`` group actually registers."""
    source = COORDINATION_CLI.read_text()
    return set(re.findall(r'@coord_app\.command\("([^"]+)"\)', source))


def test_the_repo_has_skills_to_guard() -> None:
    """Guard against the scan silently matching nothing."""
    assert _skill_files(), f"no skills found under {SKILLS_DIR}"


def test_the_fleet_surface_snapshot_covers_every_server() -> None:
    """The checked-in snapshot must carry all five fleet servers.

    Without this, a truncated snapshot would silently narrow the guard's
    view of the fleet — the failure mode this file was written to stop.
    """
    snapshot = _surface_snapshot()
    missing = [server for server in FLEET_SERVERS if server not in snapshot]
    assert not missing, f"the fleet surface snapshot is missing {missing}"
    for server, names in snapshot.items():
        assert names, f"the fleet surface snapshot lists no tools for {server}"


@pytest.mark.parametrize("skill", _skill_files(), ids=lambda p: p.parent.name)
def test_mcp_tools_named_by_a_skill_exist(skill: Path) -> None:
    """Every MCP tool a skill names must be served by a live server."""
    named = _mcp_tools_in(skill.read_text())
    unknown: list[str] = []

    for full_name in sorted(named):
        server = full_name.split("__")[1]
        live = _live_tools_for(server)
        if live is None:
            # No fixture for this server on this checkout — cannot judge.
            continue
        tool = full_name.split("__", 2)[2]
        if tool not in live and full_name not in KNOWN_STALE_TOOL_REFS:
            unknown.append(full_name)

    assert not unknown, (
        f"{skill.relative_to(REPO_ROOT)} names MCP tools that no live server "
        f"serves: {unknown}. Either the tool was renamed or the skill is "
        f"stale."
    )


@pytest.mark.parametrize("skill", _skill_files(), ids=lambda p: p.parent.name)
def test_coord_cli_commands_named_by_a_skill_exist(skill: Path) -> None:
    """Every ``mahavishnu coord <command>`` a skill names must be real."""
    commands = _coord_cli_commands()
    unknown: list[str] = []

    for group, command in sorted(set(CLI_COMMAND_PATTERN.findall(skill.read_text()))):
        if group != "coord":
            continue
        if command not in commands:
            unknown.append(command)

    assert not unknown, (
        f"{skill.relative_to(REPO_ROOT)} names 'mahavishnu coord' commands "
        f"that do not exist: {unknown}. Real commands: {sorted(commands)}"
    )


def test_a_skill_with_an_mcp_section_names_a_tool_the_guard_can_read() -> None:
    """A skill that advertises MCP servers must name a parseable tool.

    The defect this exists for: ``task-orchestration-review`` escaped every
    underscore in its tool table (``mcp\\_\\_mahavishnu\\_\\_...``), so the
    literal ``mcp__`` never appeared in the file. This guard and
    ``mahavishnu/core/skill_mcp_validator.py`` both look for that literal,
    so the guard written for exactly this defect reported green on the one
    file that had it.
    """
    blind: list[str] = []
    for skill in _skill_files():
        text = skill.read_text(encoding="utf-8")
        if "## Available MCP Servers" not in text:
            continue
        if not _mcp_tools_in(text):
            blind.append(str(skill.relative_to(REPO_ROOT)))
    assert not blind, (
        "skills advertise an '## Available MCP Servers' section but name no "
        f"tool this guard can read: {blind}. The names must be written "
        "unescaped, as `mcp__server__tool`."
    )


def test_the_review_skill_is_exercised_by_the_guard() -> None:
    """The phase-boundary review skill's names must reach the guard.

    It named 11 tools that no server serves — the component prefix was
    stripped from the tool half of its table — and both MCP-reference
    guards were blind to it. This asserts the file is actually scanned
    and that its names resolve, so the guard cannot go quiet on it again.
    """
    assert REVIEW_SKILL.is_file(), (
        f"{REVIEW_SKILL} is not tracked under .claude/skills/. Keep it in the "
        "repo so the contract it names is reviewable."
    )
    named = _mcp_tools_in(REVIEW_SKILL.read_text(encoding="utf-8"))
    assert len(named) >= 5, (
        "the review skill should name the tools it dispatches; it names "
        f"{sorted(named)}"
    )

    unknown: list[str] = []
    for full_name in sorted(named):
        server = full_name.split("__")[1]
        live = _live_tools_for(server)
        if live is None:
            continue
        tool = full_name.split("__", 2)[2]
        if tool not in live and full_name not in KNOWN_STALE_TOOL_REFS:
            unknown.append(full_name)
    assert not unknown, (
        f"{REVIEW_SKILL.name} names MCP tools that no live server serves: "
        f"{unknown}"
    )


def test_the_auto_coordinate_skill_names_no_coordination_mcp_tools() -> None:
    """The coordination MCP surface was deleted; no skill may name it.

    ``mahavishnu/mcp/tools/coordination_tools.py`` defined 15 ``coord_*``
    tools that were never registered, so they never appeared in
    ``tools/list``. The module was deleted on 2026-11-12; the capability
    lives behind the ``mahavishnu coord`` CLI. A skill that names a
    ``coord_*`` tool is reviving a contract that cannot be satisfied.
    """
    skill = SKILLS_DIR / "auto-coordinate/SKILL.md"
    assert skill.is_file(), "auto-coordinate skill is not tracked in the repo"

    coordination_tools = {
        name
        for name in _mcp_tools_in(skill.read_text())
        if name.split("__")[2].startswith("coord_")
    }
    assert not coordination_tools, (
        f"the auto-coordinate skill names coordination MCP tools that do not "
        f"exist: {sorted(coordination_tools)}"
    )


def test_the_auto_coordinate_skill_is_tracked_in_the_repo() -> None:
    """The skill must live in the repo so its contract is reviewable.

    An untracked skill has no pull request, no review, and no CI — which
    is how the previous version sat broken against a tool surface that had
    moved underneath it.
    """
    skill = SKILLS_DIR / "auto-coordinate/SKILL.md"
    assert skill.is_file(), (
        "the auto-coordinate skill is not tracked under .claude/skills/. "
        "Keep it in the repo so the contract it names is reviewable."
    )
