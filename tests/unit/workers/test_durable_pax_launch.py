"""The durable terminal-pax launch: its working directory and its environment.

Two Bodai loops meet here. m#17775: the durable launch had no working
directory, so a Pax worker started where the server runs and its
``repo_context`` read the server's repository. m#17772 (security finding
6): the worker's tmux server is started by the service, so the worker
inherited the service's whole environment -- the operator credential and
the auth secret included.

The commands built here are executed for real (``subprocess``), with the
server environment layered the way tmux layers it -- the server's
variables plus the session's ``-e`` ones -- so the assertions are about
what the worker process actually sees, not about the argv's shape.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from oneiric.adapters.llm.bifrost import RouteKind
import pytest

from mahavishnu.core.errors import ValidationError
from mahavishnu.mcp.tools import worker_contract_tools as tools
from mahavishnu.terminal.adapters.tmux import TmuxTerminalAdapter
from mahavishnu.terminal.manager import (
    PAX_ENV_ALLOWLIST,
    TerminalManager,
    pax_env_allowlist,
    resolve_env_allowlist,
)
from mahavishnu.workers.contract.manager import (
    TMUX_MANAGED_ENV,
    DurableWorkerManager,
    build_launch_command,
    inherited_env_to_unset,
)
from mahavishnu.workers.contract.record import TmuxTarget
from mahavishnu.workers.contract.store import WorkerRecordStore

#: What the Pax worker needs to run (the task's list, verbatim).
REQUIRED_PAX_ENV = (
    "PATH",
    "HOME",
    "TMPDIR",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "MINIMAX_BASE_URL",
    "MINIMAX_API_KEY",
    "MAHAVISHNU_PAX_HOME",
    "MAHAVISHNU_PAX_DATABASE",
    "XDG_CONFIG_HOME",
    "MAHAVISHNU_PAX_MODEL",
    "MAHAVISHNU_PAX_EXECUTABLE",
    "MAHAVISHNU_PROMPT",
)

#: What must never reach a worker.
FORBIDDEN_ENV = (
    "MAHAVISHNU_OPERATOR_CREDENTIAL",
    "MAHAVISHNU_AUTH_SECRET",
    "UNRELATED_SERVICE_TOKEN",
)


def _server_env(tmp_path: Path) -> dict[str, str]:
    """A service environment holding everything a worker needs, and secrets."""
    env = {name: f"value-of-{name}" for name in REQUIRED_PAX_ENV}
    env["PATH"] = os.defpath
    env["HOME"] = str(tmp_path)
    env["TMPDIR"] = str(tmp_path)
    env["LANG"] = "en_US.UTF-8"
    env["LC_ALL"] = "en_US.UTF-8"
    env["LC_CTYPE"] = "en_US.UTF-8"
    env.update(dict.fromkeys(FORBIDDEN_ENV, "do-not-leak"))
    return env


def _run_as_tmux_would(
    argv: list[str], server_env: dict[str, str], session_env: dict[str, str]
) -> tuple[str, dict[str, str]]:
    """Run ``argv`` in the environment a tmux pane would start it in.

    Prints the working directory, then the environment, one ``KEY=VALUE``
    per line (``env -0`` keeps multi-line values apart).
    """
    probe = [*argv, "/bin/sh", "-c", 'pwd; printf "\\0"; /usr/bin/env -0']
    proc = subprocess.run(
        probe,
        env={**server_env, **session_env},
        capture_output=True,
        check=True,
        timeout=10,
    )
    cwd_part, _, env_part = proc.stdout.partition(b"\0")
    seen: dict[str, str] = {}
    for entry in env_part.split(b"\0"):
        if entry:
            key, _, value = entry.decode().partition("=")
            seen[key] = value
    return cwd_part.decode().strip(), seen


class TestPaxEnvironmentAllowlist:
    """The Pax worker's environment is built from an allowlist (finding 6)."""

    def test_allowlist_names_every_required_variable(self) -> None:
        allowed = pax_env_allowlist({"LC_ALL": "C", "LC_CTYPE": "C"})
        for name in REQUIRED_PAX_ENV:
            assert name in allowed, name

    def test_allowlist_never_names_a_credential(self) -> None:
        server_env = dict.fromkeys(FORBIDDEN_ENV, "x")
        allowed = pax_env_allowlist(server_env)
        for name in FORBIDDEN_ENV:
            assert name not in allowed

    def test_allowlist_keeps_the_bifrost_routing_names(self) -> None:
        assert {"OPENAI_BASE_URL", "ANTHROPIC_BASE_URL"} <= PAX_ENV_ALLOWLIST

    def test_only_pax_workers_are_narrowed(self) -> None:
        assert resolve_env_allowlist("terminal-pax", {}) == PAX_ENV_ALLOWLIST
        for worker_type in ("terminal-claude", "terminal-crow", "terminal-shepherd"):
            assert resolve_env_allowlist(worker_type, {}) is None

    def test_unset_list_spares_allowed_explicit_and_tmux_names(self) -> None:
        server_env = {
            "PATH": "/bin",
            "MAHAVISHNU_AUTH_SECRET": "s",
            "MAHAVISHNU_PROMPT_FILE": "/tmp/p",
            "TERM": "xterm",
        }
        unset = inherited_env_to_unset(
            server_env,
            keep={"PATH"},
            explicit={"MAHAVISHNU_PROMPT_FILE": "/tmp/other"},
        )
        assert unset == ("MAHAVISHNU_AUTH_SECRET",)
        assert "TERM" in TMUX_MANAGED_ENV

    def test_pax_worker_process_sees_required_keys_and_no_secret(
        self, tmp_path: Path
    ) -> None:
        server_env = _server_env(tmp_path)
        session_env = {"MAHAVISHNU_STDERR_PATH": str(tmp_path / "err")}
        allowlist = pax_env_allowlist(server_env)
        argv = build_launch_command(
            [],
            unset=inherited_env_to_unset(
                server_env, keep=allowlist, explicit=session_env
            ),
        )

        _, seen = _run_as_tmux_would(argv, server_env, session_env)

        for name in REQUIRED_PAX_ENV:
            assert seen.get(name) == server_env[name], name
        for name in FORBIDDEN_ENV:
            assert name not in seen, name
        # What Mahavishnu hands the launch itself always arrives.
        assert seen["MAHAVISHNU_STDERR_PATH"] == str(tmp_path / "err")

    def test_secret_values_never_reach_the_argv(self, tmp_path: Path) -> None:
        server_env = _server_env(tmp_path)
        argv = build_launch_command(
            ["pax"],
            unset=inherited_env_to_unset(
                server_env, keep=pax_env_allowlist(server_env)
            ),
        )
        assert "do-not-leak" not in " ".join(argv)
        assert "value-of-MINIMAX_API_KEY" not in " ".join(argv)


class TestLaunchCommand:
    """``build_launch_command`` applies the directory and the stripping."""

    def test_nothing_to_apply_leaves_the_command_unchanged(self) -> None:
        assert build_launch_command(["claude", "--x"]) == ["claude", "--x"]
        assert build_launch_command(["echo hi; ls"]) == ["echo hi; ls"]

    def test_cwd_is_where_the_command_starts(self, tmp_path: Path) -> None:
        workdir = tmp_path / "a task's worktree"
        workdir.mkdir()
        argv = build_launch_command([], cwd=str(workdir))
        cwd, _ = _run_as_tmux_would(argv, {"PATH": os.defpath}, {})
        assert Path(cwd).resolve() == workdir.resolve()

    def test_a_lone_string_keeps_its_shell_semantics(self, tmp_path: Path) -> None:
        workdir = tmp_path / "w"
        workdir.mkdir()
        argv = build_launch_command(
            ['printf "%s" "$PWD" > out.txt'], cwd=str(workdir), shell="/bin/sh"
        )
        subprocess.run(argv, check=True, timeout=10, env={"PATH": os.defpath})
        assert Path((workdir / "out.txt").read_text()).resolve() == workdir.resolve()

    def test_a_missing_directory_does_not_run_the_command(self, tmp_path: Path) -> None:
        marker = tmp_path / "ran"
        argv = build_launch_command(
            [f"touch {marker}"], cwd=str(tmp_path / "absent"), shell="/bin/sh"
        )
        proc = subprocess.run(argv, check=False, timeout=10, capture_output=True)
        assert proc.returncode != 0
        assert not marker.exists()


def _durable_manager(tmp_path: Path) -> DurableWorkerManager:
    return DurableWorkerManager(
        store=WorkerRecordStore(tmp_path / "store"),
        publisher=MagicMock(),
        socket_dir=tmp_path / "tmux",
    )


def _fake_tmux(tmp_path: Path) -> TmuxTarget:
    return TmuxTarget(
        socket=str(tmp_path / "tmux" / "x.sock"),
        session="mvs",
        window="@0",
        pane="%3",
        attach_command="tmux -S x.sock attach -t mvs",
    )


class TestDurableSpawn:
    """``DurableWorkerManager.spawn`` uses and records the directory."""

    def test_spawn_starts_in_and_records_the_requested_cwd(
        self, tmp_path: Path
    ) -> None:
        manager = _durable_manager(tmp_path)
        workdir = tmp_path / "repo"
        workdir.mkdir()
        with patch(
            "mahavishnu.workers.contract.manager.create_session",
            return_value=_fake_tmux(tmp_path),
        ) as create:
            result = manager.spawn(
                worker_type="terminal-pax",
                backend="terminal-pax",
                command=[],
                cwd=str(workdir),
            )
        assert result.cwd == str(workdir)
        cwd, _ = _run_as_tmux_would(
            create.call_args.kwargs["command"], {"PATH": os.defpath}, {}
        )
        assert Path(cwd).resolve() == workdir.resolve()
        spawned = [
            c.args[0]
            for c in manager.publisher.emit.call_args_list
            if c.args[1] == "worker.spawned"
        ]
        assert spawned[0]["cwd"] == str(workdir)

    def test_spawn_without_options_is_unchanged(self, tmp_path: Path) -> None:
        manager = _durable_manager(tmp_path)
        with patch(
            "mahavishnu.workers.contract.manager.create_session",
            return_value=_fake_tmux(tmp_path),
        ) as create:
            result = manager.spawn(
                worker_type="terminal-claude",
                backend="claude_tui",
                command=["claude"],
                env={"ANTHROPIC_BASE_URL": "http://gw/anthropic"},
            )
        assert create.call_args.kwargs["command"] == ["claude"]
        assert create.call_args.kwargs["env"] == {
            "ANTHROPIC_BASE_URL": "http://gw/anthropic"
        }
        # The server's directory is where it starts, and it is recorded.
        assert result.cwd == os.getcwd()

    def test_spawn_strips_what_the_allowlist_does_not_name(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        server_env = _server_env(tmp_path)
        # The manager's pane snapshot shells out to tmux, so keep it findable.
        server_env["PATH"] = os.environ.get("PATH", os.defpath)
        for name in list(os.environ):
            monkeypatch.delenv(name, raising=False)
        for name, value in server_env.items():
            monkeypatch.setenv(name, value)
        manager = _durable_manager(tmp_path)
        with patch(
            "mahavishnu.workers.contract.manager.create_session",
            return_value=_fake_tmux(tmp_path),
        ) as create:
            manager.spawn(
                worker_type="terminal-pax",
                backend="terminal-pax",
                command=[],
                env={"MAHAVISHNU_PAX_MODEL": "test:model"},
                env_allowlist=pax_env_allowlist(),
            )
        _, seen = _run_as_tmux_would(
            create.call_args.kwargs["command"],
            server_env,
            create.call_args.kwargs["env"],
        )
        for name in FORBIDDEN_ENV:
            assert name not in seen
        assert seen["MAHAVISHNU_PAX_MODEL"] == "test:model"
        assert seen["MINIMAX_API_KEY"] == server_env["MINIMAX_API_KEY"]


def _pax_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    executable = tmp_path / "pydantic-ai-pax"
    executable.write_text("#!/bin/sh\nexit 0\n")
    executable.chmod(0o700)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.defpath}")
    profile = tmp_path / "pax-profile"
    (profile / "plugins").mkdir(parents=True)
    (profile / "plugins" / "mahavishnu_worker_policy.py").write_text("")
    database = profile / "config.db"
    database.touch()
    monkeypatch.setenv("MAHAVISHNU_PAX_HOME", str(profile))
    monkeypatch.setenv("MAHAVISHNU_PAX_DATABASE", str(database))


def _spawn_mock() -> MagicMock:
    record = SimpleNamespace(state="ready", tmux=None)
    return MagicMock(
        return_value=SimpleNamespace(worker_id="w-1", record=record, pane="%1")
    )


class TestLaunchWorkerTool:
    """``mahavishnu_launch_worker`` threads the directory and the allowlist."""

    def test_pax_launch_uses_and_returns_the_requested_cwd(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _pax_profile(tmp_path, monkeypatch)
        workdir = tmp_path / "task repo"
        workdir.mkdir()
        manager = MagicMock()
        manager.spawn = _spawn_mock()
        monkeypatch.setattr(tools, "_durable_manager", manager)
        out = asyncio.run(
            tools.mahavishnu_launch_worker(
                "review this",
                worker_type="terminal-pax",
                model="test:explicit",
                cwd=str(workdir),
            )
        )
        kwargs = manager.spawn.call_args.kwargs
        assert kwargs["cwd"] == str(workdir.resolve())
        assert out["cwd"] == str(workdir.resolve())

    def test_pax_launch_hands_spawn_the_pax_allowlist(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _pax_profile(tmp_path, monkeypatch)
        monkeypatch.setenv("MAHAVISHNU_OPERATOR_CREDENTIAL", "do-not-leak")
        monkeypatch.setenv("MAHAVISHNU_AUTH_SECRET", "do-not-leak")
        manager = MagicMock()
        manager.spawn = _spawn_mock()
        monkeypatch.setattr(tools, "_durable_manager", manager)
        asyncio.run(
            tools.mahavishnu_launch_worker(
                "review this", worker_type="terminal-pax", model="test:explicit"
            )
        )
        kwargs = manager.spawn.call_args.kwargs
        allowlist = kwargs["env_allowlist"]
        for name in REQUIRED_PAX_ENV:
            if not name.startswith("LC_"):
                assert name in allowlist, name
        assert "MAHAVISHNU_OPERATOR_CREDENTIAL" not in allowlist
        assert "MAHAVISHNU_AUTH_SECRET" not in allowlist
        assert "MAHAVISHNU_OPERATOR_CREDENTIAL" not in (kwargs["env"] or {})

    def test_non_pax_launch_inherits_as_before(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        manager = MagicMock()
        manager.spawn = _spawn_mock()
        monkeypatch.setattr(tools, "_durable_manager", manager)
        out = asyncio.run(tools.mahavishnu_launch_worker("x", command=["claude"]))
        kwargs = manager.spawn.call_args.kwargs
        assert kwargs["env_allowlist"] is None
        assert kwargs["cwd"] is None
        assert kwargs["command"] == ["claude"]
        assert kwargs["env"] is None
        assert out["cwd"] == os.getcwd()

    @pytest.mark.parametrize("bad", ["relative/dir", "/definitely/not/here", ""])
    def test_unusable_cwd_fails_before_spawning(
        self, monkeypatch: pytest.MonkeyPatch, bad: str
    ) -> None:
        manager = MagicMock()
        manager.spawn = _spawn_mock()
        monkeypatch.setattr(tools, "_durable_manager", manager)
        with pytest.raises(ValidationError, match="cwd"):
            asyncio.run(tools.mahavishnu_launch_worker("x", cwd=bad))
        manager.spawn.assert_not_called()

    def test_run_with_settle_forwards_cwd(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        manager = MagicMock()
        manager.spawn = _spawn_mock()
        monkeypatch.setattr(tools, "_durable_manager", manager)
        monkeypatch.setattr(tools, "_settle_mcp", None)
        monkeypatch.setattr(
            tools, "persist_initial_async", AsyncMock(return_value=None)
        )
        monkeypatch.setattr(tools, "persist_transition", AsyncMock(return_value=None))

        async def run() -> dict[str, Any]:
            return await tools.mahavishnu_worker_run_with_settle(
                "task",
                bindings=[{"path": "a.py", "base": "old"}],
                cwd=str(tmp_path),
            )

        asyncio.run(run())
        assert manager.spawn.call_args.kwargs["cwd"] == str(tmp_path.resolve())


def _router(*, enabled: bool, routes: set[RouteKind]) -> SimpleNamespace:
    return SimpleNamespace(
        _settings=SimpleNamespace(
            enabled=enabled,
            routes=routes,
            anthropic_base_url="http://127.0.0.1:8471/anthropic",
        )
    )


class TestTerminalManagerLaunch:
    """The pool path: the terminal manager narrows Pax and nothing else."""

    async def test_pax_session_gets_the_allowlist(self) -> None:
        adapter = MagicMock(adapter_name="mock")
        adapter.launch_session = AsyncMock(return_value="s-1")
        with patch(
            "mahavishnu.terminal.manager.get_router",
            return_value=_router(enabled=False, routes=set()),
        ):
            await TerminalManager(adapter).launch_sessions(
                "pax",
                worker_type="terminal-pax",
                env_overrides={"MAHAVISHNU_PAX_MODEL": "test:m"},
            )
        kwargs = adapter.launch_session.call_args.kwargs
        assert kwargs["env_allowlist"] >= PAX_ENV_ALLOWLIST
        assert "MAHAVISHNU_OPERATOR_CREDENTIAL" not in kwargs["env_allowlist"]
        assert "MAHAVISHNU_AUTH_SECRET" not in kwargs["env_allowlist"]
        assert kwargs["env"] == {"MAHAVISHNU_PAX_MODEL": "test:m"}

    async def test_claude_session_keeps_bifrost_injection_and_inheritance(
        self,
    ) -> None:
        adapter = MagicMock(adapter_name="mock")
        adapter.launch_session = AsyncMock(return_value="s-1")
        with patch(
            "mahavishnu.terminal.manager.get_router",
            return_value=_router(enabled=True, routes={RouteKind.CLAUDE_ROUTE}),
        ):
            await TerminalManager(adapter).launch_sessions(
                "claude",
                worker_type="terminal-claude",
                env_overrides={"MAHAVISHNU_PROMPT_FILE": "/tmp/p"},
            )
        adapter.launch_session.assert_awaited_once_with(
            "claude",
            80,
            24,
            worker_type="terminal-claude",
            env={
                "ANTHROPIC_BASE_URL": "http://127.0.0.1:8471/anthropic",
                "MAHAVISHNU_PROMPT_FILE": "/tmp/p",
            },
        )

    async def test_cwd_is_forwarded_only_when_set(self) -> None:
        adapter = MagicMock(adapter_name="mock")
        adapter.launch_session = AsyncMock(return_value="s-1")
        with patch(
            "mahavishnu.terminal.manager.get_router",
            return_value=_router(enabled=False, routes=set()),
        ):
            manager = TerminalManager(adapter)
            await manager.launch_sessions("c", worker_type="terminal-claude")
            assert "cwd" not in adapter.launch_session.call_args.kwargs
            await manager.launch_sessions(
                "c", worker_type="terminal-claude", cwd="/srv/repo"
            )
        assert adapter.launch_session.call_args.kwargs["cwd"] == "/srv/repo"


class TestTmuxAdapterForwarding:
    """The tmux adapter carries both options to the durable manager."""

    async def test_options_reach_spawn(self) -> None:
        manager = MagicMock()
        manager.spawn.return_value = SimpleNamespace(worker_id="w-1")
        adapter = TmuxTerminalAdapter(manager)
        allowlist = frozenset({"PATH"})
        await adapter.launch_session(
            "pax", worker_type="terminal-pax", cwd="/srv/repo", env_allowlist=allowlist
        )
        kwargs = manager.spawn.call_args.kwargs
        assert kwargs["cwd"] == "/srv/repo"
        assert kwargs["env_allowlist"] == allowlist

    async def test_unset_options_leave_the_spawn_call_unchanged(self) -> None:
        manager = MagicMock()
        manager.spawn.return_value = SimpleNamespace(worker_id="w-1")
        adapter = TmuxTerminalAdapter(manager)
        await adapter.launch_session("claude", env={"A": "1"})
        manager.spawn.assert_called_once_with(
            worker_type="terminal-claude",
            backend="claude_tui",
            command=["claude"],
            env={"A": "1"},
        )
