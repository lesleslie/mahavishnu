"""Tests for the SessionStart pool-bootstrap hook script.

The script lives at .claude/hooks/mahavishnu-pool-bootstrap.py
and at ~/.qwen/hooks/sessionstart/mahavishnu-pool-bootstrap.py. We test
the importable helpers rather than the script entry point because
the entry point is exercised by the integration test in Task 12.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
from typing import ClassVar
import uuid

import httpx
import pytest


def _load_module() -> object:
    """Load the hook script as a module for direct testing."""
    path = (
        Path(__file__).parent.parent.parent.parent
        / ".claude"
        / "hooks"
        / "mahavishnu-pool-bootstrap.py"
    )
    spec = importlib.util.spec_from_file_location(
        "mahavishnu_pool_bootstrap_hook", path
    )
    if spec is None or spec.loader is None:
        pytest.skip(f"hook script not found at {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules["mahavishnu_pool_bootstrap_hook"] = module
    spec.loader.exec_module(module)
    return module


def test_format_result_skipped() -> None:
    mod = _load_module()
    result = {"status": "skipped", "pools_active_after": 3}
    rendered = mod._format_result(result)
    assert "already populated" in rendered
    assert "3" in rendered


def test_format_result_spawned() -> None:
    mod = _load_module()
    result = {"status": "spawned", "pool_id": "auto-id-42"}
    rendered = mod._format_result(result)
    assert "spawned" in rendered
    assert "auto-id-42" in rendered


def test_format_result_failed() -> None:
    mod = _load_module()
    result = {"status": "failed", "error": "MCP down"}
    rendered = mod._format_result(result)
    assert "FAILED" in rendered
    assert "MCP down" in rendered


def test_invoke_bootstrap_sends_jsonrpc_envelope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify the wire shape is JSON-RPC 2.0 tools/call, NOT /tools/<name>."""
    mod = _load_module()
    captured: dict[str, object] = {"urls": [], "bodies": []}

    class _FakeResponse:
        status_code = 200
        headers: ClassVar[dict[str, str]] = {"mcp-session-id": "sess-1"}

        def __init__(self, payload: dict[str, object]) -> None:
            self._payload = payload
            self.text = json.dumps(payload)

        def json(self) -> dict[str, object]:
            return self._payload

    def _fake_post(self: object, url: str, **kwargs: object) -> _FakeResponse:
        captured["urls"].append(url)
        captured["bodies"].append(kwargs.get("json"))
        method = (kwargs.get("json") or {}).get("method")
        if method == "initialize":
            return _FakeResponse({"jsonrpc": "2.0", "id": "1", "result": {}})
        return _FakeResponse(
            {
                "jsonrpc": "2.0",
                "id": str(uuid.uuid4()),
                "result": {
                    "structuredContent": {"status": "spawned", "pool_id": "abc"}
                },
            }
        )

    monkeypatch.setattr(httpx.Client, "post", _fake_post)
    session = mod._run_mcp_session("http://localhost:8680/mcp")
    assert session.bootstrap == {"status": "spawned", "pool_id": "abc"}
    # The wire target is /mcp (NOT /tools/pool_bootstrap)
    urls = captured["urls"]
    assert urls
    assert all(url == "http://localhost:8680/mcp" for url in urls)
    # The body is JSON-RPC 2.0
    bodies = captured["bodies"]
    assert bodies
    for body in bodies:
        assert isinstance(body, dict)
        assert body["jsonrpc"] == "2.0"
    calls = [body for body in bodies if body["method"] == "tools/call"]
    names = [body["params"]["name"] for body in calls]
    assert "mahavishnu_pool_bootstrap" in names


def test_invoke_bootstrap_returns_none_on_connection_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When the MCP server is unreachable, the helper returns None and the script proceeds in degraded mode."""
    mod = _load_module()

    def _raise(self: object, *args: object, **kwargs: object) -> None:
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(httpx.Client, "post", _raise)
    session = mod._run_mcp_session("http://localhost:8680/mcp")
    assert session.bootstrap is None
