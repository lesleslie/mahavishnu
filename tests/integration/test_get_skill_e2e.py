"""End-to-end test for ``mahavishnu_get_skill`` MCP tool (Phase 1).

Per plan §5 Phase 1 exit criteria: ``mahavishnu_get_skill(name)``
round-trips and ``content_hash`` matches body bytes. Verifies the
signed metadata + body response shape from B-1 / B-6 / plan §5 Phase 1
task #2.
"""

from __future__ import annotations

import hashlib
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
async def test_get_skill_returns_signed_metadata_and_body(_server) -> None:
    """``mahavishnu_get_skill`` returns ``{success, metadata, body}`` with signature populated."""
    result = await _server.server.call_tool(
        "mahavishnu_get_skill", {"name": "pool-route"}
    )

    assert result is not None
    assert hasattr(result, "content")
    payload = json.loads(result.content[0].text)
    assert payload["success"] is True
    assert "metadata" in payload
    assert "body" in payload

    metadata = payload["metadata"]
    assert metadata["signature"] is not None
    assert metadata["server_pubkey_id"] is not None
    assert metadata["name"] == "pool-route"
    assert metadata["server"] == "mahavishnu"


@pytest.mark.asyncio
async def test_get_skill_content_hash_matches_body_bytes(_server) -> None:
    """``metadata.content_hash`` matches sha256(body) (per plan §5 Phase 1 exit criteria)."""
    for name in ("pool-route", "workflow-status", "ecosystem-status"):
        result = await _server.server.call_tool("mahavishnu_get_skill", {"name": name})
        payload = json.loads(result.content[0].text)
        assert payload["success"] is True, f"get_skill({name!r}) returned {payload}"

        metadata = payload["metadata"]
        body = payload["body"]

        # B-1 / plan §11 B-1: the client asserts the content_hash matches
        # the body bytes BEFORE writing to ~/.claude/skills/<name>/SKILL.md.
        expected_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()
        assert metadata["content_hash"] == expected_hash, (
            f"{name!r}: content_hash {metadata['content_hash']!r} "
            f"!= sha256(body) {expected_hash!r}"
        )


@pytest.mark.asyncio
async def test_get_skill_unknown_name_returns_error_envelope(_server) -> None:
    """An unknown skill name returns a uniform error envelope (B-4 / H-6)."""
    result = await _server.server.call_tool(
        "mahavishnu_get_skill", {"name": "nonexistent-skill"}
    )
    payload = json.loads(result.content[0].text)

    assert payload["success"] is False
    assert "error" in payload
    assert "not found" in payload["error"].lower()


@pytest.mark.asyncio
async def test_get_skill_path_traversal_blocked(_server) -> None:
    """B-4: a path-traversal ``name`` returns an error envelope rather than raising."""
    for bad_name in ("../../etc/passwd", "foo/bar", ".hidden", "FOO"):
        result = await _server.server.call_tool(
            "mahavishnu_get_skill", {"name": bad_name}
        )
        payload = json.loads(result.content[0].text)
        assert payload["success"] is False, (
            f"path-traversal name {bad_name!r} should have been rejected"
        )
        assert "allowlist" in payload["error"].lower()


@pytest.mark.asyncio
async def test_get_skill_returns_signer_missing_envelope(_server) -> None:
    """When the signer feed state is unavailable, return an error envelope."""
    from mahavishnu.mcp.signer_feed import reset_signer_feed_state

    reset_signer_feed_state()
    try:
        result = await _server.server.call_tool(
            "mahavishnu_get_skill", {"name": "pool-route"}
        )
        payload = json.loads(result.content[0].text)
        assert payload["success"] is False
        assert "signer not initialized" in payload["error"]
    finally:
        from mahavishnu.mcp.signer_feed import init_signer_feed_state

        init_signer_feed_state()
