"""Tests for indexer module."""

from __future__ import annotations

from datetime import UTC
import os
import time
from typing import TYPE_CHECKING

from mahavishnu.core.code_index.indexer import (
    QUEUE_DIR,
    get_last_indexed_commit,
    index_repo,
    set_last_indexed_commit,
)

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_set_and_get_last_indexed_commit(tmp_path: Path) -> None:
    set_last_indexed_commit(str(tmp_path), "abc123")
    assert get_last_indexed_commit(str(tmp_path)) == "abc123"


def test_get_last_indexed_commit_none(tmp_path: Path) -> None:
    assert get_last_indexed_commit(str(tmp_path)) is None


def test_index_repo_no_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Indexing with no changes returns complete with no files."""
    monkeypatch.setattr(
        "mahavishnu.core.code_index.indexer.get_current_commit",
        lambda _r: "def456",
    )
    set_last_indexed_commit(str(tmp_path), "def456")
    result = index_repo(str(tmp_path), trigger="manual")
    assert result.status == "complete"
    assert result.files_changed == []


def test_index_repo_already_locked(tmp_path: Path) -> None:
    """Indexing a locked repo returns failed."""
    # Create a lock file owned by the current process so acquire() sees it as held.
    lock_file = tmp_path / ".git" / "mahavishnu-index.lock"
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    pid = os.getpid()
    lock_file.write_text(f"{pid}\n{time.time()}\n{tmp_path}\n")

    result = index_repo(str(tmp_path), trigger="manual")
    assert result.status == "failed"


def test_queue_dir_path() -> None:
    """The queue lives under the XDG state root scoped to the mahavishnu app."""
    from mahavishnu.core.xdg_paths import state_dir

    assert QUEUE_DIR.name == "mahavishnu-index-queue"
    assert QUEUE_DIR.parent.name == "mahavishnu"
    assert QUEUE_DIR.parent == state_dir("mahavishnu")


def test_index_repo_full_with_changes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Full index with mock parse_file returns parsed nodes."""
    monkeypatch.setattr(
        "mahavishnu.core.code_index.indexer.get_current_commit",
        lambda _r: "sha1full",
    )
    monkeypatch.setattr(
        "mahavishnu.core.code_index.indexer.filter_changed_files",
        lambda _repo, _commit: ["foo.py"],
    )

    from datetime import datetime

    from mahavishnu.core.code_index.models import CodeGraphNode

    mock_node = CodeGraphNode(
        symbol_id="test|||foo.py|||function|||bar",
        symbol_name="bar",
        symbol_type="function",
        file_path="foo.py",
        repo_path=str(tmp_path),
        last_indexed_at=datetime.now(UTC),
        commit_hash="sha1full",
    )
    monkeypatch.setattr(
        "mahavishnu.core.code_index.indexer.parse_file",
        lambda _fp, _repo, _commit: ([mock_node], []),
    )
    monkeypatch.setattr(
        "mahavishnu.core.code_index.indexer._upsert_to_session_buddy",
        lambda _repo, _nodes, _edges, **_kwargs: False,
    )
    monkeypatch.setattr(
        "mahavishnu.core.code_index.indexer._queue_locally",
        lambda _repo, _commit, _nodes, _edges: None,
    )

    result = index_repo(str(tmp_path), trigger="manual", full=True)
    assert result.status == "complete"
    assert result.files_changed == ["foo.py"]
    assert result.parse_failures == 0


def test_index_repo_parse_failure_tolerance(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Parse failures below threshold still complete successfully."""
    monkeypatch.setattr(
        "mahavishnu.core.code_index.indexer.get_current_commit",
        lambda _r: "sha2partial",
    )
    monkeypatch.setattr(
        "mahavishnu.core.code_index.indexer.filter_changed_files",
        lambda _repo, _commit: ["good.py", "bad.py", "ok.py", "fine.py"],
    )

    call_count = 0

    def mock_parse(_fp, _repo, _commit):
        nonlocal call_count
        call_count += 1
        if _fp == "bad.py":
            raise RuntimeError("parse error")
        from datetime import datetime

        from mahavishnu.core.code_index.models import CodeGraphNode

        return (
            [
                CodeGraphNode(
                    symbol_id=f"test|||{_fp}|||function|||fn",
                    symbol_name="fn",
                    symbol_type="function",
                    file_path=_fp,
                    repo_path=str(tmp_path),
                    last_indexed_at=datetime.now(UTC),
                    commit_hash="sha2partial",
                )
            ],
            [],
        )

    monkeypatch.setattr(
        "mahavishnu.core.code_index.indexer.parse_file",
        mock_parse,
    )
    monkeypatch.setattr(
        "mahavishnu.core.code_index.indexer._upsert_to_session_buddy",
        lambda _repo, _nodes, _edges, **_kwargs: True,
    )

    result = index_repo(str(tmp_path), trigger="manual", full=True)
    assert result.status == "complete"
    assert result.parse_failures == 1


def test_upsert_to_session_buddy_sends_sse_accept_header(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """_upsert_to_session_buddy must request text/event-stream so FastMCP accepts it.

    Regression for the 406 'Client must accept text/event-stream' error that
    occurs when the local indexer posts JSON to a FastMCP streamable-http
    endpoint without the required Accept header.
    """
    from datetime import datetime

    import httpx2 as httpx

    from mahavishnu.core.code_index import indexer
    from mahavishnu.core.code_index.models import CodeGraphNode

    captured: dict[str, object] = {}

    class FakeResponse:
        status_code = 200
        text = ""

        def __init__(
            self,
            headers: dict[str, str] | None = None,
            text: str = "",
        ) -> None:
            self.headers = headers or {}
            self.text = text

    def fake_post(url, json=None, timeout=None, headers=None, **kwargs):
        captured.setdefault("calls", []).append(
            {"url": url, "headers": headers, "payload": json}
        )
        if isinstance(json, dict) and json.get("method") == "initialize":
            return FakeResponse(headers={"mcp-session-id": "test-session"})
        return FakeResponse(
            text='{"jsonrpc":"2.0","id":2,"result":{"content":[],"isError":false}}'
        )

    monkeypatch.setattr(httpx, "post", fake_post)

    node = CodeGraphNode(
        symbol_id="test|||foo.py|||function|||bar",
        symbol_name="bar",
        symbol_type="function",
        file_path="foo.py",
        repo_path=str(tmp_path),
        last_indexed_at=datetime.now(UTC),
        commit_hash="abc",
    )

    ok = indexer._upsert_to_session_buddy(str(tmp_path), [node], [])
    assert ok is True
    # The first call must be the initialize handshake with the
    # streamable-http Accept header.
    first = captured["calls"][0]
    assert first["headers"].get("Accept", "").startswith("application/json")
    assert "text/event-stream" in first["headers"].get("Accept", "")
    assert first["payload"]["method"] == "initialize"
    # The second call must carry the mcp-session-id header that the
    # server returned (or the negotiated session id we tracked) and
    # the tools/call payload.
    assert len(captured["calls"]) == 2
    second = captured["calls"][1]
    assert second["payload"]["method"] == "tools/call"
    assert (
        second["payload"]["params"]["name"]
        == "session_buddy_store_code_graph_from_mahavishnu"
    )


def test_merge_session_buddy_graph_replaces_changed_file_nodes() -> None:
    from mahavishnu.core.code_index import indexer

    previous = {
        "nodes": [
            {"id": "old", "name": "old", "file": "a.py"},
            {"id": "keep", "name": "keep", "file": "b.py"},
        ],
        "edges": [
            {"source": "old", "target": "keep", "type": "calls"},
            {"source": "keep", "target": "old", "type": "calls"},
        ],
    }

    nodes, edges = indexer._merge_session_buddy_graph(
        previous,
        [{"id": "new", "name": "new", "file": "a.py"}],
        [{"source": "new", "target": "keep", "type": "calls"}],
        "/repo",
        ["/repo/a.py"],
    )

    assert {node["id"] for node in nodes} == {"keep", "new"}
    assert edges == [{"source": "new", "target": "keep", "type": "calls"}]


def test_upsert_to_session_buddy_rejects_tool_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A JSON-RPC tool error must not be mistaken for a successful upsert."""
    from datetime import datetime

    import httpx2 as httpx

    from mahavishnu.core.code_index import indexer
    from mahavishnu.core.code_index.models import CodeGraphNode

    class FakeResponse:
        status_code = 200

        def __init__(
            self, headers: dict[str, str] | None = None, text: str = ""
        ) -> None:
            self.headers = headers or {}
            self.text = text

    def fake_post(url, json=None, timeout=None, headers=None, **kwargs):
        if isinstance(json, dict) and json.get("method") == "initialize":
            return FakeResponse(headers={"mcp-session-id": "test-session"})
        return FakeResponse(
            text='{"jsonrpc":"2.0","id":2,"result":{"content":[{"text":"Unknown tool"}],"isError":true}}'
        )

    monkeypatch.setattr(httpx, "post", fake_post)
    node = CodeGraphNode(
        symbol_id="test|||foo.py|||function|||bar",
        symbol_name="bar",
        symbol_type="function",
        file_path="foo.py",
        repo_path=str(tmp_path),
        last_indexed_at=datetime.now(UTC),
        commit_hash="abc",
    )

    assert indexer._upsert_to_session_buddy(str(tmp_path), [node], []) is False
