"""Disk-backed health feed for the recall benchmark (REQ-FLEETMEM-001).

The benchmark runner is a separate process from the MCP server, so the
state it leaves behind lives in a small JSON file under the app state
directory (override: ``MAHAVISHNU_RECALL_FEED_STATE_PATH``).
:func:`record_publish` writes it from ``run.publish``;
:func:`get_recall_feed_state` reads it for ``/health`` (wired in
``mahavishnu.mcp.bootstrap``). A missing file is cold: the feed reports
``warming_up``, not degraded.

Signals follow the four-signal contract:

- ``feed_entities_count`` — (dataset, surface) rows in the baseline
- ``feed_last_updated_timestamp`` — last publish time (unix seconds)
- ``cycles_total`` — publish cycles recorded
- ``errors_total`` — unreadable/corrupt state reads
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import threading
import time

# req: REQ-FLEETMEM-001

FEED_STATE_PATH_ENV = "MAHAVISHNU_RECALL_FEED_STATE_PATH"
FEED_NAME = "recall_benchmark"
_STATE_FILENAME = "recall_feed_state.json"
_PERSIST_LOCK = threading.RLock()


def resolve_feed_state_path() -> Path:
    """Return the state file path, honouring the test override env var."""
    override = os.environ.get(FEED_STATE_PATH_ENV, "").strip()
    if override:
        return Path(override)
    from mahavishnu.core.paths import STATE_DIR

    return STATE_DIR / _STATE_FILENAME


@dataclass(frozen=True, slots=True)
class RecallFeedState:
    """What the recall feed knows about the last published baseline."""

    entities_count: int
    last_updated_timestamp: float
    cycles_total: int
    errors_total: int
    floors: dict[str, float] = field(default_factory=dict)
    ok: bool = True

    def as_dict(self) -> dict[str, object]:
        """Serialize for the ``/health`` payload."""
        return {
            "ok": self.ok,
            "status": "healthy" if self.ok else "degraded",
            "feed": FEED_NAME,
            "warm": self.ok,
            "feed_entities_count": self.entities_count,
            "feed_last_updated_timestamp": self.last_updated_timestamp,
            "cycles_total": self.cycles_total,
            "errors_total": self.errors_total,
            "floors": dict(self.floors),
        }


def _read_raw(path: Path) -> dict[str, object] | None:
    """Read the JSON mapping, or ``None`` when unreadable or corrupt."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    return raw if isinstance(raw, dict) else None


def _int_field(raw: dict[str, object], key: str) -> int:
    """Read a non-negative int field, treating anything else as zero."""
    value = raw.get(key)
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return max(0, value)
    if isinstance(value, float):
        return max(0, int(value))
    return 0


def _float_field(raw: dict[str, object], key: str) -> float:
    """Read a float field, treating anything else as zero."""
    value = raw.get(key)
    if isinstance(value, bool):
        return 0.0
    if isinstance(value, int | float):
        return float(value)
    return 0.0


def get_recall_feed_state() -> RecallFeedState | None:
    """Return the persisted feed state, or ``None`` before any publish.

    An existing but unreadable or malformed state file reports
    ``ok: False`` (degraded) rather than cold.
    """
    path = resolve_feed_state_path()
    with _PERSIST_LOCK:
        if not path.exists():
            return None
        raw = _read_raw(path)
    if (
        raw is None
        or "cycles_total" not in raw
        or not isinstance(raw.get("feed_last_updated_timestamp"), int | float)
    ):
        return RecallFeedState(0, 0.0, 0, 1, ok=False)
    floors_raw = raw.get("floors")
    floors: dict[str, float] = {}
    if isinstance(floors_raw, dict):
        for key, value in floors_raw.items():
            if isinstance(key, str) and isinstance(value, int | float):
                floors[key] = float(value)
    return RecallFeedState(
        entities_count=_int_field(raw, "feed_entities_count"),
        last_updated_timestamp=_float_field(raw, "feed_last_updated_timestamp"),
        cycles_total=_int_field(raw, "cycles_total"),
        errors_total=_int_field(raw, "errors_total"),
        floors=floors,
        ok=True,
    )


def record_publish(
    entities: int,
    *,
    floors: dict[str, float] | None = None,
    timestamp: float | None = None,
) -> None:
    """Record one successful baseline publish (called by ``run.publish``).

    ``floors`` maps ``"<dataset>/<surface>/R@<k>"`` to the committed floor,
    so ``/health`` reports the floor as well as the last run timestamp.

    Writes the state file atomically under a unique temp name (process and
    thread), so a concurrent ``/health`` read sees either the previous file
    or the new one, never a torn write.
    """
    path = resolve_feed_state_path()
    with _PERSIST_LOCK:
        previous = get_recall_feed_state()
        cycles = (
            previous.cycles_total if previous is not None and previous.ok else 0
        ) + 1
        # A corrupt read counts toward errors_total; keep it across writes.
        errors = previous.errors_total if previous is not None else 0
        state = RecallFeedState(
            entities_count=entities,
            last_updated_timestamp=time.time() if timestamp is None else timestamp,
            cycles_total=cycles,
            errors_total=errors,
            floors=dict(floors or {}),
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            handle.write(json.dumps(state.as_dict(), sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        tmp.replace(path)


def reset_recall_feed_state() -> None:
    """Delete the state file (tests that want a cold feed)."""
    path = resolve_feed_state_path()
    with _PERSIST_LOCK:
        try:
            path.unlink()
        except FileNotFoundError:
            pass


__all__ = [
    "FEED_NAME",
    "FEED_STATE_PATH_ENV",
    "RecallFeedState",
    "get_recall_feed_state",
    "record_publish",
    "reset_recall_feed_state",
    "resolve_feed_state_path",
]
