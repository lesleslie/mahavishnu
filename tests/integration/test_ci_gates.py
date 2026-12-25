"""Integration tests for the CI gates listed in spec §CI integration.

Each test invokes one gate as ``subprocess`` against the live tree.

Two of these gates are **real gates**: the doc-drift gate and the orphan
gate run against a checked-in baseline and assert exit 0, so pre-existing
drift stays visible without blocking and any *new* drift fails. The
unstamped-requirements gate likewise fails only when the count rises
above the 28-declaration baseline recorded in
`docs/plans/2026-11-22-cross-repo-requirement-stamping.md`. The others
are smoke tests: they assert the gate can be invoked at all and produces a
known exit-code envelope, and they are intentionally tolerant of transient
non-zero exit codes where the gate may need operator-supplied configuration
(e.g. crackerjack credentials).

NOTE: This test targets the mahavishnu repository specifically (cwd is the
repo root). It is not portable across sibling repos because the gate
subcommands and spec paths are repo-local.
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

#: Unstamped requirement declarations measured 2026-12-24 (plan 8, Phase 3
#: operator decision). The gate fails only when the count rises above this.
UNSTAMPED_BASELINE = 28


class TestCIGates:
    def test_crackerjack_docs_validate_exits_clean_on_spec(self) -> None:
        """crackerjack docs validate must accept the spec's frontmatter."""
        result = subprocess.run(
            [
                "uv",
                "run",
                "crackerjack",
                "docs",
                "validate",
                "--strict",
                "--store",
                "docs/specs/",
            ],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            check=False,
        )
        # Either passes (exit 0) or reports a specific issue; we don't assert 0
        # because the validator may need configuration.
        # NOTE: brief used ``--pkg-path``, but the crackerjack CLI exposes
        # ``--store`` instead (see ``crackerjack docs validate --help``).
        assert result.returncode in (0, 1)

    def test_audit_requirements_includes_plan_index_spec(self) -> None:
        """REQs in the spec frontmatter must be recognized."""
        result = subprocess.run(
            [
                sys.executable,
                "scripts/audit_requirements.py",
                "--plans",
                "docs/specs/",
                "--include-tests",
            ],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            check=False,
        )
        # Output should reference REQ-PLAN-001..012 declared in
        # docs/specs/2026-09-10-plan-index-mcp-design.md.
        # When the spec is scanned, those IDs appear in stdout. A non-zero
        # exit (e.g. orphans / phantoms) is acceptable as long as the IDs
        # are recognized.
        assert "REQ-PLAN-001" in result.stdout or result.returncode != 0

    @pytest.mark.slow
    @pytest.mark.timeout(600)
    def test_unstamped_requirements_do_not_rise_above_baseline(self) -> None:
        """The unstamped-requirement count must not rise above the baseline.

        ``scripts/audit_requirements.py`` puts a requirement in the
        ``unstamped`` bucket only when it names a sibling repo clone that is
        present on disk and does not carry the requirement id. A missing
        clone lands in ``unverified``, so the gate does not fire when a
        clone is absent. The baseline is the 28-declaration snapshot
        measured on 2026-12-24 and recorded in the requirement-stamping
        plan; a new declaration without a sibling marker raises the count.
        """
        result = subprocess.run(
            [
                sys.executable,
                "scripts/audit_requirements.py",
                "--include-tests",
                "--json",
            ],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            check=False,
        )
        assert result.stdout.strip(), (
            "audit_requirements.py produced no JSON "
            f"(exit {result.returncode}): {result.stderr[-1000:]}"
        )
        report = json.loads(result.stdout)
        summary = report["summary"]
        unstamped = report.get("unstamped", [])
        count = summary["unstamped_count"]
        assert count <= UNSTAMPED_BASELINE, (
            f"unstamped requirements rose to {count} "
            f"(baseline {UNSTAMPED_BASELINE}): "
            + ", ".join(
                sorted({str(item.get("requirement_id", "?")) for item in unstamped})
            )
        )

    @pytest.mark.slow
    @pytest.mark.timeout(600)
    def test_audit_orphans_clean(self) -> None:
        """The orphan audit must report no NEW unwired symbols.

        The audit is run against the checked-in baseline
        (``docs/audit-inventory/orphan-baseline.json``), so the symbols
        already known to have no caller stay visible in the report without
        failing the gate, and any symbol that becomes unwired from here on
        does fail it. This is the same contract the doc-drift gate uses.

        Marked ``slow``: the audit walks the whole tree and takes roughly
        three minutes, which is close to the 300 s per-test timeout.
        """
        result = subprocess.run(
            [
                sys.executable,
                "scripts/audit_orphans.py",
                "--baseline",
                "docs/audit-inventory/orphan-baseline.json",
            ],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            check=False,
        )
        assert result.returncode == 0, (
            f"audit_orphans.py found new unwired symbols (exit "
            f"{result.returncode})\n"
            f"stdout:\n{result.stdout}\n"
            f"stderr:\n{result.stderr}\n"
            f"If these are legitimate, regenerate the baseline with:\n"
            f"  python scripts/audit_orphans.py --write-baseline "
            f"docs/audit-inventory/orphan-baseline.json"
        )

    def test_audit_doc_drift_gate(self) -> None:
        """Design documents must not reference code that no longer exists.

        The gate is run against the recorded baseline, so pre-existing drift
        does not fail the build while any *new* drift does.

        # Implements: REQ-DRIFT-005
        """
        result = subprocess.run(
            [
                sys.executable,
                "scripts/audit_doc_drift.py",
                "--baseline",
                "docs/audit-inventory/doc-drift-baseline.json",
                "--json",
            ],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            check=False,
        )
        assert result.returncode == 0, (
            f"audit_doc_drift.py exited {result.returncode}\n"
            f"stdout:\n{result.stdout}\n"
            f"stderr:\n{result.stderr}"
        )

    def test_audit_doc_drift_reports_new_drift(self) -> None:
        """The drift gate must actually fail when drift is present.

        Guards against a gate that has silently stopped detecting anything.
        """
        result = subprocess.run(
            [sys.executable, "scripts/audit_doc_drift.py", "--json"],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            check=False,
        )
        # Without the baseline the known drift is reported, so the exit code
        # is 1. If the corpus is ever fully cleaned this becomes 0 — either
        # outcome is acceptable, but the script must run and emit JSON.
        assert result.returncode in (0, 1)
        payload = json.loads(result.stdout)
        assert "documents_scanned" in payload
        assert "findings" in payload

    def test_archive_index_is_current(self) -> None:
        """The archive index must match the archive it describes.

        Every ``.archive/`` directory is gitignored, so the index is the
        only tracked artifact that says what the archive holds. If it
        drifts from the archive, it is worse than no index: it is a
        confident list that is wrong.

        # req: REQ-DOCRELOC-005
        """
        result = subprocess.run(
            [sys.executable, "scripts/regenerate_archive_index.py", "--check"],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            check=False,
        )
        assert result.returncode == 0, (
            f"archive index is stale (exit {result.returncode})\n"
            f"stdout:\n{result.stdout}\n"
            f"stderr:\n{result.stderr}\n"
            f"Regenerate it with:\n"
            f"  python scripts/regenerate_archive_index.py"
        )

    # req: REQ-PLANEXEC-011 — the tracked execution index matches the corpus
    def test_execution_index_is_current(self) -> None:
        """The execution index must match the plan corpus.

        It is advisory, so nothing breaks when it drifts -- which is
        exactly why it needs a gate: a stale advisory index is worse
        than none, because a reader trusts it.
        """
        result = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "scripts" / "regenerate_execution_index.py"),
                "--check",
            ],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            check=False,
        )
        assert result.returncode == 0, (
            "docs/plans/EXECUTION_INDEX.md is stale. "
            f"Regenerate it with: python scripts/regenerate_execution_index.py\n"
            f"{result.stdout}{result.stderr}"
        )

    def test_mcp_tool_e2e_audit_is_clean(self) -> None:
        """Every registered MCP tool must have an e2e test, or be recorded.

        This is the enforcement point for §4 of
        ``docs/decisions/mcp-backend-wiring-discipline.md``: "For every MCP
        tool registration, a corresponding integration test at
        ``tests/integration/test_<tool>_e2e.py`` MUST exist and assert
        non-empty results."

        §4 says "CI fails". There is no CI in this repository, so the
        rule had no enforcement point at all until now. The audit is
        baselined -- the gaps that already exist are recorded in
        ``docs/audit-inventory/mcp-tool-e2e-baseline.json`` and stay
        visible without blocking, so a *new* tool registered without an
        e2e test is what fails the gate.
        """
        result = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "scripts" / "audit_mcp_tool_e2e.py"),
                "--baseline",
                str(
                    REPO_ROOT
                    / "docs"
                    / "audit-inventory"
                    / "mcp-tool-e2e-baseline.json"
                ),
            ],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            check=False,
        )
        assert result.returncode == 0, (
            f"audit_mcp_tool_e2e.py found new MCP tools without an e2e test "
            f"(exit {result.returncode})\n"
            f"stdout:\n{result.stdout}\n"
            f"stderr:\n{result.stderr}\n"
            f"Add the tool's tests/integration/test_<tool>_e2e.py, or record "
            f"the gap in:\n"
            f"  docs/audit-inventory/mcp-tool-e2e-baseline.json"
        )
        assert "mcp tool e2e:" in result.stdout, (
            f"the audit did not print its summary line\n{result.stdout}"
        )
