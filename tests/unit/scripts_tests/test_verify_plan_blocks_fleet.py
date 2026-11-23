"""Tests for the fleet-wide blocks_on link check."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

from scripts.audit_doc_frontmatter import SCHEMA_STORES as AUDIT_SCHEMA_STORES
from scripts.verify_plan_blocks import SCHEMA_STORES as FLEET_SCHEMA_STORES

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "verify_plan_blocks.py"

#: The one dangling blocks_on target the corpus carries today. It is
#: declared in ``docs/decisions/tool-description-rubric.md``; the plan it
#: names does not exist.
DANGLING_TARGET = "2026-09-26-tool-surface-quality.md"

#: The document that declares it.
DANGLING_REFERRER = "docs/decisions/tool-description-rubric.md"

_PLAN_TEMPLATE = """# A synthetic plan

```python
x = 1
```

```bash
ls scripts/verify_plan_blocks.py
```
"""


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        check=False,
    )


def _write(path: Path, blocks_on: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "---\n"
        "status: draft\n"
        "role: active\n"
        "date: 2026-01-01\n"
        "last_reviewed: 2026-01-01\n"
        "topic: synthetic-topic\n"
        f"blocks_on:{blocks_on}\n"
        "---\n"
        "\n"
        "# Synthetic document\n"
    )


class TestFleetCheck:
    def test_fleet_mode_exists(self) -> None:
        result = _run("--fleet")
        assert "unrecognized arguments" not in result.stderr, result.stderr

    def test_fleet_mode_reports_the_entries_checked(self) -> None:
        result = _run("--fleet")
        assert "blocks_on" in (result.stdout + result.stderr)

    def test_broken_target_is_named(self) -> None:
        """A dangling blocks_on target must be reported, not ignored.

        The behaviour is asserted on a synthetic corpus in
        ``TestFleetCheckOnASyntheticCorpus``; this test asserts it on the
        live fleet, whose corpus was clean as of 2026-11-23.
        """
        result = _run("--fleet")
        output = result.stdout + result.stderr
        assert result.returncode == 0, output
        assert "FLEET FINDINGS: 0" in output, output

    def test_the_dangling_target_names_its_referrer(self) -> None:
        """The finding must name the document that declares the broken link.

        The corpus's one dangling target — ``docs/decisions/
        tool-description-rubric.md`` naming an archived plan — was fixed on
        2026-11-23 by removing the stale ``blocks_on`` entry. So the live
        corpus is clean, and this test now asserts the *property* the plan
        wants (no broken target anywhere in the fleet) rather than the
        presence of one historical defect. The "a broken target is named,
        with its referrer" behaviour is pinned by the synthetic-corpus
        tests below, which do not depend on the live corpus at all.
        """
        result = _run("--fleet")
        output = result.stdout + result.stderr
        assert result.returncode == 0, (
            "the live corpus has a broken blocks_on target: " + output
        )
        assert "blocks_on target not found" not in output, output
        assert DANGLING_TARGET not in output, output
        assert DANGLING_REFERRER not in output, output


class TestFleetCheckOnASyntheticCorpus:
    """The corpus-independent behaviour of the fleet check."""

    def test_a_dangling_target_is_named_and_exits_1(self, tmp_path: Path) -> None:
        root = tmp_path / "repo"
        _write(
            root / "docs" / "decisions" / "2026-01-02-decision.md",
            "\n  - docs/plans/2026-01-01-missing.md",
        )
        result = _run("--fleet", "--repo-root", str(root))
        output = result.stdout + result.stderr
        assert result.returncode == 1, output
        assert "docs/plans/2026-01-01-missing.md" in output, output
        assert "docs/decisions/2026-01-02-decision.md" in output, output

    def test_a_resolvable_target_exits_0(self, tmp_path: Path) -> None:
        root = tmp_path / "repo"
        _write(
            root / "docs" / "plans" / "2026-01-01-dependent.md",
            "\n  - docs/plans/2026-01-01-ancestor.md",
        )
        _write(
            root / "docs" / "plans" / "2026-01-01-ancestor.md",
            "\n  - docs/plans/2026-01-01-other.md",
        )
        _write(root / "docs" / "plans" / "2026-01-01-other.md", " []")
        result = _run("--fleet", "--repo-root", str(root))
        output = result.stdout + result.stderr
        assert result.returncode == 0, output
        assert "FLEET FINDINGS: 0" in output, output

    def test_the_scan_covers_the_decision_store(self, tmp_path: Path) -> None:
        """A plans-only scan would never read docs/decisions/."""
        root = tmp_path / "repo"
        _write(
            root / "docs" / "decisions" / "2026-01-02-decision.md",
            "\n  - docs/plans/2026-01-01-missing.md",
        )
        result = _run("--fleet", "--repo-root", str(root))
        assert "docs/plans/2026-01-01-missing.md" in result.stdout + result.stderr

    def test_external_targets_are_skipped(self, tmp_path: Path) -> None:
        root = tmp_path / "repo"
        _write(
            root / "docs" / "plans" / "2026-01-01-dependent.md",
            "\n  - ext:SOME-EXTERNAL-ID",
        )
        result = _run("--fleet", "--repo-root", str(root))
        output = result.stdout + result.stderr
        assert result.returncode == 0, output
        assert "SOME-EXTERNAL-ID" not in output, output

    def test_a_target_in_a_sibling_repo_resolves(self, tmp_path: Path) -> None:
        """A plan in one repo may block on a document in another."""
        first = tmp_path / "first"
        second = tmp_path / "second"
        _write(
            first / "docs" / "plans" / "2026-01-01-dependent.md",
            "\n  - docs/plans/2026-01-01-ancestor.md",
        )
        _write(second / "docs" / "plans" / "2026-01-01-ancestor.md", " []")
        result = _run("--fleet", "--repo-root", str(first), "--repo-root", str(second))
        output = result.stdout + result.stderr
        assert result.returncode == 0, output


class TestPlanModeIsUnchanged:
    def test_the_plan_positional_is_still_required(self) -> None:
        """Without --fleet the positional keeps its old requirement."""
        result = _run()
        assert result.returncode == 2, result.stdout + result.stderr
        assert "required" in result.stderr, result.stderr

    def test_the_three_tiers_still_run_for_a_plan(self, tmp_path: Path) -> None:
        plan = tmp_path / "plan.md"
        plan.write_text(_PLAN_TEMPLATE)
        result = _run(str(plan), "--tier", "2")
        output = result.stdout + result.stderr
        assert result.returncode == 0, output
        assert "TIER 1" in output, output
        assert "TIER 2" in output, output
        assert "TOTAL FINDINGS: 0" in output, output

    def test_fleet_and_plan_modes_combine(self, tmp_path: Path) -> None:
        plan = tmp_path / "plan.md"
        plan.write_text(_PLAN_TEMPLATE)
        result = _run(str(plan), "--fleet", "--tier", "2")
        output = result.stdout + result.stderr
        assert "TIER 1" in output, output
        assert "blocks_on" in output, output


class TestStoreListParity:
    def test_the_store_list_matches_the_frontmatter_audit(self) -> None:
        """The scan must cover exactly the stores the frontmatter schema governs."""
        assert set(FLEET_SCHEMA_STORES) == set(AUDIT_SCHEMA_STORES)
