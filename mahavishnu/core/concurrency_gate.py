"""Per-TaskCategory concurrency counter (C-9).

LIMITATION: per-process scope. With N workers, the effective limit is
N x spec.concurrency_limit across N workers in N separate processes.
Documented in ``docs/runbooks/CONCURRENCY_LIMIT_STORM.md``.

Fix path: replace with a Redis-backed shared counter when
cross-pool guarantees are required. Out of scope for C-9.

REQ-012: ConcurrencyGate per-TaskCategory with shard locks by (category, pool_id).
REQ-013: Token-bucket rate limiting with fail-closed default.

Releasing a slot
----------------

A slot used to be released by awaiting ``gate.release(...)`` from the
dispatch tool's ``finally`` block. That is not a guarantee:

* A dispatch that **hangs** never unwinds at all, so its ``finally``
  block is never entered and the slot is held for the life of the
  process. Eight such leaks saturated the ``CODE_GENERATION`` bucket
  and every later dispatch was refused in about 6.5 seconds.
* A **cancellation** is a weaker case and is stated as what it is: on
  CPython 3.14 a single ``task.cancel()`` lets an ``await`` inside a
  ``finally`` block run to completion, so the old release usually
  succeeded. It is a *second* cancellation -- a task-group teardown, a
  repeated cancel, a timeout firing again while the first is still
  unwinding -- that interrupts it, and then the decrement is lost. The
  failure is conditional, not universal; that is still a hole in a
  guarantee, and the fix removes the whole class rather than one case
  of it.

So the counter is guarded by a plain :class:`threading.Lock` and every
critical section is synchronous: a decrement cannot be interrupted by a
cancellation, because there is no await inside it for one to land on.
And a slot is handed out as a :class:`ConcurrencyLease`, which arms an
independent watchdog timer when the caller asks for one -- so a dispatch
that never unwinds still loses its slot when its budget expires.
Releasing is idempotent, so the watchdog and the caller's ``finally``
cannot double-decrement.
"""

from __future__ import annotations

from collections import defaultdict
import threading
from typing import TYPE_CHECKING

from oneiric.core.logging import get_logger

if TYPE_CHECKING:
    from mahavishnu.core.config import ConcurrencyLimitSpec, ConcurrencyLimitsSettings
    from mahavishnu.core.model_routing import TaskCategory


logger = get_logger(__name__)


# req: REQ-REVECON-004
class ConcurrencyLease:
    """One acquired slot, releasable exactly once from any thread.

    The lease is what makes "the slot is released on every exit path" a
    property of the object rather than a promise the caller keeps:
    :meth:`release` is synchronous, so a coroutine being cancelled
    cannot interrupt it half-way, and it is idempotent, so a watchdog
    that fires after the caller already released cannot drive the
    counter below zero or free a slot twice.

    ``expired`` says how the slot was given back: ``True`` when the
    watchdog released it because the holder never did. That is the
    signal a caller logs -- a slot reclaimed by the watchdog is a
    dispatch that outran its budget.
    """

    __slots__ = ("_expired", "_gate", "_key", "_lock", "_released", "_timer")

    def __init__(
        self,
        gate: ConcurrencyGate,
        key: tuple[TaskCategory, str | None] | None,
        *,
        expire_after: float | None = None,
    ) -> None:
        self._gate = gate
        self._key = key
        self._lock = threading.Lock()
        self._released = False
        self._expired = False
        self._timer: threading.Timer | None = None
        if key is not None and expire_after is not None and expire_after > 0:
            # A daemon timer: a watchdog must not keep the process
            # alive, and it must outlive the coroutine that armed it --
            # that is the whole point, since the holder is a dispatch
            # that may never unwind.
            timer = threading.Timer(expire_after, self._expire)
            timer.daemon = True
            timer.name = f"concurrency-lease-watchdog-{key[0].value}"
            self._timer = timer
            timer.start()

    @property
    def released(self) -> bool:
        """Whether this lease's slot has already been given back."""
        return self._released

    @property
    def expired(self) -> bool:
        """Whether the watchdog gave the slot back rather than the holder."""
        return self._expired

    def release(self) -> None:
        """Give the slot back. Safe to call more than once, from any thread."""
        with self._lock:
            if self._released:
                return
            self._released = True
            timer, self._timer = self._timer, None
        if timer is not None:
            timer.cancel()
        if self._key is not None:
            self._gate._decrement(self._key)

    def _expire(self) -> None:
        """The watchdog: the holder never released, so the slot is reclaimed."""
        with self._lock:
            if self._released:
                return
            self._released = True
            self._expired = True
            self._timer = None
        logger.warning(
            "concurrency slot reclaimed by its watchdog: the holder never released it",
            extra={"category": self._key[0].value if self._key else "unknown"},
        )
        if self._key is not None:
            self._gate._decrement(self._key)


class ConcurrencyGate:
    """Per-TaskCategory concurrency counter.

    Thread-safety: a single :class:`threading.Lock` guards the counters.
    The critical sections are synchronous and tiny, so one lock costs
    nothing and removes the await that used to make a release
    interruptible. Cross-process / cross-worker races are NOT prevented
    — see module docstring LIMITATION.

    Specs without a ``concurrency_limit`` (``None``) are pass-through:
    the gate grants every request regardless of count. Specs with
    ``global_override=True`` use a single shared counter regardless of
    ``pool_id``.
    """

    def __init__(self, settings: ConcurrencyLimitsSettings) -> None:
        self._specs: dict[TaskCategory, ConcurrencyLimitSpec] = settings.by_category
        self._counters: dict[tuple[TaskCategory, str | None], int] = defaultdict(int)
        self._lock = threading.Lock()

    # -- the synchronous, uninterruptible core ---------------------------

    def try_acquire_lease(
        self,
        category: TaskCategory,
        pool_id: str | None,
        *,
        expire_after: float | None = None,
    ) -> ConcurrencyLease | None:
        """Acquire a slot and return the lease that gives it back.

        Returns ``None`` when the bucket is saturated -- the caller must
        not proceed (REQ-013 fail-closed). A pass-through spec (no
        limit) always grants, and its lease's release is a no-op, so a
        caller needs no special case.

        ``expire_after`` arms the lease's watchdog: the slot is
        reclaimed that many seconds later whether or not the holder ever
        releases it. A caller that can hang should always pass it.
        """
        spec = self.spec_for(category)
        if spec is None or spec.concurrency_limit is None:
            return ConcurrencyLease(self, None, expire_after=None)
        key = self._key_for(category, pool_id, spec)
        with self._lock:
            if self._counters[key] >= spec.concurrency_limit:
                return None
            self._counters[key] += 1
        return ConcurrencyLease(self, key, expire_after=expire_after)

    def _decrement(self, key: tuple[TaskCategory, str | None]) -> None:
        """Give one slot back, clamped at zero.

        Clamps so a buggy double-release cannot drive the counter
        negative and grant phantom slots.
        """
        with self._lock:
            self._counters[key] = max(0, self._counters[key] - 1)

    def active_count(self, category: TaskCategory, pool_id: str | None) -> int:
        """How many slots this ``(category, pool_id)`` bucket holds now.

        The gate's own view of its accounting, for a caller that has to
        assert a slot came back rather than assume it.
        """
        spec = self.spec_for(category)
        if spec is None:
            return 0
        key = self._key_for(category, pool_id, spec)
        with self._lock:
            return self._counters[key]

    # -- the awaitable surface the callers already use -------------------

    async def try_acquire(self, category: TaskCategory, pool_id: str | None) -> bool:
        """Try to acquire a concurrency slot. Returns True if granted.

        Kept for the callers that hold a slot for a bounded, awaited
        operation. A caller whose slot can outlive its own coroutine
        wants :meth:`try_acquire_lease`, whose watchdog does not depend
        on the holder unwinding.
        """
        return self.try_acquire_lease(category, pool_id) is not None

    async def release(self, category: TaskCategory, pool_id: str | None) -> None:
        """Release a previously-acquired concurrency slot.

        Clamps to zero so a buggy double-release cannot drive the
        counter negative and grant phantom slots.
        """
        spec = self.spec_for(category)
        if spec is None:
            return
        self._decrement(self._key_for(category, pool_id, spec))

    def spec_for(self, category: TaskCategory) -> ConcurrencyLimitSpec | None:
        """Public accessor — replaces direct ``_specs`` access."""
        return self._specs.get(category)

    @staticmethod
    def _key_for(
        category: TaskCategory,
        pool_id: str | None,
        spec: ConcurrencyLimitSpec,
    ) -> tuple[TaskCategory, str | None]:
        """Build the shard key — global_override=True collapses pool_id to None."""
        return (category, None if spec.global_override else pool_id)


__all__ = ["ConcurrencyGate", "ConcurrencyLease"]
