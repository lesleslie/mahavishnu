#!/usr/bin/env python3
"""Three-way consistency check: PLAN_INDEX.md <-> tracked corpus <-> MCP.

Usage:
    python scripts/audit_plan_index.py [--repo-root PATH]
    python scripts/audit_plan_index.py --mcp-records records.json

Exits 0 if consistent; exits 1 if any of these fail:
  - Every entry in PLAN_INDEX.md corresponds to a tracked .md document.
  - Every tracked .md document with valid frontmatter appears in
    PLAN_INDEX.md.
  - Every MCP-stored record is also in PLAN_INDEX.md.

The corpus is **what git tracks**, not what is on disk. The index is a
tracked artifact: an entry that points at an untracked document makes
the index differ between a developer's checkout and a clean clone. The
audit therefore reads the corpus through the same helper the renderer
uses (``scripts.regenerate_plan_index.tracked_corpus``), so the two can
never disagree about which documents exist.

The MCP leg is opt-in. The CLI reads records from a JSON file
(``--mcp-records``) so the audit stays runnable in CI without a live
MCP instance; callers that already hold a ``PlanIndexStore`` can use
:func:`collect_mcp_paths` instead. Records not present in MCP but
present in the rendered index are reported as warnings, not failures --
the rendered artifact is allowed to lag a TTL-expired record.

Two index renderers are supported so the audit keeps working across the
cut-over:
  - legacy ``scripts/regenerate_plan_index.py`` rows, whose first column
    is a markdown link with a backticked repo-relative path;
  - ``mahavishnu.plan_index.render`` rows, shaped ``| DATE | path | ...``.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import sys
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Iterable, Sequence

# Rows emitted by mahavishnu.plan_index.render: "| YYYY-MM-DD | path | ..."
_RENDERED_ROW_RE = re.compile(r"^\|\s*\d{4}-\d{2}-\d{2}\s*\|\s*([^|\s]+)\s*\|")
# Legacy rows emitted by scripts/regenerate_plan_index.py: "| [`path`](target) | ..."
_LEGACY_LINK_RE = re.compile(r"\[`([^`]+\.md)`\]\(")

#: Number of offending paths printed per failure category.
_MAX_REPORTED = 10


def extract_index_paths(index_text: str) -> set[str]:
    """Repo-relative paths referenced by a rendered PLAN_INDEX.md.

    Accepts both the legacy and the MCP-canonical row shapes; a file
    mid-migration may contain either.
    """
    paths: set[str] = set()
    for line in index_text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        rendered = _RENDERED_ROW_RE.match(stripped)
        if rendered is not None:
            paths.add(rendered.group(1))
            continue
        paths.update(_LEGACY_LINK_RE.findall(stripped))
    return paths


def scan_tracked_paths(repo_root: Path, yaml_module: Any | None = None) -> set[str]:
    """Repo-relative paths of every tracked, frontmatter-bearing .md file.

    Delegates store discovery to ``scripts.regenerate_plan_index`` so the
    audit and the renderer never disagree about what counts as a store,
    and reads the corpus through the renderer's own ``tracked_corpus``
    helper so the two can never disagree about which documents git
    tracks.
    """
    from scripts.regenerate_plan_index import (
        _has_frontmatter,
        _load_yaml_module,
        discover_files,
        discover_stores,
        tracked_corpus,
    )

    yaml_module = yaml_module if yaml_module is not None else _load_yaml_module()
    tracked = tracked_corpus(repo_root)
    stores = discover_stores(repo_root, yaml_module, tracked)
    store_set = set(stores)
    paths: set[str] = set()
    for store_rel in stores:
        # Only stores NESTED UNDER this one are skipped, mirroring
        # regenerate_plan_index.main(). Skipping every other store would
        # drop each nested store's own files (a parent prefix would match).
        skip = frozenset(
            s for s in store_set if s != store_rel and s.startswith(store_rel)
        )
        for abs_path, rel in discover_files(
            repo_root, store_rel, skip_deeper_stores=skip, tracked=tracked
        ):
            if _has_frontmatter(abs_path, yaml_module):
                paths.add(rel)
    return paths


def mcp_paths_from_records(records: Iterable[dict[str, Any]]) -> set[str]:
    """Repo-relative paths carried by a sequence of plan record dicts."""
    paths: set[str] = set()
    for record in records:
        path = record.get("path")
        if isinstance(path, str) and path:
            paths.add(path)
    return paths


async def collect_mcp_paths(store: Any, *, limit: int = 1000) -> set[str]:
    """Repo-relative paths for every record a ``PlanIndexStore`` holds.

    ``store`` is typed loosely on purpose: the audit consumes the public
    ``list_all`` contract only, so a real store and ``FakeMCP``-backed
    store are interchangeable here.
    """
    records = await store.list_all(limit=limit)
    return mcp_paths_from_records(records)


@dataclass(frozen=True, slots=True)
class AuditReport:
    """Outcome of the three-way comparison.

    ``mcp_checked`` distinguishes "MCP agreed" from "MCP was not
    consulted" -- an unchecked leg must never read as a pass.

    ``in_corpus_only`` names the tracked documents that the index does
    not link, and ``in_index_only`` the index entries that are not
    tracked documents. Both are failures: the index is a tracked
    artifact, so neither side may drift from the other.
    """

    in_index_only: frozenset[str] = frozenset()
    in_corpus_only: frozenset[str] = frozenset()
    in_mcp_only: frozenset[str] = frozenset()
    missing_from_mcp: frozenset[str] = frozenset()
    mcp_checked: bool = False
    index_count: int = 0

    @property
    def failures(self) -> int:
        return sum(
            1
            for group in (self.in_index_only, self.in_corpus_only, self.in_mcp_only)
            if group
        )

    @property
    def ok(self) -> bool:
        return self.failures == 0


def audit(
    index_paths: set[str],
    corpus_paths: set[str],
    mcp_paths: set[str] | None = None,
) -> AuditReport:
    """Compare the three views. Pure function -- no I/O."""
    return AuditReport(
        in_index_only=frozenset(index_paths - corpus_paths),
        in_corpus_only=frozenset(corpus_paths - index_paths),
        in_mcp_only=frozenset(mcp_paths - index_paths)
        if mcp_paths is not None
        else frozenset(),
        missing_from_mcp=frozenset(index_paths - mcp_paths)
        if mcp_paths is not None
        else frozenset(),
        mcp_checked=mcp_paths is not None,
        index_count=len(index_paths),
    )


@dataclass(slots=True)
class _Lines:
    out: list[str] = field(default_factory=list)
    err: list[str] = field(default_factory=list)


def _report_group(
    lines: _Lines, paths: frozenset[str], header: str, marker: str
) -> None:
    if not paths:
        return
    lines.err.append(f"FAIL: {len(paths)} {header}")
    for path in sorted(paths)[:_MAX_REPORTED]:
        lines.err.append(f"  {marker} {path}")
    if len(paths) > _MAX_REPORTED:
        lines.err.append(f"  ... and {len(paths) - _MAX_REPORTED} more")


def format_report(report: AuditReport) -> _Lines:
    """Render an :class:`AuditReport` into stdout/stderr line buffers."""
    lines = _Lines()
    _report_group(
        lines,
        report.in_index_only,
        "paths in PLAN_INDEX.md that git does not track:",
        "-",
    )
    _report_group(
        lines,
        report.in_corpus_only,
        "tracked documents missing from PLAN_INDEX.md:",
        "+",
    )
    _report_group(
        lines, report.in_mcp_only, "MCP records missing from PLAN_INDEX.md:", "~"
    )
    if report.missing_from_mcp:
        lines.out.append(
            f"WARN: {len(report.missing_from_mcp)} indexed paths have no MCP record "
            "(expected while records are TTL-expiring)"
        )
    if report.ok:
        suffix = "" if report.mcp_checked else " (MCP leg not checked)"
        lines.out.append(
            f"OK: {report.index_count} paths consistent across PLAN_INDEX.md "
            f"and the tracked corpus{suffix}"
        )
    return lines


def _load_mcp_records(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text())
    if isinstance(payload, dict):
        payload = payload.get("records", [])
    if not isinstance(payload, list):
        raise TypeError(f"{path}: expected a JSON list of records")
    return [item for item in payload if isinstance(item, dict)]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    parser.add_argument(
        "--mcp-records",
        type=Path,
        default=None,
        help="JSON file holding plan records (list, or {'records': [...]})",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    repo_root: Path = args.repo_root.resolve()
    index_path = repo_root / "docs" / "plans" / "PLAN_INDEX.md"
    if not index_path.exists():
        print(f"PLAN_INDEX.md not found at {index_path}", file=sys.stderr)
        return 1

    index_paths = extract_index_paths(index_path.read_text(errors="replace"))
    corpus_paths = scan_tracked_paths(repo_root)

    mcp_paths: set[str] | None = None
    if args.mcp_records is not None:
        mcp_paths = mcp_paths_from_records(_load_mcp_records(args.mcp_records))

    report = audit(index_paths, corpus_paths, mcp_paths)
    lines = format_report(report)
    for line in lines.out:
        print(line)
    for line in lines.err:
        print(line, file=sys.stderr)
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
