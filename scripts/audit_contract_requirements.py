#!/usr/bin/env python3
"""Audit the requirement linkage of every plan's Integration Contract block.

``docs/plans/TEMPLATE.md`` requires every phase's Integration Contract
block to link back to the requirement IDs it fulfils. The block names
them in a ``**Fulfils**:`` bullet. Without that line a deliverable is
traceable to nothing: a reader cannot tell which requirement a phase
claims, and a phase that fulfils no requirement is indistinguishable
from a phase nobody has written yet.

This script finds the blocks that do not carry the line and reports
them, split into two buckets:

**unlinked** — the plan declares requirements in its frontmatter, and
its contract block names none of them. This is the real gap: the ids
are right there and the block does not cite them.

**exempt** — the plan declares no requirements at all, so there is
nothing for the block to cite. The house convention is that ``n/a`` is
a valid answer when it carries a rationale; these blocks should say so
rather than fall silent, but they are not the same finding.

Usage:

    python scripts/audit_contract_requirements.py
    python scripts/audit_contract_requirements.py \\
        --baseline docs/audit-inventory/contract-requirements-baseline.json
    python scripts/audit_contract_requirements.py \\
        --write-baseline docs/audit-inventory/contract-requirements-baseline.json

The ``--baseline`` form is the gate: findings already recorded do not
fail it, so a new gap does. The baseline key is
``(document, phase)`` — deliberately *not* the line number, so editing
a plan does not invalidate its entries. A plan's phase is renamed, its
entry goes stale and the gate reports it, which is correct: a renamed
phase is a phase whose linkage needs checking again.

Exit codes: 0 clean, 1 findings, 2 the scan could not run.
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

_REQ_ID_RE = re.compile(r"\bREQ-[A-Z0-9-]*\d{2,}[A-Z0-9-]*\b")
_STATUS_RE = re.compile(r"(?m)^status:\s*(\S+)")
_HEADING_RE = re.compile(r"(?m)^(#{2,4})\s+(.*)$")
_CONTRACT_RE = re.compile(r"(?im)^#{2,4}\s+.*Integration Contract.*$")
_PHASE_RE = re.compile(r"(?m)^#{2,4}\s+Phase\s+(\d+)\b")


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


def _block_text(text: str, start: int, heading_end: int) -> str:
    """Return the contract block that begins at the heading at ``start``."""
    following = _HEADING_RE.search(text, heading_end)
    end = following.start() if following else len(text)
    return text[start:end]


def _has_all_fields(block: str) -> bool:
    """Whether the block carries every field the contract requires."""
    return all(field.lower() in block.lower() for field in CONTRACT_FIELDS)


def _is_linked(block: str) -> bool:
    """Whether the block names at least one requirement ID."""
    return bool(_REQ_ID_RE.search(block))


def _find_findings(plans_root: Path) -> list[dict[str, object]]:
    """Return the findings, one per contract block that names no ID."""
    findings: list[dict[str, object]] = []
    for path in sorted(plans_root.glob("*.md")):
        if path.name == "TEMPLATE.md":
            continue
        text = path.read_text(encoding="utf-8")
        status = _STATUS_RE.search(text)
        if status is None or status.group(1) not in LIVE_STATUSES:
            continue
        declared = _declared_requirements(text)
        for ordinal, match in enumerate(_CONTRACT_RE.finditer(text), start=1):
            block = _block_text(text, match.start(), match.end())
            if not _has_all_fields(block):
                continue
            if _is_linked(block):
                continue
            findings.append(
                {
                    "document": path.name,
                    "phase": _phase_label(text, match.start()),
                    "ordinal": ordinal,
                    "bucket": "exempt" if not declared else "unlinked",
                    "declared": declared,
                }
            )
    return findings


def _key(finding: dict[str, object]) -> str:
    """A stable identity for a finding, for baseline matching.

    The line number is deliberately excluded: editing a plan must not
    invalidate its baseline entries. The phase heading is included: a
    renamed phase is a phase whose linkage needs checking again.
    """
    return f"{finding['document']}::{finding['phase']}#{finding['ordinal']}"


def load_baseline(path: Path) -> set[str]:
    """Read a baseline file into a set of finding keys."""
    if not path.is_file():
        return set()
    payload = json.loads(path.read_text(encoding="utf-8"))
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
                "bucket": finding["bucket"],
            }
            for finding in findings
        ]
    }
    return json.dumps(payload, indent=2, sort_keys=True) + "\n"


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

    if args.baseline is not None:
        baseline = load_baseline(args.baseline)
        findings = [f for f in findings if _key(f) not in baseline]

    unlinked = [f for f in findings if f["bucket"] == "unlinked"]
    exempt = [f for f in findings if f["bucket"] == "exempt"]

    print(f"## Contract blocks with no requirement id ({len(findings)})")
    print()
    for finding in findings:
        print(
            f"  - {finding['document']} :: {finding['phase']}"
            f"#{finding['ordinal']}  [{finding['bucket']}]"
        )
    print()
    print(f"unlinked: {len(unlinked)}  (the plan declares requirements; the block cites none)")
    print(f"exempt:   {len(exempt)}  (the plan declares no requirements)")
    if findings:
        print()
        print(
            "A block links back to what it delivers with a "
            "`- **Fulfils**: REQ-...` bullet, the last line of the "
            "Integration Contract block. See docs/plans/TEMPLATE.md."
        )
        return 1
    print()
    print("Every contract block names the requirements it fulfils.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
