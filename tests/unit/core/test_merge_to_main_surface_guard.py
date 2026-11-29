"""Tests for the MCP tool-surface check in the pre-push consolidation gate.

The check runs the repository's own ``scripts/check_mcp_tool_surface.py``
against the checked-in snapshot, so each test builds a throwaway *git
repository* in ``tmp_path`` holding a synthetic guard script and a
synthetic snapshot. The repository is real rather than a plain
directory because the gate's rules are about what the repository has
committed: the guard that runs must be the one committed on the
protected branch, and the snapshot must be committed as it stands. No
test touches the real working tree and no test needs a live MCP server.

Coverage targets:

  - ``_parse_guard_failures`` — a FAIL block with items, a clean
    report, a report whose trailing summary must not be read as an item
  - ``_check_mcp_tool_surface`` — clean, violations, a branch that
    deleted the guard, a branch that modified it, an uncommitted
    snapshot, a branch that predates the guard
  - ``_run_consolidation_stage`` — the stage holds the push back when
    the surface check fails, and does not when it passes
"""

from __future__ import annotations

import subprocess
import sys
from typing import TYPE_CHECKING

from mahavishnu.core.merge_to_main import (
    MCP_SURFACE_FIXTURE,
    MCP_SURFACE_GUARD,
    _check_mcp_tool_surface,
    _parse_guard_failures,
    _run_consolidation_stage,
)

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

GUARD_SCRIPT = """\
import sys

sys.stdout.write({report!r})
sys.exit({code})
"""


def _git(repo: Path, *args: str) -> str:
    """Run a git command in ``repo`` and return its stripped stdout."""
    result = subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def _make_repo(tmp_path: Path) -> Path:
    """Create a git repository with one commit on ``main``."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "user.name", "Test")
    (repo / "README.md").write_text("seed\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "seed")
    return repo


def _write_guard(repo: Path, report: str, code: int) -> Path:
    """Write a synthetic guard that prints ``report`` and exits ``code``."""
    guard = repo / MCP_SURFACE_GUARD
    guard.parent.mkdir(parents=True, exist_ok=True)
    guard.write_text(
        GUARD_SCRIPT.format(report=report, code=code),
        encoding="utf-8",
    )
    return guard


def _write_fixture(repo: Path) -> Path:
    """Write a synthetic snapshot at the conventional path."""
    fixture = repo / MCP_SURFACE_FIXTURE
    fixture.parent.mkdir(parents=True, exist_ok=True)
    fixture.write_text("{}\n", encoding="utf-8")
    return fixture


def _commit_all(repo: Path) -> None:
    """Stage and commit everything in the working tree."""
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "guard")


CLEAN_REPORT = """\
Analysing the checked-in snapshot at /tmp/snapshot.json

Servers analysed: 5
Distinct tool names: 485

  ok    empty description
  ok    duplicate tool name
  ok    version registry drift

No violations.
"""

VIOLATION_REPORT = """\
Analysing the checked-in snapshot at /tmp/snapshot.json

Servers analysed: 5
Distinct tool names: 485

  ok    empty description
  FAIL  duplicate tool name (2)
          mcp__akosha__search
          mcp__oneiric__search
  ok    version registry drift

2 violation(s) found.
"""


class TestParseGuardFailures:
    def test_a_clean_report_has_no_failures(self) -> None:
        assert _parse_guard_failures(CLEAN_REPORT) == []

    def test_a_failing_check_becomes_one_reason(self) -> None:
        reasons = _parse_guard_failures(VIOLATION_REPORT)
        assert len(reasons) == 1
        assert "duplicate tool name (2)" in reasons[0]
        assert "mcp__akosha__search" in reasons[0]
        assert "mcp__oneiric__search" in reasons[0]

    def test_the_trailing_summary_is_not_read_as_an_item(self) -> None:
        """The "N violation(s) found." line closes the block it follows.

        It is not indented under the FAIL block, so it must not become
        one of the offending items.
        """
        reasons = _parse_guard_failures(VIOLATION_REPORT)
        assert all("violation(s) found" not in reason for reason in reasons)

    def test_an_empty_report_has_no_failures(self) -> None:
        assert _parse_guard_failures("") == []


class TestCheckMcpToolSurface:
    def test_a_repository_without_a_guard_is_clean(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        assert _check_mcp_tool_surface(repo, "main") == []

    def test_a_clean_surface_has_no_failures(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        _write_guard(repo, CLEAN_REPORT, 0)
        _write_fixture(repo)
        _commit_all(repo)
        assert _check_mcp_tool_surface(repo, "main") == []

    def test_a_violating_surface_is_reported(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        _write_guard(repo, VIOLATION_REPORT, 1)
        _write_fixture(repo)
        _commit_all(repo)
        reasons = _check_mcp_tool_surface(repo, "main")
        assert len(reasons) == 1
        assert "MCP tool-surface:" in reasons[0]
        assert "duplicate tool name" in reasons[0]

    def test_a_branch_that_deleted_the_guard_is_reported(self, tmp_path: Path) -> None:
        """Deleting the guard is a change worth a human look.

        The protected branch still has it, so the branch removed it
        rather than predating it.
        """
        repo = _make_repo(tmp_path)
        _write_guard(repo, CLEAN_REPORT, 0)
        _write_fixture(repo)
        _commit_all(repo)
        _git(repo, "checkout", "-b", "feat")
        (repo / MCP_SURFACE_GUARD).unlink()
        (repo / MCP_SURFACE_FIXTURE).unlink()
        _commit_all(repo)
        reasons = _check_mcp_tool_surface(repo, "main")
        assert len(reasons) == 1
        assert "removed the surface guard" in reasons[0]

    def test_a_branch_that_modified_the_guard_is_reported(self, tmp_path: Path) -> None:
        """A branch must not be able to edit the thing that judges it.

        The guard that runs is the one committed on the protected
        branch, so a branch that rewrites the guard is reported rather
        than obeyed.
        """
        repo = _make_repo(tmp_path)
        _write_guard(repo, CLEAN_REPORT, 0)
        _write_fixture(repo)
        _commit_all(repo)
        _git(repo, "checkout", "-b", "feat")
        _write_guard(repo, "", 0)
        _commit_all(repo)
        reasons = _check_mcp_tool_surface(repo, "main")
        assert len(reasons) == 1
        assert "modifies the surface guard" in reasons[0]

    def test_an_uncommitted_snapshot_is_not_read(self, tmp_path: Path) -> None:
        """The gate reads committed data only.

        An uncommitted snapshot could be written to hide a violation, so
        it is refused rather than believed.
        """
        repo = _make_repo(tmp_path)
        _write_guard(repo, CLEAN_REPORT, 0)
        _write_fixture(repo)
        _commit_all(repo)
        (repo / MCP_SURFACE_FIXTURE).write_text('{"edited": true}\n', encoding="utf-8")
        reasons = _check_mcp_tool_surface(repo, "main")
        assert len(reasons) == 1
        assert "reads committed data only" in reasons[0]

    def test_a_branch_that_predates_the_guard_is_skipped(self, tmp_path: Path) -> None:
        """A branch from before the guard landed has nothing to check.

        The protected branch lacks the guard too, so there is no
        authority to judge by and nothing is reported.
        """
        repo = _make_repo(tmp_path)
        _git(repo, "checkout", "-b", "feat")
        reasons = _check_mcp_tool_surface(repo, "main")
        assert reasons == []

    def test_an_unresolvable_authority_is_reported(self, tmp_path: Path) -> None:
        """A gate that cannot resolve its authority holds the push back.

        "There is no guard to run" is a reason to skip. "Git would not
        say" is not — it is a reason to refuse to wave the push through.
        """
        repo = _make_repo(tmp_path)
        _write_guard(repo, CLEAN_REPORT, 0)
        _write_fixture(repo)
        _commit_all(repo)
        reasons = _check_mcp_tool_surface(repo, "no-such-ref")
        assert len(reasons) == 1
        assert "could not resolve" in reasons[0]

    def test_a_guard_that_could_not_run_is_reported(self, tmp_path: Path) -> None:
        """A guard that exits with its own error code is a failure.

        The repository shipped a guard, so the build expects a verdict.
        A guard that dies is not a skip.
        """
        repo = _make_repo(tmp_path)
        _write_guard(repo, "", 2)
        _write_fixture(repo)
        _commit_all(repo)
        reasons = _check_mcp_tool_surface(repo, "main")
        assert len(reasons) == 1
        assert "without a parseable report" in reasons[0]


class TestConsolidationStage:
    def test_the_stage_holds_back_when_the_surface_is_broken(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setattr(
            "mahavishnu.core.merge_to_main._run_consolidation_gate",
            lambda *a, **kw: (True, [], []),
        )
        monkeypatch.setattr(
            "mahavishnu.core.merge_to_main._check_mcp_tool_surface",
            lambda *a, **kw: ["MCP tool-surface: FAIL duplicate tool name (2)"],
        )
        held_back = _run_consolidation_stage(
            tmp_path,
            "feat-test",
            "main",
            no_consolidation_gate=False,
        )
        assert held_back is True

    def test_the_stage_proceeds_when_the_surface_is_clean(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setattr(
            "mahavishnu.core.merge_to_main._run_consolidation_gate",
            lambda *a, **kw: (True, [], []),
        )
        monkeypatch.setattr(
            "mahavishnu.core.merge_to_main._check_mcp_tool_surface",
            lambda *a, **kw: [],
        )
        held_back = _run_consolidation_stage(
            tmp_path,
            "feat-test",
            "main",
            no_consolidation_gate=False,
        )
        assert held_back is False

    def test_the_bypass_flag_skips_the_surface_check(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """``--no-consolidation-gate`` is the operator escape hatch.

        It skips the whole stage, the surface check included.
        """
        called: list[bool] = []
        monkeypatch.setattr(
            "mahavishnu.core.merge_to_main._check_mcp_tool_surface",
            lambda *a, **kw: called.append(True) or [],
        )
        held_back = _run_consolidation_stage(
            tmp_path,
            "feat-test",
            "main",
            no_consolidation_gate=True,
        )
        assert held_back is False
        assert called == [], "the surface check must not run when bypassed"


def test_the_guard_runs_with_this_interpreter(tmp_path: Path) -> None:
    """The guard is invoked with ``sys.executable``, not ``python``.

    A gate that resolves the interpreter by name picks up whatever
    ``python`` is first on PATH, which on a developer machine is
    frequently not the venv the pipeline is running under.
    """
    repo = _make_repo(tmp_path)
    record = repo / "interpreter.txt"
    guard = repo / MCP_SURFACE_GUARD
    guard.parent.mkdir(parents=True, exist_ok=True)
    guard.write_text(
        f"import sys\nopen({str(record)!r}, 'w').write(sys.executable)\nsys.exit(0)\n",
        encoding="utf-8",
    )
    _write_fixture(repo)
    _commit_all(repo)
    assert _check_mcp_tool_surface(repo, "main") == []
    assert record.read_text(encoding="utf-8") == sys.executable
