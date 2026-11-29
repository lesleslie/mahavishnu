#!/usr/bin/env python3
"""Extract the routing-decision corpus from the retired gateway's log store.

Usage:
    python scripts/extract_routing_corpus.py --db ~/.config/bifrost/logs.db \\
        --out docs/fixtures/llm-routing-corpus --days 7

The retired Bifrost gateway recorded the routing decision for every request
it served -- the rule that fired, the complexity tier, the provider, the
fallback trail -- but never the request or response bodies. This script
reads the decision half, which is the half that exists, and writes it out
as JSONL beside a histogram.

The store is opened read-only through SQLite's ``mode=ro`` URI, so a
mistyped ``--db`` path fails loudly instead of creating an empty database
next to the one that was meant.
"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import UTC, datetime
import gzip
import json
from pathlib import Path
import sqlite3
import sys
from typing import Any

#: The columns the corpus carries. Every one of them exists in the
#: gateway's own ``logs`` table -- the schema is Bifrost's, not ours, so
#: the names are taken from it rather than invented.
CORPUS_COLUMNS: tuple[str, ...] = (
    "routing_rule_id",
    "routing_rule_name",
    "complexity_tier",
    "complexity_mechanism",
    "complexity_score",
    "provider",
    "model",
    "status",
    "stop_reason",
    "number_of_retries",
    "fallback_index",
    "attempt_trail",
    "routing_engines_used",
    "server_side_fallback_model",
    "tool_calls",
    "created_at",
)

#: What a row with no rule id is counted under.
NO_RULE = "(no rule id)"

#: What a row with no complexity tier is counted under. The em dash is the
#: plan's own marker for "this row had no tier".
NO_TIER = "—"

#: The file carrying one object per distinct routing decision.
SHAPES_NAME = "routing-decisions.jsonl"

#: The file carrying one object per request, gzipped. The raw capture is
#: ~26 MB over a seven-day window, which is past the repo's 1000 KB limit
#: for a newly added file; gzip brings it to a few hundred KB.
FULL_NAME = "routing-decisions-full.jsonl.gz"

#: The file carrying the rule/tier histogram.
SUMMARY_NAME = "corpus-summary.md"


def _write_summary(
    path: Path,
    db_path: Path,
    days: int,
    total: int,
    shapes: int,
    rules: Counter[str],
    tiers: Counter[tuple[str, str]],
    statuses: Counter[str],
) -> None:
    """Write the human-readable half of the corpus."""
    lines: list[str] = []
    lines.append("# Routing-decision corpus")
    lines.append("")
    lines.append(f"Extracted from `{db_path}` at {datetime.now(UTC).isoformat()}.")
    lines.append("")
    lines.append(f"- Window: the last {days} day(s), relative to extraction time.")
    lines.append(f"- Requests in window: {total}")
    lines.append(f"- Distinct routing decisions: {shapes}")
    lines.append(f"- Corpus: `{SHAPES_NAME}` (one object per distinct decision)")
    lines.append(f"- Raw capture: `{FULL_NAME}` (one object per request)")
    lines.append("")
    lines.append("## Rule and tier")
    lines.append("")
    lines.append("| Rule | Tier | Count |")
    lines.append("|---|---|---|")
    for (rule, tier), count in sorted(
        tiers.items(), key=lambda item: (-item[1], item[0])
    ):
        lines.append(f"| `{rule}` | {tier} | {count} |")
    lines.append("")
    lines.append("## Rule totals")
    lines.append("")
    lines.append("| Rule | Count |")
    lines.append("|---|---|")
    for rule, count in sorted(rules.items(), key=lambda item: (-item[1], item[0])):
        lines.append(f"| `{rule}` | {count} |")
    lines.append("")
    lines.append("## Outcome")
    lines.append("")
    lines.append("| Status | Count |")
    lines.append("|---|---|")
    for status, count in sorted(statuses.items(), key=lambda item: (-item[1], item[0])):
        lines.append(f"| {status} | {count} |")
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def extract(db_path: Path, out_dir: Path, days: int) -> dict[str, int]:
    """Write the routing-decision corpus and return the rule histogram.

    Two files carry the corpus. ``routing-decisions.jsonl`` holds one
    object per *distinct* routing decision -- the empirical routing table
    the native router has to reproduce -- with the number of requests that
    took it and the span over which they were seen.
    ``routing-decisions-full.jsonl.gz`` holds one object per request, the
    raw capture, gzipped because the raw form is tens of megabytes.

    Args:
        db_path: The gateway's SQLite log store. Opened read-only.
        out_dir: Where the corpus files are written. Created if it does not
            exist.
        days: How far back to read. The window is relative to now, so a
            re-run on a later day reads a later corpus.

    Returns:
        The rule id -> request count histogram. A row with no rule id is
        counted under ``NO_RULE``.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    shapes_path = out_dir / SHAPES_NAME
    full_path = out_dir / FULL_NAME
    summary_path = out_dir / SUMMARY_NAME

    rules: Counter[str] = Counter()
    tiers: Counter[tuple[str, str]] = Counter()
    statuses: Counter[str] = Counter()
    total = 0
    #: Distinct decision -> [count, first_seen, last_seen]. The key is the
    #: row without its timestamp: the routing decision is what repeats.
    shapes: dict[str, dict[str, Any]] = {}

    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        columns = ", ".join(CORPUS_COLUMNS)
        cursor = connection.execute(
            f"SELECT {columns} FROM logs "
            "WHERE created_at >= datetime('now', ?) "
            "ORDER BY created_at",
            (f"-{days} days",),
        )
        with gzip.open(
            full_path, "wt", encoding="utf-8", compresslevel=9
        ) as raw_handle:
            for row in cursor:
                record: dict[str, Any] = dict(zip(CORPUS_COLUMNS, row, strict=True))
                rule = record["routing_rule_id"] or NO_RULE
                tier = record["complexity_tier"] or NO_TIER
                rules[rule] += 1
                tiers[(rule, tier)] += 1
                statuses[record["status"] or "unknown"] += 1
                total += 1
                raw_handle.write(
                    json.dumps(record, ensure_ascii=False, default=str) + "\n"
                )

                created_at = record["created_at"]
                shape = {k: v for k, v in record.items() if k != "created_at"}
                key = json.dumps(shape, ensure_ascii=False, default=str, sort_keys=True)
                entry = shapes.get(key)
                if entry is None:
                    shapes[key] = {
                        "shape": shape,
                        "count": 1,
                        "first_seen": created_at,
                        "last_seen": created_at,
                    }
                else:
                    entry["count"] += 1
                    entry["first_seen"] = min(entry["first_seen"], created_at)
                    entry["last_seen"] = max(entry["last_seen"], created_at)
    finally:
        connection.close()

    with shapes_path.open("w", encoding="utf-8") as handle:
        for entry in shapes.values():
            row = dict(entry["shape"])
            row["count"] = entry["count"]
            row["first_seen"] = entry["first_seen"]
            row["last_seen"] = entry["last_seen"]
            handle.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")

    _write_summary(
        summary_path, db_path, days, total, len(shapes), rules, tiers, statuses
    )
    return dict(rules)


def main(argv: list[str] | None = None) -> int:
    """Entry point: extract the corpus and report the histogram."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--db",
        type=Path,
        required=True,
        help="Path to the gateway's logs.db (opened read-only)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Directory to write routing-decisions.jsonl and corpus-summary.md",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=7,
        help="How many days back to read (default: 7)",
    )
    args = parser.parse_args(argv)

    if not args.db.exists():
        print(f"error: no such log store: {args.db}", file=sys.stderr)
        return 1

    histogram = extract(args.db, args.out, args.days)
    # The event name the plan's Phase 0 contract names, so a later session
    # can tell whether the corpus was captured or missed.
    print(
        json.dumps(
            {
                "event": "routing.corpus.extracted",
                "db": str(args.db),
                "out": str(args.out),
                "days": args.days,
                "rows": sum(histogram.values()),
                "rules": histogram,
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
