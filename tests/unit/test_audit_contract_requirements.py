"""Tests for scripts.audit_contract_requirements.

The audit finds Integration Contract blocks that do not name the
requirements they deliver, and splits them into two families:

*linkage* — the block carries no canonical ``- **Fulfils**: REQ-...``
line. Three kinds: ``unlinked`` (the plan declares requirements and the
block cites none), ``exempt`` (the plan declares none), and
``label-drift`` (the block names requirement ids, but not on a
canonical line).

*structure* — the block is malformed: ``missing-field``.

Each test builds a throwaway plans directory rather than reading the
repository's own, so the assertions are about the rules and not about
whatever the live plans happen to contain today.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from scripts.audit_contract_requirements import (
    _find_findings,
    _key,
    load_baseline,
    main,
    render_json,
)

if TYPE_CHECKING:
    from pathlib import Path

CONTRACT_BLOCK = """\
### Phase 1: The first phase

#### Integration Contract

- **Triggered from**: the CLI command.
- **Returns to / updates**: the state store.
- **Demonstrable by**: `pytest tests/unit/test_x.py`.
- **Rollback signal**: the error log line.
- **Observability added**: the `x_total` metric.
{fulfils}
"""

BOLD_CONTRACT_BLOCK = """\
### Phase 1: The first phase

**Integration Contract**

- **Triggered from**: the CLI command.
- **Returns to / updates**: the state store.
- **Demonstrable by**: `pytest tests/unit/test_x.py`.
- **Rollback signal**: the error log line.
- **Observability added**: the `x_total` metric.
{fulfils}
"""

PLAN_WITH_REQUIREMENTS = """\
---
status: active
role: implementation
kind: plan
date: 2026-11-29
last_reviewed: 2026-11-29
superseded_by:
topic: example
title: "Example"
requirements:
  - id: REQ-EXAMPLE-001
    title: "The example thing happens"
---

# Example

"""


def _write_plan(plans_root: Path, name: str, body: str) -> None:
    """Write a plan file into the throwaway plans directory."""
    path = plans_root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


def _plan(
    *,
    status: str = "active",
    declares_requirements: bool = True,
    fulfils: str = "",
    block: str = CONTRACT_BLOCK,
) -> str:
    """Build a plan body with one contract block.

    ``declares_requirements=False`` strips the frontmatter's
    ``requirements:`` block, which is what makes a contract block
    *exempt* rather than *unlinked*.
    """
    head = PLAN_WITH_REQUIREMENTS.replace("status: active", f"status: {status}")
    if not declares_requirements:
        head = head.split("requirements:")[0] + "\n"
    return head + block.format(fulfils=fulfils)


class TestFindings:
    def test_a_linked_block_is_not_a_finding(self, tmp_path: Path) -> None:
        _write_plan(
            tmp_path,
            "linked.md",
            _plan(fulfils="- **Fulfils**: `REQ-EXAMPLE-001`.\n"),
        )
        assert _find_findings(tmp_path) == []

    def test_an_unlinked_block_in_a_declaring_plan_is_unlinked(
        self, tmp_path: Path
    ) -> None:
        _write_plan(tmp_path, "unlinked.md", _plan())
        findings = _find_findings(tmp_path)
        assert len(findings) == 1
        assert findings[0]["kind"] == "unlinked"
        assert findings[0]["document"] == "unlinked.md"

    def test_an_unlinked_block_in_a_plan_with_no_requirements_is_exempt(
        self, tmp_path: Path
    ) -> None:
        _write_plan(
            tmp_path,
            "exempt.md",
            _plan(declares_requirements=False),
        )
        findings = _find_findings(tmp_path)
        assert len(findings) == 1
        assert findings[0]["kind"] == "exempt"

    def test_a_completed_plan_is_not_scanned(self, tmp_path: Path) -> None:
        _write_plan(tmp_path, "done.md", _plan(status="complete"))
        assert _find_findings(tmp_path) == []

    def test_the_finding_names_the_phase(self, tmp_path: Path) -> None:
        _write_plan(tmp_path, "unlinked.md", _plan())
        findings = _find_findings(tmp_path)
        assert findings[0]["phase"].startswith("Phase 1")

    def test_two_blocks_in_one_plan_get_distinct_keys(self, tmp_path: Path) -> None:
        body = (
            _plan()
            + "\n### Phase 2: The second phase\n\n"
            + CONTRACT_BLOCK.format(fulfils="")
        )
        _write_plan(tmp_path, "two.md", body)
        findings = _find_findings(tmp_path)
        assert len(findings) == 2
        assert _key(findings[0]) != _key(findings[1])


class TestBoldFormBlocks:
    """The bold label form is a contract block too."""

    def test_a_bold_form_block_is_matched(self, tmp_path: Path) -> None:
        _write_plan(
            tmp_path,
            "bold.md",
            _plan(block=BOLD_CONTRACT_BLOCK),
        )
        findings = _find_findings(tmp_path)
        assert len(findings) == 1
        assert findings[0]["kind"] == "unlinked"
        assert findings[0]["document"] == "bold.md"

    def test_a_bold_form_block_with_a_phase_qualifier_is_matched(
        self, tmp_path: Path
    ) -> None:
        block = BOLD_CONTRACT_BLOCK.replace(
            "**Integration Contract**",
            "**Integration Contract — Phase 1:**",
        )
        _write_plan(tmp_path, "bold.md", _plan(block=block))
        assert len(_find_findings(tmp_path)) == 1

    def test_a_bold_form_block_with_a_parenthetical_is_matched(
        self, tmp_path: Path
    ) -> None:
        block = BOLD_CONTRACT_BLOCK.replace(
            "**Integration Contract**",
            "**Integration Contract (proposed)**",
        )
        _write_plan(tmp_path, "bold.md", _plan(block=block))
        assert len(_find_findings(tmp_path)) == 1

    def test_a_bold_form_block_that_is_linked_is_not_a_finding(
        self, tmp_path: Path
    ) -> None:
        _write_plan(
            tmp_path,
            "bold.md",
            _plan(
                block=BOLD_CONTRACT_BLOCK,
                fulfils="- **Fulfils**: `REQ-EXAMPLE-001`.\n",
            ),
        )
        assert _find_findings(tmp_path) == []

    def test_a_bold_mention_in_prose_is_not_a_block(self, tmp_path: Path) -> None:
        """``**Integration Contract discipline:** ...`` is a sentence."""
        body = PLAN_WITH_REQUIREMENTS + (
            "\n## Notes\n\n"
            "**Integration Contract discipline:** Every phase has all five "
            "required fields (Triggered from / Returns to / Demonstrable by / "
            "Rollback signal / Observability added) per the wire-up contract.\n"
        )
        _write_plan(tmp_path, "prose.md", body)
        assert _find_findings(tmp_path) == []


class TestMissingFields:
    """A malformed block is reported, not skipped."""

    def test_a_block_missing_a_field_is_reported(self, tmp_path: Path) -> None:
        body = _plan().replace(
            "- **Rollback signal**: the error log line.\n",
            "",
        )
        _write_plan(tmp_path, "partial.md", body)
        findings = _find_findings(tmp_path)
        structure = [f for f in findings if f["kind"] == "missing-field"]
        assert len(structure) == 1
        assert structure[0]["missing"] == ["Rollback signal"]

    def test_a_block_missing_a_field_and_unlinked_yields_both_findings(
        self, tmp_path: Path
    ) -> None:
        body = _plan().replace(
            "- **Rollback signal**: the error log line.\n",
            "",
        )
        _write_plan(tmp_path, "partial.md", body)
        kinds = {f["kind"] for f in _find_findings(tmp_path)}
        assert kinds == {"missing-field", "unlinked"}

    def test_a_linked_block_missing_a_field_is_only_a_structure_finding(
        self, tmp_path: Path
    ) -> None:
        body = _plan(fulfils="- **Fulfils**: `REQ-EXAMPLE-001`.\n").replace(
            "- **Rollback signal**: the error log line.\n",
            "",
        )
        _write_plan(tmp_path, "partial.md", body)
        findings = _find_findings(tmp_path)
        assert len(findings) == 1
        assert findings[0]["kind"] == "missing-field"

    def test_a_table_form_block_carries_all_five_fields(self, tmp_path: Path) -> None:
        """A block may express the fields as columns, not bullets."""
        table = """\
### Phase 1: The first phase

#### Integration Contract

| Deliverable | Triggered from | Returns to / updates | Demonstrable by | Rollback signal | Observability added |
|---|---|---|---|---|---|
| A1 thing | the CLI | the store | the test | the log line | the metric |
"""
        _write_plan(tmp_path, "table.md", _plan(block=table))
        findings = _find_findings(tmp_path)
        assert [f["kind"] for f in findings] == ["unlinked"]


class TestLinkageForm:
    """Only the template's linkage line counts as linked."""

    def test_a_stray_req_mention_is_not_linked(self, tmp_path: Path) -> None:
        body = _plan().replace(
            "- **Observability added**: the `x_total` metric.\n",
            "- **Observability added**: the `x_total` metric, tagged "
            "REQ-EXAMPLE-001.\n",
        )
        _write_plan(tmp_path, "stray.md", body)
        findings = _find_findings(tmp_path)
        assert len(findings) == 1
        assert findings[0]["kind"] == "label-drift"
        assert findings[0]["detail"] == (
            "requirement id mentioned outside a linkage line"
        )

    def test_an_alt_req_label_is_reported_as_drift(self, tmp_path: Path) -> None:
        body = _plan().replace(
            "- **Observability added**: the `x_total` metric.\n",
            "- **Observability added**: the `x_total` metric.\n"
            "\n**REQ:** REQ-EXAMPLE-001\n",
        )
        _write_plan(tmp_path, "alt.md", body)
        findings = _find_findings(tmp_path)
        assert len(findings) == 1
        assert findings[0]["kind"] == "label-drift"
        assert findings[0]["detail"] == ("alternative linkage label `**REQ:**`")

    def test_a_misspelled_fulfils_label_is_drift(self, tmp_path: Path) -> None:
        body = _plan().replace(
            "- **Observability added**: the `x_total` metric.\n",
            "- **Observability added**: the `x_total` metric.\n"
            "\n- **Fulfills:** REQ-EXAMPLE-001.\n",
        )
        _write_plan(tmp_path, "typo.md", body)
        findings = _find_findings(tmp_path)
        assert len(findings) == 1
        assert findings[0]["kind"] == "label-drift"
        assert findings[0]["detail"] == ("alternative linkage label `**Fulfills:**`")

    def test_a_wrapped_linkage_line_is_linked(self, tmp_path: Path) -> None:
        body = _plan(
            fulfils="- **Fulfils**: `REQ-EXAMPLE-001`,\n  `REQ-EXAMPLE-002`.\n"
        )
        _write_plan(tmp_path, "wrapped.md", body)
        assert _find_findings(tmp_path) == []

    def test_an_na_linkage_line_answers_the_exempt_bucket(self, tmp_path: Path) -> None:
        body = _plan(
            declares_requirements=False,
            fulfils="- **Fulfils**: n/a — this phase is documentation only.\n",
        )
        _write_plan(tmp_path, "na.md", body)
        assert _find_findings(tmp_path) == []


class TestBaseline:
    def test_a_baseline_suppresses_a_known_finding(self, tmp_path: Path) -> None:
        _write_plan(tmp_path, "unlinked.md", _plan())
        baseline = tmp_path / "baseline.json"
        baseline.write_text(render_json(_find_findings(tmp_path)), encoding="utf-8")
        assert load_baseline(baseline)
        assert main(["--plans-root", str(tmp_path), "--baseline", str(baseline)]) == 0

    def test_a_new_finding_is_not_suppressed(self, tmp_path: Path) -> None:
        _write_plan(tmp_path, "unlinked.md", _plan())
        baseline = tmp_path / "baseline.json"
        baseline.write_text(render_json([]), encoding="utf-8")
        assert main(["--plans-root", str(tmp_path), "--baseline", str(baseline)]) == 1

    def test_render_json_matches_the_repo_json_formatter(self, tmp_path: Path) -> None:
        """The baseline writer's bytes must equal the formatter's bytes.

        The repo's JSON hook writes with ``indent=2, ensure_ascii=False,
        sort_keys=True``. A baseline written any other way is rewritten by
        the next hook run, so every regeneration carries the escaping as
        whole-file noise and the entries that actually changed are buried
        under it.

        The phase name below carries an em dash deliberately. ``ensure_ascii``
        is the one option whose disagreement with the formatter shows up
        only when the text is not pure ASCII, and the second assertion
        keeps the test from passing vacuously if it ever stops.
        """
        block = CONTRACT_BLOCK.replace(
            "### Phase 1: The first phase",
            "### Phase 0 — Pre-flight",
        )
        _write_plan(tmp_path, "unlinked.md", _plan(block=block))
        written = render_json(_find_findings(tmp_path))
        assert "—" in written
        expected = (
            json.dumps(
                json.loads(written),
                indent=2,
                ensure_ascii=False,
                sort_keys=True,
            )
            + "\n"
        )
        assert written == expected

    def test_a_missing_baseline_file_suppresses_nothing(self, tmp_path: Path) -> None:
        _write_plan(tmp_path, "unlinked.md", _plan())
        assert (
            main(
                [
                    "--plans-root",
                    str(tmp_path),
                    "--baseline",
                    str(tmp_path / "absent.json"),
                ]
            )
            == 1
        )

    def test_the_baseline_key_carries_the_kind(self, tmp_path: Path) -> None:
        """Repairing a block's structure must not retire its linkage debt."""
        body = _plan().replace(
            "- **Rollback signal**: the error log line.\n",
            "",
        )
        _write_plan(tmp_path, "partial.md", body)
        findings = _find_findings(tmp_path)
        by_kind = {str(f["kind"]): _key(f) for f in findings}
        assert by_kind["missing-field"] != by_kind["unlinked"]

    def test_a_baseline_does_not_suppress_a_different_kind(
        self, tmp_path: Path
    ) -> None:
        body = _plan().replace(
            "- **Rollback signal**: the error log line.\n",
            "",
        )
        _write_plan(tmp_path, "partial.md", body)
        findings = _find_findings(tmp_path)
        only_unlinked = [f for f in findings if f["kind"] == "unlinked"]
        baseline = tmp_path / "baseline.json"
        baseline.write_text(render_json(only_unlinked), encoding="utf-8")
        assert main(["--plans-root", str(tmp_path), "--baseline", str(baseline)]) == 1


class TestWriteBaseline:
    def test_the_baseline_is_written_and_readable(self, tmp_path: Path) -> None:
        _write_plan(tmp_path, "unlinked.md", _plan())
        baseline = tmp_path / "written.json"
        assert (
            main(["--plans-root", str(tmp_path), "--write-baseline", str(baseline)])
            == 0
        )
        assert baseline.is_file()
        assert len(load_baseline(baseline)) == 1
