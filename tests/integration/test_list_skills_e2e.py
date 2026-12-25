"""End-to-end test for ``mahavishnu_list_skills`` MCP tool (Phase 1).

Per plan §5 Phase 1 exit criteria: ``mahavishnu_list_skills()`` returns
≥3 entries with unsigned metadata. Verifies the wire shape and the
content of every advertised skill.

The test uses the in-process FastMCP server (no HTTP) so it runs
without launching the daemon.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile

import pytest

# Pin signer key path so tests don't touch the user's real key.
_TEST_KEY_DIR = tempfile.mkdtemp(prefix="mahavishnu-test-signer-")
os.environ["MAHAVISHNU_SKILLS_SIGNER_KEY_PATH"] = str(
    Path(_TEST_KEY_DIR) / "private_key.pem"
)


@pytest.fixture(autouse=True)
async def _server():
    """Build a fresh server per test with the FULL profile."""
    from mahavishnu.mcp.server import build_mahavishnu_mcp_server
    from mahavishnu.mcp.signer_feed import init_signer_feed_state

    server = await build_mahavishnu_mcp_server()
    init_signer_feed_state()
    yield server


@pytest.mark.asyncio
async def test_list_skills_returns_at_least_three_entries(_server) -> None:
    """``mahavishnu_list_skills`` returns ≥3 entries (per plan §5 Phase 1 exit criteria)."""
    result = await _server.server.call_tool("mahavishnu_list_skills", {})

    assert result is not None
    assert hasattr(result, "content")
    skills = json.loads(result.content[0].text)
    assert isinstance(skills, list)
    assert len(skills) >= 3, f"expected ≥3 skills, got {len(skills)}"


@pytest.mark.asyncio
async def test_list_skills_advertises_three_named_skills(_server) -> None:
    """The 3 starter skills from the catalog are advertised by name."""
    result = await _server.server.call_tool("mahavishnu_list_skills", {})
    skills = json.loads(result.content[0].text)
    names = {skill["name"] for skill in skills}

    expected = {"pool-route", "workflow-status", "ecosystem-status"}
    assert expected.issubset(names), f"missing expected skills: {expected - names}"


@pytest.mark.asyncio
async def test_list_skills_entries_are_unsigned(_server) -> None:
    """List metadata carries ``signature`` and ``server_pubkey_id`` as ``None``."""
    result = await _server.server.call_tool("mahavishnu_list_skills", {})
    skills = json.loads(result.content[0].text)

    for entry in skills:
        assert entry["signature"] is None
        assert entry["server_pubkey_id"] is None


@pytest.mark.asyncio
async def test_list_skills_metadata_shape_matches_schema(_server) -> None:
    """Every entry validates against the SkillMetadata schema (server, id, content_hash)."""
    from mahavishnu.mcp.skill_schema import SkillMetadata

    result = await _server.server.call_tool("mahavishnu_list_skills", {})
    skills = json.loads(result.content[0].text)

    for entry in skills:
        m = SkillMetadata(**entry)
        assert m.server == "mahavishnu"
        assert m.id.startswith("mahavishnu:")
        assert isinstance(m.tool_refs, list)
        assert len(m.content_hash) == 64
        assert m.body_size > 0
