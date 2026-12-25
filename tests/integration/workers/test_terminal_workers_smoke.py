"""Smoke-test the pool-capable worker rows end to end.

Per task 2.9 of the capability refactor plan, this confirms the
tmux_adapter Stage 1 fix works for every worker row that can back a
pool, not just terminal-claude.

After the row review of 2026-12-15 the registry carries four rows, of
which three are pool-capable: ``terminal-claude``, ``terminal-pax`` and
``shepherd`` (``mahavishnu.workers.registry.pool_capable_worker_types``
is the authority).

The two AI rows are one-shot workers. A one-shot pool launches a
session per *task* rather than at spawn time, because the prompt rides
the launch command -- so the smoke test has to submit a task with a
prompt before a pane exists at all. That is the shape this test
exercises, and it is why the earlier version of this file skipped
every row and asserted nothing.

``shepherd`` is an isolated worker: it has no terminal pane and no
completion marker, and its confined execution does not run under pytest
(see ``tests/integration/test_shepherd_backend.py``). It is covered
here as far as the pool path goes -- the pool comes up with a live
worker -- and skipped with a reason when the ``shepherd-ai`` package or
a writable root is missing.

The two AI rows are exercised through a mock terminal adapter, so no CLI
runs and no model is called. The completion marker the assertion looks
for is the one the mock adapter emits for the row's command template:
what this proves is that the pool path launches the row and that the
marker's detection works, not that a real CLI would print it.
"""

from __future__ import annotations

import hashlib
import importlib.util
import pathlib
import shutil
from typing import TYPE_CHECKING, Any, ClassVar

import pytest

from mahavishnu.core.config import get_settings
from mahavishnu.mcp.protocols.message_bus import MessageBus
from mahavishnu.pools import PoolConfig
from mahavishnu.pools.manager import PoolManager
from mahavishnu.terminal.adapters.mock import MockTerminalAdapter
from mahavishnu.workers.pax_launch import (
    PAX_DATABASE_ENV,
    PAX_HOME_ENV,
    PAX_WORKER_TYPE,
)
from mahavishnu.workers.registry import (
    LAUNCH_READY_ENV_VAR,
    PROMPT_FILE_ENV_VAR,
    RESULT_FILE_ENV_VAR,
    RuntimeKind,
    get_worker_config,
    pool_capable_worker_types,
)
from mahavishnu.workers.shell_backend import READY_MARKER_PREFIX

if TYPE_CHECKING:
    from pathlib import Path

#: The pool-capable rows that are one-shot shell workers. Derived from
#: the registry rather than listed, so a new one-shot row joins the
#: coverage instead of silently escaping it.
_ONE_SHOT_ROWS = tuple(
    worker_type
    for worker_type in sorted(pool_capable_worker_types())
    if (config := get_worker_config(worker_type)) is not None
    and config.one_shot
    and config.runtime_kind is RuntimeKind.SHELL
)


class _PoolableMockTerminalAdapter(MockTerminalAdapter):
    """MockTerminalAdapter + the contract gaps the smoke test depends on.

    - ``launch_sessions(command, count)`` — plural form that workers call;
      upstream MockTerminalAdapter only implements ``launch_session``.
    - Auto-injected REPL prompt markers so the smoke test's marker-in-output
      assertion can succeed for every one-shot worker type. Without this,
      the mock's generic "[Mock: ...]" output would never contain the
      worker-specific completion markers ($ / >>> / In [ / etc.).
    """

    # command substring → list of completion markers the mock should emit.
    # Mirrors the registry's own command templates: the Claude row names
    # the ``claude`` binary, the Pax row names its executable through the
    # ``MAHAVISHNU_PAX_EXECUTABLE`` environment variable.
    _PROMPT_MARKERS: ClassVar[dict[str, tuple[str, ...]]] = {
        "claude": ("__MAHAVISHNU_DONE__",),
        "MAHAVISHNU_PAX_EXECUTABLE": ("__MAHAVISHNU_DONE__",),
    }

    async def launch_sessions(
        self,
        command: str,
        count: int,
        worker_type: str = "terminal-claude",
        env_overrides: dict[str, str] | None = None,
    ) -> list[str]:
        env = dict(env_overrides or {})
        prompt_file = env.get(PROMPT_FILE_ENV_VAR)
        ready_file = env.get(LAUNCH_READY_ENV_VAR)
        if prompt_file and ready_file:
            data = pathlib.Path(prompt_file).read_bytes()
            pathlib.Path(ready_file).write_text(
                f"{READY_MARKER_PREFIX} prompt_bytes={len(data)} "
                f"sha256={hashlib.sha256(data).hexdigest()}\n",
                encoding="utf-8",
            )
        result_file = env.get(RESULT_FILE_ENV_VAR)
        if result_file:
            pathlib.Path(result_file).write_text(
                '{"status": "completed", "exit_reason": "completed", '
                '"is_error": false, "final_text": "smoke test prompt"}',
                encoding="utf-8",
            )
        sessions: list[str] = []
        for _ in range(count):
            session_id = await self.launch_session(command)
            buf = self._sessions[session_id]["output_buffer"]
            # The readiness handshake now rides a file; the pane still needs
            # the completion marker and, for the transitional Claude row, its
            # stream-json result frame.
            if worker_type == "terminal-claude":
                buf.append(
                    '{"type":"result","subtype":"success","is_error":false,'
                    '"result":"smoke test prompt __MAHAVISHNU_DONE__"}'
                )
            else:
                buf.append("smoke test prompt __MAHAVISHNU_DONE__")
            buf.append("__MAHAVISHNU_DONE__")
            sessions.append(session_id)
        return sessions

    async def launch_session(
        self,
        command: str,
        columns: int = 80,
        rows: int = 24,
        **kwargs: object,
    ) -> str:
        return await super().launch_session(command, columns, rows, **kwargs)


@pytest.fixture
def pool_manager() -> PoolManager:
    """Return a pool manager wired to the mock terminal adapter."""
    return PoolManager(
        terminal_manager=_PoolableMockTerminalAdapter(),
        message_bus=MessageBus(),
    )


def _pax_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point the Pax worker at an isolated profile.

    The Pax row refuses to inherit an ambient profile, so it requires an
    absolute path to a real file inside the profile root, and the root
    itself. The smoke test never runs Pax; it only needs the worker's own
    readiness checks to pass.

    Args:
        tmp_path: Pytest-provided temporary directory.
        monkeypatch: Pytest's environment patcher.
    """
    profile = tmp_path / "pax-profile"
    (profile / "plugins").mkdir(parents=True)
    (profile / "plugins" / "mahavishnu_worker_policy.py").write_text(
        "", encoding="utf-8"
    )
    database = profile / "pax-smoke.db"
    database.write_text("", encoding="utf-8")
    monkeypatch.setenv(PAX_HOME_ENV, str(profile))
    monkeypatch.setenv(PAX_DATABASE_ENV, str(database))


@pytest.mark.integration
@pytest.mark.mcp
@pytest.mark.asyncio
async def test_one_shot_rows_run_a_task_and_print_their_marker(
    pool_manager: PoolManager,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every one-shot pool-capable row runs a task and prints its marker."""
    _pax_database(tmp_path, monkeypatch)
    covered: list[str] = []
    skipped: list[tuple[str, str]] = []

    for worker_type in _ONE_SHOT_ROWS:
        config = get_worker_config(worker_type)
        assert config is not None, f"{worker_type} is not in the worker registry"
        if config.requires_tool and not shutil.which(config.requires_tool):
            skipped.append((worker_type, f"tool {config.requires_tool!r} not on PATH"))
            continue

        pool_config = PoolConfig(
            name=f"smoke-{worker_type}",
            pool_type="mahavishnu",
            worker_type=worker_type,
            min_workers=1,
            max_workers=1,
        )
        pool_id = await pool_manager.spawn_pool("mahavishnu", pool_config)
        try:
            task: dict[str, Any] = {
                "prompt": "smoke test prompt",
                "timeout": 30,
            }
            if worker_type == PAX_WORKER_TYPE:
                # The Pax row refuses to inherit a saved model; it needs
                # an explicit one or a usable route.
                task["model"] = "minimax:smoke-test"
            result = await pool_manager.execute_on_pool(pool_id, task)
        finally:
            await pool_manager.close_pool(pool_id)

        assert result["status"] == "completed", (
            f"{worker_type} task did not complete: {result!r}"
        )
        for marker in config.completion_markers:
            assert marker in (result.get("output") or ""), (
                f"{worker_type} pane never printed marker {marker!r}; "
                f"got: {result.get('output')!r}"
            )
        covered.append(worker_type)

    if not covered:
        pytest.skip(
            f"no one-shot pool-capable row could be exercised "
            f"(missing tool/env): {skipped}"
        )
    assert set(covered) <= set(_ONE_SHOT_ROWS)


@pytest.mark.integration
@pytest.mark.mcp
@pytest.mark.asyncio
async def test_shepherd_pool_comes_up_with_a_live_worker(
    pool_manager: PoolManager,
    tmp_path: Path,
) -> None:
    """The isolated row builds a pool with a live worker.

    Shepherd has no terminal pane and no completion marker -- it is an
    isolated worker, not a shell worker -- so what the pool path has to
    prove here is that the row is buildable and the pool comes up with a
    worker in it. The confined execution that runs a task is covered by
    ``tests/integration/test_shepherd_backend.py``, which cannot run
    under pytest either.
    """
    if "terminal-shepherd" not in pool_capable_worker_types():
        pytest.skip("shepherd is not pool-capable")
    if importlib.util.find_spec("shepherd") is None:
        pytest.skip("the shepherd-ai package is not installed")

    writable_root = tmp_path / "shepherd-workspace"
    writable_root.mkdir(parents=True, exist_ok=True)
    pool_config = PoolConfig(
        name="smoke-shepherd",
        pool_type="mahavishnu",
        worker_type="terminal-shepherd",
        min_workers=1,
        max_workers=1,
        writable_root=str(writable_root),
    )
    pool_id = await pool_manager.spawn_pool("mahavishnu", pool_config)
    try:
        pools = {pool["pool_id"]: pool for pool in await pool_manager.list_pools()}
    finally:
        await pool_manager.close_pool(pool_id)

    status = pools[pool_id]
    assert status["status"] in {"running", "idle"}, f"shepherd pool: {status!r}"
    assert status.get("workers", 0) >= 1, f"shepherd pool: {status!r}"


def test_pool_capable_rows_are_the_ones_the_registry_declares() -> None:
    """The pool allowlist and the registry agree on the surviving rows."""
    settings = get_settings()
    declared = {entry.worker_type for entry in settings.worker_registry.entries}
    capable = pool_capable_worker_types()
    # Every pool-capable row is either declared in settings or inherited
    # from the in-code registry (shepherd is the latter).
    assert capable <= declared | {"terminal-shepherd"}
    assert "terminal-crow" not in capable
