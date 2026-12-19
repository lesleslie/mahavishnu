#!/usr/bin/env python3
"""SessionStart hook: ensure a default pool exists, and announce the fleet.

Two jobs, one process, one JSON object on stdout:

1. The pool bootstrap, unchanged: call
   ``mcp__mahavishnu__mahavishnu_pool_bootstrap`` over MCP so a default
   pool exists when none are running.
2. The fleet banner: read the fleet's component health and the pool
   counts, and render them as the ``systemMessage`` sibling of the
   existing ``hookSpecificOutput``.

The component health comes from the mahavishnu server's own report
first: ``mahavishnu_ecosystem_status``, read on the same MCP session as
the bootstrap and the pool counts, under a bounded per-section budget.
That is the cheap source -- it needs no settings load, so it costs the
session start about a second.

The DIRECT probe -- the same ``EcosystemStatusService`` the
``mahavishnu_ecosystem_status`` tool uses, over the same ``services:``
config block -- is the FALLBACK. It runs only when the server could not
report the fleet, which is exactly the case it exists for: the
Mahavishnu MCP server is down, and the operator most needs to know that
it is. It is also the expensive path, because it pays for the settings
load, so it must not sit on the common path.

The pool counts come from ``mahavishnu_pool_health``'s ``pool_summary``,
read on that same session -- never from the bootstrap's
``pools_active_after``, which is inferred arithmetic rather than a
measurement.

One session carries all three reads, and the direct probe is a separate
background job that is only started if the session could not answer.

stdout carries exactly one JSON object; every diagnostic goes to
stderr; the exit code is 0 on every path, so SessionStart never blocks
the harness.

Diagnostics are bounded on purpose: they name the exception TYPE and
nothing else. An exception message can carry an endpoint, a config
value or a credential, and stderr is still a place an operator pastes
text out of. The banner itself carries no raw error either -- see
``mahavishnu/core/fleet_banner.py``.

Mirrors the pattern of .pax/hooks/jot-session-start.py -- the script
does the actual work (JSON-RPC 2.0 call to the FastMCP server's /mcp
endpoint), then calls handle() for the bridge audit trail. Returns 0
on every path so SessionStart never blocks the harness.

# req: REQ-FLEETHOOK-002, REQ-FLEETHOOK-007 -- the banner sibling key
# names the active pools and their worker counts, and every reading it
# makes is bounded so it cannot hold the first prompt.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
import threading
import time
from typing import TYPE_CHECKING, Any, NamedTuple

# Pax: this hook lives in <repo>/.pax/hooks/, so the repo root comes from the
# script's own location (Pax sets no CLAUDE_PROJECT_DIR).
PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_DIR not in sys.path:
    sys.path.insert(0, PROJECT_DIR)

import httpx

# Wire-protocol helpers (initialize handshake, SSE parsing, tools/call)
# live in a sibling module. See _bodai_mcp_client.py for the session
# handshake rationale -- without it, FastMCP's streamable-HTTP transport
# returns HTTP 400 "Missing session ID" on every tools/call.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _bodai_mcp_client import call_tool, init_session

from mahavishnu.bodai_hook_bridge import handle
from mahavishnu.core.ecosystem_status import EcosystemStatusService
from mahavishnu.core.fleet_banner import (
    coerce_service_status,
    ordered_components,
    render_banner,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from mahavishnu.core.ecosystem_status import ServiceStatus

EVENT_NAME = "SessionStart"
DEFAULT_MCP_URL = "http://localhost:8680/mcp"
# 1.0s fail-fast: SessionStart is on the critical path. If the MCP server
# is slow on lifespan init, the existing mcp-pre-checkpoint-sync.sh
# MCP pre-checkpoint sync in ~/.config/pydantic-ai-pax/hooks/scripts/ pre-warms the server -- the bootstrap
# itself should never wait.
REQUEST_TIMEOUT_SECONDS = 1.0

#: The MCP session's own budget. The three calls share one session, and
#: each has its own timeout, so without a session budget they could add
#: up to their sum on the session-start path. The health read is the
#: one that gives way: it gets whatever is left of the budget, and
#: nothing at all when the budget is spent.
MCP_SESSION_BUDGET_SECONDS = 7.0

#: The per-section budget the health read asks the server for.
#:
#: The server re-probes the fleet with the ``services:`` block's own
#: timeout -- 5 s per endpoint -- and one component's health does not
#: answer inside that, so an unbounded call costs 5 s on every session
#: start. The tool's own per-section budget bounds it, and the services
#: section publishes each probe as it completes: its deadline cuts the
#: WAIT without cutting the map, so every component is still reported.
MCP_HEALTH_BUDGET_MS = 1500

#: The pool health read gets its own, longer timeout. The bootstrap is
#: a fire-and-forget call that must not wait; the pool read is the
#: banner's data, and a pool manager that takes a moment to answer is
#: a fact about the fleet rather than a failure of the hook. The live
#: server answers it in about 10 ms, so this is a wide safety valve and
#: not an expected wait.
POOL_HEALTH_TIMEOUT_SECONDS = 5.0

#: The shared deadline for the direct fleet probe.
#:
#: The spec's budget is "1.5 s per endpoint; probes run concurrently
#: under one shared deadline". The shared EcosystemStatusService clamps
#: each probe to the section budget less a transport warm-up margin, so
#: a 2500 ms section budget leaves a 1000 ms margin and exactly the
#: spec's 1.5 s per endpoint. The configured endpoints allow 5 s each,
#: which is far too long to hold a session start hostage to.
FLEET_PROBE_SECTION_TIMEOUT_MS = 2500

#: The hard ceiling on the direct probe, the fallback path. The probe's
#: own deadline bounds the probing; what this covers is the settings
#: load that precedes it, and that load is an import cost the hook does
#: not control: it measures 2.7 s on an idle machine and about 6 s when
#: several hooks start at once. The ceiling is generous on purpose -- it
#: exists so a wedged process cannot hold session start forever, and
#: the hook exits 0 either way.
FLEET_PROBE_TIMEOUT_SECONDS = 15.0

#: The failure classes a probe diagnostic may name.
#:
#: A fixed vocabulary, and nothing else. The error behind a probe can
#: carry a url, a hostname, a response fragment or a header value, and
#: a diagnostic that quotes it puts that into the session transcript.
#: Bounding the length does not bound the disclosure, so the message is
#: read to classify it and then discarded; only the class is written.
#:
#: The classes are deliberately coarse: a class is what an operator can
#: act on, and the finer distinction lives in the error the class was
#: derived from -- which stays where it was found.
PROBE_OUTCOME_OK = "ok"
PROBE_OUTCOME_REFUSED = "refused"
PROBE_OUTCOME_TIMEOUT = "timeout"
PROBE_OUTCOME_MALFORMED = "malformed body"
PROBE_OUTCOME_CUT_OFF = "cut off by the deadline"
PROBE_OUTCOME_UNRECOGNISED = "unrecognised status"
PROBE_OUTCOME_FAILED = "probe failed"


class _McpSessionData(NamedTuple):
    """What one MCP session told the hook."""

    bootstrap: dict[str, object] | None = None
    pool_summary: dict[str, Any] | None = None
    services: dict[str, ServiceStatus] | None = None
    read_ms: float = 0.0


class _FleetHealth(NamedTuple):
    """The fleet's health, and where it came from.

    Two sources, and they are not independent readings of the fleet:
    the server runs the same ``EcosystemStatusService`` over the same
    ``services:`` config as the direct probe, so the cheap source is
    taken first and the other is the fallback for when the server
    cannot answer -- which is exactly the case the direct probe exists
    for.
    """

    services: dict[str, ServiceStatus]
    #: The per-service elapsed time, when the source measured each probe
    #: on its own. Empty when the source measured the read as a whole,
    #: which is what the server's report carries.
    elapsed_ms: dict[str, float]
    #: The duration of the whole read.
    read_ms: float


class _TimedStatusService(EcosystemStatusService):
    """The shared status service, with each probe's elapsed time kept.

    The shared service reports a component's own ``latency_ms`` -- what
    the component says about itself -- and not how long the probe took.
    The banner's diagnostics need the second number: "akosha answered in
    1400 ms" and "akosha timed out" are different facts, and nobody
    should have to start a session to tell them apart.

    The override only times the shared probe and records the result. It
    changes nothing about what the probe decides.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.probe_elapsed_ms: dict[str, float] = {}

    async def _probe_service(self, name: str, cfg: dict[str, Any]) -> ServiceStatus:
        started = time.monotonic()
        try:
            return await super()._probe_service(name, cfg)
        finally:
            self.probe_elapsed_ms[name] = (time.monotonic() - started) * 1000.0


class _BackgroundJob:
    """One bounded piece of work, running on its own thread.

    The hook starts both of its readings as background jobs and collects
    them afterwards, so the operator waits for the slower one rather
    than for both.
    """

    def __init__(self, name: str) -> None:
        self.name = name
        self.result: Any = None
        self.done = threading.Event()

    def start(self, work: Callable[[], Any]) -> None:
        """Run ``work`` on a daemon thread."""

        def _runner() -> None:
            try:
                self.result = work()
            finally:
                self.done.set()

        thread = threading.Thread(target=_runner, name=self.name, daemon=True)
        thread.start()

    def collect(self, timeout: float) -> Any:
        """Wait for the job, bounded. Returns None when it did not finish."""
        if not self.done.wait(timeout):
            sys.stderr.write(
                f"Hook output: {self.name} did not finish within {timeout}s\n"
            )
            sys.stderr.flush()
            return None
        return self.result


def _safe_parse_payload() -> dict[str, object]:
    """Parse stdin JSON; return empty dict on any parse failure."""
    try:
        raw = sys.stdin.read()
    except (
        Exception  # noqa: BLE001  # hook handler -- broad catch is the documented contract
    ):
        return {}
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError, ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _read_pool_summary(
    mcp_url: str,
    session_id: str,
) -> dict[str, Any] | None:
    """The banner-ready pool summary, read from the pool health tool.

    The summary is the measurement: the pool count, and per pool the
    name and the worker counts. It carries the same session id as the
    rest of the session -- the id is the session, not the connection.
    """
    try:
        with httpx.Client(timeout=POOL_HEALTH_TIMEOUT_SECONDS) as client:
            health = call_tool(
                client, mcp_url, "mahavishnu_pool_health", session_id, {}
            )
    except (
        Exception  # noqa: BLE001  # hook handler -- broad catch is the documented contract
    ):
        return None
    if not isinstance(health, dict):
        return None
    summary = health.get("pool_summary")
    return summary if isinstance(summary, dict) else None


def _read_health(
    mcp_url: str,
    session_id: str,
    timeout: float,
) -> tuple[dict[str, ServiceStatus] | None, float]:
    """The fleet's health, read from the server's own report.

    Only the services section is asked for, and it is asked for under
    a budget of the caller's choosing: the server re-probes the fleet
    with the ``services:`` block's own 5 s per endpoint, and one
    component's health does not answer inside that, so an unbounded
    call costs 5 s on every session start. The services section
    publishes each probe as it completes, so the budget cuts the WAIT
    without cutting the map: every component is still reported.

    The call carries the same session id as the rest of the session --
    the id is the session, not the connection.

    Args:
        mcp_url: The FastMCP endpoint to talk to.
        session_id: The session to read on.
        timeout: How long the client waits for the report.

    Returns:
        The services map (or None), and how long the read took.
    """
    started = time.monotonic()
    try:
        with httpx.Client(timeout=timeout) as client:
            report = call_tool(
                client,
                mcp_url,
                "mahavishnu_ecosystem_status",
                session_id,
                {
                    "sections": ["services"],
                    "timeout_per_section_ms": MCP_HEALTH_BUDGET_MS,
                },
            )
    except (
        Exception  # noqa: BLE001  # hook handler -- broad catch is the documented contract
    ):
        return None, (time.monotonic() - started) * 1000.0
    read_ms = (time.monotonic() - started) * 1000.0
    if not isinstance(report, dict):
        return None, read_ms
    services = report.get("services")
    if not isinstance(services, dict):
        return None, read_ms
    healthy = {
        str(name): coerce_service_status(raw)
        for name, raw in services.items()
        if isinstance(raw, dict)
    }
    return (healthy or None), read_ms


def _run_mcp_session(mcp_url: str) -> _McpSessionData:
    """Open ONE MCP session and read everything the hook needs from it.

    The bootstrap runs first: it may spawn the default pool, and the
    pool counts are only true after it has.

    Args:
        mcp_url: The FastMCP endpoint to talk to.

    Returns:
        The bootstrap result, the pool summary, and the fleet's health
        as the server reports it. Every part is optional -- an
        unreachable server yields an empty result, not an error.
    """
    deadline = time.monotonic() + MCP_SESSION_BUDGET_SECONDS
    bootstrap: object = None
    pool_summary: dict[str, Any] | None = None
    services: dict[str, ServiceStatus] | None = None
    read_ms = 0.0
    try:
        with httpx.Client(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            session_id = init_session(client, mcp_url)
            if session_id is None:
                return _McpSessionData()
            bootstrap = call_tool(
                client, mcp_url, "mahavishnu_pool_bootstrap", session_id, {}
            )
            pool_summary = _read_pool_summary(mcp_url, session_id)
            remaining = deadline - time.monotonic()
            if remaining > 0:
                services, read_ms = _read_health(mcp_url, session_id, remaining)
    except (
        Exception  # noqa: BLE001  # hook handler -- broad catch is the documented contract
    ) as exc:
        sys.stderr.write(
            f"Hook output: pool_bootstrap call failed ({type(exc).__name__})\n"
        )
        sys.stderr.flush()
        return _McpSessionData()
    return _McpSessionData(
        bootstrap=bootstrap if isinstance(bootstrap, dict) else None,
        pool_summary=pool_summary,
        services=services,
        read_ms=read_ms,
    )


def _probe_fleet() -> _FleetHealth:
    """Probe the fleet directly, in this process.

    This is the FALLBACK path: it runs when the server could not report
    the fleet's health, which is exactly the case it exists for -- the
    Mahavishnu MCP server is down, and the operator still needs to know
    what the rest of the fleet is doing.

    It is the same shared implementation the ecosystem status tool
    uses: ``build_service_configs`` reads the ``services:`` config
    block, and ``EcosystemStatusService`` probes every configured
    endpoint concurrently under one deadline.

    The settings load that precedes the probes is what makes this path
    expensive -- it is an import cost the hook does not control -- which
    is why the server's own report is preferred when it can answer.
    """
    started = time.monotonic()
    try:
        from mahavishnu.core.ecosystem_status import build_service_configs

        configs = build_service_configs()
        service = _TimedStatusService(
            section_timeout_ms=FLEET_PROBE_SECTION_TIMEOUT_MS,
            service_configs=configs,
        )
        report = asyncio.run(service.generate_report())
    except Exception as exc:  # noqa: BLE001  # hook handler -- broad catch is the documented contract
        sys.stderr.write(f"Hook output: fleet probe failed ({type(exc).__name__})\n")
        sys.stderr.flush()
        return _FleetHealth(
            services={}, elapsed_ms={}, read_ms=(time.monotonic() - started) * 1000.0
        )
    return _FleetHealth(
        services=dict(report.services),
        elapsed_ms=dict(service.probe_elapsed_ms),
        read_ms=(time.monotonic() - started) * 1000.0,
    )


def _probe_outcome(status: ServiceStatus) -> str:
    """The class of one probe's outcome, from the fixed vocabulary.

    The class is derived from the shared service's error text, and the
    text is then discarded. The error can carry a url, a hostname, a
    response fragment or a header value, and stderr is a place an
    operator pastes text out of; the class is what an operator can act
    on, and it says nothing the server chose.

    Args:
        status: The component's probe result.

    Returns:
        One of the ``PROBE_OUTCOME_*`` classes.
    """
    error = status.error or ""
    if not error:
        return PROBE_OUTCOME_OK if status.reachable else PROBE_OUTCOME_REFUSED
    if "section budget" in error:
        # The probe's own timeout was clamped by the section budget, so
        # the budget is what gave up on it.
        return PROBE_OUTCOME_CUT_OFF
    if "timeout" in error:
        return PROBE_OUTCOME_TIMEOUT
    if "refused" in error or "host not found" in error:
        return PROBE_OUTCOME_REFUSED
    if "not JSON" in error or "no status" in error or "no HTTP status" in error:
        return PROBE_OUTCOME_MALFORMED
    if "unrecognised status" in error:
        return PROBE_OUTCOME_UNRECOGNISED
    if error.startswith("HTTP "):
        # A status code is a number the server chose, not a message.
        status_code = error[len("HTTP ") :].strip()
        if status_code.isdigit():
            return f"http {status_code}"
    return PROBE_OUTCOME_FAILED


def _write_probe_diagnostics(health: _FleetHealth, source: str) -> None:
    """One bounded line per service: what happened, and how long it took.

    Written after the read settles, so it costs no wall-clock time on
    the session-start path. The line is how anyone tells a refusal apart
    from a timeout apart from a malformed body without starting a second
    session.

    The elapsed time is the probe's own when the direct probe measured
    it, and the read's duration when the server's report supplied the
    reading -- the server's report does not carry per-probe timing.
    """
    sys.stderr.write(f"Hook output: fleet health source: {source}\n")
    if not health.services:
        return
    for name in ordered_components(health.services):
        elapsed = health.elapsed_ms.get(name, health.read_ms)
        sys.stderr.write(
            f"Hook output: fleet probe {name}: {_probe_outcome(health.services[name])} "
            f"in {elapsed:.0f}ms\n"
        )
    sys.stderr.flush()


def _format_result(result: dict[str, object]) -> str:
    """Render the bootstrap result as a short additionalContext line."""
    status = result.get("status", "unknown")
    if status == "skipped":
        pools_active = result.get("pools_active_after", "?")
        return f"Mahavishnu pool registry already populated ({pools_active} pool(s))."
    if status == "spawned":
        pool_id = result.get("pool_id", "?")
        return f"Mahavishnu pool bootstrap: spawned default pool (id={pool_id})."
    if status == "warning":
        pool_id = result.get("pool_id", "?")
        warning = result.get("warning", "")
        return f"Mahavishnu pool bootstrap: spawned (id={pool_id}). Note: {warning}"
    if status == "failed":
        error = result.get("error", "unknown error")
        return f"Mahavishnu pool bootstrap FAILED: {error}. Local work can proceed via degraded mode."
    return f"Mahavishnu pool bootstrap: unexpected status={status!r}."


def _build_banner(health: _FleetHealth, session: _McpSessionData) -> str:
    """The fleet banner text."""
    return render_banner(health.services, session.pool_summary)


def main() -> int:
    """SessionStart entry point.

    Returns 0 on every path. Calls handle() for bridge audit after
    the work; the handle() result is intentionally ignored per the
    existing pattern in jot-session-start.py (the work result is
    authoritative, bridge telemetry is observation-only).

    stdout carries exactly one JSON object. Everything else this
    process says -- the settings loader's debug lines, the bridge's
    telemetry -- is redirected to stderr while the work runs, because
    stdout is parsed as JSON and only as exactly one JSON object.
    """
    with contextlib.redirect_stdout(sys.stderr):
        payload = _safe_parse_payload()

        # The server's own report first: it answers the same question
        # the direct probe answers, without the settings load that the
        # direct probe needs. The direct probe is the fallback, and it
        # runs only when the server could not answer -- which is the
        # case it exists for.
        session = _run_mcp_session(
            os.environ.get("MAHAVISHNU_MCP_URL", DEFAULT_MCP_URL)
        )
        if session.services:
            health = _FleetHealth(
                services=session.services,
                elapsed_ms={},
                read_ms=session.read_ms,
            )
            source = "the mahavishnu server's report"
        else:
            probe_job = _BackgroundJob("mahavishnu-fleet-banner-probe")
            probe_job.start(_probe_fleet)
            probe_result = probe_job.collect(FLEET_PROBE_TIMEOUT_SECONDS)
            health = (
                probe_result
                if probe_result is not None
                else _FleetHealth(services={}, elapsed_ms={}, read_ms=0.0)
            )
            source = "the direct probe (the server did not answer)"
        _write_probe_diagnostics(health, source)

        additional_context = (
            _format_result(session.bootstrap)
            if session.bootstrap is not None
            else (
                "Mahavishnu pool bootstrap: MCP unreachable, "
                "session proceeds in degraded mode."
            )
        )
        output = {
            "hookSpecificOutput": {
                "hookEventName": EVENT_NAME,
                "additionalContext": additional_context,
            },
            "systemMessage": _build_banner(health, session),
        }

    try:
        print(json.dumps(output))
    except Exception as exc:  # hook handler -- broad catch is the documented contract  # noqa: BLE001, RUF100
        sys.stderr.write(f"Hook output: json.dumps failed ({type(exc).__name__})\n")
        sys.stderr.flush()

    # Bridge audit (fire-and-forget; failures ignored). Its telemetry
    # goes to stderr: stdout must stay exactly one JSON object.
    try:
        with contextlib.redirect_stdout(sys.stderr):
            handle(event_name=EVENT_NAME, harness="pax", payload=payload)
    except (
        Exception  # noqa: BLE001, RUF100  # hook handler -- broad catch is the documented contract
    ):
        sys.stderr.write("Hook output: pool-bootstrap bridge routing failed\n")
        sys.stderr.flush()

    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (
        Exception  # noqa: BLE001, RUF100  # hook handler -- broad catch is the documented contract
    ):
        sys.stderr.write("Hook output: pool-bootstrap unhandled error\n")
        sys.stderr.flush()
        sys.exit(0)
