"""Tests for the defects the 2026-12-05 review pass found.

Each test names the defect it pins. They are grouped by the defect
rather than by the module under test, because the defects are the
reason these tests exist: a module-shaped test suite would not have
noticed that a value was computed in two places and assumed to agree,
which is the defect behind most of what was found.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mahavishnu.plan_execution_index.bundles import Bundle
from mahavishnu.plan_execution_index.dependencies import corpus_from_records
from mahavishnu.plan_execution_index.facts import Authorization, facts_from_record
from mahavishnu.plan_execution_index.index import ExecutionIndex, build_index
from mahavishnu.plan_execution_index.ranking import PlanRecommendation, RankBasis
from mahavishnu.plan_execution_index.render import (
    render_markdown,
    render_view_markdown,
)
from mahavishnu.plan_execution_index.scope import (
    CORPUS_DIR_NAMES,
    ScopeSummary,
    scope_summary_lines,
)

if TYPE_CHECKING:
    from pathlib import Path

REPO = "mahavishnu"


def _record(plan_id: str, **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "plan_id": plan_id,
        "path": f"docs/plans/{plan_id}.md",
        "title": f"Plan {plan_id}",
        "status": "active",
        "role": "implementation",
        "topic": "t",
        "date": "2026-12-05",
        "last_reviewed": "2026-12-05",
        "blocks_on": [],
        "sha": "0" * 40,
        "repo": REPO,
        "updated_at_ms": 0,
        "requirements": [{"id": "REQ-A-1"}],
        "related_plans": [],
    }
    base.update(overrides)
    return base


def _recommendation(
    plan_id: str,
    *,
    signals: tuple[str, ...] = (),
    pending_blockers: int = 0,
    confidence: float = 1.0,
    authorization: Authorization = Authorization.UNSPECIFIED,
    execution_hold: bool = False,
) -> PlanRecommendation:
    return PlanRecommendation(
        plan_id=plan_id,
        path=f"docs/plans/{plan_id}.md",
        title=f"Plan {plan_id}",
        status="active",
        recommended_order=1,
        bundle_id=None,
        execution_surface="single-repo implementation",
        needs="local worker + repo checkout",
        score=0.875,
        confidence=confidence,
        confidence_basis=RankBasis.RULE,
        priority_class="medium",
        reason="[dependency-respecting] no pending blockers; Priority: medium",
        signals=signals,
        pending_blockers=pending_blockers,
        authorization=authorization,
        execution_hold=execution_hold,
        do_not_auto_route=False,
    )


class TestASignalNamesThePlanItNames:
    """The Signals column must resolve against the corpus, not the filter.

    The renderer's own contract: "A plan id is an opaque hash.
    ``blocked_by:`` has to name the plan it names, or the reader is
    left with a hash and no way to act on it." A filtered view used to
    resolve against the filtered rows, so anything the filter dropped
    came out as a bare hash -- and the default view of both surfaces
    filters to ten rows.
    """

    def test_a_filtered_view_names_the_plan_its_row_blocks(self) -> None:
        kept = _recommendation("p1", signals=("blocks:p2",))
        dropped = _recommendation("p2")
        index = ExecutionIndex(
            generated_at="2026-12-05",
            plans=(kept,),
            bundles=(),
            all_plans=(kept, dropped),
        )

        markdown = render_view_markdown(index)

        assert "[Plan p2](p2.md)" in markdown
        assert "blocks:p2" not in markdown

    def test_the_whole_corpus_still_resolves(self) -> None:
        """The unfiltered render must not change."""
        kept = _recommendation("p1", signals=("blocks:p2",))
        dropped = _recommendation("p2")
        index = ExecutionIndex(
            generated_at="2026-12-05",
            plans=(kept, dropped),
            bundles=(),
        )

        markdown = render_markdown(index)

        assert "[Plan p2](p2.md)" in markdown
        assert "blocks:p2" not in markdown


class TestTheBundleTableNamesEveryMember:
    """The Bundles table used to drop the members a filter removed.

    The Purpose column still said how many plans the bundle had -- it
    is computed over the whole membership -- so the table showed three
    members beside "13 plans" and the reader could not tell which ten
    were missing or why.
    """

    def test_a_filtered_view_names_every_member_of_the_bundle(self) -> None:
        kept = _recommendation("p1")
        dropped = _recommendation("p2")
        bundle = Bundle(
            bundle_id="b1",
            purpose="2 plans: declared as related plans",
            plans=("p1", "p2"),
            shared_reasons=(),
            confidence=0.9,
        )
        index = ExecutionIndex(
            generated_at="2026-12-05",
            plans=(kept,),
            bundles=(bundle,),
            all_plans=(kept, dropped),
        )

        markdown = render_view_markdown(index)

        assert "[Plan p2](p2.md)" in markdown
        assert markdown.count("](p2.md)") == 1


class TestAnEmptyFilterIsNotAnEmptyCorpus:
    """ "No open plans are in scope" is a statement about the corpus.

    In a filtered view it was a false one: the corpus ranked 49 plans
    and the filter kept none of them, and the reader was told the
    fleet had no open work.
    """

    def test_a_filter_that_matched_nothing_says_so(self) -> None:
        kept = _recommendation("p1")
        index = ExecutionIndex(
            generated_at="2026-12-05",
            plans=(),
            bundles=(),
            all_plans=(kept,),
        )

        markdown = render_view_markdown(index)

        assert "No plans match this filter." in markdown
        assert "No open plans are in scope." not in markdown

    def test_the_whole_corpus_still_says_it_has_no_open_plans(self) -> None:
        index = ExecutionIndex(generated_at="2026-12-05", plans=(), bundles=())

        markdown = render_markdown(index)

        assert "No open plans are in scope." in markdown


class TestTheScopeDisclosureNamesTheSecondVocabulary:
    """The feature-tracking store has its own status axis.

    The scope line enumerated the plan lifecycle -- active, draft,
    partial -- while the ranked table published the document's own
    status, so five values appeared where three were declared, and the
    legend's priority rule ("high when it is partial") could not be
    applied to a row reading `built`.
    """

    def test_the_disclosure_names_the_feature_store_mapping(self) -> None:
        summary = ScopeSummary(
            total=3,
            included=2,
            excluded=1,
            needs_evidence=0,
            by_reason=(),
        )

        lines = scope_summary_lines(summary, corpus_dirs=CORPUS_DIR_NAMES)

        assert any(line.startswith("- Status vocabulary:") for line in lines)
        assert any("built" in line and "partial" in line for line in lines)

    def test_the_legend_says_how_the_band_is_read(self) -> None:
        summary = ScopeSummary(
            total=1,
            included=1,
            excluded=0,
            needs_evidence=0,
            by_reason=(),
        )
        index = ExecutionIndex(
            generated_at="2026-12-05",
            plans=(_recommendation("p1"),),
            bundles=(),
        )

        markdown = render_markdown(index, scope_summary=summary)

        assert "built` counts as `partial" in markdown


class TestOneDefinitionOfAPendingBlocker:
    """The number of unmet preconditions was computed twice.

    ``ranking.py`` de-duplicated the pending resolutions by plan id and
    built the Reason's clause from that set; ``index.py`` counted the
    same resolutions raw and overwrote both the confidence and the
    published count with the raw number. A plan naming the same
    prerequisite twice was published at the confidence of a plan
    waiting on two, beside a reason naming one -- the contradiction
    the ranker's own docstring forbids.
    """

    def _index_with_a_repeated_prerequisite(self, tmp_path: Path) -> ExecutionIndex:
        (tmp_path / "docs" / "plans").mkdir(parents=True, exist_ok=True)
        records = [
            _record("p1", blocks_on=["docs/plans/p2.md", "docs/plans/p2.md"]),
            _record("p2", status="draft"),
        ]
        corpus = corpus_from_records(
            {REPO: records},
            roots={REPO: tmp_path},
        )
        facts = [facts_from_record(record) for record in records]
        return build_index(facts, corpus=corpus)

    def test_the_count_and_the_confidence_agree_with_the_reason(
        self, tmp_path: Path
    ) -> None:
        index = self._index_with_a_repeated_prerequisite(tmp_path)

        dependent = next(plan for plan in index.plans if plan.plan_id == "p1")

        assert dependent.pending_blockers == 1
        assert dependent.confidence == 0.5
        assert "blocked by 1 pending plan" in dependent.reason


class TestThePayloadNamesItsBundleMembers:
    """The MCP payload carried bundle membership as bare plan ids.

    A plan id is an opaque hash, so a caller that received one could
    neither report what the bundle contained nor find the plan it
    named. Ten of the thirteen members of the largest bundle were
    outside the filtered rows, so they arrived with nothing to resolve
    them against.
    """

    def test_a_member_carries_the_title_and_path_it_resolves_to(self) -> None:
        from mahavishnu.plan_execution_index.api import (
            CorpusState,
            ExecutionIndexResult,
            execution_payload,
        )

        kept = _recommendation("p1")
        dropped = _recommendation("p2")
        bundle = Bundle(
            bundle_id="b1",
            purpose="2 plans: declared as related plans",
            plans=("p1", "p2"),
            shared_reasons=(),
            confidence=0.9,
        )
        result = ExecutionIndexResult(
            corpus=CorpusState(available=True, root="/repo", reason=""),
            summary=ScopeSummary(
                total=2, included=1, excluded=1, needs_evidence=0, by_reason=()
            ),
            index=ExecutionIndex(
                generated_at="2026-12-05",
                plans=(kept, dropped),
                bundles=(bundle,),
            ),
            ranked=(kept,),
            bundles=(bundle,),
            generated_at="2026-12-05",
        )

        payload = execution_payload(result)
        members = payload["bundles"][0]["members"]

        assert {m["plan_id"] for m in members} == {"p1", "p2"}
        outside = next(m for m in members if m["plan_id"] == "p2")
        assert outside["title"] == "Plan p2"
        assert outside["path"] == "docs/plans/p2.md"


class TestAuthorizationIsSeparateFromConfidence:
    """A hold is reported in its own column and does not change the blocker count."""

    def test_a_held_plan_keeps_its_blocker_count_and_says_held(self) -> None:
        held = _recommendation(
            "p1",
            authorization=Authorization.HELD,
            execution_hold=True,
        )
        index = ExecutionIndex(
            generated_at="2026-12-05",
            plans=(held,),
            bundles=(),
        )

        document = render_markdown(index)

        assert "| Authorization |" in document
        assert "| 0 | held (execution_hold) |" in document
        assert "**Authorization**" in document

    def test_operator_required_is_distinct_from_not_declared(self) -> None:
        operator = _recommendation(
            "p1",
            authorization=Authorization.OPERATOR_REQUIRED,
        )
        undeclared = _recommendation("p2")
        index = ExecutionIndex(
            generated_at="2026-12-05",
            plans=(operator, undeclared),
            bundles=(),
        )

        document = render_markdown(index)

        assert "| operator_required |" in document
        assert "| not declared |" in document
