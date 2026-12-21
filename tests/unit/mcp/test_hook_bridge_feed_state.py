"""Tests for the hook-bridge health feed (``hook_bridge_feed``).

The bridge's ``errors_total`` / ``publish_failures_total`` counters used to
be a permanent no-op: they were looked up on a monitor nothing installed.
These tests pin the production path: the MCP lifespan installs the feed, the
bridge records into it, and ``/health`` reports it.
"""

from __future__ import annotations

import ast
import asyncio
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import patch

from platformdirs import PlatformDirs
import pytest

from mahavishnu import bodai_hook_bridge
from mahavishnu.bodai_hook_bridge import CanonicalEnvelope, _publish
from mahavishnu.mcp import hook_bridge_feed
from mahavishnu.mcp.hook_bridge_feed import (
    HOOK_BRIDGE_FEED_NAME,
    HOOK_BRIDGE_FEED_STATE_PATH_ENV,
    HookBridgeFeedState,
    get_hook_bridge_feed_state,
    init_hook_bridge_feed_state,
    record_hook_bridge_feed_cycle,
    record_hook_bridge_feed_publish_failure,
    reset_hook_bridge_feed_state,
    resolve_hook_bridge_feed_state_path,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

_REPO_ROOT = Path(__file__).resolve().parents[3]
_HAS_FCNTL = importlib.util.find_spec("fcntl") is not None


@pytest.fixture(autouse=True)
def _clean_feed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """Isolate every test from the real app state directory."""
    monkeypatch.setenv(
        HOOK_BRIDGE_FEED_STATE_PATH_ENV,
        str(tmp_path / "hook_bridge_feed.json"),
    )
    reset_hook_bridge_feed_state()
    yield
    reset_hook_bridge_feed_state()


def _envelope() -> CanonicalEnvelope:
    return CanonicalEnvelope(
        event="PostToolUse", harness="claude", session_id="s", cwd="/tmp"
    )


def test_feed_name_is_the_one_the_bridge_looks_up() -> None:
    assert HOOK_BRIDGE_FEED_NAME == "hook_bridge_feed"


def test_state_counters_and_as_dict() -> None:
    state = HookBridgeFeedState()
    state.record_cycle()
    state.record_publish_failure()

    body = state.as_dict()
    assert body["feed"] == "hook_bridge_feed"
    assert body["cycles_total"] == 1
    assert body["feed_entities_count"] == 1
    assert body["errors_total"] == 1
    assert body["publish_failures_total"] == 1
    assert "feed_last_updated_timestamp" in body
    # Telemetry, not a gate: failures never flip the verdict.
    assert body["ok"] is True


def test_init_installs_singleton_and_bumps_generation() -> None:
    assert get_hook_bridge_feed_state() is None
    first = init_hook_bridge_feed_state()
    second = init_hook_bridge_feed_state()

    assert get_hook_bridge_feed_state() is second
    assert second.generation == first.generation + 1


def test_failed_publish_increments_the_production_feed() -> None:
    """No injected monitor: the lifespan-installed singleton is used."""
    state = init_hook_bridge_feed_state()
    assert bodai_hook_bridge._health_monitor is None

    with patch(
        "oneiric.adapters.bootstrap.queued_publisher",
        side_effect=RuntimeError("redis down"),
    ):
        _publish(channel="bodai.hooks.post-tool-use", envelope=_envelope())

    assert state.errors_total == 1
    assert state.publish_failures_total == 1
    assert state.cycles_total == 0


def test_successful_publish_records_a_cycle_on_the_production_feed() -> None:
    state = init_hook_bridge_feed_state()

    class _Adapter:
        async def publish(self, **_: object) -> None:
            return None

    with patch("oneiric.adapters.bootstrap.queued_publisher", return_value=_Adapter()):
        _publish(channel="bodai.hooks.post-tool-use", envelope=_envelope())

    assert state.cycles_total == 1
    assert state.errors_total == 0


def test_publish_without_an_installed_feed_persists_without_singleton() -> None:
    """A hook process with no server singleton persists the publish failure."""
    assert get_hook_bridge_feed_state() is None
    with patch(
        "oneiric.adapters.bootstrap.queued_publisher",
        side_effect=RuntimeError("redis down"),
    ):
        _publish(channel="bodai.hooks.post-tool-use", envelope=_envelope())
    assert get_hook_bridge_feed_state() is None
    fresh = HookBridgeFeedState(state_path=resolve_hook_bridge_feed_state_path())
    body = fresh.as_dict()
    assert body["errors_total"] == 1
    assert body["publish_failures_total"] == 1
    assert body["cycles_total"] == 0
    assert body["warm"] is False
    assert body["ok"] is True


def test_injected_health_monitor_still_wins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The ``_health_monitor`` test hook keeps working and takes precedence."""
    state = init_hook_bridge_feed_state()
    feed = SimpleNamespace(errors_total=0, publish_failures_total=0)
    monitor = SimpleNamespace(
        get_feed=lambda name: feed if name == HOOK_BRIDGE_FEED_NAME else None
    )
    monkeypatch.setattr(bodai_hook_bridge, "_health_monitor", monitor)

    with patch(
        "oneiric.adapters.bootstrap.queued_publisher",
        side_effect=RuntimeError("redis down"),
    ):
        _publish(channel="bodai.hooks.post-tool-use", envelope=_envelope())

    assert feed.errors_total == 1
    assert feed.publish_failures_total == 1
    assert state.errors_total == 0


@pytest.mark.asyncio
async def test_collect_component_checks_reports_the_feed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``/health`` carries ``hook_bridge``: warming up, then the counters."""
    from mahavishnu.mcp.bootstrap import collect_component_checks

    server = SimpleNamespace()
    monkeypatch.setattr("mahavishnu.mcp.eval_feed.get_eval_feed_state", lambda: None)
    monkeypatch.setattr(
        "mahavishnu.mcp.signer_feed.get_signer_feed_state", lambda: None
    )
    monkeypatch.setattr(
        "mahavishnu.plan_index.health.get_plan_index_feed_state", lambda: None
    )

    cold = (await collect_component_checks(server))["hook_bridge"]
    assert cold["status"] == "warming_up"
    assert cold["ok"] is True
    assert cold["source"]

    state = init_hook_bridge_feed_state()
    state.record_publish_failure()
    warm = (await collect_component_checks(server))["hook_bridge"]
    assert warm["errors_total"] == 1
    assert warm["publish_failures_total"] == 1
    assert warm["source"] == cold["source"]


async def _settle() -> None:
    """Let the publish task ``_publish`` scheduled on this loop finish."""
    current = asyncio.current_task()
    pending = [t for t in asyncio.all_tasks() if t is not current]
    await asyncio.gather(*pending, return_exceptions=True)
    # done-callbacks run on the loop iteration after the task completes.
    await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_background_publish_failure_is_recorded_when_loop_is_running() -> None:
    """In-server path: ``_publish`` only schedules; the failure lands later."""
    state = init_hook_bridge_feed_state()

    class _Adapter:
        async def publish(self, **_: object) -> None:
            raise RuntimeError("redis down")

    with patch("oneiric.adapters.bootstrap.queued_publisher", return_value=_Adapter()):
        _publish(channel="bodai.hooks.post-tool-use", envelope=_envelope())
        # Scheduled, not yet run: nothing is counted at the call site.
        assert state.cycles_total == 0
        assert state.errors_total == 0
        await _settle()

    assert state.errors_total == 1
    assert state.publish_failures_total == 1
    assert state.cycles_total == 0


@pytest.mark.asyncio
async def test_background_publish_success_is_recorded_when_loop_is_running() -> None:
    state = init_hook_bridge_feed_state()

    class _Adapter:
        async def publish(self, **_: object) -> None:
            return None

    with patch("oneiric.adapters.bootstrap.queued_publisher", return_value=_Adapter()):
        _publish(channel="bodai.hooks.post-tool-use", envelope=_envelope())
        assert state.cycles_total == 0
        await _settle()

    assert state.cycles_total == 1
    assert state.errors_total == 0


# ---------------------------------------------------------------------------
# Cross-process persistence
# ---------------------------------------------------------------------------


def test_state_path_env_override(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    custom = tmp_path / "custom" / "state.json"
    monkeypatch.setenv(HOOK_BRIDGE_FEED_STATE_PATH_ENV, str(custom))
    assert resolve_hook_bridge_feed_state_path() == str(custom)


def test_state_path_default_follows_state_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv(HOOK_BRIDGE_FEED_STATE_PATH_ENV, raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg-state"))
    expected = tmp_path / "xdg-state" / "mahavishnu" / "0.3.0" / "hook_bridge_feed.json"
    assert resolve_hook_bridge_feed_state_path() == str(expected)


def test_default_state_dir_matches_platformdirs_and_core_paths_version(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The stdlib path mirrors ``PlatformDirs`` and tracks ``core.paths``."""
    paths_source = (
        Path(hook_bridge_feed.__file__).resolve().parents[1] / "core" / "paths.py"
    ).read_text(encoding="utf-8")
    versions = [
        keyword.value.value
        for node in ast.walk(ast.parse(paths_source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "PlatformDirs"
        for keyword in node.keywords
        if keyword.arg == "version"
        and isinstance(keyword.value, ast.Constant)
        and isinstance(keyword.value.value, str)
    ]
    assert versions == [hook_bridge_feed._APP_VERSION]

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg-state"))
    expected_xdg = PlatformDirs(
        appname="mahavishnu", version=hook_bridge_feed._APP_VERSION
    )
    assert hook_bridge_feed._default_state_dir() == expected_xdg.user_state_dir

    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    expected_default = PlatformDirs(
        appname="mahavishnu", version=hook_bridge_feed._APP_VERSION
    )
    assert hook_bridge_feed._default_state_dir() == expected_default.user_state_dir


def test_fresh_state_instance_reads_persisted_counters() -> None:
    path = resolve_hook_bridge_feed_state_path()
    writer = HookBridgeFeedState(state_path=path)
    writer.record_cycle()
    writer.record_publish_failure()

    reader = HookBridgeFeedState(state_path=path)
    body = reader.as_dict()
    assert body["cycles_total"] == 1
    assert body["feed_entities_count"] == 1
    assert body["errors_total"] == 1
    assert body["publish_failures_total"] == 1
    assert body["warm"] is True
    assert body["ok"] is True
    # Attributes stay process-local; only as_dict reads the shared totals.
    assert reader.cycles_total == 0


def test_in_process_and_persisted_increments_are_not_double_counted() -> None:
    server = init_hook_bridge_feed_state()
    server.record_cycle()

    subprocess_state = HookBridgeFeedState(
        state_path=resolve_hook_bridge_feed_state_path()
    )
    subprocess_state.record_cycle()

    body = server.as_dict()
    assert body["cycles_total"] == 2
    assert body["feed_entities_count"] == 2

    server.record_cycle()
    body = server.as_dict()
    assert body["cycles_total"] == 3
    assert body["feed_entities_count"] == 3
    assert server.cycles_total == 2


def test_hook_subprocess_cycle_is_visible_to_a_fresh_server_state() -> None:
    """No singleton in the hook process: ``_publish`` persists the cycle."""

    class _Adapter:
        async def publish(self, **_: object) -> None:
            return None

    assert get_hook_bridge_feed_state() is None
    with patch("oneiric.adapters.bootstrap.queued_publisher", return_value=_Adapter()):
        _publish(channel="bodai.hooks.post-tool-use", envelope=_envelope())
    assert get_hook_bridge_feed_state() is None

    server_state = init_hook_bridge_feed_state()
    body = server_state.as_dict()
    assert body["cycles_total"] == 1
    assert body["feed_entities_count"] == 1
    assert body["warm"] is True
    assert body["ok"] is True


def test_hook_subprocess_failure_is_visible_and_does_not_warm() -> None:
    record_hook_bridge_feed_publish_failure()
    fresh = HookBridgeFeedState(state_path=resolve_hook_bridge_feed_state_path())
    body = fresh.as_dict()
    assert body["errors_total"] == 1
    assert body["publish_failures_total"] == 1
    assert body["cycles_total"] == 0
    assert body["warm"] is False
    assert body["ok"] is True

    record_hook_bridge_feed_cycle()
    body = fresh.as_dict()
    assert body["cycles_total"] == 1
    assert body["warm"] is True


def test_concurrent_instances_merge_increments_without_loss() -> None:
    path = resolve_hook_bridge_feed_state_path()
    workers = 6
    cycles_per_worker = 10
    failures_per_worker = 5

    def _worker() -> HookBridgeFeedState:
        state = HookBridgeFeedState(state_path=path)
        for _ in range(cycles_per_worker):
            state.record_cycle()
        for _ in range(failures_per_worker):
            state.record_publish_failure()
        return state

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_worker) for _ in range(workers)]
        states = [future.result() for future in futures]

    body = HookBridgeFeedState(state_path=path).as_dict()
    assert body["cycles_total"] == workers * cycles_per_worker
    assert body["feed_entities_count"] == workers * cycles_per_worker
    assert body["errors_total"] == workers * failures_per_worker
    assert body["publish_failures_total"] == workers * failures_per_worker
    assert body["warm"] is True
    for state in states:
        assert state.cycles_total == cycles_per_worker


def test_shared_instance_concurrent_records_are_exact() -> None:
    """One shared state instance must not double-count or lose increments."""
    path = resolve_hook_bridge_feed_state_path()
    state = HookBridgeFeedState(state_path=path)
    workers = 4
    cycles_per_worker = 25
    failures_per_worker = 25
    barrier = threading.Barrier(workers)

    def _worker() -> None:
        barrier.wait()
        for _ in range(cycles_per_worker):
            state.record_cycle()
        for _ in range(failures_per_worker):
            state.record_publish_failure()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_worker) for _ in range(workers)]
        for future in futures:
            future.result()

    expected_cycles = workers * cycles_per_worker
    expected_failures = workers * failures_per_worker
    body = HookBridgeFeedState(state_path=path).as_dict()
    assert body["cycles_total"] == expected_cycles
    assert body["feed_entities_count"] == expected_cycles
    assert body["errors_total"] == expected_failures
    assert body["publish_failures_total"] == expected_failures
    assert body["warm"] is True

    shared_body = state.as_dict()
    assert shared_body["cycles_total"] == expected_cycles
    assert shared_body["errors_total"] == expected_failures
    assert state.cycles_total == expected_cycles
    assert state.errors_total == expected_failures


def test_as_dict_never_double_counts_during_flush(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = resolve_hook_bridge_feed_state_path()
    state = HookBridgeFeedState(state_path=path)
    real_write = hook_bridge_feed._write_state_file
    write_started = threading.Event()
    release_write = threading.Event()
    observed: list[int] = []

    def _slow_write(write_path: str, totals: hook_bridge_feed._PersistedTotals) -> bool:
        written = real_write(write_path, totals)
        write_started.set()
        release_write.wait(timeout=2.0)
        return written

    def _read_cycles() -> None:
        value = state.as_dict()["cycles_total"]
        assert isinstance(value, int)
        observed.append(value)

    monkeypatch.setattr(hook_bridge_feed, "_write_state_file", _slow_write)
    writer = threading.Thread(target=state.record_cycle)
    writer.start()
    reader = threading.Thread(target=_read_cycles)
    try:
        assert write_started.wait(timeout=2.0)
        reader.start()
        time.sleep(0.05)
    finally:
        release_write.set()
        writer.join(timeout=2.0)
        if reader.ident is not None:
            reader.join(timeout=2.0)

    assert not writer.is_alive()
    assert not reader.is_alive()
    assert observed == [1]


@pytest.mark.skipif(not _HAS_FCNTL, reason="fcntl.flock is POSIX-only")
def test_multiprocess_hook_writers_merge_without_loss() -> None:
    """Separate OS processes exercise the advisory file lock path."""
    path = resolve_hook_bridge_feed_state_path()
    workers = 4
    iterations = 15
    worker_code = (
        "import os\n"
        "from mahavishnu.mcp.hook_bridge_feed import HookBridgeFeedState\n"
        "state = HookBridgeFeedState(\n"
        f"    state_path=os.environ[{HOOK_BRIDGE_FEED_STATE_PATH_ENV!r}]\n"
        ")\n"
        f"for _ in range({iterations}):\n"
        "    state.record_cycle()\n"
        f"for _ in range({iterations}):\n"
        "    state.record_publish_failure()\n"
    )
    env = os.environ.copy()
    env[HOOK_BRIDGE_FEED_STATE_PATH_ENV] = path
    processes = [
        subprocess.Popen(
            [sys.executable, "-c", worker_code],
            cwd=str(_REPO_ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(workers)
    ]
    try:
        for process in processes:
            stdout, stderr = process.communicate(timeout=30)
            assert process.returncode == 0, stderr or stdout
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)

    body = HookBridgeFeedState(state_path=path).as_dict()
    assert body["cycles_total"] == workers * iterations
    assert body["feed_entities_count"] == workers * iterations
    assert body["errors_total"] == workers * iterations
    assert body["publish_failures_total"] == workers * iterations
    assert body["warm"] is True


def test_unwritable_state_path_degrades_to_in_memory(
    tmp_path: Path,
) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory")
    blocked = str(blocker / "nested" / "hook_bridge_feed.json")
    state = HookBridgeFeedState(state_path=blocked)

    state.record_cycle()
    state.record_publish_failure()

    body = state.as_dict()
    assert body["cycles_total"] == 1
    assert body["feed_entities_count"] == 1
    assert body["errors_total"] == 1
    assert body["publish_failures_total"] == 1
    assert body["warm"] is True
    assert body["ok"] is True


def test_helper_with_unwritable_path_never_raises(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory")
    blocked = str(blocker / "nested" / "hook_bridge_feed.json")
    monkeypatch.setenv(HOOK_BRIDGE_FEED_STATE_PATH_ENV, blocked)
    reset_hook_bridge_feed_state()

    record_hook_bridge_feed_cycle()
    record_hook_bridge_feed_publish_failure()

    assert get_hook_bridge_feed_state() is None


def test_corrupt_state_file_is_ignored_and_replaced(tmp_path: Path) -> None:
    path = tmp_path / "corrupt.json"
    path.write_text("{not json")
    state = HookBridgeFeedState(state_path=str(path))

    assert state.as_dict()["cycles_total"] == 0
    state.record_cycle()
    assert state.as_dict()["cycles_total"] == 1
