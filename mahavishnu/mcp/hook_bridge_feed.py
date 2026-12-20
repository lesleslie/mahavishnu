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

This module is deliberately import-light (stdlib only): the bridge imports it
from short-lived hook processes where start-up latency matters.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import threading
import time

#: Name the bridge's feed is looked up under on an injected health monitor.
HOOK_BRIDGE_FEED_NAME = "hook_bridge_feed"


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
    """

    entities_count: int = 0
    last_updated_timestamp: float = field(default_factory=time.time)
    cycles_total: int = 0
    errors_total: int = 0
    publish_failures_total: int = 0
    generation: int = 0
    warm: bool = False

    def record_cycle(self, envelope_count: int = 1) -> None:
        """Mark a publish cycle that did not raise."""
        self.cycles_total += 1
        self.entities_count += envelope_count
        self.last_updated_timestamp = time.time()
        self.warm = True

    def record_publish_failure(self) -> None:
        """Mark a failed bus publish.

        Bumps ``errors_total`` and its ``publish_failures_total``
        sub-counter. The timestamp still advances so an operator can see the
        feed is being exercised. This does not warm the feed.
        """
        self.errors_total += 1
        self.publish_failures_total += 1
        self.last_updated_timestamp = time.time()

    def is_ok(self) -> bool:
        """True when the feed is healthy.

        The hook-bridge feed is **telemetry, not a gate**. The bridge is
        non-blocking by design (spec §4.8): a Redis outage must not drive
        ``/health`` to 503 and get the server killed by the launchd
        healthcheck wrapper. The signal is in ``errors_total`` and
        ``publish_failures_total``, not in the verdict.
        """
        return True

    def as_dict(self) -> dict[str, object]:
        """Serialize for the ``/health`` payload."""
        return {
            "ok": self.is_ok(),
            "feed": HOOK_BRIDGE_FEED_NAME,
            "warm": self.warm,
            "feed_entities_count": self.entities_count,
            "feed_last_updated_timestamp": self.last_updated_timestamp,
            "cycles_total": self.cycles_total,
            "errors_total": self.errors_total,
            "publish_failures_total": self.publish_failures_total,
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
        _hook_bridge_feed_state = HookBridgeFeedState(generation=generation)
        return _hook_bridge_feed_state


def get_hook_bridge_feed_state() -> HookBridgeFeedState | None:
    """Return the module singleton, or ``None`` before initialization."""
    return _hook_bridge_feed_state


def reset_hook_bridge_feed_state() -> None:
    """Drop the module singleton so the next init starts cold."""
    global _hook_bridge_feed_state

    with _hook_bridge_state_lock:
        _hook_bridge_feed_state = None


__all__ = [
    "HOOK_BRIDGE_FEED_NAME",
    "HookBridgeFeedState",
    "get_hook_bridge_feed_state",
    "init_hook_bridge_feed_state",
    "reset_hook_bridge_feed_state",
]
