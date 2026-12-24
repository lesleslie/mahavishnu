"""The server's process-local key/value store.

Owns the single store that backs both:

* the ``mahavishnu_kv_*`` MCP tools (``mahavishnu/mcp/tools/kv_tools.py``),
  which expose it to sibling Bodai components; and
* the substrate facade (``mahavishnu/core/substrate.py``), which the
  server's own producers — the ecosystem registry, the workflow outcome
  log, the approval decision log, the webhook ingress log — write through.

The store lives in ``core/`` rather than ``mcp/tools/`` because ``core``
must not import from ``mcp``: the dependency already runs the other way
(``mcp.tools.kv_tools`` imports ``mahavishnu.core.permissions``). Keeping
one instance here means the producers and the public tools read and write
the same data.

Values are **strings** — that is the KV contract the ``mahavishnu_kv_*``
tools expose. Callers that store structured payloads JSON-encode them
first; :mod:`mahavishnu.core.substrate` does that on their behalf.

Entries may carry a **TTL** (in **seconds**). A TTL is recorded per
entry and enforced on every read path: an expired entry reads as
absent, does not appear in a listing, and is not counted.

The store is **bounded**. It holds at most
:data:`DEFAULT_MAX_ENTRIES` live records and evicts the
least-recently-used one when a write pushes it past that bound.
"""

from __future__ import annotations

from collections import OrderedDict
import threading
import time
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Callable

#: Maximum number of live records the store holds.
#:
#: The store is a process-wide singleton with no lifecycle owner, so
#: nothing else bounds it: a long-running server accumulates a record
#: per workflow outcome, per approval decision, per webhook receipt
#: and per ecosystem event, and several of those producers prune only
#: their own *index*, never the underlying key. The bound turns that
#: unbounded growth into a bounded working set — the records that are
#: actually read stay, the ones nobody reads again fall out.
#:
#: 1024 records comfortably covers the in-tree consumers: the plan
#: index (three keys per plan), the routing-fitness signals, the
#: approval history and the in-flight workflow records all live well
#: under it, while the event log — the one producer that writes
#: without bound — is exactly the one whose oldest records are worth
#: losing.
DEFAULT_MAX_ENTRIES: Final[int] = 1024


class ProcessLocalKV:
    """Thread-safe string-shape KV for the server's own substrate.

    The MCP server is single-process; multiple concurrent tool calls run
    in the same event loop. A plain ``dict`` is safe under CPython's GIL
    for individual operations, but a ``threading.Lock`` makes the
    read-modify-write patterns in :meth:`list_prefix` race-free. The lock
    is held only across the in-memory mutation, not across any await, so
    it never blocks the event loop.

    **Expiry is lazy.** There is no background sweeper thread: an entry
    stops being visible the instant its deadline passes (every read
    path checks the deadline), and the record is physically dropped the
    next time the store is touched after that. A sweeper was rejected
    deliberately — the store is a module-level singleton with no
    lifecycle owner, so a daemon thread inside this module would have to
    be started and stopped by nobody, and it would make :meth:`count`
    (a health-feed metric) depend on thread timing rather than on the
    data. No caller relies on an expired entry being *physically* gone:
    the in-tree TTL users — the plan_index index, the watchdog lease,
    the approval TTL, the adapter health cache — all want the record to
    *read* as absent, which lazy expiry delivers exactly.

    The clock is injectable (:meth:`__init__`) so a test can advance
    time without sleeping.

    **The store is bounded.** It holds at most ``max_entries`` live
    records (1024 by default). A write past that bound evicts the
    least-recently-used record. The bound is enforced on the *live*
    count, not on the number of writes: a record whose TTL has lapsed
    does not occupy a slot, because it is not readable any more.

    Eviction order is **recency**, not insertion order: a successful
    :meth:`get` promotes its record, and so does a re-write. The
    records worth keeping are the ones somebody is still reading — the
    plan index's live records, the routing-fitness signals, the
    in-flight workflow state. The record worth losing is the one
    nobody has read since it was written.

    :meth:`list_prefix` deliberately does **not** promote what it
    returns. A listing is a bulk read of a whole namespace; if it
    promoted every match, one scan would protect the entire namespace
    from eviction and the bound would stop meaning anything.
    """

    def __init__(
        self,
        *,
        now: Callable[[], float] | None = None,
        max_entries: int = DEFAULT_MAX_ENTRIES,
    ) -> None:
        if max_entries < 1:
            raise ValueError(f"max_entries must be >= 1, got {max_entries}")
        self._data: OrderedDict[str, str] = OrderedDict()
        #: Key -> absolute deadline, in seconds on the injected clock.
        self._expiry: dict[str, float] = {}
        #: A lower bound on the earliest deadline still outstanding.
        self._next_expiry: float | None = None
        #: The most records the store may hold at once.
        self._max_entries = max_entries
        self._now = now or time.monotonic
        self._lock = threading.Lock()

    def get(self, key: str) -> str | None:
        with self._lock:
            self._purge_expired(self._now())
            value = self._data.get(key)
            if value is not None:
                # A hit is a use: promote it so the record survives the
                # next eviction while the ones nobody reads do not.
                self._data.move_to_end(key)
            return value

    def put(self, key: str, value: str, ttl: int | None = None) -> None:
        """Store ``value`` under ``key``.

        ``ttl`` is the entry's lifetime in **seconds**. ``None`` means
        the entry never expires. A ``ttl`` of zero (or less) expires
        the entry immediately — it reads as absent on the next read,
        which is the ``EXPIRE key 0`` semantic of a real KV store.

        Re-writing a key replaces its expiry: a write without a TTL
        clears a previously recorded deadline, so an entry can never be
        evicted by a deadline that no longer applies to it.

        A write also refreshes the record's recency and may evict
        another record to stay within the store's bound — see
        :meth:`_evict_overflow`.
        """
        with self._lock:
            now = self._now()
            self._purge_expired(now)
            self._data[key] = value
            # A write is a use: the record becomes the most recently
            # used one, so a rewrite protects it from the next eviction.
            self._data.move_to_end(key)
            if ttl is None:
                self._expiry.pop(key, None)
            else:
                deadline = now + ttl
                self._expiry[key] = deadline
                # ``_next_expiry`` is a lower bound on the earliest deadline
                # still outstanding, so it only ever moves down here.
                if self._next_expiry is None or deadline < self._next_expiry:
                    self._next_expiry = deadline
            self._evict_overflow()

    def delete(self, key: str) -> None:
        with self._lock:
            self._data.pop(key, None)
            self._expiry.pop(key, None)

    def list_prefix(self, prefix: str) -> list[tuple[str, str]]:
        """Every live record whose key starts with ``prefix``.

        The result is **sorted by key**, not in recency order. The
        store's internal order is recency (it is an LRU), and recency
        moves as records are read — a listing that followed it would
        return a different order for the same records depending on who
        had read what in between. Sorting makes the listing stable and
        lets a reader rely on it: the plan index's ``list_all`` walks
        ``plan_index/`` and expects the primary ``plan_index/{id}``
        keys to come before the ``plan_index/status/...`` secondary
        index entries.
        """
        with self._lock:
            self._purge_expired(self._now())
            return sorted((k, v) for k, v in self._data.items() if k.startswith(prefix))

    def count(self) -> int:
        """Number of live (non-expired) records currently stored.

        O(1) in the steady state: the expiry index is walked only when a
        TTL has actually lapsed, and the answer is then a plain ``len``
        of the mapping. The storage health probe reports this as the
        feed's ``entities_count`` on every ``/health`` call, so it must
        not copy the mapping the way ``list_prefix("")`` would.

        The count is bounded by the store's capacity — it reports the
        records held, not the records ever written.
        """
        with self._lock:
            self._purge_expired(self._now())
            return len(self._data)

    def clear(self) -> None:
        """Remove every record.

        The store is a process-wide singleton, so a test that writes a
        record would otherwise leak it into every later test in the same
        process. This is the supported way to reset it between tests —
        reaching into ``_data`` from a fixture couples the test to the
        private layout.
        """
        with self._lock:
            self._data.clear()
            self._expiry.clear()
            self._next_expiry = None

    def _evict_overflow(self) -> None:
        """Drop the least-recently-used records until the store fits its bound.

        The caller holds the lock.

        The evicted record is removed from the expiry index too. Skipping
        that would leave the index growing for as long as the process
        lives — the same unbounded growth the bound exists to stop,
        hidden one dict to the side.

        ``_next_expiry`` is a lower bound on the earliest deadline still
        outstanding, so removing a record can only raise the true
        minimum: the bound stays valid without being touched. It is
        recomputed only when the evicted record held it, because that is
        the one case where the bound no longer names a live deadline.
        """
        while len(self._data) > self._max_entries:
            evicted, _value = self._data.popitem(last=False)
            deadline = self._expiry.pop(evicted, None)
            if deadline is not None and deadline == self._next_expiry:
                self._next_expiry = min(self._expiry.values()) if self._expiry else None

    def _purge_expired(self, now: float) -> None:
        """Drop every entry whose deadline has passed.

        The caller holds the lock. The early return keeps the steady
        state O(1): ``_next_expiry`` is a lower bound on the earliest
        deadline still outstanding, so ``now < _next_expiry`` proves
        that nothing has expired and the expiry index does not need to
        be walked at all.
        """
        if self._next_expiry is None or now < self._next_expiry:
            return
        if self._expiry:
            expired = [key for key, deadline in self._expiry.items() if deadline <= now]
            for key in expired:
                del self._expiry[key]
                self._data.pop(key, None)
        self._next_expiry = min(self._expiry.values()) if self._expiry else None


#: Module-level singleton — one per process.
#:
#: The lifespan refactor (commit f6f2976f) runs the plan_index init in
#: the same process as the MCP server, and the substrate facade and the
#: ``mahavishnu_kv_*`` tools both live in that process, so one instance
#: serves all of them.
kv_store = ProcessLocalKV()


__all__ = ["ProcessLocalKV", "kv_store"]
