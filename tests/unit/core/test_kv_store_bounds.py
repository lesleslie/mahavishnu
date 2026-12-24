"""The process-local KV store's size bound.

The store is a process-wide singleton with no lifecycle owner, so
nothing else bounds it. Several in-tree producers — the ecosystem
event log above all — write a record per event and prune only their
own *index*, never the underlying key, so a long-running server grows
the mapping for the life of the process.

The store is therefore bounded at
:data:`~mahavishnu.core.kv_store.DEFAULT_MAX_ENTRIES` live records,
with the least-recently-used one evicted when a write pushes it past
that bound. These tests pin the bound, the eviction policy, and the
two things that must keep working alongside it: the per-entry TTL and
the expiry index that backs it (which has to shrink with the data, or
the bound is only half a bound).

The clock is injected, so none of these tests sleeps.
"""

from __future__ import annotations

import pytest

from mahavishnu.core.kv_store import DEFAULT_MAX_ENTRIES, ProcessLocalKV

pytestmark = pytest.mark.unit


class _Clock:
    """A manually advanced monotonic clock (seconds)."""

    def __init__(self, start: float = 1_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock() -> _Clock:
    return _Clock()


@pytest.fixture
def store(clock: _Clock) -> ProcessLocalKV:
    """A store on its own clock — not the process-wide singleton."""
    return ProcessLocalKV(now=clock)


@pytest.fixture
def small_store(clock: _Clock) -> ProcessLocalKV:
    """A store with a small bound, so eviction is observable directly."""
    return ProcessLocalKV(now=clock, max_entries=3)


class TestBound:
    """The store cannot grow without bound."""

    def test_the_default_bound_is_1024(self) -> None:
        assert DEFAULT_MAX_ENTRIES == 1024
        assert ProcessLocalKV()._max_entries == 1024

    def test_writing_past_the_bound_keeps_the_store_at_the_bound(
        self, store: ProcessLocalKV
    ) -> None:
        for i in range(DEFAULT_MAX_ENTRIES + 500):
            store.put(f"k{i}", "v")

        assert store.count() == DEFAULT_MAX_ENTRIES

    def test_the_bound_is_on_live_records_not_on_writes(
        self, clock: _Clock, store: ProcessLocalKV
    ) -> None:
        """An expired record does not occupy a slot.

        The bound is on what the store *holds*, not on what it was
        told to keep. A record whose TTL has lapsed is not readable
        any more, so it must not push a live record out.
        """
        for i in range(DEFAULT_MAX_ENTRIES + 100):
            store.put(f"k{i}", "v", ttl=60)

        clock.advance(61)
        # The next write sweeps the lapsed records out first, so the
        # store is empty rather than saturated with dead entries.
        store.put("fresh", "v")

        assert store.count() == 1

    def test_a_bound_below_one_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="max_entries"):
            ProcessLocalKV(max_entries=0)


class TestEvictionPolicy:
    """The least-recently-used record is the one that goes."""

    def test_the_oldest_record_is_evicted(self, small_store: ProcessLocalKV) -> None:
        small_store.put("a", "va")
        small_store.put("b", "vb")
        small_store.put("c", "vc")
        small_store.put("d", "vd")

        assert small_store.count() == 3
        assert small_store.get("a") is None
        assert small_store.get("b") == "vb"
        assert small_store.get("d") == "vd"

    def test_a_read_record_survives_the_eviction(
        self, small_store: ProcessLocalKV
    ) -> None:
        """A record somebody is still reading is not the one that goes."""
        small_store.put("a", "va")
        small_store.put("b", "vb")
        small_store.put("c", "vc")

        # Reading "a" makes it the most recently used record.
        assert small_store.get("a") == "va"

        small_store.put("d", "vd")

        assert small_store.get("a") == "va"
        assert small_store.get("b") is None

    def test_a_rewritten_record_survives_the_eviction(
        self, small_store: ProcessLocalKV
    ) -> None:
        """A re-write is a use too — the plan index rewrites its records."""
        small_store.put("a", "va")
        small_store.put("b", "vb")
        small_store.put("c", "vc")

        small_store.put("a", "va2")

        small_store.put("d", "vd")

        assert small_store.get("a") == "va2"
        assert small_store.get("b") is None

    def test_an_evicted_record_is_absent_from_a_listing(
        self, small_store: ProcessLocalKV
    ) -> None:
        small_store.put("pfx/a", "va")
        small_store.put("pfx/b", "vb")
        small_store.put("pfx/c", "vc")
        small_store.put("pfx/d", "vd")

        assert small_store.list_prefix("pfx/") == [
            ("pfx/b", "vb"),
            ("pfx/c", "vc"),
            ("pfx/d", "vd"),
        ]


class TestExpiryIndex:
    """The expiry index shrinks with the data it indexes."""

    def test_an_evicted_record_leaves_no_deadline_behind(
        self, small_store: ProcessLocalKV
    ) -> None:
        """The bound is only half a bound if the sidecar keeps growing."""
        small_store.put("a", "va", ttl=600)
        small_store.put("b", "vb", ttl=600)
        small_store.put("c", "vc", ttl=600)
        small_store.put("d", "vd", ttl=600)

        assert "a" not in small_store._expiry
        assert set(small_store._expiry) == {"b", "c", "d"}

    def test_the_expiry_index_stays_bounded_under_a_flood(
        self, store: ProcessLocalKV
    ) -> None:
        for i in range(DEFAULT_MAX_ENTRIES + 500):
            store.put(f"k{i}", "v", ttl=600)

        assert len(store._expiry) == DEFAULT_MAX_ENTRIES

    def test_evicting_the_earliest_deadline_moves_the_marker_forward(
        self, small_store: ProcessLocalKV
    ) -> None:
        """The expiry marker must name a deadline the store still holds.

        The store tracks the earliest deadline still outstanding so it
        can skip walking the expiry index when nothing has lapsed —
        the O(1) fast path its docstring promises. Evicting the record
        that held that deadline must move the marker to the next one.

        The TTL outcome is unaffected either way: a stale marker is
        still a valid *lower* bound, so no expiry is ever missed. What
        a stale marker costs is the fast path — the store would walk
        the whole index on every read until the clock passed the
        deadline nobody holds any more.
        """
        small_store.put("soon", "v", ttl=60)
        small_store.put("later", "v", ttl=600)
        small_store.put("third", "v", ttl=600)
        assert small_store._next_expiry == 60.0 + 1_000.0

        # The fourth write evicts "soon" — the record holding the
        # earliest deadline — so the marker must move to the next one.
        small_store.put("newcomer", "v", ttl=600)

        assert small_store.get("soon") is None
        assert small_store._next_expiry == 600.0 + 1_000.0

    def test_a_survivor_still_expires_on_its_own_deadline(
        self, small_store: ProcessLocalKV, clock: _Clock
    ) -> None:
        """The marker moving forward must not move a deadline with it."""
        small_store.put("soon", "v", ttl=60)
        small_store.put("later", "v", ttl=600)
        small_store.put("third", "v", ttl=600)
        small_store.put("newcomer", "v", ttl=600)

        clock.advance(61)
        assert small_store.get("later") == "v"
        clock.advance(600)
        assert small_store.get("later") is None


class TestTtlStillWorks:
    """The TTL contract is unchanged by the bound."""

    def test_an_expired_entry_reads_as_absent(
        self, store: ProcessLocalKV, clock: _Clock
    ) -> None:
        store.put("k", "v", ttl=60)
        clock.advance(61)
        assert store.get("k") is None

    def test_an_expired_entry_is_absent_from_a_listing(
        self, store: ProcessLocalKV, clock: _Clock
    ) -> None:
        store.put("live", "v", ttl=600)
        store.put("dead", "v", ttl=60)
        clock.advance(61)
        assert store.list_prefix("") == [("live", "v")]

    def test_an_expired_entry_is_not_counted(
        self, store: ProcessLocalKV, clock: _Clock
    ) -> None:
        store.put("live", "v", ttl=600)
        store.put("dead", "v", ttl=60)
        clock.advance(61)
        assert store.count() == 1

    def test_rewriting_a_key_without_a_ttl_clears_its_deadline(
        self, store: ProcessLocalKV, clock: _Clock
    ) -> None:
        store.put("k", "v1", ttl=60)
        clock.advance(30)
        store.put("k", "v2")
        clock.advance(120)
        assert store.get("k") == "v2"

    def test_an_expired_record_frees_its_slot(
        self, small_store: ProcessLocalKV, clock: _Clock
    ) -> None:
        """A record that expires frees its slot for a live one.

        The store is full here, so the newcomer would evict something
        if the lapsed records still occupied their slots.
        """
        small_store.put("doomed1", "v", ttl=60)
        small_store.put("doomed2", "v", ttl=60)
        small_store.put("keeper", "v", ttl=600)
        clock.advance(61)

        small_store.put("newcomer", "v")

        assert small_store.get("keeper") == "v"
        assert small_store.get("newcomer") == "v"
        assert small_store.count() == 2
