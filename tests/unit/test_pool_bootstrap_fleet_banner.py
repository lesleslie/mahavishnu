"""Unit tests for the fleet session-start banner text.

The banner is the operator's first sight of the fleet, so the things it
says have to be true and bounded:

- It is ONE line. Claude Code labels every line of a multi-line payload
  separately, so a line per component would render as five separate
  announcements rather than one.
- The canonical status vocabulary (``ok`` / ``degraded`` / ``unhealthy``
  / ``unknown`` / ``disabled``) is not the banner's vocabulary
  (``alive`` / ``warming up`` / ``DEGRADED`` / ``partially up`` /
  ``UNREACHABLE``), and the mapping between them is explicit.
- Reachability is what tells "still warming up" apart from "did not
  answer"; both arrive as ``unknown``.
- The state word is the fleet's AGGREGATE, so a backing service that is
  degraded or unreachable moves it.
- A component that does not report a version has NO version in the
  banner. ``vNone`` must never be producible.
- The pool counts are read from the pool summary: the count, and per
  pool the name and the worker counts. An empty fleet is rendered, not
  papered over with an invented pool.

The file name carries ``pool_bootstrap`` so the plan's validation
matrix (``-k "ecosystem_status or pool_health or pool_bootstrap"``)
actually selects these tests.
"""

from __future__ import annotations

import pytest

from mahavishnu.core.ecosystem_status import CanonicalStatus, ServiceStatus
from mahavishnu.core.fleet_banner import (
    BannerState,
    aggregate_state,
    coerce_service_status,
    display_name,
    ordered_components,
    render_banner,
    render_component_fragment,
    render_pool_detail,
    render_version,
    state_for,
)

_ORDER = ["mahavishnu", "session-buddy", "akosha", "crackerjack", "oneiric"]


def _service(
    status: CanonicalStatus = CanonicalStatus.OK,
    *,
    reachable: bool = True,
    version: str | None = "0.39.0",
) -> ServiceStatus:
    """One component's status, with the fields the banner reads."""
    return ServiceStatus(
        status=status,
        reachable=reachable,
        version=version,
    )


def _fleet(**overrides: ServiceStatus) -> dict[str, ServiceStatus]:
    """The fleet, with the components a test cares about overridden."""
    services = {
        "mahavishnu": _service(version="0.41.0"),
        "session-buddy": _service(version="0.39.2"),
        "akosha": _service(version="0.28.2"),
        "crackerjack": _service(version="0.96.1"),
        "oneiric": _service(version=None),
    }
    services.update(overrides)
    return services


def _state_word(banner: str) -> str:
    """The banner's state word: the first word after the colon."""
    return banner.split(": ", 1)[1].split(",", 1)[0].strip()


# ── the canonical vocabulary to the banner vocabulary ─────────────────


class TestStateMapping:
    """The two vocabularies are different, and the mapping is explicit."""

    @pytest.mark.parametrize(
        ("status", "reachable", "expected"),
        [
            (CanonicalStatus.OK, True, BannerState.ALIVE),
            (CanonicalStatus.WARMING_UP, True, BannerState.WARMING_UP),
            (CanonicalStatus.WARMING_UP, False, BannerState.UNREACHABLE),
            (CanonicalStatus.DEGRADED, True, BannerState.DEGRADED),
            (CanonicalStatus.UNHEALTHY, True, BannerState.DEGRADED),
            (CanonicalStatus.UNKNOWN, True, BannerState.WARMING_UP),
            (CanonicalStatus.UNKNOWN, False, BannerState.UNREACHABLE),
            (CanonicalStatus.DISABLED, True, BannerState.PARTIALLY_UP),
        ],
    )
    def test_every_canonical_status_has_a_banner_word(
        self,
        status: CanonicalStatus,
        reachable: bool,
        expected: BannerState,
    ) -> None:
        """Each canonical status maps to the word an operator expects."""
        assert state_for(status, reachable=reachable) is expected

    def test_a_plain_string_status_maps_the_same_way(self) -> None:
        """The report speaks strings on the wire; they must land the same.

        ``CanonicalStatus`` is a ``StrEnum``, so a string hashes like
        its member -- but ``is`` does not hold for a plain string. A
        caller that passes ``"unknown"`` with ``reachable=False`` would
        otherwise read "warming up" for a component that never
        answered: exactly the mislabelling this module exists to
        prevent.
        """
        assert state_for("unknown", reachable=False) is BannerState.UNREACHABLE
        assert state_for("unknown", reachable=True) is BannerState.WARMING_UP
        assert state_for("warming_up", reachable=True) is BannerState.WARMING_UP
        assert state_for("ok", reachable=True) is BannerState.ALIVE
        assert state_for("degraded", reachable=True) is BannerState.DEGRADED
        assert state_for("unhealthy", reachable=True) is BannerState.DEGRADED
        assert state_for("disabled", reachable=True) is BannerState.PARTIALLY_UP

    def test_a_string_outside_the_vocabulary_is_normalised(self) -> None:
        """``healthy`` is not a canonical value; it still means alive."""
        assert state_for("healthy", reachable=True) is BannerState.ALIVE
        assert state_for("not_configured", reachable=True) is BannerState.PARTIALLY_UP

    def test_a_degraded_component_is_not_unreachable(self) -> None:
        """A component that answered badly is DEGRADED, not UNREACHABLE.

        This is the case the fleet hits when a component answers 503
        with a JSON body: it is up, and it is reporting a problem.
        """
        banner = render_banner(
            _fleet(akosha=_service(CanonicalStatus.DEGRADED, reachable=True)),
            order=_ORDER,
        )
        assert "DEGRADED" in banner
        assert "UNREACHABLE" not in banner

    def test_a_component_that_did_not_answer_is_unreachable(self) -> None:
        """A component whose endpoint never answered reads UNREACHABLE."""
        banner = render_banner(
            _fleet(akosha=_service(CanonicalStatus.UNKNOWN, reachable=False)),
            order=_ORDER,
        )
        assert "akosha UNREACHABLE" in banner

    def test_a_component_that_is_still_warming_up_is_not_unreachable(self) -> None:
        """Oneiric's ``warming_up`` is its own canonical state, not unknown."""
        banner = render_banner(
            _fleet(oneiric=_service(CanonicalStatus.WARMING_UP, reachable=True)),
            order=_ORDER,
        )
        assert "oneiric warming up" in banner
        assert "UNREACHABLE" not in banner

    def test_an_unknown_but_reachable_component_still_reads_warming_up(self) -> None:
        """An older report's ``unknown`` from a component that answered is up."""
        banner = render_banner(
            _fleet(oneiric=_service(CanonicalStatus.UNKNOWN, reachable=True)),
            order=_ORDER,
        )
        assert "oneiric warming up" in banner
        assert "UNREACHABLE" not in banner


# ── the version fragment ─────────────────────────────────────────────


class TestVersionFragment:
    """A component with no version has no version in the banner."""

    def test_a_missing_version_is_omitted_entirely(self) -> None:
        """No version means no version fragment -- not ``vNone``."""
        fragment = render_component_fragment("oneiric", _service(version=None))
        assert fragment == "oneiric alive"
        assert "vNone" not in fragment

    def test_an_empty_version_is_omitted_entirely(self) -> None:
        """An empty string is not a version either."""
        fragment = render_component_fragment("oneiric", _service(version=""))
        assert fragment == "oneiric alive"

    def test_v_none_is_not_producible_anywhere(self) -> None:
        """No input makes the banner print a version it does not have."""
        for version in (None, "", "   "):
            banner = render_banner(
                _fleet(oneiric=_service(version=version)),
                order=_ORDER,
            )
            assert "vNone" not in banner
            assert "None" not in banner

    def test_a_version_gains_the_v_prefix(self) -> None:
        """``0.39.0`` is rendered ``v0.39.0``."""
        assert render_version("0.39.0") == "v0.39.0"

    def test_a_version_that_already_has_the_prefix_keeps_it(self) -> None:
        """``v0.39.0`` is not rendered ``vv0.39.0``."""
        assert render_version("v0.39.0") == "v0.39.0"

    def test_a_whitespace_version_is_omitted(self) -> None:
        """Whitespace is not a version."""
        assert render_version("   ") == ""


# ── the pool detail ──────────────────────────────────────────────────


class TestPoolDetail:
    """The pool counts come from the summary, and nothing is invented."""

    def test_the_count_and_the_per_pool_counts_are_rendered(self) -> None:
        """Two pools, with their names and their worker counts."""
        summary = {
            "pools_active": 2,
            "pools": [
                {
                    "name": "merge-review",
                    "pool_type": "mahavishnu",
                    "status": "running",
                    "workers": 0,
                    "min_workers": 1,
                    "max_workers": 10,
                },
                {
                    "name": "test-pool",
                    "pool_type": "mahavishnu",
                    "status": "running",
                    "workers": 1,
                    "min_workers": 1,
                    "max_workers": 10,
                },
            ],
        }
        assert render_pool_detail(summary) == (
            "2 pools active, merge-review 0/10 workers, test-pool 1/10 workers"
        )

    def test_an_empty_fleet_renders_zero_pools_and_invents_none(self) -> None:
        """An empty summary is a state the banner renders."""
        summary = {"pools_active": 0, "pools": []}
        detail = render_pool_detail(summary)
        assert detail == "0 pools active"
        assert "workers" not in detail

    def test_a_missing_summary_renders_nothing(self) -> None:
        """No pool health means no pool fragment, not an invented one."""
        assert render_pool_detail(None) == ""

    def test_one_pool_is_singular(self) -> None:
        """``1 pool active``, not ``1 pools active``."""
        summary = {
            "pools_active": 1,
            "pools": [
                {
                    "name": "session-start-bootstrap",
                    "pool_type": "mahavishnu",
                    "status": "running",
                    "workers": 1,
                    "min_workers": 1,
                    "max_workers": 3,
                }
            ],
        }
        assert render_pool_detail(summary) == (
            "1 pool active, session-start-bootstrap 1/3 workers"
        )

    def test_a_pool_without_worker_counts_is_named_only(self) -> None:
        """A pool row that carries no counts is still named."""
        summary = {
            "pools_active": 1,
            "pools": [{"name": "odd-pool", "pool_type": "mahavishnu"}],
        }
        assert render_pool_detail(summary) == "1 pool active, odd-pool"

    def test_a_count_that_is_not_a_number_falls_back_to_the_rows(self) -> None:
        """The count is the number of pools the summary describes."""
        summary = {
            "pools_active": "two",
            "pools": [
                {"name": "one", "workers": 0, "max_workers": 1},
                {"name": "two", "workers": 1, "max_workers": 1},
            ],
        }
        assert render_pool_detail(summary) == (
            "2 pools active, one 0/1 workers, two 1/1 workers"
        )


# ── the whole banner ─────────────────────────────────────────────────


class TestBanner:
    """The banner's shape: one line, the fleet's state, every component."""

    def test_the_banner_is_one_line(self) -> None:
        """A multi-line payload renders as separate announcements."""
        banner = render_banner(_fleet(), order=_ORDER)
        assert "\n" not in banner
        assert banner.count("\n") == 0

    def test_the_banner_starts_with_the_fleet_and_the_gateway(self) -> None:
        """The line opens the way the spec's format says."""
        banner = render_banner(_fleet(), order=_ORDER)
        assert banner.startswith("○○○ Mahavishnu (wedgwoodwebworks): ")

    def test_the_state_word_is_the_fleets_aggregate(self) -> None:
        """A healthy fleet reads alive."""
        banner = render_banner(_fleet(), order=_ORDER)
        assert _state_word(banner) == "alive"

    def test_the_state_word_changes_when_a_component_is_degraded(self) -> None:
        """The aggregate is load-bearing, not decorative."""
        before = _state_word(render_banner(_fleet(), order=_ORDER))
        after = _state_word(
            render_banner(
                _fleet(akosha=_service(CanonicalStatus.DEGRADED, reachable=True)),
                order=_ORDER,
            )
        )
        assert before == "alive"
        assert after == "DEGRADED"
        assert after != before

    def test_the_state_word_changes_when_a_component_is_unreachable(self) -> None:
        """A component that did not answer moves the state word too."""
        before = _state_word(render_banner(_fleet(), order=_ORDER))
        after = _state_word(
            render_banner(
                _fleet(akosha=_service(CanonicalStatus.UNKNOWN, reachable=False)),
                order=_ORDER,
            )
        )
        assert before == "alive"
        assert after == "partially up"
        assert after != before

    def test_every_component_is_named_on_the_line(self) -> None:
        """No component is summarised away."""
        banner = render_banner(_fleet(), order=_ORDER)
        for component in _ORDER:
            assert component in banner

    def test_a_degraded_component_is_named_not_summarised_away(self) -> None:
        """The fragment names the component that is in trouble."""
        banner = render_banner(
            _fleet(akosha=_service(CanonicalStatus.DEGRADED, reachable=True)),
            order=_ORDER,
        )
        assert "akosha DEGRADED" in banner

    def test_the_mahavishnu_line_carries_the_pool_counts(self) -> None:
        """The pools belong to this process, so they ride its line."""
        summary = {
            "pools_active": 1,
            "pools": [
                {
                    "name": "session-start-bootstrap",
                    "pool_type": "mahavishnu",
                    "status": "running",
                    "workers": 1,
                    "min_workers": 1,
                    "max_workers": 3,
                }
            ],
        }
        banner = render_banner(_fleet(), summary, order=_ORDER)
        assert "1 pool active" in banner
        assert "session-start-bootstrap 1/3 workers" in banner

    def test_the_configured_order_is_kept(self) -> None:
        """Two sessions in a row read the same, in the same order."""
        banner = render_banner(_fleet(), order=_ORDER)
        positions = [banner.index(component) for component in _ORDER]
        assert positions == sorted(positions)

    def test_an_unordered_map_still_renders_in_a_stable_order(self) -> None:
        """The probed services arrive in completion order; the banner sorts.

        Without an explicit order the CANONICAL order applies -- the
        order the committed ``services:`` block is written in -- so the
        line reads the same whether the map came from the server's
        report or from the direct probe.
        """
        services = {
            "oneiric": _service(version=None),
            "akosha": _service(version="0.28.2"),
            "mahavishnu": _service(version="0.41.0"),
        }
        banner = render_banner(services)
        positions = [
            banner.index(component) for component in ("mahavishnu", "akosha", "oneiric")
        ]
        assert positions == sorted(positions)

    def test_an_empty_fleet_says_so(self) -> None:
        """Nothing measured is not the same as nothing alive."""
        banner = render_banner({})
        assert banner == (
            "○○○ Mahavishnu (wedgwoodwebworks): UNREACHABLE, "
            "no fleet component reported"
        )

    def test_the_canonical_order_leads_and_the_rest_follow_alphabetically(
        self,
    ) -> None:
        """The known components keep their order; the unknown ones sort.

        A component the banner does not know by name still gets a
        place, and that place does not move between two sessions.
        """
        services = {
            "zeta": _service(),
            "oneiric": _service(),
            "mahavishnu": _service(),
            "alpha": _service(),
        }
        assert ordered_components(services) == [
            "mahavishnu",
            "oneiric",
            "alpha",
            "zeta",
        ]

    def test_the_aggregate_state_reads_the_whole_fleet(self) -> None:
        """One component down and one alive reads as partially up."""
        services = {
            "akosha": _service(CanonicalStatus.UNKNOWN, reachable=False),
            "crackerjack": _service(),
        }
        assert aggregate_state(services) is BannerState.PARTIALLY_UP

    def test_every_component_down_reads_as_unreachable(self) -> None:
        """No component answered: the fleet is unreachable, not partial."""
        services = {
            "akosha": _service(CanonicalStatus.UNKNOWN, reachable=False),
            "oneiric": _service(CanonicalStatus.UNKNOWN, reachable=False),
        }
        assert aggregate_state(services) is BannerState.UNREACHABLE

    def test_a_disabled_component_with_a_healthy_one_reads_as_partially_up(
        self,
    ) -> None:
        """A component that is switched off is part of the fleet's state."""
        services = {
            "akosha": _service(CanonicalStatus.DISABLED, reachable=False),
            "crackerjack": _service(),
        }
        assert aggregate_state(services) is BannerState.PARTIALLY_UP

    def test_an_unknown_component_is_named_in_the_line(self) -> None:
        """A component the banner does not know by name still gets one."""
        banner = render_banner(
            {"some-new-component": _service(version="1.0.0")},
            order=["some-new-component"],
        )
        assert "some-new-component alive v1.0.0" in banner

    def test_a_component_without_a_known_name_gets_a_readable_one(self) -> None:
        """A component the banner has no name for is title-cased."""
        assert display_name("some-new-component") == "Some New Component"
        assert display_name("mahavishnu") == "Mahavishnu"


# ── the enrichment path ──────────────────────────────────────────────


class TestCoercion:
    """The MCP enrichment arrives as JSON; it is read as the same shape."""

    def test_a_json_entry_becomes_a_service_status(self) -> None:
        """The report's JSON and the direct probe's model agree."""
        raw = {"status": "degraded", "reachable": True, "version": "0.28.2"}
        status = coerce_service_status(raw)
        assert status.status is CanonicalStatus.DEGRADED
        assert status.reachable is True
        assert status.version == "0.28.2"

    def test_a_json_entry_without_a_version_has_none(self) -> None:
        """No version in the JSON means no version in the banner."""
        status = coerce_service_status({"status": "unknown", "reachable": True})
        assert status.version is None
        fragment = render_component_fragment("oneiric", status)
        assert fragment == "oneiric warming up"

    def test_a_warming_up_json_entry_keeps_its_status(self) -> None:
        """The canonical warming_up status reaches the banner fragment."""
        status = coerce_service_status({"status": "warming_up", "reachable": True})
        assert status.status is CanonicalStatus.WARMING_UP
        assert render_component_fragment("oneiric", status) == "oneiric warming up"

    def test_a_model_instance_passes_through_unchanged(self) -> None:
        """A model instance is already the shape the renderer wants."""
        original = _service()
        assert coerce_service_status(original) is original

    def test_the_error_is_carried_so_the_failure_can_be_classified(self) -> None:
        """The report's error text survives the normalisation.

        The caller reads the text to classify the failure into a
        failure CLASS and then discards it. Dropping the error here
        would leave the server's report unable to say anything more
        precise than "ok" or "refused".
        """
        status = coerce_service_status(
            {"status": "degraded", "reachable": True, "error": "HTTP 503"}
        )
        assert status.error == "HTTP 503"

    def test_an_entry_without_an_error_has_none(self) -> None:
        """No error in the JSON means no error to classify."""
        status = coerce_service_status({"status": "ok", "reachable": True})
        assert status.error is None
