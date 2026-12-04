"""Unit tests for the ``plan_*`` MCP tools (Task 11, REQ-PLAN-010).

Covers registration (all five tools land on the FastMCP server), the
``store_provider`` DI contract, and the per-tool behaviour reached through
the ``require_mcp_auth`` wrapper.

Every tool here is gated on ``READ_PLAN_INDEX``, which is satisfied only
when the request also presents the fleet credential (REQ-EXECIDX-014).
These tests exercise the tools' behaviour, not that rule — the rule is
pinned in ``tests/unit/mcp/test_plan_index_credential_gate.py`` — so the
credential is presented for every test here.

The FastMCP stand-in below mirrors the real ``FastMCP.tool`` signature
closely enough for these tests: ``tool(name=..., **kwargs)`` returns a
decorator. It returns the decorated function unchanged (the real decorator
returns a ``FunctionTool``) so the tests can invoke the wrapped coroutine
directly.
"""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from mahavishnu.mcp.tools.plan_tools import (
    plan_tools_default_store_provider,
    register_plan_tools,
)
from mahavishnu.plan_index.errors import PlanNotFoundError
from mahavishnu.plan_index.record import PlanRecord
from mahavishnu.plan_index.store import PlanIndexStore
from mahavishnu.plan_index.testing import FakeMCP as _StorageMCP

if TYPE_CHECKING:
    from mahavishnu.core.permissions import (
        Permission,  # annotation-only with __future__ annotations
    )

TOOL_NAMES = (
    "mahavishnu_plan_list",
    "mahavishnu_plan_show",
    "mahavishnu_plan_search",
    "mahavishnu_plan_vitals",
    "mahavishnu_plan_rebuild_status",
    "mahavishnu_plan_execution",
)


class _FakeRBAC:
    """Permissive fake RBAC manager for the per-tool tests.

    ``alice`` (the user_id every per-tool test passes) is granted
    ``READ_PLAN_INDEX`` on every repo. Other users are denied by
    default, so the missing-user_id test still observes AUTH_REQUIRED
    rather than silently passing through.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Permission]] = []

    async def check_permission(
        self, user_id: str, repo: str, permission: Permission
    ) -> bool:
        self.calls.append((user_id, repo, permission))
        return user_id == "alice"


class FakeMCP(_StorageMCP):
    """FastMCP stand-in that also satisfies PlanIndexStore's MCP client surface.

    The store's ``_MCPClient`` protocol requires ``put``/``get``/
    ``list_prefix``/``delete``; we inherit them from
    :class:`mahavishnu.plan_index.testing.FakeMCP` (imported above as
    ``_StorageMCP``) and add the FastMCP-shaped ``tool`` decorator so
    ``register_plan_tools`` can register handlers against the same
    instance the test then hands to ``PlanIndexStore``.
    """

    def __init__(self) -> None:
        super().__init__()
        self.tools: dict[str, Any] = {}

    def tool(self, name: str | None = None, **kwargs: Any) -> Any:
        def decorator(fn: Any) -> Any:
            self.tools[name or fn.__name__] = fn
            return fn

        return decorator


def _sample_record(plan_id: str = "1" * 32) -> PlanRecord:
    return PlanRecord(
        plan_id=plan_id,
        path="docs/plans/x.md",
        title="X",
        status="active",
        role="implementation",
        topic="routing",
        date="2026-09-15",
        last_reviewed="2026-09-15",
        superseded_by=None,
        blocks_on=[],
        sha="f" * 40,
        repo="github.com/example/repo",
        updated_at_ms=1700000000000,
    )


@pytest.fixture(autouse=True)
def _fleet_credential(monkeypatch: pytest.MonkeyPatch) -> None:
    """Present the fleet credential for every test in this module.

    ``READ_PLAN_INDEX`` needs the credential on top of the RBAC grant —
    see the module docstring.
    """

    async def _verified() -> bool:
        return True

    monkeypatch.setattr(
        "mahavishnu.mcp.auth.fleet_credential_verified", _verified, raising=True
    )


@pytest.fixture
def store() -> PlanIndexStore:
    """A single FakeMCP-backed store shared across one test."""
    return PlanIndexStore(FakeMCP())


@pytest.fixture
def tools(store: PlanIndexStore) -> dict[str, Any]:
    """Register the five tools against a shared store and return them by name.

    A permissive fake RBAC manager is wired (Task 11.7) so the auth
    gate fires ``check_permission``. Tests that exercise the
    missing-user_id path still observe AUTH_REQUIRED because the
    manager is in place.
    """
    mcp = FakeMCP()

    def provider() -> PlanIndexStore:
        return store

    register_plan_tools(mcp, store_provider=provider, rbac_manager=_FakeRBAC())
    return mcp.tools


class TestRegisterPlanTools:
    def test_register_returns_none(self) -> None:
        """Registration with the default dev provider must not raise."""
        mcp = FakeMCP()
        result = register_plan_tools(
            mcp, store_provider=plan_tools_default_store_provider
        )
        assert result is None

    def test_decorators_callable(self) -> None:
        """Every tool in ``TOOL_NAMES`` is registered under its spec name."""
        mcp = FakeMCP()
        register_plan_tools(mcp, store_provider=plan_tools_default_store_provider)

        assert len(mcp.tools) == len(TOOL_NAMES)
        for name in TOOL_NAMES:
            assert name in mcp.tools
            assert inspect.iscoroutinefunction(mcp.tools[name])

    def test_store_provider_is_keyword_only_and_required(self) -> None:
        """``store_provider`` has no default and cannot be passed positionally."""
        sig = inspect.signature(register_plan_tools)
        param = sig.parameters["store_provider"]

        assert param.kind is inspect.Parameter.KEYWORD_ONLY
        assert param.default is inspect.Parameter.empty

    def test_missing_store_provider_raises_type_error(self) -> None:
        with pytest.raises(TypeError):
            register_plan_tools(FakeMCP())

    def test_default_store_provider_returns_fresh_store(self) -> None:
        first = plan_tools_default_store_provider()
        second = plan_tools_default_store_provider()

        assert isinstance(first, PlanIndexStore)
        assert isinstance(second, PlanIndexStore)
        assert first is not second


class TestPlanListTool:
    async def test_returns_result_envelope(
        self, tools: dict[str, Any], store: PlanIndexStore
    ) -> None:
        await store.upsert(_sample_record())

        result = await tools["mahavishnu_plan_list"](user_id="alice")

        assert result["status"] == "ok"
        assert result["total"] == len(result["plans"])
        assert result["total"] == 1
        assert result["plans"][0]["plan_id"] == "1" * 32

    async def test_status_filter_routes_to_list_by_status(
        self, tools: dict[str, Any], store: PlanIndexStore
    ) -> None:
        await store.upsert(_sample_record())

        result = await tools["mahavishnu_plan_list"](status="active", user_id="alice")

        assert result["total"] == 1
        assert result["plans"][0]["status"] == "active"

    async def test_topic_filter_routes_to_list_by_topic(
        self, tools: dict[str, Any], store: PlanIndexStore
    ) -> None:
        await store.upsert(_sample_record())

        matched = await tools["mahavishnu_plan_list"](topic="routing", user_id="alice")
        unmatched = await tools["mahavishnu_plan_list"](
            topic="unrelated", user_id="alice"
        )

        assert matched["total"] == 1
        assert unmatched["total"] == 0

    async def test_date_range_filter(
        self, tools: dict[str, Any], store: PlanIndexStore
    ) -> None:
        await store.upsert(_sample_record())

        inside = await tools["mahavishnu_plan_list"](
            date_from="2026-09-01", date_to="2026-09-30", user_id="alice"
        )
        outside = await tools["mahavishnu_plan_list"](
            date_from="2026-01-01", date_to="2026-01-31", user_id="alice"
        )

        assert inside["total"] == 1
        assert outside["total"] == 0

    async def test_empty_store_returns_zero_total(self, tools: dict[str, Any]) -> None:
        result = await tools["mahavishnu_plan_list"](user_id="alice")

        assert result == {"plans": [], "total": 0, "status": "ok"}


class TestPlanShowTool:
    async def test_round_trip_upsert_then_show(
        self, tools: dict[str, Any], store: PlanIndexStore
    ) -> None:
        await store.upsert(_sample_record())

        result = await tools["mahavishnu_plan_show"](plan_id="1" * 32, user_id="alice")

        assert result["plan_id"] == "1" * 32
        assert result["path"] == "docs/plans/x.md"
        assert result["status"] == "active"

    async def test_missing_plan_raises_plan_not_found(
        self, tools: dict[str, Any]
    ) -> None:
        with pytest.raises(PlanNotFoundError) as excinfo:
            await tools["mahavishnu_plan_show"](plan_id="0" * 32, user_id="alice")

        assert excinfo.value.plan_id == "0" * 32


class TestPlanSearchTool:
    async def test_matches_on_title(
        self, tools: dict[str, Any], store: PlanIndexStore
    ) -> None:
        await store.upsert(_sample_record())

        result = await tools["mahavishnu_plan_search"](query="routing", user_id="alice")

        assert isinstance(result, list)
        assert len(result) == 1
        assert result[0]["plan_id"] == "1" * 32

    async def test_empty_query_returns_empty_list(
        self, tools: dict[str, Any], store: PlanIndexStore
    ) -> None:
        await store.upsert(_sample_record())

        assert await tools["mahavishnu_plan_search"](query="", user_id="alice") == []

    async def test_no_match_returns_empty_list(
        self, tools: dict[str, Any], store: PlanIndexStore
    ) -> None:
        await store.upsert(_sample_record())

        assert (
            await tools["mahavishnu_plan_search"](query="zzzz-nomatch", user_id="alice")
            == []
        )


class TestPlanVitalsTool:
    async def test_returns_vitals_shape(
        self, tools: dict[str, Any], store: PlanIndexStore
    ) -> None:
        await store.upsert(_sample_record())

        result = await tools["mahavishnu_plan_vitals"](user_id="alice")

        for key in (
            "total",
            "by_status",
            "by_role",
            "by_topic_top10",
            "cycles_total",
            "successful_cycles_total",
            "errors_total",
            "recent_errors",
            "tripwire",
        ):
            assert key in result
        assert result["total"] == 1
        assert result["by_status"] == {"active": 1}


class TestPlanRebuildStatusTool:
    async def test_returns_rebuild_status_shape(self, tools: dict[str, Any]) -> None:
        result = await tools["mahavishnu_plan_rebuild_status"](user_id="alice")

        assert result["cycles_total"] == 0
        assert result["successful_cycles_total"] == 0
        assert result["errors_total"] == 0
        assert result["recent_errors"] == []
        assert result["stale"] is True
        assert result.get("last_rebuild_ms") is None


class TestTheCorpusWalkTimeout:
    """A walk that exceeds its bound is a failure, not an empty ranking.

    The bound is what keeps a hung ``git`` from hanging the MCP server
    for ever. Without it, the server's event loop is stuck for as long
    as git is; with it, the answer is the same state a failed walk
    gives -- so a timed-out walk and an empty corpus do not look alike.
    """

    async def test_a_walk_that_exceeds_the_bound_reports_an_unreadable_corpus(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mahavishnu.mcp.tools import plan_tools

        # A bound of zero expires before the walk can finish, whatever
        # the corpus holds.
        monkeypatch.setattr(plan_tools, "CORPUS_WALK_TIMEOUT_SECONDS", 0)

        result = await plan_tools._rank_off_loop(
            Path(__file__).resolve().parents[3],
            limit=5,
            bundle=None,
            needs=None,
            status=None,
        )

        assert result.corpus.available is False
        assert result.corpus.reason == "git could not list the tracked corpus"
        assert result.ranked == ()

    async def test_a_walk_that_fits_the_bound_answers_normally(self) -> None:
        from mahavishnu.mcp.tools import plan_tools

        result = await plan_tools._rank_off_loop(
            Path(__file__).resolve().parents[3],
            limit=5,
            bundle=None,
            needs=None,
            status=None,
        )

        assert result.corpus.available is True
        assert result.ranked


class TestAuthEnvelope:
    """``require_mcp_auth`` short-circuits every tool when ``user_id`` is absent."""

    @pytest.mark.parametrize("tool_name", TOOL_NAMES)
    async def test_missing_user_id_returns_auth_required(
        self, tools: dict[str, Any], tool_name: str
    ) -> None:
        kwargs: dict[str, Any] = {}
        if tool_name == "mahavishnu_plan_show":
            kwargs["plan_id"] = "1" * 32
        elif tool_name == "mahavishnu_plan_search":
            kwargs["query"] = "routing"

        result = await tools[tool_name](**kwargs)

        assert result["status"] == "error"
        assert result["error_code"] == "AUTH_REQUIRED"

    @pytest.mark.parametrize("tool_name", TOOL_NAMES)
    async def test_tools_accept_user_id_kwarg(
        self, tools: dict[str, Any], tool_name: str
    ) -> None:
        """Each tool must declare ``user_id`` so the auth decorator can forward it."""
        fn = tools[tool_name]
        sig = inspect.signature(inspect.unwrap(fn))

        assert "user_id" in sig.parameters
