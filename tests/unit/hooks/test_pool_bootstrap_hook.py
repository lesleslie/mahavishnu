"""End-to-end tests for the SessionStart pool-bootstrap hook.

The hook is a script, so it is exercised the way Claude Code exercises
it: as a subprocess, with its stdin carrying the hook payload and its
stdout parsed as the hook envelope. A stub MCP server on an ephemeral
port answers both the JSON-RPC calls and the ``/health`` probes, so
the test controls every reading the banner makes.

The hook has two health sources and the tests cover both:

- the mahavishnu server's own report, read on the MCP session, which
  is the common path;
- the direct probe, which runs only when the server could not answer,
  and which is the case the hook exists for.

What is pinned here:

- stdout is EXACTLY one JSON object, carrying both ``hookSpecificOutput``
  and the ``systemMessage`` sibling, and the exit code is 0.
- The direct probe is NOT started when the server answered: the
  settings load it pays for is the single biggest cost on the
  session-start path, and it has to stay off it.
- The server's report is read under a BOUNDED per-section budget.
- With the server unreachable, the hook still exits 0 and still
  reports per-component health, from the direct probe.
- A component that answers 503 with a JSON body reads ``DEGRADED``, not
  ``UNREACHABLE``: it answered, badly.
- A component whose probe HANGS is cut off by the deadline, and the
  hook still exits 0 inside its budget.
- No server-supplied text -- a body, a status, an error -- reaches
  stderr. Only a class from the fixed vocabulary does.
- The ``SessionStart`` matcher covers all five session sources, not just
  ``startup``.

The file name carries ``pool_bootstrap`` so the plan's validation
matrix (``-k "ecosystem_status or pool_health or pool_bootstrap"``)
actually selects these tests.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import Any

import yaml

from mahavishnu.core.ecosystem_status import CanonicalStatus, ServiceStatus

_REPO_ROOT = Path(__file__).resolve().parents[3]
_HOOK_PATH = _REPO_ROOT / ".claude" / "hooks" / "mahavishnu-pool-bootstrap.py"
_SETTINGS_PATH = _REPO_ROOT / ".claude" / "settings.json"

#: An address nothing listens on. A refused connection returns at once,
#: so "the server is unreachable" costs no wall-clock time to arrange.
_DEAD_MCP_URL = "http://127.0.0.1:1/mcp"


def _configured_components() -> list[str]:
    """The component names the committed ``services:`` block carries."""
    settings_file = _REPO_ROOT / "settings" / "mahavishnu.yaml"
    with settings_file.open(encoding="utf-8") as handle:
        block = yaml.safe_load(handle) or {}
    endpoints = (block.get("services") or {}).get("endpoints") or {}
    return list(endpoints)


#: The components the committed ``services:`` block configures. The
#: test overrides every one of them to point at the stub, so it never
#: reads a real component and never depends on one being up.
_FLEET_COMPONENTS: list[str] = _configured_components()


@dataclass
class _StubConfig:
    """What the stub server answers with."""

    health_body: dict[str, Any] = field(
        default_factory=lambda: {"status": "healthy", "version": "1.2.3"}
    )
    health_status: int = 200
    tool_results: dict[str, Any] = field(default_factory=dict)
    hang_seconds: float = 0.0
    #: Extra entries in the status tool's services map, keyed by name.
    extra_services: dict[str, Any] = field(default_factory=dict)
    #: The arguments each tool was called with, keyed by tool name.
    tool_arguments: dict[str, Any] = field(default_factory=dict)


def _services_map(config: _StubConfig) -> dict[str, Any]:
    """The services map the stub's status tool answers with.

    It mirrors what the real server reports for the same stub answers:
    a canonical status per component, the version the component says,
    and -- when the component answered badly -- the error the shared
    service recorded. The error is what the hook classifies, so the
    stub has to carry one for the class to be anything but "ok".
    """
    version = config.health_body.get("version")
    raw_status = str(config.health_body.get("status", "unknown"))
    status = CanonicalStatus.UNKNOWN
    error: str | None = None
    if raw_status.lower() in ("healthy", "ok"):
        status = CanonicalStatus.OK
    elif raw_status.lower() == "degraded":
        status = CanonicalStatus.DEGRADED
    if config.health_status >= 400:
        status = CanonicalStatus.DEGRADED
        error = f"HTTP {config.health_status}"
    elif status is CanonicalStatus.UNKNOWN:
        error = f"unrecognised status: {raw_status!r}"
    services: dict[str, Any] = {}
    for component in _FLEET_COMPONENTS:
        entry: dict[str, Any] = {"status": status.value, "reachable": True}
        if version is not None:
            entry["version"] = version
        if error is not None:
            entry["error"] = error
        services[component] = entry
    services.update(config.extra_services)
    return services


def _make_handler(config: _StubConfig) -> type[BaseHTTPRequestHandler]:
    """Build a request handler bound to one stub configuration."""

    class _StubHandler(BaseHTTPRequestHandler):
        """Serves the MCP endpoint and a health endpoint."""

        def log_message(self, format: str, *args: Any) -> None:
            """Keep the stub out of the test output."""

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            try:
                payload = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                payload = {}
            method = payload.get("method")
            request_id = payload.get("id")
            if method == "initialize":
                self._send_json(
                    {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "result": {
                            "protocolVersion": "2025-03-26",
                            "capabilities": {},
                            "serverInfo": {"name": "stub", "version": "0.0.0"},
                        },
                    },
                    {"mcp-session-id": "stub-session"},
                )
                return
            params = payload.get("params") or {}
            name = params.get("name")
            arguments = params.get("arguments")
            config.tool_arguments[name] = (
                arguments if isinstance(arguments, dict) else {}
            )
            if name == "mahavishnu_ecosystem_status":
                result: dict[str, Any] = {
                    "status": "ok",
                    "services": _services_map(config),
                }
            else:
                result = config.tool_results.get(name, {})
            self._send_json(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {"structuredContent": result},
                },
            )

        def do_GET(self) -> None:
            if self.path.split("?")[0] != "/health":
                self.send_error(404)
                return
            if config.hang_seconds:
                time.sleep(config.hang_seconds)
            body = json.dumps(config.health_body).encode("utf-8")
            self.send_response(config.health_status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_json(
            self, payload: dict[str, Any], headers: dict[str, str] | None = None
        ) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

    return _StubHandler


class _StubHttpServer(ThreadingHTTPServer):
    """A stub server with a backlog big enough for the fleet's probes.

    The hook probes five components concurrently while the MCP session
    opens its own connections, so the default backlog of five can be
    exceeded -- and a refused connection would look like an unreachable
    server rather than a busy stub.
    """

    request_queue_size = 64
    daemon_threads = True


@contextlib.contextmanager
def _stub_server(config: _StubConfig):
    """Run a stub MCP + health server; yields its base url."""
    server = _StubHttpServer(("127.0.0.1", 0), _make_handler(config))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address[:2]
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


_POOL_SUMMARY: dict[str, Any] = {
    "pools_active": 2,
    "pools": [
        {
            "name": "merge-review",
            "pool_type": "mahavishnu",
            "status": "running",
            "workers": 0,
            "min_workers": 1,
            "max_workers": 10,
        },
        {
            "name": "test-pool",
            "pool_type": "mahavishnu",
            "status": "running",
            "workers": 1,
            "min_workers": 1,
            "max_workers": 10,
        },
    ],
}


def _tool_results() -> dict[str, Any]:
    """The tool answers the hook's bootstrap and pool reads expect.

    The status tool's answer is built by the stub itself, from the
    stub's health configuration, so it mirrors what the real server
    reports for the same answers.
    """
    return {
        "mahavishnu_pool_bootstrap": {"status": "skipped", "pools_active_after": 2},
        "mahavishnu_pool_health": {
            "status": "healthy",
            "pools_active": 2,
            "pool_summary": _POOL_SUMMARY,
        },
    }


def _run_hook(
    base_url: str,
    *,
    mcp_url: str | None = None,
    extra_env: dict[str, str] | None = None,
    timeout: float = 90.0,
) -> tuple[subprocess.CompletedProcess[str], float]:
    """Run the hook the way Claude Code runs it. Returns it and its duration.

    Args:
        base_url: The stub's base url; every fleet endpoint points at it.
        mcp_url: The MCP endpoint to talk to. Defaults to the stub's own;
            pass :data:`_DEAD_MCP_URL` to make the server unreachable and
            drive the hook onto its fallback path.
        extra_env: Extra environment variables for the hook.
        timeout: The subprocess timeout.
    """
    env = os.environ.copy()
    env["CLAUDE_PROJECT_DIR"] = str(_REPO_ROOT)
    env["MAHAVISHNU_MCP_URL"] = mcp_url or f"{base_url}/mcp"
    for name in _FLEET_COMPONENTS:
        env[f"MAHAVISHNU_FLEET_SERVICES__ENDPOINTS__{name}__URL"] = base_url
    env.update(extra_env or {})
    started = time.monotonic()
    completed = subprocess.run(
        [sys.executable, str(_HOOK_PATH)],
        input=json.dumps({"hook_event_name": "SessionStart", "source": "startup"}),
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
        cwd=str(_REPO_ROOT),
        check=False,
    )
    return completed, time.monotonic() - started


def _one_json_object(stdout: str) -> dict[str, Any]:
    """Parse stdout as EXACTLY one JSON object.

    ``json.loads`` raises on trailing content, so this is the assertion
    that the hook's stdout carries one object and nothing else.
    """
    payload = json.loads(stdout)
    assert isinstance(payload, dict)
    return payload


def _load_hook() -> Any:
    """Load the hook script as a module, for its helper functions."""
    spec = importlib.util.spec_from_file_location("pool_bootstrap_hook", _HOOK_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["pool_bootstrap_hook"] = module
    spec.loader.exec_module(module)
    return module


def _probe_lines(stderr: str) -> list[str]:
    """The per-service diagnostic lines the hook wrote."""
    return [line for line in stderr.splitlines() if "fleet probe" in line]


def _probe_line(stderr: str, component: str) -> str:
    """The one diagnostic line the hook wrote for a component."""
    matching = [
        line
        for line in _probe_lines(stderr)
        if line.startswith(f"Hook output: fleet probe {component}:")
    ]
    assert len(matching) == 1, f"expected one line for {component}: {stderr}"
    return matching[0]


class TestHookEnvelope:
    """stdout carries one JSON object, and the exit code is 0.

    Each lifecycle run costs a session, so the assertions about one
    run are made together rather than in a run each.
    """

    def test_the_hook_prints_one_json_object_and_exits_zero(self) -> None:
        """The envelope carries the model context and the banner."""
        config = _StubConfig(tool_results=_tool_results())
        with _stub_server(config) as base_url:
            completed, _ = _run_hook(base_url)

        assert completed.returncode == 0
        payload = _one_json_object(completed.stdout)
        assert set(payload) == {"hookSpecificOutput", "systemMessage"}
        assert payload["hookSpecificOutput"]["hookEventName"] == "SessionStart"
        assert payload["hookSpecificOutput"]["additionalContext"]
        assert payload["systemMessage"]

    def test_the_banner_is_one_line_naming_every_component(self) -> None:
        """The banner is one line, and it names every component."""
        config = _StubConfig(tool_results=_tool_results())
        with _stub_server(config) as base_url:
            completed, _ = _run_hook(base_url)

        banner = _one_json_object(completed.stdout)["systemMessage"]
        assert "\n" not in banner
        assert banner.startswith("○○○ Mahavishnu (wedgwoodwebworks): ")
        for component in _FLEET_COMPONENTS:
            assert component in banner

    def test_the_banner_names_the_pools_and_their_worker_counts(self) -> None:
        """The pool counts come from the pool summary, not the bootstrap."""
        config = _StubConfig(tool_results=_tool_results())
        with _stub_server(config) as base_url:
            completed, _ = _run_hook(base_url)

        banner = _one_json_object(completed.stdout)["systemMessage"]
        assert "2 pools active" in banner, completed.stderr
        assert "merge-review 0/10 workers" in banner, completed.stderr
        assert "test-pool 1/10 workers" in banner, completed.stderr

    def test_stderr_carries_one_bounded_line_per_service(self) -> None:
        """One line per service: the name, the outcome, the elapsed time.

        The line is how anyone tells a refusal apart from a timeout
        apart from a malformed body without starting a second session.
        """
        config = _StubConfig(tool_results=_tool_results())
        with _stub_server(config) as base_url:
            completed, _ = _run_hook(base_url)

        lines = _probe_lines(completed.stderr)
        assert len(lines) == len(_FLEET_COMPONENTS)
        for component in _FLEET_COMPONENTS:
            line = _probe_line(completed.stderr, component)
            assert " in " in line
            assert line.rsplit(" in ", 1)[1].endswith("ms")

    def test_a_probe_failure_never_echoes_the_servers_text(self) -> None:
        """A token in a response body never reaches stderr.

        The diagnostic names the CLASS of a failure, never the message
        behind it: the message can carry a url, a hostname, a response
        fragment or a header value, and stderr ends up in a session
        transcript.
        """
        token = "sk-live-9f3cSECRETvalue"
        config = _StubConfig(
            health_body={"status": "degraded", "detail": token},
            health_status=500,
            tool_results=_tool_results(),
        )
        with _stub_server(config) as base_url:
            completed, _ = _run_hook(base_url)

        assert completed.returncode == 0
        assert token not in completed.stderr
        lines = _probe_lines(completed.stderr)
        assert lines
        assert all("http 500" in line for line in lines), completed.stderr

    def test_the_servers_error_text_never_reaches_stderr(self) -> None:
        """The report's own error text is classified, never quoted.

        The server's report carries the shared service's error text,
        which can hold the component's own words -- a status it chose,
        a url, a fragment of a body. The hook reads that text to
        classify the failure and then discards it.
        """
        token = "sk-live-9f3cSECRETvalue"
        config = _StubConfig(
            tool_results=_tool_results(),
            extra_services={
                "akosha": {
                    "status": "degraded",
                    "reachable": True,
                    "error": f"unrecognised status: {token!r}",
                }
            },
        )
        with _stub_server(config) as base_url:
            completed, _ = _run_hook(base_url)

        assert completed.returncode == 0
        assert token not in completed.stderr
        assert "unrecognised status" in _probe_line(completed.stderr, "akosha")

    def test_a_status_the_server_chose_never_reaches_stderr(self) -> None:
        """An unrecognised status is a class, not the status itself.

        This is the fallback path: the direct probe reads the body's
        own status text, and the shared service puts it into the error
        it records. The hook classifies that error and drops the text.
        """
        token = "sk-live-9f3cSECRETvalue"
        config = _StubConfig(
            health_body={"status": token},
            health_status=200,
            tool_results=_tool_results(),
        )
        with _stub_server(config) as base_url:
            completed, _ = _run_hook(base_url, mcp_url=_DEAD_MCP_URL)

        assert token not in completed.stderr
        lines = _probe_lines(completed.stderr)
        assert lines
        assert all("unrecognised status" in line for line in lines), completed.stderr

    def test_the_outcome_is_always_a_class_from_the_vocabulary(self) -> None:
        """No probe outcome can produce a phrase outside the vocabulary."""
        hook = _load_hook()
        classes = {
            hook.PROBE_OUTCOME_OK,
            hook.PROBE_OUTCOME_REFUSED,
            hook.PROBE_OUTCOME_TIMEOUT,
            hook.PROBE_OUTCOME_MALFORMED,
            hook.PROBE_OUTCOME_CUT_OFF,
            hook.PROBE_OUTCOME_UNRECOGNISED,
            hook.PROBE_OUTCOME_FAILED,
        }
        for message in (
            None,
            "",
            "timeout after 1.5s",
            "timeout: section budget of 2500ms reached",
            "cut off by the section budget of 2500ms",
            "connection refused",
            "host not found",
            "unrecognised response: HTTP 500, not JSON",
            "unrecognised response: HTTP 200, no status",
            "unrecognised status: 'warming_up'",
            "no HTTP status code; the body's status was used",
            "HTTP 503",
            "probe failed: <url> https://user:pw@host/path",
        ):
            outcome = hook._probe_outcome(
                ServiceStatus(
                    status=CanonicalStatus.UNKNOWN,
                    reachable=message is None,
                    error=message,
                )
            )
            assert outcome in classes or outcome.startswith("http ")

    def test_the_ecosystem_status_report_fills_the_gaps(self) -> None:
        """A component only the MCP report knows about still gets a line."""
        config = _StubConfig(
            tool_results=_tool_results(),
            extra_services={"extra-service": {"status": "ok", "version": "9.9.9"}},
        )
        with _stub_server(config) as base_url:
            completed, _ = _run_hook(base_url)

        banner = _one_json_object(completed.stdout)["systemMessage"]
        assert "extra-service alive v9.9.9" in banner, completed.stderr

    def test_the_banner_is_not_printed_twice(self) -> None:
        """One key, one string: the banner appears once."""
        config = _StubConfig(tool_results=_tool_results())
        with _stub_server(config) as base_url:
            completed, _ = _run_hook(base_url)

        payload = _one_json_object(completed.stdout)
        banner = payload["systemMessage"]
        assert completed.stdout.count("wedgwoodwebworks") == banner.count(
            "wedgwoodwebworks"
        )


class TestTheServersReportIsTheCommonPath:
    """The server's report is read first, and the direct probe is not."""

    def test_the_direct_probe_is_not_started_when_the_server_answered(
        self,
    ) -> None:
        """The settings load must stay off the session-start path.

        The direct probe is the fallback, and it pays for the settings
        load -- an import cost that measures 2.7 s on an idle machine
        and about 6 s when several hooks start at once. Started on the
        common path, every session start would pay it: the hook measured
        2.6 s with the server's report and 6.6 s with the direct probe.
        """
        config = _StubConfig(tool_results=_tool_results())
        with _stub_server(config) as base_url:
            completed, _ = _run_hook(base_url)

        assert completed.returncode == 0
        assert "fleet health source: the mahavishnu server's report" in (
            completed.stderr
        )
        assert "the direct probe" not in completed.stderr
        # The settings loader announces itself when it runs. Its absence
        # is the direct evidence that get_settings() was never called.
        assert "load-settings-source-chain" not in completed.stderr

    def test_the_health_read_asks_for_a_bounded_section_budget(self) -> None:
        """The server must not re-probe the fleet with its own budget.

        The status tool's own default is 15 s per section, and it
        re-probes every endpoint with the ``services:`` block's 5 s per
        endpoint. An unbounded call therefore costs 5 s on every session
        start. The hook asks for a smaller budget, and the services
        section publishes each probe as it completes, so the smaller
        budget cuts the WAIT without cutting the map.
        """
        config = _StubConfig(tool_results=_tool_results())
        with _stub_server(config) as base_url:
            completed, _ = _run_hook(base_url)

        arguments = config.tool_arguments.get("mahavishnu_ecosystem_status")
        assert arguments is not None, completed.stderr
        budget = arguments.get("timeout_per_section_ms")
        assert isinstance(budget, int), arguments
        assert 0 < budget <= 2000, arguments
        assert arguments.get("sections") == ["services"], arguments


class TestTheFallback:
    """With the server down, the direct probe carries the banner."""

    def test_the_fallback_reports_the_fleet_when_the_server_is_down(
        self,
    ) -> None:
        """The server being down must not empty the banner.

        This is the case the direct probe exists for: the mahavishnu
        MCP server is unreachable, and the operator still needs to know
        what the rest of the fleet is doing. The hook exits 0 either
        way, and the banner still names every component.
        """
        config = _StubConfig(tool_results=_tool_results())
        with _stub_server(config) as base_url:
            completed, elapsed = _run_hook(base_url, mcp_url=_DEAD_MCP_URL)

        assert completed.returncode == 0
        assert "fleet health source: the direct probe" in completed.stderr
        banner = _one_json_object(completed.stdout)["systemMessage"]
        for component in _FLEET_COMPONENTS:
            assert component in banner, completed.stderr
        lines = _probe_lines(completed.stderr)
        assert len(lines) == len(_FLEET_COMPONENTS)
        # A sanity bound on the whole run, loose enough to survive a
        # loaded machine: the hook's own ceilings bound it, whatever
        # the machine is doing.
        assert elapsed < 60.0

    def test_the_fallback_reports_a_degraded_component(self) -> None:
        """The fallback's own readings carry the failure class."""
        config = _StubConfig(
            health_body={"status": "degraded", "version": "2.0.0"},
            health_status=503,
            tool_results=_tool_results(),
        )
        with _stub_server(config) as base_url:
            completed, _ = _run_hook(base_url, mcp_url=_DEAD_MCP_URL)

        assert completed.returncode == 0
        banner = _one_json_object(completed.stdout)["systemMessage"]
        assert "DEGRADED" in banner, completed.stderr
        assert "http 503" in _probe_line(completed.stderr, "akosha")


class TestDegradedAndUnreachable:
    """The banner tells a bad answer apart from no answer."""

    def test_a_503_with_a_json_body_reads_degraded(self) -> None:
        """A component that answered 503 is DEGRADED, not UNREACHABLE."""
        config = _StubConfig(
            health_body={"status": "degraded", "version": "2.0.0"},
            health_status=503,
            tool_results=_tool_results(),
        )
        with _stub_server(config) as base_url:
            completed, _ = _run_hook(base_url)

        assert completed.returncode == 0
        banner = _one_json_object(completed.stdout)["systemMessage"]
        assert "DEGRADED" in banner, completed.stderr
        assert "UNREACHABLE" not in banner, completed.stderr
        # The diagnostic says which, so a bad answer is not just "down".
        lines = _probe_lines(completed.stderr)
        assert lines
        assert all("http 503" in line for line in lines), completed.stderr

    def test_a_hanging_component_is_cut_off_and_the_hook_still_exits_zero(
        self,
    ) -> None:
        """A probe that never answers must not hold the session start.

        The endpoint's own timeout is raised out of the way, so what
        cuts the probe off is the banner's own budget and nothing else.
        """
        hanging = _StubConfig(hang_seconds=30.0)
        fast = _StubConfig(tool_results=_tool_results())
        with _stub_server(hanging) as hanging_url, _stub_server(fast) as fast_url:
            completed, elapsed = _run_hook(
                fast_url,
                mcp_url=_DEAD_MCP_URL,
                extra_env={
                    "MAHAVISHNU_FLEET_SERVICES__ENDPOINTS__akosha__URL": hanging_url,
                    "MAHAVISHNU_FLEET_SERVICES__ENDPOINTS__akosha__TIMEOUT_S": "120",
                },
                timeout=90.0,
            )

        assert completed.returncode == 0
        banner = _one_json_object(completed.stdout)["systemMessage"]
        assert "akosha UNREACHABLE" in banner, completed.stderr
        # The diagnostic says the budget gave up on it, which
        # "unreachable" alone does not: a refusal and a cut-off are
        # different faults.
        akosha = _probe_line(completed.stderr, "akosha")
        assert "cut off by the deadline" in akosha, completed.stderr
        # The probe gave up in its own budget rather than in the 30
        # seconds the stub would have held it. The measurement is taken
        # inside the hook, so it does not move with the machine's load.
        probe_ms = float(akosha.rsplit(" in ", 1)[1].removesuffix("ms"))
        assert probe_ms < 10_000, akosha
        # A sanity bound on the whole run, loose enough to survive a
        # loaded machine: the hook's own ceilings bound it, whatever
        # the machine is doing.
        assert elapsed < 60.0


class TestRegistration:
    """The hook is registered for every session source."""

    def test_the_session_start_matcher_covers_every_source(self) -> None:
        """The banner has to appear on resume, clear and fork too."""
        with _SETTINGS_PATH.open(encoding="utf-8") as handle:
            settings = json.load(handle)
        matchers = [block.get("matcher") for block in settings["hooks"]["SessionStart"]]
        assert matchers == ["startup|resume|clear|compact|fork"]

    def test_the_banner_hook_is_still_registered(self) -> None:
        """Widening the matcher must not have dropped the hook."""
        with _SETTINGS_PATH.open(encoding="utf-8") as handle:
            settings = json.load(handle)
        commands = [
            hook["command"]
            for block in settings["hooks"]["SessionStart"]
            for hook in block["hooks"]
        ]
        assert any("mahavishnu-pool-bootstrap.py" in command for command in commands)
