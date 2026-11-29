"""Tests for the MCP tool-surface check in the pre-push consolidation gate.

The check runs the repository's own ``scripts/check_mcp_tool_surface.py``
against the checked-in snapshot, so each test builds a throwaway
repository in ``tmp_path`` holding a synthetic guard script and a
synthetic snapshot. No test touches the real working tree and no test
needs a live MCP server.

Coverage targets:

  - ``_parse_guard_failures`` — a FAIL block with items, a clean
    report, a report whose trailing summary must not be read as an item
  - ``_check_mcp_tool_surface`` — no guard, clean guard, violations,
    a guard that could not run
  - ``_run_consolidation_stage`` — the stage holds the push back when
    the surface check fails, and does not when it passes
"""

from __future__ import annotations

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


def _write_guard(repo_root: Path, report: str, code: int) -> Path:
    """Write a synthetic guard that prints ``report`` and exits ``code``."""
    guard = repo_root / MCP_SURFACE_GUARD
    guard.parent.mkdir(parents=True, exist_ok=True)
    guard.write_text(
        GUARD_SCRIPT.format(report=report, code=code),
        encoding="utf-8",
    )
    return guard


def _write_fixture(repo_root: Path) -> Path:
    """Write a synthetic snapshot at the conventional path."""
    fixture = repo_root / MCP_SURFACE_FIXTURE
    fixture.parent.mkdir(parents=True, exist_ok=True)
    fixture.write_text("{}\n", encoding="utf-8")
    return fixture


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
        assert _check_mcp_tool_surface(tmp_path) == []

    def test_a_guard_without_a_snapshot_is_clean(self, tmp_path: Path) -> None:
        _write_guard(tmp_path, CLEAN_REPORT, 0)
        assert _check_mcp_tool_surface(tmp_path) == []

    def test_a_clean_surface_has_no_failures(self, tmp_path: Path) -> None:
        _write_guard(tmp_path, CLEAN_REPORT, 0)
        _write_fixture(tmp_path)
        assert _check_mcp_tool_surface(tmp_path) == []

    def test_a_violating_surface_is_reported(self, tmp_path: Path) -> None:
        _write_guard(tmp_path, VIOLATION_REPORT, 1)
        _write_fixture(tmp_path)
        reasons = _check_mcp_tool_surface(tmp_path)
        assert len(reasons) == 1
        assert "MCP tool-surface:" in reasons[0]
        assert "duplicate tool name" in reasons[0]

    def test_a_guard_that_could_not_run_is_reported(self, tmp_path: Path) -> None:
        """A guard that exits with its own error code is a failure.

        The repository shipped a guard, so the build expects a verdict.
        A guard that dies is not a skip.
        """
        _write_guard(tmp_path, "", 2)
        _write_fixture(tmp_path)
        reasons = _check_mcp_tool_surface(tmp_path)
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
    record = tmp_path / "interpreter.txt"
    guard = tmp_path / MCP_SURFACE_GUARD
    guard.parent.mkdir(parents=True, exist_ok=True)
    guard.write_text(
        f"import sys\nopen({str(record)!r}, 'w').write(sys.executable)\nsys.exit(0)\n",
        encoding="utf-8",
    )
    _write_fixture(tmp_path)
    assert _check_mcp_tool_surface(tmp_path) == []
    assert record.read_text(encoding="utf-8") == sys.executable
