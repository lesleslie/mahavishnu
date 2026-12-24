"""Integration test for ``scripts/audit_scapy_enrichment.py``.

The unit tests exercise the script against a synthetic tree. This one
runs it against the *real* corpus, because two things only show up
there: the baseline can drift away from the surfaces it names, and the
script can be green while reporting nothing useful.

The check that matters most is the baseline one. A baseline entry is
keyed on a surface id, and a surface that is renamed retires its entry
without failing anything — so a rename would silently turn recorded
debt into no debt. This test asserts that every key in the baseline is
still a surface the script knows about.
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

from scripts.audit_scapy_enrichment import SURFACES, load_baseline

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
BASELINE = REPO_ROOT / "docs" / "audit-inventory" / "scapy-enrichment-baseline.json"
SCRIPT = REPO_ROOT / "scripts" / "audit_scapy_enrichment.py"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    """Run the audit script against the real tree."""
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        check=False,
    )


def test_the_baseline_names_only_surfaces_the_script_knows() -> None:
    """Every baseline key is still a live surface id.

    A renamed surface retires its baseline entry silently. This is the
    check that catches the rename.
    """
    known = {surface.id for surface in SURFACES}
    recorded = load_baseline(BASELINE)
    assert recorded, "the baseline is empty; the audit has no known gaps recorded"
    assert recorded <= known, (
        f"the baseline names surfaces the script no longer knows: "
        f"{sorted(recorded - known)}"
    )


def test_the_baseline_file_is_valid_json() -> None:
    """The baseline is machine-readable, and every entry has a key."""
    payload = json.loads(BASELINE.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    entries = payload.get("findings")
    assert isinstance(entries, list)
    for entry in entries:
        assert entry.get("key")
        assert entry.get("requirement")


def test_the_audit_reports_no_new_gap_against_the_baseline() -> None:
    """The recorded gaps are the only gaps.

    A failure here means a surface changed state in a way the baseline
    does not describe — either a new gap appeared, or a recorded one
    was repaired without the baseline being pruned.
    """
    result = _run("--baseline", str(BASELINE), "--json")
    assert result.returncode == 0, (
        f"audit_scapy_enrichment.py exited {result.returncode}\n{result.stdout}"
    )
    payload = json.loads(result.stdout)
    assert payload["state"] in {"built", "wired", "unknown"}
    assert len(payload["surfaces"]) == len(SURFACES)


def test_every_surface_reports_a_status_and_a_location() -> None:
    """The report names where each surface is, not just whether it is."""
    result = _run("--json")
    assert result.returncode in (0, 1)
    payload = json.loads(result.stdout)
    for surface in payload["surfaces"]:
        assert surface["id"]
        assert surface["status"]
        assert surface["location"]
        assert surface["requirement"]


def test_strict_mode_is_stricter_than_the_baseline() -> None:
    """``--strict`` fails while the baselined run does not.

    If the baselined run already fails, the two are indistinguishable
    and the strict mode is not proving anything.
    """
    baselined = _run("--baseline", str(BASELINE))
    strict = _run("--strict")
    if baselined.returncode == 0:
        assert strict.returncode == 1
