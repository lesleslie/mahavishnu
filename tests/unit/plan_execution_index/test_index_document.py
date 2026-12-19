"""The tracked index must be structurally complete against the corpus.

A generated document can be perfectly well-formed and still be wrong:
a plan can go missing from the table, a row can lose its surface, a
bundle can claim a reason whose provenance is advisory. The generator
writes what it was given, so nothing in the generator would notice any
of that. This file re-derives the corpus from the live tree and checks
the tracked document against it.

The document is tracked, not merely present: a file that only exists on
one machine's working tree is not a document anybody else reads.
"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path, PurePosixPath
import subprocess

from mahavishnu.plan_execution_index.scope import ScopeDecision, is_in_scope
from mahavishnu.plan_index.cron_core import discover_records

REPO_ROOT = Path(__file__).resolve().parents[3]
DOCUMENT = REPO_ROOT / "docs" / "plans" / "EXECUTION_INDEX.md"

#: The directory the tracked document lives in. Its links are relative
#: to it.
_DOCUMENT_DIR = "docs/plans"


def _in_scope_plans() -> list[dict[str, object]]:
    """The corpus's open work, re-derived from the live tree."""
    plans: list[dict[str, object]] = []
    for record in discover_records(REPO_ROOT):
        payload = asdict(record)
        if is_in_scope(payload) is ScopeDecision.INCLUDE:
            plans.append(payload)
    return plans


def _relative_link(path: str) -> str:
    """The link the renderer writes for a document."""
    base = PurePosixPath(_DOCUMENT_DIR)
    target = PurePosixPath(path)
    parts: list[str] = []
    for part in base.parts:
        if not target.parts or target.parts[0] != part:
            break
        parts.append(part)
        target = PurePosixPath(*target.parts[1:])
    prefix = "../" * (len(base.parts) - len(parts))
    return prefix + str(target)


def _plan_rows(document: str) -> list[list[str]]:
    """The rows of the ranked-plans table, split into cells."""
    rows: list[list[str]] = []
    in_table = False
    for line in document.splitlines():
        if line.startswith("## Ranked plans"):
            in_table = True
            continue
        if in_table and line.startswith("## "):
            break
        if not in_table or not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if not cells or cells[0] in {"Order", "---"}:
            continue
        if set(cells[0]) <= {"-"}:
            continue
        rows.append(cells)
    return rows


def _bundle_rows(document: str) -> list[list[str]]:
    """The rows of the bundles table, split into cells."""
    rows: list[list[str]] = []
    in_table = False
    for line in document.splitlines():
        if line.startswith("## Bundles"):
            in_table = True
            continue
        if in_table and line.startswith("## "):
            break
        if not in_table or not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if not cells or cells[0] in {"Bundle", "---"}:
            continue
        if set(cells[0]) <= {"-"}:
            continue
        rows.append(cells)
    return rows


class TestTheDocumentIsTracked:
    def test_git_knows_about_the_document(self) -> None:
        """Tracked, not merely present on this machine."""
        result = subprocess.run(
            ["git", "ls-files", "--error-unmatch", "docs/plans/EXECUTION_INDEX.md"],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            check=False,
        )
        assert result.returncode == 0, (
            "docs/plans/EXECUTION_INDEX.md is not tracked by git:\n"
            f"{result.stdout}{result.stderr}"
        )


class TestEveryPlanIsThere:
    def test_every_in_scope_plan_appears_exactly_once(self) -> None:
        document = DOCUMENT.read_text(encoding="utf-8")
        rows = _plan_rows(document)
        cells = [row[1] for row in rows]
        for plan in _in_scope_plans():
            link = f"({_relative_link(str(plan['path']))})"
            occurrences = sum(1 for cell in cells if link in cell)
            assert occurrences == 1, (
                f"{plan['path']} appears {occurrences} times in the ranked-plans table"
            )

    def test_the_table_has_no_duplicate_rows(self) -> None:
        document = DOCUMENT.read_text(encoding="utf-8")
        rows = _plan_rows(document)
        assert len(rows) == len({row[1] for row in rows})

    def test_the_document_does_not_list_itself(self) -> None:
        """The index indexes the corpus; it is not part of the corpus."""
        document = DOCUMENT.read_text(encoding="utf-8")
        assert "EXECUTION_INDEX.md" not in document


class TestEveryRowIsComplete:
    def test_every_row_has_an_order_a_surface_a_reason_a_class_and_blockers(
        self,
    ) -> None:
        document = DOCUMENT.read_text(encoding="utf-8")
        for row in _plan_rows(document):
            assert row[0], f"row has no order: {row}"
            assert row[3], f"row has no surface: {row}"
            assert row[9], f"row has no reason: {row}"
            assert row[8], f"row has no authorization cell: {row}"
            assert row[6] in {"critical", "high", "medium", "low"}, (
                f"row has no priority class: {row}"
            )
            assert row[7].isdigit(), f"row has no blocker count: {row}"

    def test_the_table_publishes_no_score_or_confidence_column(self) -> None:
        """The tracked document carries no number that is not a measurement.

        46 rows once carried five distinct Score values and Confidence
        ``1.000`` on 45 of them. The rule that produced them was honest;
        a column of them still read as a ranking of importance.
        """
        document = DOCUMENT.read_text(encoding="utf-8")
        headers = [
            line
            for line in document.splitlines()
            if line.startswith("| Order |") or line.startswith("| Bundle |")
        ]
        assert headers, "the document has no table header"
        for header in headers:
            cells = {cell.strip() for cell in header.strip().strip("|").split("|")}
            assert "Score" not in cells, f"a table still publishes Score: {header}"
            assert "Confidence" not in cells, (
                f"a table still publishes Confidence: {header}"
            )

    def test_every_row_states_what_it_needs(self) -> None:
        """The Needs cell is never blank.

        Every row states the capability a reader has to supply to do
        the work. A blank cell would leave the reader unable to act on
        the row at all -- which is the only thing the row is for.
        """
        document = DOCUMENT.read_text(encoding="utf-8")
        for row in _plan_rows(document):
            assert row[4], f"row has no needs cell: {row}"

    def test_every_row_has_a_bundle_or_says_it_has_none(self) -> None:
        document = DOCUMENT.read_text(encoding="utf-8")
        for row in _plan_rows(document):
            assert row[5], f"row has no bundle cell: {row}"

    def test_the_orders_are_contiguous_from_one(self) -> None:
        document = DOCUMENT.read_text(encoding="utf-8")
        orders = [int(row[0]) for row in _plan_rows(document)]
        assert orders == list(range(1, len(orders) + 1))


class TestEveryBundleIsHonest:
    def test_every_bundle_names_its_reasons_with_their_provenance(self) -> None:
        document = DOCUMENT.read_text(encoding="utf-8")
        for row in _bundle_rows(document):
            assert row[3], f"bundle row names no reason: {row}"
            assert "(verified)" in row[3], (
                f"a bundle row's reason does not carry its provenance: {row}"
            )

    def test_no_advisory_provenance_reaches_a_bundle(self) -> None:
        """REQ-PLANEXEC-007: only verified signals bundle."""
        document = DOCUMENT.read_text(encoding="utf-8")
        for row in _bundle_rows(document):
            assert "(advisory)" not in row[3], (
                f"a bundle row carries an advisory reason: {row}"
            )
