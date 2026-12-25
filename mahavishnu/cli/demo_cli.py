"""``mahavishnu demo <engine|adapter>`` — first-class demo commands.

Re-creates the precedent set by commit ``55630b45`` (Oct 9 2026, since
reverted in an untraceable merge). Each sub-command runs an opinionated
one-line scenario so operators can see the substrate in action without
ad-hoc scripts.

**Wire-up contract (anti-revert)** — three markers all must move together:

1. This docstring references ``mahavishnu/_main_cli.py`` ``=== DEMO
   SUB-COMMANDS ===`` block.
2. ``mahavishnu/_main_cli.py`` carries the matching ``=== DEMO
   SUB-COMMANDS ===`` comment + ``from .cli.demo_cli import demo_app;
   app.add_typer(demo_app, name="demo")`` wiring.
3. ``tests/unit/cli/test_cli_wireup_invariants.py::test_demo_subcommands_wired``
   asserts the ``demo`` Typer group is registered in
   ``mahavishnu._main_cli.app.registered_groups``.

If any marker is missing, the demo commands are silently reverted. A
failing CI is the load-bearing signal — do not remove any of the three.

**Implementation notes:**

- Module-level Typer (``demo_app``) per the Pattern A convention used by
  ``executions_cli``, ``jot_cli``, ``board_cli``, and ``acp_cli``.
- Each sub-command is a Typer callback that reads config via
  ``get_settings().prefect`` (NOT bare ``PrefectConfig()`` — only the
  former honours ``MAHAVISHNU_PREFECT__*`` env vars).
- Prefect demo uses ``prefect.flow_runs.wait_for_flow_run`` (the
  top-level function), not ``client.wait_for_flow_run`` (which doesn't
  exist on ``PrefectClient`` in 3.x — see
  ``mahavishnu/engines/prefect_adapter_impl.py`` for the fix).
"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from dataclasses import dataclass
import inspect
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from typing import TYPE_CHECKING, Any

import httpx2 as httpx
import typer

from mahavishnu.core.async_patterns import run_sync
from mahavishnu.core.errors import MahavishnuError

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Sequence


# Module-level Typer app. ``_main_cli.py`` wires it as ``mahavishnu demo ...``.
demo_app = typer.Typer(
    help=(
        "First-class demo commands for workflow engines and terminal adapters. "
        "Each subcommand runs an opinionated one-line scenario so operators "
        "can see the substrate in action without the 8-step ad-hoc flow "
        "from the 2026-10-09 demo."
    ),
    invoke_without_command=True,
)


# ============================================================================
# Shared: tmux demo (rebuilt from commit 55630b45)
# ============================================================================


# Default demo command — banner with PID + timestamp, then sleep so the pane
# stays alive for the capture/ACK step. Mirrors the 2026-10-09 manual flow.
DEFAULT_TMUX_DEMO_CMD = (
    'bash -c \'echo "[worker $$] alive at $(date +%T)"; '
    'echo "[worker $$] tmux session pane running claude_tui equivalent"; '
    "sleep 120'"
)
ACK_COMMAND = "echo '[ack] from mahavishnu demo tmux'"
DEFAULT_SOCKET_DIR = Path("~/.mahavishnu/tmux").expanduser()


def _check_tmux_preconditions(
    *,
    tmux_which: Callable[[str], str | None] | None = None,
    claude_which: Callable[[str], str | None] | None = None,
    socket_dir: Path | None = None,
    require_claude: bool = True,
) -> list[str]:
    """Return human-readable failures (empty list = pass).

    Probes (injectable for tests):

    - ``tmux`` binary on PATH.
    - ``claude`` binary on PATH (only when ``require_claude``).
    - Socket dir ``socket_dir`` (default ``~/.mahavishnu/tmux``) is writable.
    """
    tmux_which = tmux_which or shutil.which
    claude_which = claude_which or shutil.which
    socket_dir = socket_dir or DEFAULT_SOCKET_DIR
    failures: list[str] = []
    if not tmux_which("tmux"):
        failures.append("tmux binary not on PATH")
    if require_claude and not claude_which("claude"):
        failures.append(
            "claude binary not on PATH (required for default demo command; "
            "pass --cmd '<other>' to skip)"
        )
    try:
        socket_dir.mkdir(parents=True, exist_ok=True)
        probe = socket_dir / ".mahavishnu-demo-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        failures.append(f"socket dir not writable: {socket_dir} ({exc})")
    return failures


def _build_terminal_manager():
    from mahavishnu.core.app import MahavishnuApp
    from mahavishnu.terminal.manager import TerminalManager

    async def _build() -> TerminalManager:
        maha_app = MahavishnuApp()
        return await TerminalManager.create(maha_app.config, mcp_client=None)

    return run_sync(_build())


async def _best_effort_reap(adapter, session_ids: list[str]) -> None:
    """Best-effort cleanup — called from the exception path of the demo."""
    typer.echo(f"\n--- cleanup reap on failure ({len(session_ids)} pane(s)) ---")
    for sid in session_ids:
        try:
            await adapter.close_session(sid)
        # tmux cancel / session-not-found
        except (MahavishnuError, OSError, RuntimeError) as exc:
            typer.echo(f"  reap failed for {sid}: {exc}")


async def _reap(adapter, session_ids: list[str]) -> None:
    typer.echo(f"\n--- reaping {len(session_ids)} worker(s) ---")
    for sid in session_ids:
        await adapter.close_session(sid)
    typer.echo("Done.")


async def _run_tmux_demo(
    *,
    command: str,
    workers: int,
    keep: bool,
    terminal_manager,
    ack_command: str = ACK_COMMAND,
) -> None:
    """Spawn N panes, capture, send ACK, optionally reap.

    Restructured to avoid B012: ``return``-in-``finally``. The cleanup
    path lives in a dedicated ``_best_effort_reap`` coroutine.
    """
    adapter = terminal_manager.adapter
    session_ids = await adapter.launch_sessions(command, count=workers)
    typer.echo(f"Spawned {len(session_ids)} worker(s):")
    for sid in session_ids:
        typer.echo(f"  - {sid}")

    try:
        typer.echo("\n--- initial pane capture ---")
        for sid in session_ids:
            output = await adapter.capture_output(sid)
            typer.echo(f"[{sid}]\n{output}")
        typer.echo(f"\n--- sending ACK: {ack_command!r} ---")
        for sid in session_ids:
            await adapter.send_command(sid, ack_command)
        typer.echo("\n--- post-ACK pane capture ---")
        for sid in session_ids:
            output = await adapter.capture_output(sid)
            typer.echo(f"[{sid}]\n{output}")
    except Exception:  # CLI entry point — demo flow must reap orphan panes on any failure before re-raising
        await _best_effort_reap(adapter, session_ids)
        raise

    # Success path.
    if keep:
        typer.echo(
            f"\n--keep set: left {len(session_ids)} worker(s) running. "
            "Reap with `mahavishnu pool reap --all --yes`."
        )
        return
    await _reap(adapter, session_ids)


@demo_app.command("tmux")
def demo_tmux(
    workers: int = typer.Option(
        3, "--workers", "-n", min=1, max=50, help="Number of tmux workers to spawn."
    ),
    cmd: str | None = typer.Option(
        None, "--cmd", "-c", help="Command to run inside each pane."
    ),
    keep: bool = typer.Option(False, "--keep", help="Leave workers up after the demo."),
) -> None:
    """Spawn N tmux workers, capture panes, ACK, then reap (unless --keep).

    Reconstruction of the 55630b45 demo, switched to Pattern A (module-level
    Typer) per current CLI convention.
    """
    command = cmd if cmd is not None else DEFAULT_TMUX_DEMO_CMD
    require_claude = cmd is None
    failures = _check_tmux_preconditions(require_claude=require_claude)
    if failures:
        typer.echo("Precondition failure(s):", err=True)
        for failure in failures:
            typer.echo(f"  - {failure}", err=True)
        raise typer.Exit(code=1)
    terminal_manager = _build_terminal_manager()
    run_sync(
        _run_tmux_demo(
            command=command,
            workers=workers,
            keep=keep,
            terminal_manager=terminal_manager,
        )
    )


# ============================================================================
# prefect demo (full implementation)
# ============================================================================


# Default probe target for the Prefect server (where the REST API lives).
# ``api_url`` from settings is the base; the health endpoint is at /api/health.
PREFECT_HEALTH_PATH = "/api/health"
# Hard floor on the probe timeout. Default 5s; settings.adapters.prefect may
# have a different value, but the demo needs a snappy fallback.
DEFAULT_PRECONDITION_TIMEOUT = 5.0


def _check_prefect_preconditions(
    *,
    settings_getter: Callable[[], Any] | None = None,
    api_url_override: str | None = None,
    http_probe: Callable[..., Any] | None = None,
    post_probe: Callable[..., Any] | None = None,
    which: Callable[[str], str | None] | None = None,
    timeout: float = DEFAULT_PRECONDITION_TIMEOUT,
) -> list[str]:
    """Return human-readable failures (empty list = pass).

    Probes (each injectable for tests):

    - ``prefect`` binary on PATH (Python SDK callable).
    - ``PREFECT_API_URL`` reachable: ``GET ${url}/api/health`` → 200 ``true``.
    - ``settings.prefect.work_pool`` set (or default ``"default"``).
    """
    which = which or shutil.which
    http_probe = http_probe or httpx.get
    post_probe = post_probe or httpx.post
    settings_getter = settings_getter or _default_settings_getter

    failures: list[str] = []
    if not which("prefect"):
        failures.append(
            "prefect binary not on PATH (.venv/bin/prefect; run uv pip install -e .[prefect])"
        )

    try:
        settings = settings_getter()
    except Exception as exc:  # noqa: BLE001, RUF100  # cli_top_level: CLI entry point — settings load failure surfaces as a precondition failure, not a stack trace
        failures.append(f"could not load settings: {exc}")
        return failures

    prefect_cfg = settings.prefect
    api_url = (api_url_override or _effective_prefect_api_url()).rstrip("/")
    if not api_url.endswith("/api"):
        api_url = api_url + "/api"
    health_url = api_url + "/health"

    try:
        resp = http_probe(health_url, timeout=timeout)
        if resp.status_code != 200:
            failures.append(
                f"Prefect server returned HTTP {resp.status_code} at {health_url}"
            )
    except Exception as exc:  # noqa: BLE001, RUF100  # cli_top_level: CLI entry point — injected HTTP probe may raise any transport error; surfaces as a precondition failure
        failures.append(f"Prefect server unreachable at {health_url}: {exc}")

    work_pool = getattr(prefect_cfg, "work_pool", None)
    if not work_pool:
        failures.append(
            "prefect.work_pool is unset (set MAHAVISHNU_PREFECT__WORK_POOL)"
        )
        return failures

    # A work pool with no worker polling it accepts the deployment but
    # never picks the run up -- the flow run sits SCHEDULED until the
    # demo's timeout expires, with no hint about the missing worker.
    # The pool's own ``status`` is READY only while a worker is polling.
    failures.extend(_check_prefect_work_pool(post_probe, api_url, work_pool, timeout))
    return failures


def _check_prefect_work_pool(
    post_probe: Callable[..., Any],
    api_url: str,
    work_pool: str,
    timeout: float,
) -> list[str]:
    """Return failures when the Prefect work pool cannot accept the demo.

    Two distinct problems share one probe: the pool may not exist at
    all, or it may exist with no worker polling it. Prefect reports the
    latter as a pool status other than ``READY``.
    """
    try:
        resp = post_probe(
            f"{api_url}/work_pools/filter",
            json={"work_pool_names": [work_pool]},
            timeout=timeout,
        )
    except Exception as exc:  # noqa: BLE001, RUF100  # cli_top_level: CLI entry point — injected POST probe may raise any transport error; surfaces as a failure line
        return [
            f"Prefect work-pool lookup failed at {api_url}/work_pools/filter: {exc}"
        ]
    if resp.status_code >= 400:
        return [
            (
                f"Prefect work-pool lookup returned HTTP {resp.status_code} at "
                f"{api_url}/work_pools/filter"
            )
        ]
    try:
        pools = resp.json()
    except Exception:  # noqa: BLE001, RUF100  # cli_top_level: CLI entry point — a non-JSON body means the work-pool probe cannot answer; skip the check
        return []
    if not pools:
        return [
            (
                f"Prefect work pool {work_pool!r} does not exist on the server "
                f"(create it: prefect work-pool create --type process {work_pool})"
            )
        ]
    status = str(pools[0].get("status") or "").upper()
    if status and status != "READY":
        return [
            (
                f"Prefect work pool {work_pool!r} has no worker polling it "
                f"(status={status}; start one: prefect worker start --pool {work_pool})"
            )
        ]
    return []


def _default_settings_getter() -> Any:
    # Lazy import so the precondition helper does not trigger Oneiric loader
    # at module-import time (which would break CLI test isolation).
    from mahavishnu.core.config import get_settings

    return get_settings()


def _effective_prefect_api_url() -> str:
    """Return the Prefect API URL the demo will actually talk to.

    Prefect's own client resolves its server from ``PREFECT_API_URL``
    and, when that is unset, spins up an **ephemeral** server on a
    random port. The demo's precondition probe used
    ``settings.prefect.api_url`` instead, so the probe checked one
    server while the client used another -- the probe passed against
    the configured server on :4200 while the run went to an ephemeral
    instance with no worker to pick it up.

    One resolver for both sides keeps them in agreement. ``PREFECT_API_URL``
    wins when set (an explicit operator override), otherwise the
    configured ``settings.prefect.api_url`` is used.
    """
    env_url = os.environ.get("PREFECT_API_URL")
    if env_url:
        return _with_api_suffix(env_url.rstrip("/"))
    settings = _default_settings_getter()
    return _with_api_suffix(str(settings.prefect.api_url).rstrip("/"))


def _with_api_suffix(api_url: str) -> str:
    """Return ``api_url`` with Prefect's ``/api`` path suffix.

    Prefect's client expects the full API root (``.../api``), while
    ``settings.prefect.api_url`` is configured with the bare host
    (``http://localhost:4200``). Prefixing the suffix here keeps one
    resolver usable for both the health probe and the client.
    """
    if api_url.endswith("/api"):
        return api_url
    return f"{api_url}/api"


@contextmanager
def _pi_scratch_workspace(pool_name: str) -> Generator[Path]:
    """Demo-local alias for :func:`mahavishnu.pools.pi_pool.pi_scratch_workspace`.

    Shared with the sequence executor's ``pi`` stage so a PiPool agent never
    runs in the operator's checkout.
    """
    from mahavishnu.pools.pi_pool import pi_scratch_workspace

    with pi_scratch_workspace(pool_name) as workspace:
        yield workspace


def _default_demo_repos() -> list[str]:
    """Return the default repo list for a demo: the Mahavishnu checkout.

    This module lives at ``<repo>/mahavishnu/cli/demo_cli.py``, so the
    repo root is ``parents[2]``:

    ==============  =========================================
    ``parents[0]``  ``<repo>/mahavishnu/cli``
    ``parents[1]``  ``<repo>/mahavishnu``
    ``parents[2]``  ``<repo>``            <- the repo root
    ``parents[3]``  the *projects* root    <- one level too high
    ==============  =========================================

    Using ``parents[3]`` pointed every engine demo at the projects
    root instead of the repo. LlamaIndex surfaced it as
    ``MHV-009 No index found for repository: ~/Projects``
    while still reporting a top-level ``status: "completed"`` -- a
    false success that hid the real failure.
    """
    return [str(Path(__file__).resolve().parents[2])]


async def _execute_engine_demo_through_workflow(
    *,
    adapter_name: str,
    task: dict[str, Any],
    repos: Sequence[str],
    app: Any | None = None,
    adapter: Any | None = None,
    before_execute: Callable[[Any], Any] | None = None,
    keep: bool = False,
) -> dict[str, Any]:
    """Run one engine demo through the workflow lane (REQ-C11).

    The engine demos used to call ``adapter.execute(task, repos)`` directly,
    which skipped the workflow identity, the span tree and the persisted
    state record an operator gets from ``mahavishnu_trigger_workflow``.
    ``app.execute_workflow_parallel`` is the same lane: one workflow id, one
    span tree, one state record, one execution envelope. The lane fans out
    one adapter call per repo, exactly as it does for an operator run.

    ``adapter`` replaces the app's registered adapter for this run (the
    demos build their adapter with demo-specific settings — Pydantic AI
    model config, Hatchet embedded mode), and ``before_execute`` runs once
    the adapter is initialized (Hatchet registers its workflow there).
    """
    if app is None:
        from mahavishnu.core.app import MahavishnuApp

        app = MahavishnuApp()
    if adapter is not None:
        app.adapters[adapter_name] = adapter
    registered = app.adapters.get(adapter_name)
    if registered is None:
        from mahavishnu.core.errors import ValidationError

        raise ValidationError(
            message=f"Adapter not registered: {adapter_name}",
            details={
                "adapter": adapter_name,
                "registered": sorted(app.adapters),
            },
        )
    await registered.initialize()
    try:
        if before_execute is not None:
            outcome = before_execute(registered)
            if inspect.isawaitable(outcome):
                await outcome
        result = await app.execute_workflow_parallel(
            task=task,
            adapter_name=adapter_name,
            repos=list(repos),
        )
    finally:
        if not keep:
            await _best_effort_adapter_cleanup(registered)
    if not isinstance(result, dict):
        return {
            "status": "failed",
            "adapter": adapter_name,
            "workflow_id": None,
            "error": "workflow lane returned no result",
        }
    return result


async def _best_effort_adapter_cleanup(adapter: Any) -> None:
    """Release an adapter after a demo run; cleanup never fails the demo."""
    cleanup = getattr(adapter, "cleanup", None)
    if not callable(cleanup):
        cleanup = getattr(adapter, "shutdown", None)
    if not callable(cleanup):
        return
    try:
        await cleanup()
    # MCP / client teardown failures are logged, not raised
    except (MahavishnuError, OSError, RuntimeError) as exc:
        typer.echo(f"[warning] adapter cleanup failed: {exc}", err=True)


def _mint_demo_workflow_id() -> str:
    """Mint the pool-lane workflow id for a demo run.

    req: REQ-C11, REQ-C12

    Every demo produces a workflow id; the pool lane's id is minted in the
    orchestration layer (``wf_<hex>_pool_dispatch``), exactly as
    ``mahavishnu_pool_route_execute`` does.
    """
    from mahavishnu.core.workflow.pool_dispatch import mint_pool_workflow_id

    return mint_pool_workflow_id()


def _demo_terminal_state(status: object) -> str | None:
    """Map a demo's status onto the canonical terminal vocabulary."""
    if not isinstance(status, str) or not status.strip():
        return None
    from mahavishnu.core.status import canonical_terminal_state

    try:
        return canonical_terminal_state(status).value
    except ValueError:
        return None


def _record_demo_pool_workflow(
    workflow_id: str,
    result: dict[str, Any],
    *,
    task_class: str,
    prompt: str,
    started_mono: float,
) -> None:
    """Write the pool-lane workflow record for one demo run.

    The record lands at ``pool-dispatch/v1/{workflow_id}/`` — the namespace
    ``mahavishnu_pool_route_execute`` writes — so
    ``mahavishnu_get_workflow_status(workflow_id)`` resolves a demo run too.
    """
    from datetime import UTC, datetime

    from mahavishnu.core.workflow.pool_dispatch import (
        prompt_summary,
        record_pool_dispatch_result,
    )
    from mahavishnu.pools.manager import CallerKind

    record_pool_dispatch_result(
        workflow_id,
        result,
        summary=prompt_summary(
            prompt,
            task_class=task_class,
            caller_kind=CallerKind.CLI.value,
        ),
        repos=[],
        created_at=datetime.now(UTC).isoformat(),
        execution_time_seconds=time.monotonic() - started_mono,
    )


async def _run_prefect_demo(
    *,
    repos: Sequence[str],
    keep: bool,
    task_type: str = "code_sweep",
    app: Any | None = None,
) -> dict[str, object]:
    """Drive ``PrefectAdapter`` end-to-end through the workflow lane.

    The demo named after the adapter used Prefect's raw client
    (``get_client``, ``run_deployment``, ``flow.from_source(...).deploy()``)
    and never called ``PrefectAdapter.execute``. It now runs the operator's
    path — ``app.execute_workflow_parallel`` resolves the ``prefect``
    adapter from the app and calls its ``execute`` once per repo — so the
    run carries a workflow id, a span tree and a state record, and the
    adapter creates and waits on the flow run itself.
    """
    task = {
        "id": f"demo-prefect-{int(time.time())}",
        "type": task_type,
    }
    result = await _execute_engine_demo_through_workflow(
        adapter_name="prefect",
        task=task,
        repos=repos,
        app=app,
        keep=keep,
    )
    flow_run = _first_prefect_flow_run(result)
    return {
        **result,
        "flow_run_id": flow_run.get("flow_run_id"),
        "flow_run_url": flow_run.get("flow_run_url"),
    }


def _first_prefect_flow_run(result: dict[str, Any]) -> dict[str, Any]:
    """Return the first per-repo Prefect payload (``flow_run_id``/URL)."""
    results = result.get("results")
    if not isinstance(results, list):
        return {}
    for entry in results:
        if not isinstance(entry, dict):
            continue
        payload = entry.get("payload")
        if isinstance(payload, dict) and payload.get("flow_run_id"):
            return payload
        nested = entry.get("results")
        if isinstance(nested, list):
            for item in nested:
                if isinstance(item, dict) and item.get("flow_run_id"):
                    return item
    return {}


@demo_app.command("prefect")
def demo_prefect(
    repos: list[str] = typer.Option(
        [],
        "--repos",
        help="Repos the PrefectAdapter.execute call is scoped to. Defaults to the Mahavishnu repo itself.",
    ),
    task_type: str = typer.Option(
        "code_sweep",
        "--task-type",
        "-t",
        help="Task type recorded on the workflow and passed to the Prefect flow.",
    ),
    keep: bool = typer.Option(
        False, "--keep", help="Leave the PrefectAdapter initialized after the demo."
    ),
    timeout: int = typer.Option(
        120, "--timeout", help="Max seconds to wait for the workflow."
    ),
) -> None:
    """Run the Prefect engine end-to-end through ``PrefectAdapter.execute``.

    The run goes through the workflow lane (``app.execute_workflow_parallel``)
    so it produces a workflow id, a span tree and a state record, and the
    ``prefect`` adapter itself creates, waits on and reports the flow run.
    Resolves ``MAHAVISHNU_PREFECT__*`` env vars via the settings layer.
    """
    failures = _check_prefect_preconditions()
    if failures:
        typer.echo("Precondition failure(s):", err=True)
        for failure in failures:
            typer.echo(f"  - {failure}", err=True)
        typer.echo(
            "\nHint: start a Prefect server with "
            "`prefect server start --background --port 4200`, then re-run.",
            err=True,
        )
        raise typer.Exit(code=1)
    effective_repos = list(repos) or _default_demo_repos()
    typer.echo(
        f"Dispatching to work_pool: {_default_settings_getter().prefect.work_pool}"
    )
    typer.echo(f"Task type: {task_type}")
    typer.echo(f"Repos: {effective_repos}")

    async def _run_with_timeout() -> dict[str, object]:
        return await _run_prefect_demo(
            repos=effective_repos,
            keep=keep,
            task_type=task_type,
        )

    try:
        result = run_sync(asyncio.wait_for(_run_with_timeout(), timeout=timeout))
    except TimeoutError:
        typer.echo(f"Timed out after {timeout}s waiting for the flow run", err=True)
        raise typer.Exit(code=2) from None

    typer.echo("\nWorkflow result:")
    typer.echo(json.dumps(result, indent=2, default=str))
    if result.get("flow_run_url"):
        typer.echo(f"\nView: {result['flow_run_url']}")


# ============================================================================
# agno demo (full implementation — replaces 2026-10-15 stub)
# ============================================================================


DEFAULT_AGNO_PRECONDITION_TIMEOUT = 5.0


def _check_agno_preconditions(
    *,
    settings_getter: Callable[[], Any] | None = None,
    import_probe: Callable[[str], Any] | None = None,
    env_getter: Callable[[str], str | None] | None = None,
) -> list[str]:
    """Return human-readable failures (empty list = pass).

    Probes (each injectable for tests):

    - ``agno`` Python SDK importable.
    - For non-llama_server providers, the configured ``api_key_env`` is set
      in the environment (or ``None`` falls back to the provider default).
    - Settings are loadable (rejects malformed Oneiric config).
    """
    settings_getter = settings_getter or _default_settings_getter
    import_probe = import_probe or _default_import_probe
    env_getter = env_getter or os.getenv

    failures: list[str] = []
    if import_probe("agno") is None:
        failures.append(
            "agno SDK not installed (.venv/bin/python -c 'import agno' fails; "
            "run uv pip install -e .[agno] or 'uv sync --group agno')"
        )

    try:
        settings = settings_getter()
    except Exception as exc:  # noqa: BLE001, RUF100  # cli_top_level: CLI entry point — settings load failure surfaces as a precondition failure, not a stack trace
        failures.append(f"could not load settings: {exc}")
        return failures

    try:
        agno_llm = settings.agno.llm
    except AttributeError as exc:
        failures.append(f"settings.agno.llm not configured: {exc}")
        return failures

    # Provider-aware API-key check (llama_server runs locally with no key).
    from mahavishnu.core.config import LLMProvider

    provider_value = agno_llm.provider
    provider = (
        provider_value
        if isinstance(provider_value, LLMProvider)
        else LLMProvider(provider_value)
        if isinstance(provider_value, str)
        else None
    )
    provider_default_env = (
        {
            LLMProvider.ANTHROPIC: "ANTHROPIC_API_KEY",
            LLMProvider.OPENAI: "OPENAI_API_KEY",
            LLMProvider.MINIMAX: "MINIMAX_API_KEY",
            LLMProvider.LLAMA_SERVER: None,  # no API key required
        }.get(provider)
        if provider is not None
        else None
    )

    env_var = agno_llm.api_key_env or provider_default_env
    if env_var and not env_getter(env_var):
        failures.append(
            f"LLM API key not set. {env_var} is unset (or set "
            f"MAHAVISHNU_AGNO__LLM__API_KEY_ENV to a populated env var)"
        )

    return failures


def _default_import_probe(module_name: str) -> Any | None:
    """Lazy-import probe (injectable for tests)."""
    try:
        return __import__(module_name)
    except ImportError:
        return None


def _check_agno_target_precondition(repos: Sequence[str], target: str) -> list[str]:
    """Return failures when a ``focused_review`` target is missing.

    A bounded task that names a file the agent cannot read is worse than
    an unbounded one: the agent has nothing to read, falls back to
    exploring the repository, and the run times out exactly as it did
    before the task was scoped. So the target is verified *before* the
    agent starts, where the failure is cheap and legible.
    """
    failures: list[str] = []
    for repo in repos:
        candidate = Path(repo) / target
        if not candidate.is_file():
            failures.append(
                f"target file not found for repo {repo}: {candidate}. "
                "Pass --target with a path relative to the repo."
            )
    return failures


async def _run_agno_demo(
    *,
    repos: Sequence[str],
    task_type: str,
    params: dict[str, object] | None = None,
    keep: bool = False,
    app: Any | None = None,
) -> dict[str, object]:
    """Drive the Agno engine end-to-end through the workflow lane.

    ``app.execute_workflow_parallel`` resolves the ``agno`` adapter from the
    app and calls ``AgnoAdapter.execute`` once per repo, so a demo run carries
    a workflow id, a span tree and a state record like an operator run. Uses
    ``AgnoAdapter.execute`` rather than ``run_team`` so the single-task path
    is exercised; for multi-agent team orchestration use
    ``mahavishnu team {create,run}``.
    """
    task = {
        "id": f"demo-agno-{int(time.time())}",
        "type": task_type,
        "params": dict(params or {}),
    }
    return await _execute_engine_demo_through_workflow(
        adapter_name="agno",
        task=task,
        repos=repos,
        app=app,
        keep=keep,
    )


@demo_app.command("agno")
def demo_agno(
    repos: list[str] = typer.Option(
        [],
        "--repos",
        help="Repos to pass to AgnoAdapter.execute. Defaults to the Mahavishnu repo itself.",
    ),
    task_type: str = typer.Option(
        "focused_review",
        "--task-type",
        "-t",
        help="Agno task type. The default, focused_review, is bounded to a "
        "single named file so the agent converges inside the adapter's "
        "budget; code_sweep, quality_check and default brief the agent "
        "over the whole repository and can exhaust it.",
    ),
    target: str = typer.Option(
        "mahavishnu/cli/demo_cli.py",
        "--target",
        help="File to review, relative to each repo (focused_review only).",
    ),
    prompt: str | None = typer.Option(
        None,
        "--prompt",
        "-p",
        help="Optional focus hint passed through as task.params.focus.",
    ),
    keep: bool = typer.Option(
        False,
        "--keep",
        help="Leave the AgnoAdapter initialized after the demo (rarely useful; mainly for debugging).",
    ),
    timeout: int = typer.Option(
        420,
        "--timeout",
        help="Max seconds to wait for AgnoAdapter.execute. Must exceed the adapter's "
        "own budget (agno.default_timeout_seconds, 300s by default) so the demo "
        "surfaces the adapter's MHV-008 rather than a generic timeout.",
    ),
) -> None:
    """Run the Agno engine end-to-end through the workflow lane.

    ``app.execute_workflow_parallel`` resolves the ``agno`` adapter and calls
    ``AgnoAdapter.execute`` once per repo, so the run carries a workflow id,
    a span tree and a state record. The LLM provider and API key env var are
    read from ``settings.agno.llm.{provider,api_key_env}`` (see
    ``settings/mahavishnu.yaml`` under ``agno:``).
    """
    failures = _check_agno_preconditions()
    if failures:
        typer.echo("Precondition failure(s):", err=True)
        for failure in failures:
            typer.echo(f"  - {failure}", err=True)
        raise typer.Exit(code=1)

    settings = _default_settings_getter()
    effective_repos: list[str] = list(repos) or _default_demo_repos()
    if task_type == "focused_review":
        target_failures = _check_agno_target_precondition(effective_repos, target)
        if target_failures:
            typer.echo("Precondition failure(s):", err=True)
            for failure in target_failures:
                typer.echo(f"  - {failure}", err=True)
            raise typer.Exit(code=1)
    params: dict[str, object] = {}
    if prompt:
        params["focus"] = prompt
    if task_type == "focused_review":
        params["target"] = target

    typer.echo(f"LLM provider: {settings.agno.llm.provider.value}")
    typer.echo(f"LLM model:    {settings.agno.llm.model_id}")
    typer.echo(f"Task type:    {task_type}")
    typer.echo(f"Repos:        {effective_repos}")

    async def _run_with_timeout() -> dict[str, object]:
        return await _run_agno_demo(
            repos=effective_repos,
            task_type=task_type,
            params=params,
            keep=keep,
        )

    try:
        result = run_sync(asyncio.wait_for(_run_with_timeout(), timeout=timeout))
    except TimeoutError:
        typer.echo(
            f"Timed out after {timeout}s waiting for AgnoAdapter.execute", err=True
        )
        raise typer.Exit(code=2) from None

    typer.echo("\nAgno demo result:")
    typer.echo(json.dumps(result, indent=2, default=str))


# ============================================================================
# llamaindex demo (full implementation — replaces 2026-10-16 stub)
# ============================================================================


DEFAULT_LLAMAINDEX_PRECONDITION_TIMEOUT = 5.0


def _check_llamaindex_preconditions(
    *,
    settings_getter: Callable[[], Any] | None = None,
    import_probe: Callable[[str], Any] | None = None,
    http_probe: Callable[..., Any] | None = None,
    timeout: float = DEFAULT_LLAMAINDEX_PRECONDITION_TIMEOUT,
) -> list[str]:
    """Return human-readable failures (empty list = pass).

    Probes (each injectable for tests):

    - ``llama_index.core`` importable (the minimal public surface the
      adapter actually uses; the full extras live in the ``[llamaindex]``
      optional group).
    - ``llama_server_url`` is set and reachable (the embed/llm
      endpoint; this is the canonical local provider).
    - Settings are loadable (rejects malformed Oneiric config).
    """
    settings_getter = settings_getter or _default_settings_getter
    import_probe = import_probe or _default_import_probe
    http_probe = http_probe or httpx.get

    failures: list[str] = []
    if import_probe("llama_index.core") is None:
        failures.append(
            "llama-index not installed (.venv/bin/python -c 'import llama_index.core' "
            "fails; run uv pip install -e .[llamaindex])"
        )

    try:
        settings = settings_getter()
    except Exception as exc:  # noqa: BLE001, RUF100  # cli_top_level: CLI entry point — settings load failure surfaces as a precondition failure, not a stack trace
        failures.append(f"could not load settings: {exc}")
        return failures

    # The adapter's config exposes llama_server_url. Reject explicit
    # un-set; oneiric settings may not have it populated.
    llama_url = getattr(settings, "llama_server_url", None) or "http://localhost:8081"
    try:
        resp = http_probe(llama_url.rstrip("/") + "/v1/models", timeout=timeout)
        if resp.status_code != 200:
            failures.append(
                f"llama_server returned HTTP {resp.status_code} at "
                f"{llama_url}/v1/models (is the server running?)"
            )
    except Exception as exc:  # noqa: BLE001, RUF100  # cli_top_level: CLI entry point — injected HTTP probe may raise any transport error; surfaces as a precondition failure
        failures.append(
            f"llama_server unreachable at {llama_url}/v1/models: {exc}. "
            "Start the llama.cpp server with `--embedding` enabled."
        )

    return failures


async def _run_llamaindex_demo(
    *,
    repos: Sequence[str],
    task_type: str,
    query: str,
    keep: bool = False,
    app: Any | None = None,
) -> dict[str, object]:
    """Drive the LlamaIndex engine end-to-end through the workflow lane.

    ``app.execute_workflow_parallel`` resolves the ``llamaindex`` adapter from
    the app and calls ``LlamaIndexAdapter.execute`` once per repo — the same
    wire as the production path. ``query`` is the default task type;
    ``ingest_and_query`` exercises the full ingest-then-retrieve path. Each
    run produces a workflow id, a span tree and a state record.
    """
    task = {
        "id": f"demo-llamaindex-{int(time.time())}",
        "type": task_type,
        "params": {"query": query}
        if task_type in {"query", "ingest_and_query"}
        else {},
    }
    return await _execute_engine_demo_through_workflow(
        adapter_name="llamaindex",
        task=task,
        repos=repos,
        app=app,
        keep=keep,
    )


@demo_app.command("llamaindex")
def demo_llamaindex(
    repos: list[str] = typer.Option(
        [],
        "--repos",
        help="Repos to pass to LlamaIndexAdapter.execute. Defaults to the Mahavishnu repo itself.",
    ),
    task_type: str = typer.Option(
        "query",
        "--task-type",
        "-t",
        help="LlamaIndex task type (ingest, query, or ingest_and_query).",
    ),
    query: str = typer.Option(
        "summarize the project structure",
        "--query",
        "-q",
        help="Focus query passed to the retrieval step (used for 'query' and 'ingest_and_query').",
    ),
    keep: bool = typer.Option(
        False,
        "--keep",
        help="Leave the adapter initialized after the demo (mainly for debugging).",
    ),
    timeout: int = typer.Option(
        900,
        "--timeout",
        help="Max seconds to wait for LlamaIndexAdapter.execute. A `query` task "
        "embeds the query, retrieves, and then *synthesizes* an answer with the "
        "local llama_server -- on a CPU-only host that is minutes, not seconds.",
    ),
) -> None:
    """Run the LlamaIndex engine end-to-end through the workflow lane.

    ``app.execute_workflow_parallel`` resolves the ``llamaindex`` adapter and
    calls ``LlamaIndexAdapter.execute`` once per repo, so the run carries a
    workflow id, a span tree and a state record. The llama_server URL and the
    embed/llm model names are read from settings (the canonical local
    provider is llama.cpp's OpenAI-compat server).
    """
    if task_type not in {"ingest", "query", "ingest_and_query"}:
        typer.echo(
            f"Invalid --task-type {task_type!r}; must be ingest, query, or ingest_and_query",
            err=True,
        )
        raise typer.Exit(code=2)

    failures = _check_llamaindex_preconditions()
    if failures:
        typer.echo("Precondition failure(s):", err=True)
        for failure in failures:
            typer.echo(f"  - {failure}", err=True)
        raise typer.Exit(code=1)

    settings = _default_settings_getter()
    effective_repos: list[str] = list(repos) or _default_demo_repos()
    llama_url = getattr(settings, "llama_server_url", None) or "http://localhost:8081"
    typer.echo(f"llama_server URL: {llama_url}")
    typer.echo(f"Task type:        {task_type}")
    typer.echo(f"Query:            {query}")
    typer.echo(f"Repos:            {effective_repos}")

    async def _run_with_timeout() -> dict[str, object]:
        return await _run_llamaindex_demo(
            repos=effective_repos,
            task_type=task_type,
            query=query,
            keep=keep,
        )

    try:
        result = run_sync(asyncio.wait_for(_run_with_timeout(), timeout=timeout))
    except TimeoutError:
        typer.echo(
            f"Timed out after {timeout}s waiting for LlamaIndexAdapter.execute",
            err=True,
        )
        raise typer.Exit(code=2) from None

    typer.echo("\nLlamaIndex demo result:")
    typer.echo(json.dumps(result, indent=2, default=str))


# ============================================================================
# pydantic_ai demo (full implementation — replaces 2026-10-16 stub)
# ============================================================================


DEFAULT_PYDANTIC_AI_PRECONDITION_TIMEOUT = 5.0

# Provider → env-var mapping (mirrors `_check_agno_preconditions`).
# ``None`` means the provider is local and needs no API key.
_PYDANTIC_AI_PROVIDER_KEY_ENV: dict[str, str | None] = {
    "minimax": "MINIMAX_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
    "llama_server": None,
}


def _check_pydantic_ai_preconditions(
    *,
    settings_getter: Callable[[], Any] | None = None,
    import_probe: Callable[[str], Any] | None = None,
    env_getter: Callable[[str], str | None] | None = None,
    http_probe: Callable[..., Any] | None = None,
    timeout: float = DEFAULT_PYDANTIC_AI_PRECONDITION_TIMEOUT,
) -> list[str]:
    """Return human-readable failures (empty list = pass).

    Probes (each injectable for tests):

    - ``pydantic_ai`` importable (the minimal public surface the
      adapter actually uses; lives in the ``[ai]`` optional group).
    - ``settings.adapters.pydantic_ai_enabled`` is True (the
      feature flag the engine dispatch checks before constructing
      the adapter).
    - At least one provider is reachable — either the local
      ``llama_server`` (no key required) or one of the cloud
      providers (``MINIMAX_API_KEY`` / ``ANTHROPIC_API_KEY`` /
      ``OPENAI_API_KEY``). The adapter's own
      ``PydanticAISettings.primary_model`` defaults to None, so a
      demo without a key surfaces as a noisy "no model configured"
      failure rather than a clean run.
    - Settings are loadable (rejects malformed Oneiric config).
    """
    settings_getter = settings_getter or _default_settings_getter
    import_probe = import_probe or _default_import_probe
    env_getter = env_getter or os.getenv
    http_probe = http_probe or httpx.get

    failures: list[str] = []
    if import_probe("pydantic_ai") is None:
        failures.append(
            "pydantic-ai not installed (.venv/bin/python -c 'import pydantic_ai' "
            "fails; run 'uv sync --group ai')"
        )

    try:
        settings = settings_getter()
    except Exception as exc:  # noqa: BLE001, RUF100  # cli_top_level: CLI entry point — settings load failure surfaces as a precondition failure, not a stack trace
        failures.append(f"could not load settings: {exc}")
        return failures

    enabled = bool(
        getattr(getattr(settings, "adapters", None), "pydantic_ai_enabled", False)
    )
    if not enabled:
        failures.append(
            "settings.adapters.pydantic_ai_enabled is False "
            "(set MAHAVISHNU_ADAPTERS__PYDANTIC_AI_ENABLED=true)"
        )

    # At least one provider must be reachable. Local llama_server wins
    # if it's up; otherwise we need a cloud API key.
    llama_url = getattr(settings, "llama_server_url", None) or "http://localhost:8081"
    llama_reachable = False
    try:
        resp = http_probe(llama_url.rstrip("/") + "/v1/models", timeout=timeout)
        llama_reachable = resp.status_code == 200
    except Exception:  # noqa: BLE001, RUF100  # cli_top_level: CLI entry point — an erroring probe means llama_server is not reachable
        llama_reachable = False

    cloud_keys = {
        env_name
        for env_name in (
            "MINIMAX_API_KEY",
            "ANTHROPIC_API_KEY",
            "OPENAI_API_KEY",
        )
        if env_getter(env_name)
    }

    if not llama_reachable and not cloud_keys:
        # The mapping carries ``None`` for key-less local providers
        # (``llama_server``). The three cloud providers below always
        # map to a real env-var name, so dropping the ``None`` entries
        # keeps the rendered hint identical.
        provider_key_envs = sorted(
            env_name
            for env_name in (
                _PYDANTIC_AI_PROVIDER_KEY_ENV[p]
                for p in ("anthropic", "minimax", "openai")
            )
            if env_name is not None
        )
        failures.append(
            f"no LLM provider reachable. Start llama_server at {llama_url} "
            f"(with --embeddings) or set one of: "
            f"{', '.join(provider_key_envs)}"
        )

    return failures


async def _run_pydantic_ai_demo(
    *,
    repos: Sequence[str],
    prompt: str,
    keep: bool = False,
    app: Any | None = None,
) -> dict[str, object]:
    """Drive the Pydantic-AI engine end-to-end through the workflow lane.

    ``app.execute_workflow_parallel`` resolves ``app.adapters["pydantic_ai"]``
    and calls ``PydanticAIAdapter.execute`` once per repo with a single
    ``"agent"`` task carrying the user's prompt as ``task.prompt``. The demo's
    model-configured adapter replaces the app's default one for this run, so
    the run still carries its own ``ModelConfig``; the workflow lane supplies
    the workflow id, span tree and state record.

    The adapter's ``PydanticAISettings`` defaults to
    ``primary_model=None, fallback_models=[]``, which trips the
    ``MHV-001 No models configured`` guard at execute time — so the demo
    injects a ``ModelConfig`` based on the detected provider and sets the
    SDK env vars pydantic-ai reads on its own
    (``OPENAI_API_KEY``/``OPENAI_BASE_URL`` for ``llama_server``;
    ``ANTHROPIC_API_KEY``/``OPENAI_API_KEY``/``MINIMAX_API_KEY`` are the
    user's responsibility for cloud providers).
    """
    from mahavishnu.adapters.ai.pydantic_ai_adapter import (
        PydanticAIAdapter,
        PydanticAISettings,
    )

    model_config, env_overrides = _resolve_demo_pydantic_ai_model_config()
    # pydantic-ai's SDK reads these env vars directly, and its
    # ``Agent(model="openai:<name>")`` form ignores the ModelConfig's
    # own base_url and api_key -- the endpoint and credential come from
    # the environment. Every override here is *derived from the
    # provider the demo just selected*, so it must replace whatever was
    # ambient: an inherited ``OPENAI_BASE_URL`` (e.g. the Bifrost
    # gateway) paired with the selected provider's model id sends the
    # request to a foreign endpoint, which then answers "could not
    # auto resolve a provider for the request" or "virtual key is
    # required". The provider, its endpoint, and its credential have to
    # agree.
    for key, value in env_overrides.items():
        os.environ[key] = value

    task = {
        "id": f"demo-pydantic-ai-{int(time.time())}",
        "type": "agent",
        "prompt": prompt,
        # pydantic-ai 2.57.0's Agent constructor iterates over
        # ``system_prompt`` internally and fails on None. The adapter
        # passes ``task["system_prompt"]`` straight through without
        # defaulting, so the demo has to provide one. A future adapter
        # fix could default to "" when the task omits it.
        "system_prompt": "You are a helpful assistant. Be concise.",
    }

    adapter = PydanticAIAdapter(
        settings=PydanticAISettings(primary_model=model_config),
        # pydantic-ai's Agent requires a non-None output_type; ``str``
        # is the simplest shape and yields plain text the demo can
        # print. A future demo could parameterize a Pydantic model
        # here to show the structured-output story.
        #
        # The ``ty: ignore`` is a genuine false positive: the
        # adapter's ``OutputT`` TypeVar is bound to ``BaseModel``, but
        # the value is forwarded verbatim to pydantic-ai's
        # ``Agent(output_type=...)``, whose ``OutputSpec`` accepts
        # ``type[str]`` (verified against pydantic-ai 2.63.0). The
        # adapter's own bound is over-tight for this call site.
        output_type=str,  # ty: ignore[invalid-argument-type]
    )
    return await _execute_engine_demo_through_workflow(
        adapter_name="pydantic_ai",
        task=task,
        repos=repos,
        app=app,
        adapter=adapter,
        keep=keep,
    )


def _resolve_demo_pydantic_ai_model_config() -> tuple[Any, dict[str, str]]:
    """Return ``(ModelConfig, env_overrides)`` for the detected provider.

    Provider order is **cloud first, local last**:
    ``minimax → anthropic → openai → llama_server``. That matches the
    project's MiniMax-first posture (see ``AGENTS.md``) and the Agno
    adapter's provider chain, and it matters in practice: the local
    ``llama_server`` is a CPU-only 8B model on this host, so a
    paragraph of prose from it takes *minutes* -- long enough that the
    demo's own budget expires first. The cloud providers answer in
    seconds.

    ``llama_server`` stays last as the no-credential fallback: it needs
    no API key, so it is the only option when nothing is exported.

    Returns the env-var overrides the caller should set so pydantic-ai's
    SDK can find them (``OPENAI_API_KEY``/``OPENAI_BASE_URL`` for
    llama_server; cloud providers rely on whatever the user already
    exported).
    """
    from mahavishnu.adapters.ai.pydantic_ai_adapter import (
        ModelConfig,
        PydanticAIAdapterError,
    )

    if os.getenv("MINIMAX_API_KEY"):
        # minimax uses an OpenAI-compatible endpoint but pydantic-ai
        # doesn't have a first-class "minimax" provider, so route via
        # the OpenAI provider with a custom base_url.
        return (
            ModelConfig(
                provider="openai",
                model_name="MiniMax-M4",
                base_url="https://api.minimax.io/v1",
                api_key=os.getenv("MINIMAX_API_KEY"),
            ),
            {
                "OPENAI_BASE_URL": "https://api.minimax.io/v1",
                "OPENAI_API_KEY": os.getenv("MINIMAX_API_KEY", ""),
            },
        )
    if os.getenv("ANTHROPIC_API_KEY"):
        return (
            ModelConfig(
                provider="anthropic",
                model_name="claude-sonnet-4-5",
                api_key=os.getenv("ANTHROPIC_API_KEY"),
            ),
            {},
        )
    if os.getenv("OPENAI_API_KEY"):
        return (
            ModelConfig(
                provider="openai",
                model_name="gpt-4o-mini",
                base_url="https://api.openai.com/v1",
                api_key=os.getenv("OPENAI_API_KEY"),
            ),
            {
                "OPENAI_BASE_URL": "https://api.openai.com/v1",
                "OPENAI_API_KEY": os.getenv("OPENAI_API_KEY", ""),
            },
        )

    settings = _default_settings_getter()
    llama_url = getattr(settings, "llama_server_url", None) or "http://localhost:8081"
    try:
        resp = httpx.get(llama_url.rstrip("/") + "/v1/models", timeout=2.0)
        if resp.status_code == 200:
            data = resp.json()
            models = data.get("data") or []
            if models and isinstance(models, list):
                first = models[0]
                model_id = first.get("id") if isinstance(first, dict) else None
                if model_id:
                    return (
                        ModelConfig(
                            provider="llama_server",
                            model_name=model_id,
                            base_url=llama_url,
                        ),
                        # pydantic-ai's OpenAI provider reads these env
                        # vars directly; llama_server doesn't check the
                        # key but the SDK still requires it set.
                        {
                            "OPENAI_API_KEY": "no-auth",
                            "OPENAI_BASE_URL": llama_url.rstrip("/") + "/v1",
                        },
                    )
    # probe/JSON shape
    except httpx.HTTPError, httpx.InvalidURL, ValueError, AttributeError:
        pass

    raise PydanticAIAdapterError(
        "No LLM provider available — set MINIMAX/ANTHROPIC/OPENAI_API_KEY or start llama_server",
    )


@demo_app.command("pydantic_ai")
def demo_pydantic_ai(
    repos: list[str] = typer.Option(
        [],
        "--repos",
        help="Repos to pass to PydanticAIAdapter.execute. Defaults to the Mahavishnu repo itself.",
    ),
    prompt: str = typer.Option(
        "describe the project architecture in one paragraph",
        "--prompt",
        "-p",
        help="Prompt passed to the Pydantic-AI agent as task.prompt.",
    ),
    keep: bool = typer.Option(
        False,
        "--keep",
        help="Leave the adapter initialized after the demo (mainly for debugging).",
    ),
    timeout: int = typer.Option(
        600,
        "--timeout",
        help="Max seconds to wait for PydanticAIAdapter.execute. "
        "Local 8B Q4_K_M models on CPU need 2-5 min for first token.",
    ),
) -> None:
    """Run the Pydantic-AI engine end-to-end through the workflow lane.

    Builds ``PydanticAIAdapter`` with a ``PydanticAISettings`` whose
    ``primary_model`` is built by ``_resolve_demo_pydantic_ai_model_config``,
    registers it on the app, and runs ``app.execute_workflow_parallel`` (which
    calls ``PydanticAIAdapter.execute`` once per repo), so the run carries a
    workflow id, a span tree and a state record. The SDK env vars
    pydantic-ai reads on its own (``OPENAI_API_KEY``/``OPENAI_BASE_URL`` for
    the local server) are set by the runner before the adapter initializes.
    """
    failures = _check_pydantic_ai_preconditions()
    if failures:
        typer.echo("Precondition failure(s):", err=True)
        for failure in failures:
            typer.echo(f"  - {failure}", err=True)
        raise typer.Exit(code=1)

    effective_repos: list[str] = list(repos) or _default_demo_repos()
    # Resolve the model once for display (re-resolved inside the runner
    # to build the actual ModelConfig). Cheap, single HTTP probe.
    model_config_preview, _ = _resolve_demo_pydantic_ai_model_config()
    typer.echo(f"Model:    {model_config_preview.safe_string()}")
    typer.echo(f"Prompt:   {prompt}")
    typer.echo(f"Repos:    {effective_repos}")

    async def _run_with_timeout() -> dict[str, object]:
        return await _run_pydantic_ai_demo(
            repos=effective_repos,
            prompt=prompt,
            keep=keep,
        )

    try:
        result = run_sync(asyncio.wait_for(_run_with_timeout(), timeout=timeout))
    except TimeoutError:
        typer.echo(
            f"Timed out after {timeout}s waiting for PydanticAIAdapter.execute",
            err=True,
        )
        raise typer.Exit(code=2) from None

    typer.echo("\nPydantic-AI demo result:")
    typer.echo(json.dumps(result, indent=2, default=str))


# ============================================================================
# crow terminal adapter demo (full implementation — replaces 2026-10-16 stub)
# ============================================================================


DEFAULT_CROW_DEMO_CMD = "echo '[ack] from mahavishnu demo crow' && pwd"
DEFAULT_CROW_ACK_CMD = "echo '[ack-2] crow-mcp PTY is alive'"
DEFAULT_CROW_PRECONDITION_TIMEOUT = 3.0


def _parse_sse_or_json(body: str) -> dict[str, object]:
    """Parse an MCP streamable-HTTP response into a JSON-RPC envelope.

    The streamable-HTTP transport returns SSE-formatted bodies
    (per the MCP 2025-03-26 spec)::

        event: message
        data: {"jsonrpc":"2.0","id":1,"result":{...}}

    Some servers may also respond with plain JSON. Accept either
    shape and return the first JSON ``data:`` payload found, or
    ``{}`` for an empty body (e.g. the 202 Accepted response from
    ``notifications/initialized``).
    """
    body = body.strip()
    if not body:
        return {}
    # Plain JSON shortcut (some MCP servers return it).
    if body.startswith("{"):
        import json as _json

        result = _json.loads(body)
        return result if isinstance(result, dict) else {"_": result}
    # SSE: events are separated by a blank line; collect ``data:``
    # lines from the first event with a JSON payload.
    import json as _json

    for event in body.split("\n\n"):
        data_lines: list[str] = []
        for line in event.splitlines():
            if line.startswith("data: "):
                data_lines.append(line[len("data: ") :])
            elif line.startswith("data:"):
                data_lines.append(line[len("data:") :])
        if not data_lines:
            continue
        payload = "\n".join(data_lines).strip()
        if not payload:
            continue
        try:
            parsed = _json.loads(payload)
        except ValueError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return {}


class _CrowMCPClient:
    """Minimal MCP client for crow-mcp's streamable-http transport.

    Implements the only method ``CrowTerminalAdapter`` calls:
    ``async call_tool(name, params)``. Returns the raw MCP
    ``CallToolResult`` envelope (a dict shaped like
    ``{"content": [{"type": "text", "text": "..."}], "isError": false}``)
    so the adapter's ``_extract_output`` helper sees exactly what the
    MCP SDK's ``CallToolResult`` would look like — no per-tool
    reshaping needed.

    The MCP streamable-HTTP transport requires an ``initialize``
    handshake first that establishes a ``Mcp-Session-Id`` header
    used on every subsequent request. Without it, crow-mcp returns
    ``-32600 Missing session ID`` (verified 2026-10-16). The
    handshake is two POSTs:

    1. ``initialize`` → server returns ``Mcp-Session-Id`` response
       header (and a 200 body with ``serverInfo``/``capabilities``).
    2. ``notifications/initialized`` → server returns 202 Accepted
       with empty body; we just need to wait for the status.

    A full MCP client (session lifecycle, notifications, capability
    negotiation, SSE streaming) is overkill for a demo that just
    runs one shell command per call.
    """

    def __init__(self, base_url: str, timeout: float = 10.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._request_id = 0
        self._session_id: str | None = None
        self._initialized = False

    async def _ensure_initialized(self) -> None:
        """Drive the MCP ``initialize`` handshake on first call."""
        if self._initialized:
            return
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            # 1. initialize request — server returns Mcp-Session-Id header.
            self._request_id += 1
            init_payload = {
                "jsonrpc": "2.0",
                "id": self._request_id,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "mahavishnu-demo", "version": "0.36.0"},
                },
            }
            init_resp = await client.post(
                self._base_url,
                json=init_payload,
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json, text/event-stream",
                },
            )
            if init_resp.status_code != 200:
                raise RuntimeError(
                    f"crow-mcp initialize HTTP {init_resp.status_code}: {init_resp.text[:200]}"
                )
            # Header name is server-defined; case-insensitive lookup covers both.
            session_id = init_resp.headers.get(
                "Mcp-Session-Id"
            ) or init_resp.headers.get("mcp-session-id")
            if not session_id:
                raise RuntimeError(
                    "crow-mcp did not return Mcp-Session-Id on initialize "
                    f"(headers: {dict(init_resp.headers)})"
                )
            self._session_id = session_id

            # 2. notifications/initialized — JSON-RPC notification (no id,
            # no response expected). Server returns 202 Accepted.
            self._request_id += 1
            notif_payload: dict[str, object] = {
                "jsonrpc": "2.0",
                "method": "notifications/initialized",
            }
            notif_resp = await client.post(
                self._base_url,
                json=notif_payload,
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json, text/event-stream",
                    "Mcp-Session-Id": self._session_id,
                },
            )
            if notif_resp.status_code not in (200, 202):
                raise RuntimeError(
                    f"crow-mcp notifications/initialized HTTP "
                    f"{notif_resp.status_code}: {notif_resp.text[:200]}"
                )
        self._initialized = True

    async def call_tool(
        self, name: str, params: dict[str, object]
    ) -> dict[str, object]:
        await self._ensure_initialized()
        self._request_id += 1
        payload = {
            "jsonrpc": "2.0",
            "id": self._request_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": params},
        }
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Mcp-Session-Id": self._session_id or "",
        }
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(self._base_url, json=payload, headers=headers)
        # crow-mcp returns 200 for both success and tool errors; the
        # JSON-RPC ``error`` field carries the failure detail.
        if resp.status_code != 200:
            raise RuntimeError(f"crow-mcp HTTP {resp.status_code}: {resp.text[:200]}")
        body = _parse_sse_or_json(resp.text)
        if "error" in body:
            err = body["error"]
            if isinstance(err, dict):
                raise RuntimeError(
                    f"crow-mcp JSON-RPC error {err.get('code')}: {err.get('message')}"
                )
            raise RuntimeError(f"crow-mcp JSON-RPC error {err}")
        # Return the raw ``result`` envelope (the MCP ``CallToolResult``
        # shape). The adapter's ``_extract_output`` reads ``content[0].text``
        # from this directly — no client-side reshaping needed.
        result = body.get("result")
        return result if isinstance(result, dict) else {}


def _check_crow_preconditions(
    *,
    settings_getter: Callable[[], Any] | None = None,
    http_probe: Callable[..., Any] | None = None,
    timeout: float = DEFAULT_CROW_PRECONDITION_TIMEOUT,
) -> list[str]:
    """Return human-readable failures (empty list = pass).

    Probes (each injectable for tests):

    - ``settings.terminal.crow_enabled`` is True (the feature flag
      the manager dispatches on).
    - ``http://{crow_http_host}:{crow_http_port}/mcp`` is reachable.
      A 200/400/405/415 to a POST is acceptable — the path exists
      and the server is up; an MCP ``initialize`` handshake isn't
      required for reachability.
    - Settings are loadable.
    """
    settings_getter = settings_getter or _default_settings_getter
    http_probe = http_probe or httpx.post

    failures: list[str] = []
    try:
        settings = settings_getter()
    except Exception as exc:  # noqa: BLE001, RUF100  # cli_top_level: CLI entry point — settings load failure surfaces as a precondition failure, not a stack trace
        failures.append(f"could not load settings: {exc}")
        return failures

    try:
        terminal = settings.terminal
    except AttributeError as exc:
        failures.append(f"settings.terminal not configured: {exc}")
        return failures

    if not bool(getattr(terminal, "crow_enabled", False)):
        failures.append(
            "settings.terminal.crow_enabled is False (set MAHAVISHNU_TERMINAL__CROW_ENABLED=true)"
        )

    host = getattr(terminal, "crow_http_host", "localhost")
    port = int(getattr(terminal, "crow_http_port", 8693))
    use_tls = bool(getattr(terminal, "crow_use_tls", False))
    scheme = "https" if use_tls else "http"
    url = f"{scheme}://{host}:{port}/mcp"
    # POST to /mcp with the wrong content-type; any non-5xx confirms
    # the path exists. 400/415 are expected; 200/404/405 also fine.
    try:
        resp = http_probe(url, content=b"probe", timeout=timeout)
        if resp.status_code >= 500:
            failures.append(
                f"crow-mcp returned HTTP {resp.status_code} at {url} "
                "(is the server running? start with: "
                "`crow-mcp --transport streamable-http --host 127.0.0.1 "
                "--port 8693 &`)"
            )
    except Exception as exc:  # noqa: BLE001, RUF100  # cli_top_level: CLI entry point — injected HTTP probe may raise any transport error; surfaces as a precondition failure
        failures.append(
            f"crow-mcp unreachable at {url}: {exc}. "
            "Start it with: `crow-mcp --transport streamable-http "
            "--host 127.0.0.1 --port 8693 &`"
        )

    return failures


async def _run_crow_demo(
    *,
    command: str,
    ack_command: str,
    keep: bool = False,
) -> dict[str, object]:
    """Drive the crow terminal adapter end-to-end against a live crow-mcp.

    Constructs a ``CrowTerminalAdapter`` directly with a minimal
    ``_CrowMCPClient`` (httpx-based JSON-RPC wrapper), launches one
    session running *command*, captures initial output, sends an ACK
    command, captures the post-ACK output, and (unless ``--keep``)
    closes the session. On the exception path the session is best-
    effort closed, mirroring the ``_run_tmux_demo`` reap-on-error
    pattern at ``_run_tmux_demo:174-178``.
    """
    from mahavishnu.terminal.adapters.crow import CrowTerminalAdapter

    settings = _default_settings_getter()
    host = getattr(settings.terminal, "crow_http_host", "localhost")
    port = int(getattr(settings.terminal, "crow_http_port", 8693))
    use_tls = bool(getattr(settings.terminal, "crow_use_tls", False))
    scheme = "https" if use_tls else "http"
    url = f"{scheme}://{host}:{port}/mcp"
    timeout = float(getattr(settings.terminal, "crow_timeout_seconds", 10))

    mcp_client = _CrowMCPClient(base_url=url, timeout=timeout)
    adapter = CrowTerminalAdapter(mcp_client=mcp_client)

    session_id = await adapter.launch_session(command=command)
    session_ids = [session_id]
    try:
        typer.echo(f"\n[session {session_id}] launched with: {command!r}")
        initial = await adapter.capture_output(session_id)
        typer.echo(f"\n--- initial output ---\n{initial}")
        typer.echo(f"\n--- sending ACK: {ack_command!r} ---")
        await adapter.send_command(session_id, ack_command)
        post_ack = await adapter.capture_output(session_id)
        typer.echo(f"\n--- post-ACK output ---\n{post_ack}")
    except Exception:  # close the session on failure, then re-raise
        await _best_effort_crow_close(adapter, session_ids)
        raise

    if keep:
        typer.echo(
            f"\n--keep set: left session {session_id} running. "
            "Close manually or re-run without --keep."
        )
        return {
            "adapter": "crow",
            "endpoint": url,
            "session_id": session_id,
            "command": command,
            "ack_command": ack_command,
            "initial_output": initial,
            "post_ack_output": post_ack,
            "kept": True,
        }

    await adapter.close_session(session_id)
    return {
        "adapter": "crow",
        "endpoint": url,
        "session_id": session_id,
        "command": command,
        "ack_command": ack_command,
        "initial_output": initial,
        "post_ack_output": post_ack,
        "kept": False,
    }


async def _best_effort_crow_close(adapter: Any, session_ids: list[str]) -> None:
    """Best-effort session close — called from the exception path."""
    for sid in session_ids:
        try:
            await adapter.close_session(sid)
        # crow close_session raises SessionNotFoundError
        except MahavishnuError as exc:
            typer.echo(f"[warning] crow close_session({sid}) failed: {exc}", err=True)


@demo_app.command("crow")
def demo_crow(
    cmd: str | None = typer.Option(
        None,
        "--cmd",
        "-c",
        help="Command to run inside the crow-mcp PTY session.",
    ),
    keep: bool = typer.Option(
        False, "--keep", help="Leave the crow-mcp session open after the demo."
    ),
    timeout: int = typer.Option(
        60,
        "--timeout",
        help="Max seconds for the whole crow demo (preconditions + run).",
    ),
) -> None:
    """Run the crow terminal adapter end-to-end against a live crow-mcp.

    Probes ``settings.terminal.crow_*`` for host/port, launches one
    session running ``--cmd`` (default ``echo + pwd``), captures
    output, sends an ACK, captures again, then closes the session
    (unless ``--keep``). Start crow-mcp first:

        crow-mcp --transport streamable-http --host 127.0.0.1 --port 8693 &

    Settings required: ``terminal.crow_enabled=true`` and
    ``terminal.crow_http_port=8693`` (the default).
    """
    failures = _check_crow_preconditions()
    if failures:
        typer.echo("Precondition failure(s):", err=True)
        for failure in failures:
            typer.echo(f"  - {failure}", err=True)
        raise typer.Exit(code=1)

    settings = _default_settings_getter()
    host = getattr(settings.terminal, "crow_http_host", "localhost")
    port = int(getattr(settings.terminal, "crow_http_port", 8693))
    use_tls = bool(getattr(settings.terminal, "crow_use_tls", False))
    scheme = "https" if use_tls else "http"
    url = f"{scheme}://{host}:{port}/mcp"
    typer.echo(f"crow-mcp endpoint: {url}")

    command = cmd if cmd is not None else DEFAULT_CROW_DEMO_CMD

    async def _run_with_timeout() -> dict[str, object]:
        return await _run_crow_demo(
            command=command,
            ack_command=DEFAULT_CROW_ACK_CMD,
            keep=keep,
        )

    try:
        result = run_sync(asyncio.wait_for(_run_with_timeout(), timeout=timeout))
    except TimeoutError:
        typer.echo(f"Timed out after {timeout}s running the crow demo", err=True)
        raise typer.Exit(code=2) from None

    typer.echo("\nCrow demo result:")
    typer.echo(json.dumps(result, indent=2, default=str))


# ============================================================================
# hatchet demo (full implementation — replaces 2026-10-17 stub)
# ============================================================================


DEFAULT_HATCHET_PRECONDITION_TIMEOUT = 3.0


def _check_hatchet_server_reachable(server_url: str, timeout: float) -> list[str]:
    """Return a failure when the Hatchet server is not listening.

    The Hatchet SDK connects lazily, so an unreachable server does not
    fail until the workflow is dispatched -- the demo then reports a
    connection error that reads like a defect in the adapter rather
    than a missing substrate. A TCP reachability probe turns that into
    an actionable precondition.

    ``server_url`` is ``host:port`` (e.g. ``localhost:7077``), which is
    what ``HatchetConfig.server_url`` carries.
    """
    host, _, port_text = server_url.rpartition(":")
    if not host or not port_text.isdigit():
        # An unusual URL shape (a full URL, or a unix socket) is not
        # something this probe can interpret -- leave it to the SDK.
        return []
    try:
        with socket.create_connection((host, int(port_text)), timeout=timeout):
            return []
    except OSError as exc:
        return [
            (
                f"Hatchet server is not reachable at {server_url} ({exc}). "
                "Start one with `hatchet server start`."
            )
        ]


def _resolve_hatchet_mode(hatchet_cfg: Any, *, timeout: float) -> tuple[str, str]:
    """Return ``(mode, detail)`` for how the demo should reach Hatchet.

    ``server``   -- the configured server answered; talk to it.
    ``embedded`` -- run the SDK's embedded engine in-process. It needs
                   neither Docker nor an API token, and it issues its own
                   address and token at startup, so it is the only path
                   that works on a host with no Hatchet server.

    The fallback matters because the configured server is usually a local
    engine (``localhost:7077``) that needs Docker to run, and a host
    without a Docker daemon cannot start one. Falling back keeps the
    demo honest -- it still drives the real adapter against a real
    Hatchet engine -- instead of reporting a missing substrate.
    """
    if getattr(hatchet_cfg, "use_embedded", False):
        return "embedded", "settings.hatchet.use_embedded is set"

    server_url = str(getattr(hatchet_cfg, "server_url", "") or "")
    if not server_url:
        return "embedded", "no Hatchet server is configured"

    if _check_hatchet_server_reachable(server_url, timeout):
        # The probe returns *failures*, so a non-empty list means the
        # configured server did not answer.
        return "embedded", (
            f"the configured server {server_url} is unreachable — using the "
            "SDK's embedded engine, which needs neither Docker nor an API token"
        )

    return "server", server_url


def _check_hatchet_preconditions(
    *,
    settings_getter: Callable[[], Any] | None = None,
    import_probe: Callable[[str], Any | None] | None = None,
    env_getter: Callable[[str], str | None] | None = None,
    timeout: float = DEFAULT_HATCHET_PRECONDITION_TIMEOUT,
) -> list[str]:
    """Return human-readable failures (empty list = pass).

    Probes (each injectable for tests):

    - ``hatchet_sdk`` importable (lives in the optional ``[hatchet]``
      group at pyproject.toml:203; pulled in transitively via the
      ``dev`` group).
    - ``settings.adapters.hatchet_enabled`` is True (the master
      switch at ``settings/mahavishnu.yaml:31``).
    - ``settings.hatchet`` exposed (top-level ``HatchetConfig`` field
      at ``core/config.py:3279``).
    - ``settings.hatchet.server_url`` is non-empty.
    - ``HATCHET_CLIENT_TOKEN`` env var set (the SDK raises
      ``RuntimeError`` at ``initialize()`` without it).
    - Settings are loadable (rejects malformed Oneiric config).
    """
    settings_getter = settings_getter or _default_settings_getter
    import_probe = import_probe or _default_import_probe
    env_getter = env_getter or os.getenv

    failures: list[str] = []
    if import_probe("hatchet_sdk") is None:
        failures.append(
            "hatchet-sdk not installed (.venv/bin/python -c 'import hatchet_sdk' "
            "fails; run 'uv sync --group hatchet' — pulled in transitively via dev)"
        )

    try:
        settings = settings_getter()
    except Exception as exc:  # noqa: BLE001, RUF100  # cli_top_level: CLI entry point — settings load failure surfaces as a precondition failure, not a stack trace
        failures.append(f"could not load settings: {exc}")
        return failures

    enabled = bool(
        getattr(getattr(settings, "adapters", None), "hatchet_enabled", False)
    )
    if not enabled:
        failures.append(
            "settings.adapters.hatchet_enabled is False "
            "(set MAHAVISHNU_ADAPTERS__HATCHET_ENABLED=true)"
        )

    try:
        hatchet_cfg = settings.hatchet
    except AttributeError as exc:
        failures.append(f"settings.hatchet not configured: {exc}")
        return failures

    mode, _detail = _resolve_hatchet_mode(hatchet_cfg, timeout=timeout)

    if mode == "server":
        # A reachable server still needs a client token: the SDK raises
        # RuntimeError at initialize() without one.
        if not env_getter("HATCHET_CLIENT_TOKEN"):
            failures.append(
                "HATCHET_CLIENT_TOKEN env var unset — the Hatchet SDK raises "
                "RuntimeError at initialize() without it"
            )

    return failures


async def _run_hatchet_demo(
    *,
    repos: Sequence[str],
    prompt: str,
    workflow_name: str,
    keep: bool = False,
    mode: str = "server",
    app: Any | None = None,
) -> dict[str, object]:
    """Drive the Hatchet engine end-to-end through the workflow lane.

    ``app.execute_workflow_parallel`` resolves the ``hatchet`` adapter from
    the app and calls ``HatchetAdapterImpl.execute`` once per repo, so a demo
    run carries a workflow id, a span tree and a state record like an
    operator run. The demo's configured adapter (server, or the SDK's
    embedded engine) replaces the app's default one for this run; the adapter
    initializes itself inside the lane.

    In ``embedded`` mode the demo registers the workflow it is about to
    dispatch before the lane calls the adapter: a dispatch against a workflow
    the engine does not know comes back as a 500 from the Hatchet API, which
    reads like a server fault rather than a missing definition.
    """
    from mahavishnu.engines.hatchet_adapter_impl import HatchetAdapterImpl

    settings = _default_settings_getter()
    task = {
        "id": f"demo-hatchet-{int(time.time())}",
        "prompt": prompt,
        "workflow_name": workflow_name,
    }

    hatchet_cfg = settings.hatchet
    if mode == "embedded":
        hatchet_cfg = hatchet_cfg.model_copy(update={"use_embedded": True})

    adapter = HatchetAdapterImpl(config=hatchet_cfg)

    async def _register_embedded_workflow(initialized: Any) -> None:
        if mode == "embedded":
            await _ensure_hatchet_workflow(initialized, workflow_name)

    return await _execute_engine_demo_through_workflow(
        adapter_name="hatchet",
        task=task,
        repos=repos,
        app=app,
        adapter=adapter,
        before_execute=_register_embedded_workflow,
        keep=keep,
    )


async def _ensure_hatchet_workflow(adapter: Any, workflow_name: str) -> bool:
    """Register ``workflow_name`` with the engine if it is not there yet.

    Returns True when the workflow was registered, False when it already
    existed. Registration is an upsert, so repeating it is harmless.
    """
    client = adapter.client
    if client is None:
        return False

    listed = await client.workflows.aio_list()
    for workflow in getattr(listed, "rows", None) or []:
        if getattr(workflow, "name", None) == workflow_name:
            return False

    definition = client.workflow(
        name=workflow_name,
        description=f"Registered by `mahavishnu demo hatchet` ({workflow_name}).",
    )

    @definition.task()
    async def _step(input: Any, ctx: Any) -> None:
        # The demo proves the *dispatch* path; a worker is not needed for
        # the trigger to succeed.
        return None

    # The admin client (workflow registration) is not reachable from the
    # ``Hatchet`` facade -- it hangs off the lower-level ``Client``.
    from hatchet_sdk.client import Client

    await Client(config=client.config).admin.aio_put_workflow(definition.to_proto())
    return True


@demo_app.command("hatchet")
def demo_hatchet(
    repos: list[str] = typer.Option(
        [],
        "--repos",
        help="Repos to pass to HatchetAdapterImpl.execute. Defaults to the Mahavishnu repo itself.",
    ),
    prompt: str = typer.Option(
        "describe the project architecture in one paragraph",
        "--prompt",
        "-p",
        help="Prompt passed as the workflow input (Hatchet workflow 'input.prompt').",
    ),
    workflow_name: str = typer.Option(
        "agent-loop",
        "--workflow-name",
        "-w",
        help="Hatchet workflow to dispatch (default 'agent-loop').",
    ),
    keep: bool = typer.Option(
        False,
        "--keep",
        help="Leave the HatchetAdapter initialized after the demo (mainly for debugging).",
    ),
    timeout: int = typer.Option(
        300,
        "--timeout",
        help="Max seconds to wait for HatchetAdapterImpl.execute. The embedded "
        "engine needs headroom on its first run: it downloads the sidecar "
        "binary and initializes a bundled Postgres.",
    ),
) -> None:
    """Run the Hatchet engine end-to-end through the workflow lane.

    Builds ``HatchetAdapterImpl`` for the resolved mode (server, or the SDK's
    embedded engine), registers it on the app, and runs
    ``app.execute_workflow_parallel`` (which initializes the adapter and calls
    ``HatchetAdapterImpl.execute`` once per repo), so the run carries a
    workflow id, a span tree and a state record. The server URL, namespace,
    and per-task timeout come from ``settings.hatchet``; the master switch is
    ``adapters.hatchet_enabled``. Hatchet is the alternative durable-flow
    engine surfaced via the ``engine:durable-flow-alternative`` capability in
    ``HatchetAdapterImpl.provides``.
    """
    failures = _check_hatchet_preconditions()
    if failures:
        typer.echo("Precondition failure(s):", err=True)
        for failure in failures:
            typer.echo(f"  - {failure}", err=True)
        raise typer.Exit(code=1)

    settings = _default_settings_getter()
    effective_repos: list[str] = list(repos) or _default_demo_repos()
    mode, mode_detail = _resolve_hatchet_mode(
        settings.hatchet, timeout=DEFAULT_HATCHET_PRECONDITION_TIMEOUT
    )
    typer.echo(f"Hatchet mode:   {mode} ({mode_detail})")
    typer.echo(f"Hatchet server: {settings.hatchet.server_url or '(embedded engine)'}")
    typer.echo(f"Namespace:     {settings.hatchet.namespace}")
    typer.echo(f"Workflow:      {workflow_name}")
    typer.echo(f"Prompt:        {prompt}")
    typer.echo(f"Repos:         {effective_repos}")

    async def _run_with_timeout() -> dict[str, object]:
        return await _run_hatchet_demo(
            repos=effective_repos,
            prompt=prompt,
            workflow_name=workflow_name,
            keep=keep,
            mode=mode,
        )

    try:
        result = run_sync(asyncio.wait_for(_run_with_timeout(), timeout=timeout))
    except TimeoutError:
        typer.echo(
            f"Timed out after {timeout}s waiting for HatchetAdapterImpl.execute",
            err=True,
        )
        raise typer.Exit(code=2) from None

    typer.echo("\nHatchet demo result:")
    typer.echo(json.dumps(result, indent=2, default=str))


# ============================================================================
# Terminal worker demos — terminal-pax (forward) and terminal-claude
# (transitional alias until the terminal-claude worker row leaves the registry)
# ============================================================================

#: The prompt the terminal-worker demos dispatch. One-shot CLI, so the prompt
#: rides the launch rather than a TUI.
DEFAULT_TERMINAL_DEMO_PROMPT = "Reply with exactly: DISPATCH-OK"

#: The answer token asserted through the worker's result contract.
TERMINAL_DEMO_EXPECTED_ANSWER = "DISPATCH-OK"

#: Worker type -> the CLI binary the worker row requires.
_TERMINAL_WORKER_BINARIES: dict[str, str] = {
    "terminal-pax": "pydantic-ai-pax",
    "terminal-claude": "claude",
}

#: Failure text that means the harness cannot answer (unauthenticated, or
#: usage/rate limited) — a clean skip, not a demo defect.
_TERMINAL_SKIP_PATTERNS: tuple[str, ...] = (
    "usage limit",
    "usage_limit",
    "rate limit",
    "rate_limit",
    "quota",
    "unauthorized",
    "unauthenticated",
    "not authenticated",
    "authentication",
    "api key",
    "login required",
)


def _check_terminal_worker_preconditions(
    *,
    worker_type: str,
    which: Callable[[str], str | None] | None = None,
    env_getter: Callable[[str], str | None] | None = None,
) -> list[str]:
    """Return precondition failures for a terminal-worker demo (empty = pass).

    Probes (injectable for tests):

    - ``worker_type`` is a supported terminal worker row;
    - ``tmux`` on PATH (the pool's terminal manager);
    - the worker's CLI binary on PATH (``pydantic-ai-pax`` / ``claude``);
    - for ``terminal-pax``: the worker's Pax profile is provisioned (the
      ``MAHAVISHNU_PAX_HOME`` / ``MAHAVISHNU_PAX_DATABASE`` validators — a
      missing profile, policy plugin or non-operator Session-Buddy mount is a
      skip, not a demo defect) and the model credential (``MINIMAX_API_KEY``)
      is set — an unauthenticated Pax is a skip.

    No Shepherd workspace is checked: the one-shot shell workers launch a
    fresh session per task and do not use the Shepherd jail.
    """
    lookup = which or shutil.which
    env = env_getter or os.getenv
    failures: list[str] = []
    binary = _TERMINAL_WORKER_BINARIES.get(worker_type)
    if binary is None:
        failures.append(
            f"worker_type {worker_type!r} is not supported. "
            f"Supported: {sorted(_TERMINAL_WORKER_BINARIES)}"
        )
        return failures
    if not lookup("tmux"):
        failures.append(
            "tmux binary not on PATH (required by the pool's terminal manager)"
        )
    if not lookup(binary):
        failures.append(
            f"{binary} binary not on PATH (required for worker_type={worker_type!r})"
        )
    if worker_type == "terminal-pax":
        from mahavishnu.core.errors import ValidationError
        from mahavishnu.workers.pax_launch import (
            require_pax_database,
            require_pax_home,
        )

        for validator in (require_pax_home, require_pax_database):
            try:
                validator()
            except ValidationError as exc:
                failures.append(f"Pax profile not ready: {exc}")
        if not env("MINIMAX_API_KEY"):
            failures.append(
                "MINIMAX_API_KEY is unset: Pax has no credential for the "
                "automatic MiniMax route (unauthenticated harness) — skipping"
            )
    return failures


def _terminal_demo_skip_reason(result: dict[str, object]) -> str | None:
    """Return a clean-skip reason when the harness is unauthenticated/limited."""
    pieces = [
        result.get("error"),
        result.get("output_preview"),
        result.get("answer"),
    ]
    haystack = " ".join(str(piece) for piece in pieces if piece).lower()
    for pattern in _TERMINAL_SKIP_PATTERNS:
        if pattern in haystack:
            detail = result.get("error") or result.get("answer") or pattern
            return f"terminal harness skipped ({pattern}): {detail}"
    return None


async def _run_terminal_worker_demo(
    *,
    worker_type: str,
    prompt: str,
    pool_name: str,
    timeout_seconds: int = 180,
    keep: bool = False,
    pool_factory: Callable[..., Any] | None = None,
) -> dict[str, object]:
    """Dispatch one prompt through a one-shot pool worker and assert its answer.

    The pool is a ``MahavishnuPool`` with ``worker_type`` set to the terminal
    worker row. The result is checked through the worker's own result
    contract: ``metadata.result_contract`` must name the worker, and the
    contract's ``final_text`` (or the pane output) must carry the expected
    answer token.
    """
    from mahavishnu.pools import PoolConfig
    from mahavishnu.pools.mahavishnu_pool import MahavishnuPool
    from mahavishnu.terminal.adapters import _build_tmux_adapter
    from mahavishnu.terminal.manager import TerminalManager

    workflow_id = _mint_demo_workflow_id()
    started = time.monotonic()
    config = PoolConfig(
        name=pool_name,
        pool_type="mahavishnu",
        worker_type=worker_type,
        min_workers=1,
        max_workers=1,
    )
    if pool_factory is not None:
        pool = pool_factory(config)
    else:
        pool = MahavishnuPool(
            config=config,
            terminal_manager=TerminalManager(adapter=_build_tmux_adapter()),
        )
    pool_id = await pool.start()
    try:
        result = await pool.execute_task(
            {
                "prompt": prompt,
                "timeout": timeout_seconds,
                "workflow_id": workflow_id,
            }
        )
    finally:
        if not keep:
            await pool.stop()

    raw_metadata = result.get("metadata")
    metadata: dict[str, Any] = raw_metadata if isinstance(raw_metadata, dict) else {}
    final_text = metadata.get("final_text")
    answer = final_text if isinstance(final_text, str) else result.get("output")
    answer_text = answer if isinstance(answer, str) else ""
    contract = metadata.get("result_contract")
    payload: dict[str, object] = {
        "workflow": worker_type.removeprefix("terminal-"),
        "workflow_id": workflow_id,
        "execution_id": workflow_id,
        "pool_id": pool_id,
        "pool_type": "mahavishnu",
        "worker_type": worker_type,
        "worker_id": result.get("worker_id"),
        "status": result.get("status"),
        "terminal_state": _demo_terminal_state(result.get("status")),
        "result_contract": contract,
        "contract_asserted": contract == worker_type,
        "expected_answer": TERMINAL_DEMO_EXPECTED_ANSWER,
        "answer_asserted": TERMINAL_DEMO_EXPECTED_ANSWER in answer_text,
        "answer": _truncate(answer_text, max_chars=200),
        "exit_code": result.get("exit_code"),
        "duration": result.get("duration"),
        "output_preview": _truncate(result.get("output"), max_chars=200),
        "error": result.get("error"),
    }
    _record_demo_pool_workflow(
        workflow_id,
        payload,
        task_class=f"terminal-{worker_type.removeprefix('terminal-')}",
        prompt=prompt,
        started_mono=started,
    )
    return payload


def _report_terminal_worker_result(label: str, result: dict[str, object]) -> None:
    """Print the result and exit non-zero on a skip or a failed assertion."""
    typer.echo(f"\n{label} demo result:")
    typer.echo(json.dumps(result, indent=2, default=str))
    if (
        result.get("status") == "completed"
        and result.get("answer_asserted")
        and result.get("contract_asserted")
    ):
        return
    skip_reason = _terminal_demo_skip_reason(result)
    if skip_reason is not None:
        typer.echo("Precondition failure(s):", err=True)
        typer.echo(f"  - {skip_reason}", err=True)
        raise typer.Exit(code=1)
    typer.echo(
        f"{label}: answer assertion failed (expected "
        f"{TERMINAL_DEMO_EXPECTED_ANSWER!r} through the worker result contract)",
        err=True,
    )
    raise typer.Exit(code=1)


@demo_app.command("terminal-pax")
def demo_terminal_pax(
    prompt: str = typer.Option(
        DEFAULT_TERMINAL_DEMO_PROMPT,
        "--prompt",
        "-p",
        help="Prompt dispatched as one one-shot terminal-pax launch.",
    ),
    pool_name: str = typer.Option(
        "demo-terminal-pax",
        "--name",
        help="Pool name (informational; used in the pool_id).",
    ),
    keep: bool = typer.Option(
        False, "--keep", help="Leave the pool running after the demo (for debugging)."
    ),
    timeout: int = typer.Option(
        240,
        "--timeout",
        help="Max seconds for the one-shot dispatch. The outer guard adds a "
        "15 s margin over the task budget.",
    ),
) -> None:
    """Drive a real one-shot terminal-pax dispatch and assert Pax's answer.

    The forward one-shot CLI harness: the prompt rides the launch, not a
    TUI. The pool dispatches one prompt through a `terminal-pax` worker and
    the demo reads the answer through the worker's result contract
    (`metadata.result_contract == "terminal-pax"`, `final_text` carries
    `DISPATCH-OK`). It skips cleanly (precondition failure) when Pax is
    missing, its profile is not provisioned, it is unauthenticated, or it
    reports usage/rate limiting.
    """
    failures = _check_terminal_worker_preconditions(worker_type="terminal-pax")
    if failures:
        typer.echo("Precondition failure(s):", err=True)
        for failure in failures:
            typer.echo(f"  - {failure}", err=True)
        raise typer.Exit(code=1)

    typer.echo("Workflow: terminal-pax one-shot pool dispatch")
    typer.echo(f"Prompt:   {prompt}")
    try:
        result = run_sync(
            asyncio.wait_for(
                _run_terminal_worker_demo(
                    worker_type="terminal-pax",
                    prompt=prompt,
                    pool_name=pool_name,
                    timeout_seconds=max(30, timeout - 15),
                    keep=keep,
                ),
                timeout=timeout,
            )
        )
    except TimeoutError:
        typer.echo(f"Timed out after {timeout}s", err=True)
        raise typer.Exit(code=2) from None
    _report_terminal_worker_result("Terminal-pax", result)


@demo_app.command("terminal-claude")
def demo_terminal_claude(
    prompt: str = typer.Option(
        DEFAULT_TERMINAL_DEMO_PROMPT,
        "--prompt",
        "-p",
        help="Prompt dispatched as one one-shot terminal-claude launch.",
    ),
    pool_name: str = typer.Option(
        "demo-terminal-claude",
        "--name",
        help="Pool name (informational; used in the pool_id).",
    ),
    keep: bool = typer.Option(
        False, "--keep", help="Leave the pool running after the demo (for debugging)."
    ),
    timeout: int = typer.Option(
        240,
        "--timeout",
        help="Max seconds for the one-shot dispatch. The outer guard adds a "
        "15 s margin over the task budget.",
    ),
) -> None:
    """Transitional alias for `terminal-pax` on the `terminal-claude` row.

    Same one-shot pool dispatch and result-contract assertion as
    `demo terminal-pax`, on the transitional `terminal-claude` worker until
    that row leaves the registry.
    """
    failures = _check_terminal_worker_preconditions(worker_type="terminal-claude")
    if failures:
        typer.echo("Precondition failure(s):", err=True)
        for failure in failures:
            typer.echo(f"  - {failure}", err=True)
        raise typer.Exit(code=1)

    typer.echo("Workflow: terminal-claude one-shot pool dispatch (transitional)")
    typer.echo(f"Prompt:   {prompt}")
    try:
        result = run_sync(
            asyncio.wait_for(
                _run_terminal_worker_demo(
                    worker_type="terminal-claude",
                    prompt=prompt,
                    pool_name=pool_name,
                    timeout_seconds=max(30, timeout - 15),
                    keep=keep,
                ),
                timeout=timeout,
            )
        )
    except TimeoutError:
        typer.echo(f"Timed out after {timeout}s", err=True)
        raise typer.Exit(code=2) from None
    _report_terminal_worker_result("Terminal-claude", result)


# ============================================================================
# Pool demos (PR #2 — live implementations of all 4 pool types)
# ============================================================================
#
# Each sub-command drives one ``BasePool`` subclass end-to-end: build a
# ``PoolConfig``, call ``start()``, dispatch a single task via
# ``execute_task()``, optionally ``stop()`` (honors ``--keep``). The
# preconditions function is the CLI-friendly surface for "is this
# substrate even reachable from my shell?" — empty list = pass.
#
# Anti-revert pattern (sibling of the engine demos above): the stub
# registration loop at the bottom of this file MUST NOT include any
# of these names. ``tests/unit/cli/test_cli_wireup_invariants.py`` pins
# the live-implementation property for each one.


DEFAULT_POOL_DEMO_COMMAND = "echo hello from {pool_type} pool"

#: Default prompt for the RunPod *public* endpoint demo. Unlike the other
#: pool demos -- which dispatch a shell command to a worker -- a public
#: endpoint is a hosted model, so the demo sends natural language.
DEFAULT_RUNPOD_PUBLIC_PROMPT = (
    "Reply with one short sentence confirming you received this."
)

#: Default RunPod *public* endpoint id. RunPod hosts a catalog of pay-per-use
#: models behind stable slugs (see ``mcp__runpod__list-public-endpoints``);
#: ``moonshot-kimi`` is an OpenAI-compatible chat endpoint, so the demo can
#: exercise the pool without any deployment. Override it with
#: ``RUNPOD_PUBLIC_ENDPOINT_ID``.
DEFAULT_RUNPOD_PUBLIC_ENDPOINT_ID = "moonshot-kimi"
DEFAULT_SESSION_BUDDY_URL = "http://localhost:8678/mcp"
DEFAULT_RUNPOD_PROBE_TIMEOUT_S = 5.0
DEFAULT_PI_RUNTIME_PROBE_TIMEOUT_S = 5.0

#: Timeout for the Session-Buddy MCP reachability probe.
#:
#: The probe is a GET with ``Accept: text/event-stream``. The MCP
#: server answers 400 to a bare GET, but the handshake is not always
#: fast: measured on this host, 3 of 4 probes exceeded 5 s and only
#: the fourth answered (in 2.8 s). A 5 s budget therefore fails
#: *intermittently* -- the pool demo and the multi-pool handoff both
#: report "not reachable" while the server is plainly up. 15 s makes
#: the probe reliable without turning it into a slow gate.
DEFAULT_SESSION_BUDDY_PROBE_TIMEOUT_S = 15.0


# ----------------------------------------------------------------------------
# pool-mahavishnu — in-process WorkerManager + tmux substrate
# ----------------------------------------------------------------------------


def _check_pool_mahavishnu_preconditions(
    *,
    pool_name: str = "demo-mahavishnu",
    tmux_which: Callable[[str], str | None] | None = None,
    claude_which: Callable[[str], str | None] | None = None,
    exists: Callable[[Path], bool] | None = None,
    home: Path | None = None,
    require_claude: bool = True,
) -> list[str]:
    """Check that tmux is installed (and claude by default).

    Also checks the Shepherd workspace at the pool's resolved writable
    root (per ``_expected_shepherd_workspace_path``). Without an
    initialized workspace (``<workspace>/.vcscore``), ``pool.start()``
    fails fail-closed with ``MHV-312`` — we surface that here so the
    operator gets a clear "run sp init first" message instead of a
    traceback.

    Probes (all injectable for tests):

    - ``tmux`` / ``claude`` binaries on PATH.
    - Shepherd workspace marker via the ``exists`` callable.
    - Home directory via the ``home`` ``Path`` (so tests don't depend
      on ``Path.home()`` returning the real home).
    """
    tmux_lookup = tmux_which or shutil.which
    claude_lookup = claude_which or shutil.which
    failures: list[str] = []
    if not tmux_lookup("tmux"):
        failures.append("tmux binary not on PATH")
    if require_claude and not claude_lookup("claude"):
        failures.append(
            "claude binary not on PATH (required for default worker; "
            "the pool itself is fine — the demo's default task uses claude)"
        )
    workspace = _expected_shepherd_workspace_path(pool_name, home=home)
    failures.extend(_check_shepherd_workspace(workspace, exists=exists))
    return failures


async def _run_pool_mahavishnu_demo(
    *,
    pool_name: str,
    min_workers: int,
    max_workers: int,
    command: str,
    keep: bool,
) -> dict[str, object]:
    """Drive ``MahavishnuPool`` end-to-end: start, dispatch, reap (unless ``--keep``).

    The dispatch carries a ``command``, not a ``prompt``. ``shepherd_backend``
    accepts exactly one of ``task_ref`` or ``command`` and rejects a task with
    neither; a ``prompt`` is the only bodyless form the legacy WorkerManager
    understood, and it no longer has a backend. The command is validated and
    sanitised by the backend's exec guard before it runs, so it must be a
    shell command the workspace is willing to execute.
    """
    from mahavishnu.pools import PoolConfig
    from mahavishnu.pools.mahavishnu_pool import MahavishnuPool
    from mahavishnu.terminal.adapters import _build_tmux_adapter
    from mahavishnu.terminal.manager import TerminalManager

    config = PoolConfig(
        name=pool_name,
        pool_type="mahavishnu",
        min_workers=min_workers,
        max_workers=max_workers,
    )
    pool = MahavishnuPool(
        config=config,
        terminal_manager=TerminalManager(adapter=_build_tmux_adapter()),
    )
    workflow_id = _mint_demo_workflow_id()
    started = time.monotonic()
    pool_id = await pool.start()
    try:
        result = await pool.execute_task(
            {"command": command, "workflow_id": workflow_id}
        )
    finally:
        if not keep:
            await pool.stop()
    payload = {
        "workflow": "pool-mahavishnu",
        "workflow_id": workflow_id,
        "execution_id": workflow_id,
        "pool_id": pool_id,
        "pool_type": "mahavishnu",
        "worker_id": result.get("worker_id"),
        "status": result.get("status"),
        "terminal_state": _demo_terminal_state(result.get("status")),
        "duration": result.get("duration"),
        "output_preview": _truncate(result.get("output"), max_chars=200),
    }
    _record_demo_pool_workflow(
        workflow_id,
        payload,
        task_class="pool-mahavishnu",
        prompt=command,
        started_mono=started,
    )
    return payload


def _truncate(value: object, *, max_chars: int) -> object:
    """Return ``value`` unchanged unless it is a string over ``max_chars``.

    Pools can return large output blobs (vision, embeddings); the demo
    only needs enough context to confirm the substrate fired.
    """
    if isinstance(value, str) and len(value) > max_chars:
        return value[:max_chars] + f"… (+{len(value) - max_chars} chars)"
    return value


def _expected_shepherd_workspace_path(
    pool_name: str,
    *,
    home: Path | None = None,
) -> Path:
    """Return the Shepherd workspace path MahavishnuPool will spawn into.

    Mirrors the first-priority candidate in
    ``mahavishnu.pools.mahavishnu_pool.MahavishnuPool.__init__`` (the
    candidates list prefers ``~/.local/state/mahavishnu/worktrees/<pool_name>/workspace``
    before the XDG-data and /tmp fallbacks). The demo doesn't set a
    custom ``writable_root`` on its ``PoolConfig``, so this is the
    path the pool will try first — and the one whose Shepherd init
    state the precondition should check.

    Raises ``ValueError`` if ``pool_name`` contains path separators
    or ``..`` segments: the operator-facing demos accept the name via
    ``--name`` (a free-form Typer option), and a name like
    ``"../../tmp/evil"`` would resolve the precondition's gate to a
    different location than the pool's runtime ``Path.resolve()`` call
    (``sibling-path-gate-parity``). Rejecting here keeps gate and
    runtime on the same path.
    """
    if not pool_name or pool_name != pool_name.strip():
        raise ValueError(
            f"invalid pool_name {pool_name!r}: must be non-empty and stripped"
        )
    if ".." in Path(pool_name).parts or Path(pool_name).is_absolute():
        raise ValueError(
            f"invalid pool_name {pool_name!r}: must not contain '..' or be absolute"
        )
    if any(sep in pool_name for sep in (os.sep, "/", "\\")):
        raise ValueError(
            f"invalid pool_name {pool_name!r}: must not contain path separators"
        )
    base = home or Path.home()
    return (
        base / ".local" / "state" / "mahavishnu" / "worktrees" / pool_name / "workspace"
    )


def _check_shepherd_workspace(
    workspace: Path,
    *,
    exists: Callable[[Path], bool] | None = None,
) -> list[str]:
    """Return ``[failure]`` if the Shepherd workspace isn't initialized; ``[]`` if ready.

    A Shepherd workspace is ready when ``<workspace>/.vcscore`` exists.
    Per ``shepherd_dialect.workspace_control.workspace.discover`` (line 843
    of the upstream ``workspace.py``), the missing-marker path raises
    ``WorkspaceControlError("not a Shepherd workspace. Run `sp init` first.")``,
    which surfaces as ``MHV-312`` at the pool's ``start()`` call.

    **Gate/runtime parity**: the probe resolves ``workspace`` the same
    way ``MahavishnuPool.__init__`` does (``Path.resolve()``), so a
    path containing symlinks or ``..`` segments is checked at the
    *same* location the pool will spawn into — without this, a
    literal-path gate can disagree with the resolved path the pool
    actually uses, and the precondition would either false-positive
    (warn when the real workspace IS ready) or false-negative
    (pass when it isn't). The ``exists`` probe is injectable for
    tests; the resolution step always uses the real ``Path.resolve``.
    """
    resolved = workspace.resolve()
    exists_check = exists or Path.exists
    marker = resolved / ".vcscore"
    if not exists_check(marker):
        message = (
            f"Shepherd workspace not initialized at {resolved} "
            f"(missing .vcscore marker). Run `sp init {resolved}` to "
            f"initialize it before invoking this demo."
        )
        return [message]
    return []


@demo_app.command("pool-mahavishnu")
def demo_pool_mahavishnu(
    pool_name: str = typer.Option(
        "demo-mahavishnu",
        "--name",
        help="Pool name (informational; used in the pool_id).",
    ),
    min_workers: int = typer.Option(1, "--min", min=1, help="Minimum workers."),
    max_workers: int = typer.Option(2, "--max", min=1, help="Maximum workers."),
    command: str = typer.Option(
        DEFAULT_POOL_DEMO_COMMAND.format(pool_type="mahavishnu"),
        "--command",
        help="Shell command run by one MahavishnuPool worker.",
    ),
    keep: bool = typer.Option(
        False, "--keep", help="Leave the pool running after the demo (for debugging)."
    ),
    timeout: int = typer.Option(
        60, "--timeout", help="Max seconds for start + execute + stop."
    ),
) -> None:
    """Run the in-process MahavishnuPool (WorkerManager + tmux) end-to-end.

    Exercises the local substrate: spawns a ``PoolConfig(pool_type=
    "mahavishnu", min_workers, max_workers)``, dispatches one command, and
    reaps on success. Use ``--keep`` to leave the pool up for follow-up
    ``mahavishnu pool execute`` calls.

    The dispatched task is a ``command``, not a prompt: ``shepherd_backend``
    requires exactly one of ``task_ref`` or ``command`` and has no backend
    for a free-form prompt.
    """
    failures = _check_pool_mahavishnu_preconditions(pool_name=pool_name)
    if failures:
        typer.echo("Precondition failure(s):", err=True)
        for failure in failures:
            typer.echo(f"  - {failure}", err=True)
        raise typer.Exit(code=1)

    typer.echo(
        f"Pool: {pool_name} (type=mahavishnu, {min_workers}..{max_workers} workers)"
    )
    typer.echo(f"Command: {command}")

    try:
        result = run_sync(
            asyncio.wait_for(
                _run_pool_mahavishnu_demo(
                    pool_name=pool_name,
                    min_workers=min_workers,
                    max_workers=max_workers,
                    command=command,
                    keep=keep,
                ),
                timeout=timeout,
            )
        )
    except TimeoutError:
        typer.echo(f"Timed out after {timeout}s", err=True)
        raise typer.Exit(code=2) from None

    typer.echo("\nMahavishnuPool demo result:")
    typer.echo(json.dumps(result, indent=2, default=str))


# ----------------------------------------------------------------------------
# pool-session-buddy — MCP-delegated substrate
# ----------------------------------------------------------------------------


def _check_pool_session_buddy_preconditions(
    *,
    url: str,
    http_probe: Callable[[str, float], bool] | None = None,
    probe_timeout_s: float = DEFAULT_SESSION_BUDDY_PROBE_TIMEOUT_S,
) -> list[str]:
    """Verify the Session-Buddy MCP server is reachable at ``url``.

    Probes with a short-timeout HTTP GET on the MCP endpoint. A bare
    TCP-connect is insufficient — many Session-Buddy installs accept
    the TCP handshake but 5xx the first MCP frame.
    """
    probe = http_probe or _default_http_probe
    failures: list[str] = []
    if not url:
        failures.append(
            "Session-Buddy URL is empty (pass --url or set MAHAVISHNU_SESSION_BUDDY__POOL_URL)"
        )
        return failures
    if not url.startswith(("http://", "https://")):
        failures.append(f"Session-Buddy URL must be http(s); got {url!r}")
        return failures
    if not probe(url, probe_timeout_s):
        failures.append(
            f"Session-Buddy MCP server not reachable at {url} within {probe_timeout_s}s. "
            f"Start it with `mahavishnu mcp start --adapter session-buddy` or "
            f"`uv run session-buddy`."
        )
    return failures


def _default_http_probe(url: str, timeout_s: float) -> bool:
    """HEAD-equivalent GET probe with a tight timeout (synchronous)."""
    try:
        with httpx.Client(timeout=timeout_s) as client:
            response = client.get(url, headers={"Accept": "text/event-stream"})
        return response.status_code < 500
    except Exception:  # noqa: BLE001, RUF100  # cli_top_level: CLI entry point — probe failure of any kind means unreachable; return False, not a crash
        return False


async def _run_pool_session_buddy_demo(
    *,
    pool_name: str,
    url: str,
    prompt: str,
    keep: bool,
) -> dict[str, object]:
    """Drive ``SessionBuddyPool`` end-to-end against the live MCP server."""
    from mahavishnu.pools import PoolConfig
    from mahavishnu.pools.session_buddy_pool import SessionBuddyPool

    config = PoolConfig(
        name=pool_name,
        pool_type="session-buddy",
        # Session-Buddy manages a fixed 3 workers; the config min/max
        # are advisory. Pass ``session_buddy_url=url`` to the pool ctor.
    )
    pool = SessionBuddyPool(config=config, session_buddy_url=url)
    workflow_id = _mint_demo_workflow_id()
    started = time.monotonic()
    pool_id = await pool.start()
    try:
        result = await pool.execute_task({"prompt": prompt, "workflow_id": workflow_id})
    finally:
        if not keep:
            await pool.stop()
    payload = {
        "workflow": "pool-session-buddy",
        "workflow_id": workflow_id,
        "execution_id": workflow_id,
        "pool_id": pool_id,
        "pool_type": "session-buddy",
        "session_buddy_url": url,
        "worker_id": result.get("worker_id"),
        "status": result.get("status"),
        "terminal_state": _demo_terminal_state(result.get("status")),
        "duration": result.get("duration"),
        "output_preview": _truncate(result.get("output"), max_chars=200),
    }
    _record_demo_pool_workflow(
        workflow_id,
        payload,
        task_class="pool-session-buddy",
        prompt=prompt,
        started_mono=started,
    )
    return payload


@demo_app.command("pool-session-buddy")
def demo_pool_session_buddy(
    pool_name: str = typer.Option(
        "demo-session-buddy",
        "--name",
        help="Pool name (informational; used in the pool_id).",
    ),
    url: str = typer.Option(
        DEFAULT_SESSION_BUDDY_URL,
        "--url",
        "-u",
        help="Session-Buddy MCP server URL (defaults to http://localhost:8678/mcp).",
    ),
    prompt: str = typer.Option(
        DEFAULT_POOL_DEMO_COMMAND.format(pool_type="session-buddy"),
        "--prompt",
        "-p",
        help="Prompt dispatched to one Session-Buddy worker.",
    ),
    keep: bool = typer.Option(
        False, "--keep", help="Leave the pool running after the demo."
    ),
    timeout: int = typer.Option(
        60, "--timeout", help="Max seconds for probe + start + execute + stop."
    ),
    probe_timeout_s: float = typer.Option(
        DEFAULT_SESSION_BUDDY_PROBE_TIMEOUT_S,
        "--probe-timeout",
        help="Seconds to wait on the Session-Buddy HTTP probe.",
    ),
) -> None:
    """Run the Session-Buddy delegated pool end-to-end against the live MCP server.

    The SessionBuddyPool owns 3 workers per server (fixed by the upstream
    substrate); the demo confirms the MCP round-trip works. Pass
    ``--keep`` to leave the pool up — useful for follow-up
    ``mahavishnu pool execute pool_<id>`` calls.
    """
    failures = _check_pool_session_buddy_preconditions(
        url=url, probe_timeout_s=probe_timeout_s
    )
    if failures:
        typer.echo("Precondition failure(s):", err=True)
        for failure in failures:
            typer.echo(f"  - {failure}", err=True)
        raise typer.Exit(code=1)

    typer.echo(f"Pool: {pool_name} (type=session-buddy, server={url})")
    typer.echo(f"Prompt: {prompt}")

    try:
        result = run_sync(
            asyncio.wait_for(
                _run_pool_session_buddy_demo(
                    pool_name=pool_name,
                    url=url,
                    prompt=prompt,
                    keep=keep,
                ),
                timeout=timeout,
            )
        )
    except TimeoutError:
        typer.echo(f"Timed out after {timeout}s", err=True)
        raise typer.Exit(code=2) from None

    typer.echo("\nSessionBuddyPool demo result:")
    typer.echo(json.dumps(result, indent=2, default=str))


# ----------------------------------------------------------------------------
# pool-runpod — runpod SDK 2.0 serverless client (post-migration substrate)
# ----------------------------------------------------------------------------


def _check_pool_runpod_preconditions(
    *,
    endpoint_id: str,
    env_getter: Callable[[str], str | None] | None = None,
    import_probe: Callable[[str], Any] | None = None,
) -> list[str]:
    """Verify the ``runpod`` SDK is importable, the key is set, and the id is set.

    SDK 2.0 reads ``RUNPOD_API_KEY`` natively (per the post-2026-10-17
    migration — see ``docs/decisions/2026-10-17-runpod-flash-to-sdk-2.md``).
    The legacy ``api_key`` config field is no longer required; the
    endpoint_id IS required (points at a pre-configured serverless
    endpoint — handler logic lives in the RunPod console, not here).

    The ``runpod`` SDK is deliberately *not* a dependency of this project
    (it was removed from the ``gpu`` group on 2026-10-24 because it
    conflicts with the oneiric dependency floor; see ``pyproject.toml``).
    Without the import probe the demo passed its preconditions and then
    died inside ``RunPodPool.start()`` with a raw RuntimeError, which
    reads like a defect rather than a missing optional dependency.
    """
    env_getter = env_getter or os.getenv
    import_probe = import_probe or _default_import_probe
    failures: list[str] = []
    if import_probe("runpod") is None:
        failures.append(
            "the 'runpod' SDK is not installed. It is deliberately not a "
            "project dependency (removed from the 'gpu' group on 2026-10-24). "
            "Install it with `uv pip install --no-deps runpod` plus its "
            "remaining requirements (aiohttp-retry, backoff, paramiko, "
            "py-cpuinfo, inquirerpy, tqdm-loggable): a plain `uv pip install "
            "runpod` would pull boto3>=1.43.66 and break the "
            "aiobotocore==2.25.1 pin that oneiric requires. The SDK's "
            "Endpoint client never imports boto3."
        )
    if not env_getter("RUNPOD_API_KEY"):
        failures.append(
            "RUNPOD_API_KEY env var is unset. Set it in your shell "
            "(export RUNPOD_API_KEY=...) before invoking this demo."
        )
    if not endpoint_id:
        failures.append(
            "RunPod endpoint_id is empty. Pass --endpoint-id <id> or set "
            "RUNPOD_ENDPOINT_ID in the environment."
        )
    return failures


async def _run_pool_runpod_demo(
    *,
    pool_name: str,
    endpoint_id: str,
    prompt: str,
    keep: bool,
) -> dict[str, object]:
    """Drive ``RunPodPool`` end-to-end against the named serverless endpoint.

    Uses the SDK 2.0 thin client (``runpod.Endpoint(id)``) — no worker
    registration, no decorator. Pool's ``execute_task`` wraps
    ``endpoint.run(payload) → req.output()`` in ``asyncio.to_thread``,
    so the orchestrator's event loop stays unblocked during the
    30-60s cold start and 2-3s warm call.

    The payload is a flat ``{"prompt": ...}``, which is the neutral
    shape for an endpoint whose handler you control. (The *hosted
    catalog* endpoints are OpenAI-compatible and want a ``messages``
    list instead — that is what ``pool-runpod-public`` sends.)
    """
    from mahavishnu.pools import PoolConfig
    from mahavishnu.pools.runpod_pool import RunPodPool

    config = PoolConfig(
        name=pool_name,
        pool_type="runpod",
        extra_config={"endpoint_id": endpoint_id},
    )
    pool = RunPodPool(config=config)
    workflow_id = _mint_demo_workflow_id()
    started = time.monotonic()
    pool_id = await pool.start()
    try:
        result = await pool.execute_task({"prompt": prompt})
    finally:
        if not keep:
            await pool.stop()
    payload = {
        "workflow": "pool-runpod",
        "workflow_id": workflow_id,
        "execution_id": workflow_id,
        "pool_id": pool_id,
        "pool_type": "runpod",
        "endpoint_id": endpoint_id,
        "worker_id": result.get("worker_id"),
        "status": result.get("status"),
        "terminal_state": _demo_terminal_state(result.get("status")),
        "duration": result.get("duration"),
        "output_preview": _truncate(result.get("output"), max_chars=200),
    }
    _record_demo_pool_workflow(
        workflow_id,
        payload,
        task_class="pool-runpod",
        prompt=prompt,
        started_mono=started,
    )
    return payload


# ----------------------------------------------------------------------------
# pool-runpod-public — RunPod Public Endpoints REST substrate
# ----------------------------------------------------------------------------


def _check_pool_runpod_public_preconditions(
    *,
    endpoint_id: str,
    env_getter: Callable[[str], str | None] | None = None,
) -> list[str]:
    """Verify ``RUNPOD_API_KEY`` is set and ``endpoint_id`` is a non-empty id.

    Sister to ``_check_pool_runpod_preconditions`` but points at a
    Public Endpoint id (``moonshot-kimi``, ``granite-4-0-h-small``,
    etc.) rather than an operator-deployed serverless endpoint.
    Auth is the same (``RUNPOD_API_KEY``). The body shape varies per
    public endpoint — moonshot-kimi expects ``messages``, granite-4-
    0-h-small expects ``prompt`` — so the demo passes the payload
    through verbatim and the operator picks the right key for the
    target endpoint.
    """
    env_getter = env_getter or os.getenv
    failures: list[str] = []
    if not env_getter("RUNPOD_API_KEY"):
        failures.append(
            "RUNPOD_API_KEY env var is unset. Set it in your shell "
            "(export RUNPOD_API_KEY=...) before invoking this demo."
        )
    if not endpoint_id:
        failures.append(
            "RunPod public endpoint_id is empty. Pass --endpoint-id <id> or set "
            "RUNPOD_PUBLIC_ENDPOINT_ID in the environment."
        )
    return failures


async def _run_pool_runpod_public_demo(
    *,
    pool_name: str,
    endpoint_id: str,
    prompt: str,
    keep: bool,
) -> dict[str, object]:
    """Drive ``RunPodPublicEndpointPool`` end-to-end against the public endpoint.

    Wraps POST ``/v2/{endpoint_id}/runsync`` with ``{"input": payload}``
    in ``asyncio.to_thread`` so the orchestrator's event loop stays
    unblocked.

    The payload is an OpenAI-style chat request -- ``{"messages": [...]}``
    -- because that is the contract of the public text endpoints the demo
    is pointed at (``moonshot-kimi``, ``granite-4-0-h-small``). A flat
    ``{"prompt": ...}`` is rejected by the handler with *"messages must
    not be empty"*. The pool itself stays shape-agnostic: it posts
    whatever task dict it is given as the endpoint's ``input``.
    """
    from mahavishnu.pools import PoolConfig
    from mahavishnu.pools.runpod_public_pool import RunPodPublicEndpointPool

    config = PoolConfig(
        name=pool_name,
        pool_type="runpod_public",
        extra_config={"endpoint_id": endpoint_id},
    )
    pool = RunPodPublicEndpointPool(config=config)
    workflow_id = _mint_demo_workflow_id()
    started = time.monotonic()
    pool_id = await pool.start()
    try:
        result = await pool.execute_task(
            {"messages": [{"role": "user", "content": prompt}]}
        )
    finally:
        if not keep:
            await pool.stop()
    payload = {
        "workflow": "pool-runpod-public",
        "workflow_id": workflow_id,
        "execution_id": workflow_id,
        "pool_id": pool_id,
        "pool_type": "runpod_public",
        "endpoint_id": endpoint_id,
        "worker_id": result.get("worker_id"),
        "status": result.get("status"),
        "terminal_state": _demo_terminal_state(result.get("status")),
        "duration": result.get("duration"),
        "output_preview": _truncate(result.get("output"), max_chars=200),
    }
    _record_demo_pool_workflow(
        workflow_id,
        payload,
        task_class="pool-runpod-public",
        prompt=prompt,
        started_mono=started,
    )
    return payload


@demo_app.command("pool-runpod-public")
def demo_pool_runpod_public(
    pool_name: str = typer.Option(
        "demo-runpod-public",
        "--name",
        help="Pool name (informational; used in the pool_id).",
    ),
    endpoint_id: str = typer.Option(
        os.getenv("RUNPOD_PUBLIC_ENDPOINT_ID", DEFAULT_RUNPOD_PUBLIC_ENDPOINT_ID),
        "--endpoint-id",
        "-e",
        help="RunPod Public Endpoint id (e.g. moonshot-kimi, granite-4-0-h-small; "
        "or set RUNPOD_PUBLIC_ENDPOINT_ID).",
    ),
    prompt: str = typer.Option(
        DEFAULT_RUNPOD_PUBLIC_PROMPT,
        "--prompt",
        "-p",
        help="Prompt dispatched to the public endpoint (sent as the content "
        "of a single user message).",
    ),
    keep: bool = typer.Option(
        False, "--keep", help="Leave the pool running after the demo."
    ),
    timeout: int = typer.Option(
        120,
        "--timeout",
        help="Max seconds for start + execute + stop. Public endpoints "
        "cold-start on first call (typically 1-5s).",
    ),
) -> None:
    """Run the RunPodPublicEndpointPool end-to-end against a Public Endpoint.

    Sister substrate to ``pool-runpod``: this demo exercises the REST
    surface (``POST /v2/{id}/runsync``) instead of the ``runpod`` SDK.
    Suitable for first-party public endpoints whose handler contract
    does not match the SDK body shape (Moonshot Kimi, IBM Granite,
    etc.).
    """
    failures = _check_pool_runpod_public_preconditions(endpoint_id=endpoint_id)
    if failures:
        typer.echo("Precondition failure(s):", err=True)
        for failure in failures:
            typer.echo(f"  - {failure}", err=True)
        raise typer.Exit(code=1)

    typer.echo(f"Pool: {pool_name} (type=runpod_public, endpoint_id={endpoint_id})")
    typer.echo(f"Prompt: {prompt}")

    try:
        result = run_sync(
            asyncio.wait_for(
                _run_pool_runpod_public_demo(
                    pool_name=pool_name,
                    endpoint_id=endpoint_id,
                    prompt=prompt,
                    keep=keep,
                ),
                timeout=timeout,
            )
        )
    except TimeoutError:
        typer.echo(f"Timed out after {timeout}s", err=True)
        raise typer.Exit(code=2) from None

    typer.echo("\nRunPodPublicEndpointPool demo result:")
    typer.echo(json.dumps(result, indent=2, default=str))


@demo_app.command("pool-runpod")
def demo_pool_runpod(
    pool_name: str = typer.Option(
        "demo-runpod",
        "--name",
        help="Pool name (informational; used in the pool_id).",
    ),
    endpoint_id: str = typer.Option(
        os.getenv("RUNPOD_ENDPOINT_ID", ""),
        "--endpoint-id",
        "-e",
        help="RunPod serverless endpoint id (or set RUNPOD_ENDPOINT_ID). "
        "This pool drives an endpoint you deployed -- the SDK polls that "
        "endpoint's job API for the result, which hosted catalog endpoints "
        "do not expose.",
    ),
    prompt: str = typer.Option(
        DEFAULT_POOL_DEMO_COMMAND.format(pool_type="runpod"),
        "--prompt",
        "-p",
        help="Prompt dispatched to the RunPod serverless endpoint.",
    ),
    keep: bool = typer.Option(
        False, "--keep", help="Leave the pool running after the demo."
    ),
    timeout: int = typer.Option(
        120,
        "--timeout",
        help="Max seconds for start + execute + stop. Cold start can be 30-60s.",
    ),
) -> None:
    """Run the RunPodPool (SDK 2.0) end-to-end against a serverless endpoint.

    The endpoint is operator-managed (RunPod console or
    ``runpod.serverless.start({...})`` in a dedicated handler repo).
    This demo verifies the client-side substrate — that
    ``runpod.Endpoint(id).run(payload)`` round-trips and the pool's
    ``execute_task`` correctly surfaces the terminal state.
    """
    failures = _check_pool_runpod_preconditions(endpoint_id=endpoint_id)
    if failures:
        typer.echo("Precondition failure(s):", err=True)
        for failure in failures:
            typer.echo(f"  - {failure}", err=True)
        typer.echo(
            "\nHint: see docs/decisions/2026-10-17-runpod-flash-to-sdk-2.md "
            "for the migration context.",
            err=True,
        )
        raise typer.Exit(code=1)

    typer.echo(f"Pool: {pool_name} (type=runpod, endpoint_id={endpoint_id})")
    typer.echo(f"Prompt: {prompt}")

    try:
        result = run_sync(
            asyncio.wait_for(
                _run_pool_runpod_demo(
                    pool_name=pool_name,
                    endpoint_id=endpoint_id,
                    prompt=prompt,
                    keep=keep,
                ),
                timeout=timeout,
            )
        )
    except TimeoutError:
        typer.echo(f"Timed out after {timeout}s (cold start can be 30-60s)", err=True)
        raise typer.Exit(code=2) from None

    typer.echo("\nRunPodPool demo result:")
    typer.echo(json.dumps(result, indent=2, default=str))


# ----------------------------------------------------------------------------
# pool-pi — single npx @earendil-works/pi-coding-agent subprocess
# ----------------------------------------------------------------------------


def _check_pool_pi_preconditions(
    *,
    npx_which: Callable[[str], str | None] | None = None,
) -> list[str]:
    """Check that ``npx`` is on PATH and at least one LLM credential is set.

    The pi-coding-agent subprocess inherits the operator's
    LLM credentials via the PiPool's ``env_allowlist`` (see
    ``mahavishnu/pools/pi_pool.py``). The allowlist is opt-in: if
    the operator hasn't exported an LLM credential, the subprocess
    starts but every prompt returns an upstream auth error.

    We fail fast here with a clear operator-setup hint, including
    the Bifrost path (the post-bifrost-plan canonical upstream).
    """
    which = npx_which or shutil.which
    failures: list[str] = []
    if not which("npx"):
        failures.append(
            "npx binary not on PATH (PiPool spawns npx @earendil-works/pi-coding-agent). "
            "Install Node.js 18+ and ensure npx is reachable."
        )

    has_openai = bool(os.environ.get("OPENAI_API_KEY"))
    has_anthropic = bool(os.environ.get("ANTHROPIC_API_KEY"))
    if not (has_openai or has_anthropic):
        bifrost_hint = (
            "  Tip: to route through the local Bifrost gateway, also export:\n"
            "    export OPENAI_BASE_URL=http://127.0.0.1:8471/v1\n"
            "  (oneiric 0.32.1's default URL; the gateway serves the\n"
            "  OpenAI-compatible endpoint at /v1/chat/completions.)\n"
            "  See docs/llm-routing.md for the full setup."
        )
        failures.append(
            "no LLM credentials exported — the pi-coding-agent subprocess "
            "inherits the parent's env but needs an LLM upstream to generate text. "
            "Export at least one of:\n"
            "  export OPENAI_API_KEY=...      # any OpenAI-compatible key\n"
            "  export ANTHROPIC_API_KEY=...   # for Anthropic\n" + bifrost_hint
        )

    return failures


async def _run_pool_pi_demo(
    *,
    pool_name: str,
    prompt: str,
    keep: bool,
) -> dict[str, object]:
    """Drive ``PiPool`` end-to-end against the per-task pi-coding-agent CLI.

    PiPool has a fixed worker count of 1 (``scale(n>1)`` raises). The
    demo runs a one-shot ``npx @earendil-works/pi-coding-agent <prompt>``
    invocation per task, captures stdout, and reaps.
    """
    from mahavishnu.pools import PoolConfig
    from mahavishnu.pools.pi_pool import PiPool

    config = PoolConfig(
        name=pool_name,
        pool_type="pi",
        min_workers=1,
        max_workers=1,  # PiPool rejects max_workers > 1 at construction
    )
    workflow_id = _mint_demo_workflow_id()
    started = time.monotonic()
    pool = PiPool(config=config)
    with _pi_scratch_workspace(pool_name):
        pool_id = await pool.start()
        try:
            result = await pool.execute_task(
                {
                    "prompt": prompt,
                    "timeout": PI_TASK_TIMEOUT_SECONDS,
                    "workflow_id": workflow_id,
                }
            )
        finally:
            if not keep:
                await pool.stop()
    payload = {
        "workflow": "pool-pi",
        "workflow_id": workflow_id,
        "execution_id": workflow_id,
        "pool_id": pool_id,
        "pool_type": "pi",
        "worker_id": result.get("worker_id"),
        "status": result.get("status"),
        "terminal_state": _demo_terminal_state(result.get("status")),
        "duration": result.get("duration"),
        "output_preview": _truncate(result.get("output"), max_chars=200),
    }
    _record_demo_pool_workflow(
        workflow_id,
        payload,
        task_class="pool-pi",
        prompt=prompt,
        started_mono=started,
    )
    return payload


@demo_app.command("pool-pi")
def demo_pool_pi(
    pool_name: str = typer.Option(
        "demo-pi",
        "--name",
        help="Pool name (informational; used in the pool_id).",
    ),
    prompt: str = typer.Option(
        DEFAULT_POOL_DEMO_COMMAND.format(pool_type="pi"),
        "--prompt",
        "-p",
        help="Prompt dispatched to a fresh pi-coding-agent subprocess.",
    ),
    keep: bool = typer.Option(
        False, "--keep", help="Leave the pool running after the demo."
    ),
    timeout: int = typer.Option(
        60, "--timeout", help="Max seconds for start + execute + stop."
    ),
) -> None:
    """Run the PiPool end-to-end (one-shot npx pi-coding-agent CLI).

    The Pi substrate is model-agnostic — the prompt is forwarded to the
    configured upstream (Bifrost routing). For multi-process capacity,
    spawn additional PiPool instances (PiPool has a fixed worker count
    of 1 per pool).
    """
    failures = _check_pool_pi_preconditions()
    if failures:
        typer.echo("Precondition failure(s):", err=True)
        for failure in failures:
            typer.echo(f"  - {failure}", err=True)
        raise typer.Exit(code=1)

    typer.echo(f"Pool: {pool_name} (type=pi, single subprocess)")
    typer.echo(f"Prompt: {prompt}")

    try:
        result = run_sync(
            asyncio.wait_for(
                _run_pool_pi_demo(
                    pool_name=pool_name,
                    prompt=prompt,
                    keep=keep,
                ),
                timeout=timeout,
            )
        )
    except TimeoutError:
        typer.echo(f"Timed out after {timeout}s", err=True)
        raise typer.Exit(code=2) from None

    typer.echo("\nPiPool demo result:")
    typer.echo(json.dumps(result, indent=2, default=str))


# ============================================================================
# Workflow demos (PR #3 — cross-substrate compositions of pools, workers,
# and terminal adapters)
# ============================================================================
#
# Each demo exercises a different *combination* of substrates — unlike the
# single-substrate demos above, these narrate the handoff between two or
# more components. Three flavors, one demo each:
#
# 1. ``workflow-pool-worker-terminal``          (Operator E2E) — pool + worker +
#    terminal adapter triple. Narrative output with stage labels.
# 2. ``workflow-multi-pool-handoff``            (CI smoke)     — two pools in
#    sequence (source -> target). Compact ✓/✗ per stage, fast (<10s).
# 3. ``workflow-terminal-adapter-swap``         (Doc reference) — same task run
#    through two *terminal* adapters back-to-back. Verbose, side-by-side.
#
# Every demo mints a workflow id (pool lane) or receives one from the
# workflow lane, and records it so the run is observable like any other
# workflow.
#
# Anti-revert pattern (sibling of the pool demos above): the stub
# registration loop at the bottom of this file MUST NOT include any
# of these names. ``tests/unit/cli/test_cli_wireup_invariants.py`` pins
# the live-implementation property for each one via unique flags in
# ``--help``.


DEFAULT_WORKFLOW_DEMO_PROMPT = "echo hello from workflow demo ({stage})"
DEFAULT_WORKFLOW_ADAPTER = "tmux"
DEFAULT_WORKFLOW_ADAPTER_B = "mock"
DEFAULT_WORKFLOW_SOURCE_POOL = "session-buddy"
DEFAULT_WORKFLOW_TARGET_POOL = "mahavishnu"

#: Per-task budget for the pi demos.
#:
#: ``PiPool`` defaults to a 30-second task timeout. That is enough for
#: a one-line "echo" prompt (the cascade turns finish in ~8s) but not
#: for a prompt that asks the agent to *write code* -- the
#: pi-then-local demo's "write a hello-world function in Python" hit
#: the 30s ceiling and the run came back ``status: timeout``. The pool
#: reads the budget from the task payload, so the demos pass it
#: explicitly.
PI_TASK_TIMEOUT_SECONDS = 120


def _emit_workflow_stage(stage: int, total: int, message: str) -> None:
    """Print a single ``[stage N/M] message`` line to stdout.

    Used by the workflow demos to narrate each handoff. Goes to stdout
    (not stderr) so it appears interleaved with the eventual JSON result
    for operator E2E demos.
    """
    typer.echo(f"[stage {stage}/{total}] {message}")


def _build_terminal_adapter(name: str) -> Any:
    """Construct a TerminalAdapter by registered name.

    Supports ``mock`` and ``tmux`` for direct construction. ``crow`` is
    intentionally NOT supported here because the crow adapter needs an
    MCP client that only ``TerminalManager.create`` knows how to build
    (with config + crow_enabled flag + crow_http_endpoint); the demo
    surface is too thin to pass that through cleanly. Operators who
    want crow should use the standalone ``mahavishnu demo crow`` command.
    """
    from mahavishnu.terminal.adapters import _build_mock_adapter, _build_tmux_adapter

    if name == "mock":
        return _build_mock_adapter()
    if name == "tmux":
        return _build_tmux_adapter()
    raise ValueError(
        f"unsupported terminal adapter for workflow demo: {name!r}. "
        f"Supported: 'mock', 'tmux'. For crow, use `mahavishnu demo crow`."
    )


# ----------------------------------------------------------------------------
# workflow-pool-worker-terminal — Operator E2E triple composition
# ----------------------------------------------------------------------------


def _check_workflow_pool_worker_terminal_preconditions(
    *,
    adapter: str,
    pool_name: str = "demo-workflow-pwt",
    tmux_which: Callable[[str], str | None] | None = None,
    exists: Callable[[Path], bool] | None = None,
    home: Path | None = None,
) -> list[str]:
    """Verify the pool substrate and terminal adapter are present.

    Probes (injectable for tests):

    - ``adapter == 'tmux'`` requires the tmux binary on PATH.
    - ``adapter == 'mock'`` has no shell-binary prereq (always passes).
    - Shepherd workspace marker at the pool's resolved writable root
      (per ``_expected_shepherd_workspace_path``); without an
      initialized ``<workspace>/.vcscore``, ``pool.start()`` fails
      fail-closed with ``MHV-312`` — surfaced here so the operator
      sees a clear "run sp init first" message instead of a traceback.
    """
    tmux_lookup = tmux_which or shutil.which
    failures: list[str] = []
    if adapter not in ("mock", "tmux"):
        failures.append(f"unsupported adapter: {adapter!r}. Supported: 'mock', 'tmux'.")
    if adapter == "tmux" and not tmux_lookup("tmux"):
        failures.append(
            "tmux binary not on PATH (required for the tmux terminal adapter)"
        )
    workspace = _expected_shepherd_workspace_path(pool_name, home=home)
    failures.extend(_check_shepherd_workspace(workspace, exists=exists))
    return failures


def _task_payload(pool_type: str, command: str) -> dict[str, str]:
    """Build the dispatch payload that ``pool_type`` accepts.

    ``MahavishnuPool`` runs the Shepherd backend, whose ``execute()``
    contract is ``task_ref`` XOR ``command`` -- it raises
    ``ValueError("Task must specify 'task_ref' or 'command'")`` for a
    payload carrying neither (see
    ``mahavishnu/workers/shepherd_backend.py``). The other pool types
    are prompt-shaped: ``SessionBuddyPool`` forwards the payload to
    remote Session-Buddy workers, and ``PiPool`` hands the text to the
    pi-coding-agent subprocess.

    Dispatching ``{"prompt": ...}`` to a ``MahavishnuPool`` therefore
    fails before the task ever reaches the substrate, which is why the
    workflow demos that target a MahavishnuPool used to abort with a
    bare ``ValueError`` traceback.

    Note the "prompt" options on these demos are shell commands in
    practice -- ``DEFAULT_WORKFLOW_DEMO_PROMPT`` is
    ``"echo hello from workflow demo (<stage>)"`` and the Shepherd
    exec guard allowlists ``echo``.
    """
    if pool_type == "mahavishnu":
        return {"command": command}
    return {"prompt": command}


async def _run_workflow_pool_worker_terminal_demo(
    *,
    prompt: str,
    adapter: str,
    keep: bool,
) -> dict[str, object]:
    """Drive pool + worker + terminal adapter end-to-end (3 stages).

    Composition:

    - MahavishnuPool wraps a WorkerManager (the 'worker' substrate).
    - WorkerManager attaches to a TerminalAdapter (the 'terminal' substrate).
    - The pool is the orchestrator that holds both.

    The demo narrates each handoff as a stage so an operator can see the
    pool -> worker -> terminal fan-out in a single trace.
    """
    # NOTE: ``MahavishnuPool`` is NOT in ``mahavishnu.pools``'s lazy
    # importer table (only ``RunPodPool`` is re-exported). Import from
    # the concrete module to avoid an ImportError at runtime.
    from mahavishnu.pools import PoolConfig
    from mahavishnu.pools.mahavishnu_pool import MahavishnuPool
    from mahavishnu.terminal.manager import TerminalManager

    workflow_id = _mint_demo_workflow_id()
    started = time.monotonic()
    total_stages = 3
    _emit_workflow_stage(
        1, total_stages, f"initializing pool + {adapter} terminal adapter"
    )
    pool_config = PoolConfig(
        name="demo-workflow-pwt",
        pool_type="mahavishnu",
        min_workers=1,
        max_workers=1,
    )
    terminal_adapter = _build_terminal_adapter(adapter)
    terminal_manager = TerminalManager(adapter=terminal_adapter)
    pool = MahavishnuPool(config=pool_config, terminal_manager=terminal_manager)
    pool_id = await pool.start()
    _emit_workflow_stage(2, total_stages, f"pool {pool_id} started; dispatching task")
    try:
        result = await pool.execute_task(
            {
                **_task_payload("mahavishnu", prompt),
                "workflow_id": workflow_id,
            }
        )
    finally:
        if not keep:
            await pool.stop()
            _emit_workflow_stage(3, total_stages, "pool + worker + adapter stopped")
    payload = {
        "workflow": "pool-worker-terminal",
        "workflow_id": workflow_id,
        "execution_id": workflow_id,
        "pool_id": pool_id,
        "pool_type": "mahavishnu",
        "adapter": adapter,
        "worker_id": result.get("worker_id"),
        "status": result.get("status"),
        "terminal_state": _demo_terminal_state(result.get("status")),
        "duration": result.get("duration"),
        "output_preview": _truncate(result.get("output"), max_chars=200),
    }
    _record_demo_pool_workflow(
        workflow_id,
        payload,
        task_class="workflow-pool-worker-terminal",
        prompt=prompt,
        started_mono=started,
    )
    return payload


@demo_app.command("workflow-pool-worker-terminal")
def demo_workflow_pool_worker_terminal(
    prompt: str = typer.Option(
        DEFAULT_WORKFLOW_DEMO_PROMPT.format(stage="pool-worker-terminal"),
        "--prompt",
        "-p",
        help="Prompt dispatched through the pool+worker+terminal chain.",
    ),
    adapter: str = typer.Option(
        DEFAULT_WORKFLOW_ADAPTER,
        "--adapter",
        "-a",
        help="Terminal adapter to wire into the pool's TerminalManager (mock|tmux).",
    ),
    keep: bool = typer.Option(
        False, "--keep", help="Leave the pool running after the demo (for debugging)."
    ),
    timeout: int = typer.Option(
        180,
        "--timeout",
        help="Max seconds for the 3-stage handoff. The worker leg runs a real "
        "command in the Shepherd jail, so the budget has to cover the pool "
        "start/stop cycles as well as the task.",
    ),
) -> None:
    """Run a pool + worker + terminal adapter end-to-end with stage narration.

    Operator-facing E2E demo. Composes three substrates in a single trace:

    1. ``MahavishnuPool`` (orchestrator, scales min..max workers)
    2. ``WorkerManager`` (the 'worker'; the pool's internal substrate)
    3. ``TerminalAdapter`` (mock or tmux; controls how workers attach)

    Output is a stage-narrated trace followed by a structured result JSON.
    Use ``--adapter mock`` for a fast in-process run (no tmux overhead).
    """
    failures = _check_workflow_pool_worker_terminal_preconditions(adapter=adapter)
    if failures:
        typer.echo("Precondition failure(s):", err=True)
        for failure in failures:
            typer.echo(f"  - {failure}", err=True)
        raise typer.Exit(code=1)

    typer.echo(f"Workflow: pool + worker + {adapter} terminal adapter")
    typer.echo(f"Prompt:   {prompt}")

    try:
        result = run_sync(
            asyncio.wait_for(
                _run_workflow_pool_worker_terminal_demo(
                    prompt=prompt,
                    adapter=adapter,
                    keep=keep,
                ),
                timeout=timeout,
            )
        )
    except TimeoutError:
        typer.echo(f"Timed out after {timeout}s", err=True)
        raise typer.Exit(code=2) from None

    typer.echo("\nWorkflow result:")
    typer.echo(json.dumps(result, indent=2, default=str))


# ----------------------------------------------------------------------------
# workflow-multi-pool-handoff — CI smoke: two pools in sequence
# ----------------------------------------------------------------------------


def _check_workflow_multi_pool_handoff_preconditions(
    *,
    source_pool: str,
    target_pool: str,
    http_probe: Callable[[str, float], bool] | None = None,
    probe_timeout_s: float = DEFAULT_SESSION_BUDDY_PROBE_TIMEOUT_S,
    tmux_which: Callable[[str], str | None] | None = None,
) -> list[str]:
    """Verify both pool substrates are reachable.

    - source_pool='session-buddy'  -> HTTP probe the configured URL.
    - source_pool='mahavishnu'      -> require tmux binary (default backend).
    - source_pool='pi'              -> require npx (PiPool substrate).
    - target_pool follows the same matrix; 'mahavishnu' defaults require tmux.
    """
    tmux_lookup = tmux_which or shutil.which
    probe = http_probe or _default_http_probe
    failures: list[str] = []

    def _check_pool_substrate(label: str, pool: str) -> None:
        if pool == "session-buddy":
            if not probe(DEFAULT_SESSION_BUDDY_URL, probe_timeout_s):
                failures.append(
                    f"{label} pool 'session-buddy' not reachable at "
                    f"{DEFAULT_SESSION_BUDDY_URL} within {probe_timeout_s}s"
                )
        elif pool == "mahavishnu":
            if not tmux_lookup("tmux"):
                failures.append(
                    f"{label} pool 'mahavishnu' requires tmux binary (not on PATH)"
                )
        elif pool == "pi":
            if not shutil.which("npx"):
                failures.append(f"{label} pool 'pi' requires npx binary (not on PATH)")
        else:
            failures.append(
                f"{label} pool {pool!r} is not supported in this demo. "
                f"Supported: 'session-buddy', 'mahavishnu', 'pi'."
            )

    _check_pool_substrate("source", source_pool)
    _check_pool_substrate("target", target_pool)
    return failures


async def _run_workflow_multi_pool_handoff_demo(
    *,
    source_pool: str,
    target_pool: str,
    prompt: str,
    keep: bool,
) -> dict[str, object]:
    """Dispatch to source pool, then hand the result to target pool.

    Compact step output (one line per step) — designed for CI smoke,
    not operator E2E. The follow-up prompt to the target pool echoes
    the source result so the handoff is observable in the output.
    """

    workflow_id = _mint_demo_workflow_id()
    started = time.monotonic()
    source_pool_obj = await _spawn_pool_by_type(source_pool, name="demo-mh-src")
    target_pool_obj = await _spawn_pool_by_type(target_pool, name="demo-mh-tgt")
    try:
        # Start both pools so workers are registered before execute_task().
        # Without this, self._workers is empty when execute_task checks
        # availability, and the pool raises "No workers available in
        # pool" before any task is actually dispatched.
        await source_pool_obj.start()
        await target_pool_obj.start()
        typer.echo(
            f"  ✓ source pool ({source_pool}) started: {source_pool_obj.pool_id}"
        )
        source_result = await source_pool_obj.execute_task(
            {**_task_payload(source_pool, prompt), "workflow_id": workflow_id}
        )
        typer.echo(f"  ✓ source task complete: status={source_result.get('status')}")
        followup = f"echo 'received from {source_pool}: ' {shlex.quote(str(source_result.get('output', '')))}"
        target_result = await target_pool_obj.execute_task(
            {**_task_payload(target_pool, followup), "workflow_id": workflow_id}
        )
        typer.echo(
            f"  ✓ target pool ({target_pool}) task complete: status={target_result.get('status')}"
        )
    finally:
        if not keep:
            await source_pool_obj.stop()
            await target_pool_obj.stop()
            typer.echo("  ✓ both pools stopped")
    statuses = [source_result.get("status"), target_result.get("status")]
    overall = (
        "completed"
        if all(status == "completed" for status in statuses)
        else next((s for s in statuses if s != "completed"), "failed")
    )
    payload = {
        "workflow": "multi-pool-handoff",
        "workflow_id": workflow_id,
        "execution_id": workflow_id,
        "status": overall,
        "terminal_state": _demo_terminal_state(overall),
        "source": {
            "pool_type": source_pool,
            "pool_id": source_pool_obj.pool_id,
            "status": source_result.get("status"),
            "duration": source_result.get("duration"),
        },
        "target": {
            "pool_type": target_pool,
            "pool_id": target_pool_obj.pool_id,
            "status": target_result.get("status"),
            "duration": target_result.get("duration"),
        },
    }
    _record_demo_pool_workflow(
        workflow_id,
        payload,
        task_class="workflow-multi-pool-handoff",
        prompt=prompt,
        started_mono=started,
    )
    return payload


async def _spawn_pool_by_type(pool_type: str, *, name: str) -> Any:
    """Construct a BasePool by string name (helper for workflow demos).

    Returns the constructed pool object. Caller is responsible for
    ``start()``, ``execute_task()``, and ``stop()`` (or use the
    pool-mahavishnu / pool-session-buddy / pool-pi demo helpers).
    """
    from mahavishnu.pools import PoolConfig

    if pool_type == "session-buddy":
        from mahavishnu.pools.session_buddy_pool import SessionBuddyPool

        return SessionBuddyPool(
            config=PoolConfig(name=name, pool_type="session-buddy"),
            session_buddy_url=DEFAULT_SESSION_BUDDY_URL,
        )
    if pool_type == "mahavishnu":
        from mahavishnu.pools.mahavishnu_pool import MahavishnuPool
        from mahavishnu.terminal.adapters import _build_tmux_adapter
        from mahavishnu.terminal.manager import TerminalManager

        return MahavishnuPool(
            config=PoolConfig(
                name=name, pool_type="mahavishnu", min_workers=1, max_workers=1
            ),
            terminal_manager=TerminalManager(adapter=_build_tmux_adapter()),
        )
    if pool_type == "pi":
        from mahavishnu.pools.pi_pool import PiPool

        return PiPool(
            config=PoolConfig(name=name, pool_type="pi", min_workers=1, max_workers=1)
        )
    raise ValueError(f"unsupported pool_type for workflow demo: {pool_type!r}")


@demo_app.command("workflow-multi-pool-handoff")
def demo_workflow_multi_pool_handoff(
    source_pool: str = typer.Option(
        DEFAULT_WORKFLOW_SOURCE_POOL,
        "--source-pool",
        help="Source pool type (session-buddy|mahavishnu|pi).",
    ),
    target_pool: str = typer.Option(
        DEFAULT_WORKFLOW_TARGET_POOL,
        "--target-pool",
        help="Target pool type (session-buddy|mahavishnu|pi).",
    ),
    prompt: str = typer.Option(
        "echo 'hello from source pool'",
        "--prompt",
        "-p",
        help="Prompt dispatched to the source pool first.",
    ),
    keep: bool = typer.Option(
        False, "--keep", help="Leave both pools running after the demo (for debugging)."
    ),
    timeout: int = typer.Option(
        180,
        "--timeout",
        help="Max seconds for the 2-pool handoff. Both legs must finish "
        "(the source pool dispatches a real task), so the budget covers "
        "two pool start/stop cycles plus both tasks.",
    ),
) -> None:
    """Run a 2-pool handoff (source -> target) with compact step output.

    CI smoke flavor. Designed to be fast and exit-code-shaped: each step
    prints ``✓`` on success, the final result is a structured JSON
    payload. Use this in CI to confirm the pool-handoff path is not
    regressed (e.g. after a refactor of ``BasePool.execute_task``).

    For the operator-facing triple composition (pool + worker + terminal
    adapter), use ``mahavishnu demo workflow-pool-worker-terminal``. For the
    engine-leg-then-worker-leg composition (Prefect -> terminal worker), use
    ``mahavishnu demo workflow-engine-and-worker``.
    """
    failures = _check_workflow_multi_pool_handoff_preconditions(
        source_pool=source_pool,
        target_pool=target_pool,
    )
    if failures:
        typer.echo("Precondition failure(s):", err=True)
        for failure in failures:
            typer.echo(f"  - {failure}", err=True)
        raise typer.Exit(code=1)

    typer.echo(f"Workflow: {source_pool} -> {target_pool} pool handoff")

    try:
        result = run_sync(
            asyncio.wait_for(
                _run_workflow_multi_pool_handoff_demo(
                    source_pool=source_pool,
                    target_pool=target_pool,
                    prompt=prompt,
                    keep=keep,
                ),
                timeout=timeout,
            )
        )
    except TimeoutError:
        typer.echo(f"Timed out after {timeout}s", err=True)
        raise typer.Exit(code=2) from None

    typer.echo("\nWorkflow result:")
    typer.echo(json.dumps(result, indent=2, default=str))


# ----------------------------------------------------------------------------
# workflow-terminal-adapter-swap — Doc reference: same task, two terminal adapters
# ----------------------------------------------------------------------------


def _check_workflow_terminal_adapter_swap_preconditions(
    *,
    adapter_a: str,
    adapter_b: str,
    pool_name_a: str = "demo-aswap-adapter_a",
    pool_name_b: str = "demo-aswap-adapter_b",
    tmux_which: Callable[[str], str | None] | None = None,
    exists: Callable[[Path], bool] | None = None,
    home: Path | None = None,
) -> list[str]:
    """Verify both terminal adapters are usable.

    Probes (injectable for tests):

    - ``adapter_a == 'tmux'`` or ``adapter_b == 'tmux'`` requires the tmux binary.
    - ``adapter == 'mock'`` always passes.
    - Same-name + same-name is rejected (swap is meaningless).
    - Shepherd workspace markers at the resolved writable roots for
      each pool. Without an initialized ``<workspace>/.vcscore``,
      each ``pool.start()`` fails fail-closed with ``MHV-312`` —
      surfaced here so the operator sees a clear "run sp init first"
      message instead of two stack traces.
    """
    tmux_lookup = tmux_which or shutil.which
    failures: list[str] = []
    for label, name in (("adapter-a", adapter_a), ("adapter-b", adapter_b)):
        if name not in ("mock", "tmux"):
            failures.append(
                f"{label}={name!r} is not supported. Supported: 'mock', 'tmux'."
            )
    if (adapter_a == "tmux" or adapter_b == "tmux") and not tmux_lookup("tmux"):
        failures.append(
            "tmux binary not on PATH (required when either adapter is 'tmux')"
        )
    if adapter_a == adapter_b:
        failures.append(
            f"adapter-a and adapter-b are both {adapter_a!r} — "
            f"swap requires two different adapters."
        )
    for pool_name in (pool_name_a, pool_name_b):
        workspace = _expected_shepherd_workspace_path(pool_name, home=home)
        failures.extend(_check_shepherd_workspace(workspace, exists=exists))
    return failures


async def _run_workflow_terminal_adapter_swap_demo(
    *,
    prompt: str,
    adapter_a: str,
    adapter_b: str,
    keep: bool,
) -> dict[str, object]:
    """Run the same prompt through adapter-a then adapter-b; compare.

    This swaps the **terminal** adapter (mock <-> tmux), not an engine
    adapter — hence the explicit ``terminal-`` in the command name. The pool
    is constructed with adapter-a, dispatches the task, stops; then
    re-constructed with adapter-b for the second run. Output is side-by-side:
    each run's status, duration, and output preview are returned under their
    own key so an operator can compare behavior.
    """
    # NOTE: ``MahavishnuPool`` is NOT re-exported by ``mahavishnu.pools``
    # (only ``RunPodPool`` is). Import from the concrete module to
    # avoid an ImportError at runtime.
    from mahavishnu.pools import PoolConfig
    from mahavishnu.pools.mahavishnu_pool import MahavishnuPool
    from mahavishnu.terminal.manager import TerminalManager

    workflow_id = _mint_demo_workflow_id()
    started = time.monotonic()
    runs: dict[str, dict[str, object]] = {}
    for label, adapter_name in (("adapter_a", adapter_a), ("adapter_b", adapter_b)):
        typer.echo(f"  → running with {label}={adapter_name}")
        terminal_adapter = _build_terminal_adapter(adapter_name)
        terminal_manager = TerminalManager(adapter=terminal_adapter)
        pool = MahavishnuPool(
            config=PoolConfig(
                name=f"demo-aswap-{label}",
                pool_type="mahavishnu",
                min_workers=1,
                max_workers=1,
            ),
            terminal_manager=terminal_manager,
        )
        pool_id = await pool.start()
        try:
            result = await pool.execute_task(
                {
                    **_task_payload("mahavishnu", prompt),
                    "workflow_id": workflow_id,
                }
            )
        finally:
            if not keep:
                await pool.stop()
        runs[label] = {
            "adapter": adapter_name,
            "pool_id": pool_id,
            "status": result.get("status"),
            "duration": result.get("duration"),
            "output_preview": _truncate(result.get("output"), max_chars=200),
        }
    statuses = [run.get("status") for run in runs.values()]
    overall = (
        "completed"
        if all(status == "completed" for status in statuses)
        else next((s for s in statuses if s != "completed"), "failed")
    )
    payload: dict[str, object] = {
        "workflow": "terminal-adapter-swap",
        "workflow_id": workflow_id,
        "execution_id": workflow_id,
        "status": overall,
        "terminal_state": _demo_terminal_state(overall),
        "prompt": prompt,
        **runs,
    }
    _record_demo_pool_workflow(
        workflow_id,
        payload,
        task_class="workflow-terminal-adapter-swap",
        prompt=prompt,
        started_mono=started,
    )
    return payload


@demo_app.command("workflow-terminal-adapter-swap")
def demo_workflow_terminal_adapter_swap(
    adapter_a: str = typer.Option(
        DEFAULT_WORKFLOW_ADAPTER,
        "--adapter-a",
        help="First terminal adapter (mock|tmux).",
    ),
    adapter_b: str = typer.Option(
        DEFAULT_WORKFLOW_ADAPTER_B,
        "--adapter-b",
        help="Second terminal adapter (mock|tmux).",
    ),
    prompt: str = typer.Option(
        "echo 'adapter swap: same prompt, different terminal adapters'",
        "--prompt",
        "-p",
        help="Same prompt dispatched through both adapters for comparison.",
    ),
    keep: bool = typer.Option(
        False, "--keep", help="Leave both pools running after the demo (for debugging)."
    ),
    timeout: int = typer.Option(
        240,
        "--timeout",
        help="Max seconds for both runs (2 * pool start + execute + stop).",
    ),
) -> None:
    """Run the same task with two terminal adapters back-to-back.

    Doc-reference flavor. Demonstrates that the same MahavishnuPool
    substrate can be wired with different terminal adapters without
    changing the dispatch path — useful when writing guides that
    compare terminal adapter behavior, or when debugging a regression
    specific to one terminal adapter. (It is the *terminal* adapter that
    is swapped, never the engine adapter.)

    Returns a side-by-side JSON payload with per-adapter status,
    duration, and output preview.
    """
    failures = _check_workflow_terminal_adapter_swap_preconditions(
        adapter_a=adapter_a,
        adapter_b=adapter_b,
    )
    if failures:
        typer.echo("Precondition failure(s):", err=True)
        for failure in failures:
            typer.echo(f"  - {failure}", err=True)
        raise typer.Exit(code=1)

    typer.echo(f"Workflow: adapter swap ({adapter_a} vs {adapter_b})")
    typer.echo(f"Prompt:   {prompt}")

    try:
        result = run_sync(
            asyncio.wait_for(
                _run_workflow_terminal_adapter_swap_demo(
                    prompt=prompt,
                    adapter_a=adapter_a,
                    adapter_b=adapter_b,
                    keep=keep,
                ),
                timeout=timeout,
            )
        )
    except TimeoutError:
        typer.echo(f"Timed out after {timeout}s", err=True)
        raise typer.Exit(code=2) from None

    typer.echo("\nWorkflow result (side-by-side):")
    typer.echo(json.dumps(result, indent=2, default=str))


# ----------------------------------------------------------------------------
# workflow-pi-cascade — CI smoke: single PiPool, 2-turn cascade
# ----------------------------------------------------------------------------


def _check_workflow_pi_cascade_preconditions(
    *,
    npx_which: Callable[[str], str | None] | None = None,
) -> list[str]:
    """Verify the PiPool substrate can spawn its npx subprocess.

    PiPool is the only pool in the demo set that does NOT use
    Shepherd — it spawns ``npx @earendil-works/pi-coding-agent``
    as a one-shot CLI invocation. So no Shepherd workspace check
    is needed (the pool doesn't resolve a ``writable_root``), and
    ``npx`` is the only binary prerequisite.
    """
    which = npx_which or shutil.which
    failures: list[str] = []
    if not which("npx"):
        failures.append(
            "npx binary not on PATH (PiPool spawns npx @earendil-works/"
            "pi-coding-agent). Install Node.js 18+ and ensure npx is reachable."
        )
    return failures


async def _run_workflow_pi_cascade_demo(
    *,
    prompt: str,
    followup: str,
    keep: bool,
) -> dict[str, object]:
    """Run a single PiPool through a 2-turn cascade: turn 1's result feeds turn 2.

    PiPool has a fixed ``max_workers=1`` (rejects ``scale(n>1)``), so a
    "cascade" here means "two sequential dispatches, each a fresh
    subprocess" — turn 1's output is folded into turn 2's prompt as
    context. This showcases PiPool's multi-turn agent capability,
    which is its real-world use case (the other pool demos all do
    single-dispatch).

    CI-smoke flavor: compact ✓/✗ per stage, no Shepherd prerequisite,
    runnable in any dev shell with ``npx`` installed.
    """
    from mahavishnu.pools import PoolConfig
    from mahavishnu.pools.pi_pool import PiPool

    workflow_id = _mint_demo_workflow_id()
    started = time.monotonic()
    pool = PiPool(
        config=PoolConfig(
            name="demo-pi-cascade",
            pool_type="pi",
            min_workers=1,
            max_workers=1,
        )
    )
    with _pi_scratch_workspace("demo-pi-cascade"):
        pool_id = await pool.start()
        try:
            typer.echo(f"  ✓ pi pool started: {pool_id}")
            turn1_result = await pool.execute_task(
                {
                    "prompt": prompt,
                    "timeout": PI_TASK_TIMEOUT_SECONDS,
                    "workflow_id": workflow_id,
                }
            )
            typer.echo(f"  ✓ turn 1 complete: status={turn1_result.get('status')}")
            cascade_prompt = f"received from previous turn: {turn1_result.get('output', '')}\n\n{followup}"
            turn2_result = await pool.execute_task(
                {
                    "prompt": cascade_prompt,
                    "timeout": PI_TASK_TIMEOUT_SECONDS,
                    "workflow_id": workflow_id,
                }
            )
            typer.echo(f"  ✓ turn 2 complete: status={turn2_result.get('status')}")
        finally:
            if not keep:
                await pool.stop()
                typer.echo("  ✓ pi pool stopped")
    statuses = [turn1_result.get("status"), turn2_result.get("status")]
    overall = (
        "completed"
        if all(status == "completed" for status in statuses)
        else next((s for s in statuses if s != "completed"), "failed")
    )
    payload = {
        "workflow": "pi-cascade",
        "workflow_id": workflow_id,
        "execution_id": workflow_id,
        "status": overall,
        "terminal_state": _demo_terminal_state(overall),
        "pool_id": pool_id,
        "pool_type": "pi",
        "turns": [
            {
                "prompt": prompt,
                "status": turn1_result.get("status"),
                "duration": turn1_result.get("duration"),
                "output_preview": _truncate(turn1_result.get("output"), max_chars=200),
            },
            {
                "prompt": cascade_prompt,
                "status": turn2_result.get("status"),
                "duration": turn2_result.get("duration"),
                "output_preview": _truncate(turn2_result.get("output"), max_chars=200),
            },
        ],
    }
    _record_demo_pool_workflow(
        workflow_id,
        payload,
        task_class="workflow-pi-cascade",
        prompt=prompt,
        started_mono=started,
    )
    return payload


@demo_app.command("workflow-pi-cascade")
def demo_workflow_pi_cascade(
    prompt: str = typer.Option(
        "what is 2+2?",
        "--prompt",
        "-p",
        help="First-turn prompt dispatched to PiPool.",
    ),
    followup: str = typer.Option(
        "explain the previous answer in one sentence.",
        "--followup",
        help="Second-turn prompt. Turn-1 result is prepended as context.",
    ),
    keep: bool = typer.Option(
        False,
        "--keep",
        help="Leave the pi pool running after the demo (for debugging).",
    ),
    timeout: int = typer.Option(
        180,
        "--timeout",
        help="Max seconds for both turns + start + stop. Each turn is a full "
        "pi-coding-agent invocation.",
    ),
) -> None:
    """Run a single PiPool through a 2-turn cascade (turn 1's result feeds turn 2).

    CI-smoke flavor. Distinct from the existing 3 workflow demos in
    shape: it uses a single pool, but exercises PiPool's
    multi-turn-agent capability (the only pool in the demo set that
    supports it). The cascade is a sequential pair of dispatches
    against the same long-lived subprocess — turn 1's output is
    folded into turn 2's prompt as context.

    Runnable in any dev shell with ``npx`` on PATH (no Shepherd
    workspace prerequisite — PiPool doesn't use one).
    """
    failures = _check_workflow_pi_cascade_preconditions()
    if failures:
        typer.echo("Precondition failure(s):", err=True)
        for failure in failures:
            typer.echo(f"  - {failure}", err=True)
        raise typer.Exit(code=1)

    typer.echo("Workflow: pi cascade (2 turns on the same pool)")
    typer.echo(f"Turn 1:  {prompt}")
    typer.echo(f"Turn 2:  {followup}")

    try:
        result = run_sync(
            asyncio.wait_for(
                _run_workflow_pi_cascade_demo(
                    prompt=prompt,
                    followup=followup,
                    keep=keep,
                ),
                timeout=timeout,
            )
        )
    except TimeoutError:
        typer.echo(f"Timed out after {timeout}s", err=True)
        raise typer.Exit(code=2) from None

    typer.echo("\nWorkflow result:")
    typer.echo(json.dumps(result, indent=2, default=str))


# ----------------------------------------------------------------------------
# workflow-pi-then-local — Doc reference: PiPool → MahavishnuPool handoff
# ----------------------------------------------------------------------------


def _check_workflow_pi_then_local_preconditions(
    *,
    npx_which: Callable[[str], str | None] | None = None,
    exists: Callable[[Path], bool] | None = None,
    home: Path | None = None,
    pool_name_local: str = "seq-local-mahavishnu",
) -> list[str]:
    """Verify PiPool's npx substrate AND the local pool's Shepherd workspace.

    - PiPool half: npx on PATH (the only binary prereq for the
      ``npx @earendil-works/pi-coding-agent`` CLI invocation).
    - MahavishnuPool half: Shepherd workspace at
      ``~/.local/state/mahavishnu/worktrees/<pool_name_local>/workspace``
      must be initialized (``.vcscore`` marker present). Without it,
      the local pool's ``start()`` fails fail-closed with ``MHV-312``.
      The sequence executor names a pool lane stage's pool
      ``seq-<stage_name>-<engine>``, so the local stage's pool is
      ``seq-local-mahavishnu``.

    Probes (all injectable for tests).
    """
    which = npx_which or shutil.which
    failures: list[str] = []
    if not which("npx"):
        failures.append("npx binary not on PATH (PiPool half; install Node.js 18+).")
    workspace = _expected_shepherd_workspace_path(pool_name_local, home=home)
    failures.extend(_check_shepherd_workspace(workspace, exists=exists))
    return failures


async def _run_workflow_pi_then_local_demo(
    *,
    pi_prompt: str,
    local_prompt: str,
    app: Any | None = None,
) -> dict[str, object]:
    """Run PiPool, then hand the result to MahavishnuPool through the sequence executor.

    Two stages of one :class:`~mahavishnu.core.workflow_sequence.WorkflowSequence`
    executed by ``app.execute_workflow_sequence`` — the Phase 6 composition
    executor, not demo-local prompt splicing. The ``pi`` stage generates; the
    ``mahavishnu`` stage receives the pi stage's output folded in as
    delimited, size-capped quoted derived input and runs it in the local
    Shepherd-backed pool. Both stages share one workflow id, one trace id and
    one span tree; a stage that produces no output fails and the later stage
    does not run.

    The pool-lane dispatchers live in ``engines/emit_node_dispatch.py``
    (``pi`` / ``mahavishnu``) and wrap the derived prompt for the Shepherd
    backend's command contract with ``shlex.quote`` inside an allowlisted
    ``echo``, so derived text is data, never shell syntax.

    Demo-recipe flavor (paired with ``docs/cookbook/workflows.md`` recipe 1).
    Requires the Shepherd workspace ``seq-local-mahavishnu/workspace`` to be
    initialized for the local stage — the precondition surfaces that with an
    ``sp init`` hint.
    """
    from mahavishnu.core.workflow_sequence import SequenceStage, WorkflowSequence

    if app is None:
        from mahavishnu.core.app import MahavishnuApp

        app = MahavishnuApp()

    sequence = WorkflowSequence(
        name="pi-then-local",
        stages=(
            SequenceStage(
                name="pi",
                adapter="pi",
                prompt=pi_prompt,
                timeout_seconds=PI_TASK_TIMEOUT_SECONDS,
            ),
            SequenceStage(
                name="local",
                adapter="mahavishnu",
                prompt=local_prompt,
                timeout_seconds=PI_TASK_TIMEOUT_SECONDS,
            ),
        ),
    )
    result = await app.execute_workflow_sequence(sequence)
    total = int(result.get("stage_count") or len(sequence.stages))
    for stage in result.get("stages", []):
        _emit_workflow_stage(
            int(stage.get("stage_index") or 0) + 1,
            total,
            f"stage {stage.get('stage')} ({stage.get('adapter')}) "
            f"status={stage.get('status')}",
        )
    return {
        "workflow": "pi-then-local",
        "workflow_id": result.get("workflow_id"),
        "execution_id": result.get("execution_id") or result.get("workflow_id"),
        "status": result.get("status"),
        "terminal_state": result.get("terminal_state"),
        "trace_id": result.get("trace_id"),
        "stage_index": result.get("stage_index"),
        "stage_count": total,
        "stages": result.get("stages"),
        "span_tree": result.get("span_tree"),
        "envelope_ids": result.get("envelope_ids"),
        "error": result.get("error"),
        "results": result.get("results"),
    }


@demo_app.command("workflow-pi-then-local")
def demo_workflow_pi_then_local(
    pi_prompt: str = typer.Option(
        "write a hello-world function in Python",
        "--pi-prompt",
        help="Prompt dispatched to PiPool first (the 'generate' step).",
    ),
    local_prompt: str = typer.Option(
        "test it and report the result",
        "--local-prompt",
        help="Prompt dispatched to the local pool (the 'execute' step).",
    ),
    timeout: int = typer.Option(
        240,
        "--timeout",
        help="Max seconds for the 2-pool handoff. Must exceed the pi task budget "
        f"({PI_TASK_TIMEOUT_SECONDS}s) plus both pool start/stop cycles.",
    ),
) -> None:
    """Run PiPool, then hand the result to MahavishnuPool for follow-up.

    Doc-reference flavor. One linear :class:`WorkflowSequence` of two stages
    (``pi`` -> ``mahavishnu``) executed by the Phase 6 sequence executor: one
    workflow id, one trace id, one span tree, and a failed stage aborts the
    sequence. PiPool's output is folded into the local stage's prompt as
    delimited, quoted derived input.

    Paired with ``docs/cookbook/workflows.md`` recipe 1.

    Prerequisites: ``npx`` on PATH AND a Shepherd workspace at
    ``~/.local/state/mahavishnu/worktrees/seq-local-mahavishnu/workspace``
    (run ``sp init`` there first if the precondition surfaces it).
    """
    failures = _check_workflow_pi_then_local_preconditions()
    if failures:
        typer.echo("Precondition failure(s):", err=True)
        for failure in failures:
            typer.echo(f"  - {failure}", err=True)
        raise typer.Exit(code=1)

    typer.echo("Workflow: pi pool -> local pool handoff")
    typer.echo(f"Pi prompt:    {pi_prompt}")
    typer.echo(f"Local prompt: {local_prompt}")

    try:
        result = run_sync(
            asyncio.wait_for(
                _run_workflow_pi_then_local_demo(
                    pi_prompt=pi_prompt,
                    local_prompt=local_prompt,
                ),
                timeout=timeout,
            )
        )
    except TimeoutError:
        typer.echo(f"Timed out after {timeout}s", err=True)
        raise typer.Exit(code=2) from None

    typer.echo("\nWorkflow result:")
    typer.echo(json.dumps(result, indent=2, default=str))


# ----------------------------------------------------------------------------
# workflow-engine-and-worker — Phase 6 composition (engine leg -> worker leg)
# ----------------------------------------------------------------------------

#: The forward one-shot worker for the worker leg; transitional Claude Code is
#: the configured fallback until the pilot agrees on Pax.
DEFAULT_ENGINE_WORKER_WORKER_TYPE = "terminal-pax"

#: Worker type -> the CLI binary that must be on PATH for it to launch.
_ENGINE_WORKER_BINARIES: dict[str, str] = {
    "terminal-pax": "pydantic-ai-pax",
    "terminal-claude": "claude",
}

#: Engine adapters the composition demo can use for its first leg.
_ENGINE_WORKER_ENGINE_ADAPTERS = ("prefect",)


def _check_workflow_engine_and_worker_preconditions(
    *,
    engine_adapter: str = "prefect",
    worker_type: str = DEFAULT_ENGINE_WORKER_WORKER_TYPE,
    settings_getter: Callable[[], Any] | None = None,
    http_probe: Callable[..., Any] | None = None,
    post_probe: Callable[..., Any] | None = None,
    which: Callable[[str], str | None] | None = None,
    timeout: float = DEFAULT_PRECONDITION_TIMEOUT,
) -> list[str]:
    """Return human-readable precondition failures (empty list = pass).

    Probes (injectable for tests):

    - ``tmux`` on PATH (the worker leg's terminal manager);
    - the worker CLI binary for ``worker_type`` (Pax or transitional Claude);
    - for the Prefect engine leg, the Prefect preconditions (server +
      work pool).
    """
    which = which or shutil.which
    failures: list[str] = []
    if not which("tmux"):
        failures.append(
            "tmux binary not on PATH (required by the worker terminal manager)"
        )
    binary = _ENGINE_WORKER_BINARIES.get(worker_type)
    if binary is None:
        failures.append(
            f"worker_type {worker_type!r} is not supported. "
            f"Supported: {sorted(_ENGINE_WORKER_BINARIES)}"
        )
    elif not which(binary):
        failures.append(
            f"{binary} binary not on PATH (required for worker_type={worker_type!r})"
        )
    if engine_adapter not in _ENGINE_WORKER_ENGINE_ADAPTERS:
        failures.append(
            f"engine_adapter {engine_adapter!r} is not supported. "
            f"Supported: {list(_ENGINE_WORKER_ENGINE_ADAPTERS)}"
        )
    elif engine_adapter == "prefect":
        failures.extend(
            _check_prefect_preconditions(
                settings_getter=settings_getter,
                http_probe=http_probe,
                post_probe=post_probe,
                which=which,
                timeout=timeout,
            )
        )
    return failures


async def _run_workflow_engine_and_worker_demo(
    *,
    engine_prompt: str,
    worker_prompt: str,
    engine_adapter: str = "prefect",
    worker_type: str = DEFAULT_ENGINE_WORKER_WORKER_TYPE,
    repos: Sequence[str] = (),
    derived_permission_opt_in: bool = False,
    app: Any | None = None,
    timeout_seconds: int = 300,
) -> dict[str, object]:
    """Run an engine leg then a worker leg under one workflow identity.

    Both legs are stages of one :class:`WorkflowSequence` executed by
    ``app.execute_workflow_sequence``: the engine leg (Prefect by default)
    produces output, the worker leg (``terminal-pax`` forward, or
    transitional ``terminal-claude``) receives it as delimited, quoted,
    size-capped derived input, and both persist envelopes under the same
    workflow id, trace id, and span tree.
    """
    from mahavishnu.core.workflow_sequence import SequenceStage, WorkflowSequence

    if app is None:
        from mahavishnu.core.app import MahavishnuApp

        app = MahavishnuApp()

    sequence = WorkflowSequence(
        name="engine-and-worker",
        stages=(
            SequenceStage(
                name="engine",
                adapter=engine_adapter,
                prompt=engine_prompt,
                timeout_seconds=timeout_seconds,
            ),
            SequenceStage(
                name="worker",
                adapter="worker",
                worker_type=worker_type,
                prompt=worker_prompt,
                timeout_seconds=timeout_seconds,
            ),
        ),
    )
    effective_repos = list(repos) or _default_demo_repos()
    result = await app.execute_workflow_sequence(
        sequence,
        repos=effective_repos,
        derived_permission_opt_in=derived_permission_opt_in,
    )
    total = int(result.get("stage_count") or len(sequence.stages))
    for stage in result.get("stages", []):
        _emit_workflow_stage(
            int(stage.get("stage_index") or 0) + 1,
            total,
            f"stage {stage.get('stage')} ({stage.get('adapter')}) "
            f"status={stage.get('status')} derived={stage.get('derived_input')} "
            f"permission={stage.get('permission_mode') or 'default'}",
        )
    return {
        "workflow": "engine-and-worker",
        "workflow_id": result.get("workflow_id"),
        "status": result.get("status"),
        "trace_id": result.get("trace_id"),
        "stage_index": result.get("stage_index"),
        "stage_count": total,
        "stages": result.get("stages"),
        "span_tree": result.get("span_tree"),
        "error": result.get("error"),
    }


@demo_app.command("workflow-engine-and-worker")
def demo_workflow_engine_and_worker(
    engine_prompt: str = typer.Option(
        "Produce a concise implementation task for the worker.",
        "--engine-prompt",
        help="Prompt dispatched to the engine leg (the 'produce a task' step).",
    ),
    worker_prompt: str = typer.Option(
        "Carry out the task described in the quoted input.",
        "--worker-prompt",
        help="Instruction for the worker leg; the engine leg's output is folded in as quoted data.",
    ),
    engine_adapter: str = typer.Option(
        "prefect",
        "--engine-adapter",
        help="Engine adapter for the first leg (supported: prefect).",
    ),
    worker_type: str = typer.Option(
        DEFAULT_ENGINE_WORKER_WORKER_TYPE,
        "--worker-type",
        help="Worker type for the second leg (terminal-pax|terminal-claude).",
    ),
    repos: list[str] = typer.Option(
        [],
        "--repos",
        help="Repos to pass to the composition. Defaults to the Mahavishnu repo itself.",
    ),
    derived_permission_opt_in: bool = typer.Option(
        False,
        "--derived-permission-opt-in",
        help=(
            "Run the derived worker leg with its non-reduced permission mode. "
            "The opt-in is recorded on the stage and its envelope."
        ),
    ),
    timeout: int = typer.Option(
        300,
        "--timeout",
        help="Max seconds for the composition runner's outer guard.",
    ),
) -> None:
    """Run an engine leg and a worker leg as one composed workflow.

    One execution id, one span tree, one envelope namespace across both
    legs: the engine leg (Prefect by default) produces a task, and the
    worker leg (``terminal-pax`` or transitional ``terminal-claude``) runs
    it with the engine leg's output folded in as delimited, size-capped
    quoted input. The derived leg runs with a reduced permission mode
    unless ``--derived-permission-opt-in`` is given.
    """
    failures = _check_workflow_engine_and_worker_preconditions(
        engine_adapter=engine_adapter, worker_type=worker_type
    )
    if failures:
        typer.echo("Precondition failure(s):", err=True)
        for failure in failures:
            typer.echo(f"  - {failure}", err=True)
        raise typer.Exit(code=1)

    typer.echo(f"Workflow: {engine_adapter} engine -> {worker_type} worker")
    typer.echo(f"Engine prompt: {engine_prompt}")
    typer.echo(f"Worker prompt: {worker_prompt}")

    try:
        result = run_sync(
            asyncio.wait_for(
                _run_workflow_engine_and_worker_demo(
                    engine_prompt=engine_prompt,
                    worker_prompt=worker_prompt,
                    engine_adapter=engine_adapter,
                    worker_type=worker_type,
                    repos=repos,
                    derived_permission_opt_in=derived_permission_opt_in,
                ),
                timeout=timeout,
            )
        )
    except TimeoutError:
        typer.echo(f"Timed out after {timeout}s", err=True)
        raise typer.Exit(code=2) from None

    typer.echo("\nWorkflow result:")
    typer.echo(json.dumps(result, indent=2, default=str))


# ============================================================================
# Stubs — 1 mock terminal adapter remains (agno + llamaindex + pydantic_ai
# + crow + hatchet promoted to live implementations above; 5 pool demos
# promoted to live: pool-mahavishnu, pool-session-buddy, pool-runpod,
# pool-runpod-public, pool-pi; 6 workflow demos promoted to live:
# workflow-pool-worker-terminal, workflow-multi-pool-handoff,
# workflow-terminal-adapter-swap, workflow-pi-cascade,
# workflow-pi-then-local, workflow-engine-and-worker; 2 terminal worker
# demos: terminal-pax and its transitional alias terminal-claude)
# ============================================================================


def _emit_stub_notice(name: str, why: bool, implementation_cost: str) -> None:
    if why:
        typer.echo(f"[{name}] implementation cost: {implementation_cost}")
        typer.echo("Plan: ~/.claude/plans/dazzling-waddling-ullman.md")
        raise typer.Exit(code=0)
    typer.echo(
        "not implemented — see docs/plans/2026-10-11-prefect-adapter-bug-fixes-demo-cli-launchd.md"
    )
    raise typer.Exit(code=0)


_STUB_COSTS = {
    "mock": "~25 LOC: in-process adapter (already exists; CLI surface only)",
}


def _stub_command(name: str) -> Callable[[bool], None]:
    """Build a Typer callback factory for ``name``.

    Each callback exposes ``--why-stub`` which prints the implementation
    cost (per the user's decision: stubs are discovery surface, not
    silent failure modes).
    """

    def callback(
        why_stub: bool = typer.Option(
            False, "--why-stub", help="Print implementation cost and exit."
        ),
    ) -> None:
        _emit_stub_notice(name, why=why_stub, implementation_cost=_STUB_COSTS[name])

    return callback


# Register the 1 remaining stub. Live implementations land in follow-up PRs.
for _stub_name in ("mock",):
    _cmd = _stub_command(_stub_name)
    demo_app.command(_stub_name)(_cmd)
del _stub_name, _cmd  # hygiene


# ============================================================================
# demo all — sweep every demo subcommand and report a verdict matrix
# ============================================================================


@dataclass(frozen=True)
class DemoSweepSpec:
    """One row of the ``demo all`` sweep table.

    Attributes:
        name: The demo subcommand name (as registered on ``demo_app``).
        ceiling: Hard wall-clock kill switch for this demo, in seconds.
            This is the harness's backstop -- it is deliberately larger
            than the demo's own ``--timeout`` default so that a demo
            tripping its *own* budget is reported as ``TIMEOUT`` (a
            signal about the demo) rather than being killed silently.
        takes_timeout: Whether the demo exposes its own ``--timeout``
            flag. ``tmux`` and ``mock`` do not.
        nightly: Whether the demo is left out of the default sweep. The
            terminal-worker harness demos launch a real CLI session (the
            harness leg alone is ~115 s), so they belong to a nightly/CI
            job, not a per-commit gate: they run only with
            ``--include-nightly`` or when named explicitly with ``--only``.
    """

    name: str
    ceiling: int
    takes_timeout: bool = True
    nightly: bool = False


#: The sweep table. Order is the operator-facing narrative order: cheap
#: local substrates first, then engines, then pools, then multi-stage
#: workflows. ``ceiling`` values are sized from observed runtimes on a
#: CPU-only host, where ``llama_server`` needs minutes per embedding
#: batch -- the demos' own 120 s defaults are too tight there.
DEMO_SWEEP_SPECS: tuple[DemoSweepSpec, ...] = (
    DemoSweepSpec("tmux", 120, takes_timeout=False),
    DemoSweepSpec("mock", 60, takes_timeout=False),
    DemoSweepSpec("prefect", 420),
    DemoSweepSpec("agno", 600),
    DemoSweepSpec("llamaindex", 1200),
    DemoSweepSpec("pydantic_ai", 1200),
    DemoSweepSpec("crow", 180),
    DemoSweepSpec("hatchet", 420),
    DemoSweepSpec("pool-mahavishnu", 240),
    DemoSweepSpec("pool-session-buddy", 240),
    DemoSweepSpec("pool-runpod-public", 420),
    DemoSweepSpec("pool-runpod", 420),
    DemoSweepSpec("pool-pi", 420),
    DemoSweepSpec("workflow-pool-worker-terminal", 300),
    DemoSweepSpec("workflow-multi-pool-handoff", 300),
    DemoSweepSpec("workflow-terminal-adapter-swap", 360),
    DemoSweepSpec("workflow-pi-cascade", 420),
    DemoSweepSpec("workflow-pi-then-local", 420),
    DemoSweepSpec("workflow-engine-and-worker", 420),
    DemoSweepSpec("terminal-pax", 420, nightly=True),
    DemoSweepSpec("terminal-claude", 420, nightly=True),
)

# Verdicts. ``PRECONDITION`` means the substrate was missing, not that
# the demo is broken -- the demo module already encodes that distinction
# in its exit convention (see ``_classify_sweep_output``).
VERDICT_PASS = "PASS"
VERDICT_PRECONDITION = "PRECONDITION"
VERDICT_TIMEOUT = "TIMEOUT"
VERDICT_ERROR = "ERROR"
VERDICT_PARTIAL = "PARTIAL"
VERDICT_STUB = "STUB"

#: Statuses a demo's own JSON result may carry that count as success.
_SUCCESS_STATUSES = frozenset(
    {"success", "ok", "completed", "completed_successfully", "healthy"}
)

#: Terminal states that count as success for the Prefect demo, which
#: reports its verdict under ``state`` rather than ``status``.
_SUCCESS_STATES = frozenset({"COMPLETED", "SUCCESS"})

# Line-anchored matchers for the demo module's stderr headers. See
# ``_classify_sweep_output`` for why these are anchored rather than
# plain substring searches.
_PRECONDITION_RE = re.compile(r"^\s*Precondition failure\(s\):", re.MULTILINE)
_TIMEOUT_RE = re.compile(r"^\s*Timed out after \d+s", re.MULTILINE)
_STUB_RE = re.compile(r"^\s*not implemented\b", re.MULTILINE)

#: Matches the demos' result headers -- ``Agno demo result:``,
#: ``Workflow result:``, ``MahavishnuPool demo result:``, and friends.
_RESULT_HEADER_RE = re.compile(r"^\s*\S[^\n:]*result:\s*$", re.MULTILINE)


def _collect_statuses(payload: Any) -> list[str]:
    """Collect every ``status`` string in a result payload, nested included.

    The workflow demos report per-stage verdicts in nested dicts
    (``{"pi": {"status": "timeout"}, "local": {"status": "completed"}}``)
    and carry no top-level ``status`` at all, so a top-level-only check
    would score a half-failed workflow as a pass.
    """
    found: list[str] = []
    if isinstance(payload, dict):
        for key, value in payload.items():
            if key == "status" and isinstance(value, str):
                found.append(value.lower())
            else:
                found.extend(_collect_statuses(value))
    elif isinstance(payload, list):
        for item in payload:
            found.extend(_collect_statuses(item))
    return found


def _extract_demo_payload(output: str) -> dict[str, Any] | None:
    """Return the result JSON object a demo printed, if any.

    The demos print a header line (``... demo result:``, ``Workflow
    result:``) followed by ``json.dumps(result, indent=2)``.

    The JSON is parsed with ``raw_decode`` over the whole remaining
    text rather than line-by-line, because ``indent=2`` spreads the
    object across many lines and a line-oriented scan would only ever
    see the opening brace.
    """
    decoder = json.JSONDecoder()
    for match in _RESULT_HEADER_RE.finditer(output):
        tail = output[match.end() :].lstrip()
        if not tail.startswith("{"):
            continue
        try:
            payload, _ = decoder.raw_decode(tail)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            return payload
    return None


def _extract_demo_status(output: str) -> str | None:
    """Return the ``status`` field from a demo's printed result JSON.

    Reading the status out of it catches the *false success* case -- the
    LlamaIndex and Hatchet adapters return a top-level ``status`` of
    ``completed``/``unhealthy`` even when every repo failed underneath.
    """
    payload = _extract_demo_payload(output)
    if payload is None:
        return None
    status = payload.get("status")
    return status.lower() if isinstance(status, str) else None


def _classify_sweep_output(output: str, returncode: int) -> str:
    """Classify one demo's combined stdout+stderr into a verdict.

    The demo module already distinguishes its failure modes through a
    stderr header plus an exit code, so the sweep reads that convention
    rather than re-deriving it:

    - ``Precondition failure(s):`` + exit 1 -> missing infra or config
    - ``Timed out after Ns`` + exit 2      -> the demo's own budget expired
    - a bare traceback + exit 1           -> a defect in the demo
    - exit 0                              -> the demo reached its success path

    The header match is **line-anchored**, not a substring match. Rich's
    traceback renderer prints the offending source line inside a panel
    (``| 510 |   |   typer.echo(f"Timed out after {timeout}s ...``) --
    a substring search for ``Timed out after`` therefore fires on the
    *source* of the timeout branch and mislabels a crash as a timeout.
    """
    if _PRECONDITION_RE.search(output):
        return VERDICT_PRECONDITION
    if _TIMEOUT_RE.search(output):
        return VERDICT_TIMEOUT
    if _STUB_RE.search(output):
        return VERDICT_STUB
    if returncode != 0:
        return VERDICT_ERROR
    payload = _extract_demo_payload(output)
    if payload is not None:
        # The Prefect demo reports its verdict as ``state`` rather than
        # ``status`` ("COMPLETED" / "CRASHED" / "FAILED").
        prefect_state = payload.get("state")
        if (
            isinstance(prefect_state, str)
            and prefect_state.upper() not in _SUCCESS_STATES
        ):
            return VERDICT_ERROR
        statuses = _collect_statuses(payload)
        if any(status not in _SUCCESS_STATUSES for status in statuses):
            return VERDICT_ERROR
        failures = payload.get("failure_count")
        successes = payload.get("success_count")
        if isinstance(failures, int) and failures > 0:
            # The engine adapters report a top-level ``completed`` even
            # when every repo failed underneath. The per-repo counters
            # are the honest signal.
            if successes == 0:
                return VERDICT_ERROR
            return VERDICT_PARTIAL
    return VERDICT_PASS


def _decode_timeout_output(raw: str | bytes | None) -> str:
    """Normalize ``TimeoutExpired`` output to text.

    ``subprocess.TimeoutExpired.stdout``/``.stderr`` are ``bytes`` even
    when the parent was opened with ``text=True`` on some platforms --
    the captured buffers are what the child had flushed at kill time.
    """
    if raw is None:
        return ""
    if isinstance(raw, bytes):
        return raw.decode("utf-8", "replace")
    return raw


def _sweep_argv(spec: DemoSweepSpec, demo_timeout: int) -> list[str]:
    """Build the argv for one demo subprocess.

    Uses ``sys.executable -m mahavishnu`` rather than the ``mahavishnu``
    console script so the sweep runs against the *same* interpreter that
    is running the sweep -- no PATH lookup, no risk of hitting a
    different venv's entry point.
    """
    argv = [sys.executable, "-m", "mahavishnu", "demo", spec.name]
    if demo_timeout and spec.takes_timeout:
        argv += ["--timeout", str(demo_timeout)]
    return argv


def _write_sweep_log(path: Path, content: str) -> None:
    """Write a sweep log file securely.

    The sweep writes into a shared temp directory, and a demo's output
    can carry prompt text, tool output, and error payloads.

    The write goes to a freshly created temporary file in the same
    directory (``mkstemp`` creates with ``O_CREAT | O_EXCL`` and mode
    0600, so it can never be a pre-existing file or a symlink), and
    that file is then moved onto the destination with ``os.replace``.
    Rename semantics replace a symlink at the destination *itself*
    rather than following it, so a pre-planted symlink cannot redirect
    the write -- and the move is atomic, so no reader ever sees a
    half-written log.

    Permissions are applied to the open descriptor with ``fchmod``
    rather than to the path afterwards: a path-based ``chmod`` would
    follow a symlink and leaves a window between the write and the
    permission change.
    """
    fd, tmp_name = tempfile.mkstemp(
        prefix=".mahavishnu-demo-log-", dir=str(path.parent)
    )
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            Path(tmp_name).unlink()
        except OSError:
            pass
        raise


def _run_sweep_demo(
    spec: DemoSweepSpec,
    *,
    demo_timeout: int,
    log_dir: Path,
) -> dict[str, Any]:
    """Run one demo in an isolated subprocess and collect its verdict.

    Subprocess isolation is deliberate: a demo that raises an uncaught
    exception must not abort the sweep, and several demos spawn
    long-lived subprocesses (tmux panes, ``npx pi-coding-agent``) that
    are cleaned up by the demo itself only on its own happy path.
    """
    argv = _sweep_argv(spec, demo_timeout)
    ceiling = spec.ceiling
    if demo_timeout:
        ceiling = max(ceiling, demo_timeout + 120)
    started = time.monotonic()
    timed_out = False
    try:
        completed = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=ceiling,
            check=False,
            cwd=str(Path.cwd()),
        )
        output = completed.stdout + completed.stderr
        returncode = completed.returncode
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        returncode = -1
        output = _decode_timeout_output(exc.stdout) + _decode_timeout_output(exc.stderr)
        output += f"\n[sweep] hard ceiling {ceiling}s reached -- process killed\n"
    duration = round(time.monotonic() - started, 1)

    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"{spec.name}.log"
    _write_sweep_log(log_path, output)

    verdict = (
        VERDICT_TIMEOUT if timed_out else _classify_sweep_output(output, returncode)
    )
    return {
        "name": spec.name,
        "verdict": verdict,
        "exit_code": returncode,
        "duration_s": duration,
        "timed_out": timed_out,
        "log": str(log_path),
        "status": _extract_demo_status(output),
        "tail": output[-1200:],
    }


def _select_sweep_specs(
    only: Sequence[str],
    skip: Sequence[str],
    *,
    include_nightly: bool = False,
) -> list[DemoSweepSpec]:
    """Resolve the ``--only`` / ``--skip`` filters against the sweep table.

    Demos marked ``nightly`` are excluded from the default sweep; naming one
    explicitly with ``--only`` still runs it, and ``include_nightly`` adds
    them all back.
    """
    known = {spec.name for spec in DEMO_SWEEP_SPECS}
    unknown = (set(only) | set(skip)) - known
    if unknown:
        raise typer.BadParameter(
            f"unknown demo(s): {', '.join(sorted(unknown))}. "
            f"Known demos: {', '.join(sorted(known))}"
        )
    only_set = set(only)
    skip_set = set(skip)
    return [
        spec
        for spec in DEMO_SWEEP_SPECS
        if (not only_set or spec.name in only_set)
        and spec.name not in skip_set
        and (include_nightly or not spec.nightly or spec.name in only_set)
    ]


def _print_sweep_summary(rows: Sequence[dict[str, Any]]) -> None:
    """Print the verdict matrix as an aligned table."""
    typer.echo("")
    typer.echo("=== demo all — verdict matrix ===")
    width = max((len(row["name"]) for row in rows), default=10)
    for row in rows:
        typer.echo(
            f"  {row['name']:<{width}}  {row['verdict']:<13} "
            f"exit={row['exit_code']:<3} {row['duration_s']:>7}s"
        )
    failures = [
        row for row in rows if row["verdict"] not in (VERDICT_PASS, VERDICT_STUB)
    ]
    typer.echo("")
    typer.echo(f"{len(rows) - len(failures)}/{len(rows)} passed")
    if failures:
        typer.echo("")
        typer.echo("Failures (logs under the --log-dir):")
        for row in failures:
            typer.echo(f"  - {row['name']}: {row['verdict']} (exit={row['exit_code']})")
            typer.echo(
                f"      {row['tail'].strip().splitlines()[-1][:160] if row['tail'].strip() else ''}"
            )


@demo_app.command("all")
def demo_all(
    only: list[str] = typer.Option(
        [],
        "--only",
        help="Run only these demos (repeatable).",
    ),
    skip: list[str] = typer.Option(
        [],
        "--skip",
        help="Skip these demos (repeatable).",
    ),
    timeout: int = typer.Option(
        0,
        "--timeout",
        help="Override each demo's own --timeout budget in seconds (0 = shipped default).",
    ),
    log_dir: Path = typer.Option(
        None,
        "--log-dir",
        help="Directory for per-demo logs (default: a temp dir under the system temp root).",
    ),
    json_output: bool = typer.Option(
        False,
        "--json",
        help="Emit machine-readable JSON instead of the verdict table.",
    ),
    include_nightly: bool = typer.Option(
        False,
        "--include-nightly",
        help="Also run the nightly harness demos (terminal-pax, terminal-claude).",
    ),
) -> None:
    """Run every demo subcommand and report a verdict matrix.

    Each demo runs in its own subprocess so that one demo's uncaught
    exception, timeout, or orphaned subprocess cannot take the sweep
    down with it. The verdict for each demo is derived from the exit
    convention the demo module already uses:

    ``PRECONDITION`` means the substrate was missing (start the server);
    ``ERROR`` means the demo itself is broken.
    """
    try:
        specs = _select_sweep_specs(only, skip, include_nightly=include_nightly)
    except typer.BadParameter as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=2) from None

    if not specs:
        typer.echo("no demos selected", err=True)
        raise typer.Exit(code=2)

    resolved_log_dir = (
        Path(log_dir).expanduser()
        if log_dir is not None
        # ``mkdtemp`` creates the directory with mode 0700, so the
        # sweep's logs are not readable by other users on a shared
        # host. A fixed name under the temp root would be world-readable
        # and could be pre-created by another user.
        else Path(tempfile.mkdtemp(prefix="mahavishnu-demo-logs-"))
    )
    typer.echo(f"sweeping {len(specs)} demo(s); logs -> {resolved_log_dir}")

    rows: list[dict[str, Any]] = []
    for spec in specs:
        typer.echo(f"[run ] {spec.name} ...")
        row = _run_sweep_demo(spec, demo_timeout=timeout, log_dir=resolved_log_dir)
        rows.append(row)
        typer.echo(f"[done] {spec.name}: {row['verdict']} ({row['duration_s']}s)")

    if json_output:
        typer.echo(json.dumps(rows, indent=2, default=str))
    else:
        _print_sweep_summary(rows)

    failures = [
        row for row in rows if row["verdict"] not in (VERDICT_PASS, VERDICT_STUB)
    ]
    raise typer.Exit(code=1 if failures else 0)


__all__ = ["demo_app"]
