"""Frontmatter parsing — the facts the index carries.

The parser used to be a hand-rolled YAML subset: scalars and block lists
of scalars only. A ``requirements:`` block (a list of mappings) and a flow
sequence (``blocks_on: []``) both parsed into strings, and a requirement's
``title:`` overwrote the document's own ``title:``. These tests pin the
shapes the corpus actually uses, and the facts the index carries from them.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys

from mahavishnu.plan_index.cron_core import (
    _parse_frontmatter,
    _related_plans_from_frontmatter,
    _requirements_from_frontmatter,
    discover_records,
)


class TestBlockListOfMappings:
    def test_requirements_parse_into_mappings(self) -> None:
        fm = _parse_frontmatter(
            "---\n"
            "status: active\n"
            "requirements:\n"
            "  - id: REQ-X-001\n"
            '    title: "Does a thing"\n'
            "    implementation_repo: akosha\n"
            "---\n"
        )
        assert fm["requirements"] == [
            {
                "id": "REQ-X-001",
                "title": "Does a thing",
                "implementation_repo": "akosha",
            }
        ]

    def test_a_requirement_title_does_not_clobber_the_document_title(self) -> None:
        fm = _parse_frontmatter(
            "---\n"
            'title: "The document title"\n'
            "requirements:\n"
            "  - id: REQ-X-001\n"
            '    title: "A requirement title"\n'
            "---\n"
        )
        assert fm["title"] == "The document title"
        assert fm["requirements"][0]["title"] == "A requirement title"

    def test_comments_inside_a_block_are_ignored(self) -> None:
        fm = _parse_frontmatter(
            "---\n"
            "requirements:\n"
            "  # a note about the block\n"
            "  - id: REQ-X-001\n"
            '    title: "Does a thing"\n'
            "---\n"
        )
        assert fm["requirements"] == [{"id": "REQ-X-001", "title": "Does a thing"}]


class TestFlowSequences:
    def test_empty_flow_sequence_is_an_empty_list(self) -> None:
        assert _parse_frontmatter("---\nblocks_on: []\n---\n")["blocks_on"] == []

    def test_flow_sequence_of_paths_is_a_list_of_strings(self) -> None:
        fm = _parse_frontmatter(
            '---\nblocks_on: ["docs/plans/a.md", "docs/plans/b.md"]\n---\n'
        )
        assert fm["blocks_on"] == ["docs/plans/a.md", "docs/plans/b.md"]


class TestScalars:
    def test_bare_quoted_and_null_scalars(self) -> None:
        fm = _parse_frontmatter(
            '---\nstatus: active\ntitle: "A title"\nsuperseded_by: null\n---\n'
        )
        assert fm["status"] == "active"
        assert fm["title"] == "A title"
        assert fm["superseded_by"] is None

    def test_no_frontmatter_is_an_empty_dict(self) -> None:
        assert _parse_frontmatter("# Just a heading\n") == {}


class TestMalformedYaml:
    def test_malformed_yaml_falls_back_and_keeps_the_scalars(self) -> None:
        """A document with a syntax error degrades, it does not vanish."""
        fm = _parse_frontmatter(
            "---\nstatus: active\ntitle: An unquoted colon: here\n---\n"
        )
        assert fm["status"] == "active"
        assert fm["title"] == "An unquoted colon: here"


class TestRequirementsFromFrontmatter:
    def test_a_declared_requirement_is_carried(self) -> None:
        fm = _parse_frontmatter(
            "---\n"
            "requirements:\n"
            "  - id: REQ-X-001\n"
            '    title: "Does a thing"\n'
            "    implementation_repo: akosha\n"
            "---\n"
        )
        assert _requirements_from_frontmatter(fm) == [
            {
                "id": "REQ-X-001",
                "title": "Does a thing",
                "implementation_repo": "akosha",
            }
        ]

    def test_an_entry_without_an_id_is_dropped(self) -> None:
        """A requirement without an id cannot be traced, so it is not carried."""
        fm = _parse_frontmatter(
            "---\n"
            "requirements:\n"
            '  - title: "No id here"\n'
            "  - id: REQ-X-002\n"
            '    title: "Has an id"\n'
            "---\n"
        )
        assert _requirements_from_frontmatter(fm) == [
            {"id": "REQ-X-002", "title": "Has an id"}
        ]

    def test_an_empty_id_is_dropped(self) -> None:
        fm = _parse_frontmatter(
            '---\nrequirements:\n  - id: "   "\n    title: "Blank id"\n---\n'
        )
        assert _requirements_from_frontmatter(fm) == []

    def test_empty_optional_values_are_not_carried(self) -> None:
        """A placeholder is not a verified fact."""
        fm = _parse_frontmatter(
            "---\n"
            "requirements:\n"
            "  - id: REQ-X-001\n"
            '    title: "   "\n'
            "    implementation_repo: ''\n"
            "---\n"
        )
        assert _requirements_from_frontmatter(fm) == [{"id": "REQ-X-001"}]

    def test_a_non_list_requirements_value_yields_an_empty_list(self) -> None:
        fm = _parse_frontmatter("---\nrequirements: not-a-list\n---\n")
        assert _requirements_from_frontmatter(fm) == []

    def test_a_missing_requirements_key_yields_an_empty_list(self) -> None:
        assert _requirements_from_frontmatter({}) == []


class TestRelatedPlansFromFrontmatter:
    def test_declared_related_plans_are_carried(self) -> None:
        fm = _parse_frontmatter(
            "---\nrelated_plans:\n  - docs/plans/a.md\n  - docs/plans/b.md\n---\n"
        )
        assert _related_plans_from_frontmatter(fm) == [
            "docs/plans/a.md",
            "docs/plans/b.md",
        ]

    def test_blank_entries_are_dropped_and_values_are_stripped(self) -> None:
        fm = _parse_frontmatter(
            "---\nrelated_plans:\n  - '  docs/plans/a.md  '\n  - '   '\n---\n"
        )
        assert _related_plans_from_frontmatter(fm) == ["docs/plans/a.md"]

    def test_a_non_list_related_plans_value_yields_an_empty_list(self) -> None:
        fm = _parse_frontmatter("---\nrelated_plans: docs/plans/a.md\n---\n")
        assert _related_plans_from_frontmatter(fm) == []

    def test_a_missing_related_plans_key_yields_an_empty_list(self) -> None:
        assert _related_plans_from_frontmatter({}) == []


class TestDiscoveredRecordCarriesTheFacts:
    """The corpus feed carries the declared facts into the record."""

    def _write_plan(self, repo_root: Path, body: str) -> None:
        plan_dir = repo_root / "docs" / "plans"
        plan_dir.mkdir(parents=True, exist_ok=True)
        (plan_dir / "x.md").write_text(body, encoding="utf-8")

    def test_the_record_carries_requirements_related_plans_and_kind(
        self, tmp_path: Path
    ) -> None:
        self._write_plan(
            tmp_path,
            "---\n"
            "status: active\n"
            "role: implementation\n"
            "kind: plan\n"
            "date: 2026-11-23\n"
            "last_reviewed: 2026-11-23\n"
            "topic: t\n"
            "repo: https://github.com/lesleslie/example\n"
            'title: "X"\n'
            "related_plans:\n"
            "  - docs/plans/y.md\n"
            "requirements:\n"
            "  - id: REQ-X-001\n"
            '    title: "Does a thing"\n'
            "---\n"
            "\n"
            "# X\n",
        )
        records = discover_records(tmp_path)
        assert len(records) == 1
        record = records[0]
        assert record.kind == "plan"
        assert record.related_plans == ["docs/plans/y.md"]
        assert record.requirements == [{"id": "REQ-X-001", "title": "Does a thing"}]

    def test_kind_defaults_to_plan_when_the_frontmatter_is_silent(
        self, tmp_path: Path
    ) -> None:
        self._write_plan(
            tmp_path,
            "---\n"
            "status: active\n"
            "role: implementation\n"
            "date: 2026-11-23\n"
            "last_reviewed: 2026-11-23\n"
            "topic: t\n"
            "repo: https://github.com/lesleslie/example\n"
            'title: "X"\n'
            "---\n"
            "\n"
            "# X\n",
        )
        records = discover_records(tmp_path)
        assert len(records) == 1
        assert records[0].kind == "plan"
        assert records[0].requirements == []
        assert records[0].related_plans == []


class TestTitleDerivation:
    """A plan with no ``title:`` frontmatter key is still a plan.

    The schema's required keys are ``status``, ``role``, ``date``,
    ``last_reviewed`` and ``topic`` -- ``title`` is not one of them. The
    corpus feed used to skip any document without one, which made the
    fleet's two largest open plans invisible to every reader of the store:
    they declare a valid ``status`` and no ``title``, and nothing noticed
    until the execution index's own corpus test walked the tree and found
    them missing.
    """

    def _write_plan(self, repo_root: Path, body: str, name: str = "x.md") -> None:
        plan_dir = repo_root / "docs" / "plans"
        plan_dir.mkdir(parents=True, exist_ok=True)
        (plan_dir / name).write_text(body, encoding="utf-8")

    def _frontmatter(self) -> str:
        return (
            "---\n"
            "status: active\n"
            "role: implementation\n"
            "kind: plan\n"
            "date: 2026-11-23\n"
            "last_reviewed: 2026-11-23\n"
            "topic: t\n"
            "repo: https://github.com/lesleslie/example\n"
            "---\n"
            "\n"
        )

    def test_a_plan_with_no_title_is_still_discovered(self, tmp_path: Path) -> None:
        self._write_plan(tmp_path, self._frontmatter() + "# The Real Title\n")
        records = discover_records(tmp_path)
        assert len(records) == 1
        assert records[0].title == "The Real Title"

    def test_a_plan_with_no_title_and_no_h1_falls_back_to_the_filename(
        self, tmp_path: Path
    ) -> None:
        self._write_plan(
            tmp_path, self._frontmatter() + "body\n", name="fleet-standardisation.md"
        )
        records = discover_records(tmp_path)
        assert len(records) == 1
        assert records[0].title == "fleet standardisation"

    def test_an_explicit_title_still_wins(self, tmp_path: Path) -> None:
        self._write_plan(
            tmp_path,
            "---\n"
            "status: active\n"
            "role: implementation\n"
            "kind: plan\n"
            "date: 2026-11-23\n"
            "last_reviewed: 2026-11-23\n"
            "topic: t\n"
            "repo: https://github.com/lesleslie/example\n"
            'title: "The Declared Title"\n'
            "---\n"
            "\n"
            "# The Heading\n",
        )
        records = discover_records(tmp_path)
        assert len(records) == 1
        assert records[0].title == "The Declared Title"

    def test_the_derived_title_matches_the_tracked_plan_index(
        self, tmp_path: Path
    ) -> None:
        """The live store and the tracked index must not disagree.

        ``docs/plans/PLAN_INDEX.md`` is rendered from the same corpus by
        ``scripts/regenerate_plan_index.py``, which derives a missing title
        from the document's H1. If the two derivations drift, the same
        document gets two names depending on who reads it -- the
        dual-track divergence the YAML parser fix closed for the other
        fields.
        """
        script = (
            Path(__file__).resolve().parents[3] / "scripts" / "regenerate_plan_index.py"
        )
        spec = importlib.util.spec_from_file_location("regenerate_plan_index", script)
        assert spec is not None
        assert spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        # The script's dataclasses resolve their own module through
        # ``sys.modules``, so it has to be registered before it executes.
        sys.modules["regenerate_plan_index"] = module
        spec.loader.exec_module(module)

        body = self._frontmatter() + "# The Real Title\n"
        self._write_plan(tmp_path, body)

        records = discover_records(tmp_path)
        assert len(records) == 1
        assert records[0].title == module._title_from_text(body, fallback="x")


class TestAuthorizationFrontmatter:
    """Readiness declarations are carried from the plan's own frontmatter."""

    def _write_plan(self, repo_root: Path, extra: str) -> None:
        plan_dir = repo_root / "docs" / "plans"
        plan_dir.mkdir(parents=True, exist_ok=True)
        (plan_dir / "x.md").write_text(
            "---\n"
            "status: active\n"
            "role: implementation\n"
            "date: 2026-12-18\n"
            "last_reviewed: 2026-12-18\n"
            "topic: t\n"
            "repo: https://github.com/lesleslie/example\n" + extra + "---\n\n# X\n",
            encoding="utf-8",
        )

    def test_hold_and_declared_authorization_are_carried(self, tmp_path: Path) -> None:
        self._write_plan(
            tmp_path,
            "execution_hold: true\nauthorization: operator_required\n",
        )
        record = discover_records(tmp_path)[0]
        assert record.execution_hold is True
        assert record.authorization == "operator_required"

    def test_absent_declarations_default_to_no_hold_and_blank(
        self, tmp_path: Path
    ) -> None:
        self._write_plan(tmp_path, "")
        record = discover_records(tmp_path)[0]
        assert record.execution_hold is False
        assert record.authorization == ""
