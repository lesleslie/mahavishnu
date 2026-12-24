"""Tests for the index renderer."""

from __future__ import annotations

import re
import subprocess
import sys
from typing import TYPE_CHECKING, Any, cast

import pytest

from mahavishnu.plan_execution_index.dependencies import corpus_from_records
from mahavishnu.plan_execution_index.facts import facts_from_record
from mahavishnu.plan_execution_index.index import build_index
from mahavishnu.plan_execution_index.render import render_markdown
from mahavishnu.plan_execution_index.scope import ScopeReason, ScopeSummary

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from mahavishnu.plan_index.types import PlanRecordDict


def _record(plan_id: str, **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "plan_id": plan_id,
        "path": f"docs/plans/{plan_id}.md",
        "title": f"Plan {plan_id}",
        "status": "active",
        "role": "implementation",
        "topic": "t",
        "date": "2026-11-23",
        "last_reviewed": "2026-11-23",
        "blocks_on": [],
        "sha": "0" * 40,
        "repo": "mahavishnu",
        "updated_at_ms": 0,
        "requirements": [{"id": "REQ-A-1"}],
        "related_plans": [],
    }
    base.update(overrides)
    return base


def _render(*plan_ids: str, **overrides: Any) -> str:
    facts = [facts_from_record(_record(plan_id, **overrides)) for plan_id in plan_ids]
    return render_markdown(build_index(facts))


class TestRenderMarkdown:
    def test_render_names_every_plan(self) -> None:
        markdown = _render("p1", "p2")
        assert "p1" in markdown
        assert "p2" in markdown

    # req: REQ-PLANEXEC-010 — The index renders to a tracked markdown document
    def test_render_has_a_frontmatter_block(self) -> None:
        markdown = _render("p1")
        assert markdown.startswith("---\n")
        assert "status: active" in markdown.split("---")[1]

    def test_render_is_deterministic(self) -> None:
        first = _render("p1")
        second = _render("p1")
        assert first == second

    def test_render_shows_the_surface_and_the_need(self) -> None:
        markdown = _render("p1")
        assert "single-repo implementation" in markdown
        assert "local worker + repo checkout" in markdown


class TestTheFrontmatter:
    def test_it_declares_itself_a_reference_document(self) -> None:
        """The index is not itself a work item."""
        markdown = _render("p1")
        front = markdown.split("---")[1]
        assert "kind: reference" in front
        assert "role: canonical" in front

    def test_it_carries_the_schema_s_required_keys(self) -> None:
        front = _render("p1").split("---")[1]
        for key in ("status:", "role:", "date:", "last_reviewed:", "topic:"):
            assert key in front

    def test_the_dates_come_from_the_index(self) -> None:
        front = _render("p1").split("---")[1]
        assert "date:" in front
        assert "last_reviewed:" in front

    def test_superseded_by_is_written_the_way_mdformat_writes_it(self) -> None:
        """The generator and the formatter must not fight over the file.

        ``mdformat`` rewrites ``superseded_by: null`` to
        ``superseded_by:``. Both parse to None, but ``--check``
        compares bytes -- so the generator has to emit the spelling
        the formatter produces, or regenerate/format/gate goes red
        forever. ``docs/archive-index.md`` already ships this way.
        """
        front = _render("p1").split("---")[1]
        assert "superseded_by:\n" in front + "\n"
        assert "superseded_by: null" not in front


class TestTheContent:
    def test_it_says_not_to_edit_by_hand(self) -> None:
        markdown = _render("p1")
        assert "Do not edit by hand" in markdown
        assert "scripts/regenerate_execution_index.py" in markdown

    def test_it_summarises_the_counts(self) -> None:
        markdown = _render("p1", "p2")
        assert "Ranked plans: 2" in markdown
        assert "Bundles:" in markdown

    def test_it_lists_every_plan_in_a_table(self) -> None:
        markdown = _render("p1", "p2")
        assert "| Order | Plan |" in markdown
        assert markdown.count("Plan p1") == 1
        assert markdown.count("Plan p2") == 1

    def test_it_links_a_plan_to_its_own_path(self) -> None:
        markdown = _render("p1")
        assert "(p1.md)" in markdown

    def test_a_spec_is_linked_relative_to_the_index(self) -> None:
        markdown = _render("p1", path="docs/specs/s1.md")
        assert "(../specs/s1.md)" in markdown

    def test_it_names_the_bundle_or_says_there_is_none(self) -> None:
        markdown = _render("p1")
        assert "—" in markdown

    def test_it_shows_the_class_and_the_blocker_count(self) -> None:
        markdown = _render("p1")
        assert "| Class | Blockers |" in markdown

    def test_it_says_so_when_there_are_no_bundles(self) -> None:
        markdown = _render("p1")
        assert "No bundles" in markdown

    def test_it_links_the_documents_it_sits_beside(self) -> None:
        markdown = _render("p1")
        assert "PLAN_INDEX.md" in markdown
        assert "archive-index.md" in markdown
        assert "execution-index-design.md" in markdown


class TestTheTable:
    def test_a_pipe_in_a_cell_is_escaped(self) -> None:
        """One unescaped pipe would break the whole table."""
        markdown = _render("p1", title="A | B")
        assert "A \\| B" in markdown

    def test_every_row_has_the_same_number_of_cells(self) -> None:
        markdown = _render("p1", "p2")
        rows = [
            line
            for line in markdown.splitlines()
            if line.startswith("| ") and "---" not in line
        ]
        assert rows
        widths = {row.count("|") for row in rows}
        assert len(widths) == 1, f"ragged table: {widths}"


class TestTheNeedsColumn:
    """The Needs column carries what a reader has to supply.

    The Surface column says what kind of work a plan is; the Needs
    column says what to arrange to do it. The index deliberately does
    **not** name the pool, the worker or the skill -- that is the
    reader's choice, because the reader is the one who knows what is
    running.
    """

    def test_the_column_exists(self) -> None:
        markdown = _render("p1")
        assert "| Order | Plan | Status | Surface | Needs |" in markdown

    def test_the_detail_column_is_gone(self) -> None:
        """It named a registry entry; the index does not name one."""
        markdown = _render("p1")
        assert "| Surface | Detail |" not in markdown

    def test_it_names_the_capability_the_plan_needs(self) -> None:
        markdown = _render("p1")
        assert "local worker + repo checkout" in markdown

    def test_it_says_something_different_for_a_different_plan(self) -> None:
        """The column is not a constant -- it is derived per plan."""
        markdown = _render("p1", requirements=[])
        assert "analysis or decomposition before implementation" in markdown

    def test_the_document_does_not_name_a_pool_or_a_skill(self) -> None:
        """The index states a requirement; the reader picks the entry."""
        markdown = _render("p1")
        assert "pool type" not in markdown
        assert "mcp tool" not in markdown


class TestTheLegend:
    """A number nobody can interpret is a column nobody reads."""

    def test_the_document_explains_its_columns(self) -> None:
        markdown = _render("p1")
        assert "## How to read this index" in markdown
        for column in ("Order", "Surface", "Needs", "Bundle", "Class", "Blockers"):
            assert f"**{column}**" in markdown

    def test_it_says_the_index_does_not_name_the_entry(self) -> None:
        """A reader has to know who chooses the pool, the worker, the skill."""
        markdown = _render("p1")
        assert "does not name the pool" in markdown

    def test_it_lists_the_five_surfaces(self) -> None:
        """Every surface the rule can produce is documented."""
        markdown = _render("p1")
        for surface in (
            "cross-repo orchestration",
            "single-repo implementation",
            "analysis",
            "umbrella workflow",
            "feature completion",
        ):
            assert surface in markdown

    def test_it_says_why_it_publishes_no_score_and_no_confidence(self) -> None:
        """A reader who remembers the old columns has to be told."""
        markdown = _render("p1")
        assert "No score, no confidence" in markdown
        assert "not a measurement" in markdown

    def test_it_says_the_reason_is_not_an_estimate(self) -> None:
        markdown = _render("p1")
        assert "measured estimate" in markdown

    def test_the_legend_comes_before_the_table(self) -> None:
        """A reader meets the legend before the numbers."""
        markdown = _render("p1")
        assert markdown.index("## How to read this index") < markdown.index(
            "## Ranked plans"
        )


class TestThePublishedColumns:
    """The document publishes no number that is not a measurement.

    Score and Confidence are functions of rules. A table of them reads
    as a ranking of importance whatever the legend says, so the rendered
    document does not publish them -- while the served envelope keeps
    both, because dropping a field from an envelope breaks every
    consumer that reads it.
    """

    # req: REQ-REVECON-005 — The execution index publishes no number that is not a measurement
    def test_the_ranked_table_has_no_score_or_confidence_column(self) -> None:
        markdown = _render("p1", "p2")
        header = next(
            line
            for line in markdown.splitlines()
            if line.startswith("| Order | Plan |")
        )
        cells = {cell.strip() for cell in header.strip().strip("|").split("|")}
        assert "Score" not in cells
        assert "Confidence" not in cells

    def test_the_bundles_table_has_no_confidence_column(self) -> None:
        """The bundle confidence is a constant per signal, not a measurement."""
        dependent = _record("p1", related_plans=["docs/plans/p2.md"])
        other = _record("p2")
        facts = [facts_from_record(dependent), facts_from_record(other)]
        corpus = corpus_from_records(
            cast(
                "Mapping[str, Sequence[PlanRecordDict]]",
                {"mahavishnu": [dependent, other]},
            )
        )
        markdown = render_markdown(build_index(facts, corpus=corpus))
        header = next(
            line for line in markdown.splitlines() if line.startswith("| Bundle |")
        )
        cells = {cell.strip() for cell in header.strip().strip("|").split("|")}
        assert "Confidence" not in cells

    def test_no_row_carries_a_three_decimal_number(self) -> None:
        """No row carries a three-decimal number: neither score nor confidence.

        The rule is the *shape* of the number, not the two values this
        corpus happens to produce. A check for ``0.875`` and ``1.000``
        alone would let a regression that published ``0.924`` through.
        """
        markdown = _render("p1")
        rows = [
            line
            for line in markdown.splitlines()
            if line.startswith("| ") and "---" not in line
        ]
        for row in rows:
            assert re.search(r"\d\.\d{3}", row) is None, row

    def test_the_class_cell_names_a_band(self) -> None:
        markdown = _render("p1")
        row = next(line for line in markdown.splitlines() if line.startswith("| 1 |"))
        cells = [cell.strip() for cell in row.strip().strip("|").split("|")]
        assert cells[6] in {"critical", "high", "medium", "low"}

    def test_an_unblocked_plan_publishes_zero_blockers(self) -> None:
        markdown = _render("p1")
        row = next(line for line in markdown.splitlines() if line.startswith("| 1 |"))
        cells = [cell.strip() for cell in row.strip().strip("|").split("|")]
        assert cells[7] == "0"

    def test_a_blocked_plan_publishes_the_count_of_pending_blockers(self) -> None:
        """The one number in the table is a fact about the corpus."""
        dependent = _record("dependent", blocks_on=["docs/plans/blocker.md"])
        blocker = _record("blocker")
        facts = [
            facts_from_record(dependent),
            facts_from_record(blocker),
        ]
        corpus = corpus_from_records(
            cast(
                "Mapping[str, Sequence[PlanRecordDict]]",
                {"mahavishnu": [dependent, blocker]},
            )
        )
        markdown = render_markdown(build_index(facts, corpus=corpus))
        rows = [
            [cell.strip() for cell in line.strip().strip("|").split("|")]
            for line in markdown.splitlines()
            if line.startswith("| ") and "---" not in line
        ]
        # The blocker's own Signals cell names the dependent by link, so
        # the row has to be selected on its Plan cell, not on a substring
        # of the whole line.
        row = next(cells for cells in rows if "(dependent.md)" in cells[1])
        assert row[7] == "1"

    def test_the_signal_is_readable_rather_than_a_token(self) -> None:
        markdown = _render("p1")
        assert "surface_unconfident" not in markdown


class TestTheDocumentSurvivesTheFormatter:
    """``mdformat`` is a second writer to the tracked document.

    The generator's ``--check`` compares bytes, so if the formatter
    rewrites what the generator wrote, the gate is red for ever -- and
    the loop is invisible, because both writers look correct on their
    own. The audit caught one instance of it: the frontmatter spelled
    ``superseded_by: null`` and the formatter rewrote it to
    ``superseded_by:``. The whole document has to be stable, not just
    the frontmatter.
    """

    def test_the_rendered_document_is_unchanged_by_mdformat(
        self, tmp_path: Path
    ) -> None:
        pytest.importorskip("mdformat")
        document = _render("p1", "p2")
        formatted = tmp_path / "formatted.md"
        formatted.write_text(document, encoding="utf-8")
        subprocess.run(
            [
                sys.executable,
                "-m",
                "mdformat",
                "--no-codeformatters",
                "--number",
                str(formatted),
            ],
            check=True,
            capture_output=True,
        )
        assert formatted.read_text(encoding="utf-8") == document


class TestTheScopeDisclosure:
    """The reader has to know the corpus is a filtered subset.

    "Ranked plans: 33" on its own does not say whether the document
    lists all the open work or only the part of it that passed a
    filter. The counts come from the scope layer's own derived
    numbers -- a count written by hand is a count that rots.
    """

    def _summary(self) -> ScopeSummary:
        return ScopeSummary(
            total=10,
            included=3,
            excluded=6,
            needs_evidence=1,
            by_reason=((ScopeReason.CLOSED_STATUS, 6),),
        )

    def test_the_summary_carries_the_corpus_disclosure(self) -> None:
        facts = [facts_from_record(_record("p1"))]
        markdown = render_markdown(
            build_index(facts),
            scope_summary=self._summary(),
        )
        assert "Corpus documents: 10" in markdown
        assert "Excluded from the ranking: 6" in markdown
        assert "Needs evidence: 1" in markdown

    def test_the_disclosure_names_the_scope_it_ran_with(self) -> None:
        facts = [facts_from_record(_record("p1"))]
        markdown = render_markdown(
            build_index(facts),
            scope_summary=self._summary(),
        )
        assert "Scope: docs/plans/" in markdown

    def test_the_disclosure_comes_before_the_counts(self) -> None:
        """A reader who does not know the filter cannot read the counts."""
        facts = [facts_from_record(_record("p1"))]
        markdown = render_markdown(
            build_index(facts),
            scope_summary=self._summary(),
        )
        assert markdown.index("Corpus documents:") < markdown.index("Ranked plans:")

    def test_the_counts_are_still_there_without_a_summary(self) -> None:
        """The disclosure is optional; the counts never are."""
        facts = [
            facts_from_record(
                _record(
                    "p1",
                ),
            )
        ]
        markdown = render_markdown(build_index(facts))
        assert "Ranked plans: 1" in markdown
        assert "Corpus documents:" not in markdown
