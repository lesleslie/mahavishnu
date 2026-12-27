#!/usr/bin/env python3
"""SessionStart hook: inject read-only lane facts about the checkout.

Pax fires ``session_start`` on startup, resume, and plugin reload. This
hook prints one short ``hookSpecificOutput.additionalContext`` block
describing the git checkout the session is about to work in — repo,
branch, whether cwd is the main checkout or a linked worktree, and how
many tracked files are modified — so the first run can choose its
execution lane (stay on main, work in a worktree, or dispatch with
worktree isolation) with the facts in hand.

It emits facts only: no verdict, no model call, and it never looks at
the prompt. The rule for what to do with the facts lives in AGENTS.md.
Module load is stdlib-only. Every git call is read-only
(``GIT_OPTIONAL_LOCKS=0``, ``GIT_TERMINAL_PROMPT=0``) and has a short
timeout. Outside a git work tree — or on any error — it prints nothing
and exits 0.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

GIT_TIMEOUT = 1.5

_GIT_ENV = {
    **os.environ,
    "GIT_OPTIONAL_LOCKS": "0",
    "GIT_TERMINAL_PROMPT": "0",
    "LC_ALL": "C",
}


def _git(cwd: str, *args: str) -> str | None:
    """Run one read-only git query; ``None`` on any failure or timeout."""
    try:
        result = subprocess.run(  # nosec B603 — argv-list; cwd is the session directory
            ["git", "-C", cwd, *args],
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT,
            env=_GIT_ENV,
            check=False,
        )
    except OSError, subprocess.SubprocessError:
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def _git_dirs(cwd: str) -> tuple[str, str] | None:
    """Absolute ``(git_dir, common_dir)`` for ``cwd``.

    Equal on a main checkout; unequal in a linked worktree (and in a
    submodule, which the caller filters out separately).
    """
    combined = _git(
        cwd,
        "rev-parse",
        "--path-format=absolute",
        "--git-dir",
        "--git-common-dir",
    )
    if combined:
        lines = combined.splitlines()
        if len(lines) == 2 and all(lines):
            return lines[0], lines[1]
    git_dir = _git(cwd, "rev-parse", "--git-dir")
    common_dir = _git(cwd, "rev-parse", "--git-common-dir")
    if git_dir is None or common_dir is None:
        return None
    return (
        str((Path(cwd) / git_dir).resolve()),
        str((Path(cwd) / common_dir).resolve()),
    )


def _lane_facts(cwd: str) -> str | None:
    """One line of read-only facts about the checkout, or ``None`` outside git."""
    if not cwd or not Path(cwd).is_dir():
        return None
    inside = _git(cwd, "rev-parse", "--is-inside-work-tree")
    if inside != "true":
        return None
    dirs = _git_dirs(cwd)
    if dirs is None:
        return None
    git_dir, common_dir = dirs
    is_worktree = Path(git_dir) != Path(common_dir)
    if is_worktree and _git(cwd, "rev-parse", "--show-superproject-working-tree"):
        # A submodule also has a separate git dir; it is not a linked worktree.
        is_worktree = False

    repo = Path(common_dir).parent.name
    if not repo:
        toplevel = _git(cwd, "rev-parse", "--show-toplevel")
        repo = Path(toplevel).name if toplevel else "unknown"

    branch = _git(cwd, "symbolic-ref", "--quiet", "--short", "HEAD")
    if not branch:
        sha = _git(cwd, "rev-parse", "--short", "HEAD")
        branch = f"detached at {sha}" if sha else "unknown"

    parts = [
        f"repo={repo}",
        f"branch={branch}",
        "checkout="
        + ("linked worktree" if is_worktree else "main checkout (not a linked worktree)"),
    ]
    status = _git(cwd, "status", "--porcelain", "--untracked-files=no")
    if status is not None:
        count = len(status.splitlines()) if status else 0
        parts.append(f"tracked_changes={count} (tracked modifications only)")
    return "Lane facts at session start (read-only): " + "; ".join(parts)


def _payload_cwd() -> str:
    """The session directory from the hook payload, else the process cwd."""
    try:
        raw = sys.stdin.read()
    except Exception:  # noqa: BLE001 — hook handler; broad catch is the documented contract
        raw = ""
    if raw.strip():
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        if isinstance(data, dict):
            cwd = data.get("cwd")
            if isinstance(cwd, str) and cwd:
                return cwd
    return os.getcwd()


def main() -> int:
    try:
        facts = _lane_facts(_payload_cwd())
        if facts:
            print(
                json.dumps(
                    {
                        "hookSpecificOutput": {
                            "hookEventName": "SessionStart",
                            "additionalContext": facts,
                        }
                    }
                )
            )
    except Exception:  # noqa: BLE001 — fail-open; a hook failure never blocks session start
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
