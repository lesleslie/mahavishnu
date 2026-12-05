"""``mcp__mahavishnu__plan_*`` tools — the MCP surface over the plan index.

REQ-PLAN-010: all five tools are gated by
``@require_mcp_auth(required_permission=Permission.READ_PLAN_INDEX)``.
The decorator is applied here; ``tests/unit/mcp/test_plan_tools_auth_gate.py``
enforces that it stays applied.

The store is injected via ``store_provider`` so tests can supply a
``FakeMCP``-backed store. Production wires a real MCP-backed store at
``MahavishnuApp`` startup (Task 12); there is deliberately no production
default here.

The *corpus root* is injected the same way, through
``corpus_root_provider``, so the execution-index tool walks a known
checkout rather than whatever directory the server happens to be
running in.

Each tool accepts a trailing ``user_id`` parameter because
:func:`mahavishnu.mcp.auth.require_mcp_auth` reads ``user_id`` from the call
kwargs and then forwards **all** kwargs to the wrapped function. Without the
parameter an authenticated call would raise ``TypeError``. This mirrors the
established shape in :mod:`mahavishnu.mcp.tools.webhook_tools`.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from oneiric.core.logging import get_logger

from mahavishnu.core.permissions import Permission
from mahavishnu.mcp.auth import require_mcp_auth
from mahavishnu.plan_execution_index.api import (
    ExecutionIndexResult,
    build_execution_index,
    execution_payload,
    unavailable_result,
)
from mahavishnu.plan_index.cron_core import resolve_project_root
from mahavishnu.plan_index.errors import PlanNotFoundError
from mahavishnu.plan_index.store import PlanIndexStore
from mahavishnu.plan_index.testing import FakeMCP

if TYPE_CHECKING:
    from mcp_common.fastmcp import FastMCP

    from mahavishnu.plan_index import PlanId

#: Zero-arg factory returning the store a tool invocation should read from.
StoreProvider = Callable[[], PlanIndexStore]

#: Zero-arg factory returning the repository root to walk, or ``None``
#: when there is none. ``None`` is a real answer, not a missing one: it
#: is the difference between "there is no corpus here" and "the corpus
#: is empty".
CorpusRootProvider = Callable[[], Path | None]

#: How long the corpus walk may take before the answer becomes "the
#: corpus could not be read". The walk forks git and reads files
#: synchronously, so an unbounded wait would hang the MCP server's
#: event loop. Sixty seconds is the budget the wire-up contract sets for
#: an audit script.
CORPUS_WALK_TIMEOUT_SECONDS = 60.0

__all__ = [
    "CORPUS_WALK_TIMEOUT_SECONDS",
    "CorpusRootProvider",
    "StoreProvider",
    "plan_tools_default_store_provider",
    "register_plan_tools",
]

logger = get_logger(__name__)


def plan_tools_default_store_provider() -> PlanIndexStore:
    """Dev/test store provider backed by the in-memory :class:`FakeMCP`.

    Production callers MUST inject a real MCP-backed provider instead;
    this exists so tests (and local smoke runs) can register the tools
    without standing up MCP.
    """
    return PlanIndexStore(FakeMCP())


def _default_corpus_root_provider() -> Path | None:
    """The repository root to walk when no provider was injected.

    ``resolve_project_root`` answers ``MAHAVISHNU_PROJECT_ROOT`` first,
    then the checkout this package was installed from, and only then
    walks up from the working directory looking for a ``.git`` entry.
    It may answer ``None``, and that is a real answer: there is no
    corpus here.
    """
    return resolve_project_root()


async def _rank_off_loop(
    root: Path | None,
    *,
    limit: int | None,
    bundle: str | None,
    needs: str | None,
    status: str | None,
) -> ExecutionIndexResult:
    """Rank the corpus off the event loop, and bound how long that takes.

    The walk forks git and reads every document's frontmatter and body.
    That is blocking I/O, and the repo's rule is that I/O in the
    orchestration layer is async -- so it runs in an executor rather
    than on the loop.

    The bound matters as much as the offload: an unbounded wait would
    hang the MCP server for as long as git hung. On expiry the answer is
    the same state a failed walk gives, so a hung git and an empty
    corpus do not look alike.

    **The executor is this tool's own.** The default executor is shared
    process-wide with every other offload in the server, and a timed-out
    walk keeps its thread until the walk finishes -- so twelve
    concurrent timeouts would exhaust the shared pool and block every
    other offload in the server. A private pool means a stuck walk
    costs this tool one thread.

    The executor thread cannot be cancelled -- it is already inside git
    -- so it finishes on its own and its answer is discarded. The walk
    is read-only, so a discarded answer cannot corrupt anything.
    """
    loop = asyncio.get_running_loop()
    walk = partial(
        build_execution_index,
        root,
        limit=limit,
        bundle=bundle,
        needs=needs,
        status=status,
    )
    executor = ThreadPoolExecutor(
        max_workers=1, thread_name_prefix="plan-execution-walk"
    )
    try:
        return await asyncio.wait_for(
            loop.run_in_executor(executor, walk),
            timeout=CORPUS_WALK_TIMEOUT_SECONDS,
        )
    except TimeoutError:
        logger.warning(
            "plan_execution: corpus walk exceeded %ss; reporting an unreadable corpus",
            CORPUS_WALK_TIMEOUT_SECONDS,
        )
        return unavailable_result(
            str(root) if root is not None else "",
            "git could not list the tracked corpus",
        )
    finally:
        # The walk has finished, or it has been abandoned and will
        # finish on its own. Either way this pool is not reused.
        executor.shutdown(wait=False)


def register_plan_tools(
    mcp: FastMCP,
    *,
    store_provider: StoreProvider,
    rbac_manager: Any | None = None,
    corpus_root_provider: CorpusRootProvider | None = None,
) -> None:
    """Register the ``plan_*`` tools with the FastMCP server.

    ``store_provider`` is keyword-only and required: ``MahavishnuApp`` injects
    the real MCP-backed store at startup. Tests pass
    :func:`plan_tools_default_store_provider`.

    ``rbac_manager`` is keyword-only and defaults to ``None``. Production
    wiring at :func:`mahavishnu.mcp.bootstrap._register_plan_tools` injects
    the real :class:`~mahavishnu.core.permissions.RBACManager` so the
    :func:`~mahavishnu.mcp.auth.require_mcp_auth` gate is enforced.
    Tests may omit it; the decorator will deny with
    ``error_code == "AUTH_NOT_CONFIGURED"`` rather than silently allow.

    ``corpus_root_provider`` is keyword-only and defaults to ``None``, which
    falls back to :func:`~mahavishnu.plan_index.cron_core.resolve_project_root`.
    Production wiring injects the same resolver explicitly, so the tool
    never depends on the server's working directory.

    Structural note: FastMCP's ``@mcp.tool()`` decorator introspects each
    function's name and signature to build the MCP tool schema, so the tool
    bodies must be defined inline. The per-tool logic delegates straight to
    :class:`~mahavishnu.plan_index.store.PlanIndexStore`, which stays testable
    in isolation.
    """
    provider = store_provider
    root_provider = corpus_root_provider or _default_corpus_root_provider

    @mcp.tool(name="mahavishnu_plan_list")
    @require_mcp_auth(
        rbac_manager=rbac_manager, required_permission=Permission.READ_PLAN_INDEX
    )
    async def mahavishnu_plan_list(
        status: str | None = None,
        topic: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        limit: int = 50,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """List plans, optionally filtered by status, topic, or date range.

        Filters are mutually exclusive and evaluated in priority order:
        ``status`` > ``topic`` > ``date_from``/``date_to`` > unfiltered.
        """
        store = provider()
        if status:
            records = await store.list_by_status(status, limit=limit)
        elif topic:
            records = await store.list_by_topic(topic, limit=limit)
        elif date_from and date_to:
            records = await store.list_by_date_range(date_from, date_to)
        else:
            records = await store.list_all(limit=limit)
        return {
            "plans": records,
            "total": len(records),
            "status": "ok",
        }

    @mcp.tool(name="mahavishnu_plan_show")
    @require_mcp_auth(
        rbac_manager=rbac_manager, required_permission=Permission.READ_PLAN_INDEX
    )
    async def mahavishnu_plan_show(
        plan_id: str, user_id: str | None = None
    ) -> dict[str, Any]:
        """Show one plan by ``plan_id``. Raises ``PlanNotFoundError`` if absent."""
        store = provider()
        record = await store.get(cast("PlanId", plan_id))
        if record is None:
            raise PlanNotFoundError(plan_id)
        return cast("dict[str, Any]", record)

    @mcp.tool(name="mahavishnu_plan_search")
    @require_mcp_auth(
        rbac_manager=rbac_manager, required_permission=Permission.READ_PLAN_INDEX
    )
    async def mahavishnu_plan_search(
        query: str,
        limit: int = 20,
        user_id: str | None = None,
    ) -> dict[str, Any] | list[dict[str, Any]]:
        """Lexical search over plan titles and topics. Empty query returns ``[]``.

        The return type admits the auth gate's denial envelope as well
        as the matched records, because the gate wraps every tool body:
        a schema that admitted only the array would advertise a shape
        the tool does not always answer with, and a client that
        validated against it would reject a refusal it should read.
        """
        if not query:
            return []
        store = provider()
        return cast("list[dict[str, Any]]", await store.search(query, limit=limit))

    @mcp.tool(name="mahavishnu_plan_vitals")
    @require_mcp_auth(
        rbac_manager=rbac_manager, required_permission=Permission.READ_PLAN_INDEX
    )
    async def mahavishnu_plan_vitals(user_id: str | None = None) -> dict[str, Any]:
        """Aggregate counters, per-status/role/topic breakdowns, and tripwire state."""
        store = provider()
        return cast("dict[str, Any]", await store.vitals())

    @mcp.tool(name="mahavishnu_plan_rebuild_status")
    @require_mcp_auth(
        rbac_manager=rbac_manager, required_permission=Permission.READ_PLAN_INDEX
    )
    async def mahavishnu_plan_rebuild_status(
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Rebuild cycle counters, staleness flag, and (redacted) lock holder."""
        store = provider()
        return cast("dict[str, Any]", await store.rebuild_status())

    @mcp.tool(name="mahavishnu_plan_execution")
    @require_mcp_auth(
        rbac_manager=rbac_manager, required_permission=Permission.READ_PLAN_INDEX
    )
    # Implements: REQ-EXECIDX-011
    async def mahavishnu_plan_execution(
        limit: int = 10,
        bundle: str | None = None,
        needs: str | None = None,
        status: str | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Rank the open plans: what to do next, what blocks it, what it needs.

        The ranking is advisory. This tool dispatches nothing; it answers
        "what should come next, and what does it need" for the plan corpus.

        ``limit`` caps the rows. ``bundle``, ``needs`` and ``status`` filter
        them. The corpus state says whether there was a corpus to rank: an
        empty ranking and "no corpus here" are different answers, and the
        payload keeps them apart.
        """
        result = await _rank_off_loop(
            root_provider(),
            limit=limit,
            bundle=bundle,
            needs=needs,
            status=status,
        )
        return execution_payload(result)

    logger.debug("plan_index: registered 6 plan_* MCP tools")
