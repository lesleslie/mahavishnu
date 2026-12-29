"""Tests for scripts/audit_scapy_enrichment.py — the scapy wiring gate.

The feature-tracking record for ``scapy-mcp-enrichment`` used to answer
"is the enrichment wired yet?" in prose, and the prose drifted: it still
named a call site the code had replaced and cited plan lines that had
moved. This audit is the mechanical replacement, so these tests hold it
to two properties:

* it can say **wired** — the whole three-repository chain is in place;
* it says **built** — and names exactly which surface is missing —
  when it is not.

A gate that can never go green is not a gate, and a gate that cannot
name the missing piece is not an audit. Both halves are asserted here
against a synthetic three-repository tree, so the test does not depend
on what any sibling repository happens to contain today.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from scripts.audit_scapy_enrichment import (
    CONSUMER_REPO,
    KIND_FILE,
    KIND_GLOB,
    KIND_MANIFEST,
    KIND_SEARCH,
    SURFACES,
    Surface,
    _check_file,
    _check_glob,
    _check_manifest,
    _check_search,
    _main_checkout,
    _markers_present,
    _resolve_repo,
    _state,
    load_baseline,
    main,
    render_baseline,
)

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.unit

#: A fictional name for the synthetic consumer repository. The real one
#: is a proprietary project, so the script finds its checkout by
#: property from the per-machine catalog; the fixture only has to put a
#: name in the catalog and the enrichment module in the checkout.
_CONSUMER_REPO = "demo-consumer"


@pytest.fixture(autouse=True)
def _catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    """Point the per-machine catalog at the fixture consumer repository."""
    monkeypatch.setenv("BODAI_PRIVATE_REPOS", _CONSUMER_REPO)


# --------------------------------------------------------------------------
# A synthetic three-repository tree
# --------------------------------------------------------------------------

_MAHAVISHNU_FILES: dict[str, str] = {
    "docs/decisions/mcp-backend-wiring-discipline.md": (
        "### 7. Consumer-side aggregation (amended 2026-09-06)\n"
    ),
    "settings/ecosystem.yaml": "- name: scapy-mcp\n  package: scapy_mcp\n",
}

_CONSUMER_FILES: dict[str, str] = {
    "docs/decisions/0008-scapy-mcp-integration.md": (
        "| `consumer.enrichment.entities_count` | gauge |\n"
    ),
    "docs/legal/GDPR_POSTURE.md": (
        "**Position:** **The consumer is the controller.**\n"
    ),
    "docs/feature-tracking/scapy-mcp-enrichment.md": (
        "Demonstrable by `python scripts/audit_scapy_enrichment.py --strict`\n"
    ),
    f"{_CONSUMER_REPO}/graph_enrichment.py": (
        "class EnrichmentProvider(ABC):\n"
        "    def enrich_batch(self, edges):\n"
        "        ...\n"
        "\n"
        "def get_provider(name):\n"
        "    ...\n"
        "\n"
        '    model_config = ConfigDict(extra="forbid")\n'
    ),
    f"{_CONSUMER_REPO}/scapy_provider.py": (
        "class ScapyMcpEnrichmentProvider(EnrichmentProvider):\n"
        "    async def _call(self):\n"
        '        return await self._client.call("dissect_bytes")\n'
    ),
    f"{_CONSUMER_REPO}/enrichment_feed.py": (
        "entities_count: int = 0\n"
        'last_updated_timestamp: str = ""\n'
        "errors_total: int = 0\n"
        "cycles_total: int = 0\n"
        "wire_format_violation_total: int = 0\n"
    ),
    f"{_CONSUMER_REPO}/cli.py": (
        "def doctor(enrichment: bool = False):\n"
        "    '''Report the --enrichment feed state.'''\n"
        "    ...\n"
    ),
    "tests/integration/test_enrichment.py": "def test_enrich():\n    ...\n",
    f"proto/{_CONSUMER_REPO}.proto": (
        "message GraphEdge {\n}\nmessage HeuristicEvent {\n}\n"
    ),
}

_SCAPY_MCP_FILES: dict[str, str] = {
    "scapy_mcp/tools/dissect.py": "def dissect_bytes(data: str) -> dict:\n    ...\n",
}


def _write_tree(root: Path, files: dict[str, str]) -> None:
    """Write a mapping of relative path to content under ``root``."""
    for relative, body in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")


def _build_fleet(root: Path, *, complete: bool = True) -> Path:
    """Build a synthetic mahavishnu checkout with its two siblings.

    ``root`` becomes ``<tmp>/mahavishnu``, and the siblings land next
    to it, which is the layout the audit resolves. When ``complete`` is
    false the consumer client provider is left out, so the audit has
    exactly one missing surface to name.
    """
    mahavishnu = root / "mahavishnu"
    mahavishnu.mkdir(parents=True, exist_ok=True)
    (mahavishnu / ".git").mkdir(exist_ok=True)
    _write_tree(mahavishnu, _MAHAVISHNU_FILES)

    consumer = root / _CONSUMER_REPO
    consumer.mkdir(parents=True, exist_ok=True)
    consumer_files = dict(_CONSUMER_FILES)
    if not complete:
        consumer_files.pop(f"{_CONSUMER_REPO}/scapy_provider.py")
    _write_tree(consumer, consumer_files)

    scapy_mcp = root / "scapy-mcp"
    scapy_mcp.mkdir(parents=True, exist_ok=True)
    _write_tree(scapy_mcp, _SCAPY_MCP_FILES)

    return mahavishnu


# --------------------------------------------------------------------------
# Locating the repositories
# --------------------------------------------------------------------------


def test_main_checkout_of_a_plain_clone_is_itself(tmp_path: Path) -> None:
    """A normal checkout is its own main checkout."""
    (tmp_path / ".git").mkdir()
    assert _main_checkout(tmp_path) == tmp_path


def test_main_checkout_of_a_worktree_climbs_to_the_main_checkout(
    tmp_path: Path,
) -> None:
    """A worktree's ``.git`` is a file, and the siblings live next to the main checkout.

    The worktree's own parent directory holds other worktrees, not the
    sibling repositories. Reading the ``gitdir:`` pointer is what puts
    the audit back where the siblings are.
    """
    main_checkout = tmp_path / "Projects" / "mahavishnu"
    worktree = main_checkout / ".git" / "worktrees" / "wt-123"
    worktree.mkdir(parents=True)
    (worktree / ".git").write_text(f"gitdir: {worktree}\n", encoding="utf-8")
    assert _main_checkout(worktree) == main_checkout


def test_resolve_repo_finds_a_sibling_of_the_main_checkout(tmp_path: Path) -> None:
    """The sibling is looked for next to the main checkout, not the worktree."""
    main_checkout = tmp_path / "Projects" / "mahavishnu"
    worktree = main_checkout / ".git" / "worktrees" / "wt-123"
    worktree.mkdir(parents=True)
    (worktree / ".git").write_text(f"gitdir: {worktree}\n", encoding="utf-8")
    package = tmp_path / "Projects" / _CONSUMER_REPO / _CONSUMER_REPO
    package.mkdir(parents=True)
    (package / "graph_enrichment.py").write_text("", encoding="utf-8")

    resolved = _resolve_repo(CONSUMER_REPO, worktree, {})
    assert resolved == tmp_path / "Projects" / _CONSUMER_REPO


def test_resolve_repo_prefers_an_explicit_mapping(tmp_path: Path) -> None:
    """An explicit ``--external-repo`` mapping wins over sibling discovery."""
    elsewhere = tmp_path / "elsewhere" / _CONSUMER_REPO
    elsewhere.mkdir(parents=True)
    resolved = _resolve_repo(CONSUMER_REPO, tmp_path, {CONSUMER_REPO: elsewhere})
    assert resolved == elsewhere


def test_resolve_repo_reports_a_missing_clone_as_none(tmp_path: Path) -> None:
    """A repository that is not cloned here cannot be judged."""
    assert _resolve_repo(CONSUMER_REPO, tmp_path, {}) is None


def test_resolve_repo_finds_the_consumer_by_property(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The consumer checkout is the catalog repository carrying the module.

    A catalog repository whose checkout does not carry the enrichment
    module is not the consumer, so the audit never guesses by name.
    """
    monkeypatch.setenv("BODAI_PRIVATE_REPOS", f"other-private\n{_CONSUMER_REPO}")
    root = tmp_path / "mahavishnu"
    (root / ".git").mkdir(parents=True)
    (tmp_path / "other-private").mkdir()
    package = tmp_path / _CONSUMER_REPO / _CONSUMER_REPO
    package.mkdir(parents=True)
    (package / "graph_enrichment.py").write_text("", encoding="utf-8")

    assert _resolve_repo(CONSUMER_REPO, root, {}) == tmp_path / _CONSUMER_REPO


def test_resolve_repo_ignores_a_catalog_repo_without_the_module(
    tmp_path: Path,
) -> None:
    """A catalog name whose checkout lacks the module is not the consumer."""
    root = tmp_path / "mahavishnu"
    (root / ".git").mkdir(parents=True)
    (tmp_path / _CONSUMER_REPO).mkdir()

    assert _resolve_repo(CONSUMER_REPO, root, {}) is None


# --------------------------------------------------------------------------
# The surface checks
# --------------------------------------------------------------------------


def test_markers_present_reports_the_missing_marker() -> None:
    """A missing marker is named, so the report says what to look for."""
    ok, line, missing = _markers_present("alpha\n", (r"beta",))
    assert ok is False
    assert missing == "beta"
    assert line == 0


def test_markers_present_locates_the_last_marker() -> None:
    """The line number points at the marker the reader has to open."""
    ok, line, _missing = _markers_present("alpha\nbeta\n", (r"alpha", r"beta"))
    assert ok is True
    assert line == 2


def test_markers_present_accepts_a_surface_with_no_markers() -> None:
    """A glob surface is present wherever the file is found."""
    ok, line, _missing = _markers_present("", ())
    assert ok is True
    assert line == 1


def test_check_file_reports_a_present_surface(tmp_path: Path) -> None:
    """A file carrying the marker is present."""
    target = tmp_path / "module.py"
    target.write_text("class Thing(ABC):\n", encoding="utf-8")
    surface = Surface(
        id="s",
        repo="r",
        kind=KIND_FILE,
        requirement="req",
        note="note",
        paths=("module.py",),
        markers=(r"class\s+Thing\(ABC\)",),
    )
    verdict = _check_file(surface, tmp_path)
    assert verdict.status == "present"
    assert verdict.location == "r/module.py:1"


def test_check_file_reports_a_missing_file(tmp_path: Path) -> None:
    """A file that does not exist is missing, not broken."""
    surface = Surface(
        id="s",
        repo="r",
        kind=KIND_FILE,
        requirement="req",
        note="note",
        paths=("absent.py",),
        markers=("x",),
    )
    verdict = _check_file(surface, tmp_path)
    assert verdict.status == "missing_file"
    assert verdict.failing is True


def test_check_file_reports_a_missing_marker(tmp_path: Path) -> None:
    """A file that exists but does not carry the shape is missing."""
    target = tmp_path / "module.py"
    target.write_text("class Other:\n", encoding="utf-8")
    surface = Surface(
        id="s",
        repo="r",
        kind=KIND_FILE,
        requirement="req",
        note="note",
        paths=("module.py",),
        markers=(r"class\s+Thing\(ABC\)",),
    )
    verdict = _check_file(surface, tmp_path)
    assert verdict.status == "missing_marker"
    assert verdict.failing is True
    assert "class" in verdict.detail


def test_check_search_finds_the_file_carrying_every_marker(tmp_path: Path) -> None:
    """A search surface needs one file carrying all of its markers."""
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "one.py").write_text("alpha\n", encoding="utf-8")
    (package / "two.py").write_text("alpha\nbeta\n", encoding="utf-8")
    surface = Surface(
        id="s",
        repo="r",
        kind=KIND_SEARCH,
        requirement="req",
        note="note",
        paths=("pkg",),
        markers=("alpha", "beta"),
    )
    verdict = _check_search(surface, tmp_path)
    assert verdict.status == "present"
    assert verdict.location == "r/pkg/two.py:1"


def test_check_search_reports_a_missing_surface(tmp_path: Path) -> None:
    """No file carrying every marker is a missing surface."""
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "one.py").write_text("alpha\n", encoding="utf-8")
    surface = Surface(
        id="s",
        repo="r",
        kind=KIND_SEARCH,
        requirement="req",
        note="note",
        paths=("pkg",),
        markers=("alpha", "beta"),
    )
    verdict = _check_search(surface, tmp_path)
    assert verdict.status == "missing_surface"
    assert verdict.failing is True


def test_check_glob_matches_by_name(tmp_path: Path) -> None:
    """A glob surface is found by the file name, at any depth."""
    tests = tmp_path / "tests" / "integration"
    tests.mkdir(parents=True)
    (tests / "test_enrichment.py").write_text("x\n", encoding="utf-8")
    surface = Surface(
        id="s",
        repo="r",
        kind=KIND_GLOB,
        requirement="req",
        note="note",
        paths=("tests",),
        pattern="**/test_enrichment*.py",
    )
    verdict = _check_glob(surface, tmp_path)
    assert verdict.status == "present"


def test_check_glob_reports_a_missing_surface(tmp_path: Path) -> None:
    """No matching file name is a missing surface."""
    (tmp_path / "tests").mkdir()
    surface = Surface(
        id="s",
        repo="r",
        kind=KIND_GLOB,
        requirement="req",
        note="note",
        paths=("tests",),
        pattern="**/test_enrichment*.py",
    )
    verdict = _check_glob(surface, tmp_path)
    assert verdict.status == "missing_surface"


def test_check_manifest_skips_a_machine_without_one(tmp_path: Path) -> None:
    """A per-machine manifest that is absent is not a wiring defect."""
    surface = Surface(
        id="s",
        repo="mahavishnu",
        kind=KIND_MANIFEST,
        requirement="req",
        note="note",
        paths=("settings/ecosystem.yaml",),
        markers=(r"^\s*-\s*name:\s*scapy-mcp\s*$",),
    )
    verdict = _check_manifest(surface, tmp_path)
    assert verdict.status == "not_applicable"
    assert verdict.failing is False


def test_check_manifest_finds_the_registration(tmp_path: Path) -> None:
    """The registration in the manifest is found."""
    manifest = tmp_path / "settings" / "ecosystem.yaml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("- name: scapy-mcp\n", encoding="utf-8")
    surface = Surface(
        id="s",
        repo="mahavishnu",
        kind=KIND_MANIFEST,
        requirement="req",
        note="note",
        paths=("settings/ecosystem.yaml",),
        markers=(r"^\s*-\s*name:\s*scapy-mcp\s*$",),
    )
    verdict = _check_manifest(surface, tmp_path)
    assert verdict.status == "present"


def test_check_manifest_reports_a_manifest_without_the_entry(tmp_path: Path) -> None:
    """A manifest that exists but omits the repository is a defect."""
    manifest = tmp_path / "settings" / "ecosystem.yaml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("- name: something-else\n", encoding="utf-8")
    surface = Surface(
        id="s",
        repo="mahavishnu",
        kind=KIND_MANIFEST,
        requirement="req",
        note="note",
        paths=("settings/ecosystem.yaml",),
        markers=(r"^\s*-\s*name:\s*scapy-mcp\s*$",),
    )
    verdict = _check_manifest(surface, tmp_path)
    assert verdict.status == "missing_marker"
    assert verdict.failing is True


# --------------------------------------------------------------------------
# The state the audit reports
# --------------------------------------------------------------------------


def test_state_is_wired_when_every_surface_is_present(tmp_path: Path) -> None:
    """The complete fleet is reported as wired."""
    root = _build_fleet(tmp_path / "fleet")
    code = main(["--repo-root", str(root)])
    assert code == 0


def test_state_is_built_when_a_surface_is_missing(tmp_path: Path) -> None:
    """One absent surface makes the chain built rather than wired."""
    root = _build_fleet(tmp_path / "fleet", complete=False)
    code = main(["--repo-root", str(root)])
    assert code == 1


def test_state_is_unknown_when_a_repository_is_missing(tmp_path: Path) -> None:
    """A clone that is absent is not a state the audit will guess at."""
    root = tmp_path / "mahavishnu"
    root.mkdir()
    (root / ".git").mkdir()
    _write_tree(root, _MAHAVISHNU_FILES)
    code = main(["--repo-root", str(root)])
    assert code == 0  # the absent clones are skipped, not failed


def test_state_text_names_the_wiring_state(tmp_path: Path) -> None:
    """The report says which state it is in, in words."""
    root = _build_fleet(tmp_path / "fleet")
    assert _state(_verdicts(root)) == "wired"
    incomplete = _build_fleet(tmp_path / "fleet2", complete=False)
    assert _state(_verdicts(incomplete)) == "built"


def _verdicts(root: Path) -> list:
    """Return the audit's verdicts for a repository root."""
    from scripts.audit_scapy_enrichment import _check_surface

    return [_check_surface(surface, root, {}) for surface in SURFACES]


# --------------------------------------------------------------------------
# The baseline, the exit codes, and the machine-readable form
# --------------------------------------------------------------------------


def test_a_baseline_swallows_a_known_gap(tmp_path: Path) -> None:
    """A known gap does not fail the run; a new one does."""
    root = _build_fleet(tmp_path / "fleet", complete=False)
    baseline = tmp_path / "baseline.json"
    baseline.write_text(
        json.dumps({"findings": [{"key": "enrichment-client-provider"}]}),
        encoding="utf-8",
    )
    assert main(["--repo-root", str(root), "--baseline", str(baseline)]) == 0


def test_a_baseline_does_not_swallow_a_new_gap(tmp_path: Path) -> None:
    """A baseline that names one gap does not excuse another."""
    root = _build_fleet(tmp_path / "fleet", complete=False)
    baseline = tmp_path / "baseline.json"
    baseline.write_text(
        json.dumps({"findings": [{"key": "wire-format-guard"}]}),
        encoding="utf-8",
    )
    assert main(["--repo-root", str(root), "--baseline", str(baseline)]) == 1


def test_strict_ignores_the_baseline(tmp_path: Path) -> None:
    """``--strict`` answers "is it wired yet?", whatever the baseline says."""
    root = _build_fleet(tmp_path / "fleet", complete=False)
    baseline = tmp_path / "baseline.json"
    baseline.write_text(
        json.dumps({"findings": [{"key": "enrichment-client-provider"}]}),
        encoding="utf-8",
    )
    assert main(["--repo-root", str(root), "--baseline", str(baseline)]) == 0
    assert (
        main(["--repo-root", str(root), "--baseline", str(baseline), "--strict"]) == 1
    )


def test_write_baseline_records_the_current_gaps(tmp_path: Path) -> None:
    """The written baseline names the gap that is actually there."""
    root = _build_fleet(tmp_path / "fleet", complete=False)
    baseline = tmp_path / "baseline.json"
    assert main(["--repo-root", str(root), "--write-baseline", str(baseline)]) == 0
    payload = json.loads(baseline.read_text(encoding="utf-8"))
    keys = {entry["key"] for entry in payload["findings"]}
    assert "enrichment-client-provider" in keys


def test_render_baseline_round_trips_through_load_baseline(tmp_path: Path) -> None:
    """A rendered baseline reads back as the same set of keys."""
    root = _build_fleet(tmp_path / "fleet", complete=False)
    baseline = tmp_path / "baseline.json"
    main(["--repo-root", str(root), "--write-baseline", str(baseline)])
    keys = load_baseline(baseline)
    assert "enrichment-client-provider" in keys


def test_render_baseline_records_the_clause_each_gap_comes_from(
    tmp_path: Path,
) -> None:
    """A baseline entry says which gap, and which clause it comes from.

    The clause is what makes the baseline readable six months later:
    the key says *what* is missing, the requirement says *why it was
    ever supposed to be there*.
    """
    root = _build_fleet(tmp_path / "fleet", complete=False)
    payload = json.loads(render_baseline(_verdicts(root)))
    entry = next(
        item
        for item in payload["findings"]
        if item["key"] == "enrichment-client-provider"
    )
    assert entry["repo"] == CONSUMER_REPO
    assert entry["status"] == "missing_surface"
    assert entry["requirement"]


def test_render_baseline_of_a_complete_fleet_is_empty(tmp_path: Path) -> None:
    """Nothing missing means nothing to baseline."""
    root = _build_fleet(tmp_path / "fleet")
    baseline = tmp_path / "baseline.json"
    main(["--repo-root", str(root), "--write-baseline", str(baseline)])
    assert json.loads(baseline.read_text(encoding="utf-8"))["findings"] == []


def test_json_output_names_the_state_and_the_surfaces(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The machine-readable form carries the state and every surface."""
    root = _build_fleet(tmp_path / "fleet", complete=False)
    main(["--repo-root", str(root), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["state"] == "built"
    missing = [s for s in payload["surfaces"] if s["status"] != "present"]
    assert [s["id"] for s in missing] == ["enrichment-client-provider"]


def test_an_unreadable_root_is_a_scan_error(tmp_path: Path) -> None:
    """A root that is not a directory is exit 2, not a crash."""
    assert main(["--repo-root", str(tmp_path / "absent")]) == 2


def test_a_malformed_external_repo_argument_is_rejected(tmp_path: Path) -> None:
    """``--external-repo`` needs ``NAME=PATH``."""
    assert main(["--external-repo", CONSUMER_REPO]) == 2
