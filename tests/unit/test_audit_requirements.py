"""Unit tests for the requirement-audit grammar and categories.

The audit distinguishes four things that a plain set difference cannot:

* a **namespaced** ID (``REQ-ORC-001``) names exactly one requirement, so a
  missing reference is a failure;
* a **bare** ID (``REQ-001``) is a repo-wide convention that predates the
  namespaced grammar and collides across unrelated plans, so it is reported
  as a worklist and never fails the audit;
* an **external** requirement declares ``implementation_repo`` and is
  implemented in a sibling repository;
* a requirement in a **closed** plan describes work that is already over, so
  its unimplemented requirements are history rather than drift.

These tests build a synthetic tree rather than reading the real one, so they
pin the behaviour instead of the repository's current state.
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "audit_requirements.py"


def _plan(name: str, *, status: str = "active", requirements: str = "") -> str:
    return (
        "---\n"
        f"status: {status}\n"
        "role: implementation\n"
        "kind: plan\n"
        "date: 2026-11-07\n"
        "last_reviewed: 2026-11-07\n"
        "superseded_by: null\n"
        "topic: test\n"
        f'title: "Test plan {name}"\n'
        f"{requirements}"
        "---\n\n"
        f"# Test plan {name}\n"
    )


def _run(root: Path, *extra: str) -> dict:
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--root",
            str(root),
            "--plans",
            str(root / "docs" / "plans"),
            "--json",
            *extra,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode in (0, 1), result.stderr
    return json.loads(result.stdout)


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """A synthetic repo root. Its siblings live beside it, so the audit's
    ``implementation_repo`` resolution (a sibling of ``--root``) finds them."""
    repo = tmp_path / "repo"
    (repo / "docs" / "plans" / ".archive").mkdir(parents=True)
    (repo / "pkg").mkdir()
    return repo


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


@pytest.mark.unit
def test_archive_plans_are_not_scanned(tree: Path) -> None:
    """A requirement declared only in ``.archive/`` must not satisfy a
    reference. The archive is git-ignored, so scanning it would make the
    verdict depend on the machine."""
    _write(
        tree / "docs" / "plans" / ".archive" / "old.md",
        _plan(
            "archived",
            status="complete",
            requirements="requirements:\n- id: REQ-ARCHIVED-001\n  title: Old\n",
        ),
    )
    _write(tree / "pkg" / "code.py", "# req: REQ-ARCHIVED-001\n")

    payload = _run(tree)
    assert payload["summary"]["phantom_count"] == 1
    assert payload["phantoms"][0]["requirement_id"] == "REQ-ARCHIVED-001"


@pytest.mark.unit
def test_bare_ids_are_reported_but_never_fail(tree: Path) -> None:
    """A bare ``REQ-001`` is ambiguous across plans, so it is surfaced as a
    worklist and does not fail the audit."""
    _write(
        tree / "docs" / "plans" / "p.md",
        _plan(
            "bare",
            requirements="requirements:\n- id: REQ-001\n  title: Bare one\n",
        ),
    )
    _write(tree / "pkg" / "code.py", "# req: REQ-001\n")

    payload = _run(tree)
    assert payload["summary"]["orphan_count"] == 0
    assert payload["summary"]["phantom_count"] == 0
    assert payload["summary"]["unnamespaced_count"] == 1
    assert payload["unnamespaced"][0]["requirement_id"] == "REQ-001"


@pytest.mark.unit
def test_bare_reference_without_declaration_is_informal(tree: Path) -> None:
    """A bare reference to an ID nothing declares is informal, not a phantom."""
    _write(
        tree / "docs" / "plans" / "p.md",
        _plan(
            "namespaced",
            requirements="requirements:\n- id: REQ-XYZ-001\n  title: X\n",
        ),
    )
    _write(tree / "pkg" / "code.py", "# req: REQ-777\n")

    payload = _run(tree)
    assert payload["summary"]["phantom_count"] == 0
    assert payload["summary"]["informal_count"] == 1
    assert payload["informal"][0]["requirement_id"] == "REQ-777"


@pytest.mark.unit
def test_namespaced_declaration_without_reference_is_an_orphan(tree: Path) -> None:
    """A namespaced requirement with no implementation is real drift."""
    _write(
        tree / "docs" / "plans" / "p.md",
        _plan(
            "orphan",
            requirements=(
                "requirements:\n"
                "- id: REQ-XYZ-001\n"
                "  title: X\n"
                "- id: REQ-XYZ-002\n"
                "  title: Y\n"
            ),
        ),
    )
    _write(tree / "pkg" / "code.py", "# req: REQ-XYZ-001\n")

    payload = _run(tree)
    assert payload["summary"]["orphan_count"] == 1
    assert payload["orphans"][0]["requirement_id"] == "REQ-XYZ-002"


@pytest.mark.unit
def test_a_pytest_marker_reference_satisfies_a_declaration(tree: Path) -> None:
    """``@pytest.mark.req([...])`` is a reference, exactly like ``# req:``.

    The marker form is house style in this repo and in the fleet's sibling
    repos, so a requirement implemented only behind a marker must not be
    reported as an orphan.

    The plan declares TWO requirements on purpose. A plan whose requirements
    are all unreferenced is reported as "nothing implemented" and produces no
    orphans at all, so a single-declaration plan would make this assertion
    pass for the wrong reason. With two, the marked requirement must be the
    one that is NOT reported as an orphan.

    This guards the marker's own grammar. The pattern requires the closing
    bracket to be followed by the paren with only whitespace between them;
    written as ``\\]\\s\\)`` it demanded EXACTLY ONE whitespace character,
    which matched ``["REQ-XYZ-001"] )`` and rejected ``["REQ-XYZ-001"])`` --
    the form every caller actually writes. The whole reference kind was
    therefore silently empty across the fleet. The mutation that breaks this
    test is restoring that ``\\s``.
    """
    _write(
        tree / "docs" / "plans" / "p.md",
        _plan(
            "p",
            requirements=(
                "requirements:\n"
                "- id: REQ-XYZ-001\n  title: X\n"
                "- id: REQ-XYZ-002\n  title: Y\n"
            ),
        ),
    )
    _write(
        tree / "pkg" / "test_thing.py",
        "import pytest\n\n\n"
        '@pytest.mark.req(["REQ-XYZ-001"])\n'
        "def test_it() -> None:\n    ...\n",
    )

    payload = _run(tree)
    assert payload["summary"]["orphan_count"] == 1
    assert payload["orphans"][0]["requirement_id"] == "REQ-XYZ-002"


@pytest.mark.unit
def test_a_pytest_marker_reference_carries_several_ids_over_several_lines(
    tree: Path,
) -> None:
    """Both shapes real code uses must be recognised: a list of several IDs,
    and a decorator wrapped across lines.

    The file carries one of each form, and the plan declares three
    requirements. The third is the only one that may be reported as an
    orphan, so the count is 1 -- not 2, which is what a pattern that misses
    the single-line form would produce.
    """
    _write(
        tree / "docs" / "plans" / "p.md",
        _plan(
            "p",
            requirements=(
                "requirements:\n"
                "- id: REQ-XYZ-001\n  title: X\n"
                "- id: REQ-XYZ-002\n  title: Y\n"
                "- id: REQ-XYZ-003\n  title: Z\n"
            ),
        ),
    )
    _write(
        tree / "pkg" / "test_other.py",
        "import pytest\n\n\n"
        '@pytest.mark.req(["REQ-XYZ-001"])\n'
        "def test_one() -> None:\n    ...\n\n\n"
        "@pytest.mark.req(\n"
        '    ["REQ-XYZ-002"]\n'
        ")\n"
        "def test_two() -> None:\n    ...\n",
    )

    payload = _run(tree)
    assert payload["summary"]["orphan_count"] == 1
    assert payload["orphans"][0]["requirement_id"] == "REQ-XYZ-003"


@pytest.mark.unit
def test_namespaced_reference_without_declaration_is_a_phantom(tree: Path) -> None:
    """A namespaced reference to an ID nothing declares is a failure."""
    _write(
        tree / "docs" / "plans" / "p.md",
        _plan("p", requirements="requirements:\n- id: REQ-XYZ-001\n  title: X\n"),
    )
    _write(tree / "pkg" / "code.py", "# req: REQ-XYZ-999\n")

    payload = _run(tree)
    assert payload["summary"]["phantom_count"] == 1
    assert payload["phantoms"][0]["requirement_id"] == "REQ-XYZ-999"


@pytest.mark.unit
def test_external_requirement_is_not_an_orphan(tree: Path) -> None:
    """``implementation_repo`` says the implementation lives in a sibling
    repo. A missing marker there is a missing marker, not a missing
    implementation."""
    _write(
        tree / "docs" / "plans" / "p.md",
        _plan(
            "external",
            requirements=(
                "requirements:\n"
                "- id: REQ-EXT-001\n"
                "  title: Implemented elsewhere\n"
                "  implementation_repo: sibling\n"
            ),
        ),
    )
    _write(tree / "pkg" / "code.py", "x = 1\n")

    payload = _run(tree)
    assert payload["summary"]["orphan_count"] == 0
    assert payload["summary"]["unverified_count"] == 1
    assert payload["unverified"][0]["implementation_repo"] == "sibling"


@pytest.mark.unit
def test_external_requirement_is_verified_when_the_sibling_has_a_marker(
    tree: Path,
) -> None:
    """When the sibling repo carries a marker, the requirement is reported as
    verified-external rather than unverified."""
    sibling = tree.parent / "sibling"
    _write(sibling / "mod.py", "# req: REQ-EXT-002\n")
    _write(
        tree / "docs" / "plans" / "p.md",
        _plan(
            "external",
            requirements=(
                "requirements:\n"
                "- id: REQ-EXT-002\n"
                "  title: Implemented in the sibling\n"
                "  implementation_repo: sibling\n"
            ),
        ),
    )

    payload = _run(tree)
    assert payload["summary"]["external_count"] == 1
    assert payload["summary"]["unverified_count"] == 0
    assert payload["summary"]["orphan_count"] == 0
    assert payload["external"][0]["requirement_id"] == "REQ-EXT-002"


# This file is self-excluded from the audit's scan, so the scanned marker
# for REQ-XSTAMP-003 lives in tests/unit/test_requirements_traceability.py.
@pytest.mark.unit
def test_external_requirement_is_unstamped_when_the_sibling_has_no_marker(
    tree: Path,
) -> None:
    """A sibling clone that is present but carries no marker is *unstamped*.

    A missing marker is not a missing clone (``unverified``) and not a
    missing implementation (``orphan``). The report must keep the buckets
    separate or it points at the wrong fix.
    """
    sibling = tree.parent / "sibling"
    _write(sibling / "mod.py", "x = 1\n")
    _write(
        tree / "docs" / "plans" / "p.md",
        _plan(
            "external",
            requirements=(
                "requirements:\n"
                "- id: REQ-EXT-003\n"
                "  title: Missing its marker in the sibling\n"
                "  implementation_repo: sibling\n"
            ),
        ),
    )

    payload = _run(tree)
    assert payload["summary"]["unstamped_count"] == 1
    assert payload["summary"]["unverified_count"] == 0
    assert payload["summary"]["orphan_count"] == 0
    assert payload["unstamped"][0]["requirement_id"] == "REQ-EXT-003"


@pytest.mark.unit
def test_markdown_report_keeps_the_external_buckets_distinct(
    tree: Path, tmp_path: Path
) -> None:
    """The written report must not collapse the two external failures.

    The JSON and stdout reports already separate ``unverified`` (the clone
    is missing) from ``unstamped`` (the clone is present, the marker is
    not). A reader of the ``--out`` markdown report would otherwise be
    sent to clone a repository that is already on disk.
    """
    _write(tree.parent / "present" / "mod.py", "x = 1\n")
    _write(
        tree / "docs" / "plans" / "p.md",
        _plan(
            "external",
            requirements=(
                "requirements:\n"
                "- id: REQ-EXT-101\n"
                "  title: Sibling present, marker missing\n"
                "  implementation_repo: present\n"
                "- id: REQ-EXT-102\n"
                "  title: Sibling not cloned\n"
                "  implementation_repo: absent\n"
            ),
        ),
    )
    report = tmp_path / "report.md"
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--root",
            str(tree),
            "--plans",
            str(tree / "docs" / "plans"),
            "--out",
            str(report),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode in (0, 1), result.stderr
    text = report.read_text(encoding="utf-8")
    assert "- Unverified: 1" in text
    assert "- Unstamped: 1" in text
    unstamped = text.split("## Unstamped External Requirements", 1)[1].split(
        "\n## ", 1
    )[0]
    unverified = text.split("## Unverified External Requirements", 1)[1].split(
        "\n## ", 1
    )[0]
    assert "REQ-EXT-101" in unstamped
    assert "REQ-EXT-102" not in unstamped
    assert "REQ-EXT-102" in unverified
    assert "REQ-EXT-101" not in unverified


@pytest.mark.unit
def test_include_tests_does_not_duplicate_test_references(tree: Path) -> None:
    """``tests/`` is already under ``--root``, so the flag must be idempotent.

    ``--include-tests`` used to append the tests tree a second time, which
    doubled every test reference and any phantom it found. A count that
    changes with the flag is a count nobody can compare across runs.
    """
    _write(tree / "docs" / "plans" / "p.md", _plan("clean"))
    _write(tree / "tests" / "test_thing.py", "# req: REQ-DUP-001\n")

    without = _run(tree)
    with_flag = _run(tree, "--include-tests")

    assert without["summary"]["phantom_count"] == 1
    assert with_flag["summary"]["phantom_count"] == 1
    assert (
        with_flag["summary"]["referenced_count"]
        == without["summary"]["referenced_count"]
    )
    assert len(with_flag["phantoms"]) == 1


@pytest.mark.unit
def test_closed_plan_requirements_are_history_not_drift(tree: Path) -> None:
    """A shipped plan's unimplemented requirements are not orphans."""
    _write(
        tree / "docs" / "plans" / "p.md",
        _plan(
            "closed",
            status="complete",
            requirements=(
                "requirements:\n"
                "- id: REQ-DONE-001\n"
                "  title: Done long ago\n"
                "- id: REQ-DONE-002\n"
                "  title: Also done\n"
            ),
        ),
    )
    _write(tree / "pkg" / "code.py", "# req: REQ-DONE-001\n")

    payload = _run(tree)
    assert payload["summary"]["orphan_count"] == 0
    assert payload["summary"]["phantom_count"] == 0


@pytest.mark.unit
def test_partially_implemented_open_plan_reports_its_dead_ids(tree: Path) -> None:
    """An open plan with some implemented requirements still reports the
    unimplemented ones -- that is real drift."""
    _write(
        tree / "docs" / "plans" / "p.md",
        _plan(
            "open",
            requirements=(
                "requirements:\n"
                "- id: REQ-OPEN-001\n"
                "  title: Implemented\n"
                "- id: REQ-OPEN-002\n"
                "  title: Not implemented\n"
            ),
        ),
    )
    _write(tree / "pkg" / "code.py", "# req: REQ-OPEN-001\n")

    payload = _run(tree)
    assert payload["summary"]["orphan_count"] == 1
    assert payload["orphans"][0]["requirement_id"] == "REQ-OPEN-002"


@pytest.mark.unit
def test_plan_with_nothing_implemented_is_not_reported(tree: Path) -> None:
    """A plan whose whole table is unimplemented is bookkeeping noise, not
    drift -- it is the normal state of a plan that has not started."""
    _write(
        tree / "docs" / "plans" / "p.md",
        _plan("fresh", requirements="requirements:\n- id: REQ-NEW-001\n  title: New\n"),
    )
    _write(tree / "pkg" / "code.py", "x = 1\n")

    payload = _run(tree)
    assert payload["summary"]["orphan_count"] == 0
