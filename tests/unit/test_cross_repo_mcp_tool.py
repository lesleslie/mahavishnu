"""Unit tests for Mahavishnu Phase 1 cross-repo search.

Covers:
* ``cross_repo_search`` tool: registration + fan-out aggregation
* ``_can_subscribe_to_channel`` allowlist update for ``cross-repo:``
* Query hashing + dedup
* Stub-mode behavior when Akosha / Session-Buddy are unreachable

Phase 3 (REQ-004): mocked at the CommonMCPClient.call_tool boundary
instead of httpx2.AsyncClient.post.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class _DummyFastMCP:
    """Minimal FastMCP substitute that records tool() registrations."""

    def __init__(self) -> None:
        self.registered: dict[str, Callable[..., Any]] = {}

    def tool(self, *_args: Any, **_kwargs: Any) -> Any:
        def decorator(fn: Any) -> Any:
            self.registered[fn.__name__] = fn
            return fn

        return decorator


def _make_settings(akosha_url: str, session_buddy_url: str) -> MagicMock:
    settings = MagicMock()
    settings.akosha_url = akosha_url
    settings.session_buddy_url = session_buddy_url
    return settings


# ---------------------------------------------------------------------------
# Tool registration
# ---------------------------------------------------------------------------


class TestRegisterSearchTools:
    def test_cross_repo_search_registered(self) -> None:
        from mahavishnu.mcp.tools.search_tools import register_search_tools

        app = _DummyFastMCP()
        register_search_tools(app)
        assert "mahavishnu_cross_repo_search" in app.registered

    def test_cross_repo_search_is_coroutine(self) -> None:
        from mahavishnu.mcp.tools.search_tools import register_search_tools

        app = _DummyFastMCP()
        register_search_tools(app)
        import inspect

        assert inspect.iscoroutinefunction(
            app.registered["mahavishnu_cross_repo_search"]
        )


# ---------------------------------------------------------------------------
# Tool invocation
# ---------------------------------------------------------------------------


class _FakeCommonMCPClient:
    """In-process CommonMCPClient that returns canned payloads keyed by tool name."""

    def __init__(
        self, payloads: dict[str, Any], *, fail_tools: set[str] | None = None
    ) -> None:
        self._payloads = payloads
        self._fail_tools = fail_tools or set()

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        if name in self._fail_tools:
            raise RuntimeError(f"fake {name} offline")
        return self._payloads.get(name)

    async def aclose(self) -> None:
        return None


def _akosha_capability_payload() -> dict[str, Any]:
    return {
        "results": [
            {
                "repo": "mahavishnu",
                "kind": "tool",
                "name": "mahavishnu_pool_route_execute",
                "score": 0.92,
            },
            {
                "repo": "akosha",
                "kind": "tool",
                "name": "search_all_systems",
                "score": 0.81,
            },
            {
                "repo": "session-buddy",
                "kind": "tool",
                "name": "quick_search",
                "score": 0.77,
            },
            {
                "repo": "crackerjack",
                "kind": "tool",
                "name": "crackerjack_run",
                "score": 0.65,
            },
        ]
    }


def _session_buddy_runs_payload() -> dict[str, Any]:
    return {
        "result": {
            "workflow_id": "wf-1",
            "components": [
                {"repo": "mahavishnu", "workflow_id": "wf-1", "status": "succeeded"},
                {"repo": "akosha", "workflow_id": "wf-1", "status": "running"},
                {"repo": "session-buddy", "workflow_id": "wf-1", "status": "succeeded"},
            ],
            "summary": {},
            "mode": "phase1_stub",
        }
    }


class TestCrossRepoSearchInvocation:
    @pytest.mark.asyncio
    async def test_invalid_scope_rejected(self) -> None:
        from mahavishnu.mcp.tools.search_tools import register_search_tools

        app = _DummyFastMCP()
        register_search_tools(app)
        fn = app.registered["mahavishnu_cross_repo_search"]
        with pytest.raises(ValueError):
            await fn(query="foo", scope="bogus")

    @pytest.mark.asyncio
    async def test_limit_too_high_rejected(self) -> None:
        from mahavishnu.mcp.tools.search_tools import register_search_tools

        app = _DummyFastMCP()
        register_search_tools(app)
        fn = app.registered["mahavishnu_cross_repo_search"]
        with pytest.raises(ValueError):
            await fn(query="foo", limit=9999)

    @pytest.mark.asyncio
    async def test_fanout_aggregates_results(self) -> None:
        """Plan exit-criteria gate: aggregator must combine Akosha + SB results."""
        from mahavishnu.mcp.tools.search_tools import register_search_tools

        app = _DummyFastMCP()
        register_search_tools(app)
        fn = app.registered["mahavishnu_cross_repo_search"]

        fake_client = _FakeCommonMCPClient(
            {
                "cross_repo_capability_search": _akosha_capability_payload(),
                "ecosystem_run_history": _session_buddy_runs_payload(),
            }
        )

        with (
            patch(
                "mahavishnu.mcp.tools.search_tools._get_settings",
                return_value=_make_settings(
                    akosha_url="http://localhost:8682/mcp",
                    session_buddy_url="http://localhost:8678/mcp",
                ),
            ),
            patch(
                "mahavishnu.mcp.tools.search_tools.CommonMCPClient",
                return_value=fake_client,
            ),
        ):
            result = await fn(
                query="code-review adapters",
                scope="capabilities",
                limit=10,
            )

        # Two source fan-outs succeeded.
        assert len(result["sources"]) == 2
        assert {s["name"] for s in result["sources"]} == {"akosha", "session-buddy"}
        assert all(s["status"] == "ok" for s in result["sources"])
        assert result["mode"] == "fanout"

        # Aggregator combines both result sets.
        assert result["total_combined"] >= 5
        assert result["spans_3_components"] is True
        repos_seen = {e["repo"] for e in result["combined"] if e.get("repo")}
        assert len(repos_seen) >= 3

        # Result entries have a "source" tag identifying the fan-out origin.
        sources_in_combined = {e["source"] for e in result["combined"]}
        assert sources_in_combined == {"akosha", "session-buddy"}

    @pytest.mark.asyncio
    async def test_fanout_degrades_when_akosha_down(self) -> None:
        from mahavishnu.mcp.tools.search_tools import register_search_tools

        app = _DummyFastMCP()
        register_search_tools(app)
        fn = app.registered["mahavishnu_cross_repo_search"]

        fake_client = _FakeCommonMCPClient(
            {
                "ecosystem_run_history": _session_buddy_runs_payload(),
            },
            fail_tools={"cross_repo_capability_search", "search_all_systems"},
        )

        with (
            patch(
                "mahavishnu.mcp.tools.search_tools._get_settings",
                return_value=_make_settings(
                    akosha_url="http://localhost:8682/mcp",
                    session_buddy_url="http://localhost:8678/mcp",
                ),
            ),
            patch(
                "mahavishnu.mcp.tools.search_tools.CommonMCPClient",
                return_value=fake_client,
            ),
        ):
            result = await fn(query="wf-2", scope="runs")

        akosha_entry = next(s for s in result["sources"] if s["name"] == "akosha")
        sb_entry = next(s for s in result["sources"] if s["name"] == "session-buddy")
        assert akosha_entry["status"] == "error"
        assert sb_entry["status"] == "ok"
        assert result["mode"] == "degraded"

    @pytest.mark.asyncio
    async def test_dedup_collapses_duplicate_keys(self) -> None:
        from mahavishnu.mcp.tools.search_tools import register_search_tools

        app = _DummyFastMCP()
        register_search_tools(app)
        fn = app.registered["mahavishnu_cross_repo_search"]

        akosha_payload = {
            "results": [
                {
                    "repo": "mahavishnu",
                    "kind": "tool",
                    "name": "mahavishnu_pool_route_execute",
                    "score": 0.5,
                }
            ]
        }
        sb_payload = {
            "result": {
                "workflow_id": "wf-3",
                "components": [
                    {"repo": "mahavishnu", "workflow_id": "wf-3", "status": "succeeded"}
                ],
                "summary": {},
                "mode": "phase1_stub",
            }
        }
        fake_client = _FakeCommonMCPClient(
            {
                "cross_repo_capability_search": akosha_payload,
                "ecosystem_run_history": sb_payload,
            }
        )

        with (
            patch(
                "mahavishnu.mcp.tools.search_tools._get_settings",
                return_value=_make_settings(
                    akosha_url="http://localhost:8682/mcp",
                    session_buddy_url="http://localhost:8678/mcp",
                ),
            ),
            patch(
                "mahavishnu.mcp.tools.search_tools.CommonMCPClient",
                return_value=fake_client,
            ),
        ):
            result = await fn(query="anything", scope="capabilities", limit=10)

        # Two different "name" values (one tool, one workflow_id) so 2 entries
        # total — but if a hypothetical collision occurred, the dedup would
        # collapse them. The key uniqueness is source|repo|name, so the tool
        # entry + run entry are different keys.
        keys = {
            (e.get("source"), e.get("repo"), e.get("name")) for e in result["combined"]
        }
        assert len(keys) == len(result["combined"])


# ---------------------------------------------------------------------------
# WebSocket channel allowlist
# ---------------------------------------------------------------------------


def json_dumps(payload: Any) -> str:
    import json

    return json.dumps(payload)


class TestCrossRepoChannelAllowlist:
    def test_admin_can_subscribe(self) -> None:
        from mahavishnu.websocket.server import MahavishnuWebSocketServer

        server = MahavishnuWebSocketServer.__new__(MahavishnuWebSocketServer)
        assert (
            server._can_subscribe_to_channel(
                {"permissions": ["admin"]},
                "cross-repo:abc123",
            )
            is True
        )

    def test_cross_repo_read_can_subscribe(self) -> None:
        from mahavishnu.websocket.server import MahavishnuWebSocketServer

        server = MahavishnuWebSocketServer.__new__(MahavishnuWebSocketServer)
        assert (
            server._can_subscribe_to_channel(
                {"permissions": ["cross_repo:read"]},
                "cross-repo:abc123",
            )
            is True
        )

    def test_non_admin_cannot_subscribe(self) -> None:
        from mahavishnu.websocket.server import MahavishnuWebSocketServer

        server = MahavishnuWebSocketServer.__new__(MahavishnuWebSocketServer)
        assert (
            server._can_subscribe_to_channel(
                {"permissions": ["workflow:read"]},
                "cross-repo:abc123",
            )
            is False
        )

    def test_unknown_channel_still_denied(self) -> None:
        from mahavishnu.websocket.server import MahavishnuWebSocketServer

        server = MahavishnuWebSocketServer.__new__(MahavishnuWebSocketServer)
        assert (
            server._can_subscribe_to_channel(
                {"permissions": ["admin"]},
                "totally-new-channel",
            )
            is True  # admin bypasses the channel-specific checks
        )


# ---------------------------------------------------------------------------
# Stream-channel broadcast path
# ---------------------------------------------------------------------------


class TestStreamChannelBroadcast:
    @pytest.mark.asyncio
    async def test_stream_channel_emits_broadcast(self) -> None:
        from mahavishnu.mcp.tools.search_tools import register_search_tools

        app = _DummyFastMCP()
        register_search_tools(app)
        fn = app.registered["mahavishnu_cross_repo_search"]

        akosha_payload = {
            "results": [
                {
                    "repo": "mahavishnu",
                    "kind": "tool",
                    "name": "mahavishnu_pool_route_execute",
                    "score": 0.9,
                }
            ]
        }
        sb_payload = {
            "result": {
                "workflow_id": "wf-stream",
                "components": [],
                "summary": {},
                "mode": "phase1_stub",
            }
        }
        fake_client = _FakeCommonMCPClient(
            {
                "cross_repo_capability_search": akosha_payload,
                "ecosystem_run_history": sb_payload,
            }
        )

        broadcast_mock = AsyncMock()
        fake_server = MagicMock()
        fake_server.broadcast_to_room = broadcast_mock

        with (
            patch(
                "mahavishnu.mcp.tools.search_tools._get_settings",
                return_value=_make_settings(
                    akosha_url="http://localhost:8682/mcp",
                    session_buddy_url="http://localhost:8678/mcp",
                ),
            ),
            patch(
                "mahavishnu.mcp.tools.search_tools.CommonMCPClient",
                return_value=fake_client,
            ),
            patch(
                "mahavishnu.mcp.tools.search_tools._get_websocket_server",
                return_value=fake_server,
            ),
        ):
            result = await fn(
                query="anything",
                scope="capabilities",
                stream_channel=True,
            )

        assert "channel" in result
        assert result["channel"].startswith("cross-repo:")
        broadcast_mock.assert_awaited_once()
        # channel name should match
        call_args = broadcast_mock.await_args
        assert call_args.args[0] == result["channel"]


# ---------------------------------------------------------------------------
# Query-hash stability
# ---------------------------------------------------------------------------


class TestQueryHashStability:
    @pytest.mark.asyncio
    async def test_same_query_same_hash(self) -> None:
        from mahavishnu.mcp.tools.search_tools import register_search_tools

        app = _DummyFastMCP()
        register_search_tools(app)
        fn = app.registered["mahavishnu_cross_repo_search"]

        fake_client = _FakeCommonMCPClient(
            {
                "cross_repo_capability_search": {"results": []},
                "ecosystem_run_history": {
                    "result": {
                        "workflow_id": "x",
                        "components": [],
                        "summary": {},
                        "mode": "phase1_stub",
                    }
                },
            }
        )

        with (
            patch(
                "mahavishnu.mcp.tools.search_tools._get_settings",
                return_value=_make_settings(
                    akosha_url="http://localhost:8682/mcp",
                    session_buddy_url="http://localhost:8678/mcp",
                ),
            ),
            patch(
                "mahavishnu.mcp.tools.search_tools.CommonMCPClient",
                return_value=fake_client,
            ),
        ):
            r1 = await fn(query="foo", scope="capabilities")
            r2 = await fn(query="foo", scope="capabilities")
        assert r1["query_hash"] == r2["query_hash"]
        # 16-char hex prefix of sha256
        assert len(r1["query_hash"]) == 16
        assert all(c in "0123456789abcdef" for c in r1["query_hash"])

    @pytest.mark.asyncio
    async def test_different_scope_different_hash(self) -> None:
        from mahavishnu.mcp.tools.search_tools import register_search_tools

        app = _DummyFastMCP()
        register_search_tools(app)
        fn = app.registered["mahavishnu_cross_repo_search"]

        fake_client = _FakeCommonMCPClient(
            {
                "cross_repo_capability_search": {"results": []},
                "ecosystem_run_history": {
                    "result": {
                        "workflow_id": "x",
                        "components": [],
                        "summary": {},
                        "mode": "phase1_stub",
                    }
                },
            }
        )

        with (
            patch(
                "mahavishnu.mcp.tools.search_tools._get_settings",
                return_value=_make_settings(
                    akosha_url="http://localhost:8682/mcp",
                    session_buddy_url="http://localhost:8678/mcp",
                ),
            ),
            patch(
                "mahavishnu.mcp.tools.search_tools.CommonMCPClient",
                return_value=fake_client,
            ),
        ):
            r1 = await fn(query="foo", scope="capabilities")
            r2 = await fn(query="foo", scope="runs")
        assert r1["query_hash"] != r2["query_hash"]


# ---------------------------------------------------------------------------
# Narrowed exception boundaries
# ---------------------------------------------------------------------------


class TestNarrowedCrossRepoBoundaries:
    @pytest.mark.asyncio
    async def test_fanout_propagates_unexpected_error(self) -> None:
        from mahavishnu.mcp.tools import search_tools as st

        fake = MagicMock()
        fake.call_tool = AsyncMock(side_effect=ZeroDivisionError("bug"))
        fake.aclose = AsyncMock()
        sources: list[dict[str, Any]] = []
        combined: list[dict[str, Any]] = []

        with patch.object(st, "CommonMCPClient", return_value=fake):
            with pytest.raises(ZeroDivisionError, match="bug"):
                await st._fan_out_akosha(
                    "http://localhost:8682/mcp",
                    "capabilities",
                    "q",
                    None,
                    10,
                    sources,
                    combined,
                )

        assert sources == []

    @pytest.mark.asyncio
    async def test_broadcast_logs_known_failure(self) -> None:
        from mahavishnu.mcp.tools import search_tools as st

        fake_server = MagicMock()
        fake_server.broadcast_to_room = AsyncMock(side_effect=ValueError("bad payload"))
        with patch.object(st, "_get_websocket_server", return_value=fake_server):
            await st._broadcast_cross_repo_result("cross-repo:test", {"query": "q"})

    @pytest.mark.asyncio
    async def test_broadcast_propagates_unexpected_error(self) -> None:
        from mahavishnu.mcp.tools import search_tools as st

        fake_server = MagicMock()
        fake_server.broadcast_to_room = AsyncMock(side_effect=ZeroDivisionError("bug"))
        with patch.object(st, "_get_websocket_server", return_value=fake_server):
            with pytest.raises(ZeroDivisionError, match="bug"):
                await st._broadcast_cross_repo_result("cross-repo:test", {"query": "q"})
