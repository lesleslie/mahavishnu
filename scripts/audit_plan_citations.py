#!/usr/bin/env python3
"""audit_plan_citations.py — verify the file:line citations in plan documents.

A plan is a contract about code that has since moved. The wire-up contract
(``docs/decisions/wire-up-contract.md`` requirement 1) says so, and gives the
audit invariant:

    "the file path resolves AND the cited symbol is within 2 lines of the
    cited position (for surgical citations of inline references), or within
    5 lines only at class/function boundaries where 2 lines is impractical"

This script applies that invariant to the open plan and spec documents. It
reports four kinds of violation:

``missing_path``
    The cited file does not exist in this repo or in a sibling repo.
``line_out_of_range``
    The cited line number is past the end of the file.
``symbol_missing``
    A ``path::symbol`` citation names a symbol the file does not define.
``symbol_off_target``
    A citation attaches a symbol to a line, and the symbol is not near that
    line.

Usage::

    python scripts/audit_plan_citations.py --json
    python scripts/audit_plan_citations.py --baseline docs/audit-inventory/plan-citation-baseline.json
    python scripts/audit_plan_citations.py --write-baseline <path>

The ``--baseline`` form is the gate: findings already recorded do not fail
it, so pre-existing drift stays visible without blocking new work, and any
*new* drift fails. That is the same contract the doc-drift gate uses
(``scripts/audit_doc_drift.py --baseline``).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

# A cited path: repo-relative, possibly prefixed with a sibling repo name.
# A slash is required: a bare ``foo.py`` is a filename mentioned in prose,
# not a path this audit can resolve.
_PATH = r"[A-Za-z0-9_][A-Za-z0-9_.-]*/[A-Za-z0-9_][A-Za-z0-9_./-]*\.(?:py|md|ya?ml|toml|json|sh|txt)"

# ``path::symbol``
_SYMBOL_CITATION = re.compile(
    r"`(?P<path>" + _PATH + r")::(?P<symbol>[A-Za-z_][A-Za-z0-9_]*)`"
)

# ``symbol` at `path:line``  /  ``symbol` (`path:line`)``
_SYMBOL_AT_LINE = re.compile(
    r"`(?P<symbol>[A-Za-z_][A-Za-z0-9_]*)`"
    r"[^`]{0,60}?"
    r"`(?P<path>" + _PATH + r"):(?P<line>\d+)(?:-(?P<line2>\d+))?`"
)

# A bare ``path:line`` citation.
_PATH_AT_LINE = re.compile(
    r"`(?P<path>" + _PATH + r"):(?P<line>\d+)(?:-(?P<line2>\d+))?`"
)

# A symbol *defined* in a Python file: a function, a class, or a
# module-level assignment (which is how a constant table such as
# ``KNOWN_TOOLS: frozenset[str] = frozenset(...)`` is defined).
_DEFINITION = re.compile(
    r"^(?P<indent>\s*)"
    r"(?:(?:async\s+def|def|class)\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)"
    r"|(?P<var>[A-Za-z_][A-Za-z0-9_]*)\s*(?::[^=]+)?=)",
    re.MULTILINE,
)

OPEN_STATUSES = {"active", "partial"}

# Sibling repository names a citation may be prefixed with.
SIBLING_REPOS = ("crackerjack", "session-buddy", "akosha", "oneiric", "mcp-common")

# A plan may cite a sibling repo by its directory name or by the name of
# the package inside it. ``session-buddy`` on disk holds a ``session_buddy``
# package, so ``session_buddy/mcp/tools/tasks_tools.py`` is a citation of
# the *package-relative* path, not of a missing file. Without this
# mapping the audit reported a correct citation as a missing path.
_SIBLING_ALIASES = {
    "crackerjack": "crackerjack",
    "session-buddy": "session-buddy",
    "session_buddy": "session-buddy",
    "akosha": "akosha",
    "oneiric": "oneiric",
    "mcp-common": "mcp-common",
    "mcp_common": "mcp-common",
}

# Line-proximity bounds, per the wire-up contract.
TIGHT_TOLERANCE = 2
BOUNDARY_TOLERANCE = 5


@dataclass(frozen=True)
class Violation:
    """One citation that does not hold."""

    document: str
    line: int
    category: str
    reference: str
    description: str

    def key(self) -> tuple[str, str, str]:
        """Stable identity for baseline matching.

        The key identifies the **drift**, not its location: which document
        makes which broken claim about which reference. The line number is
        deliberately NOT part of it.

        An earlier version keyed on the line as well, on the reasoning that
        "a citation that moves is a different claim". Measurement showed
        that reasoning to be wrong in practice: editing a plan — which is
        the normal thing to do — shifts every citation below the edit, so
        every baseline entry for that plan goes stale and the gate reports
        the *same* pre-existing drift as new. The gate's purpose is "notice
        new drift"; a key that invalidates on an unrelated edit makes it
        report noise, and a gate that cries wolf gets regenerated
        reflexively until it stops gating anything.

        The line is still carried in the report and in the baseline file's
        payload — it is what a reader needs to find the claim.
        """
        return (self.document, self.category, self.reference)


def _parse_frontmatter(text: str) -> dict[str, str]:
    """Return the frontmatter as a flat string map (best effort)."""
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end == -1:
        return {}
    out: dict[str, str] = {}
    for raw in text[3:end].splitlines():
        if not raw or raw[0].isspace() or ":" not in raw:
            continue
        key, _, value = raw.partition(":")
        out[key.strip()] = value.strip().strip("\"'")
    return out


def _iter_documents(root: Path, stores: list[str], statuses: set[str]):
    """Yield ``(path, relative_path, text)`` for each in-scope document."""
    for store in stores:
        base = root / store
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.md")):
            rel = path.relative_to(root).as_posix()
            if ".archive" in rel:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except OSError, UnicodeDecodeError:
                continue
            front = _parse_frontmatter(text)
            if front.get("status") not in statuses:
                continue
            yield path, rel, text


def _resolve_path(raw: str, root: Path) -> tuple[Path | None, str]:
    """Resolve a cited path.

    Plans cite paths in several shapes, and the audit has to follow the
    citation rather than the plan's preferred spelling:

    * ``docs/plans/foo.md``, ``settings/mahavishnu.yaml`` — repo-relative.
    * ``core/app.py``, ``mcp/server_core.py`` — relative to the package
      directory (``mahavishnu/`` in this repo).
    * ``oneiric/adapters/llm/config.py`` — prefixed with a sibling repo.
    * ``session_buddy/mcp/tools/tasks_tools.py`` — sibling repo, with the
      sibling's own package directory.

    Returns ``(path, note)``. ``path`` is None when the file cannot be
    found. ``note`` explains where it was looked for, and is empty on
    success. A path that names a sibling repository which is not cloned is
    reported as unresolvable-but-not-a-violation by the caller, because the
    audit must not fail on a machine that does not have the sibling.
    """
    candidate = root / raw
    if candidate.exists():
        return candidate, ""
    # Package-relative: ``core/app.py`` -> ``mahavishnu/core/app.py``.
    package_relative = root / "mahavishnu" / raw
    if package_relative.exists():
        return package_relative, ""
    head = raw.split("/", 1)[0]
    sibling_dir = _SIBLING_ALIASES.get(head)
    if sibling_dir is not None:
        sibling_root = root.parent / sibling_dir
        if not sibling_root.is_dir():
            return None, f"sibling repo '{sibling_dir}' is not cloned here"
        rest = raw.split("/", 1)[1]
        for candidate in (
            sibling_root / rest,
            sibling_root / head.replace("-", "_") / rest,
        ):
            if candidate.exists():
                return candidate, ""
        return None, ""
    return None, ""


def _definitions(path: Path) -> set[str]:
    """Return the names defined in a Python file."""
    try:
        source = path.read_text(encoding="utf-8")
    except OSError, UnicodeDecodeError:
        return set()
    names: set[str] = set()
    for m in _DEFINITION.finditer(source):
        names.add(m.group("name") or m.group("var"))
    return names


def _definition_lines(path: Path, symbol: str) -> list[tuple[int, bool]]:
    """Return ``(line_number, is_boundary)`` for each definition of ``symbol``.

    ``is_boundary`` marks a class or function header — the case where the
    wire-up contract allows the wider tolerance, because a two-line window
    around a multi-line signature is impractical.
    """
    try:
        source = path.read_text(encoding="utf-8")
    except OSError, UnicodeDecodeError:
        return []
    out: list[tuple[int, bool]] = []
    for m in _DEFINITION.finditer(source):
        name = m.group("name") or m.group("var")
        if name != symbol:
            continue
        line = source.count("\n", 0, m.start()) + 1
        out.append((line, m.group("name") is not None))
    return out


def _symbol_near_line(path: Path, symbol: str, line: int) -> bool:
    """True when ``symbol`` is defined within tolerance of ``line``.

    The tolerance is a property of where the symbol is *defined*, not of
    where the citation points: a class or function header gets the wider
    window, everything else gets the tight one.
    """
    for def_line, is_boundary in _definition_lines(path, symbol):
        tolerance = BOUNDARY_TOLERANCE if is_boundary else TIGHT_TOLERANCE
        if abs(def_line - line) <= tolerance:
            return True
    return False


def audit(root: Path, stores: list[str], statuses: set[str]) -> list[Violation]:
    """Return every citation violation in the in-scope documents."""
    violations: list[Violation] = []
    for path, rel, text in _iter_documents(root, stores, statuses):
        # ``path::symbol``
        for m in _SYMBOL_CITATION.finditer(text):
            raw = m.group("path")
            symbol = m.group("symbol")
            resolved, note = _resolve_path(raw, root)
            line = text.count("\n", 0, m.start()) + 1
            if resolved is None:
                if note:
                    continue
                violations.append(
                    Violation(
                        rel,
                        line,
                        "missing_path",
                        raw,
                        "cited path does not exist",
                    )
                )
                continue
            if resolved.suffix == ".py" and symbol not in _definitions(resolved):
                violations.append(
                    Violation(
                        rel,
                        line,
                        "symbol_missing",
                        f"{raw}::{symbol}",
                        f"'{symbol}' is not defined in {raw}",
                    )
                )

        # ``symbol` at `path:line``
        for m in _SYMBOL_AT_LINE.finditer(text):
            raw = m.group("path")
            symbol = m.group("symbol")
            line_no = int(m.group("line"))
            resolved, note = _resolve_path(raw, root)
            doc_line = text.count("\n", 0, m.start()) + 1
            if resolved is None:
                if note:
                    continue
                violations.append(
                    Violation(
                        rel,
                        doc_line,
                        "missing_path",
                        raw,
                        "cited path does not exist",
                    )
                )
                continue
            if resolved.suffix != ".py":
                continue
            # Only judge the line when the cited file actually defines the
            # symbol. A sentence may name two symbols and cite one file
            # for both — the other symbol lives in a different module, and
            # judging it against this file would be a false positive.
            if symbol not in _definitions(resolved):
                continue
            if not _symbol_near_line(resolved, symbol, line_no):
                violations.append(
                    Violation(
                        rel,
                        doc_line,
                        "symbol_off_target",
                        f"{raw}:{line_no}",
                        f"'{symbol}' is defined in {raw} but not within "
                        f"{TIGHT_TOLERANCE}-{BOUNDARY_TOLERANCE} lines of line {line_no}",
                    )
                )

        # bare ``path:line``
        for m in _PATH_AT_LINE.finditer(text):
            raw = m.group("path")
            line_no = int(m.group("line"))
            resolved, note = _resolve_path(raw, root)
            doc_line = text.count("\n", 0, m.start()) + 1
            if resolved is None:
                if note:
                    continue
                violations.append(
                    Violation(
                        rel,
                        doc_line,
                        "missing_path",
                        raw,
                        "cited path does not exist",
                    )
                )
                continue
            try:
                total = len(resolved.read_text(encoding="utf-8").splitlines())
            except OSError, UnicodeDecodeError:
                continue
            if line_no > total:
                violations.append(
                    Violation(
                        rel,
                        doc_line,
                        "line_out_of_range",
                        f"{raw}:{line_no}",
                        f"{raw} has {total} lines; cited line {line_no} is past the end",
                    )
                )

    violations.sort(key=lambda v: (v.document, v.line, v.category, v.reference))
    return violations


def _key(violation: Violation) -> str:
    return "|".join(str(part) for part in violation.key())


def load_baseline(path: Path) -> set[str]:
    """Read a baseline file into a set of finding keys.

    The key excludes the line number, matching ``Violation.key``. A
    baseline written before a plan was edited still matches after the
    edit, because the drift it recorded is the same drift.
    """
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError, json.JSONDecodeError:
        return set()
    keys: set[str] = set()
    for entry in payload.get("violations", []) if isinstance(payload, dict) else []:
        if isinstance(entry, dict):
            keys.add(
                "|".join(
                    str(part)
                    for part in (
                        entry.get("document", ""),
                        entry.get("category", ""),
                        entry.get("reference", ""),
                    )
                )
            )
    return keys


def render_json(violations: list[Violation]) -> str:
    """Render the violations as a JSON document."""
    return json.dumps(
        {
            "violations": [
                {
                    "document": v.document,
                    "line": v.line,
                    "category": v.category,
                    "reference": v.reference,
                    "description": v.description,
                }
                for v in violations
            ]
        },
        indent=2,
    )


def render_markdown(violations: list[Violation]) -> str:
    """Render the violations as a Markdown report."""
    lines = ["# Plan citation audit", ""]
    if not violations:
        lines.append("No citation violations found.")
        return "\n".join(lines)
    lines.append(f"{len(violations)} citation violation(s).")
    lines.append("")
    lines.append("| Document | Line | Category | Reference | Description |")
    lines.append("|---|---|---|---|---|")
    for v in violations:
        lines.append(
            f"| `{v.document}` | {v.line} | {v.category} | `{v.reference}` | {v.description} |"
        )
    return "\n".join(lines)


def main() -> int:
    """Run the plan-citation audit and return a shell exit code."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    parser.add_argument(
        "--stores",
        nargs="*",
        default=["docs/plans", "docs/specs"],
        help="Document stores to scan.",
    )
    parser.add_argument(
        "--statuses",
        nargs="*",
        default=sorted(OPEN_STATUSES),
        help="Lifecycle statuses whose documents are scanned.",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON.")
    parser.add_argument("--out", type=Path, help="Write the report to this path.")
    parser.add_argument(
        "--baseline",
        type=Path,
        help="Baseline file of known findings; matching findings do not fail the gate.",
    )
    parser.add_argument(
        "--write-baseline",
        type=Path,
        help="Write the current findings to this baseline file and exit.",
    )
    args = parser.parse_args()

    root: Path = args.repo_root.resolve()
    if not root.exists():
        print(f"error: root directory not found: {root}", file=sys.stderr)
        return 2

    violations = audit(root, list(args.stores), set(args.statuses))

    if args.write_baseline is not None:
        args.write_baseline.parent.mkdir(parents=True, exist_ok=True)
        args.write_baseline.write_text(render_json(violations), encoding="utf-8")
        print(f"wrote {len(violations)} citation violations to {args.write_baseline}")
        return 0

    if args.baseline is not None:
        baseline = load_baseline(args.baseline)
        violations = [v for v in violations if _key(v) not in baseline]

    body = render_json(violations) if args.json else render_markdown(violations)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(body, encoding="utf-8")
    else:
        print(body)
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
