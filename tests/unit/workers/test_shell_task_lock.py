"""Serialisation of concurrent shell dispatches -- CWE-362 regression.

Shepherd keys a task by its import path, so every shell dispatch resolves to
the same callable and the command travels as a task argument, not a closure.
Two concurrent dispatches on one worker share a workspace; the per-worker
lock serialises them so they cannot race over it.

These tests observe the command at the moment the substrate would run it --
the ``args`` mapping handed to ``Workspace.run``.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import pytest

from mahavishnu.workers import shepherd_backend as _sb_module

# ``stub_shepherd`` is a module-local fixture (it patches ``shepherd``'s
# symbols on the backend module, which is why it cannot live in conftest).
# Importing it is the supported way to share a fixture across modules; the
# alternative is duplicating ~90 lines of substrate doubles.
from tests.unit.workers.test_shepherd_backend import (  # noqa: F401  # pytest fixture
    stub_shepherd,
)

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.usefixtures("stub_shepherd")


def _worker_cls() -> Any:
    from mahavishnu.workers import shepherd_backend

    return shepherd_backend


async def _observe_staged_commands(worker: Any) -> list[str]:
    """Run two concurrent shell dispatches; return what each run saw.

    The observation point is inside ``Workspace.run`` -- after the command was
    attached, at the moment the substrate would execute the task.
    """
    sb = _worker_cls()
    original_run = sb.ShepherdWorkspace.run
    observed: list[str] = []

    async def _run(self: Any, task_ref: Any, **kwargs: Any) -> Any:
        # Yield first. The stub's ``run`` is synchronous, so without an await
        # point here the two dispatches cannot interleave at all and the test
        # would pass whether or not the lock exists -- verified: it did.
        await asyncio.sleep(0)
        observed.append((kwargs.get("args") or {}).get("command", ""))
        result = original_run(self, task_ref, **kwargs)
        return result

    sb.ShepherdWorkspace.run = _run
    try:
        await asyncio.gather(*(_dispatch(worker, cmd) for cmd in ("echo A", "echo B")))
    finally:
        sb.ShepherdWorkspace.run = original_run
    return observed


async def _dispatch(worker: Any, command: str) -> Any:
    return await worker.execute({"command": command})


async def test_concurrent_dispatches_do_not_cross_talk(tmp_path: Path) -> None:
    """Each concurrent dispatch must run the command it asked for.

    Without the lock the usual outcome is B's command attached to both runs
    and A's never observed -- a worker silently executing someone else's
    command, which is exactly the finding.
    """
    sb = _worker_cls()
    worker = sb.ShepherdBackendWorker(writable_root=str(tmp_path))
    await worker.start()

    observed = await _observe_staged_commands(worker)

    assert set(observed) == {"echo A", "echo B"}, (
        f"the substrate saw {observed!r}; each dispatch must observe its own command"
    )


async def test_lock_is_released_after_the_run(tmp_path: Path) -> None:
    """A second dispatch must not be blocked by a settled first one.

    Guards against holding the lock past the run, which would serialise the
    pool to one worker at a time.
    """
    sb = _worker_cls()
    worker = sb.ShepherdBackendWorker(writable_root=str(tmp_path))
    await worker.start()

    await asyncio.wait_for(worker.execute({"command": "echo first"}), timeout=10)
    await asyncio.wait_for(worker.execute({"command": "echo second"}), timeout=10)

    assert not sb._SHELL_COMMAND_LOCK.locked()


async def test_first_class_task_ref_needs_no_lock(tmp_path: Path) -> None:
    """``task_ref`` bodies carry their own arguments and bypass the lock."""
    sb = _worker_cls()
    worker = sb.ShepherdBackendWorker(writable_root=str(tmp_path))
    await worker.start()

    result = await worker.execute({"task_ref": sb.run_shell_command})

    assert result.metadata["command"] is None


async def test_failed_run_releases_the_lock(tmp_path: Path) -> None:
    """A run that raises must not leave the lock held forever."""
    sb = _worker_cls()
    worker = sb.ShepherdBackendWorker(writable_root=str(tmp_path))
    await worker.start()

    original_run = sb.ShepherdWorkspace.run

    def _boom(self: Any, task_ref: Any, **kwargs: Any) -> Any:
        raise RuntimeError("substrate exploded")

    sb.ShepherdWorkspace.run = _boom
    try:
        result = await worker.execute({"command": "echo A"})
    finally:
        sb.ShepherdWorkspace.run = original_run

    assert result.status.value == "failed"
    assert not sb._SHELL_COMMAND_LOCK.locked(), (
        "lock must be released on the failure path"
    )
