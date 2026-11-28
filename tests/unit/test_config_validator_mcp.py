# tests/unit/test_config_validator_mcp.py
from __future__ import annotations

import json
from pathlib import Path
import textwrap

import pytest

from mahavishnu.cli.config_validator import (
    DriftReport,
    check_skill_agent_drift,
)
from mahavishnu.core.skill_mcp_validator import (
    KNOWN_TOOLS,
    extract_mcp_refs,
)

REPO_ROOT = Path(__file__).resolve().parents[2]

#: The checked-in snapshot of the fleet's ``tools/list``. CI has the servers
#: down, so this file is the only source of truth for what the fleet serves.
SURFACE_FIXTURE = REPO_ROOT / "tests/fixtures/mcp_surface/tools_list.json"

#: The servers the snapshot covers. Plugin-provided servers (``mcp__plugin_*``)
#: are not in it, so they are excluded from the checks below.
FLEET_SERVERS = ("akosha", "crackerjack", "mahavishnu", "oneiric", "session-buddy")


def _served_tools() -> frozenset[str]:
    """Every tool the fleet serves, in the ``mcp__<server>__<tool>`` form."""
    payload = json.loads(SURFACE_FIXTURE.read_text(encoding="utf-8"))
    return frozenset(
        f"mcp__{server}__{tool['name']}"
        for server, entry in payload["servers"].items()
        for tool in entry["tools"]
    )


def _markdown_references() -> dict[str, list[str]]:
    """Every MCP reference in the agent and skill estate, by tool name."""
    found: dict[str, list[str]] = {}
    for root in (".claude/agents", ".claude/skills"):
        for path in sorted((REPO_ROOT / root).rglob("*.md")):
            for ref in extract_mcp_refs(path.read_text(encoding="utf-8")):
                found.setdefault(ref, []).append(str(path.relative_to(REPO_ROOT)))
    return found


@pytest.fixture()
def clean_agent(tmp_path):
    agents = tmp_path / "agents"
    agents.mkdir()
    valid_tool = list(KNOWN_TOOLS)[0]
    (agents / "good-agent.md").write_text(
        textwrap.dedent(f"""\
        ---
        name: good-agent
        description: Short desc. Ecosystem: use {valid_tool}.
        model: sonnet
        ---
        """)
    )
    return agents


@pytest.fixture()
def stale_agent(tmp_path):
    agents = tmp_path / "agents"
    agents.mkdir()
    (agents / "bad-agent.md").write_text(
        textwrap.dedent("""\
        ---
        name: bad-agent
        description: Ecosystem: use mcp__crackerjack__gone_forever.
        model: sonnet
        ---
        """)
    )
    return agents


@pytest.fixture()
def clean_skill(tmp_path):
    skills = tmp_path / "skills" / "my-skill"
    skills.mkdir(parents=True)
    valid_tool = list(KNOWN_TOOLS)[0]
    (skills / "SKILL.md").write_text(
        textwrap.dedent(f"""\
        # My Skill

        ## Available MCP Servers

        | Server | Port | Context Mode | Relevant Tools | Default Timeout |
        |--------|------|-------------|---------------|----------------|
        | crackerjack | 8676 | summary | {valid_tool} | 120s |
        """)
    )
    return tmp_path / "skills"


def test_drift_report_no_errors(clean_agent, clean_skill):
    report = check_skill_agent_drift(
        agents_dir=clean_agent,
        skills_dir=clean_skill,
    )
    assert isinstance(report, DriftReport)
    assert report.error_count == 0
    assert report.valid


def test_drift_report_stale_agent(stale_agent, clean_skill):
    report = check_skill_agent_drift(
        agents_dir=stale_agent,
        skills_dir=clean_skill,
    )
    assert not report.valid
    assert report.error_count > 0
    assert any("mcp__crackerjack__gone_forever" in e for e in report.errors)


def test_drift_report_missing_dirs(tmp_path):
    report = check_skill_agent_drift(
        agents_dir=tmp_path / "missing_agents",
        skills_dir=tmp_path / "missing_skills",
    )
    # Missing dirs produce no errors (dirs not present = nothing to validate)
    assert report.valid
    assert report.error_count == 0


class TestKnownToolsTracksTheSurface:
    """``KNOWN_TOOLS`` is hand-maintained, so it drifts in both directions.

    A name the fleet stopped serving stays in the set and vouches for a tool
    that does not exist; a tool the fleet added stays out of the set and makes
    a live reference look stale. Both are silent -- the validator reports
    "no stale refs" either way -- so they are pinned here against the
    checked-in surface snapshot.

    The defect this class exists for: on 2026-11-28 the agent files named
    ``mcp__crackerjack__crackerjack_run``, a tool the crackerjack server had
    stopped serving, and the allowlist still listed it, so the validator
    reported the estate as clean.
    """

    def test_no_known_tool_is_absent_from_the_surface(self):
        served = _served_tools()
        prefixes = tuple(f"mcp__{server}__" for server in FLEET_SERVERS)
        dead = sorted(
            tool
            for tool in KNOWN_TOOLS
            if tool.startswith(prefixes) and tool not in served
        )
        assert dead == [], (
            "KNOWN_TOOLS vouches for tools the fleet does not serve; remove "
            f"them or re-add the tool to the server: {dead}"
        )

    def test_every_referenced_live_tool_is_known(self):
        served = _served_tools()
        missing = sorted(
            ref
            for ref in _markdown_references()
            if ref not in KNOWN_TOOLS and ref in served
        )
        assert missing == [], (
            "the agent/skill estate names live tools that KNOWN_TOOLS does "
            f"not list, so the validator reports them as stale: {missing}"
        )

    def test_no_markdown_reference_names_an_unserved_tool(self):
        served = _served_tools()
        prefixes = tuple(f"mcp__{server}__" for server in FLEET_SERVERS)
        broken = {
            ref: paths
            for ref, paths in _markdown_references().items()
            if ref.startswith(prefixes) and ref not in served
        }
        assert broken == {}, (
            "the agent/skill estate names tools the fleet does not serve; "
            f"point them at the live surface: {broken}"
        )
