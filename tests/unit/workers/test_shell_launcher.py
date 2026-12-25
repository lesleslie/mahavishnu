"""Phase 7: generated launcher, readiness handshake and prompt fidelity."""

from __future__ import annotations

import asyncio
import hashlib
import os
import pathlib
import shutil
import stat
import subprocess
import tempfile
from typing import Any

import pytest

from mahavishnu.core.status import WorkerStatus
from mahavishnu.workers import shell_backend
from mahavishnu.workers.registry import (
    LAUNCH_READY_ENV_VAR,
    PROMPT_ENV_VAR,
    PROMPT_FILE_ENV_VAR,
    WORKER_REGISTRY,
    RuntimeKind,
    WorkerConfig,
)
from mahavishnu.workers.shell_backend import (
    READY_MARKER_PREFIX,
    ShellWorker,
    build_delivery_record,
    evaluate_claude_result_frame,
    evaluate_pax_result_file,
    read_launch_markers,
    render_launcher,
)

pytestmark = pytest.mark.unit


def _probe_config(
    *,
    worker_type: str = "terminal-probe",
    command: str | None = None,
) -> WorkerConfig:
    return WorkerConfig(
        name="probe",
        worker_type=worker_type,
        command=command
        or (
            'printf "%s" "$MAHAVISHNU_PROMPT"; '
            'printf "\\n__MAHAVISHNU_DONE__ rc=%s\\n" "$?"'
        ),
        category=WORKER_REGISTRY["terminal-claude"].category,
        completion_markers=["__MAHAVISHNU_DONE__"],
        runtime_kind=RuntimeKind.SHELL,
        one_shot=True,
        default_timeout=5,
    )


def _write_ready_from_prompt(env: dict[str, str]) -> None:
    data = pathlib.Path(env[PROMPT_FILE_ENV_VAR]).read_bytes()
    pathlib.Path(env[LAUNCH_READY_ENV_VAR]).write_text(
        f"{READY_MARKER_PREFIX} prompt_bytes={len(data)} "
        f"sha256={hashlib.sha256(data).hexdigest()}\n",
        encoding="utf-8",
    )


class _CapturingManager:
    """Captures the launch command/environment and shows a settable pane."""

    def __init__(self, *, ready: bool = True) -> None:
        self.command = ""
        self.env: dict[str, str] = {}
        self.pane = ""
        self.ready = ready
        self.captures = 0

    async def launch_sessions(self, command, count, worker_type, env_overrides=None):
        self.command = command
        self.env = dict(env_overrides or {})
        if self.ready:
            _write_ready_from_prompt(self.env)
        return ["sess-1"]

    async def send_command(self, session_id: str, command: str) -> None:
        raise AssertionError("a one-shot worker must not type into the session")

    async def capture_output(self, session_id: str, lines: int | None = None) -> str:
        self.captures += 1
        return self.pane

    async def close_session(self, session_id: str) -> None:
        return None


def _link_tools(bindir: pathlib.Path, names: tuple[str, ...]) -> None:
    for name in names:
        source = shutil.which(name)
        if source is not None:
            (bindir / name).symlink_to(source)


def _run_launcher(env: dict[str, str], *, extra_env: dict[str, str] | None = None):
    launcher = pathlib.Path(env[PROMPT_FILE_ENV_VAR]).parent
    scripts = list(launcher.glob("launch-*.sh"))
    assert len(scripts) == 1, scripts
    process_env = {**os.environ, **env, **(extra_env or {})}
    return subprocess.run(
        ["/bin/sh", str(scripts[0])],
        env=process_env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )


class TestGeneratedLauncher:
    def test_launcher_reads_exports_ready_and_execs_the_registry_command(
        self, tmp_path: pathlib.Path
    ) -> None:
        config = _probe_config(command='printf "%s" "$MAHAVISHNU_PROMPT"')
        manager = _CapturingManager(ready=False)
        worker = ShellWorker(config=config, terminal_manager=manager)

        asyncio.run(worker.start(prompt="prompt with 'quotes'\n\n"))

        launcher = pathlib.Path(manager.command.split(" ", 1)[1].strip("'"))
        prompt_file = pathlib.Path(manager.env[PROMPT_FILE_ENV_VAR])
        ready_file = pathlib.Path(manager.env[LAUNCH_READY_ENV_VAR])
        assert launcher.parent == prompt_file.parent
        assert stat.S_IMODE(launcher.stat().st_mode) == 0o600
        assert not launcher.stat().st_mode & (
            stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
        )
        assert manager.command.startswith("sh ")

        result = _run_launcher(manager.env)

        assert result.returncode == 0, result.stderr
        assert result.stdout == "prompt with 'quotes'\n\n"
        failure, ready = read_launch_markers(ready_file)
        assert failure is None
        assert ready is not None
        data = b"prompt with 'quotes'\n\n"
        assert ready["prompt_bytes"] == str(len(data))
        assert ready["sha256"] == hashlib.sha256(data).hexdigest()

        launcher_text = launcher.read_text()
        assert f"export {PROMPT_ENV_VAR}" in launcher_text
        assert READY_MARKER_PREFIX in launcher_text
        assert "exec sh -c " in launcher_text
        assert "prompt with 'quotes'" not in launcher_text

    def test_launcher_makes_the_preserved_path_policy_explicit(self) -> None:
        """Phase 7 states which toolchain resolution it preserves: login shells."""
        launcher = render_launcher(WORKER_REGISTRY["terminal-claude"], "acceptEdits")
        assert "sh -lc" in launcher
        assert "unset PATH" not in launcher
        assert "PATH=" not in launcher

    def test_dispatch_files_are_private_and_removed_after_the_run(self) -> None:
        manager = _CapturingManager()
        config = _probe_config()
        worker = ShellWorker(config=config, terminal_manager=manager)
        asyncio.run(worker.start(prompt="hello"))

        prompt_file = pathlib.Path(manager.env[PROMPT_FILE_ENV_VAR])
        ready_file = pathlib.Path(manager.env[LAUNCH_READY_ENV_VAR])
        launcher = pathlib.Path(manager.command.split(" ", 1)[1].strip("'"))
        directory = prompt_file.parent
        assert directory == ready_file.parent == launcher.parent
        assert stat.S_IMODE(prompt_file.stat().st_mode) == 0o600
        assert stat.S_IMODE(ready_file.stat().st_mode) == 0o600

        manager.pane = '{"type":"result","result":"ok"}\n__MAHAVISHNU_DONE__ rc=0\n'
        result = asyncio.run(worker.execute({"prompt": "hello"}))

        assert result.status is WorkerStatus.COMPLETED
        assert not prompt_file.exists()
        assert not launcher.exists()
        assert not ready_file.exists()
        assert not directory.exists()

    def test_stderr_file_is_created_from_the_registry_command_not_the_launch(
        self,
    ) -> None:
        config = WorkerConfig(
            name="probe",
            worker_type="terminal-probe",
            command=(
                'printf "%s" "$MAHAVISHNU_PROMPT" '
                '2>>"${MAHAVISHNU_STDERR_PATH:-/dev/null}"; '
                'printf "\\n__MAHAVISHNU_DONE__ rc=%s\\n" "$?"'
            ),
            category=WORKER_REGISTRY["terminal-claude"].category,
            completion_markers=["__MAHAVISHNU_DONE__"],
            runtime_kind=RuntimeKind.SHELL,
            one_shot=True,
        )
        manager = _CapturingManager()
        worker = ShellWorker(config=config, terminal_manager=manager)

        asyncio.run(worker.start(prompt="hello"))

        # The rendered launch is "sh <launcher>" and never names the stderr
        # variable; the decision must still come from the registry command.
        assert shell_backend.STDERR_PATH_ENV_VAR not in manager.command
        assert shell_backend.STDERR_PATH_ENV_VAR in manager.env
        # The launcher's exec line carries the registry command, stderr check included.
        launcher = pathlib.Path(manager.command.split(" ", 1)[1].strip("'"))
        assert shell_backend.STDERR_PATH_ENV_VAR in launcher.read_text()
        asyncio.run(worker.stop())
        assert not os.path.exists(manager.env[shell_backend.STDERR_PATH_ENV_VAR])


class TestReadinessHandshake:
    async def test_ready_reports_verified_delivery_and_transitions_the_observer(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(shell_backend, "_POLL_INTERVAL_SECONDS", 0)
        manager = _CapturingManager()
        events: list[tuple[str, dict[str, Any]]] = []
        config = _probe_config()
        worker = ShellWorker(config=config, terminal_manager=manager)
        worker.set_dispatch_observer(
            lambda event, payload: events.append((event, payload))
        )
        await worker.start(prompt="hello")
        manager.pane = "__MAHAVISHNU_DONE__ rc=0\n"

        result = await worker.execute({"prompt": "hello"})

        assert result.status is WorkerStatus.COMPLETED
        assert result.metadata["delivery_fidelity"] == "verified"
        assert result.metadata["prompt_bytes"] == 5
        assert result.metadata["launcher_prompt_bytes"] == 5
        assert events and events[0][0] == "ready"
        payload = events[0][1]
        assert payload["delivery_fidelity"] == "verified"
        assert payload["prompt_bytes"] == 5
        assert payload["ready_latency_seconds"] >= 0.0

    async def test_truncated_prompt_file_is_a_fidelity_mismatch(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(shell_backend, "_POLL_INTERVAL_SECONDS", 0)
        manager = _CapturingManager(ready=False)
        config = _probe_config()
        worker = ShellWorker(config=config, terminal_manager=manager)
        await worker.start(prompt="complete prompt")
        prompt_file = pathlib.Path(manager.env[PROMPT_FILE_ENV_VAR])

        # The launcher reads the file after start(); truncate it first.
        prompt_file.write_text("complete", encoding="utf-8")
        run = _run_launcher(manager.env)
        assert run.returncode == 0
        manager.pane = run.stdout
        result = await worker.execute({"prompt": "complete prompt"})

        assert result.status is WorkerStatus.COMPLETED
        assert result.metadata["delivery_fidelity"] == "mismatch"
        assert result.metadata["launcher_prompt_bytes"] == 8

    async def test_no_hashing_tool_reports_unverified(
        self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(shell_backend, "_POLL_INTERVAL_SECONDS", 0)
        tools = tmp_path / "bin"
        tools.mkdir()
        _link_tools(tools, ("cat", "wc", "tr", "sh"))
        manager = _CapturingManager(ready=False)
        worker = ShellWorker(config=_probe_config(), terminal_manager=manager)
        await worker.start(prompt="hello")
        result = _run_launcher(manager.env, extra_env={"PATH": str(tools)})
        assert result.returncode == 0, result.stderr
        assert (
            "sha256=unavailable"
            in pathlib.Path(manager.env[LAUNCH_READY_ENV_VAR]).read_text()
        )
        delivery = build_delivery_record(
            {"prompt_bytes": "5", "sha256": "unavailable"},
            expected_prompt_bytes=5,
            expected_prompt_sha256=hashlib.sha256(b"hello").hexdigest(),
            ready_latency_seconds=0.0,
        )
        assert delivery.delivery_fidelity == "unverified"

        manager.pane = "__MAHAVISHNU_DONE__ rc=0\n"
        result = await worker.execute({"prompt": "hello"})
        assert result.status is WorkerStatus.COMPLETED
        assert result.metadata["delivery_fidelity"] == "unverified"

    async def test_readiness_timeout_is_a_failure_not_a_cli_timeout(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(shell_backend, "_READINESS_TIMEOUT_SECONDS", 0.05)
        monkeypatch.setattr(shell_backend, "_READY_POLL_INTERVAL_SECONDS", 0.005)
        manager = _CapturingManager(ready=False)
        worker = ShellWorker(config=_probe_config(), terminal_manager=manager)
        await worker.start(prompt="hello")

        result = await worker.execute({"prompt": "hello"})

        assert result.status is WorkerStatus.FAILED
        assert "readiness" in (result.error or "").lower()
        assert result.metadata["condition"] == "readiness_timeout"
        assert result.metadata["readiness_error"] is True

    async def test_launcher_exiting_before_ready_is_a_readiness_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(shell_backend, "_READINESS_TIMEOUT_SECONDS", 0.2)
        monkeypatch.setattr(shell_backend, "_READY_POLL_INTERVAL_SECONDS", 0.005)
        manager = _CapturingManager(ready=False)
        worker = ShellWorker(config=_probe_config(), terminal_manager=manager)
        await worker.start(prompt="hello")
        # Remove the prompt file so the real launcher exits before READY.
        pathlib.Path(manager.env[PROMPT_FILE_ENV_VAR]).unlink()
        run = _run_launcher(manager.env)
        assert run.returncode == 66

        result = await worker.execute({"prompt": "hello"})

        assert result.status is WorkerStatus.FAILED
        assert "readiness" in (result.error or "").lower()
        assert result.metadata["condition"] == "launcher_exit_before_ready"
        assert result.metadata["launcher_failure"]["reason"] == "prompt_file_unreadable"

    async def test_exec_failure_after_ready_is_distinct_from_readiness_timeout(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(shell_backend, "_READINESS_TIMEOUT_SECONDS", 0.2)
        monkeypatch.setattr(shell_backend, "_READY_POLL_INTERVAL_SECONDS", 0.005)
        # Run the launcher with a PATH that can read/hash but has no `sh`,
        # so READY is written and the exec of the registry command fails 127.
        bindir = pathlib.Path(tempfile.mkdtemp())
        _link_tools(bindir, ("cat", "wc", "tr", "shasum", "sha256sum"))
        manager = _CapturingManager(ready=False)
        worker = ShellWorker(config=_probe_config(), terminal_manager=manager)
        await worker.start(prompt="hello")
        run = _run_launcher(manager.env, extra_env={"PATH": str(bindir)})
        assert run.returncode == 127
        manager.pane = ""

        result = await worker.execute({"prompt": "hello"})

        assert result.status is WorkerStatus.FAILED
        assert result.metadata["condition"] == "launcher_exec_failed"
        assert "exec" in (result.error or "").lower()
        assert "readiness" in (result.error or "").lower()


class TestResultContract:
    def test_pax_result_file_missing_or_non_success_is_a_failure(
        self, tmp_path: pathlib.Path
    ) -> None:
        missing = evaluate_pax_result_file(tmp_path / "missing.json")
        assert not missing.ok
        assert "missing structured result" in (missing.error or "")

        empty = tmp_path / "empty.json"
        empty.write_text("", encoding="utf-8")
        assert not evaluate_pax_result_file(empty).ok

        failed = tmp_path / "failed.json"
        failed.write_text(
            '{"is_error": true, "status": "completed", "final_text": "x"}',
            encoding="utf-8",
        )
        contract = evaluate_pax_result_file(failed)
        assert not contract.ok
        assert "is_error" in (contract.error or "")

        no_payload = tmp_path / "no_payload.json"
        no_payload.write_text(
            '{"subtype": "success", "is_error": false}', encoding="utf-8"
        )
        assert not evaluate_pax_result_file(no_payload).ok

        ok = tmp_path / "ok.json"
        ok.write_text(
            '{"status": "completed", "exit_reason": "completed", "is_error": false, '
            '"final_text": "answer", "usage": {"requests": 1}}',
            encoding="utf-8",
        )
        good = evaluate_pax_result_file(ok)
        assert good.ok
        assert good.metadata["usage"] == {"requests": 1}

    def test_claude_frame_with_is_error_true_fails_even_on_exit_zero(self) -> None:
        pane = (
            '{"type":"result","subtype":"success","is_error":true,"result":"x"}\n'
            "__MAHAVISHNU_DONE__ rc=0\n"
        )
        contract = evaluate_claude_result_frame(pane)
        assert not contract.ok
        assert "is_error" in (contract.error or "")

        missing_payload = evaluate_claude_result_frame(
            '{"type":"result","subtype":"success","is_error":false}\n'
        )
        assert not missing_payload.ok

    async def test_worker_reports_exit_zero_with_is_error_as_failed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(shell_backend, "_POLL_INTERVAL_SECONDS", 0)
        manager = _CapturingManager()
        config = WORKER_REGISTRY["terminal-claude"]
        worker = ShellWorker(config=config, terminal_manager=manager)
        await worker.start(prompt="do the thing")
        manager.pane = (
            '{"type":"result","subtype":"success","is_error":true,"result":"x"}\n'
            "__MAHAVISHNU_DONE__ rc=0\n"
        )

        result = await worker.execute({"prompt": "do the thing"})

        assert result.status is WorkerStatus.FAILED
        assert result.exit_code == 0
        assert "is_error" in (result.error or "")

    async def test_pax_missing_result_file_fails_on_zero_exit(
        self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(shell_backend, "_POLL_INTERVAL_SECONDS", 0)
        executable = tmp_path / "pydantic-ai-pax"
        executable.write_text(
            '#!/bin/sh\nprintf "\\n__MAHAVISHNU_DONE__ rc=0\\n"\n', encoding="utf-8"
        )
        executable.chmod(0o700)
        monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.defpath}")
        profile = tmp_path / "profile"
        (profile / "plugins").mkdir(parents=True)
        (profile / "plugins" / "mahavishnu_worker_policy.py").write_text("")
        database = profile / "config.db"
        database.touch()
        monkeypatch.setenv("MAHAVISHNU_PAX_HOME", str(profile))
        monkeypatch.setenv("MAHAVISHNU_PAX_DATABASE", str(database))
        manager = _CapturingManager()
        config = WORKER_REGISTRY["terminal-pax"]
        worker = ShellWorker(
            config=config,
            terminal_manager=manager,
            model="test:explicit",
        )
        await worker.start(prompt="do the thing")
        manager.pane = "\n__MAHAVISHNU_DONE__ rc=0\n"

        result = await worker.execute({"prompt": "do the thing"})

        assert result.status is WorkerStatus.FAILED
        assert result.exit_code == 0
        assert "missing structured result" in (result.error or "")
