"""Health-feed state for the Bodai hook bridge.

Mirrors the ``eval`` feed contract (``mahavishnu/mcp/eval_feed.py``): a
module-level singleton whose ``as_dict()`` returns the four-signal contract
the canonical aggregator expects — ``feed_entities_count``,
``feed_last_updated_timestamp``, ``cycles_total``, ``errors_total`` — plus the
bridge's own ``publish_failures_total`` sub-counter.

``mahavishnu.bodai_hook_bridge._publish`` records into this state: a bus
publish that was handed to the transport counts as a cycle (and one
envelope), a publish that raised counts as an error and a publish failure.
Before this feed was registered the bridge looked up a ``hook_bridge_feed``
name on a monitor nothing ever installed, so both counters were a permanent
no-op.

Cross-process persistence: hook commands run in short-lived subprocesses
that never run the MCP server lifespan, so their cycles and failures must
reach the server without a shared Python process. The state file lives
under the app state directory (same directory layout as
``mahavishnu/core/paths.py`` ``STATE_DIR``) and holds cumulative totals;
every record atomically adds a delta to it. ``as_dict()`` reads the file and
reports those totals, falling back to the process-local counters only when
the file is unavailable. In-memory counters are a process-local view, never
added to the file totals, so an increment is counted once. The path can be
overridden with ``MAHAVISHNU_HOOK_BRIDGE_FEED_STATE_PATH`` for tests.

This module is deliberately import-light (stdlib only): the bridge imports it
from short-lived hook processes where start-up latency matters.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import sys
import threading
import time
from typing import IO

#: Name the bridge's feed is looked up under on an injected health monitor.
HOOK_BRIDGE_FEED_NAME = "hook_bridge_feed"

#: Environment variable overriding the persisted state file path (tests).
HOOK_BRIDGE_FEED_STATE_PATH_ENV = "MAHAVISHNU_HOOK_BRIDGE_FEED_STATE_PATH"

_STATE_FILENAME = "hook_bridge_feed.json"
_STATE_VERSION = 1
_APP_NAME = "mahavishnu"
_APP_VERSION = "0.3.0"

# Serializes local increment + flush/clear within one process before the OS
# file lock, and guards ``_merged_totals`` reads against a flush in flight.
# Re-entrant because ``record_*`` holds it across ``_flush_unsynced``, which
# calls ``_apply_delta`` and takes it again.
_PERSIST_LOCK = threading.RLock()


@dataclass
class _PersistedTotals:
    """Totals read from, or written to, the shared state file."""

    entities_count: int = 0
    cycles_total: int = 0
    errors_total: int = 0
    publish_failures_total: int = 0
    last_updated_timestamp: float = 0.0
    warm: bool = False


def _default_state_dir() -> str:
    """Return the platform state directory without importing platformdirs.

    Mirrors ``PlatformDirs(appname="mahavishnu", version="0.3.0")``'s
    ``user_state_dir`` for the platforms Mahavishnu runs on: XDG_STATE_HOME
    wins when set, then the platform default (macOS Application Support,
    Linux ``~/.local/state``, Windows LocalAppData).
    """
    xdg_state = os.environ.get("XDG_STATE_HOME", "").strip()
    if xdg_state:
        base = xdg_state
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    elif os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/AppData/Local")
    else:
        base = os.path.expanduser("~/.local/state")
    return os.path.join(base, _APP_NAME, _APP_VERSION)


def resolve_hook_bridge_feed_state_path() -> str:
    """Return the state file path, honouring the test override env var."""
    override = os.environ.get(HOOK_BRIDGE_FEED_STATE_PATH_ENV, "").strip()
    if override:
        return override
    return os.path.join(_default_state_dir(), _STATE_FILENAME)


def _int_field(data: dict[str, object], key: str) -> int:
    value = data.get(key)
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return max(0, value)
    if isinstance(value, float):
        return max(0, int(value))
    return 0


def _read_state_file(path: str) -> _PersistedTotals | None:
    """Read persisted totals; ``None`` when the file is absent or unreadable."""
    try:
        with open(path, encoding="utf-8") as handle:
            raw = json.load(handle)
    except OSError, ValueError:
        return None
    if not isinstance(raw, dict):
        return None
    raw_dict: dict[str, object] = raw
    timestamp = raw_dict.get("last_updated_timestamp", 0.0)
    last_updated = 0.0
    if isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool):
        last_updated = float(timestamp)
    elif isinstance(timestamp, str):
        try:
            last_updated = float(timestamp)
        except ValueError:
            last_updated = 0.0
    return _PersistedTotals(
        entities_count=_int_field(raw_dict, "entities_count"),
        cycles_total=_int_field(raw_dict, "cycles_total"),
        errors_total=_int_field(raw_dict, "errors_total"),
        publish_failures_total=_int_field(raw_dict, "publish_failures_total"),
        last_updated_timestamp=last_updated,
        warm=bool(raw_dict.get("warm", False)),
    )


def _remove_quietly(path: str) -> None:
    try:
        Path(path).unlink()
    except OSError:
        return


def _write_state_file(path: str, totals: _PersistedTotals) -> bool:
    """Atomically replace the state file with ``totals``."""
    directory = os.path.dirname(path) or "."
    tmp_path = os.path.join(
        directory,
        f".{os.path.basename(path)}.{os.getpid()}.{threading.get_ident()}.tmp",
    )
    payload = {
        "version": _STATE_VERSION,
        "entities_count": totals.entities_count,
        "cycles_total": totals.cycles_total,
        "errors_total": totals.errors_total,
        "publish_failures_total": totals.publish_failures_total,
        "last_updated_timestamp": totals.last_updated_timestamp,
        "warm": totals.warm,
    }
    try:
        with open(tmp_path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except OSError, ValueError:
        _remove_quietly(tmp_path)
        return False
    return True


def _acquire_file_lock(handle: IO[str]) -> None:
    """Take an exclusive advisory lock on POSIX; no-op elsewhere."""
    try:
        import fcntl
    except ImportError:
        return
    fcntl.flock(handle.fileno(), fcntl.LOCK_EX)


def _release_file_lock(handle: IO[str]) -> None:
    try:
        import fcntl
    except ImportError:
        return
    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _apply_delta(
    path: str,
    *,
    cycles: int = 0,
    entities: int = 0,
    errors: int = 0,
    publish_failures: int = 0,
    warm: bool = False,
    timestamp: float | None = None,
) -> bool:
    """Add deltas to the shared state file under a cross-process lock.

    Never raises: an unwritable path returns ``False`` and the caller keeps
    its in-memory counters.
    """
    if not path:
        return False
    directory = os.path.dirname(path) or "."
    lock_path = path + ".lock"
    with _PERSIST_LOCK:
        try:
            Path(directory).mkdir(parents=True, exist_ok=True)
            with open(lock_path, "a+", encoding="utf-8") as lock_handle:
                _acquire_file_lock(lock_handle)
                try:
                    current = _read_state_file(path) or _PersistedTotals()
                    now = time.time() if timestamp is None else timestamp
                    merged = _PersistedTotals(
                        entities_count=current.entities_count + entities,
                        cycles_total=current.cycles_total + cycles,
                        errors_total=current.errors_total + errors,
                        publish_failures_total=(
                            current.publish_failures_total + publish_failures
                        ),
                        last_updated_timestamp=max(current.last_updated_timestamp, now),
                        warm=current.warm or warm,
                    )
                    return _write_state_file(path, merged)
                finally:
                    _release_file_lock(lock_handle)
        except OSError, ValueError:
            return False


@dataclass
class HookBridgeFeedState:
    """Lifespan-owned state for the hook-bridge ``/health`` feed.

    Attributes:
        entities_count: Envelopes handed to the bus transport.
        last_updated_timestamp: Unix timestamp of the most recent update.
        cycles_total: Count of publish cycles that did not raise.
        errors_total: Count of publish cycles that raised.
        publish_failures_total: Sub-counter of ``errors_total`` for bus
            publish failures (the only error source today).
        generation: Monotonic token so teardown can detect cross-app state
            contamination.
        warm: ``False`` until the first publish cycle.
        state_path: Shared state file to persist deltas into and read totals
            from. ``None`` keeps the instance purely in-memory (the default
            for direct construction in tests).
    """

    entities_count: int = 0
    last_updated_timestamp: float = field(default_factory=time.time)
    cycles_total: int = 0
    errors_total: int = 0
    publish_failures_total: int = 0
    generation: int = 0
    warm: bool = False
    state_path: str | None = None
    _unsynced_entities: int = field(default=0, init=False, repr=False)
    _unsynced_cycles: int = field(default=0, init=False, repr=False)
    _unsynced_errors: int = field(default=0, init=False, repr=False)
    _unsynced_publish_failures: int = field(default=0, init=False, repr=False)

    def record_cycle(self, envelope_count: int = 1) -> None:
        """Mark a publish cycle that did not raise."""
        with _PERSIST_LOCK:
            self.cycles_total += 1
            self.entities_count += envelope_count
            self.last_updated_timestamp = time.time()
            self.warm = True
            if self.state_path is not None:
                self._unsynced_cycles += 1
                self._unsynced_entities += envelope_count
                self._flush_unsynced()

    def record_publish_failure(self) -> None:
        """Mark a failed bus publish.

        Bumps ``errors_total`` and its ``publish_failures_total``
        sub-counter. The timestamp still advances so an operator can see the
        feed is being exercised. This does not warm the feed.
        """
        with _PERSIST_LOCK:
            self.errors_total += 1
            self.publish_failures_total += 1
            self.last_updated_timestamp = time.time()
            if self.state_path is not None:
                self._unsynced_errors += 1
                self._unsynced_publish_failures += 1
                self._flush_unsynced()

    def _flush_unsynced(self) -> None:
        if self.state_path is None:
            return
        with _PERSIST_LOCK:
            cycles = self._unsynced_cycles
            entities = self._unsynced_entities
            errors = self._unsynced_errors
            publish_failures = self._unsynced_publish_failures
            persisted = _apply_delta(
                self.state_path,
                cycles=cycles,
                entities=entities,
                errors=errors,
                publish_failures=publish_failures,
                warm=self.warm,
                timestamp=self.last_updated_timestamp,
            )
            if not persisted:
                return
            self._unsynced_cycles = 0
            self._unsynced_entities = 0
            self._unsynced_errors = 0
            self._unsynced_publish_failures = 0

    def is_ok(self) -> bool:
        """True when the feed is healthy.

        The hook-bridge feed is **telemetry, not a gate**. The bridge is
        non-blocking by design (spec §4.8): a Redis outage must not drive
        ``/health`` to 503 and get the server killed by the launchd
        healthcheck wrapper. The signal is in ``errors_total`` and
        ``publish_failures_total``, not in the verdict.
        """
        return True

    def _merged_totals(self) -> _PersistedTotals:
        with _PERSIST_LOCK:
            local = _PersistedTotals(
                entities_count=self.entities_count,
                cycles_total=self.cycles_total,
                errors_total=self.errors_total,
                publish_failures_total=self.publish_failures_total,
                last_updated_timestamp=self.last_updated_timestamp,
                warm=self.warm,
            )
            if self.state_path is None:
                return local
            persisted = _read_state_file(self.state_path)
            if persisted is None:
                return local
            # File totals include every persisted delta (from this process and
            # subprocesses). Only deltas still waiting to be written are added,
            # so an increment is never counted twice. Holding the lock keeps
            # the file read and the unsynced snapshot atomic with a flush, so
            # a record in flight cannot be seen in both places.
            last_updated = persisted.last_updated_timestamp
            if self.cycles_total > 0 or self.errors_total > 0:
                last_updated = max(last_updated, self.last_updated_timestamp)
            return _PersistedTotals(
                entities_count=persisted.entities_count + self._unsynced_entities,
                cycles_total=persisted.cycles_total + self._unsynced_cycles,
                errors_total=persisted.errors_total + self._unsynced_errors,
                publish_failures_total=(
                    persisted.publish_failures_total + self._unsynced_publish_failures
                ),
                last_updated_timestamp=last_updated,
                warm=persisted.warm or self.warm,
            )

    def as_dict(self) -> dict[str, object]:
        """Serialize for the ``/health`` payload."""
        totals = self._merged_totals()
        return {
            "ok": self.is_ok(),
            "feed": HOOK_BRIDGE_FEED_NAME,
            "warm": totals.warm,
            "feed_entities_count": totals.entities_count,
            "feed_last_updated_timestamp": totals.last_updated_timestamp,
            "cycles_total": totals.cycles_total,
            "errors_total": totals.errors_total,
            "publish_failures_total": totals.publish_failures_total,
            "generation": self.generation,
        }


# ---------------------------------------------------------------------------
# Module-level singleton
#
# The MCP server owns the lifetime of this state: the lifespan installs it,
# the bridge mutates it, and ``/health`` reads it. Tests that want a clean
# slate call ``reset_hook_bridge_feed_state``.
# ---------------------------------------------------------------------------

_hook_bridge_feed_state: HookBridgeFeedState | None = None
_hook_bridge_state_lock = threading.Lock()


def init_hook_bridge_feed_state() -> HookBridgeFeedState:
    """Install a fresh :class:`HookBridgeFeedState` as the module singleton.

    A re-init bumps the generation token so a probe holding the old state
    can tell.
    """
    global _hook_bridge_feed_state

    with _hook_bridge_state_lock:
        generation = (
            _hook_bridge_feed_state.generation + 1
            if _hook_bridge_feed_state is not None
            else 0
        )
        _hook_bridge_feed_state = HookBridgeFeedState(
            generation=generation,
            state_path=resolve_hook_bridge_feed_state_path(),
        )
        return _hook_bridge_feed_state


def get_hook_bridge_feed_state() -> HookBridgeFeedState | None:
    """Return the module singleton, or ``None`` before initialization."""
    return _hook_bridge_feed_state


def reset_hook_bridge_feed_state() -> None:
    """Drop the module singleton so the next init starts cold."""
    global _hook_bridge_feed_state

    with _hook_bridge_state_lock:
        _hook_bridge_feed_state = None


def record_hook_bridge_feed_cycle(envelope_count: int = 1) -> None:
    """Record a successful publish cycle, singleton or short-lived hook.

    A hook subprocess never installs the module singleton (only the MCP
    server lifespan does), so without this direct-to-file path its cycles
    would never reach the server's ``/health``.
    """
    state = get_hook_bridge_feed_state()
    if state is not None:
        state.record_cycle(envelope_count)
        return
    _apply_delta(
        resolve_hook_bridge_feed_state_path(),
        cycles=1,
        entities=envelope_count,
        warm=True,
    )


def record_hook_bridge_feed_publish_failure() -> None:
    """Record a failed publish, singleton or short-lived hook."""
    state = get_hook_bridge_feed_state()
    if state is not None:
        state.record_publish_failure()
        return
    _apply_delta(
        resolve_hook_bridge_feed_state_path(),
        errors=1,
        publish_failures=1,
    )


__all__ = [
    "HOOK_BRIDGE_FEED_NAME",
    "HOOK_BRIDGE_FEED_STATE_PATH_ENV",
    "HookBridgeFeedState",
    "get_hook_bridge_feed_state",
    "init_hook_bridge_feed_state",
    "record_hook_bridge_feed_cycle",
    "record_hook_bridge_feed_publish_failure",
    "reset_hook_bridge_feed_state",
    "resolve_hook_bridge_feed_state_path",
]
