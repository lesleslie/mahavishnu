"""Tests for ACP v1.5 persistence, UUIDv7 ids, and session management methods."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
import uuid

if TYPE_CHECKING:
    from pathlib import Path

import pytest

from mahavishnu.acp.errors import INVALID_PARAMS
from mahavishnu.acp.server import ACPServer, new_session_id
from mahavishnu.acp.sessions import ACPSessionStore, is_valid_session_id

pytestmark = [pytest.mark.unit, pytest.mark.acp]

BEARER = "a" * 40


@pytest.fixture
def server() -> ACPServer:
    async def execute_fn(payload: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True, "prompt": payload.get("prompt")}

    return ACPServer(execute_fn=execute_fn, bearer_token=BEARER)


def _request(
    method: str, params: dict[str, Any] | None = None, req_id: Any = 1
) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}


def _auth(server: ACPServer) -> None:
    response = server.handle_request(
        _request("authenticate", {"methodId": "bearer", "token": BEARER})
    )
    assert "error" not in response


def _new_session(server: ACPServer) -> str:
    response = server.handle_request(_request("session/new"))
    assert "error" not in response
    return response["result"]["sessionId"]


def _error_code(response: dict[str, Any]) -> int | None:
    err = response.get("error")
    return err.get("code") if isinstance(err, dict) else None


class TestUUIDv7:
    def test_new_session_id_is_uuid7(self) -> None:
        sid = new_session_id()
        parsed = uuid.UUID(sid)
        assert parsed.version == 7
        assert is_valid_session_id(sid)

    def test_store_rejects_traversal_ids(self) -> None:
        assert not is_valid_session_id("../escape")
        assert not is_valid_session_id("not-a-uuid")


class TestSessionStore:
    def test_create_and_load_round_trip(self, tmp_path: Path) -> None:
        store = ACPSessionStore(tmp_path / "sessions")
        sid = new_session_id()
        store.create(sid, created_at="2026-01-01T00:00:00+00:00")
        store.append_event(
            sid,
            "prompt",
            content=[{"type": "text", "text": "hi"}],
            timestamp="2026-01-01T00:00:01+00:00",
        )
        loaded = store.load(sid)
        assert loaded is not None
        assert loaded.message_count == 1
        assert loaded.created_at == "2026-01-01T00:00:00+00:00"
        assert loaded.updated_at == "2026-01-01T00:00:01+00:00"

    def test_file_mode_is_0600_and_dir_0700(self, tmp_path: Path) -> None:
        root = tmp_path / "sessions"
        store = ACPSessionStore(root)
        sid = new_session_id()
        store.create(sid)
        assert (root.stat().st_mode & 0o777) == 0o700
        assert ((root / f"{sid}.jsonl").stat().st_mode & 0o777) == 0o600

    def test_list_and_delete(self, tmp_path: Path) -> None:
        store = ACPSessionStore(tmp_path / "sessions")
        sid = new_session_id()
        store.create(sid, created_at="2026-01-01T00:00:00+00:00")
        listed = store.list_sessions()
        assert [entry.session_id for entry in listed] == [sid]
        assert store.delete(sid) is True
        assert store.exists(sid) is False
        assert store.delete(sid) is False

    def test_corrupt_file_returns_none(self, tmp_path: Path) -> None:
        root = tmp_path / "sessions"
        root.mkdir(mode=0o700)
        sid = new_session_id()
        (root / f"{sid}.jsonl").write_text("not json\n", encoding="utf-8")
        store = ACPSessionStore(root)
        assert store.load(sid) is None


class TestSessionPersistenceHandlers:
    def test_new_persists_header_and_prompt_records_events(
        self, server: ACPServer
    ) -> None:
        _auth(server)
        sid = _new_session(server)
        prompt = server.handle_request(
            _request(
                "session/prompt",
                {"sessionId": sid, "content": [{"type": "text", "text": "hello"}]},
            )
        )
        assert "error" not in prompt
        path = server._store.root / f"{sid}.jsonl"
        records = [json.loads(line) for line in path.read_text().splitlines()]
        assert records[0]["type"] == "session"
        assert records[1]["type"] == "prompt"
        assert records[1]["content"][0]["text"] == "hello"
        assert records[2]["type"] == "response"

    def test_load_in_fresh_server_recovers_message_count(self, tmp_path: Path) -> None:
        root = tmp_path / "sessions"

        async def execute_fn(payload: dict[str, Any]) -> dict[str, Any]:
            return {"ok": True}

        first = ACPServer(execute_fn=execute_fn, bearer_token=BEARER, sessions_dir=root)
        _auth(first)
        sid = _new_session(first)
        first.handle_request(
            _request(
                "session/prompt",
                {
                    "sessionId": sid,
                    "content": [{"type": "text", "text": "remember me"}],
                },
            )
        )
        second = ACPServer(
            execute_fn=execute_fn, bearer_token=BEARER, sessions_dir=root
        )
        _auth(second)
        response = second.handle_request(_request("session/load", {"sessionId": sid}))
        assert "error" not in response
        assert response["result"]["sessionId"] == sid
        assert response["result"]["messageCount"] == 1

    def test_list_reports_active_and_persisted(self, server: ACPServer) -> None:
        _auth(server)
        active = _new_session(server)
        persisted = new_session_id()
        server._store.create(persisted)
        response = server.handle_request(_request("session/list"))
        sessions = response["result"]["sessions"]
        by_id = {entry["sessionId"]: entry for entry in sessions}
        assert by_id[active]["active"] is True
        assert by_id[persisted]["active"] is False

    def test_resume_and_set_mode_persist(self, server: ACPServer) -> None:
        _auth(server)
        sid = _new_session(server)
        mode_resp = server.handle_request(
            _request("session/set_mode", {"sessionId": sid, "mode": "read-only"})
        )
        assert mode_resp["result"]["mode"] == "read-only"
        resume = server.handle_request(_request("session/resume", {"sessionId": sid}))
        assert resume["result"]["mode"] == "read-only"
        loaded = server._store.load(sid)
        assert loaded is not None and loaded.mode == "read-only"

    def test_close_keeps_file_delete_removes_it(self, server: ACPServer) -> None:
        _auth(server)
        sid = _new_session(server)
        closed = server.handle_request(_request("session/close", {"sessionId": sid}))
        assert closed["result"]["closed"] is True
        assert server._store.exists(sid) is True
        deleted = server.handle_request(_request("session/delete", {"sessionId": sid}))
        assert deleted["result"]["deleted"] is True
        assert server._store.exists(sid) is False

    def test_logout_clears_auth_gate(self, server: ACPServer) -> None:
        _auth(server)
        response = server.handle_request(_request("logout"))
        assert "error" not in response
        after = server.handle_request(_request("session/new"))
        assert _error_code(after) == -32001

    def test_load_unknown_or_invalid_session_rejected(self, server: ACPServer) -> None:
        _auth(server)
        unknown = server.handle_request(
            _request("session/load", {"sessionId": new_session_id()})
        )
        assert _error_code(unknown) == INVALID_PARAMS
        traversal = server.handle_request(
            _request("session/load", {"sessionId": "../../etc/passwd"})
        )
        assert _error_code(traversal) == INVALID_PARAMS
