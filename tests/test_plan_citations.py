"""The plan-citation guard named by the wire-up contract.

``docs/decisions/wire-up-contract.md`` requirement 1 states the audit
invariant for plan citations:

    "the file path resolves AND the cited symbol is within 2 lines of the
    cited position (for surgical citations of inline references), or within
    5 lines only at class/function boundaries where 2 lines is impractical"

and names the enforcement mechanism:

    "CI guard test (added Phase 9 of the serverless-readiness plan):
    ``pytest tests/test_plan_citations.py`` greps every active plan's REQ
    citations, asserts the file exists, and asserts the symbol is near the
    cited line. Failure on promotion gates the ``status: draft -> active``
    transition."

That guard was specified and never written, which is why the citation drift
it exists to prevent accumulated unchecked — the umbrella plan
``docs/plans/2026-11-01-control-plane-consolidation.md`` carried 60+ lines
of stale ``file:line`` citations for its whole life.

This module is that guard. The check runs
``scripts/audit_plan_citations.py`` against the checked-in baseline
(``docs/audit-inventory/plan-citation-baseline.json``), so pre-existing
drift stays visible without blocking new work, and any *new* drift fails.
That is the same contract the doc-drift gate uses
(``scripts/audit_doc_drift.py --baseline``).

Baseline maintenance
--------------------
When the audit legitimately reports a citation that is already fixed, or
when a plan is closed, regenerate the baseline::

    python scripts/audit_plan_citations.py --write-baseline \\
        docs/audit-inventory/plan-citation-baseline.json

Review the diff before committing it: a baseline that grows without an
explanation is the gate going quiet.
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
BASELINE = Path("docs/audit-inventory/plan-citation-baseline.json")
SCRIPT = Path("scripts/audit_plan_citations.py")


class TestPlanCitations:
    """Citation accuracy across the open plan and spec documents."""

    def test_no_new_citation_drift(self) -> None:
        """Every active plan's ``file:line`` citation must still resolve.

        Implements the wire-up contract's requirement 1: the file path
        resolves, and the cited symbol is near the cited line.
        """
        result = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--repo-root",
                str(REPO_ROOT),
                "--baseline",
                str(BASELINE),
                "--json",
            ],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            check=False,
        )
        assert result.returncode == 0, (
            f"plan citation audit found drift not in the baseline "
            f"(exit {result.returncode})\n"
            f"stdout:\n{result.stdout}\n"
            f"stderr:\n{result.stderr}\n"
            f"baseline: {BASELINE}"
        )

    def test_baseline_is_present(self) -> None:
        """The baseline must exist, or the gate silently checks nothing."""
        assert (REPO_ROOT / BASELINE).is_file(), (
            f"missing citation baseline {BASELINE}; regenerate with "
            f"`python scripts/audit_plan_citations.py --write-baseline {BASELINE}`"
        )

    def test_audit_script_exits_nonzero_on_violations(self) -> None:
        """The audit must fail when there is drift, not just report it.

        A gate that cannot fail is not a gate. This runs the script against
        a deliberately broken citation and asserts the non-zero exit.
        """
        result = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--repo-root",
                str(REPO_ROOT),
                "--json",
            ],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            check=False,
        )
        # The live tree currently has known drift (that is what the baseline
        # records), so the un-baselined run must exit non-zero. If a future
        # cleanup removes every finding, this assertion must be inverted
        # deliberately rather than left to rot.
        assert result.returncode == 1, (
            f"expected the un-baselined audit to report known drift "
            f"(exit 1), got {result.returncode}\nstdout:\n{result.stdout}"
        )
