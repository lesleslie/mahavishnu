#!/usr/bin/env python3
"""Audit script for traceable spec IDs (D2).

Walks plan/spec files for declared ``requirement_id`` entries and code for
references (inline comments, docstrings, pytest markers). Reports orphans
(declared but never referenced) and phantoms (referenced but never declared).

Exit codes:
    0 = clean
    1 = orphans or phantoms found
    2 = --root not found
    3 = internal error (uncaught exception)

A requirement declared here with ``implementation_repo: <name>`` lives in a
sibling repository. The marker that says so lives there too, and the shape
of that marker — and the rule that a requirement with no code site must not
declare an ``implementation_repo`` at all — is in
``docs/decisions/wire-up-contract.md`` §5. A missing clone and a missing
marker are reported as separate buckets because the fixes differ.

Inspired by ``scripts/audit_orphans.py`` (the symbol-discovery audit). Keeps
the same flag surface and exit code semantics.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml


REQUIREMENT_ID_RE = re.compile(r"\bREQ-[A-Z0-9-]*\d{2,}[A-Z0-9-]*\b")

# Inline reference marker: `# req: REQ-001` (or comma-separated list).
# Allows optional prefix between REQ and the numeric portion (e.g. REQ-ORC-001).
INLINE_REFERENCE_RE = re.compile(
    r"#\s*req:\s*((?:REQ-[A-Z0-9-]*\d{2,}[A-Z0-9-]*\s*,\s*)*REQ-[A-Z0-9-]*\d{2,}[A-Z0-9-]*)",
    re.IGNORECASE,
)

DOCSTRING_REFERENCE_RE = re.compile(
    r"#\s*implements:\s*((?:REQ-[A-Z0-9-]*\d{2,}[A-Z0-9-]*\s*,\s*)*REQ-[A-Z0-9-]*\d{2,}[A-Z0-9-]*)",
    re.IGNORECASE,
)

# Pytest-marker reference marker: ``@pytest.mark.req(["REQ-001", "REQ-002"])``.
#
# The ``\s*`` before the closing paren is load-bearing. Without the ``*`` the
# pattern demands EXACTLY ONE whitespace character between the closing
# bracket and the paren, so it matched ``["REQ-001"] )`` and rejected
# ``["REQ-001"])`` -- the form every caller in the fleet actually writes.
# The reference kind was therefore silently empty: the audit reported zero
# pytest_marker references across the fleet while the markers were there.
PYTEST_MARKER_REFERENCE_RE = re.compile(
    r"@pytest\.mark\.req\(\s*\[(?P<ids>[^\]]*)\]\s*\)",
    re.IGNORECASE,
)

# A requirement ID with no namespace (``REQ-001``). The namespaced grammar is
# ``REQ-<PLAN>-<NNN>``; bare IDs predate it and collide across unrelated
# plans, so they are reported but never treated as failures.
BARE_ID_RE = re.compile(r"^REQ-\d+$")

# Plan lifecycle values that mean the plan's work is over. Their
# unimplemented requirements are history, not drift.
CLOSED_PLAN_STATUSES = frozenset({"complete", "shipped", "superseded"})

# Paths excluded from reference scanning by default.
#
# Every directory pattern below names something the repo's own .gitignore
# already excludes, so none of them can hold tracked source. The uv cache
# is the expensive one: it holds unpacked third-party wheels, and it is the
# reason the walk used to dominate this audit's runtime.
_DEFAULT_EXCLUDES: list[str] = [
    "**/conftest.py",
    "**/secrets.py",
    "**/.env.py",
    "**/fixtures/**",
    "**/snapshots/**",
    "**/__pycache__/**",
    "**/.venv/**",
    "**/.claude/worktrees/**",
    "**/.crackerjack/uv/**",
    "**/htmlcov/**",
    "**/node_modules/**",
    # Self-exclude: the regex patterns themselves contain "REQ-001"
    # as examples, which would otherwise produce a phantom. The test file
    # writes the same marker strings into synthetic trees, so it has to be
    # excluded for the same reason.
    "**/audit_requirements.py",
    "**/test_audit_requirements.py",
]


def _is_namespaced(requirement_id: str) -> bool:
    """True when the ID carries a namespace (``REQ-ORC-001``), not ``REQ-001``."""
    return not BARE_ID_RE.match(requirement_id)


def _repo_names(decl: RequirementDecl) -> list[str]:
    """The sibling repositories a requirement is implemented in.

    ``implementation_repo`` may name several repositories, comma-separated:
    a requirement implemented across the fleet is not owned by one of them.
    """
    if not decl.implementation_repo:
        return []
    return [
        part.strip() for part in decl.implementation_repo.split(",") if part.strip()
    ]


def _external_repo_names(decl: RequirementDecl, root: Path | None) -> list[str]:
    """The sibling repositories a requirement is implemented in.

    A requirement may name the repository it is declared in — a plan in
    ``mahavishnu`` declaring ``implementation_repo: mahavishnu`` is
    declaring that the implementation lives here, not in a sibling. Naming
    the current repo must not route the requirement down the external
    branch, or a same-repo requirement that nobody implemented is filed as
    "unverified" (the bucket reserved for "the sibling clone is not on
    disk") and the orphan count stays zero no matter what is missing.

    Returns only the names that resolve to a *different* repository than
    ``root``.
    """
    names = _repo_names(decl)
    if not names or root is None:
        return names
    try:
        root_resolved = root.resolve()
    except OSError:
        return names
    external: list[str] = []
    for name in names:
        try:
            candidate = (root.parent / name).resolve()
        except OSError:
            external.append(name)
            continue
        if candidate == root_resolved:
            # This repo. Not external.
            continue
        external.append(name)
    return external


@dataclass
class RequirementDecl:
    requirement_id: str
    source_path: Path
    line: int
    title: str
    description: str
    implementation_repo: str | None = None
    plan_status: str = ""
    plan_role: str = ""


@dataclass
class RequirementRef:
    requirement_id: str
    referencing_path: Path
    line: int
    reference_kind: str  # "comment" | "docstring" | "pytest_marker"
    external_repo: str | None = None


@dataclass
class AuditReport:
    declared: list[RequirementDecl] = field(default_factory=list)
    referenced: list[RequirementRef] = field(default_factory=list)
    orphans: list[RequirementDecl] = field(default_factory=list)
    phantoms: list[RequirementRef] = field(default_factory=list)
    # A requirement declared here but implemented in a sibling repo. Reported
    # separately: it is neither an orphan (it is implemented) nor a phantom
    # (it is declared).
    external: list[RequirementDecl] = field(default_factory=list)
    # An external requirement whose sibling repo is NOT cloned locally, so
    # the reference could not be confirmed. Non-fatal: the clone is missing,
    # not the implementation.
    unverified: list[RequirementDecl] = field(default_factory=list)
    # An external requirement whose sibling repo IS cloned locally but whose
    # ID is not stamped anywhere in that clone. Distinct from ``unverified``:
    # here the implementation may well exist -- what is missing is the MARKER
    # that lets the audit confirm it. See ``compute_diff``.
    unstamped: list[RequirementDecl] = field(default_factory=list)
    # Declarations whose ID has no namespace (``REQ-001``). Fleet-wide these
    # collide across unrelated plans, so they cannot be traced to one owner.
    # Reported as a worklist, not as a failure.
    unnamespaced: list[RequirementDecl] = field(default_factory=list)
    # References to an ID that no declaration covers AND that carries no
    # namespace. The bare-ID convention predates the namespaced grammar and is
    # used informally across the tree; surfaced, but not fatal.
    informal: list[RequirementRef] = field(default_factory=list)


def parse_frontmatter(path: Path) -> dict[str, Any] | None:
    """Parse YAML frontmatter between leading ``---`` fences.

    Returns ``None`` if no frontmatter block is present. Uses PyYAML's
    safe loader to avoid executing arbitrary tags.
    """
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return None
    end = text.find("\n---", 3)
    if end < 0:
        return None
    block = text[3:end].lstrip("\n")
    try:
        return yaml.safe_load(block) or {}
    except yaml.YAMLError:
        return None


def extract_declarations(plan_paths: list[Path]) -> list[RequirementDecl]:
    """Find declared requirements from each plan file's frontmatter."""
    decls: list[RequirementDecl] = []
    for path in plan_paths:
        fm = parse_frontmatter(path)
        if not fm:
            continue
        requirements = fm.get("requirements") or []
        if not isinstance(requirements, list):
            continue
        plan_status = str(fm.get("status", "") or "")
        plan_role = str(fm.get("role", "") or "")
        for idx, item in enumerate(requirements, start=1):
            if not isinstance(item, dict):
                continue
            rid = item.get("id")
            if not isinstance(rid, str) or not rid.startswith("REQ-"):
                continue
            impl_repo = item.get("implementation_repo")
            decls.append(
                RequirementDecl(
                    requirement_id=rid,
                    source_path=path,
                    line=idx,  # 1-indexed position within the requirements list
                    title=str(item.get("title", "")),
                    description=str(item.get("description", "")),
                    implementation_repo=(
                        str(impl_repo)
                        if isinstance(impl_repo, str) and impl_repo
                        else None
                    ),
                    plan_status=plan_status,
                    plan_role=plan_role,
                )
            )
    return decls


def extract_references(source_paths: list[Path]) -> list[RequirementRef]:
    """Find code/test references via inline comments, docstrings, pytest markers."""
    refs: list[RequirementRef] = []
    for path in source_paths:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError, UnicodeDecodeError:
            continue
        for kind, regex in (
            ("pytest_marker", PYTEST_MARKER_REFERENCE_RE),
            ("docstring", DOCSTRING_REFERENCE_RE),
            ("comment", INLINE_REFERENCE_RE),
        ):
            for match in regex.finditer(text):
                line = text.count("\n", 0, match.start()) + 1
                ids = _extract_ids_from_match(match)
                for rid in ids:
                    refs.append(
                        RequirementRef(
                            requirement_id=rid,
                            referencing_path=path,
                            line=line,
                            reference_kind=kind,
                        )
                    )
    return refs


def scan_external_repos(
    declared: list[RequirementDecl],
    root: Path,
    overrides: dict[str, Path] | None = None,
) -> tuple[dict[str, set[str]], set[str], list[RequirementRef]]:
    """Look for requirement references in sibling repositories.

    A requirement may declare ``implementation_repo: <name>`` to say the
    implementation lives in another Bodai repository. That is the third
    category: the requirement is declared here and implemented there, so it is
    neither an orphan nor a phantom.

    ``<name>`` resolves to a sibling of ``root`` (``../<name>``) unless
    ``overrides`` maps it elsewhere. When the repo is not present locally the
    requirement is reported as *unverified* -- the clone is missing, not the
    implementation.

    Returns ``(found_ids, available_repo_names, external_refs)``.
    """
    overrides = overrides or {}
    wanted: dict[str, set[str]] = {}
    for d in declared:
        for repo_name in _repo_names(d):
            wanted.setdefault(repo_name, set()).add(d.requirement_id)

    found: dict[str, set[str]] = {}
    available: set[str] = set()
    refs: list[RequirementRef] = []

    for repo_name, ids in wanted.items():
        repo_path = overrides.get(repo_name, root.parent / repo_name)
        if not repo_path.is_dir():
            continue
        available.add(repo_name)
        repo_sources = _collect_source_paths(repo_path, _DEFAULT_EXCLUDES)
        repo_refs = extract_references(repo_sources)
        for ref in repo_refs:
            if ref.requirement_id not in ids:
                continue
            found.setdefault(ref.requirement_id, set()).add(repo_name)
            refs.append(
                RequirementRef(
                    requirement_id=ref.requirement_id,
                    referencing_path=ref.referencing_path,
                    line=ref.line,
                    reference_kind=ref.reference_kind,
                    external_repo=repo_name,
                )
            )

    return found, available, refs


def _extract_ids_from_match(match: re.Match[str]) -> list[str]:
    """Pull requirement IDs out of a regex match group.

    For pytest_marker, the IDs are inside ``[...]`` (group ``ids``) and may be
    quoted with ``"`` or ``'`` (Python list-literal syntax). For inline /
    docstring, they're comma-separated in group 1.

    Strips surrounding whitespace AND surrounding quote characters so
    ``@pytest.mark.req(["REQ-001", "REQ-002"])`` resolves to ``REQ-001`` and
    ``REQ-002`` rather than ``"REQ-001"`` / ``"REQ-002"``.
    """
    if "ids" in match.groupdict():
        raw = match.group("ids")
    else:
        raw = match.group(1)
    return [
        token.strip().strip("\"'")
        for token in raw.split(",")
        if token.strip().strip("\"'")
    ]


def compute_diff(
    declared: list[RequirementDecl],
    referenced: list[RequirementRef],
    external_referenced: dict[str, set[str]] | None = None,
    available_repos: set[str] | None = None,
    root: Path | None = None,
) -> tuple[
    list[RequirementDecl],
    list[RequirementRef],
    list[RequirementDecl],
    list[RequirementDecl],
    list[RequirementDecl],
    list[RequirementDecl],
    list[RequirementRef],
]:
    """Split declarations and references into the categories the audit reports.

    Returns ``(orphans, phantoms, external, unverified, unstamped,
    unnamespaced, informal)``.

    The ID grammar is what makes this more than a set difference:

    * A **namespaced** ID (``REQ-ORC-001``) names exactly one requirement.
      A namespaced declaration with no reference is an orphan; a namespaced
      reference with no declaration is a phantom. Both are failures.
    * A **bare** ID (``REQ-001``) is a repo-wide convention that predates the
      namespaced grammar. ``REQ-001`` means something different in the
      queueing plan, the worktree-settings tests and the producer-span plan,
      so a bare ID cannot be traced to one owner. Bare declarations and bare
      references are reported as worklists, never as failures.
    * An **external** requirement declares ``implementation_repo`` and is
      implemented in a sibling repository. It is satisfied by a reference
      there. If that repo is not cloned, the requirement is *unverified*
      rather than an orphan -- a missing clone is not a missing
      implementation.
    * A declaration in a **closed** plan (``complete`` / ``shipped`` /
      ``superseded``) describes work that is already over. Its unimplemented
      requirements are historical facts, not drift.
    """
    external_referenced = external_referenced or {}
    available_repos = available_repos or set()

    declared_ids = {d.requirement_id for d in declared}
    referenced_ids = {r.requirement_id for r in referenced}

    # A plan whose entire table is unreferenced is bookkeeping noise: it is
    # either a plan that has not started, or one whose implementation lives
    # elsewhere. Either way its own dead IDs say nothing about drift.
    referenced_per_plan: dict[Path, set[str]] = {}
    for d in declared:
        referenced_per_plan.setdefault(d.source_path, set())
        if d.requirement_id in referenced_ids:
            referenced_per_plan[d.source_path].add(d.requirement_id)
        elif d.requirement_id in external_referenced:
            referenced_per_plan[d.source_path].add(d.requirement_id)

    orphans: list[RequirementDecl] = []
    phantoms: list[RequirementRef] = []
    external: list[RequirementDecl] = []
    unverified: list[RequirementDecl] = []
    unstamped: list[RequirementDecl] = []
    unnamespaced: list[RequirementDecl] = []
    informal: list[RequirementRef] = []

    for d in declared:
        if not _is_namespaced(d.requirement_id):
            unnamespaced.append(d)
            continue

        if d.requirement_id in referenced_ids:
            continue

        repo_names = _external_repo_names(d, root)
        if repo_names:
            if d.requirement_id in external_referenced:
                external.append(d)
            elif d.plan_status in CLOSED_PLAN_STATUSES:
                # The plan is over, so its requirement is a historical fact
                # rather than live work. A missing marker on a finished
                # requirement is not drift -- there is nothing to act on.
                # The same rule the same-repo branch applies below.
                pass
            elif set(repo_names) & available_repos:
                # ``implementation_repo`` is the operator's assertion that
                # the implementation lives in a sibling repo. The audit
                # confirms it when it finds a marker there. Here the clone IS
                # present and the marker is not: the implementation may
                # well exist, and what is missing is the MARKER. Reported
                # separately from ``unverified`` because the fix differs --
                # this one needs a stamp in a repo you have, not a clone you
                # are missing.
                unstamped.append(d)
            else:
                # The clone is missing, so the marker cannot be looked for.
                # Non-fatal: a missing clone is not a missing implementation.
                unverified.append(d)
            continue

        if d.plan_status in CLOSED_PLAN_STATUSES:
            continue
        if not referenced_per_plan.get(d.source_path):
            continue
        orphans.append(d)

    for r in referenced:
        if r.requirement_id in declared_ids:
            continue
        if _is_namespaced(r.requirement_id):
            phantoms.append(r)
        else:
            informal.append(r)

    return orphans, phantoms, external, unverified, unstamped, unnamespaced, informal


def _matches_excluded(path: Path, exclude_globs: list[str]) -> bool:
    """Return True if any exclude pattern matches the path.

    Uses ``Path.full_match`` (Python 3.13+) for proper ``**`` glob semantics.
    """
    return any(path.full_match(pattern) for pattern in exclude_globs)


def _prune_stems(exclude_globs: list[str]) -> list[str]:
    """Glob stems that name a directory to prune during the walk.

    A pattern of the form ``**/x/**`` means "this directory and everything
    under it", so the directory itself is the prune point. Stripping the
    trailing ``/**`` turns it into the matching form for the directory
    (``**/x``), which ``Path.full_match`` resolves directly.

    Patterns without the trailing ``/**`` (``**/conftest.py``) name a file,
    not a directory, and are left to the per-file filter.
    """
    return [glob[:-3] for glob in exclude_globs if glob.endswith("/**")]


def _collect_source_paths(root: Path, exclude_globs: list[str]) -> list[Path]:
    """Walk ``root`` for ``*.py`` files, honoring exclusions.

    Excluded *directories* are pruned from the traversal rather than
    filtered afterwards. The fleet's worktree and uv-cache trees hold tens
    of thousands of ``.py`` files; descending into them and rejecting each
    one afterwards costs more than the audit's entire regex pass, and the
    whole-tree scan has to finish inside the 60-second budget the
    wire-up contract sets for every ``scripts/audit_*.py`` script.
    """
    if not root.exists():
        return []
    stems = _prune_stems(exclude_globs)
    paths: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = Path(os.path.relpath(dirpath, root))
        if rel_dir == Path("."):
            rel_dir = Path()
        dirnames[:] = [
            name
            for name in dirnames
            if not any((rel_dir / name).full_match(stem) for stem in stems)
        ]
        for name in filenames:
            if not name.endswith(".py"):
                continue
            path = Path(dirpath) / name
            rel = path.relative_to(root) if path.is_relative_to(root) else path
            if _matches_excluded(rel, exclude_globs):
                continue
            paths.append(path)
    return paths


def _collect_plan_paths(plans_root: Path) -> list[Path]:
    """Plan files that carry requirement declarations.

    ``.archive/`` is skipped deliberately. The archive is git-ignored
    (``.gitignore``: ``.archive/``) and untracked, so it exists only on
    machines that happened to archive those plans locally. Scanning it makes
    the audit's verdict depend on the machine: on this Mac the archived
    declarations satisfy references that a fresh clone reports as phantoms.
    A requirement whose implementation is still live belongs in a tracked
    plan -- see ``docs/plans/2026-11-07-archived-requirements-registry.md``.
    """
    if not plans_root.exists():
        return []
    return sorted(p for p in plans_root.rglob("*.md") if ".archive" not in p.parts)


def _filter_dead_plans(
    declared: list[RequirementDecl],
    referenced_ids: set[str],
) -> list[RequirementDecl]:
    """Drop declarations from plans where every REQ is unreferenced.

    A plan whose whole table is dead is either not started yet or its
    implementation lives elsewhere; either way its dead IDs say nothing
    about drift, so they are not reported as orphans. The rule lives in
    ``compute_diff`` now, which also handles external implementations and
    closed plans; this helper is kept for callers that want the filtered
    declaration set on its own.
    """
    by_path: dict[Path, list[RequirementDecl]] = {}
    for d in declared:
        by_path.setdefault(d.source_path, []).append(d)
    kept: list[RequirementDecl] = []
    for path, decls in by_path.items():
        if any(d.requirement_id in referenced_ids for d in decls):
            kept.extend(decls)
    return kept


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Audit traceable requirement IDs across plan files and code."
    )
    parser.add_argument(
        "--plans",
        default="docs/plans/",
        help="Glob or directory for plan files (default: docs/plans/).",
    )
    parser.add_argument(
        "--root",
        default=".",
        help="Source tree root (default: current directory).",
    )
    parser.add_argument(
        "--include-tests",
        action="store_true",
        help="Include tests/ when scanning for code references.",
    )
    parser.add_argument(
        "--exclude-glob",
        action="append",
        default=list(_DEFAULT_EXCLUDES),
        help="Glob (repeatable) for paths to exclude. Defaults to a safe baseline.",
    )
    parser.add_argument(
        "--external-repo",
        action="append",
        default=[],
        metavar="NAME=PATH",
        help=(
            "Location of a sibling repo that implements requirements declared "
            "here. Repeatable. Without it, a requirement's "
            "implementation_repo is resolved as a sibling of --root."
        ),
    )
    parser.add_argument(
        "--out",
        default=None,
        help="Write a markdown report to this path.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit JSON to stdout (machine-readable).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would be reported without exiting non-zero.",
    )
    args = parser.parse_args(argv)

    try:
        root = Path(args.root).resolve()
        if not root.exists():
            print(f"--root {root} does not exist", file=sys.stderr)
            return 2
        plans_root = (
            (root / args.plans).resolve()
            if not Path(args.plans).is_absolute()
            else Path(args.plans)
        )
        plan_paths = _collect_plan_paths(plans_root)
        source_paths = _collect_source_paths(root, args.exclude_glob)
        if args.include_tests:
            # ``tests/`` already lives under ``--root``, so the walk above
            # has scanned it. Extending with it again used to duplicate
            # every test reference (and any phantom) and inflate the
            # counts. Keep the flag idempotent.
            tests_root = root / "tests"
            if tests_root.exists():
                seen = set(source_paths)
                for path in _collect_source_paths(tests_root, args.exclude_glob):
                    if path not in seen:
                        source_paths.append(path)
                        seen.add(path)

        declared = extract_declarations(plan_paths)
        referenced = extract_references(source_paths)

        overrides: dict[str, Path] = {}
        for spec in args.external_repo:
            name, sep, path = spec.partition("=")
            if not sep or not path.strip():
                print(
                    f"audit_requirements.py: --external-repo needs NAME=PATH, got {spec!r}",
                    file=sys.stderr,
                )
                return 2
            overrides[name.strip()] = Path(path.strip()).expanduser()

        external_found, available_repos, external_refs = scan_external_repos(
            declared, root, overrides
        )

        (
            orphans,
            phantoms,
            external,
            unverified,
            unstamped,
            unnamespaced,
            informal,
        ) = compute_diff(declared, referenced, external_found, available_repos, root)

        report = AuditReport(
            declared=declared,
            referenced=referenced + external_refs,
            orphans=orphans,
            phantoms=phantoms,
            external=external,
            unverified=unverified,
            unstamped=unstamped,
            unnamespaced=unnamespaced,
            informal=informal,
        )

        if args.json:
            print(json.dumps(_report_to_dict(report), indent=2, default=str))
        else:
            _print_human_report(report)

        if args.out:
            _write_markdown_report(report, Path(args.out))

        if (orphans or phantoms) and not args.dry_run:
            return 1
        return 0
    except Exception as exc:
        print(f"audit_requirements.py: internal error: {exc}", file=sys.stderr)
        import traceback

        traceback.print_exc()
        return 3


def _report_to_dict(report: AuditReport) -> dict[str, Any]:
    """Serialize AuditReport to a JSON-safe dict."""
    return {
        "declared": [asdict(d) for d in report.declared],
        "referenced": [asdict(r) for r in report.referenced],
        "orphans": [asdict(d) for d in report.orphans],
        "phantoms": [asdict(r) for r in report.phantoms],
        "external": [asdict(d) for d in report.external],
        "unverified": [asdict(d) for d in report.unverified],
        "unstamped": [asdict(d) for d in report.unstamped],
        "unnamespaced": [asdict(d) for d in report.unnamespaced],
        "informal": [asdict(r) for r in report.informal],
        "summary": {
            "declared_count": len(report.declared),
            "referenced_count": len(report.referenced),
            "orphan_count": len(report.orphans),
            "phantom_count": len(report.phantoms),
            "external_count": len(report.external),
            "unverified_count": len(report.unverified),
            "unstamped_count": len(report.unstamped),
            "unnamespaced_count": len(report.unnamespaced),
            "informal_count": len(report.informal),
        },
    }


def _print_human_report(report: AuditReport) -> None:
    print(f"Declared:   {len(report.declared)}")
    print(f"Referenced: {len(report.referenced)}")
    print(f"Orphans:    {len(report.orphans)}")
    print(f"Phantoms:   {len(report.phantoms)}")
    print(f"External:   {len(report.external)}")
    print(f"Unverified: {len(report.unverified)}")
    print(f"Unstamped:  {len(report.unstamped)}")
    print(f"Unnamespaced: {len(report.unnamespaced)}")
    print(f"Informal:   {len(report.informal)}")
    if report.orphans:
        print("\n## Orphan Requirements (declared, never referenced)")
        for d in report.orphans:
            print(f"  - {d.requirement_id}  ({d.source_path}:{d.line})  {d.title}")
    if report.phantoms:
        print("\n## Phantom Requirements (referenced, never declared)")
        for r in report.phantoms:
            print(
                f"  - {r.requirement_id}  ({r.referencing_path}:{r.line}  {r.reference_kind})"
            )
    if report.external:
        print(
            "\n## External Requirements (declared here, implemented in a sibling repo)"
        )
        for d in report.external:
            print(f"  - {d.requirement_id}  -> {d.implementation_repo}  {d.title}")
    if report.unverified:
        print(
            "\n## Unverified External Requirements "
            "(named sibling repo is NOT cloned locally)"
        )
        for d in report.unverified:
            print(f"  - {d.requirement_id}  -> {d.implementation_repo}  {d.title}")
    if report.unstamped:
        print(
            "\n## Unstamped External Requirements "
            "(sibling repo IS cloned, but does not carry the REQ id)"
        )
        for d in report.unstamped:
            print(f"  - {d.requirement_id}  -> {d.implementation_repo}  {d.title}")
    if report.unnamespaced:
        print("\n## Unnamespaced Declarations (bare REQ-NNN -- migration worklist)")
        for d in report.unnamespaced:
            print(f"  - {d.requirement_id}  ({d.source_path}:{d.line})  {d.title}")
    if report.informal:
        print("\n## Informal References (bare REQ-NNN with no declaration)")
        for r in report.informal:
            print(
                f"  - {r.requirement_id}  ({r.referencing_path}:{r.line}  {r.reference_kind})"
            )


def _write_markdown_report(report: AuditReport, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Traceable Requirements Audit",
        "",
        f"- Declared: {len(report.declared)}",
        f"- Referenced: {len(report.referenced)}",
        f"- Orphans: {len(report.orphans)}",
        f"- Phantoms: {len(report.phantoms)}",
        f"- External: {len(report.external)}",
        f"- Unverified: {len(report.unverified)}",
        f"- Unstamped: {len(report.unstamped)}",
        "",
        "## Orphan Requirements",
        "",
    ]
    for d in report.orphans:
        lines.append(f"- `{d.requirement_id}` — {d.title} ({d.source_path}:{d.line})")
    if not report.orphans:
        lines.append("_(none)_")
    lines.extend(["", "## Phantom Requirements", ""])
    for r in report.phantoms:
        lines.append(
            f"- `{r.requirement_id}` — {r.reference_kind} ({r.referencing_path}:{r.line})"
        )
    if not report.phantoms:
        lines.append("_(none)_")
    # A missing clone and a missing marker are different failures with
    # different fixes, so the written report keeps them in separate
    # sections rather than collapsing them into one list.
    lines.extend(
        [
            "",
            "## External Requirements (declared here, implemented in a sibling repo)",
            "",
        ]
    )
    for d in report.external:
        lines.append(f"- `{d.requirement_id}` — {d.title} (-> {d.implementation_repo})")
    if not report.external:
        lines.append("_(none)_")
    lines.extend(
        [
            "",
            "## Unverified External Requirements (named sibling repo is NOT cloned locally)",
            "",
        ]
    )
    for d in report.unverified:
        lines.append(f"- `{d.requirement_id}` — {d.title} (-> {d.implementation_repo})")
    if not report.unverified:
        lines.append("_(none)_")
    lines.extend(
        [
            "",
            "## Unstamped External Requirements (sibling repo IS cloned, but does not carry the REQ id)",
            "",
        ]
    )
    for d in report.unstamped:
        lines.append(f"- `{d.requirement_id}` — {d.title} (-> {d.implementation_repo})")
    if not report.unstamped:
        lines.append("_(none)_")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
