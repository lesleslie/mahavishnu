"""`mahavishnu plan` CLI subcommand.

Mirrors mcp__mahavishnu__plan_* tools. Read commands (list, show, vitals,
search) use PlanIndexStore against a local MCP. purge is an operator
escape hatch for explicit MCP-record deletion (REQ-PLAN-... deferral
to follow-on CLI; placeholder returns "not yet implemented" until then).

`execution` is different from the rest: it reads the *advisory ranking*
rather than the store, and it resolves the corpus root the same way the
MCP tool does -- ``resolve_project_root()``, which answers
``MAHAVISHNU_PROJECT_ROOT`` first, then the checkout the package was
installed from, and only then walks up from the working directory. Two
callers, one root resolver, so the terminal and the agent rank the same
corpus.
"""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING

import typer

from mahavishnu.core.async_patterns import run_sync
from mahavishnu.plan_execution_index.api import (
    build_execution_index,
    execution_payload,
)
from mahavishnu.plan_execution_index.render import render_view_markdown
from mahavishnu.plan_execution_index.scope import UnmappedStatusError
from mahavishnu.plan_index import PlanId
from mahavishnu.plan_index.cron_core import resolve_project_root
from mahavishnu.plan_index.store import PlanIndexStore
from mahavishnu.plan_index.testing import (
    FakeMCP,
)  # dev-time only; production uses real MCP

if TYPE_CHECKING:
    from collections.abc import Coroutine

__all__ = ["plan_app"]

plan_app = typer.Typer(help="Plan index commands (mirror mcp__mahavishnu__plan_*)")


def _get_store() -> PlanIndexStore:
    """Return a PlanIndexStore.

    Production reads ``MAHAVISHNU_MCP_URL`` to construct a real MCP
    client; the dev/test fallback uses ``FakeMCP`` so the CLI works
    without a running MCP.
    """
    if os.environ.get("MAHAVISHNU_MCP_URL"):
        # Real-MCP wiring deferred to follow-on PR. For now raise to
        # avoid silently masking operator intent.
        raise NotImplementedError(
            "MAHAVISHNU_MCP_URL is set but real-MCP CLI wiring is not yet implemented"
        )
    return PlanIndexStore(FakeMCP())


def _run_async[T](coro: Coroutine[object, object, T]) -> T:
    """Bridge for running async coroutines from sync CLI commands."""
    return run_sync(coro)


@plan_app.command("list")
def list_cmd(
    status: str | None = typer.Option(None, "--status", help="Filter by status"),
    topic: str | None = typer.Option(None, "--topic", help="Filter by topic"),
    limit: int = typer.Option(50, "--limit", help="Max records to return"),
) -> None:
    """List plans."""
    store = _get_store()
    if status:
        records = _run_async(store.list_by_status(status, limit=limit))
    elif topic:
        records = _run_async(store.list_by_topic(topic, limit=limit))
    else:
        records = _run_async(store.list_all(limit=limit))
    typer.echo(json.dumps(records, indent=2, default=str))


@plan_app.command("show")
def show_cmd(
    plan_id: str = typer.Argument(..., help="32-hex plan_id or 8-hex prefix"),
) -> None:
    """Show one plan by plan_id."""
    store = _get_store()
    record = _run_async(store.get(PlanId(plan_id)))
    if record is None:
        typer.echo(f"Plan not found: {plan_id}", err=True)
        raise typer.Exit(code=1)
    typer.echo(json.dumps(record, indent=2, default=str))


@plan_app.command("vitals")
def vitals_cmd() -> None:
    """Show plan index vitals."""
    store = _get_store()
    v = _run_async(store.vitals())
    typer.echo(json.dumps(v, indent=2, default=str))


@plan_app.command("search")
def search_cmd(
    query: str = typer.Argument(..., help="Lexical query for title + topic"),
    limit: int = typer.Option(20, "--limit"),
) -> None:
    """Search plans by lexical match."""
    store = _get_store()
    results = _run_async(store.search(query, limit=limit))
    typer.echo(json.dumps(results, indent=2, default=str))


@plan_app.command("purge")
def purge_cmd(
    plan_id: str = typer.Argument(..., help="Plan to purge from MCP"),
) -> None:
    """Operator escape hatch — explicit MCP-record deletion.

    PLACEHOLDER: returns "not yet implemented" until the broader
    decommission story (Open Question #3) ships.
    """
    typer.echo(f"purge for {plan_id} not yet implemented (see Open Question #3)")
    raise typer.Exit(code=2)


@plan_app.command("execution")
# Implements: REQ-EXECIDX-012
def execution_cmd(
    limit: int = typer.Option(10, "--limit", help="Max rows to show"),
    bundle: str | None = typer.Option(None, "--bundle", help="Only this bundle"),
    needs: str | None = typer.Option(
        None, "--needs", help="Only rows whose need contains this text"
    ),
    status: str | None = typer.Option(None, "--status", help="Only this status"),
    as_json: bool = typer.Option(
        False, "--json", help="Emit the machine-readable payload instead"
    ),
    markdown: bool = typer.Option(
        False, "--markdown", help="Emit the markdown view (the default)"
    ),
) -> None:
    """Rank the open plans: what to do next, what blocks it, what it needs.

    Advisory: this command dispatches nothing. It reads the same corpus
    the tracked execution index reads, and prints the same ranking in a
    terminal.

    An empty ranking and "there is no corpus" are different answers, so
    an unreadable corpus prints why and exits non-zero rather than
    printing an empty table.
    """
    if as_json and markdown:
        typer.echo("--json and --markdown are mutually exclusive", err=True)
        raise typer.Exit(code=2)

    if limit < 0:
        typer.echo("--limit must not be negative", err=True)
        raise typer.Exit(code=2)

    root = resolve_project_root()
    try:
        result = build_execution_index(
            root,
            limit=limit,
            bundle=bundle,
            needs=needs,
            status=status,
        )
    except UnmappedStatusError as error:
        # A document the index cannot read is a question, not an
        # exclusion -- so this is a failure, not an empty ranking. It
        # is still a readable one: the traceback named the exception,
        # not the document to fix.
        typer.echo(
            f"corpus unreadable: {error.path} has status {error.status!r}, "
            "which maps to no lifecycle value",
            err=True,
        )
        raise typer.Exit(code=1) from error

    if not result.corpus.available:
        typer.echo(f"corpus unavailable: {result.corpus.reason}", err=True)
        raise typer.Exit(code=1)

    if as_json:
        typer.echo(json.dumps(execution_payload(result), indent=2, default=str))
        return

    typer.echo(
        render_view_markdown(
            result.filtered_index(),
            scope_summary=result.summary,
            corpus_dirs=result.corpus_dirs,
        )
    )
