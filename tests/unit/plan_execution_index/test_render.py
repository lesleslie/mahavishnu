"""Tests for the index renderer."""

from __future__ import annotations

from typing import Any

from mahavishnu.plan_execution_index.facts import facts_from_record
from mahavishnu.plan_execution_index.index import build_index
from mahavishnu.plan_execution_index.render import render_markdown
from mahavishnu.plan_execution_index.surfaces import SurfaceCatalog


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


_CATALOG = SurfaceCatalog(
    pools=("local",),
    engines=("prefect",),
    skills=("jot-read",),
    agents=(),
    tools=("mahavishnu_plan_list",),
)


def _render(*plan_ids: str, **overrides: Any) -> str:
    facts = [
        facts_from_record(_record(plan_id, **overrides), "") for plan_id in plan_ids
    ]
    return render_markdown(build_index(facts, catalog=_CATALOG))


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

    def test_render_shows_the_surface_and_the_reason(self) -> None:
        markdown = _render("p1")
        assert "pool" in markdown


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

    def test_it_shows_the_confidence_with_its_basis(self) -> None:
        markdown = _render("p1")
        assert "rule" in markdown

    def test_it_says_so_when_there_are_no_bundles(self) -> None:
        markdown = _render("p1")
        assert "No bundles" in markdown

    def test_it_links_the_documents_it_sits_beside(self) -> None:
        markdown = _render("p1")
        assert "PLAN_INDEX.md" in markdown
        assert "archive-index.md" in markdown
        assert "implementation-workflow-index-design.md" in markdown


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
