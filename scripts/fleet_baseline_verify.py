#!/usr/bin/env python3
"""Measure the Bodai fleet's green baseline, one repository at a time.

# Implements: REQ-GREENBASE-002 — the fleet's suites must never run
# concurrently.

This module is the anchor REQ-GREENBASE-002's declaration names. That
requirement is a process rule ("measured one repo at a time"); the sibling
repos are its subject, not its implementation, and the audit confirms a
requirement by finding its id in a .py file — so the declaration points at
this file, and the marker above is what the audit finds.

The rule this script exists to enforce is not folklore. Per Bodai
m#10085, concurrent suites manufacture load-induced failures that look
exactly like defects: on 2026-11-22, session-buddy's contended full
suite reported 220 failures, and re-running the 45 affected files alone
on a quiet machine reported 23. Separately, akosha's MCP entrypoint was
SIGKILLed at 18 s against its own 20 s subprocess ceiling while several
suites ran at once, and passes in 18.10 s alone.

So this runner:

* walks the fleet in a fixed order and runs exactly one suite at a time;
* holds an exclusive advisory lock for the whole run, so a second
  invocation cannot overlap this one - the lock is released by the kernel
  if the process dies, so a crashed run cannot wedge the next one;
* records the pass/fail/warning counts per repository, so a baseline is
  a number you can compare against rather than a feeling.

Usage::

    python scripts/fleet_baseline_verify.py                    # the whole fleet
    python scripts/fleet_baseline_verify.py --repo mcp-common   # one repo
    python scripts/fleet_baseline_verify.py --out /tmp/baseline  # where to write

Each repository's own virtualenv is used (``<repo>/.venv/bin/pytest``);
a repository without one is reported as skipped, not silently passed.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

# The fleet, in a fixed order. Oneiric is the foundation, so it goes
# first; the rest follow the dependency order the ecosystem docs use.
FLEET: tuple[tuple[str, str], ...] = (
    ("mcp-common", "mcp-common"),
    ("oneiric", "oneiric"),
    ("akosha", "akosha"),
    ("crackerjack", "crackerjack"),
    ("mahavishnu", "mahavishnu"),
    ("session-buddy", "session-buddy"),
)

# Sibling repositories live next to this one.
REPO_ROOT = Path(__file__).resolve().parents[1]
FLEET_ROOT = REPO_ROOT.parent

LOCK_PATH = REPO_ROOT / ".fleet_baseline.lock"

SUMMARY_RE = re.compile(r"(\d+) (passed|failed|error|errors|skipped|warnings?)")


@dataclass
class RepoResult:
    """The outcome of one repository's suite."""

    name: str
    path: Path
    status: str = "pending"
    returncode: int | None = None
    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    warnings: int = 0
    duration_s: float = 0.0
    log_path: Path | None = None
    detail: str = ""


@dataclass
class FleetResult:
    """The outcome of the whole run."""

    repos: list[RepoResult] = field(default_factory=list)
    started_at: str = ""
    total_duration_s: float = 0.0


def _parse_counts(output: str) -> dict[str, int]:
    """Pull the pass/fail/warning counts out of pytest's summary line."""
    counts = {"passed": 0, "failed": 0, "errors": 0, "skipped": 0, "warnings": 0}
    for line in reversed(output.splitlines()):
        if "passed" not in line and "failed" not in line and "error" not in line:
            continue
        if " in " not in line:
            continue
        for number, label in SUMMARY_RE.findall(line):
            key = label.rstrip("s")
            if key == "warning":
                key = "warnings"
            if key in counts:
                counts[key] = max(counts[key], int(number))
        if counts["passed"] or counts["failed"]:
            break
    return counts


def _pytest_for(repo_path: Path) -> Path | None:
    """The repository's own pytest, or None when it has no virtualenv."""
    candidate = repo_path / ".venv" / "bin" / "pytest"
    return candidate if candidate.is_file() else None


def run_repo(name: str, repo_path: Path, out_dir: Path, timeout_s: int) -> RepoResult:
    """Run one repository's suite. Never runs concurrently with another."""
    result = RepoResult(name=name, path=repo_path)
    pytest = _pytest_for(repo_path)
    if pytest is None:
        result.status = "no-venv"
        result.detail = "no .venv/bin/pytest - skipped, not counted as a pass"
        return result

    out_dir.mkdir(parents=True, exist_ok=True)
    log_path = out_dir / f"{name}.txt"
    result.log_path = log_path

    argv = [
        str(pytest),
        "-q",
        "--no-cov",
        "-p",
        "no:randomly",
    ]
    started = time.monotonic()
    try:
        proc = subprocess.run(
            argv,
            cwd=str(repo_path),
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        output = proc.stdout + proc.stderr
        result.returncode = proc.returncode
    except subprocess.TimeoutExpired as exc:
        output = (exc.stdout or "") + (exc.stderr or "")
        if isinstance(output, bytes):  # pragma: no cover - defensive
            output = output.decode("utf-8", "replace")
        result.returncode = -1
        result.detail = f"timed out after {timeout_s}s"
    result.duration_s = time.monotonic() - started

    log_path.write_text(output, encoding="utf-8")
    counts = _parse_counts(output)
    result.passed = counts["passed"]
    result.failed = counts["failed"]
    result.errors = counts["errors"]
    result.skipped = counts["skipped"]
    result.warnings = counts["warnings"]

    if result.returncode == 0:
        result.status = "green"
    else:
        result.status = "red"
    return result


def acquire_lock() -> "fcntl.flock":
    """Take the fleet-wide lock. Released by the kernel if we die."""
    handle = LOCK_PATH.open("w")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        msg = (
            f"another fleet baseline run holds {LOCK_PATH}; "
            "the suites must never run concurrently (REQ-GREENBASE-002)"
        )
        raise SystemExit(msg) from exc
    handle.write(f"{os.getpid()}\n")
    handle.flush()
    return handle


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repo",
        action="append",
        help="run only this repository (repeatable); defaults to the whole fleet",
    )
    parser.add_argument(
        "--out",
        default="/tmp/fleet_baseline",
        help="directory for the per-repository logs (default: /tmp/fleet_baseline)",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=14_400,
        help="per-repository timeout in seconds (default: 14400 = 4h)",
    )
    args = parser.parse_args(argv)

    lock = acquire_lock()
    try:
        selected = [
            (name, FLEET_ROOT / path)
            for name, path in FLEET
            if not args.repo or name in args.repo
        ]
        if not selected:
            print(f"no repository matched {args.repo}", file=sys.stderr)
            return 2

        out_dir = Path(args.out)
        out_dir.mkdir(parents=True, exist_ok=True)

        fleet = FleetResult(started_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
        print(
            f"fleet baseline: {len(selected)} repositories, one at a time "
            f"(REQ-GREENBASE-002)"
        )
        for name, path in selected:
            print(f"=== {name} ===", flush=True)
            result = run_repo(name, path, out_dir, args.timeout)
            fleet.repos.append(result)
            print(
                f"  {name}: {result.status} "
                f"passed={result.passed} failed={result.failed} "
                f"errors={result.errors} skipped={result.skipped} "
                f"warnings={result.warnings} in {result.duration_s:.1f}s",
                flush=True,
            )
            if result.detail:
                print(f"  {name}: {result.detail}", flush=True)

        fleet.total_duration_s = sum(r.duration_s for r in fleet.repos)
        summary = {
            "started_at": fleet.started_at,
            "total_duration_s": fleet.total_duration_s,
            "repos": [
                {
                    "name": r.name,
                    "status": r.status,
                    "returncode": r.returncode,
                    "passed": r.passed,
                    "failed": r.failed,
                    "errors": r.errors,
                    "skipped": r.skipped,
                    "warnings": r.warnings,
                    "duration_s": round(r.duration_s, 1),
                    "log": str(r.log_path) if r.log_path else None,
                    "detail": r.detail,
                }
                for r in fleet.repos
            ],
        }
        (out_dir / "summary.json").write_text(
            json.dumps(summary, indent=2), encoding="utf-8"
        )

        red = [r for r in fleet.repos if r.status == "red"]
        print(f"\n=== fleet summary ({fleet.total_duration_s:.0f}s total) ===")
        for r in fleet.repos:
            print(
                f"  {r.name:16s} {r.status:8s} passed={r.passed:6d} "
                f"failed={r.failed:3d} errors={r.errors:3d} "
                f"warnings={r.warnings:6d}"
            )
        print(f"  summary written to {out_dir / 'summary.json'}")
        if red:
            print(f"  NOT GREEN: {[r.name for r in red]}")
            return 1
        print("  every repository green")
        return 0
    finally:
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        lock.close()


if __name__ == "__main__":
    sys.exit(main())
