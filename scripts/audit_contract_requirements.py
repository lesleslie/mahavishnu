#!/usr/bin/env python3
"""Audit the requirement linkage of every plan's Integration Contract block.

``docs/plans/TEMPLATE.md`` requires every phase's Integration Contract
block to link back to the requirement IDs it fulfils. The block names
them in a ``- **Fulfils**: REQ-...`` bullet. Without that line a
deliverable is traceable to nothing: a reader cannot tell which
requirement a phase claims, and a phase that fulfils no requirement is
indistinguishable from a phase nobody has written yet.

The audit reports two *independent* kinds of defect, at most one finding
of each per block.

**Linkage** — the block does not carry a canonical linkage line:

``unlinked``
    The plan declares requirements and the block names none of them.
    This is the real gap: the ids are right there in the frontmatter and
    the block does not cite them.
``exempt``
    The plan declares no requirements at all, so there is nothing for the
    block to cite. The house convention is that ``n/a`` is a valid answer
    when it carries a rationale; these blocks should say so rather than
    fall silent, but they are not the same finding.
``label-drift``
    The block names requirement ids, but not on a canonical
    ``- **Fulfils**: REQ-...`` line — a prose mention, or a private label
    such as ``**REQ:**``. The ids may well be right; the *linkage* is not
    there in the form a reader (or this audit) looks for.

**Structure** — the block is malformed:

``missing-field``
    The block is missing one or more of the five fields the wire-up
    contract requires (Triggered from / Returns to / Demonstrable by /
    Rollback signal / Observability added). A linkage audit that only
    inspects well-formed blocks cannot see such a block at all, so it is
    reported in its own right.

A block can carry both kinds of defect; it then yields two findings.

Two label forms are recognised as a contract block, because the corpus
uses both: a markdown heading (``#### Integration Contract``) and a
bold-prefixed label on its own line (``**Integration Contract**``,
``**Integration Contract — Phase 3:**``, ``**Integration Contract
(proposed)**``). A bold mention inside prose is not a block.

Usage:

    python scripts/audit_contract_requirements.py
    python scripts/audit_contract_requirements.py \\
        --baseline docs/audit-inventory/contract-requirements-baseline.json
    python scripts/audit_contract_requirements.py \\
        --write-baseline docs/audit-inventory/contract-requirements-baseline.json

The ``--baseline`` form is the gate: findings already recorded do not
fail it, so a new gap does. The baseline key is
``(document, phase, ordinal, kind)`` — deliberately *not* the line
number, so editing a plan does not invalidate its entries, and the
*kind* is part of it so that repairing a block's structure does not
silently retire its linkage debt (and the other way round). A plan's
phase is renamed, its entry goes stale and the gate reports it, which
is correct: a renamed phase is a phase whose linkage needs checking
again.

Exit codes: 0 clean, 1 findings beyond the baseline, 2 the scan could
not run. Both kinds of defect fail the gate; they are distinguished in
the report, in the baseline, and in the fact that a finding is
suppressed only when its key *and* its kind match.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# req: REQ-CONTRACT-001 — every contract block names what it delivers.
REPO_ROOT = Path(__file__).resolve().parent.parent
PLANS_ROOT = REPO_ROOT / "docs" / "plans"

#: The five fields the wire-up contract requires of a deliverable.
CONTRACT_FIELDS: tuple[str, ...] = (
    "Triggered from",
    "Returns to",
    "Demonstrable by",
    "Rollback signal",
    "Observability added",
)

#: The statuses whose plans are still executable, and so still owe a
#: contract block that says what it delivers.
LIVE_STATUSES: frozenset[str] = frozenset({"active", "draft", "partial"})

#: The finding kinds, in the order the report prints them.
LINKAGE_KINDS: tuple[str, ...] = ("unlinked", "exempt", "label-drift")
STRUCTURE_KINDS: tuple[str, ...] = ("missing-field",)
FINDING_KINDS: tuple[str, ...] = LINKAGE_KINDS + STRUCTURE_KINDS

#: One line per kind, so a reader of the report knows what it is
#: looking at without opening the source.
KIND_NOTES: dict[str, str] = {
    "unlinked": "the plan declares requirements; the block cites none of them",
    "exempt": "the plan declares no requirements; the block should say `n/a` with a rationale",
    "label-drift": (
        "the block names requirement ids, but not on a canonical "
        "`- **Fulfils**: REQ-...` line"
    ),
    "missing-field": "the block is missing one or more of the five required fields",
}

_REQ_ID_RE = re.compile(r"\bREQ-[A-Z0-9-]*\d{2,}[A-Z0-9-]*\b")
_STATUS_RE = re.compile(r"(?m)^status:\s*(\S+)")
_HEADING_RE = re.compile(r"(?m)^(#{2,4})\s+(.*)$")
_PHASE_RE = re.compile(r"(?m)^#{2,4}\s+Phase\s+(\d+)\b")

#: A contract block is either a markdown heading or a bold label standing
#: alone on its line. The bold branch accepts the qualifiers the corpus
#: uses (a phase reference, a parenthetical) and rejects a bold mention
#: inside prose — ``**Integration Contract discipline:** Every phase ...``
#: is a sentence about the discipline, not a block.
_CONTRACT_RE = re.compile(
    r"(?im)^(?:"
    r"#{2,4}\s+.*Integration Contract.*"
    r"|\*\*Integration Contract(?::|\s*(?:[—–-]\s*[^\n*]+|\([^\n*]*\)))?\*\*"
    r"[ \t]*:?[ \t]*"
    r")$"
)

#: The canonical linkage line, as ``docs/plans/TEMPLATE.md`` mandates it.
_LINKAGE_RE = re.compile(r"^[ \t]*[-*][ \t]+\*\*Fulfils\*\*[ \t]*:(?P<rest>.*)$")

#: A bold label followed by a colon — the shape an alternative linkage
#: label takes (``**REQ:**``, ``**Requirements:**``, ``**Fulfills:**``).
#: The colon may sit inside or outside the bold run.
_ALT_LABEL_RE = re.compile(
    r"^[ \t]*[-*]?[ \t]*\*\*(?P<label>[^*\n]{1,40}?)\*\*[ \t]*:?[ \t]*(?P<rest>.*)$"
)

#: Bold labels that are trying to be the linkage line.
_LINKAGE_LABELS: frozenset[str] = frozenset(
    {
        "req",
        "reqs",
        "requirement",
        "requirements",
        "fulfil",
        "fulfils",
        "fulfill",
        "fulfills",
    }
)

#: An explicit "this phase delivers no requirement" answer.
_NA_RE = re.compile(r"(?i)\bn\s*/\s*a\b")


def _declared_requirements(text: str) -> list[str]:
    """Return the requirement IDs the plan's frontmatter declares."""
    match = re.search(r"(?ms)^requirements:\n(.*?)(?=^[a-z_]+:|\Z)", text)
    if match is None:
        return []
    return re.findall(r"(?m)^\s+- id:\s*(REQ-[A-Z0-9-]+\d+)", match.group(1))


def _phase_label(text: str, offset: int) -> str:
    """Return the heading in force at ``offset``.

    A contract block sits under the heading of the phase it belongs to,
    so the nearest heading above it is that phase. A heading whose text
    names a phase ("Phase 3: ...") wins over one that does not, because
    some plans number their sections as well ("## 4. Implementation
    Phases" wrapping "### Phase 3").
    """
    label = ""
    phase = ""
    for match in _HEADING_RE.finditer(text, 0, offset):
        heading = match.group(2).strip()
        label = heading
        if _PHASE_RE.match(heading):
            phase = heading
    return phase or label or "<document>"


def _contract_spans(text: str) -> list[tuple[int, int]]:
    """Return the ``(start, end)`` offsets of every contract block.

    A block runs from its label to the next section boundary: the next
    markdown heading, or the next contract label, whichever comes
    first. The second rule matters for bold labels, which are not
    headings of their own and so would otherwise swallow the block that
    follows them.
    """
    matches = list(_CONTRACT_RE.finditer(text))
    spans: list[tuple[int, int]] = []
    for index, match in enumerate(matches):
        limit = len(text)
        following = _HEADING_RE.search(text, match.end())
        if following is not None:
            limit = following.start()
        if index + 1 < len(matches):
            limit = min(limit, matches[index + 1].start())
        spans.append((match.start(), limit))
    return spans


def _missing_fields(block: str) -> list[str]:
    """Return the required fields the block does not carry."""
    lowered = block.lower()
    return [field for field in CONTRACT_FIELDS if field.lower() not in lowered]


def _linkage_text(block: str) -> str | None:
    """Return the canonical linkage line's payload, or ``None``.

    The payload is the text after the ``**Fulfils**:`` colon, plus any
    indented continuation lines — a requirement list that wraps onto a
    second line is still one linkage line.
    """
    lines = block.splitlines()
    for index, line in enumerate(lines):
        match = _LINKAGE_RE.match(line)
        if match is None:
            continue
        parts = [match.group("rest")]
        for follow in lines[index + 1 :]:
            if not follow.strip() or not follow[:1].isspace():
                break
            if re.match(r"^[ \t]*[-*][ \t]", follow):
                break
            parts.append(follow)
        return "\n".join(parts)
    return None


def _linkage_state(block: str) -> tuple[str, list[str]]:
    """Return the block's linkage state and the requirement IDs it names.

    The state is one of:

    ``linked``
        A canonical ``- **Fulfils**:`` line naming requirement ids.
    ``na``
        A canonical line answering "n/a" — the house convention for a
        phase that delivers no requirement.
    ``drift``
        Requirement ids appear in the block, but not on a canonical
        linkage line.
    ``none``
        No requirement id appears in the block at all.
    """
    payload = _linkage_text(block)
    if payload is not None:
        ids = _REQ_ID_RE.findall(payload)
        if ids:
            return "linked", ids
        if _NA_RE.search(payload):
            return "na", []
    mentioned = _REQ_ID_RE.findall(block)
    if mentioned:
        return "drift", mentioned
    return "none", []


def _drift_detail(block: str) -> str:
    """Describe why a block counts as drifted."""
    for line in block.splitlines():
        match = _ALT_LABEL_RE.match(line)
        if match is None:
            continue
        label = match.group("label").strip().rstrip(":").strip()
        if label.lower() in _LINKAGE_LABELS:
            return f"alternative linkage label `**{label}:**`"
    return "requirement id mentioned outside a linkage line"


def _find_findings(plans_root: Path) -> list[dict[str, object]]:
    """Return the findings, one per defect, per contract block."""
    findings: list[dict[str, object]] = []
    for path in sorted(plans_root.glob("*.md")):
        if path.name == "TEMPLATE.md":
            continue
        text = path.read_text(encoding="utf-8")
        status = _STATUS_RE.search(text)
        if status is None or status.group(1) not in LIVE_STATUSES:
            continue
        declared = _declared_requirements(text)
        for ordinal, (start, end) in enumerate(_contract_spans(text), start=1):
            block = text[start:end]
            phase = _phase_label(text, start)
            missing = _missing_fields(block)
            if missing:
                findings.append(
                    {
                        "document": path.name,
                        "phase": phase,
                        "ordinal": ordinal,
                        "kind": "missing-field",
                        "declared": declared,
                        "missing": missing,
                        "detail": "",
                    }
                )
            state, _ids = _linkage_state(block)
            if state in ("linked", "na"):
                continue
            if state == "drift":
                kind = "label-drift"
            else:
                kind = "unlinked" if declared else "exempt"
            findings.append(
                {
                    "document": path.name,
                    "phase": phase,
                    "ordinal": ordinal,
                    "kind": kind,
                    "declared": declared,
                    "missing": [],
                    "detail": _drift_detail(block) if kind == "label-drift" else "",
                }
            )
    return findings


def _key(finding: dict[str, object]) -> str:
    """A stable identity for a finding, for baseline matching.

    The line number is deliberately excluded: editing a plan must not
    invalidate its baseline entries. The phase heading is included: a
    renamed phase is a phase whose linkage needs checking again. The
    kind is included: a block that was missing a field and is now merely
    unlinked has not been repaired — it has traded one defect for
    another, and the gate must not read the trade as progress.
    """
    return (
        f"{finding['document']}::{finding['phase']}#{finding['ordinal']}"
        f"::{finding['kind']}"
    )


def load_baseline(path: Path) -> set[str]:
    """Read a baseline file into a set of finding keys."""
    if not path.is_file():
        return set()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError, json.JSONDecodeError:
        return set()
    entries = payload.get("findings") if isinstance(payload, dict) else payload
    return {str(entry.get("key", "")) for entry in entries or []}


def render_json(findings: list[dict[str, object]]) -> str:
    """Render the findings as the baseline file's JSON."""
    payload = {
        "findings": [
            {
                "key": _key(finding),
                "document": finding["document"],
                "phase": finding["phase"],
                "ordinal": finding["ordinal"],
                "kind": finding["kind"],
                "missing": finding.get("missing", []),
                "detail": finding.get("detail", ""),
            }
            for finding in findings
        ]
    }
    # These three options are the repo's JSON formatter's options
    # (crackerjack's format_json writes with indent=2, ensure_ascii=False,
    # sort_keys=True). The baseline file is checked in and the formatter
    # rewrites any file it disagrees with, so a writer with different
    # options turns every regeneration into a whole-file diff: the
    # em dashes in phase names come back escaped as ``\\u2014``, and the
    # entries that actually changed are buried under the escaping.
    return json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def _report(
    findings: list[dict[str, object]],
    new_keys: set[str],
    baselined: bool,
) -> None:
    """Print the census and every finding."""
    new = [f for f in findings if _key(f) in new_keys]
    print(f"## Contract requirement audit — {len(findings)} finding(s)")
    print()
    if baselined:
        print(
            f"  baselined: {len(findings) - len(new)}   "
            f"new: {len(new)}   (new findings fail the gate)"
        )
    else:
        print(f"  no baseline: all {len(findings)} finding(s) are new")
    print()
    for kind in FINDING_KINDS:
        group = [f for f in findings if f["kind"] == kind]
        if not group:
            continue
        print(f"### {kind} ({len(group)})")
        print(f"  {KIND_NOTES[kind]}")
        for finding in group:
            marker = "NEW" if _key(finding) in new_keys else "known"
            missing = finding.get("missing")
            detail = finding.get("detail")
            extra = ""
            if isinstance(missing, list) and missing:
                extra += f"  missing: {', '.join(str(m) for m in missing)}"
            if isinstance(detail, str) and detail:
                extra += f"  {detail}"
            print(
                f"  - {finding['document']} :: {finding['phase']}"
                f"#{finding['ordinal']}  [{marker}]{extra}"
            )
        print()
    counts = "  ".join(
        f"{kind}: {sum(1 for f in findings if f['kind'] == kind)}"
        for kind in FINDING_KINDS
    )
    print(counts)
    if findings:
        print()
        print(
            "A block links back to what it delivers with a "
            "`- **Fulfils**: REQ-...` bullet, the last line of the "
            "Integration Contract block. See docs/plans/TEMPLATE.md."
        )
    else:
        print()
        print("Every contract block names the requirements it fulfils.")


def main(argv: list[str] | None = None) -> int:
    """Run the audit and return a process exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--plans-root",
        type=Path,
        default=PLANS_ROOT,
        help="Plans directory to scan (default: docs/plans)",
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
        "--write-baseline",
        type=Path,
        help="Write the current findings to this baseline file and exit.",
    )
    args = parser.parse_args(argv)

    try:
        findings = _find_findings(args.plans_root)
    except OSError as exc:
        print(f"audit_contract_requirements: scan failed: {exc}", file=sys.stderr)
        return 2

    if args.write_baseline is not None:
        args.write_baseline.parent.mkdir(parents=True, exist_ok=True)
        args.write_baseline.write_text(render_json(findings), encoding="utf-8")
        print(f"wrote {len(findings)} findings to {args.write_baseline}")
        return 0

    baseline = load_baseline(args.baseline) if args.baseline is not None else set()
    new_findings = [f for f in findings if _key(f) not in baseline]
    _report(findings, {_key(f) for f in new_findings}, args.baseline is not None)
    return 1 if new_findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
