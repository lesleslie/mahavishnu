"""Tests for scripts/audit_mcp_tool_e2e.py — the §4 enforcement point.

The rule being enforced is §4 of
``docs/decisions/mcp-backend-wiring-discipline.md``: every registered MCP
tool must have a ``tests/integration/test_<tool>_e2e.py`` that asserts
non-empty results. §4 said "CI fails"; there is no CI, so the rule was
prose with nothing behind it.

The script is a **baselined** audit, not a hard gate: the pre-existing
gaps are recorded in ``docs/audit-inventory/mcp-tool-e2e-baseline.json``
and do not fail the run; a *new* gap does. These tests cover both halves
of that contract, because a baseline that is too loose is as useless as
no baseline at all.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from scripts.audit_mcp_tool_e2e import (
    CATEGORY_MISSING,
    CATEGORY_NO_ASSERT,
    CATEGORY_UNPARSABLE,
    DEFAULT_BASELINE,
    Gap,
    candidate_stems,
    find_gaps,
    load_baseline,
    main,
    registered_tools,
)

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.unit


def _write_test_file(root: Path, name: str, body: str) -> None:
    """Write one e2e test file into a temporary repository."""
    integration = root / "tests" / "integration"
    integration.mkdir(parents=True, exist_ok=True)
    (integration / name).write_text(body, encoding="utf-8")


def _write_baseline(root: Path, gaps: list[Gap]) -> Path:
    """Write a baseline file naming the given gaps."""
    path = root / "baseline.json"
    path.write_text(
        json.dumps(
            {
                "schema": "mcp-tool-e2e-baseline/v1",
                "gaps": [
                    {"category": gap.category, "detail": gap.detail, "tool": gap.tool}
                    for gap in gaps
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


# --------------------------------------------------------------------------
# The tool list
# --------------------------------------------------------------------------


def test_registered_tools_come_from_the_repository_registry() -> None:
    """The audit reads the registry the server itself is described by."""
    tools = registered_tools()
    assert tools, "the tool registry must not be empty"
    assert tools == sorted(tools)
    assert "mahavishnu_pool_spawn" in tools


# --------------------------------------------------------------------------
# The file-name convention
# --------------------------------------------------------------------------


def test_candidate_stems_accepts_the_full_and_the_bare_name() -> None:
    """Both spellings of the §4 convention are accepted."""
    assert candidate_stems("mahavishnu_pool_spawn") == (
        "mahavishnu_pool_spawn",
        "pool_spawn",
    )


def test_candidate_stems_leaves_a_prefixed_tool_alone() -> None:
    """A tool with no component prefix has one candidate, not two."""
    assert candidate_stems("discover_tools") == ("discover_tools",)


# --------------------------------------------------------------------------
# find_gaps
# --------------------------------------------------------------------------


def test_find_gaps_reports_a_tool_with_no_e2e_file(tmp_path: Path) -> None:
    gaps = find_gaps(tmp_path, ["mahavishnu_pool_spawn"])
    assert len(gaps) == 1
    assert gaps[0].tool == "mahavishnu_pool_spawn"
    assert gaps[0].category == CATEGORY_MISSING
    assert "test_pool_spawn_e2e.py" in gaps[0].detail


def test_find_gaps_accepts_the_full_name_file(tmp_path: Path) -> None:
    _write_test_file(tmp_path, "test_mahavishnu_pool_spawn_e2e.py", "assert 1 == 1\n")
    assert find_gaps(tmp_path, ["mahavishnu_pool_spawn"]) == []


def test_find_gaps_accepts_the_bare_name_file(tmp_path: Path) -> None:
    """The repository's own tests are named after the bare tool name."""
    _write_test_file(tmp_path, "test_pool_spawn_e2e.py", "assert 1 == 1\n")
    assert find_gaps(tmp_path, ["mahavishnu_pool_spawn"]) == []


def test_find_gaps_rejects_a_file_that_only_asserts_true(tmp_path: Path) -> None:
    """``assert True`` is a marker, not a check."""
    _write_test_file(tmp_path, "test_pool_spawn_e2e.py", "assert True\n")
    gaps = find_gaps(tmp_path, ["mahavishnu_pool_spawn"])
    assert len(gaps) == 1
    assert gaps[0].category == CATEGORY_NO_ASSERT


def test_find_gaps_reports_a_file_that_does_not_parse(tmp_path: Path) -> None:
    _write_test_file(tmp_path, "test_pool_spawn_e2e.py", "def broken(:\n")
    gaps = find_gaps(tmp_path, ["mahavishnu_pool_spawn"])
    assert len(gaps) == 1
    assert gaps[0].category == CATEGORY_UNPARSABLE


def test_find_gaps_ignores_a_file_named_for_another_tool(tmp_path: Path) -> None:
    """The file name is what ties a test to a tool."""
    _write_test_file(tmp_path, "test_pool_close_e2e.py", "assert 1 == 1\n")
    gaps = find_gaps(tmp_path, ["mahavishnu_pool_spawn"])
    assert len(gaps) == 1
    assert gaps[0].category == CATEGORY_MISSING


# --------------------------------------------------------------------------
# The baseline
# --------------------------------------------------------------------------


def test_load_baseline_treats_a_missing_file_as_no_baseline(tmp_path: Path) -> None:
    """A typo in the baseline path must not silently pass everything."""
    assert load_baseline(tmp_path / "absent.json") == set()


def test_load_baseline_reads_the_gap_keys(tmp_path: Path) -> None:
    path = _write_baseline(tmp_path, [Gap("mahavishnu_x", CATEGORY_MISSING, "detail")])
    assert load_baseline(path) == {f"{CATEGORY_MISSING}|mahavishnu_x"}


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------


def test_main_returns_one_when_a_gap_is_not_in_the_baseline(tmp_path: Path) -> None:
    """The gate's teeth: a tool with no e2e test, and no baseline entry."""
    baseline = _write_baseline(tmp_path, [])
    assert main(["--repo-root", str(tmp_path), "--baseline", str(baseline)]) == 1


def test_main_returns_zero_when_the_baseline_covers_every_gap(tmp_path: Path) -> None:
    """A recorded gap is pre-existing debt, not a new one."""
    gaps = find_gaps(tmp_path, registered_tools())
    baseline = _write_baseline(tmp_path, gaps)
    assert main(["--repo-root", str(tmp_path), "--baseline", str(baseline)]) == 0


def test_main_returns_one_for_a_new_gap_beside_baselined_ones(tmp_path: Path) -> None:
    """The baseline hides the recorded gaps and exposes the one that is new."""
    tools = registered_tools()
    gaps = [
        gap for gap in find_gaps(tmp_path, tools) if gap.tool != "mahavishnu_pool_spawn"
    ]
    baseline = _write_baseline(tmp_path, gaps)
    # "mahavishnu_pool_spawn" has no e2e file and no baseline entry.
    assert main(["--repo-root", str(tmp_path), "--baseline", str(baseline)]) == 1


def test_main_still_passes_when_a_baselined_tool_gains_its_test(
    tmp_path: Path,
) -> None:
    """Paying down debt does not create a new gap."""
    tools = registered_tools()
    gaps = find_gaps(tmp_path, tools)
    baseline = _write_baseline(tmp_path, gaps)
    _write_test_file(tmp_path, "test_pool_spawn_e2e.py", "assert 1 == 1\n")
    assert main(["--repo-root", str(tmp_path), "--baseline", str(baseline)]) == 0


def test_main_writes_a_baseline_and_exits_zero(tmp_path: Path) -> None:
    target = tmp_path / "written" / "baseline.json"
    assert main(["--repo-root", str(tmp_path), "--write-baseline", str(target)]) == 0
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["gaps"]
    assert {entry["tool"] for entry in payload["gaps"]} >= {"mahavishnu_pool_spawn"}


def test_main_reports_a_missing_root_as_misconfigured(tmp_path: Path) -> None:
    assert main(["--repo-root", str(tmp_path / "absent")]) == 2


# --------------------------------------------------------------------------
# The repository's own tree
# --------------------------------------------------------------------------


def test_the_repository_has_no_new_e2e_gaps() -> None:
    """The enforcement point: the checked-in baseline still holds.

    This is the test that makes §4 enforceable. It fails when a tool is
    registered without an e2e test and without a baseline entry — which
    is exactly the drift the rule was written to catch.
    """
    assert main(["--baseline", str(DEFAULT_BASELINE)]) == 0


def test_the_checked_in_baseline_exists_and_is_not_empty() -> None:
    assert DEFAULT_BASELINE.is_file()
    payload = json.loads(DEFAULT_BASELINE.read_text(encoding="utf-8"))
    assert payload["gaps"]
    assert payload["tools_registered"] == len(registered_tools())
