"""Tests for the fleet-wide blocks_on link check."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

from scripts.audit_doc_frontmatter import SCHEMA_STORES as AUDIT_SCHEMA_STORES
from scripts.verify_plan_blocks import PLAN_STORES as FLEET_PLAN_STORES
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

    # req: REQ-PLANEXEC-012 — A fleet-wide blocks_on checker fails loudly on broken targets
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
        assert "BROKEN blocks_on target" not in output, output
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

    def test_a_bare_target_that_names_only_a_sibling_repo_is_broken(
        self, tmp_path: Path
    ) -> None:
        """A target is repo-relative, so it names a document of THIS repo.

        The document exists — in the sibling repository, not in the
        referring one. A checker that searched every root would call the
        link sound, and the referring repository's dependency would read
        as satisfied by a document it does not have.
        """
        first = tmp_path / "first"
        second = tmp_path / "second"
        _write(
            first / "docs" / "plans" / "2026-01-01-dependent.md",
            "\n  - docs/plans/2026-01-01-ancestor.md",
        )
        _write(second / "docs" / "plans" / "2026-01-01-ancestor.md", " []")
        result = _run("--fleet", "--repo-root", str(first), "--repo-root", str(second))
        output = result.stdout + result.stderr
        assert result.returncode == 1, output
        assert "BROKEN blocks_on target" in output, output
        assert "docs/plans/2026-01-01-ancestor.md" in output, output


class TestBrokenVersusMissing:
    """A ``blocks_on`` target has three classes, and only one is a defect.

    BROKEN -- the target names a plan or spec document of the referring
    repository and that document exists nowhere in it, neither at its
    path nor as an archived copy. A typo, not a deletion. It fails the
    check.

    MISSING -- the target names a document under one of the corpus's
    stores that the corpus does not hold: a plan that was superseded
    into an archive, a feature record that does not exist, a
    target in another repository. A superseded plan is still a
    document, and its absence is not a defect. It is disclosed and it
    fails nothing.

    EXTERNAL -- the target names a document the corpus never walks: an
    ADR, a decision record. It is not work at all, so it blocks
    nothing. It is disclosed and it fails nothing.

    The checker does not derive this distinction; it asks the corpus
    module's resolver, so the checker and the execution index cannot
    disagree about what a dangling reference is.
    """

    def test_a_typo_in_a_plan_path_is_broken_and_fails(self, tmp_path: Path) -> None:
        """The typo case: the document is nowhere in the referring repo."""
        root = tmp_path / "repo"
        _write(
            root / "docs" / "plans" / "2026-01-02-dependent.md",
            "\n  - docs/plans/2026-01-01-typo.md",
        )
        result = _run("--fleet", "--repo-root", str(root))
        output = result.stdout + result.stderr
        assert result.returncode == 1, output
        assert "BROKEN blocks_on target" in output, output
        assert "docs/plans/2026-01-01-typo.md" in output, output
        assert "docs/plans/2026-01-02-dependent.md" in output, output

    def test_a_typo_in_a_spec_path_is_broken_and_fails(self, tmp_path: Path) -> None:
        """The spec stores are plan documents too."""
        root = tmp_path / "repo"
        _write(
            root / "docs" / "plans" / "2026-01-02-dependent.md",
            "\n  - docs/specs/2026-01-01-typo.md",
        )
        result = _run("--fleet", "--repo-root", str(root))
        output = result.stdout + result.stderr
        assert result.returncode == 1, output
        assert "BROKEN blocks_on target" in output, output

    def test_an_archived_copy_is_missing_and_does_not_fail(self, tmp_path: Path) -> None:
        """A superseded plan was MOVED, so the document is still there.

        The archive is searched by file name, because the name is what
        survives the move. A target naming the pre-move path resolves
        to a document the repository still has.
        """
        root = tmp_path / "repo"
        archive = root / "docs" / "plans" / ".archive"
        archive.mkdir(parents=True)
        (archive / "2026-01-01-old.md").write_text("# Old\n", encoding="utf-8")
        _write(
            root / "docs" / "plans" / "2026-01-02-dependent.md",
            "\n  - docs/plans/2026-01-01-old.md",
        )
        result = _run("--fleet", "--repo-root", str(root))
        output = result.stdout + result.stderr
        assert result.returncode == 0, output
        assert "FLEET FINDINGS: 0" in output, output
        assert "BROKEN blocks_on target" not in output, output
        assert "MISSING blocks_on target" in output, output

    def test_a_cross_repo_target_is_missing_and_does_not_fail(self, tmp_path: Path) -> None:
        """A repo-qualified target names another repository's document.

        This module cannot see that repository's disk, so the target's
        absence means nothing: it is a cross-repo reference, not a
        defect in this repository.
        """
        first = tmp_path / "first"
        second = tmp_path / "second"
        _write(
            first / "docs" / "plans" / "2026-01-01-dependent.md",
            "\n  - second/docs/plans/2026-01-01-ancestor.md",
        )
        _write(second / "docs" / "plans" / "2026-01-01-ancestor.md", " []")
        result = _run("--fleet", "--repo-root", str(first), "--repo-root", str(second))
        output = result.stdout + result.stderr
        assert result.returncode == 0, output
        assert "FLEET FINDINGS: 0" in output, output
        assert "BROKEN blocks_on target" not in output, output
        assert "MISSING blocks_on target" in output, output

    def test_a_target_outside_the_plan_stores_is_external(
        self, tmp_path: Path
    ) -> None:
        """An ADR is not a plan document, so it is not work and blocks nothing.

        MISSING would claim that nothing is there, and that is a claim
        about the disk that the checker does not make.
        """
        root = tmp_path / "repo"
        _write(
            root / "docs" / "plans" / "2026-01-02-dependent.md",
            "\n  - docs/adr/013-boundary.md",
        )
        result = _run("--fleet", "--repo-root", str(root))
        output = result.stdout + result.stderr
        assert result.returncode == 0, output
        assert "FLEET FINDINGS: 0" in output, output
        assert "BROKEN blocks_on target" not in output, output
        assert "MISSING blocks_on target" not in output, output
        assert "EXTERNAL blocks_on target" in output, output

    def test_the_external_class_is_named_and_does_not_fail(self, tmp_path: Path) -> None:
        """EXTERNAL is disclosed, and disclosing it changes nothing.

        The repo's pattern is to disclose rather than hide: a reader who
        can see which targets resolve to nothing can act on it, and a
        reader who cannot sees a corpus that looks complete. A decision
        record is named so a reader can see it was not a plan the index
        failed to find.
        """
        root = tmp_path / "repo"
        _write(
            root / "docs" / "plans" / "2026-01-02-dependent.md",
            "\n  - docs/adr/013-boundary.md",
        )
        result = _run("--fleet", "--repo-root", str(root))
        output = result.stdout + result.stderr
        assert result.returncode == 0, output
        assert "EXTERNAL blocks_on target" in output, output
        assert "docs/adr/013-boundary.md" in output, output
        assert "FLEET FINDINGS: 0" in output, output

    def test_a_feature_tracking_target_is_neither_missing_nor_external(
        self, tmp_path: Path
    ) -> None:
        """The checker and the index must agree about a feature record.

        The index holds the feature-tracking store, so a target naming
        a feature record resolves there. A checker whose corpus held
        only the plan and spec stores would call it "not indexed" -- a
        disclosure that contradicts the document the checker checks.
        """
        root = tmp_path / "repo"
        _write(
            root / "docs" / "plans" / "2026-01-02-dependent.md",
            "\n  - docs/feature-tracking/2026-01-01-feature.md",
        )
        _write(root / "docs" / "feature-tracking" / "2026-01-01-feature.md", " []")
        result = _run("--fleet", "--repo-root", str(root))
        output = result.stdout + result.stderr
        assert result.returncode == 0, output
        assert "FLEET FINDINGS: 0" in output, output
        assert "MISSING blocks_on target" not in output, output
        assert "EXTERNAL blocks_on target" not in output, output

    def test_a_resolved_target_is_neither_broken_nor_missing(
        self, tmp_path: Path
    ) -> None:
        """A link that resolves is not reported at all."""
        root = tmp_path / "repo"
        _write(
            root / "docs" / "plans" / "2026-01-02-dependent.md",
            "\n  - docs/plans/2026-01-01-ancestor.md",
        )
        _write(root / "docs" / "plans" / "2026-01-01-ancestor.md", " []")
        result = _run("--fleet", "--repo-root", str(root))
        output = result.stdout + result.stderr
        assert result.returncode == 0, output
        assert "BROKEN blocks_on target" not in output, output
        assert "MISSING blocks_on target" not in output, output


class TestTargetsStayInsideTheRepo:
    """A `blocks_on` target names a corpus document, not a filesystem path.

    The schema's rule is that a target is repo-relative. Without that
    enforced, a document could name any file on the machine and the
    checker's answer would depend on the filesystem rather than on the
    corpus — so the checker would report a link as sound while it points
    outside the fleet entirely.
    """

    def test_an_absolute_target_is_broken(self, tmp_path: Path) -> None:
        root = tmp_path / "repo"
        _write(
            root / "docs" / "plans" / "2026-01-01-dependent.md",
            "\n  - /etc/passwd",
        )
        result = _run("--fleet", "--repo-root", str(root))
        output = result.stdout + result.stderr
        assert result.returncode == 1, output
        assert "/etc/passwd" in output, output

    def test_an_absolute_target_inside_the_repo_is_still_broken(
        self, tmp_path: Path
    ) -> None:
        """Even an existing absolute path is not a valid target.

        The target is repo-relative by the schema's rule, so the only
        correct spelling of this link is the relative one.
        """
        root = tmp_path / "repo"
        _write(
            root / "docs" / "plans" / "2026-01-01-dependent.md",
            "\n  - docs/plans/2026-01-01-ancestor.md",
        )
        _write(root / "docs" / "plans" / "2026-01-01-ancestor.md", " []")
        _write(
            root / "docs" / "plans" / "2026-01-02-dependent.md",
            f"\n  - {root / 'docs' / 'plans' / '2026-01-01-ancestor.md'}",
        )
        result = _run("--fleet", "--repo-root", str(root))
        output = result.stdout + result.stderr
        assert result.returncode == 1, output
        assert "2026-01-02-dependent.md" in output, output

    def test_a_target_that_escapes_the_root_with_dotdot_is_broken(
        self, tmp_path: Path
    ) -> None:
        """The escaping target names a file that really exists.

        It sits one level above the root, so a checker that joined the
        target onto the root without a containment check would find it
        and call the link sound.
        """
        root = tmp_path / "repo"
        outside = tmp_path / "outside.md"
        outside.write_text("# Outside\n", encoding="utf-8")
        _write(
            root / "docs" / "plans" / "2026-01-01-dependent.md",
            "\n  - ../outside.md",
        )
        assert (root / "../outside.md").exists(), "the fixture must be escapable"
        result = _run("--fleet", "--repo-root", str(root))
        output = result.stdout + result.stderr
        assert result.returncode == 1, output
        assert "outside.md" in output, output

    def test_a_symlink_that_points_out_of_the_root_is_broken(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "repo"
        outside = tmp_path / "outside.md"
        outside.write_text("# Outside\n", encoding="utf-8")
        link = root / "docs" / "plans" / "2026-01-01-ancestor.md"
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(outside)
        _write(
            root / "docs" / "plans" / "2026-01-01-dependent.md",
            "\n  - docs/plans/2026-01-01-ancestor.md",
        )
        result = _run("--fleet", "--repo-root", str(root))
        output = result.stdout + result.stderr
        assert result.returncode == 1, output
        assert "2026-01-01-dependent.md" in output, output

    def test_a_relative_target_inside_the_root_still_resolves(
        self, tmp_path: Path
    ) -> None:
        """The containment check must not break the ordinary case."""
        root = tmp_path / "repo"
        _write(
            root / "docs" / "plans" / "2026-01-01-dependent.md",
            "\n  - docs/plans/2026-01-01-ancestor.md",
        )
        _write(root / "docs" / "plans" / "2026-01-01-ancestor.md", " []")
        result = _run("--fleet", "--repo-root", str(root))
        output = result.stdout + result.stderr
        assert result.returncode == 0, output
        assert "FLEET FINDINGS: 0" in output, output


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

    def test_the_plan_store_list_is_the_plan_and_spec_stores(self) -> None:
        """Only the plan and spec stores can carry a BROKEN target.

        A target outside them names a document the corpus never claimed
        to cover, so its absence means nothing -- and the check that
        would say otherwise would report every ADR reference as a
        defect.
        """
        assert set(FLEET_PLAN_STORES) == {"docs/plans/", "docs/specs/"}
        assert set(FLEET_PLAN_STORES) <= set(FLEET_SCHEMA_STORES)
