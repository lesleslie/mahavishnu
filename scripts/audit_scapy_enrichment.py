#!/usr/bin/env python3
"""Audit the scapy-mcp enrichment wiring across the three-repository feature.

ADR 0016 (``docs/adr/0016-scapy-mcp-integration.md``) specifies the
scapy-mcp enrichment integration for Flowscape, and the specification is
complete through rev 4. The *wiring* is not. The feature-tracking record
answered "is it wired yet?" in prose, which drifts; this audit answers it
mechanically.

Every entry in :data:`SURFACES` is one thing the wiring depends on, and
each one names the clause it comes from: a numbered item in the ADR 0016
review's "Recommended path forward" list
(``docs/adr/0016-multi-agent-review.md``), the wiring-discipline
policy's consumer-side section
(``docs/decisions/mcp-backend-wiring-discipline.md`` §7), or the
wire-up contract's feature-state rule
(``docs/decisions/wire-up-contract.md`` §4).

This is a **wiring audit, not a behaviour test**. It reports whether a
surface *exists* in the repository that owns it. The feature's
behavioural smoke check — an enrichment round-trip against a mock
scapy-mcp server — stays in Flowscape's own integration suite, because
that is where the code under test lives. This audit answers the
question the integration suite cannot answer from inside Flowscape:
whether the whole three-repository chain is in place.

Usage::

    python scripts/audit_scapy_enrichment.py
    python scripts/audit_scapy_enrichment.py --strict
    python scripts/audit_scapy_enrichment.py --json
    python scripts/audit_scapy_enrichment.py \\
        --external-repo flowscape=/Users/les/Projects/flowscape

Exit codes: 0 clean (or every finding is already baselined), 1 findings
beyond the baseline, 2 the scan could not run.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Final

# req: REQ-SCAPYENRICH-001 — the enrichment wiring is auditable.
REPO_ROOT: Final[Path] = Path(__file__).resolve().parent.parent

#: The repository that owns this script. Its surfaces resolve against
#: ``REPO_ROOT``; every other repository is a sibling checkout.
SELF_REPO: Final[str] = "mahavishnu"

#: The statuses that mean "this surface is not in place".
FAILING_STATUSES: Final[frozenset[str]] = frozenset(
    {"missing_file", "missing_marker", "missing_surface"}
)

#: The statuses that mean "this audit cannot judge the surface here",
#: and therefore do not fail the run.
SKIPPABLE_STATUSES: Final[frozenset[str]] = frozenset({"repo_absent", "not_applicable"})

#: The kinds of surface check, and what each one means.
KIND_FILE: Final[str] = "file"
#: One known path. When several are given, the first that exists is the
#: subject and the rest are alternatives (a live manifest, or its
#: tracked template).
KIND_SEARCH: Final[str] = "search"
#: Recursively scan a directory for the first file carrying every marker.
KIND_GLOB: Final[str] = "glob"
#: A file whose absence is not a defect (a per-machine manifest).
KIND_MANIFEST: Final[str] = "manifest"


@dataclass(frozen=True)
class Surface:
    """One thing the enrichment wiring depends on.

    Attributes:
        id: Stable slug. The baseline keys on this, so renaming a
            surface retires its baseline entry.
        repo: The repository that owns the surface.
        kind: One of :data:`KIND_FILE`, :data:`KIND_SEARCH`,
            :data:`KIND_GLOB`, :data:`KIND_MANIFEST`.
        requirement: The clause the surface comes from.
        note: What the surface is, in the reader's terms.
        paths: Repository-relative paths. For :data:`KIND_FILE` and
            :data:`KIND_MANIFEST`, the first that exists is the subject.
            For :data:`KIND_SEARCH`, the single directory to scan. For
            :data:`KIND_GLOB`, the single directory to glob within.
        markers: Regular expressions that must ALL be found in the
            subject file.
        pattern: The glob pattern, for :data:`KIND_GLOB`.
    """

    id: str
    repo: str
    kind: str
    requirement: str
    note: str
    paths: tuple[str, ...] = ()
    markers: tuple[str, ...] = ()
    pattern: str = ""


@dataclass(frozen=True)
class Verdict:
    """The audit's finding about one surface."""

    surface: Surface
    status: str
    location: str
    detail: str

    @property
    def failing(self) -> bool:
        """True when this verdict should fail the run."""
        return self.status in FAILING_STATUSES


#: The surfaces the enrichment wiring depends on, in the order a reader
#: should meet them: the mahavishnu-side record, then Flowscape's
#: implementation, then the scapy-mcp server it calls.
SURFACES: Final[tuple[Surface, ...]] = (
    # -- mahavishnu: the decision, the policy, the record --------------
    Surface(
        id="adr-0016-feed-contract",
        repo=SELF_REPO,
        kind=KIND_FILE,
        requirement="ADR 0016 §'Required feed observability metrics'",
        note="the four mandatory feed signals are specified",
        paths=("docs/adr/0016-scapy-mcp-integration.md",),
        markers=(r"flowscape\.enrichment\.entities_count",),
    ),
    Surface(
        id="wiring-policy-consumer-side",
        repo=SELF_REPO,
        kind=KIND_FILE,
        requirement="ADR 0016 review L1 B4",
        note="the consumer-side aggregation amendment is in force",
        paths=("docs/decisions/mcp-backend-wiring-discipline.md",),
        markers=(r"###\s*7\.\s*Consumer-side aggregation",),
    ),
    Surface(
        id="gdpr-posture",
        repo=SELF_REPO,
        kind=KIND_FILE,
        requirement="ADR 0016 review L4 B5 / CB-3",
        note="the GDPR posture document exists and takes a position",
        paths=("docs/legal/GDPR_POSTURE.md",),
        markers=(r"Flowscape is the controller",),
    ),
    Surface(
        id="feature-tracking-record",
        repo=SELF_REPO,
        kind=KIND_FILE,
        requirement="wire-up-contract §4",
        note=("the canonical feature record names this audit as its end-to-end check"),
        paths=("docs/feature-tracking/scapy-mcp-enrichment.md",),
        markers=(r"audit_scapy_enrichment\.py",),
    ),
    Surface(
        id="ecosystem-registration",
        repo=SELF_REPO,
        kind=KIND_MANIFEST,
        requirement="wiring-discipline §7.1",
        note="scapy-mcp is registered in the ecosystem manifest",
        paths=("settings/ecosystem.yaml",),
        markers=(r"^\s*-\s*name:\s*scapy-mcp\s*$",),
    ),
    # -- flowscape: the consumer -----------------------------------------
    Surface(
        id="enrichment-provider-abc",
        repo="flowscape",
        kind=KIND_FILE,
        requirement="ADR 0016 review L3 B2",
        note="the enrichment provider is an ABC, not a Protocol",
        paths=("flowscape/graph_enrichment.py",),
        markers=(r"class\s+EnrichmentProvider\(ABC\)",),
    ),
    Surface(
        id="enrichment-registry-name-driven",
        repo="flowscape",
        kind=KIND_FILE,
        requirement="ADR 0016 review L3 B1",
        note="provider lookup is name-driven, with no default() classmethod",
        paths=("flowscape/graph_enrichment.py",),
        markers=(r"def\s+get_provider\(",),
    ),
    Surface(
        id="enrichment-metadata-forbid",
        repo="flowscape",
        kind=KIND_FILE,
        requirement="ADR 0016 review L2 I-3.5",
        note="the enrichment payload forbids extra fields",
        paths=("flowscape/graph_enrichment.py",),
        markers=(r'extra="forbid"',),
    ),
    Surface(
        id="enrichment-batch-interface",
        repo="flowscape",
        kind=KIND_FILE,
        requirement="ADR 0016 review CB-2",
        note="enrichment is called once per tick, over the whole edge batch",
        paths=("flowscape/graph_enrichment.py",),
        markers=(r"def\s+enrich_batch\(",),
    ),
    Surface(
        id="enrichment-client-provider",
        repo="flowscape",
        kind=KIND_SEARCH,
        requirement="ADR 0016 §'Architecture'",
        note=("a provider that reaches scapy-mcp through dissect_bytes exists"),
        paths=("flowscape",),
        markers=(r"EnrichmentProvider", r"dissect_bytes"),
    ),
    Surface(
        id="enrichment-feed-signals",
        repo="flowscape",
        kind=KIND_SEARCH,
        requirement="wiring-discipline §7.2 / ADR 0016 review L1 B1",
        note=(
            "the four mandatory feed signals are exposed: entities_count, "
            "last_updated_timestamp, errors_total, cycles_total"
        ),
        paths=("flowscape",),
        markers=(
            r"entities_count",
            r"last_updated_timestamp",
            r"errors_total",
            r"cycles_total",
        ),
    ),
    Surface(
        id="doctor-enrichment-envelope",
        repo="flowscape",
        kind=KIND_SEARCH,
        requirement="wiring-discipline §7.3 / ADR 0016 review L5 B-Op4",
        note="flowscape doctor --enrichment reports the consumer-side feed",
        paths=("flowscape",),
        markers=(r"--enrichment", r"doctor"),
    ),
    Surface(
        id="wire-format-guard",
        repo="flowscape",
        kind=KIND_SEARCH,
        requirement="ADR 0016 review L5 B-Op6",
        note=(
            "the runtime guard counts a hook return value that carries a "
            "payload-bearing field name"
        ),
        paths=("flowscape",),
        markers=(r"wire_format_violation",),
    ),
    Surface(
        id="enrichment-integration-test",
        repo="flowscape",
        kind=KIND_GLOB,
        requirement="wiring-discipline §7.5",
        note="the enrichment integration test exists",
        paths=("tests",),
        pattern="**/test_enrichment*.py",
    ),
    Surface(
        id="proto-graph-edge",
        repo="flowscape",
        kind=KIND_FILE,
        requirement="ADR 0016 review CB-5",
        note="the proto defines the GraphEdge message",
        paths=("proto/flowscape.proto",),
        markers=(r"message\s+GraphEdge\b",),
    ),
    Surface(
        id="proto-heuristic-event",
        repo="flowscape",
        kind=KIND_FILE,
        requirement="ADR 0016 review CB-5",
        note="the proto defines the HeuristicEvent message",
        paths=("proto/flowscape.proto",),
        markers=(r"message\s+HeuristicEvent\b",),
    ),
    # -- scapy-mcp: the provider being called -----------------------------
    Surface(
        id="scapy-mcp-dissect-entrypoint",
        repo="scapy-mcp",
        kind=KIND_FILE,
        requirement="ADR 0016 §'Architecture' (sole entry point)",
        note="scapy-mcp serves dissect_bytes",
        paths=("scapy_mcp/tools/dissect.py",),
        markers=(r"def\s+dissect_bytes\(",),
    ),
)


def _main_checkout(root: Path) -> Path:
    """Return the main checkout that owns ``root``.

    A git worktree's ``.git`` is a *file* pointing into the main
    checkout's ``.git/worktrees/<name>`` directory. The sibling
    repositories live next to that main checkout, not next to the
    worktree — so an audit run from ``.../worktrees/mahavishnu/
    wt-xxxx`` has to climb back out to the main checkout before it can
    find ``~/Projects/flowscape``.
    """
    git_path = root / ".git"
    if git_path.is_dir():
        return root
    if not git_path.is_file():
        return root
    try:
        content = git_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return root
    for line in content.splitlines():
        if not line.startswith("gitdir:"):
            continue
        gitdir = Path(line.split(":", 1)[1].strip())
        parts = gitdir.resolve().parts
        # <main>/.git/worktrees/<name>  ->  <main>
        if len(parts) >= 3 and parts[-2] == "worktrees":
            return Path(*parts[:-3])
    return root


def _resolve_repo(
    repo: str,
    root: Path,
    external: dict[str, Path],
) -> Path | None:
    """Return the checkout that owns ``repo``, or ``None``.

    The owning repository is resolved in this order: the script's own
    repository, an explicit ``--external-repo`` mapping, then a sibling
    checkout of the main checkout that owns this one. ``None`` means the
    clone is missing, which is a reason to skip the surface, not to fail
    it — the same posture :mod:`scripts.audit_requirements` takes for an
    unverified sibling requirement.
    """
    if repo == SELF_REPO:
        return root
    if repo in external:
        return external[repo]
    sibling = _main_checkout(root).parent / repo
    return sibling if sibling.is_dir() else None


def _markers_present(text: str, markers: tuple[str, ...]) -> tuple[bool, int, str]:
    """Report whether every marker is in ``text``.

    Returns ``(all present, line of the last marker, first missing
    marker)``. The line is 1-based and points at the match of the last
    marker checked, so the report names a line in the file the reader
    has to open. A surface with no markers at all — a glob, where the
    name is the whole check — is present wherever it is found.
    """
    if not markers:
        return True, 1, ""
    line = 1
    for marker in markers:
        match = re.search(marker, text, re.MULTILINE)
        if match is None:
            return False, 0, marker
        line = text.count("\n", 0, match.start()) + 1
    return True, line, markers[-1]


def _check_file(surface: Surface, repo_root: Path) -> Verdict:
    """Check a surface whose path is known."""
    subject: Path | None = None
    for relative in surface.paths:
        candidate = repo_root / relative
        if candidate.is_file():
            subject = candidate
            break
    if subject is None:
        return Verdict(
            surface,
            "missing_file",
            f"{surface.repo}/{surface.paths[0]}",
            "the file does not exist",
        )
    text = subject.read_text(encoding="utf-8", errors="replace")
    ok, line, missing = _markers_present(text, surface.markers)
    if not ok:
        return Verdict(
            surface,
            "missing_marker",
            f"{surface.repo}/{surface.paths[0]}:1",
            f"the file does not contain {missing!r}",
        )
    return Verdict(
        surface,
        "present",
        f"{surface.repo}/{surface.paths[0]}:{line}",
        surface.note,
    )


def _check_manifest(surface: Surface, repo_root: Path) -> Verdict:
    """Check a surface in a per-machine file whose absence is not a defect.

    The ecosystem manifest is gitignored: it exists in the main
    checkout, not in a worktree. So this check reads the main checkout
    that owns the repository under audit.
    """
    subject = _main_checkout(repo_root) / surface.paths[0]
    if not subject.is_file():
        return Verdict(
            surface,
            "not_applicable",
            f"{surface.repo}/{surface.paths[0]}",
            "the manifest does not exist on this machine",
        )
    text = subject.read_text(encoding="utf-8", errors="replace")
    ok, line, missing = _markers_present(text, surface.markers)
    if not ok:
        return Verdict(
            surface,
            "missing_marker",
            f"{surface.repo}/{surface.paths[0]}:1",
            f"the manifest does not contain {missing!r}",
        )
    return Verdict(
        surface,
        "present",
        f"{surface.repo}/{surface.paths[0]}:{line}",
        surface.note,
    )


def _check_search(surface: Surface, repo_root: Path) -> Verdict:
    """Check a surface by scanning a directory for a file carrying it."""
    base = repo_root / surface.paths[0]
    if not base.is_dir():
        return Verdict(
            surface,
            "missing_file",
            f"{surface.repo}/{surface.paths[0]}",
            "the directory does not exist",
        )
    for candidate in sorted(base.rglob("*.py")):
        text = candidate.read_text(encoding="utf-8", errors="replace")
        ok, _line, _missing = _markers_present(text, surface.markers)
        if ok:
            relative = candidate.relative_to(repo_root)
            return Verdict(
                surface,
                "present",
                f"{surface.repo}/{relative}:1",
                surface.note,
            )
    return Verdict(
        surface,
        "missing_surface",
        f"{surface.repo}/{surface.paths[0]}",
        "no file in the directory carries the expected shape",
    )


def _check_glob(surface: Surface, repo_root: Path) -> Verdict:
    """Check a surface by finding a file whose name matches a pattern."""
    base = repo_root / surface.paths[0]
    if not base.is_dir():
        return Verdict(
            surface,
            "missing_file",
            f"{surface.repo}/{surface.paths[0]}",
            "the directory does not exist",
        )
    for candidate in sorted(base.glob(surface.pattern)):
        if not candidate.is_file():
            continue
        text = candidate.read_text(encoding="utf-8", errors="replace")
        ok, _line, _missing = _markers_present(text, surface.markers)
        if ok:
            relative = candidate.relative_to(repo_root)
            return Verdict(
                surface,
                "present",
                f"{surface.repo}/{relative}:1",
                surface.note,
            )
    return Verdict(
        surface,
        "missing_surface",
        f"{surface.repo}/{surface.paths[0]}/{surface.pattern}",
        "no file matches the pattern",
    )


def _check_surface(
    surface: Surface,
    root: Path,
    external: dict[str, Path],
) -> Verdict:
    """Return the verdict for one surface."""
    repo_root = _resolve_repo(surface.repo, root, external)
    if repo_root is None:
        return Verdict(
            surface,
            "repo_absent",
            f"{surface.repo}/",
            "the repository is not cloned here",
        )
    if surface.kind == KIND_FILE:
        return _check_file(surface, repo_root)
    if surface.kind == KIND_MANIFEST:
        return _check_manifest(surface, repo_root)
    if surface.kind == KIND_SEARCH:
        return _check_search(surface, repo_root)
    if surface.kind == KIND_GLOB:
        return _check_glob(surface, repo_root)
    return Verdict(
        surface,
        "missing_surface",
        f"{surface.repo}/",
        f"unknown surface kind {surface.kind!r}",
    )


def _key(verdict: Verdict) -> str:
    """The stable identity of a finding, for baseline matching.

    The surface id is the identity, not the status: a surface that is
    missing its file and a surface that is missing its marker are the
    same debt, and the baseline should not churn when a surface changes
    shape on its way to being present.
    """
    return verdict.surface.id


def load_baseline(path: Path) -> set[str]:
    """Read a baseline file into a set of finding keys."""
    if not path.is_file():
        return set()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return set()
    entries = payload.get("findings") if isinstance(payload, dict) else payload
    return {str(entry.get("key", "")) for entry in entries or []}


def render_baseline(verdicts: list[Verdict]) -> str:
    """Render the failing verdicts as the baseline file's JSON.

    These three options are the repo's JSON formatter's options, so a
    regeneration is a whole-file diff rather than a quiet rewrite.
    """
    payload = {
        "findings": [
            {
                "key": _key(verdict),
                "surface": verdict.surface.id,
                "repo": verdict.surface.repo,
                "requirement": verdict.surface.requirement,
                "status": verdict.status,
                "location": verdict.location,
            }
            for verdict in verdicts
            if verdict.failing
        ]
    }
    return json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def _state(verdicts: list[Verdict]) -> str:
    """Return the wiring state the verdicts describe.

    ``wired`` needs every surface in place. ``built`` means the record
    and the specification are in place but the implementation is not.
    ``unknown`` means the audit could not judge — a repository was not
    cloned — so it refuses to claim a state it has not observed.
    """
    if any(verdict.status == "repo_absent" for verdict in verdicts):
        return "unknown"
    if all(verdict.status in ("present", "not_applicable") for verdict in verdicts):
        return "wired"
    return "built"


def _report(verdicts: list[Verdict], new_keys: set[str], baselined: bool) -> None:
    """Print the census and every verdict."""
    present = sum(1 for verdict in verdicts if verdict.status == "present")
    failing = [verdict for verdict in verdicts if verdict.failing]
    known = [verdict for verdict in failing if _key(verdict) in new_keys]
    skipped = [verdict for verdict in verdicts if verdict.status in SKIPPABLE_STATUSES]

    print(f"## Scapy enrichment wiring audit — {len(verdicts)} surface(s)")
    print()
    print(f"  state: {_state(verdicts)}")
    print(f"  present: {present}   missing: {len(failing)}   skipped: {len(skipped)}")
    if baselined:
        print(f"  new beyond baseline: {len(known)}")
    print()

    for verdict in verdicts:
        if verdict.status == "present":
            marker = "ok  "
        elif verdict.status in SKIPPABLE_STATUSES:
            marker = "skip"
        elif _key(verdict) in new_keys:
            marker = "NEW "
        else:
            marker = "known"
        print(f"  [{marker}] {verdict.location}  {verdict.surface.id}")
        print(f"          {verdict.surface.requirement}")
        print(f"          {verdict.detail}")
    print()

    if failing:
        print(
            "A surface is missing. The wiring-discipline policy "
            "(docs/decisions/mcp-backend-wiring-discipline.md §7) makes the "
            "consumer-side aggregation a first-class component; see "
            "docs/feature-tracking/scapy-mcp-enrichment.md for what each "
            "surface buys."
        )
    else:
        print("Every surface is in place: the enrichment wiring is complete.")


def _parse_external(specs: list[str]) -> dict[str, Path]:
    """Parse ``--external-repo NAME=PATH`` arguments."""
    external: dict[str, Path] = {}
    for spec in specs:
        if "=" not in spec:
            raise ValueError(f"--external-repo needs NAME=PATH, got {spec!r}")
        name, _, raw_path = spec.partition("=")
        if not name or not raw_path:
            raise ValueError(f"--external-repo needs NAME=PATH, got {spec!r}")
        external[name] = Path(raw_path).expanduser()
    return external


def main(argv: list[str] | None = None) -> int:
    """Run the audit and return a process exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=REPO_ROOT,
        help="The mahavishnu checkout to audit (default: this repository)",
    )
    parser.add_argument(
        "--external-repo",
        action="append",
        default=[],
        metavar="NAME=PATH",
        help=(
            "Point a surface's repository at a checkout; repeatable. "
            "Without it, sibling repositories are resolved next to the "
            "mahavishnu checkout."
        ),
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        help=(
            "A baseline file; findings recorded in it do not fail the run, "
            "so only a new gap does."
        ),
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Ignore the baseline: fail on any missing surface.",
    )
    parser.add_argument(
        "--write-baseline",
        type=Path,
        help="Write the current findings to this baseline file and exit.",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON.")
    args = parser.parse_args(argv)

    try:
        external = _parse_external(args.external_repo)
    except ValueError as exc:
        print(f"audit_scapy_enrichment: {exc}", file=sys.stderr)
        return 2

    root = args.repo_root.expanduser()
    if not root.is_dir():
        print(
            f"audit_scapy_enrichment: not a directory: {root}",
            file=sys.stderr,
        )
        return 2

    try:
        verdicts = [_check_surface(surface, root, external) for surface in SURFACES]
    except OSError as exc:
        print(f"audit_scapy_enrichment: scan failed: {exc}", file=sys.stderr)
        return 2

    if args.write_baseline is not None:
        args.write_baseline.parent.mkdir(parents=True, exist_ok=True)
        args.write_baseline.write_text(render_baseline(verdicts), encoding="utf-8")
        print(f"wrote the current findings to {args.write_baseline}")
        return 0

    baseline: set[str] = set()
    if args.baseline is not None and not args.strict:
        baseline = load_baseline(args.baseline)
    new_keys = {_key(verdict) for verdict in verdicts if verdict.failing} - baseline

    if args.json:
        payload = {
            "state": _state(verdicts),
            "surfaces": [
                {
                    "id": verdict.surface.id,
                    "repo": verdict.surface.repo,
                    "requirement": verdict.surface.requirement,
                    "status": verdict.status,
                    "location": verdict.location,
                    "detail": verdict.detail,
                    "new": _key(verdict) in new_keys,
                }
                for verdict in verdicts
            ],
        }
        print(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False))
    else:
        _report(verdicts, new_keys, args.baseline is not None and not args.strict)

    return 1 if new_keys else 0


if __name__ == "__main__":
    raise SystemExit(main())
