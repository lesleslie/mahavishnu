"""Tests for the execution-index generator.

The generator is the only thing that writes the tracked document, and
``--check`` is the gate that keeps it honest. So the tests are about
three things: that it writes a document, that it notices when the
document has drifted, and that two runs of the same corpus produce the
same bytes.
"""

from __future__ import annotations

from pathlib import Path
import re
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "regenerate_execution_index.py"
TRACKED = REPO_ROOT / "docs" / "plans" / "EXECUTION_INDEX.md"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        check=False,
    )


class TestGenerator:
    def test_generator_exists(self) -> None:
        assert SCRIPT.is_file()

    def test_check_passes_on_a_clean_tree(self) -> None:
        result = _run("--check")
        assert result.returncode == 0, result.stdout + result.stderr
        assert "execution index is current" in result.stdout

    def test_check_fails_when_the_index_is_stale(self, tmp_path: Path) -> None:
        """The Review Focus case: the corpus changed under us."""
        stale = tmp_path / "EXECUTION_INDEX.md"
        stale.write_text("stale\n", encoding="utf-8")
        result = _run("--check", "--out", str(stale))
        assert result.returncode == 1
        assert "stale" in (result.stdout + result.stderr).lower()

    def test_generator_writes_a_document(self, tmp_path: Path) -> None:
        out = tmp_path / "EXECUTION_INDEX.md"
        result = _run("--out", str(out))
        assert result.returncode == 0, result.stdout + result.stderr
        assert out.is_file()
        assert out.read_text(encoding="utf-8").startswith("---\n")

    def test_the_write_names_the_counts(self, tmp_path: Path) -> None:
        out = tmp_path / "EXECUTION_INDEX.md"
        result = _run("--out", str(out))
        assert result.returncode == 0, result.stdout + result.stderr
        assert "plans" in result.stdout
        assert "bundles" in result.stdout


class TestDeterminism:
    def test_two_runs_are_byte_identical(self, tmp_path: Path) -> None:
        """The document is a pure function of the corpus.

        Two runs are compared with the SAME date normalisation the
        generator's own ``--check`` uses, and the test asserts that the
        normalisation is applied -- without which the property would
        only be true within one calendar day.
        """
        first = tmp_path / "first.md"
        second = tmp_path / "second.md"
        assert _run("--out", str(first)).returncode == 0
        assert _run("--out", str(second)).returncode == 0

        normalised_first = _normalize_dates(first.read_text(encoding="utf-8"))
        normalised_second = _normalize_dates(second.read_text(encoding="utf-8"))

        assert normalised_first == normalised_second
        # The normalisation is applied, not vacuous: the raw texts differ
        # only in the date fields, and the dates are what it blanks.
        assert _DATE_LINE_RE.search(first.read_text(encoding="utf-8")) is not None

    def test_the_check_accepts_a_document_written_yesterday(
        self, tmp_path: Path
    ) -> None:
        """A calendar rollover is not staleness."""
        out = tmp_path / "EXECUTION_INDEX.md"
        assert _run("--out", str(out)).returncode == 0
        text = out.read_text(encoding="utf-8")
        aged = text.replace("date: ", "date: 1999-01-01 # ", 1)
        aged = aged.replace("last_reviewed: ", "last_reviewed: 1999-01-01 # ", 1)
        out.write_text(aged, encoding="utf-8")
        result = _run("--check", "--out", str(out))
        assert result.returncode == 0, result.stdout + result.stderr


class TestTheFleetView:
    def test_the_fleet_view_refuses_the_tracked_path(self) -> None:
        """A fleet index differs per machine, so it cannot be tracked."""
        result = _run("--all-repos", "--out", str(TRACKED))
        assert result.returncode != 0
        output = result.stdout + result.stderr
        assert "EXECUTION_INDEX.md" in output
        assert "fleet" in output.lower()

    def test_the_fleet_view_writes_where_it_is_asked(self, tmp_path: Path) -> None:
        out = tmp_path / "fleet.md"
        result = _run("--all-repos", "--out", str(out))
        assert result.returncode == 0, result.stdout + result.stderr
        assert out.is_file()
        assert out.read_text(encoding="utf-8").startswith("---\n")

    def test_an_unknown_repo_name_is_misconfigured(self) -> None:
        result = _run("--repos", "no-such-repository", "--out", "/tmp/never.md")
        assert result.returncode == 2
        assert "no-such-repository" in result.stdout + result.stderr


def _normalize_dates(text: str) -> str:
    """The document with its two date fields blanked."""
    return _DATE_LINE_RE.sub(
        lambda match: f"{match.group('field')}: <normalised>", text
    )


_DATE_LINE_RE = re.compile(
    r"^(?P<field>date|last_reviewed):.*$",
    re.MULTILINE,
)
