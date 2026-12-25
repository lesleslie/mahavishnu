"""Unit tests for ``mahavishnu/cli/demo_cli.py``.

Covers the 5+5 test shape from the precedent at commit ``55630b45``
(for tmux) plus a parallel 5 for the prefect demo, and a stub-meta test.
The tests run fast under ``@pytest.mark.unit`` — no Prefect server, no
actual workers spawned. Implementation details are stubbed via the
precondition probe's injectable hooks (the same shape the 55630b45
precedent established).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx2 as httpx
import pytest
from typer.testing import CliRunner

from mahavishnu.cli import demo_cli
from mahavishnu.cli.demo_cli import demo_app

runner = CliRunner()


# ============================================================================
# tmux sub-command (5 tests mirror the 55630b45 shape)
# ============================================================================


def test_tmux_subcommand_present() -> None:
    result = runner.invoke(demo_app, ["tmux", "--help"])
    assert result.exit_code == 0
    assert "tmux" in result.stdout.lower()


def test_tmux_precondition_failure_lists_each(monkeypatch) -> None:
    """Missing tmux binary → nonzero exit, names the binary, prints
    ``Precondition failure`` header."""

    # Stub shutil.which to return None for "tmux" but a path for "claude".
    def fake_which(name: str) -> str | None:
        return None if name == "tmux" else "/usr/bin/claude"

    monkeypatch.setattr(demo_cli.shutil, "which", fake_which)
    # Don't actually build a terminal manager.
    monkeypatch.setattr(demo_cli, "_build_terminal_manager", lambda: MagicMock())
    # Don't actually run the demo.
    monkeypatch.setattr(demo_cli, "_run_tmux_demo", AsyncMock())

    result = runner.invoke(demo_app, ["tmux"])
    assert result.exit_code == 1
    assert (
        "Precondition failure" in result.stderr
        or "Precondition failure" in result.output
    )
    assert "tmux" in result.output


def test_tmux_spawns_three_workers_by_default(monkeypatch, tmp_path) -> None:
    """Default ``workers=3`` is passed through."""
    monkeypatch.setattr(
        demo_cli.shutil,
        "which",
        lambda n: "/usr/bin/x" if n in ("tmux", "claude") else None,
    )
    tm = MagicMock()
    monkeypatch.setattr(demo_cli, "_build_terminal_manager", lambda: tm)
    # Inject tmp_path as the socket dir — see test_custom_workers for rationale.
    real_check = demo_cli._check_tmux_preconditions

    def patched_preconditions(**kwargs: object) -> list[str]:
        kwargs.pop("socket_dir", None)
        return real_check(socket_dir=tmp_path, **kwargs)

    monkeypatch.setattr(demo_cli, "_check_tmux_preconditions", patched_preconditions)
    called_kwargs: dict = {}

    async def capture(**kwargs: object) -> None:
        called_kwargs.update(kwargs)

    monkeypatch.setattr(demo_cli, "_run_tmux_demo", capture)

    # Skip probe failure for claude requires-claude branch — both binaries present.
    result = runner.invoke(demo_app, ["tmux"])
    assert result.exit_code == 0, result.output + result.stderr
    assert called_kwargs["workers"] == 3
    assert called_kwargs["command"].startswith("bash -c")
    assert called_kwargs["keep"] is False


def test_tmux_keep_skips_reap_branch(monkeypatch) -> None:
    """``--keep`` propagates as True."""
    monkeypatch.setattr(demo_cli.shutil, "which", lambda n: "/usr/bin/x")
    monkeypatch.setattr(demo_cli, "_build_terminal_manager", lambda: MagicMock())
    captured: dict = {}
    # Use AsyncMock with side_effect to capture kwargs synchronously when awaited.
    # The Typer callback wraps the call in ``asyncio.run``; side_effect preserves
    # the args when the coroutine resumes.
    mock_run = AsyncMock(side_effect=lambda **kw: captured.update(kw))
    monkeypatch.setattr(demo_cli, "_run_tmux_demo", mock_run)

    result = runner.invoke(demo_app, ["tmux", "--keep"])
    assert result.exit_code == 0, result.output
    assert captured.get("keep") is True


def test_tmux_custom_workers_and_cmd_propagate(monkeypatch, tmp_path) -> None:
    """``--workers`` and ``--cmd`` arguments are forwarded verbatim.

    Inject ``tmp_path`` as the socket dir so the test doesn't touch
    ``~/.mahavishnu/tmux`` (which may be un-writable in CI or shared with
    parallel test workers).
    """
    monkeypatch.setattr(demo_cli.shutil, "which", lambda n: "/usr/bin/x")
    monkeypatch.setattr(demo_cli, "_build_terminal_manager", lambda: MagicMock())
    real_check = demo_cli._check_tmux_preconditions

    def patched_socket_check(**kw: object) -> list[str]:
        kwargs = {k: v for k, v in kw.items() if k != "socket_dir"}
        return real_check(socket_dir=tmp_path, **kwargs)

    monkeypatch.setattr(demo_cli, "_check_tmux_preconditions", patched_socket_check)
    captured: dict = {}
    mock_run = AsyncMock(side_effect=lambda **kw: captured.update(kw))
    monkeypatch.setattr(demo_cli, "_run_tmux_demo", mock_run)

    result = runner.invoke(demo_app, ["tmux", "--workers", "5", "--cmd", "echo hi"])
    assert result.exit_code == 0, result.output
    assert captured["workers"] == 5
    assert captured["command"] == "echo hi"


# ============================================================================
# prefect sub-command (5 tests mirror the tmux shape)
# ============================================================================


def test_prefect_subcommand_present() -> None:
    result = runner.invoke(demo_app, ["prefect", "--help"])
    assert result.exit_code == 0
    assert "prefect" in result.stdout.lower()


def test_prefect_precondition_failure_when_server_unreachable(monkeypatch) -> None:
    """No prefect binary + httpx error → two precondition lines, exit 1."""
    monkeypatch.setattr(demo_cli.shutil, "which", lambda n: None)
    settings_mock = MagicMock()
    settings_mock.prefect.api_url = "http://localhost:4200"
    settings_mock.prefect.work_pool = "default"
    settings_mock.prefect.timeout_seconds = 60
    monkeypatch.setattr(demo_cli, "_default_settings_getter", lambda: settings_mock)

    def http_probe(url, timeout):
        raise httpx.ConnectError("no server")

    monkeypatch.setattr(demo_cli.httpx, "get", http_probe)

    result = runner.invoke(demo_app, ["prefect"])
    assert result.exit_code == 1
    assert "Precondition" in (result.output + result.stderr)


def _prefect_settings_mock() -> MagicMock:
    settings_mock = MagicMock()
    settings_mock.prefect.api_url = "http://localhost:4200"
    settings_mock.prefect.work_pool = "mahavishnu"
    settings_mock.prefect.timeout_seconds = 60
    return settings_mock


def _stub_prefect_preconditions(monkeypatch) -> None:
    monkeypatch.setattr(demo_cli.shutil, "which", lambda n: "/usr/bin/x")
    monkeypatch.setattr(demo_cli, "_default_settings_getter", _prefect_settings_mock)
    monkeypatch.setattr(
        demo_cli.httpx, "get", lambda url, timeout: MagicMock(status_code=200)
    )
    # The work-pool probe POSTs {api_url}/work_pools/filter (added in
    # 98249c86) — stub it too, else the demo hits a real server on :4200.
    monkeypatch.setattr(
        demo_cli.httpx,
        "post",
        lambda url, json=None, timeout=None: MagicMock(
            status_code=200, json=lambda: [{"name": "mahavishnu", "status": "READY"}]
        ),
    )


class _RecordingAdapter:
    def __init__(self) -> None:
        self.initialized = 0
        self.cleaned = 0

    async def initialize(self) -> None:
        self.initialized += 1

    async def cleanup(self) -> None:
        self.cleaned += 1


class _RecordingApp:
    def __init__(self, adapter_name: str) -> None:
        self.adapters = {adapter_name: _RecordingAdapter()}
        self.calls: list[tuple[str, dict, list[str]]] = []

    async def execute_workflow_parallel(self, *, task, adapter_name, repos):
        self.calls.append((adapter_name, task, list(repos)))
        return {
            "workflow_id": "wf_demo_1",
            "status": "completed",
            "results": [
                {
                    "payload": {
                        "flow_run_id": "fr-1",
                        "flow_run_url": "http://localhost:4200/flows/flow-run/fr-1",
                    }
                }
            ],
        }


def test_prefect_runs_through_the_adapter_when_server_up(monkeypatch) -> None:
    """With all preconditions green the demo invokes the lane helper once."""
    _stub_prefect_preconditions(monkeypatch)
    captured: dict = {}

    async def fake_run(**kwargs: object) -> dict[str, object]:
        captured.update(kwargs)
        return {
            "workflow_id": "wf_prefect1",
            "status": "completed",
            "flow_run_id": "fr-1",
            "flow_run_url": "http://localhost:4200/flows/flow-run/fr-1",
        }

    monkeypatch.setattr(demo_cli, "_run_prefect_demo", fake_run)

    result = runner.invoke(
        demo_app, ["prefect", "--repos", "/tmp/x", "--task-type", "code_review"]
    )
    assert result.exit_code == 0, result.output + result.stderr
    assert list(captured["repos"]) == ["/tmp/x"]
    assert captured["keep"] is False
    assert captured["task_type"] == "code_review"
    assert "wf_prefect1" in result.output
    assert "http://localhost:4200/flows/flow-run/fr-1" in result.output


def test_prefect_keep_flag_propagates(monkeypatch) -> None:
    _stub_prefect_preconditions(monkeypatch)
    captured: dict = {}

    async def fake_run(**kwargs: object) -> dict[str, object]:
        captured.update(kwargs)
        return {"workflow_id": "wf_prefect1", "status": "completed"}

    monkeypatch.setattr(demo_cli, "_run_prefect_demo", fake_run)
    result = runner.invoke(demo_app, ["prefect", "--keep"])
    assert result.exit_code == 0
    assert captured["keep"] is True


def test_prefect_demo_has_no_raw_prefect_client() -> None:
    """The demo named after the adapter must exercise the adapter (REQ-C11)."""
    import inspect

    source = inspect.getsource(demo_cli)
    assert "from prefect.deployments import run_deployment" not in source
    assert "from prefect.client.orchestration import get_client" not in source


def test_run_prefect_demo_goes_through_workflow_lane_with_adapter() -> None:
    app = _RecordingApp("prefect")
    result = asyncio.run(
        demo_cli._run_prefect_demo(repos=["/tmp/x"], keep=False, app=app)
    )
    assert app.calls and app.calls[0][0] == "prefect"
    assert app.adapters["prefect"].initialized == 1
    assert app.adapters["prefect"].cleaned == 1
    assert result["workflow_id"] == "wf_demo_1"
    assert result["flow_run_id"] == "fr-1"
    assert result["flow_run_url"] == "http://localhost:4200/flows/flow-run/fr-1"


def test_engine_demos_route_through_the_workflow_lane() -> None:
    """agno / llamaindex demos dispatch through ``execute_workflow_parallel``."""
    agno_app = _RecordingApp("agno")
    asyncio.run(
        demo_cli._run_agno_demo(
            repos=["/tmp/x"],
            task_type="focused_review",
            params={"target": "mahavishnu/cli/demo_cli.py"},
            app=agno_app,
        )
    )
    assert agno_app.calls and agno_app.calls[0][0] == "agno"

    llama_app = _RecordingApp("llamaindex")
    asyncio.run(
        demo_cli._run_llamaindex_demo(
            repos=["/tmp/x"],
            task_type="query",
            query="q",
            app=llama_app,
        )
    )
    assert llama_app.calls and llama_app.calls[0][0] == "llamaindex"


# ============================================================================
# Stub sub-commands (1 meta-test for the stable surface)
# ============================================================================


def test_stub_subcommands_print_not_implemented_and_exit_zero() -> None:
    """The 1 remaining stub sub-command prints the discovery message
    and exits 0 — operators running ``mahavishnu demo mock`` get a clear
    indicator that this is a deferred-work surface, not a bug.

    History of stub → live promotions and removals:

    - 2026-10-15: agno promoted to live (``AgnoAdapter.execute``).
    - 2026-10-16: llamaindex promoted to live (``LlamaIndexAdapter.execute``).
    - 2026-10-16: crow promoted to live (commit b892ab46 — drives
      ``CrowTerminalAdapter`` end-to-end against the bundled crow-mcp).
    - 2026-10-16: pydantic_ai promoted to live (commit 01bb28e8 — drives
      ``PydanticAIAdapter.execute`` end-to-end).
    - 2026-10-17: goose adapter removed (Block never shipped the matching
      ``goose serve`` server the design assumed).
    - 2026-10-17: hatchet promoted to live (``HatchetAdapterImpl.execute``
      end-to-end against the Hatchet server). The stub list is now
      one name: mock.
    """
    for stub in ["mock"]:
        result = runner.invoke(demo_app, [stub])
        assert result.exit_code == 0, f"{stub}: unexpected exit {result.exit_code}"
        assert "not implemented" in result.output, (
            f"{stub}: missing not-implemented text"
        )


def test_stub_subcommands_why_stub_flag_prints_implementation_cost() -> None:
    """``--why-stub`` reveals the implementation cost without a real impl."""
    for stub in ["mock"]:
        result = runner.invoke(demo_app, [stub, "--why-stub"])
        assert result.exit_code == 0, f"{stub}: unexpected exit {result.exit_code}"
        assert "implementation cost" in result.output, f"{stub}: missing cost info"
        # A path to the plan is included so operators can find the followup work.
        assert "plan" in result.output.lower(), f"{stub}: missing plan pointer"


def test_demo_agno_is_no_longer_a_stub(monkeypatch) -> None:
    """2026-10-15 wire-up fix: ``mahavishnu demo agno`` is a live command.

    The stub path prints "not implemented" and exits 0; the live path
    invokes ``_check_agno_preconditions`` and exits 1 on precondition
    failure (or executes the adapter on success). The original test
    attempted to verify the wire-up by waiting for a real ``AgnoAdapter``
    execution — but with ``MINIMAX_API_KEY`` exported and ``agno`` SDK
    installed, the command ran a live LLM call that hung for 60+ s in
    ``agno/tools/function.py`` → ``file_tools.search_files`` → pydantic-
    settings reload (also blocking the xdist worker for 342 s before
    being killed). A live billing call inside ``tests/unit/`` is non-
    hermetic by definition, so this test now stubs the precondition
    checker to deterministically enter the failure branch.

    The test still verifies the actual wire-up:

    1. The ``"not implemented"`` stub message is absent (the original
       assertion, preserved verbatim). The stub path never called
       ``_check_agno_preconditions``.
    2. The output contains ``"Precondition failure"`` — proving the new
       Typer callback invokes ``_check_agno_preconditions`` instead of
       falling through to the stub printer. Without assertion (2) the
       test would be tautological because ``"not implemented" not in
       output`` would also pass for any future live-path that swallows
       errors silently.

    Precondition-success and adapter-execution coverage lives in
    ``test_cli_wireup_invariants`` and the integration suite; this file
    stays hermetic.
    """
    # Deterministic precondition failure — exercises the live Typer
    # callback (``demo_agno → _check_agno_preconditions → typer.Exit(1)``)
    # without spinning up ``AgnoAdapter`` or hitting the LLM provider.
    monkeypatch.setattr(
        demo_cli,
        "_check_agno_preconditions",
        lambda: ["hermetic test: simulated precondition failure"],
    )
    result = runner.invoke(demo_app, ["agno"])
    assert "not implemented" not in result.output, result.output
    # Live-path proof: the precondition gate was reached and printed its
    # banner. The stub path never invoked this code — it printed
    # ``"not implemented"`` and exited 0 — so seeing the banner here
    # is the actual wire-up assertion.
    assert "Precondition failure" in result.output, result.output


# ============================================================================
# Wire-up
# ============================================================================


def test_demo_app_exposes_expected_commands() -> None:
    """Sanity: the module exposes ``demo_app`` and it has the expected 22
    registered commands (8 adapter/terminal demos + 2 terminal worker
    demos + 5 pool demos + 6 workflow demos + the ``all`` sweep). Test pin for accidental stub
    deletion: any addition or removal of a wire-up entry must be
    reflected here so the pin's exact-equality contract still catches
    regressions. The set is the wire-up inventory — update it together
    with the registration in ``mahavishnu/cli/demo_cli.py``.
    """
    cmd_names = {cmd.name for cmd in demo_app.registered_commands}
    assert cmd_names == {
        # Adapter / terminal demos (8).
        "tmux",
        "prefect",
        "agno",
        "llamaindex",
        "hatchet",
        "pydantic_ai",
        "crow",
        "mock",
        # Terminal worker demos (2) — terminal-pax forward, transitional alias.
        "terminal-pax",
        "terminal-claude",
        # Pool demos (5).
        "pool-mahavishnu",
        "pool-pi",
        "pool-runpod",
        "pool-runpod-public",
        "pool-session-buddy",
        # Workflow demos (6).
        "workflow-engine-and-worker",
        "workflow-multi-pool-handoff",
        "workflow-pi-cascade",
        "workflow-pi-then-local",
        "workflow-pool-worker-terminal",
        "workflow-terminal-adapter-swap",
        # Sweep (1) — runs every demo above and reports a verdict matrix.
        "all",
    }


# ============================================================================
# agno — the demo's task must be bounded
# ============================================================================


def _agno_settings_mock() -> MagicMock:
    """Settings stub exposing just what the agno demo reads."""
    settings_mock = MagicMock()
    settings_mock.agno.llm.provider.value = "minimax"
    settings_mock.agno.llm.model_id = "MiniMax-M3"
    return settings_mock


def test_agno_demo_defaults_to_the_bounded_task_type(monkeypatch) -> None:
    """The default task type must be the bounded one.

    The ``default`` task type briefs the agent over the whole repository
    with no stopping criterion, so the agent explores until the
    adapter's 300s budget expires and the run reports a timeout.
    """
    captured: dict = {}

    async def fake_run(**kwargs: object) -> dict[str, object]:
        captured.update(kwargs)
        return {"status": "completed", "success_count": 1, "failure_count": 0}

    monkeypatch.setattr(demo_cli, "_check_agno_preconditions", lambda **kw: [])
    monkeypatch.setattr(demo_cli, "_run_agno_demo", fake_run)
    monkeypatch.setattr(demo_cli, "_default_settings_getter", _agno_settings_mock)

    result = runner.invoke(demo_app, ["agno"])
    assert result.exit_code == 0, result.output + result.stderr
    assert captured["task_type"] == "focused_review"
    assert captured["params"]["target"] == "mahavishnu/cli/demo_cli.py"


def test_agno_demo_rejects_a_target_file_that_does_not_exist(
    monkeypatch, tmp_path
) -> None:
    """A bounded task naming an unreadable file is worse than an unbounded one.

    The agent has nothing to read, falls back to exploring the
    repository, and times out exactly as it did before the task was
    scoped. The target is verified before the agent starts.
    """
    monkeypatch.setattr(demo_cli, "_check_agno_preconditions", lambda **kw: [])
    monkeypatch.setattr(demo_cli, "_default_settings_getter", _agno_settings_mock)

    result = runner.invoke(demo_app, ["agno", "--repos", str(tmp_path)])
    assert result.exit_code == 1
    assert "target file not found" in (result.output + result.stderr)


# ============================================================================
# hatchet — server mode vs. the SDK's embedded engine
# ============================================================================


def test_hatchet_uses_the_configured_server_when_it_answers(monkeypatch) -> None:
    monkeypatch.setattr(demo_cli, "_check_hatchet_server_reachable", lambda url, t: [])
    cfg = SimpleNamespace(server_url="localhost:7077", use_embedded=False)

    mode, detail = demo_cli._resolve_hatchet_mode(cfg, timeout=1.0)

    assert mode == "server"
    assert detail == "localhost:7077"


def test_hatchet_falls_back_to_the_embedded_engine_when_the_server_is_down(
    monkeypatch,
) -> None:
    """A local Hatchet engine needs Docker; the embedded engine needs neither.

    The fallback keeps the demo honest -- it still drives the real
    adapter against a real Hatchet engine -- instead of reporting a
    missing substrate.
    """
    monkeypatch.setattr(
        demo_cli, "_check_hatchet_server_reachable", lambda url, t: ["unreachable"]
    )
    cfg = SimpleNamespace(server_url="localhost:7077", use_embedded=False)

    mode, detail = demo_cli._resolve_hatchet_mode(cfg, timeout=1.0)

    assert mode == "embedded"
    assert "unreachable" in detail


def test_hatchet_precondition_does_not_demand_a_token_in_embedded_mode(
    monkeypatch,
) -> None:
    """The embedded engine issues its own token, so none is required."""
    monkeypatch.setattr(
        demo_cli, "_check_hatchet_server_reachable", lambda url, t: ["unreachable"]
    )
    settings_mock = MagicMock()
    settings_mock.adapters.hatchet_enabled = True
    settings_mock.hatchet = SimpleNamespace(
        server_url="localhost:7077", use_embedded=False
    )
    monkeypatch.setattr(demo_cli, "_default_settings_getter", lambda: settings_mock)

    failures = demo_cli._check_hatchet_preconditions(
        settings_getter=lambda: settings_mock,
        import_probe=lambda name: object(),
        env_getter=lambda name: None,
    )

    assert not any("HATCHET_CLIENT_TOKEN" in failure for failure in failures)


# ============================================================================
# RunPod — the credential, the SDK, and the payload shape
# ============================================================================


def test_pool_runpod_reports_a_missing_runpod_sdk() -> None:
    """The SDK is an operator-installed optional dependency.

    Without the probe the demo passed its preconditions and then died
    inside ``RunPodPool.start()`` with a raw RuntimeError, which reads
    like a defect rather than a missing optional dependency.
    """
    failures = demo_cli._check_pool_runpod_preconditions(
        endpoint_id="ep-1",
        env_getter=lambda name: "a-key",
        import_probe=lambda name: None,
    )

    assert any("runpod" in failure for failure in failures)
    assert not any("endpoint_id" in failure for failure in failures)


def test_pool_runpod_public_sends_an_openai_shaped_payload(monkeypatch) -> None:
    """The hosted public endpoints are OpenAI-compatible.

    They want a ``messages`` list and reject a flat ``{"prompt": ...}``
    with *"messages must not be empty"*.
    """
    captured: dict = {}

    class _FakePool:
        def __init__(self, config):
            captured["config"] = config

        async def start(self):
            return "pool-1"

        async def execute_task(self, task):
            captured["task"] = task
            return {"worker_id": "w", "status": "completed", "duration": 0.1}

        async def stop(self):
            return None

    import mahavishnu.pools.runpod_public_pool as public_pool_mod

    monkeypatch.setattr(public_pool_mod, "RunPodPublicEndpointPool", _FakePool)

    asyncio.run(
        demo_cli._run_pool_runpod_public_demo(
            pool_name="demo", endpoint_id="ep-1", prompt="hello", keep=False
        )
    )

    assert captured["task"] == {"messages": [{"role": "user", "content": "hello"}]}


# ============================================================================
# Best-effort handlers — typed errors are swallowed, anything else propagates
# ============================================================================


def _failing(exc: BaseException) -> AsyncMock:
    return AsyncMock(side_effect=exc)


def test_best_effort_reap_swallows_a_runtime_error_and_continues(capsys) -> None:
    adapter = SimpleNamespace(close_session=_failing(RuntimeError("tmux gone")))

    asyncio.run(demo_cli._best_effort_reap(adapter, ["a", "b"]))

    assert adapter.close_session.await_count == 2
    assert "reap failed for a" in capsys.readouterr().out


def test_best_effort_reap_propagates_an_unexpected_error() -> None:
    adapter = SimpleNamespace(close_session=_failing(KeyError("bug")))

    with pytest.raises(KeyError):
        asyncio.run(demo_cli._best_effort_reap(adapter, ["a"]))


def test_best_effort_crow_close_swallows_session_not_found(capsys) -> None:
    from mahavishnu.terminal.adapters.base import SessionNotFoundError

    adapter = SimpleNamespace(
        close_session=_failing(SessionNotFoundError(message="gone"))
    )

    asyncio.run(demo_cli._best_effort_crow_close(adapter, ["s1"]))

    assert "close_session(s1) failed" in capsys.readouterr().err


def test_best_effort_crow_close_propagates_an_unexpected_error() -> None:
    adapter = SimpleNamespace(close_session=_failing(KeyError("bug")))

    with pytest.raises(KeyError):
        asyncio.run(demo_cli._best_effort_crow_close(adapter, ["s1"]))


def test_best_effort_adapter_cleanup_swallows_os_errors_only(capsys) -> None:
    adapter = SimpleNamespace(cleanup=_failing(OSError("socket closed")))
    asyncio.run(demo_cli._best_effort_adapter_cleanup(adapter))
    assert "failed: socket closed" in capsys.readouterr().err

    adapter = SimpleNamespace(cleanup=_failing(KeyError("bug")))
    with pytest.raises(KeyError):
        asyncio.run(demo_cli._best_effort_adapter_cleanup(adapter))


def test_best_effort_adapter_cleanup_falls_back_to_shutdown(capsys) -> None:
    adapter = SimpleNamespace(shutdown=_failing(RuntimeError("teardown")))
    asyncio.run(demo_cli._best_effort_adapter_cleanup(adapter))
    assert "failed: teardown" in capsys.readouterr().err


def test_best_effort_adapter_cleanup_is_a_noop_without_a_teardown() -> None:
    asyncio.run(demo_cli._best_effort_adapter_cleanup(SimpleNamespace()))


def _no_cloud_keys(monkeypatch) -> None:
    for name in ("MINIMAX_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(
        demo_cli,
        "_default_settings_getter",
        lambda: SimpleNamespace(llama_server_url="http://llama.invalid:1"),
    )


def test_pydantic_ai_model_config_falls_through_when_llama_probe_fails(
    monkeypatch,
) -> None:
    from mahavishnu.adapters.ai.pydantic_ai_adapter import PydanticAIAdapterError

    _no_cloud_keys(monkeypatch)

    def refuse(url, timeout):
        raise httpx.ConnectError("no server")

    monkeypatch.setattr(demo_cli.httpx, "get", refuse)

    with pytest.raises(PydanticAIAdapterError, match="No LLM provider"):
        demo_cli._resolve_demo_pydantic_ai_model_config()


def test_pydantic_ai_model_config_falls_through_on_a_malformed_models_body(
    monkeypatch,
) -> None:
    from mahavishnu.adapters.ai.pydantic_ai_adapter import PydanticAIAdapterError

    _no_cloud_keys(monkeypatch)
    # ``data.get`` raises AttributeError when the body is a JSON list.
    monkeypatch.setattr(
        demo_cli.httpx,
        "get",
        lambda url, timeout: MagicMock(status_code=200, json=list),
    )

    with pytest.raises(PydanticAIAdapterError, match="No LLM provider"):
        demo_cli._resolve_demo_pydantic_ai_model_config()


def test_pydantic_ai_model_config_propagates_an_unexpected_probe_error(
    monkeypatch,
) -> None:
    _no_cloud_keys(monkeypatch)

    def explode(url, timeout):
        raise KeyError("bug")

    monkeypatch.setattr(demo_cli.httpx, "get", explode)

    with pytest.raises(KeyError):
        demo_cli._resolve_demo_pydantic_ai_model_config()
