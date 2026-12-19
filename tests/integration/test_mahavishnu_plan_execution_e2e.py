"""Per-tool e2e: ``mcp__mahavishnu__mahavishnu_plan_execution``.

**This file must stay directly in ``tests/integration/``.** The
``scripts/audit_mcp_tool_e2e.py`` scan sets
``INTEGRATION_DIR = Path("tests") / "integration"`` and looks for
``test_{stem}_e2e.py`` there **without recursing**. The five sibling
plan tools are baselined e2e gaps for exactly this reason: their tests
live in ``tests/integration/plan_index/``, one level too deep.

Two guarantees are asserted here, and they are different guarantees:

1. **The tool answers.** It returns ranked rows, a corpus state and a
   scope summary, and every row states what it needs.
2. **The tool agrees with the API.** Its rows equal
   ``build_execution_index()``'s rows for the same filters. The full
   document equality -- the tool's default limit of 10 can never render
   the whole ranking -- belongs to
   ``tests/unit/plan_execution_index/test_api.py``, which compares the
   rendered bytes with the tracked file.

The corpus root is **injected**, so the test walks a known checkout
rather than whatever directory pytest happens to run in.
"""

from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path
from typing import TYPE_CHECKING

from fastmcp import FastMCP
import pytest

from mahavishnu.mcp.tools.plan_tools import (
    plan_tools_default_store_provider,
    register_plan_tools,
)
from mahavishnu.plan_execution_index.api import build_execution_index
from tests.integration.mcp_tool_harness import (
    FakeRBAC,
    call_tool,
    present_the_fleet_credential,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

REPO_ROOT = Path(__file__).resolve().parents[2]


def _as_json(value: object) -> object:
    """The value as it arrives over the wire.

    The tool's payload crosses a JSON boundary, so a tuple becomes a
    list and a ``StrEnum`` becomes its value. Comparing two Python
    objects that differ only in that way would fail on the transport
    rather than on the thing being compared.
    """
    return json.loads(json.dumps(value))


@pytest.fixture
def repo_root() -> Path:
    """The checkout whose corpus the tool walks."""
    return REPO_ROOT


@pytest.fixture
async def server(repo_root: Path) -> AsyncIterator[FastMCP]:
    """A real FastMCP server with the plan tools registered.

    The corpus root is injected, so the ranking does not depend on the
    working directory the test runs in.
    """
    fastmcp = FastMCP("plan_execution-e2e")
    present_the_fleet_credential(fastmcp)
    register_plan_tools(
        fastmcp,
        store_provider=plan_tools_default_store_provider,
        rbac_manager=FakeRBAC(),
        corpus_root_provider=lambda: repo_root,
    )
    yield fastmcp


class TestTheExecutionTool:
    async def test_the_tool_returns_ranked_rows(self, server: FastMCP) -> None:
        """The tool answers with rows, and every row says what it needs."""
        result = await call_tool(server, "mahavishnu_plan_execution", {"limit": 5})

        assert isinstance(result, dict)
        assert result["status"] == "ok"
        assert result["ranked"]
        assert result["corpus"]["available"] is True
        assert result["corpus"]["reason"] == ""
        assert all(row["needs"] for row in result["ranked"])

    async def test_the_envelope_keeps_the_old_fields_and_gains_the_new_ones(
        self, server: FastMCP
    ) -> None:
        """The served envelope is a contract.

        ``score`` and ``confidence`` stay: dropping a field from a served
        envelope breaks every consumer that reads it. ``priority_class``
        and ``pending_blockers`` are added alongside -- the rendered
        document publishes those two and neither number.
        """
        result = await call_tool(server, "mahavishnu_plan_execution", {"limit": 5})

        assert isinstance(result, dict)
        assert result["ranked"]
        for row in result["ranked"]:
            assert "score" in row
            assert "confidence" in row
            assert row["priority_class"] in {"critical", "high", "medium", "low"}
            assert isinstance(row["pending_blockers"], int)

    async def test_the_tool_agrees_with_the_api(self, server: FastMCP) -> None:
        """The tool's rows are the API's rows -- same filters, same order.

        Without this the tool could drift from the ranking, and the
        tracked document would describe a ranking the fleet cannot ask
        for.

        The comparison is JSON to JSON, because the tool's payload *is*
        JSON: a tuple arrives as a list and a ``StrEnum`` as its value.
        Comparing the Python objects directly would fail on the
        transport rather than on the ranking.
        """
        expected = build_execution_index(REPO_ROOT, limit=5)
        result = await call_tool(server, "mahavishnu_plan_execution", {"limit": 5})

        assert result["ranked"] == _as_json([asdict(row) for row in expected.ranked])

    async def test_the_limit_caps_the_rows(self, server: FastMCP) -> None:
        """The limit is the limit, and the default is ten."""
        result = await call_tool(server, "mahavishnu_plan_execution", {"limit": 2})
        assert len(result["ranked"]) == 2

        defaulted = await call_tool(server, "mahavishnu_plan_execution", {})
        assert len(defaulted["ranked"]) == 10

    async def test_a_status_filter_narrows_the_rows(self, server: FastMCP) -> None:
        """A filter narrows the result, and every surviving row carries it."""
        unfiltered = await call_tool(server, "mahavishnu_plan_execution", {"limit": 50})
        status = unfiltered["ranked"][0]["status"]

        filtered = await call_tool(
            server, "mahavishnu_plan_execution", {"status": status, "limit": 50}
        )

        assert filtered["ranked"]
        assert all(row["status"] == status for row in filtered["ranked"])

    async def test_an_impossible_filter_returns_no_rows(self, server: FastMCP) -> None:
        """No match is an empty ranking, not an error."""
        result = await call_tool(
            server, "mahavishnu_plan_execution", {"needs": "no-such-requirement"}
        )

        assert result["status"] == "ok"
        assert result["ranked"] == []
        assert result["bundles"] == []

    async def test_the_summary_accounts_for_every_document(
        self, server: FastMCP
    ) -> None:
        """The corpus is fully accounted for: nothing is silently dropped."""
        result = await call_tool(server, "mahavishnu_plan_execution", {"limit": 1})
        summary = result["summary"]

        assert (
            summary["included"] + summary["excluded"] + summary["needs_evidence"]
            == (summary["total"])
        )


class TestTheCorpusState:
    """Three states, and they must not look alike.

    A failed walk and a repository with nothing open both produce an
    empty ranking. A caller that reads the empty ranking as "nothing to
    do" is wrong in the first case, so the state travels with the
    answer.
    """

    async def test_a_root_that_does_not_exist_is_reported_as_such(
        self, tmp_path: Path
    ) -> None:
        fastmcp = FastMCP("plan_execution-missing-root")
        present_the_fleet_credential(fastmcp)
        register_plan_tools(
            fastmcp,
            store_provider=plan_tools_default_store_provider,
            rbac_manager=FakeRBAC(),
            corpus_root_provider=lambda: tmp_path / "no-such-directory",
        )

        result = await call_tool(fastmcp, "mahavishnu_plan_execution", {"limit": 5})

        assert result["corpus"]["available"] is False
        assert result["corpus"]["reason"] == "repository root not found"
        assert result["ranked"] == []

    async def test_no_root_at_all_is_reported_as_such(self) -> None:
        """A provider that answers ``None`` means "there is no corpus here"."""
        fastmcp = FastMCP("plan_execution-no-root")
        present_the_fleet_credential(fastmcp)
        register_plan_tools(
            fastmcp,
            store_provider=plan_tools_default_store_provider,
            rbac_manager=FakeRBAC(),
            corpus_root_provider=lambda: None,
        )

        result = await call_tool(fastmcp, "mahavishnu_plan_execution", {"limit": 5})

        assert result["corpus"]["available"] is False
        assert result["corpus"]["reason"] == "repository root not found"
        assert result["ranked"] == []

    async def test_a_root_git_cannot_answer_is_not_an_empty_ranking(
        self, tmp_path: Path
    ) -> None:
        """A root that resolves but git cannot answer is its own state.

        The corpus is empty *because the walk failed*, not because every
        plan has shipped. The payload has to say so, and the status has
        to say "degraded" so a client that branches on the status alone
        does not read the failure as success.
        """
        checkout = tmp_path / "not-a-checkout"
        (checkout / "docs" / "plans").mkdir(parents=True)
        fastmcp = FastMCP("plan_execution-git-failure")
        present_the_fleet_credential(fastmcp)
        register_plan_tools(
            fastmcp,
            store_provider=plan_tools_default_store_provider,
            rbac_manager=FakeRBAC(),
            corpus_root_provider=lambda: checkout,
        )

        result = await call_tool(fastmcp, "mahavishnu_plan_execution", {"limit": 5})

        assert result["corpus"]["available"] is False
        assert result["corpus"]["reason"] == "git could not list the tracked corpus"
        assert result["ranked"] == []
        assert result["status"] == "degraded"


class TestTheAuthGate:
    async def test_a_missing_user_id_returns_the_auth_envelope(
        self, server: FastMCP
    ) -> None:
        """REQ-PLAN-010: the tool is gated, and the gate answers, not raises."""
        result = await call_tool(
            server, "mahavishnu_plan_execution", {"limit": 5}, user_id=None
        )

        assert result["status"] == "error"
        assert result["error_code"] == "AUTH_REQUIRED"
