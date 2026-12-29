#!/usr/bin/env python3
"""Collect and compare B5 review sweep-list measurement rounds.

The operator still runs the six real review rounds (three with the sweep
list, three without). This script automates the mechanical parts: preparing
the two disposable worktrees, parsing the captured cost block and
``.review-state.json``, enforcing the runbook's anchor invariants, and
rendering the paired medians/spread report.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REQUIRED_ROUNDS = 3
ARMS = ("without", "with")
SWEEP_SIGNATURE_KEYS = (
    "anchor_commit",
    "created_at",
    "covered_files",
    "total_files",
    "findings",
)
COST_FIELDS = ("duration_ms", "num_turns", "total_cost_usd")
DEFAULT_WITHOUT_COMMIT = "388cce18a"
B5_COMMIT = "69c5b16f1"
COST_HEADER = "[merge_to_main] stage 2 review cost:"
SWEEP_LINE = re.compile(r"review sweep list .*?: anchor=(\S+) age=(-?\d+)s")


class MeasurementError(RuntimeError):
    """A measurement input or invariant is invalid."""


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    tmp.replace(path)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise MeasurementError(f"cannot read {path}: {exc}") from exc
    if not isinstance(loaded, dict):
        raise MeasurementError(f"{path} is not a JSON object")
    return loaded


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise MeasurementError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def _resolve(repo: Path, ref: str) -> str:
    return _git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}")


def prepare_measurement(
    repo: Path,
    branch: str,
    record_path: Path,
    *,
    base_ref: str = "main",
    without_ref: str = DEFAULT_WITHOUT_COMMIT,
    with_ref: str = "main",
    worktrees_dir: Path | None = None,
    b5_ref: str = B5_COMMIT,
) -> dict[str, Any]:
    """Create both disposable worktrees and the measurement record."""
    repo = repo.resolve()
    branch_commit = _resolve(repo, branch)
    base = _git(repo, "merge-base", base_ref, branch)
    without_commit = _resolve(repo, without_ref)
    with_commit = _resolve(repo, with_ref)
    b5_commit = _resolve(repo, b5_ref)
    if (
        subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "merge-base",
                "--is-ancestor",
                b5_commit,
                with_commit,
            ],
            check=False,
        ).returncode
        != 0
    ):
        raise MeasurementError(f"{with_ref} does not contain B5 ({b5_ref})")
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "-", branch).strip("-") or "branch"
    worktree_root = worktrees_dir or Path("/tmp") / f"review-b5-{slug}"
    worktree_root = worktree_root.resolve()
    if worktree_root.is_relative_to(repo):
        raise MeasurementError("worktrees must live outside the repository")
    worktree_root.mkdir(parents=True, exist_ok=False)
    record: dict[str, Any] = {
        "schema_version": 1,
        "repo": str(repo),
        "branch": branch,
        "base_ref": base_ref,
        "base": base,
        "commit": branch_commit,
        "rounds_required": REQUIRED_ROUNDS,
        "arms": {},
    }
    for arm, sha in (("without", without_commit), ("with", with_commit)):
        path = worktree_root / arm
        _git(repo, "worktree", "add", "--detach", str(path), sha)
        record["arms"][arm] = {"commit": sha, "worktree": str(path), "rounds": {}}
    _write_json(record_path, record)
    return record


def _parse_number(raw: str, *, integer: bool) -> int | float | None:
    if raw == "-":
        return None
    try:
        return int(raw) if integer else float(raw)
    except ValueError:
        return None


def _parse_usage(raw: str) -> dict[str, Any] | None:
    if raw == "-":
        return None
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if isinstance(value, dict) and value:
        return value
    return None


def parse_cost_block(text: str) -> list[dict[str, Any]]:
    """Parse the ``stage 2 review cost`` block from captured review output."""
    lines = text.splitlines()
    start = next(
        (index for index, line in enumerate(lines) if line.strip() == COST_HEADER),
        None,
    )
    if start is None:
        return []
    entries: list[dict[str, Any]] = []
    for line in lines[start + 1 :]:
        if not line.startswith("  "):
            break
        body = line.strip()
        agent, sep, rest = body.partition(":")
        if not sep:
            continue
        agent_name = agent.strip()
        if "in flight when the round settled" in rest:
            entries.append(
                {
                    "agent": agent_name,
                    "status": "in_flight",
                    "duration_ms": None,
                    "num_turns": None,
                    "total_cost_usd": None,
                    "usage": None,
                }
            )
            continue
        entry: dict[str, Any] = {"agent": agent_name, "status": "measured"}
        for field in COST_FIELDS:
            match = re.search(rf"\b{field}=(\S+)", rest)
            entry[field] = (
                _parse_number(match.group(1), integer=field != "total_cost_usd")
                if match
                else None
            )
        usage_match = re.search(r"(?:^|\s)usage=(\{.*\}|-)\s*$", rest)
        entry["usage"] = _parse_usage(usage_match.group(1)) if usage_match else None
        if (
            all(entry[field] is None for field in COST_FIELDS)
            and entry["usage"] is None
        ):
            entry["status"] = "unmeasured"
        entries.append(entry)
    return entries


def parse_sweep_lines(text: str) -> list[dict[str, Any]]:
    """Parse dev-log ``review sweep list`` age lines from captured output."""
    return [
        {"anchor": match.group(1), "age_s": int(match.group(2))}
        for match in SWEEP_LINE.finditer(text)
    ]


def _reviewer_names(state: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for entry in state.get("reviewers_invoked", []):
        if isinstance(entry, str):
            names.append(entry)
        elif isinstance(entry, dict):
            name = entry.get("agent") or entry.get("reviewer") or entry.get("name")
            names.append(str(name or "a reviewer"))
    return names


def _merge_reviewers(
    roster: list[str], cost_entries: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    by_agent = {entry["agent"]: entry for entry in cost_entries}
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for name in roster:
        rows.append(
            by_agent.get(
                name,
                {
                    "agent": name,
                    "status": "unmeasured",
                    "duration_ms": None,
                    "num_turns": None,
                    "total_cost_usd": None,
                    "usage": None,
                },
            )
        )
        seen.add(name)
    for entry in cost_entries:
        if entry["agent"] not in seen:
            rows.append({**entry, "not_in_state": True})
    return rows


def _sweep_signature_value(sweep: dict[str, Any], key: str) -> Any:
    """A sweep-list signature field, with an absent ``findings`` as ``[]``.

    ``build_sweep_list`` only writes ``findings`` when the round had prior
    findings to answer, so a round-1 list carries no such key. Comparing
    a missing key against another round's key treats both as the empty
    list.
    """
    if key == "findings":
        return sweep.get("findings", [])
    return sweep.get(key)


def _validate_sweep(
    arm: str,
    sweep: Any,
    record: dict[str, Any],
    previous_sweep: Any,
) -> None:
    if arm == "without":
        if sweep:
            raise MeasurementError("without-list round carries a sweep_list anchor")
        return
    if not isinstance(sweep, dict):
        raise MeasurementError("with-list round has no sweep_list")
    if sweep.get("anchor_commit") != record["commit"]:
        raise MeasurementError(
            f"sweep_list anchor {sweep.get('anchor_commit')!r} != branch commit {record['commit']!r}"
        )
    missing = [
        key
        for key in ("created_at", "covered_files", "total_files")
        if key not in sweep
    ]
    if missing:
        raise MeasurementError(f"sweep_list missing keys: {', '.join(missing)}")
    if isinstance(previous_sweep, dict):
        changed = [
            key
            for key in SWEEP_SIGNATURE_KEYS
            if _sweep_signature_value(sweep, key)
            != _sweep_signature_value(previous_sweep, key)
        ]
        if changed:
            raise MeasurementError(
                f"sweep_list not reused: changed {', '.join(changed)}"
            )


def collect_round(
    record_path: Path,
    arm: str,
    round_number: int,
    log_path: Path,
    state_path: Path,
) -> dict[str, Any]:
    """Validate and store one captured round in the measurement record."""
    if arm not in ARMS:
        raise MeasurementError(f"arm must be one of {ARMS}")
    if not 1 <= round_number <= REQUIRED_ROUNDS:
        raise MeasurementError(f"round must be 1..{REQUIRED_ROUNDS}")
    record = _read_json(record_path)
    arm_data = record.get("arms", {}).get(arm)
    if not isinstance(arm_data, dict):
        raise MeasurementError(f"record has no arm {arm!r}")
    rounds = arm_data.setdefault("rounds", {})
    key = str(round_number)
    if key in rounds:
        raise MeasurementError(f"{arm} round {round_number} already collected")
    if round_number != len(rounds) + 1:
        raise MeasurementError(
            f"{arm} rounds must be collected sequentially; expected {len(rounds) + 1}"
        )
    try:
        log_text = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise MeasurementError(f"cannot read log {log_path}: {exc}") from exc
    state = _read_json(state_path)
    cost_entries = parse_cost_block(log_text)
    roster = _reviewer_names(state)
    if not roster and not cost_entries:
        raise MeasurementError("no reviewer capture found in log or state")
    previous_sweep: Any = None
    if round_number > 1:
        previous_sweep = rounds[str(round_number - 1)].get("sweep_list")
    sweep = state.get("sweep_list")
    _validate_sweep(arm, sweep, record, previous_sweep)
    round_record = {
        "arm": arm,
        "round": round_number,
        "collected_at": datetime.now(UTC).isoformat(),
        "reviewers": _merge_reviewers(roster, cost_entries),
        "reviewers_invoked": state.get("reviewers_invoked", []),
        "review_summary": state.get("review_summary"),
        "open_findings": state.get("open_findings", []),
        "sweep_list": sweep,
        "sweep_observations": parse_sweep_lines(log_text),
    }
    rounds[key] = round_record
    _write_json(record_path, record)
    return round_record


def _sum_usage(reviewers: list[dict[str, Any]]) -> dict[str, float] | None:
    if not reviewers:
        return None
    totals: dict[str, float] = {}
    for reviewer in reviewers:
        usage = reviewer.get("usage")
        if not isinstance(usage, dict):
            return None
        for key, value in usage.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                totals[key] = totals.get(key, 0) + value
    return totals or None


def _round_totals(round_record: dict[str, Any]) -> dict[str, Any]:
    reviewers = round_record.get("reviewers", [])
    totals: dict[str, Any] = {}
    for field in COST_FIELDS:
        values = [reviewer.get(field) for reviewer in reviewers]
        totals[field] = (
            sum(values)
            if values and all(isinstance(value, (int, float)) for value in values)
            else None
        )
    totals["usage"] = _sum_usage(reviewers)
    totals["measured"] = bool(reviewers) and all(
        reviewer.get("status") == "measured" for reviewer in reviewers
    )
    return totals


def _stats(values: list[float]) -> dict[str, Any] | None:
    if not values:
        return None
    return {
        "n": len(values),
        "median": statistics.median(values),
        "min": min(values),
        "max": max(values),
        "spread": max(values) - min(values),
    }


def _checks(record: dict[str, Any], missing: list[str]) -> dict[str, bool]:
    all_rounds = [
        record["arms"][arm]["rounds"][str(index)]
        for arm in ARMS
        for index in range(1, REQUIRED_ROUNDS + 1)
        if str(index) in record.get("arms", {}).get(arm, {}).get("rounds", {})
    ]
    rosters = {
        tuple(sorted(row["agent"] for row in round_record.get("reviewers", [])))
        for round_record in all_rounds
    }
    sweeps_valid = True
    for index in range(1, REQUIRED_ROUNDS + 1):
        with_round = record["arms"]["with"]["rounds"].get(str(index))
        without_round = record["arms"]["without"]["rounds"].get(str(index))
        if with_round is None or without_round is None:
            sweeps_valid = False
            continue
        try:
            _validate_sweep("without", without_round.get("sweep_list"), record, None)
            _validate_sweep(
                "with",
                with_round.get("sweep_list"),
                record,
                record["arms"]["with"]["rounds"]
                .get(str(index - 1), {})
                .get("sweep_list")
                if index > 1
                else None,
            )
        except MeasurementError:
            sweeps_valid = False
    return {
        "complete": not missing,
        "same_reviewer_roster": len(rosters) == 1 and not missing,
        "sweep_anchor_checks": sweeps_valid and not missing,
        "all_rounds_measured": bool(all_rounds)
        and all(_round_totals(round_record)["measured"] for round_record in all_rounds),
    }


def build_report(record: dict[str, Any]) -> dict[str, Any]:
    """Build the paired median/spread report; never invent missing rounds."""
    missing = [
        f"{arm} round {index}"
        for arm in ARMS
        for index in range(1, REQUIRED_ROUNDS + 1)
        if str(index) not in record.get("arms", {}).get(arm, {}).get("rounds", {})
    ]
    checks = _checks(record, missing)
    arms: dict[str, Any] = {}
    for arm in ARMS:
        rounds = record.get("arms", {}).get(arm, {}).get("rounds", {})
        round_records = [
            rounds[str(index)]
            for index in range(1, REQUIRED_ROUNDS + 1)
            if str(index) in rounds
        ]
        totals = [_round_totals(round_record) for round_record in round_records]
        metrics = {
            field: _stats(
                [t[field] for t in totals if isinstance(t[field], (int, float))]
            )
            for field in COST_FIELDS
        }
        arms[arm] = {"rounds": round_records, "totals": totals, "metrics": metrics}
    comparison: dict[str, Any] = {}
    if not missing:
        for field in COST_FIELDS:
            with_stats = arms["with"]["metrics"][field]
            without_stats = arms["without"]["metrics"][field]
            if with_stats is None or without_stats is None:
                continue
            comparison[field] = {
                "with_minus_without_median": (
                    with_stats["median"] - without_stats["median"]
                ),
            }
    return {
        "schema_version": 1,
        "generated_at": datetime.now(UTC).isoformat(),
        "branch": record.get("branch"),
        "base": record.get("base"),
        "commit": record.get("commit"),
        "missing_rounds": missing,
        "checks": checks,
        "complete": all(checks.values()),
        "arms": arms,
        "comparison": comparison,
        "verdict": "operator-review-required" if all(checks.values()) else "incomplete",
    }


def _fmt(value: Any) -> str:
    return "-" if value is None else str(value)


def render_markdown(report: dict[str, Any]) -> str:
    """Render the measurement report for the operator's record."""
    lines = [
        "# B5 review sweep-list measurement report",
        "",
        f"- branch: `{report.get('branch')}`",
        f"- base: `{report.get('base')}`",
        f"- commit: `{report.get('commit')}`",
        f"- complete: **{report['complete']}**",
        f"- verdict: `{report['verdict']}`",
        "",
        "## Checks",
        "",
    ]
    for name, ok in report["checks"].items():
        lines.append(f"- {name}: {'PASS' if ok else 'FAIL'}")
    if report["missing_rounds"]:
        lines.extend(["", "Missing rounds: " + ", ".join(report["missing_rounds"])])
    lines.extend(
        [
            "",
            "## Per-round totals",
            "",
            "| arm | round | duration_ms | num_turns | total_cost_usd | usage | sweep_anchor | age_s |",
            "|---|---|---|---|---|---|---|---|",
        ]
    )
    for arm in ARMS:
        for round_record, total in zip(
            report["arms"][arm]["rounds"], report["arms"][arm]["totals"], strict=True
        ):
            sweep = round_record.get("sweep_list") or {}
            observations = round_record.get("sweep_observations") or []
            age = observations[-1]["age_s"] if observations else None
            lines.append(
                "| "
                + " | ".join(
                    [
                        arm,
                        str(round_record["round"]),
                        _fmt(total["duration_ms"]),
                        _fmt(total["num_turns"]),
                        _fmt(total["total_cost_usd"]),
                        _fmt(total["usage"]),
                        _fmt(sweep.get("anchor_commit")),
                        _fmt(age),
                    ]
                )
                + " |"
            )
    lines.extend(
        [
            "",
            "## Reviewer records",
            "",
            "| arm | round | agent | status | duration_ms | num_turns | total_cost_usd | usage |",
            "|---|---|---|---|---|---|---|---|",
        ]
    )
    for arm in ARMS:
        for round_record in report["arms"][arm]["rounds"]:
            for reviewer in round_record.get("reviewers", []):
                lines.append(
                    "| "
                    + " | ".join(
                        [
                            arm,
                            str(round_record["round"]),
                            _fmt(reviewer.get("agent")),
                            _fmt(reviewer.get("status")),
                            _fmt(reviewer.get("duration_ms")),
                            _fmt(reviewer.get("num_turns")),
                            _fmt(reviewer.get("total_cost_usd")),
                            _fmt(reviewer.get("usage")),
                        ]
                    )
                    + " |"
                )
    lines.extend(
        [
            "",
            "## Medians and spread",
            "",
            "| arm | field | n | median | min | max | spread |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    for arm in ARMS:
        for field in COST_FIELDS:
            stats = report["arms"][arm]["metrics"][field]
            if stats is None:
                continue
            lines.append(
                f"| {arm} | {field} | {stats['n']} | {stats['median']} | "
                f"{stats['min']} | {stats['max']} | {stats['spread']} |"
            )
    if report["comparison"]:
        lines.extend(["", "## Median delta (with - without)", ""])
        for field, delta in report["comparison"].items():
            lines.append(f"- {field}: {delta['with_minus_without_median']}")
    return "\n".join(lines) + "\n"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    prepare = sub.add_parser("prepare")
    prepare.add_argument("--repo", required=True, type=Path)
    prepare.add_argument("--branch", required=True)
    prepare.add_argument("--record", required=True, type=Path)
    prepare.add_argument("--base-ref", default="main")
    prepare.add_argument("--without-commit", default=DEFAULT_WITHOUT_COMMIT)
    prepare.add_argument("--with-commit", default="main")
    prepare.add_argument("--worktrees-dir", type=Path)
    prepare.add_argument("--b5-commit", default=B5_COMMIT)
    collect = sub.add_parser("collect")
    collect.add_argument("--record", required=True, type=Path)
    collect.add_argument("--arm", required=True, choices=ARMS)
    collect.add_argument("--round", required=True, type=int)
    collect.add_argument("--log", required=True, type=Path)
    collect.add_argument("--state", required=True, type=Path)
    report = sub.add_parser("report")
    report.add_argument("--record", required=True, type=Path)
    report.add_argument("--markdown", type=Path)
    report.add_argument("--json-out", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "prepare":
            record = prepare_measurement(
                args.repo,
                args.branch,
                args.record,
                base_ref=args.base_ref,
                without_ref=args.without_commit,
                with_ref=args.with_commit,
                worktrees_dir=args.worktrees_dir,
                b5_ref=args.b5_commit,
            )
            print(f"prepared {args.record} ({len(record['arms'])} arms)")
            return 0
        if args.command == "collect":
            record = collect_round(
                args.record, args.arm, args.round, args.log, args.state
            )
            print(f"collected {record['arm']} round {record['round']}")
            return 0
        record = _read_json(args.record)
        report = build_report(record)
        if args.json_out:
            _write_json(args.json_out, report)
        if args.markdown:
            args.markdown.parent.mkdir(parents=True, exist_ok=True)
            args.markdown.write_text(render_markdown(report), encoding="utf-8")
        print(render_markdown(report))
        return 0 if report["complete"] else 1
    except MeasurementError as exc:
        print(f"error: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
