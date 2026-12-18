"""Tests for blocker resolution and the dependency graph.

A ``blocks_on`` entry can be satisfied, still waiting, superseded,
malformed, or outside the corpus entirely. Collapsing those five states
into "satisfied / not satisfied" is how a deleted plan ends up
permanently blocking its dependents, and how a typo ends up silently
ignored. These tests pin the five states, and they pin the two rules that
make the graph usable downstream: the graph is id-space, and it is closed
over the ranked set.

Outside the corpus there are two readings, and the index asks what the
target NAMES: a document the corpus never walked -- a decision record,
an ADR -- is EXTERNAL, because it is not work and so it blocks
nothing, while a document under one of the corpus's stores that the
corpus does not hold is MISSING. Calling the first one MISSING would
publish a falsehood about a file that exists.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from mahavishnu.plan_execution_index.dependencies import (
    BlockerState,
    BlockerTarget,
    Corpus,
    blocking_plans,
    build_dependency_graph,
    corpus_from_records,
    resolve_blocker,
)
from mahavishnu.plan_execution_index.facts import PlanFacts

if TYPE_CHECKING:
    from pathlib import Path

    from mahavishnu.plan_index.types import PlanRecordDict

REPO = "mahavishnu"


def _facts(
    plan_id: str,
    blocks_on: tuple[str, ...] = (),
    *,
    repo: str = REPO,
) -> PlanFacts:
    """One plan's facts, as the index would carry them."""
    return PlanFacts(
        plan_id=plan_id,
        repo=repo,
        path=f"docs/plans/{plan_id}.md",
        title=plan_id,
        status="active",
        role="implementation",
        topic="t",
        last_reviewed="2026-11-23",
        scanned_at_ms=0,
        requirements=(),
        related_plans=(),
        blocks_on=blocks_on,
    )


def _corpus(
    *entries: tuple[str, str | None, str | None],
) -> dict[str, BlockerTarget]:
    """A corpus map from ``(key, status, plan_id)`` triples."""
    return {
        key: BlockerTarget(status=status, plan_id=plan_id)
        for key, status, plan_id in entries
    }


def _record(
    path: str,
    *,
    plan_id: str | None = "id-a",
    status: str | None = "draft",
) -> PlanRecordDict:
    """One store record.

    The store's ``PlanRecordDict`` describes a plan. A document that is
    not a plan carries a null ``plan_id``, and a document whose status
    could not be resolved carries a null ``status``; the cast records
    that the runtime record is wider than the declared shape.
    """
    record: dict[str, object] = {
        "plan_id": plan_id,
        "path": path,
        "title": path,
        "status": status,
        "role": "implementation",
        "topic": "t",
        "date": "2026-11-23",
        "last_reviewed": "2026-11-23",
        "blocks_on": [],
        "sha": "0" * 40,
        "repo": REPO,
        "updated_at_ms": 0,
    }
    return cast("PlanRecordDict", record)


class TestResolveBlocker:
    def test_shipped_target_is_resolved(self) -> None:
        result = resolve_blocker(
            "docs/plans/a.md",
            repo=REPO,
            corpus=_corpus((f"{REPO}/docs/plans/a.md", "shipped", "id-a")),
        )
        assert result.state is BlockerState.RESOLVED

    def test_complete_target_is_resolved(self) -> None:
        result = resolve_blocker(
            "docs/plans/a.md",
            repo=REPO,
            corpus=_corpus((f"{REPO}/docs/plans/a.md", "complete", "id-a")),
        )
        assert result.state is BlockerState.RESOLVED

    # req: REQ-PLANEXEC-005 — Blocker targets resolve to exactly one of five states
    def test_draft_target_is_pending_and_blocks(self) -> None:
        """Not shipped yet means still waiting -- the Review Focus case."""
        result = resolve_blocker(
            "docs/plans/a.md",
            repo=REPO,
            corpus=_corpus((f"{REPO}/docs/plans/a.md", "draft", "id-a")),
        )
        assert result.state is BlockerState.PENDING
        assert "draft" in result.detail

    def test_active_target_is_pending(self) -> None:
        result = resolve_blocker(
            "docs/plans/a.md",
            repo=REPO,
            corpus=_corpus((f"{REPO}/docs/plans/a.md", "active", "id-a")),
        )
        assert result.state is BlockerState.PENDING

    def test_partial_target_is_pending(self) -> None:
        result = resolve_blocker(
            "docs/plans/a.md",
            repo=REPO,
            corpus=_corpus((f"{REPO}/docs/plans/a.md", "partial", "id-a")),
        )
        assert result.state is BlockerState.PENDING

    def test_absent_target_is_missing_not_satisfied(self) -> None:
        """A deleted target is superseded; it must not read as satisfied."""
        result = resolve_blocker("docs/plans/gone.md", repo=REPO, corpus=_corpus())
        assert result.state is BlockerState.MISSING

    def test_external_id_is_external(self) -> None:
        result = resolve_blocker("ext:SOME-EXTERNAL-ID", repo=REPO, corpus=_corpus())
        assert result.state is BlockerState.EXTERNAL
        assert result.plan_id is None

    def test_malformed_target_is_broken(self) -> None:
        result = resolve_blocker("not a path", repo=REPO, corpus=_corpus())
        assert result.state is BlockerState.BROKEN

    def test_absolute_target_is_broken(self) -> None:
        result = resolve_blocker(
            "/Users/someone/docs/plans/a.md", repo=REPO, corpus=_corpus()
        )
        assert result.state is BlockerState.BROKEN

    def test_empty_target_is_broken(self) -> None:
        result = resolve_blocker("", repo=REPO, corpus=_corpus())
        assert result.state is BlockerState.BROKEN
        assert "empty" in result.detail

    def test_target_that_is_not_a_plan_document_is_external(self) -> None:
        """The path is in the corpus, but it names no plan."""
        result = resolve_blocker(
            "docs/decisions/x.md",
            repo=REPO,
            corpus=_corpus((f"{REPO}/docs/decisions/x.md", "shipped", None)),
        )
        assert result.state is BlockerState.EXTERNAL
        assert result.plan_id is None

    def test_unresolved_status_is_pending(self) -> None:
        """We cannot prove it shipped, so it blocks."""
        result = resolve_blocker(
            "docs/plans/a.md",
            repo=REPO,
            corpus=_corpus((f"{REPO}/docs/plans/a.md", None, "id-a")),
        )
        assert result.state is BlockerState.PENDING

    def test_resolution_carries_the_plan_id(self) -> None:
        """The one place a path becomes an id."""
        result = resolve_blocker(
            "docs/plans/a.md",
            repo=REPO,
            corpus=_corpus((f"{REPO}/docs/plans/a.md", "draft", "id-a")),
        )
        assert result.plan_id == "id-a"

    def test_shipped_plan_outside_the_ranked_set_is_still_resolved(self) -> None:
        """ "Not ranked" is not "not there".

        A shipped plan is out of scope for the ranking, but it is still in
        the corpus. Reporting it MISSING would say it was superseded when
        it was merely finished.
        """
        corpus = _corpus((f"{REPO}/docs/plans/shipped.md", "shipped", "id-s"))
        result = resolve_blocker("docs/plans/shipped.md", repo=REPO, corpus=corpus)
        assert result.state is BlockerState.RESOLVED

    def test_target_in_another_repo_resolves_there(self) -> None:
        """A target whose first segment names another repo resolves there."""
        corpus = _corpus(("crackerjack/docs/plans/b.md", "draft", "id-b"))
        result = resolve_blocker(
            "crackerjack/docs/plans/b.md", repo=REPO, corpus=corpus
        )
        assert result.state is BlockerState.PENDING
        assert result.plan_id == "id-b"

    def test_local_target_wins_over_the_qualified_lookup(self) -> None:
        """Local first: the referring plan's own repo is the default home."""
        corpus = _corpus(
            (f"{REPO}/docs/plans/a.md", "draft", "id-local"),
            ("crackerjack/docs/plans/a.md", "shipped", "id-other"),
        )
        result = resolve_blocker("docs/plans/a.md", repo=REPO, corpus=corpus)
        assert result.plan_id == "id-local"

    def test_qualified_target_resolves_in_its_own_repo(self) -> None:
        """A target already written as "<repo>/<path>" resolves directly."""
        corpus = _corpus(("crackerjack/docs/plans/b.md", "draft", "id-b"))
        result = resolve_blocker(
            "crackerjack/docs/plans/b.md", repo="crackerjack", corpus=corpus
        )
        assert result.plan_id == "id-b"


class TestTheDanglingReference:
    """A target that names no document is judged against the disk.

    A dangling reference and a superseded plan look identical in the
    corpus, and they need opposite handling. A typo is a defect to
    escalate -- the design says so -- and a superseded plan must not
    demote its dependents. Reporting one as the other tells a reader a
    deletion happened when a typo did.
    """

    def _corpus_with_root(
        self,
        tmp_path: Path,
        *,
        records: list[PlanRecordDict] | None = None,
    ) -> Corpus:
        """A corpus whose repo root is ``tmp_path``."""
        (tmp_path / "docs" / "plans").mkdir(parents=True, exist_ok=True)
        return corpus_from_records(
            {REPO: records if records is not None else [_record("docs/plans/a.md")]},
            roots={REPO: tmp_path},
        )

    def test_a_typo_in_a_plan_path_is_broken(self, tmp_path: Path) -> None:
        corpus = self._corpus_with_root(tmp_path)
        result = resolve_blocker("docs/plans/typo.md", repo=REPO, corpus=corpus)
        assert result.state is BlockerState.BROKEN
        assert "dangling" in result.detail

    def test_a_typo_in_a_spec_path_is_broken(self, tmp_path: Path) -> None:
        corpus = self._corpus_with_root(tmp_path)
        result = resolve_blocker("docs/specs/typo.md", repo=REPO, corpus=corpus)
        assert result.state is BlockerState.BROKEN

    def test_a_feature_tracking_target_that_exists_nowhere_is_missing(
        self, tmp_path: Path
    ) -> None:
        """BROKEN is gated on plan and spec documents, not on the corpus.

        The dangling test asks whether the target names a plan or spec
        document -- the two kinds a plan waits on. A feature-tracking
        document is neither, so a target naming one that exists nowhere
        is MISSING, not a dangling reference.
        """
        corpus = self._corpus_with_root(tmp_path)
        result = resolve_blocker(
            "docs/feature-tracking/absent.md", repo=REPO, corpus=corpus
        )
        assert result.state is BlockerState.MISSING

    def test_an_archived_target_is_missing(self, tmp_path: Path) -> None:
        """A superseded plan was MOVED, so the document is still there."""
        archive = tmp_path / "docs" / "plans" / ".archive"
        archive.mkdir(parents=True)
        (archive / "old.md").write_text("x", encoding="utf-8")
        corpus = self._corpus_with_root(tmp_path)
        result = resolve_blocker("docs/plans/old.md", repo=REPO, corpus=corpus)
        assert result.state is BlockerState.MISSING

    def test_a_tracked_list_overrides_the_disk(self, tmp_path: Path) -> None:
        """With git's list in hand the disk is not read at all.

        An ignored archive copy is on the disk and not in the list, so it
        must not rescue the target from being dangling; a tracked copy
        that is NOT on the disk is still a document that exists.
        """
        archive = tmp_path / "docs" / "plans" / ".archive"
        archive.mkdir(parents=True)
        (archive / "old.md").write_text("x", encoding="utf-8")
        ignored = corpus_from_records(
            {REPO: []}, roots={REPO: tmp_path}, tracked={REPO: frozenset()}
        )
        assert (
            resolve_blocker("docs/plans/old.md", repo=REPO, corpus=ignored).state
            is BlockerState.BROKEN
        )
        tracked = corpus_from_records(
            {REPO: []},
            roots={REPO: tmp_path},
            tracked={REPO: frozenset({"docs/plans/.archive/2026/old.md"})},
        )
        assert (
            resolve_blocker("docs/plans/old.md", repo=REPO, corpus=tracked).state
            is BlockerState.MISSING
        )

    def test_a_target_that_exists_at_its_path_is_missing(self, tmp_path: Path) -> None:
        """It exists; the index simply did not read it."""
        corpus = self._corpus_with_root(tmp_path)
        (tmp_path / "docs" / "plans" / "unread.md").write_text("x", encoding="utf-8")
        result = resolve_blocker("docs/plans/unread.md", repo=REPO, corpus=corpus)
        assert result.state is BlockerState.MISSING

    def test_a_target_outside_the_plan_stores_is_external(self, tmp_path: Path) -> None:
        """An ADR is not a plan document, so it is not work and blocks nothing.

        MISSING would claim that nothing is there, and that is a claim
        about the disk that the index does not make.
        """
        corpus = self._corpus_with_root(tmp_path)
        result = resolve_blocker("docs/adr/013-boundary.md", repo=REPO, corpus=corpus)
        assert result.state is BlockerState.EXTERNAL

    def test_a_target_in_another_repo_is_missing(self, tmp_path: Path) -> None:
        """This module cannot see another repository's disk."""
        corpus = self._corpus_with_root(tmp_path)
        result = resolve_blocker("akosha/docs/plans/typo.md", repo=REPO, corpus=corpus)
        assert result.state is BlockerState.MISSING

    def test_a_corpus_without_roots_cannot_judge_the_disk(self) -> None:
        """No roots means no disk, and the safe reading is MISSING."""
        corpus = corpus_from_records({REPO: [_record("docs/plans/a.md")]})
        result = resolve_blocker("docs/plans/typo.md", repo=REPO, corpus=corpus)
        assert result.state is BlockerState.MISSING

    def test_a_repo_with_no_known_root_cannot_judge_the_disk(
        self, tmp_path: Path
    ) -> None:
        corpus = self._corpus_with_root(tmp_path)
        result = resolve_blocker("docs/plans/typo.md", repo="akosha", corpus=corpus)
        assert result.state is BlockerState.MISSING

    def test_a_broken_target_creates_no_edge(self, tmp_path: Path) -> None:
        """A defect is reported, not silently waited on."""
        corpus = self._corpus_with_root(tmp_path)
        facts = [_facts("p1", ("docs/plans/typo.md",)), _facts("id-a")]
        resolutions = {
            "p1": [
                resolve_blocker("docs/plans/typo.md", repo=REPO, corpus=corpus),
            ]
        }
        assert build_dependency_graph(facts, resolutions) == {"p1": [], "id-a": []}

    def test_a_target_that_climbs_out_of_the_repository_is_broken(
        self, tmp_path: Path
    ) -> None:
        """A document outside the repository is not this index's business."""
        corpus = self._corpus_with_root(tmp_path)
        result = resolve_blocker(
            "docs/plans/../../etc/passwd", repo=REPO, corpus=corpus
        )
        assert result.state is BlockerState.BROKEN
        assert "repo-relative" in result.detail


class TestTheDocumentOutsideTheCorpus:
    """A target that names a document the corpus never walked.

    A plan may wait on a decision record or an ADR: a real document,
    tracked in the repository, and not work. The corpus walks the plan,
    spec and feature-tracking stores and nothing else, so it never held
    those documents -- and in the mapping alone, "there is a document
    there and it is not a plan" and "there is nothing there at all"
    look exactly the same. The index asks what the target NAMES, so
    the answer is the same either way: it is not work, and it blocks
    nothing.
    """

    def _corpus_with_root(self, tmp_path: Path) -> Corpus:
        """A corpus whose repo root is ``tmp_path``."""
        (tmp_path / "docs" / "plans").mkdir(parents=True, exist_ok=True)
        return corpus_from_records(
            {REPO: [_record("docs/plans/a.md")]},
            roots={REPO: tmp_path},
        )

    def test_a_decision_record_is_external(self, tmp_path: Path) -> None:
        """It is not a plan document, so it blocks nothing."""
        corpus = self._corpus_with_root(tmp_path)
        result = resolve_blocker("docs/decisions/posture.md", repo=REPO, corpus=corpus)
        assert result.state is BlockerState.EXTERNAL
        assert "not a plan document" in result.detail

    def test_a_decision_record_is_external_whether_or_not_it_is_there(
        self, tmp_path: Path
    ) -> None:
        """The index asks what the target names, not what the disk holds.

        Whether a decision record is on this machine is the link
        checker's question. A tracked index that changed with the
        checkout that rendered it would report staleness that no corpus
        change caused.
        """
        decisions = tmp_path / "docs" / "decisions"
        decisions.mkdir(parents=True)
        (decisions / "posture.md").write_text("x", encoding="utf-8")
        corpus = self._corpus_with_root(tmp_path)
        present = resolve_blocker("docs/decisions/posture.md", repo=REPO, corpus=corpus)
        absent = resolve_blocker("docs/decisions/absent.md", repo=REPO, corpus=corpus)
        assert present.state is absent.state is BlockerState.EXTERNAL

    def test_an_out_of_corpus_target_blocks_nothing(self, tmp_path: Path) -> None:
        """It is not work: no edge, and no pending blocker to halve a score."""
        corpus = self._corpus_with_root(tmp_path)
        target = "docs/decisions/posture.md"
        facts = [_facts("p1", (target,))]
        resolutions = {
            "p1": [resolve_blocker(target, repo=REPO, corpus=corpus)],
        }
        assert build_dependency_graph(facts, resolutions) == {"p1": []}

    def test_a_qualified_out_of_corpus_target_is_external(self, tmp_path: Path) -> None:
        """A sibling repository has the same stores, so the store decides."""
        corpus = self._corpus_with_root(tmp_path)
        result = resolve_blocker(
            "akosha/docs/decisions/posture.md", repo=REPO, corpus=corpus
        )
        assert result.state is BlockerState.EXTERNAL

    def test_a_qualified_plan_target_is_not_external(self, tmp_path: Path) -> None:
        """A plan document is the corpus's business, wherever it lives."""
        corpus = self._corpus_with_root(tmp_path)
        result = resolve_blocker("akosha/docs/plans/x.md", repo=REPO, corpus=corpus)
        assert result.state is BlockerState.MISSING


class TestCorpusFromRecords:
    def test_corpus_is_keyed_by_repo_and_path(self) -> None:
        corpus = corpus_from_records({REPO: [_record("docs/plans/a.md")]})
        assert f"{REPO}/docs/plans/a.md" in corpus

    def test_corpus_carries_the_plan_id_and_status(self) -> None:
        corpus = corpus_from_records({REPO: [_record("docs/plans/a.md")]})
        entry = corpus[f"{REPO}/docs/plans/a.md"]
        assert entry.plan_id == "id-a"
        assert entry.status == "draft"

    def test_corpus_covers_every_document_read(self) -> None:
        """A shipped plan is out of scope for the ranking, not out of the
        corpus."""
        corpus = corpus_from_records(
            {
                REPO: [
                    _record("docs/plans/open.md", plan_id="id-open"),
                    _record(
                        "docs/plans/shipped.md", plan_id="id-shipped", status="shipped"
                    ),
                ]
            }
        )
        assert len(corpus) == 2
        assert corpus[f"{REPO}/docs/plans/shipped.md"].status == "shipped"

    def test_corpus_spans_every_repo(self) -> None:
        corpus = corpus_from_records(
            {
                REPO: [_record("docs/plans/a.md", plan_id="id-a")],
                "crackerjack": [_record("docs/plans/b.md", plan_id="id-b")],
            }
        )
        assert f"{REPO}/docs/plans/a.md" in corpus
        assert "crackerjack/docs/plans/b.md" in corpus

    def test_corpus_marks_a_document_that_is_not_a_plan(self) -> None:
        corpus = corpus_from_records(
            {REPO: [_record("docs/decisions/x.md", plan_id=None)]}
        )
        assert corpus[f"{REPO}/docs/decisions/x.md"].plan_id is None

    def test_corpus_status_is_the_lifecycle_status(self) -> None:
        """The feature-tracking vocabulary maps onto the lifecycle one."""
        corpus = corpus_from_records(
            {REPO: [_record("docs/plans/a.md", status="adopted")]}
        )
        assert corpus[f"{REPO}/docs/plans/a.md"].status == "shipped"

    def test_unresolvable_status_is_carried_as_none(self) -> None:
        """The unfilled template placeholder resolves to no lifecycle value."""
        corpus = corpus_from_records(
            {REPO: [_record("docs/plans/a.md", status="<built|wired|adopted>")]}
        )
        assert corpus[f"{REPO}/docs/plans/a.md"].status is None

    def test_record_without_a_path_is_skipped(self) -> None:
        corpus = corpus_from_records(
            {REPO: [cast("PlanRecordDict", {"plan_id": "id-a", "status": "draft"})]}
        )
        assert corpus == {}


class TestDependencyGraph:
    # req: REQ-PLANEXEC-006 — The dependency graph is derived from blocks_on, not declared twice
    def test_only_pending_blockers_become_edges(self) -> None:
        facts = [
            _facts("p1", ("docs/plans/a.md", "docs/plans/gone.md")),
            _facts("id-a"),
        ]
        corpus = _corpus((f"{REPO}/docs/plans/a.md", "draft", "id-a"))
        resolutions = {
            "p1": [
                resolve_blocker("docs/plans/a.md", repo=REPO, corpus=corpus),
                resolve_blocker("docs/plans/gone.md", repo=REPO, corpus=corpus),
            ]
        }
        graph = build_dependency_graph(facts, resolutions)
        assert graph["p1"] == ["id-a"]
        assert graph["id-a"] == []

    def test_edge_values_are_plan_ids_not_paths(self) -> None:
        """The graph is id-space: the ranker compares ids for equality."""
        facts = [_facts("p1", ("docs/plans/a.md",)), _facts("id-a")]
        corpus = _corpus((f"{REPO}/docs/plans/a.md", "draft", "id-a"))
        resolutions = {
            "p1": [
                resolve_blocker("docs/plans/a.md", repo=REPO, corpus=corpus),
            ]
        }
        graph = build_dependency_graph(facts, resolutions)
        assert graph["p1"] == ["id-a"]
        assert "docs/plans/a.md" not in graph["p1"]

    def test_resolved_blocker_creates_no_edge(self) -> None:
        facts = [_facts("p1", ("docs/plans/a.md",))]
        corpus = _corpus((f"{REPO}/docs/plans/a.md", "shipped", "id-a"))
        resolutions = {
            "p1": [
                resolve_blocker("docs/plans/a.md", repo=REPO, corpus=corpus),
            ]
        }
        assert build_dependency_graph(facts, resolutions) == {"p1": []}

    def test_missing_broken_and_external_create_no_edge(self) -> None:
        facts = [_facts("p1", ("docs/plans/gone.md", "bad target", "ext:X"))]
        corpus = _corpus()
        resolutions = {
            "p1": [
                resolve_blocker("docs/plans/gone.md", repo=REPO, corpus=corpus),
                resolve_blocker("bad target", repo=REPO, corpus=corpus),
                resolve_blocker("ext:X", repo=REPO, corpus=corpus),
            ]
        }
        assert build_dependency_graph(facts, resolutions) == {"p1": []}

    def test_blocker_outside_the_ranked_set_creates_no_edge(self) -> None:
        """An edge the ranker cannot see would strand the dependent."""
        facts = [_facts("p1", ("docs/plans/a.md",))]
        corpus = _corpus((f"{REPO}/docs/plans/a.md", "draft", "id-a"))
        resolutions = {
            "p1": [
                resolve_blocker("docs/plans/a.md", repo=REPO, corpus=corpus),
            ]
        }
        graph = build_dependency_graph(facts, resolutions)
        assert graph == {"p1": []}

    def test_graph_is_closed_over_the_ranked_set(self) -> None:
        facts = [
            _facts("p1", ("docs/plans/a.md",)),
            _facts("p2", ("docs/plans/b.md",)),
            _facts("id-a"),
            _facts("id-b"),
        ]
        corpus = _corpus(
            (f"{REPO}/docs/plans/a.md", "draft", "id-a"),
            (f"{REPO}/docs/plans/b.md", "draft", "id-b"),
        )
        resolutions = {
            "p1": [
                resolve_blocker("docs/plans/a.md", repo=REPO, corpus=corpus),
            ],
            "p2": [
                resolve_blocker("docs/plans/b.md", repo=REPO, corpus=corpus),
            ],
        }
        graph = build_dependency_graph(facts, resolutions)
        edge_ids = {blocker for blockers in graph.values() for blocker in blockers}
        assert edge_ids <= set(graph.keys())

    def test_graph_has_an_entry_for_every_fact(self) -> None:
        """An empty list, never a silent absence."""
        facts = [_facts("p1"), _facts("p2", ("docs/plans/a.md",))]
        corpus = _corpus((f"{REPO}/docs/plans/a.md", "draft", "id-a"))
        resolutions = {
            "p2": [
                resolve_blocker("docs/plans/a.md", repo=REPO, corpus=corpus),
            ]
        }
        graph = build_dependency_graph(facts, resolutions)
        assert set(graph) == {"p1", "p2"}
        assert graph["p1"] == []

    def test_duplicate_blockers_collapse_to_one_edge(self) -> None:
        facts = [
            _facts("p1", ("docs/plans/a.md", "docs/plans/a.md")),
            _facts("id-a"),
        ]
        corpus = _corpus((f"{REPO}/docs/plans/a.md", "draft", "id-a"))
        resolutions = {
            "p1": [
                resolve_blocker("docs/plans/a.md", repo=REPO, corpus=corpus),
                resolve_blocker("docs/plans/a.md", repo=REPO, corpus=corpus),
            ]
        }
        assert build_dependency_graph(facts, resolutions)["p1"] == ["id-a"]


class TestBlockingPlans:
    def test_blocking_plans_inverts_the_graph(self) -> None:
        facts = [_facts("p1", ("docs/plans/a.md",)), _facts("id-a")]
        corpus = _corpus((f"{REPO}/docs/plans/a.md", "draft", "id-a"))
        resolutions = {
            "p1": [
                resolve_blocker("docs/plans/a.md", repo=REPO, corpus=corpus),
            ]
        }
        graph = build_dependency_graph(facts, resolutions)
        inverse = blocking_plans(graph)
        assert inverse.get("id-a") == ["p1"]

    def test_blocking_plans_is_keyed_by_plan_id(self) -> None:
        facts = [_facts("p1", ("docs/plans/a.md",)), _facts("id-a")]
        corpus = _corpus((f"{REPO}/docs/plans/a.md", "draft", "id-a"))
        resolutions = {
            "p1": [
                resolve_blocker("docs/plans/a.md", repo=REPO, corpus=corpus),
            ]
        }
        graph = build_dependency_graph(facts, resolutions)
        inverse = blocking_plans(graph)
        assert "docs/plans/a.md" not in inverse

    def test_blocking_plans_lists_every_dependent(self) -> None:
        facts = [_facts("p1", ("docs/plans/a.md",)), _facts("p2", ("docs/plans/a.md",))]
        facts.append(_facts("id-a"))
        corpus = _corpus((f"{REPO}/docs/plans/a.md", "draft", "id-a"))
        resolutions = {
            "p1": [
                resolve_blocker("docs/plans/a.md", repo=REPO, corpus=corpus),
            ],
            "p2": [
                resolve_blocker("docs/plans/a.md", repo=REPO, corpus=corpus),
            ],
        }
        graph = build_dependency_graph(facts, resolutions)
        assert blocking_plans(graph) == {"id-a": ["p1", "p2"]}


class TestTheRepoNamespaceMustMatch:
    """The corpus key and the ``repo`` argument are one namespace.

    A corpus keyed by the ecosystem manifest's repo name and a resolver
    handed a git remote URL look in two different namespaces, and every
    target comes back MISSING -- which reads as "superseded" rather than
    as the wiring mistake it is. These tests pin both halves.
    """

    def test_the_manifest_name_resolves(self) -> None:
        corpus = _corpus((f"{REPO}/docs/plans/a.md", "draft", "id-a"))
        resolution = resolve_blocker("docs/plans/a.md", repo=REPO, corpus=corpus)
        assert resolution.state is BlockerState.PENDING
        assert resolution.plan_id == "id-a"

    def test_a_url_finds_nothing_in_a_manifest_keyed_corpus(self) -> None:
        """The failure this guards against, made visible.

        The store's own ``repo`` field is a git remote URL. Passing it
        where the manifest name belongs resolves nothing -- and the
        resolution says MISSING, which a reader would take to mean the
        target was superseded.
        """
        corpus = _corpus((f"{REPO}/docs/plans/a.md", "draft", "id-a"))
        resolution = resolve_blocker(
            "docs/plans/a.md",
            repo="https://github.com/lesleslie/mahavishnu",
            corpus=corpus,
        )
        assert resolution.state is BlockerState.MISSING
        assert resolution.plan_id is None

    def test_a_qualified_target_names_the_manifest_repo(self) -> None:
        """A sibling repo's plan is addressed by the manifest's name."""
        corpus = _corpus(("akosha/docs/plans/a.md", "draft", "id-a"))
        resolution = resolve_blocker("akosha/docs/plans/a.md", repo=REPO, corpus=corpus)
        assert resolution.state is BlockerState.PENDING
        assert resolution.plan_id == "id-a"
