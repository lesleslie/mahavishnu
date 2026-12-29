"""Parity between Mahavishnu's two health surfaces.

``GET /health`` (the FastMCP custom route on the MCP server's port) and
the MCP ``get_health`` tool answer the same question about the same
process. Before these tests they were two independent implementations
and they disagreed: the HTTP route hand-rolled a check set from the
signer / plan-index / sweeper feeds and never called the canonical
aggregator, while the MCP tool called ``aggregate_mahavishnu_health``.
One process answered HTTP 200 ``"ok"`` and MCP 503 ``"degraded"``.

Per ``docs/decisions/mcp-backend-wiring-discipline.md`` the two
surfaces must surface the same feed-state aggregates; disagreement
between them is a bug. These tests pin that contract, mirroring
``akosha/tests/unit/test_health_consistency.py``.

The ``storage`` feed gets its own tests because it was the reason the
aggregator reported degraded: it probed ``EncryptedSQLite``, a
decommissioned class with no production consumers, and that probe
demanded a ``SQLCIPHER_KEY`` the server never needed.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

from fastmcp import Client
import pytest
from starlette.testclient import TestClient

from mahavishnu.core.app import MahavishnuApp
from mahavishnu.core.config import MahavishnuSettings
from mahavishnu.mcp.server_core import FastMCPServer

#: The canonical feeds the aggregator owns.
CANONICAL_FEEDS = frozenset({"storage", "message_bus", "adapters"})

#: Fields that are point-in-time snapshots rather than verdicts. Two
#: calls a few milliseconds apart legitimately differ: the clock moves,
#: and the live KV store's record count can change between them.
VOLATILE_FIELDS = frozenset({"last_updated_timestamp", "entities_count"})


def _stable(checks: dict[str, Any]) -> dict[str, Any]:
    """Drop the point-in-time snapshot fields so two calls can be compared."""
    return {
        name: {key: value for key, value in entry.items() if key not in VOLATILE_FIELDS}
        for name, entry in checks.items()
    }


def _make_settings(**overrides: Any) -> MahavishnuSettings:
    """Build a MahavishnuSettings instance with safe defaults for tests."""
    defaults: dict[str, Any] = {
        "server_name": "mahavishnu",
        "observability_enabled": False,
        "terminal_enabled": False,
        "pools": {"enabled": False},
        "workers": {"enabled": False},
        "otel_storage": {"enabled": False},
    }
    defaults.update(overrides)
    return MahavishnuSettings(**defaults)


@pytest.fixture
def mock_app() -> MagicMock:
    """A MagicMock spec'd to MahavishnuApp for FastMCPServer init."""
    app = MagicMock(spec=MahavishnuApp)
    app.config = _make_settings()
    app.get_repos = MagicMock(return_value=[])
    app.is_healthy = MagicMock(return_value=True)
    app.adapters = {}
    app.workflow_state_manager = MagicMock()
    app.rbac_manager = MagicMock()
    app.observability = MagicMock()
    app.opensearch_integration = MagicMock()
    app.error_recovery_manager = MagicMock()
    app.monitoring_service = MagicMock()
    app.pool_manager = None
    app.worktree_coordinator = None
    return app


@pytest.fixture
def server(mock_app: MagicMock) -> FastMCPServer:
    """A FastMCPServer bound to a mocked MahavishnuApp."""
    return FastMCPServer(app=mock_app)


@pytest.fixture
def fresh_kv_store(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Point the storage probe at a private store.

    ``mahavishnu.core.kv_store.kv_store`` is a process-wide singleton.
    The probe reads it through the module attribute, so replacing the
    attribute gives this test a private store — clearing the global one
    instead would destroy records other tests rely on.
    """
    from mahavishnu.core import kv_store as kv_store_module

    private = kv_store_module.ProcessLocalKV()
    monkeypatch.setattr(kv_store_module, "kv_store", private)
    return private


# ---------------------------------------------------------------------------
# The storage feed must probe the live store.
# ---------------------------------------------------------------------------


def test_storage_feed_is_healthy_without_sqlcipher_key(
    monkeypatch: pytest.MonkeyPatch,
    fresh_kv_store: Any,
) -> None:
    """The storage feed must not require ``SQLCIPHER_KEY``.

    ``EncryptedSQLite`` was decommissioned — the substrate moved to the
    server's own process-local KV — so probing it made the whole service
    report degraded on a machine that never set the key.
    """
    monkeypatch.delenv("SQLCIPHER_KEY", raising=False)

    from mahavishnu.core.health_aggregator import _probe_storage_state

    state = _probe_storage_state()

    assert state.errors_total == 0
    assert state.ingester_running is True
    assert state.cycles_total == 1


def test_storage_feed_counts_the_live_kv_store(
    monkeypatch: pytest.MonkeyPatch,
    fresh_kv_store: Any,
) -> None:
    """``entities_count`` reflects the store the server actually serves.

    The old probe hardcoded ``1 if healthy else 0``, which described
    the probe rather than the feed.
    """
    monkeypatch.delenv("SQLCIPHER_KEY", raising=False)

    from mahavishnu.core.health_aggregator import _probe_storage_state

    assert _probe_storage_state().entities_count == 0
    fresh_kv_store.put("health-probe-key", "value")
    assert _probe_storage_state().entities_count == 1


# ---------------------------------------------------------------------------
# The adapters feed counts the enabled adapters from resolved settings.
# ---------------------------------------------------------------------------


def _adapter_settings(
    *,
    prefect: bool = False,
    llamaindex: bool = False,
    agno: bool = False,
    hatchet: bool = False,
    workers: bool = False,
) -> MahavishnuSettings:
    """Build settings with the given adapter enable flags."""
    return _make_settings(
        adapters={
            "prefect_enabled": prefect,
            "llamaindex_enabled": llamaindex,
            "agno_enabled": agno,
            "hatchet_enabled": hatchet,
        },
        workers={"enabled": workers},
    )


def test_adapters_feed_counts_the_default_engine_deployment() -> None:
    """The default three engines plus the worker report four adapters."""
    from mahavishnu.core.health_aggregator import _probe_adapters_state

    settings = _adapter_settings(prefect=True, llamaindex=True, agno=True, workers=True)
    state = _probe_adapters_state(settings)

    assert state.entities_count == 4
    assert state.errors_total == 0
    assert state.ingester_running is True


def test_adapters_feed_is_healthy_on_a_worker_only_deployment() -> None:
    """A worker-only deployment is healthy and reports one adapter."""
    from mahavishnu.core.health_aggregator import _probe_adapters_state

    state = _probe_adapters_state(_adapter_settings(workers=True))

    assert state.entities_count == 1
    assert state.errors_total == 0
    assert state.ingester_running is True


def test_adapters_feed_degrades_when_every_adapter_is_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No enabled adapter makes the adapters feed fail and /health 503."""
    from mahavishnu.core import health_aggregator

    settings = _adapter_settings()
    state = health_aggregator._probe_adapters_state(settings)
    assert state.entities_count == 0
    assert state.errors_total == 1
    assert state.ingester_running is False

    for name in ("_probe_storage_state", "_probe_message_bus_state"):
        monkeypatch.setattr(health_aggregator, name, _healthy_feed_state)

    body, status = health_aggregator.build_mahavishnu_health_body(settings=settings)

    assert status == 503
    assert body["canonical_checks"]["adapters"]["healthy"] is False
    assert body["canonical_checks"]["adapters"]["entities_count"] == 0


# ---------------------------------------------------------------------------
# The HTTP route must serve the canonical aggregator's verdict.
# ---------------------------------------------------------------------------


def test_http_health_route_serves_the_canonical_feeds(server: FastMCPServer) -> None:
    """``GET /health`` must aggregate the canonical per-feed state.

    The route used to answer from three hand-picked feeds and never
    called the aggregator, so the canonical feeds were invisible to
    every HTTP consumer.
    """
    client = TestClient(server.server.http_app())
    response = client.get("/health")
    body = response.json()

    assert "canonical_status" in body, (
        f"GET /health must expose the canonical aggregator verdict; got keys {sorted(body)}"
    )
    assert "canonical_checks" in body
    assert CANONICAL_FEEDS.issubset(set(body["canonical_checks"]))
    assert isinstance(body["data_feeds_ok"], bool)
    for feed_name, check in body["checks"].items():
        assert isinstance(check.get("source"), str), (
            f"feed {feed_name!r} has no source naming its producer"
        )
        assert check["source"]


# ---------------------------------------------------------------------------
# Parity — the two surfaces must not disagree.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mcp_get_health_body_matches_http_route(server: FastMCPServer) -> None:
    """MCP body and HTTP body must agree field-for-field.

    ``uptime_seconds`` and ``aggregate_duration_ms`` are excluded: the
    clock advances and the aggregator takes a few microseconds between
    the two calls.
    """
    client = TestClient(server.server.http_app())
    http_response = client.get("/health")
    http_body = http_response.json()

    async with Client(server.server) as mcp_client:
        result = await mcp_client.call_tool("get_health", {})

    assert result.is_error is False
    mcp_body = result.structured_content
    assert mcp_body is not None

    for field in ("status", "service", "version", "canonical_status", "data_feeds_ok"):
        assert mcp_body[field] == http_body[field], (
            f"MCP/HTTP drift on {field!r}: MCP={mcp_body[field]!r} HTTP={http_body[field]!r}"
        )

    assert _stable(mcp_body["canonical_checks"]) == _stable(
        http_body["canonical_checks"]
    )
    assert set(mcp_body["checks"]) == set(http_body["checks"])
    for name in http_body["checks"]:
        assert mcp_body["checks"][name]["source"] == http_body["checks"][name]["source"]

    assert mcp_body["http_status"] == http_response.status_code


@pytest.mark.asyncio
async def test_both_surfaces_report_the_same_http_status(
    server: FastMCPServer,
) -> None:
    """The HTTP code the MCP tool mirrors must be the code it serves."""
    client = TestClient(server.server.http_app())
    http_response = client.get("/health")

    async with Client(server.server) as mcp_client:
        result = await mcp_client.call_tool("get_health", {})

    assert result.structured_content is not None
    assert result.structured_content["http_status"] == http_response.status_code


# ---------------------------------------------------------------------------
# The pool health surface must agree with the health route.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_pool_health_tool_matches_the_health_route(
    server: FastMCPServer,
) -> None:
    """REQ-POOLHEALTH-001 -- the pool surface and the health route agree.

    ``mahavishnu_pool_health`` answers the same question as
    ``GET /health``, so a caller polling either one must read the same
    answer. The tool keeps its pool inventory beside the canonical body;
    what it must not do is answer with the pool manager's own verdict.

    The tool is registered through the real registration path, because
    that is where the parity can break: a pool tool registered without
    the server collects no MCP-local feed checks, and its feed map is
    then not the health route's feed map.
    """
    from unittest.mock import AsyncMock

    from mahavishnu.mcp.bootstrap import _register_pool_block

    pool_manager = AsyncMock()
    pool_manager.health_check = AsyncMock(
        return_value={
            "status": "degraded",
            "pools_active": 1,
            "pools": [
                {
                    "pool_id": "pool_1",
                    "pool_type": "mahavishnu",
                    "name": "merge-review",
                    "status": "degraded",
                    "workers": 1,
                    "min_workers": 1,
                    "max_workers": 3,
                }
            ],
        }
    )
    server.app.pool_manager = pool_manager
    _register_pool_block(server)

    client = TestClient(server.server.http_app())
    http_body = client.get("/health").json()

    async with Client(server.server) as mcp_client:
        result = await mcp_client.call_tool("mahavishnu_pool_health", {})

    assert result.is_error is False
    pool_body = result.structured_content
    assert pool_body is not None

    for field in ("status", "canonical_status", "worst_status", "data_feeds_ok"):
        assert pool_body[field] == http_body[field], (
            f"pool/health drift on {field!r}: "
            f"pool={pool_body[field]!r} health={http_body[field]!r}"
        )

    assert set(pool_body["checks"]) == set(http_body["checks"]), (
        "the pool surface reports a different set of feeds than the health route"
    )
    assert _stable(pool_body["checks"]) == _stable(http_body["checks"])

    # The pool verdict is not lost: it travels beside the canonical one.
    assert pool_body["pool_status"] == "degraded"
    assert pool_body["pools_active"] == 1
    assert pool_body["pool_summary"]["pools_active"] == 1


# ---------------------------------------------------------------------------
# data_feeds_ok and per-feed source
# ---------------------------------------------------------------------------


def _healthy_feed_state(*_args: Any, **_kwargs: Any) -> Any:
    """A populated, running, error-free feed state."""
    import time

    from mcp_common.health.feed import HealthFeedState

    return HealthFeedState(
        entities_count=1,
        last_updated_timestamp=time.time(),
        cycles_total=1,
        ingester_running=True,
    )


def _patch_healthy_canonical_feeds(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make all three canonical probes report healthy."""
    from mahavishnu.core import health_aggregator

    for name in (
        "_probe_storage_state",
        "_probe_message_bus_state",
        "_probe_adapters_state",
    ):
        monkeypatch.setattr(health_aggregator, name, _healthy_feed_state)


def test_data_feeds_ok_true_when_every_feed_is_healthy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``data_feeds_ok`` follows the per-feed verdicts."""
    _patch_healthy_canonical_feeds(monkeypatch)

    from mahavishnu.core.health_aggregator import build_mahavishnu_health_body

    body, status = build_mahavishnu_health_body(
        component_checks={
            "eval": {
                "ok": True,
                "status": "healthy",
                "source": "mahavishnu.mcp.eval_feed.record_eval_cycle",
            }
        }
    )

    assert status == 200
    assert body["data_feeds_ok"] is True
    for feed_name, check in body["checks"].items():
        assert isinstance(check.get("source"), str) and check["source"], (
            f"feed {feed_name!r} has no source naming its producer"
        )


def test_data_feeds_ok_false_when_a_canonical_feed_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed canonical feed makes ``data_feeds_ok`` false."""
    from mcp_common.health.feed import HealthFeedState

    from mahavishnu.core import health_aggregator

    _patch_healthy_canonical_feeds(monkeypatch)
    monkeypatch.setattr(
        health_aggregator,
        "_probe_adapters_state",
        lambda *_args, **_kwargs: HealthFeedState(
            entities_count=0,
            cycles_total=0,
            ingester_running=False,
        ),
    )

    body, status = health_aggregator.build_mahavishnu_health_body()

    assert status == 503
    assert body["data_feeds_ok"] is False
    assert body["canonical_checks"]["adapters"]["healthy"] is False
    assert body["canonical_checks"]["adapters"]["source"]


def test_data_feeds_ok_false_when_a_component_check_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed MCP-local feed also makes ``data_feeds_ok`` false."""
    _patch_healthy_canonical_feeds(monkeypatch)

    from mahavishnu.core.health_aggregator import build_mahavishnu_health_body

    body, status = build_mahavishnu_health_body(
        component_checks={
            "eval": {
                "ok": False,
                "status": "degraded",
                "source": "mahavishnu.mcp.eval_feed.record_eval_cycle",
            }
        }
    )

    assert status == 503
    assert body["data_feeds_ok"] is False
    assert body["checks"]["eval"]["source"] == (
        "mahavishnu.mcp.eval_feed.record_eval_cycle"
    )


def test_canonical_feeds_name_their_producers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each canonical feed's ``source`` names the subsystem behind it."""
    _patch_healthy_canonical_feeds(monkeypatch)

    from mahavishnu.core.health_aggregator import build_mahavishnu_health_body

    body, _status = build_mahavishnu_health_body()

    sources = {
        name: check["source"] for name, check in body["canonical_checks"].items()
    }
    assert "kv_store" in sources["storage"]
    assert "InMemoryEventTransport" in sources["message_bus"]
    assert "MahavishnuSettings" in sources["adapters"]


@pytest.mark.asyncio
async def test_component_checks_name_their_producers(
    server: FastMCPServer,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
) -> None:
    """Every MCP-local feed carries a source, warm or initialized."""
    from mahavishnu.mcp import eval_feed, signer_feed
    from mahavishnu.mcp.bootstrap import collect_component_checks
    from mahavishnu.plan_index import health as plan_health

    class _State:
        def as_dict(self) -> dict[str, Any]:
            return {"ok": True, "status": "healthy", "entities_count": 1}

    class _Sweeper:
        async def health(self) -> bool:
            return True

        def feed_state(self) -> dict[str, Any]:
            return {"entities_count": 1, "cycles_total": 1, "errors_total": 0}

    monkeypatch.setattr(eval_feed, "get_eval_feed_state", lambda: _State())
    monkeypatch.setattr(signer_feed, "get_signer_feed_state", lambda: _State())
    monkeypatch.setattr(plan_health, "get_plan_index_feed_state", lambda: _State())
    monkeypatch.setattr(server, "_task_orphan_sweeper", _Sweeper(), raising=False)
    monkeypatch.setenv(
        "MAHAVISHNU_RECALL_FEED_STATE_PATH",
        str(tmp_path / "recall_feed_state.json"),
    )

    checks = await collect_component_checks(server)

    assert set(checks) == {
        "eval",
        "skills_signer",
        "hook_bridge",
        "plan_index",
        "task_orphan_sweeper",
        "dlq",
        "recall_benchmark",
        "tool_annotations",
    }
    for name, check in checks.items():
        assert isinstance(check.get("source"), str) and check["source"], (
            f"component feed {name!r} has no source naming its producer"
        )


# ---------------------------------------------------------------------------
# Tool annotations feed (mcp-common 0.41.0, REQ-FLEETMEM-004)
# ---------------------------------------------------------------------------

_ANNOTATION_HINTS: dict[str, bool] = {
    "read_only_hint": True,
    "destructive_hint": False,
    "idempotent_hint": True,
    "open_world_hint": False,
}


def _served_tool(name: str, *, annotated: bool) -> Any:
    """A tool object as ``tools/list`` carries it, annotated or bare."""
    annotations = SimpleNamespace(**_ANNOTATION_HINTS) if annotated else None
    return SimpleNamespace(name=name, annotations=annotations)


def _server_listing(*tools: Any) -> Any:
    """A server object whose ``list_tools()`` returns ``tools``."""

    async def _list_tools(*_args: Any, **_kwargs: Any) -> list[Any]:
        return list(tools)

    return SimpleNamespace(list_tools=_list_tools)


@pytest.mark.asyncio
async def test_tool_annotations_check_ok_when_every_tool_is_annotated() -> None:
    """All served tools annotated → healthy feed with full coverage."""
    from mahavishnu.mcp.bootstrap import collect_component_checks

    server = _server_listing(
        _served_tool("mahavishnu_list_repos", annotated=True),
        _served_tool("mahavishnu_get_health", annotated=True),
    )

    check = (await collect_component_checks(server))["tool_annotations"]

    assert check["ok"] is True
    assert check["status"] == "healthy"
    assert check["healthy"] is True
    assert check["annotated_count"] == check["total_count"] == 2
    assert check["missing_count"] == 0
    assert check["reason_codes"] == []
    assert check["feed"] == "tool_annotations"
    assert check["source"] == (
        "mcp_common.health.tool_annotations.collect_tool_annotations_health"
    )


@pytest.mark.asyncio
async def test_tool_annotations_check_degrades_when_a_tool_is_unannotated() -> None:
    """One unannotated tool → degraded entry with a non-zero missing count."""
    from mahavishnu.mcp.bootstrap import collect_component_checks

    server = _server_listing(
        _served_tool("mahavishnu_list_repos", annotated=True),
        _served_tool("mahavishnu_unannotated", annotated=False),
    )

    check = (await collect_component_checks(server))["tool_annotations"]

    assert check["ok"] is False
    assert check["status"] == "degraded"
    assert check["healthy"] is False
    assert check["missing_count"] == 1
    assert check["missing_count"] > 0
    assert check["annotated_count"] == 1
    assert check["total_count"] == 2
    assert check["reason_codes"]
    assert check["errors_total"] == 1
    assert check["feed"] == "tool_annotations"


@pytest.mark.asyncio
async def test_tool_annotations_check_degrades_when_listing_fails() -> None:
    """A listing failure records degraded instead of breaking /health."""

    async def _failing_list_tools(*_args: Any, **_kwargs: Any) -> list[Any]:
        msg = "tools/list unavailable"
        raise RuntimeError(msg)

    server: Any = SimpleNamespace(list_tools=_failing_list_tools)

    from mahavishnu.mcp.bootstrap import collect_component_checks

    check = (await collect_component_checks(server))["tool_annotations"]

    assert check["ok"] is False
    assert check["status"] == "degraded"
    assert check["healthy"] is False
    assert check["reason_codes"] == ["tool_listing_failed"]
    assert check["feed"] == "tool_annotations"
    assert check["source"]


@pytest.mark.asyncio
async def test_tool_annotations_feed_matches_between_http_and_mcp(
    server: FastMCPServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unannotated tool degrades both surfaces identically."""

    async def _list_one_unannotated(*_args: Any, **_kwargs: Any) -> list[Any]:
        return [_served_tool("mahavishnu_unannotated", annotated=False)]

    monkeypatch.setattr(server.server, "list_tools", _list_one_unannotated)

    client = TestClient(server.server.http_app())
    http_response = client.get("/health")
    http_body = http_response.json()

    async with Client(server.server) as mcp_client:
        result = await mcp_client.call_tool("get_health", {})

    assert result.is_error is False
    mcp_body = result.structured_content
    assert mcp_body is not None

    http_check = http_body["checks"]["tool_annotations"]
    mcp_check = mcp_body["checks"]["tool_annotations"]
    assert http_check["status"] == "degraded"
    assert http_check["missing_count"] > 0
    assert http_check["reason_codes"]
    assert _stable({"tool_annotations": mcp_check}) == _stable(
        {"tool_annotations": http_check}
    )
    assert mcp_body["http_status"] == http_response.status_code
    assert mcp_body["data_feeds_ok"] == http_body["data_feeds_ok"]
