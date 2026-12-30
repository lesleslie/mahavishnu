#!/usr/bin/env python3
"""Turn-end WIP checkpoint commit for Pax sessions working directly on `main`.

Pax has no auto-commit of its own, and Session-Buddy's checkpoint refuses to
stage on the main checkout unless given explicit files. A free-flowing session
on a shared `main` therefore leaves its edits uncommitted, where another
session's checkout/reset/rebase can overwrite them.

This hook closes that gap without sweeping unrelated dirty state:

- ``record`` (on ``user_prompt_submit`` and ``session_start``) saves a
  per-session baseline: every path ``git status`` reports as dirty or untracked,
  with its status code and a content digest.
- ``commit`` (on ``turn_end``, ``pre_compact`` and ``session_end``) recomputes
  that map and commits only the paths whose status or content changed since the
  baseline. Files that were already dirty and untouched are left alone, so a
  second session's work on the same checkout is not swept in.
- The commit is a local WIP snapshot only: ``git commit --no-verify
  --no-gpg-sign``, never a push. Repo pre-commit hooks can take minutes (the
  quality gate is Crackerjack at merge time); a checkpoint is for recovery.
- Skips when the checkout is clean, outside a git work tree, or in the middle
  of a merge, rebase, cherry-pick, revert, bisect, or an unresolved index.
- Never blocks a turn: every failure is logged and the hook exits 0.

State lives under ``~/.config/pydantic-ai-pax/hooks/state/auto-commit/``
(override with ``PAX_AUTO_COMMIT_STATE_DIR``; disable with
``PAX_AUTO_COMMIT_DISABLE=1``).
"""

from __future__ import annotations

from datetime import UTC, datetime
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

STATE_DIR = Path(
    os.environ.get("PAX_AUTO_COMMIT_STATE_DIR")
    or Path.home() / ".config" / "pydantic-ai-pax" / "hooks" / "state" / "auto-commit"
)
"""Where per-session baselines and the hook log live."""

LOG_FILE = STATE_DIR / "auto-commit.log"

GIT_TIMEOUT = 15.0
"""Seconds any single git call may take before the hook gives up."""

MAX_HASH_BYTES = 8 * 1024 * 1024
"""Files larger than this are compared by size and mtime instead of content."""

_OPERATION_MARKERS = (
    "MERGE_HEAD",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "BISECT_LOG",
    "rebase-merge",
    "rebase-apply",
)
"""Entries in the git directory that mean another operation owns the tree."""

_SAFE_KEY = re.compile(r"[^A-Za-z0-9._-]+")


def _log(message: str) -> None:
    """Append one line to the hook log, trimming the log when it grows large."""
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with LOG_FILE.open("a", encoding="utf-8") as handle:
            handle.write(f"{stamp} {message}\n")
        if LOG_FILE.stat().st_size > 2 * 1024 * 1024:
            lines = LOG_FILE.read_text(encoding="utf-8").splitlines()
            LOG_FILE.write_text("\n".join(lines[-500:]) + "\n", encoding="utf-8")
    except OSError:
        pass


def _session_key(session_id: str, cwd: str) -> str:
    """A filesystem-safe state key for the session."""
    cleaned = _SAFE_KEY.sub("_", session_id).strip("._") or ""
    if cleaned:
        return cleaned[:120]
    return hashlib.sha1(cwd.encode("utf-8", "surrogateescape")).hexdigest()[:16]


def _state_file(session_id: str, cwd: str) -> Path:
    return STATE_DIR / f"{_session_key(session_id, cwd)}.json"


def _git(
    repo: Path, *args: str, input: bytes | None = None
) -> subprocess.CompletedProcess[bytes]:
    """Run one git command in `repo`, with prompts disabled and a short timeout."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    try:
        return subprocess.run(
            ["git", "-C", str(repo), *args],
            input=input,
            capture_output=True,
            env=env,
            timeout=GIT_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return subprocess.CompletedProcess(
            ["git", *args], 1, b"", str(exc).encode("utf-8", "replace")
        )


def _git_text(repo: Path, *args: str) -> str | None:
    result = _git(repo, *args)
    if result.returncode != 0:
        return None
    return result.stdout.decode("utf-8", "replace").strip()


def repo_root(cwd: str) -> Path | None:
    """The working tree root holding `cwd`, or `None` outside a git checkout."""
    if not cwd or not Path(cwd).is_dir():
        return None
    result = _git(Path(cwd), "rev-parse", "--show-toplevel")
    if result.returncode != 0:
        return None
    path = result.stdout.decode("utf-8", "surrogateescape").strip()
    return Path(path) if path else None


def _digest(path: Path) -> str:
    """A content fingerprint for one worktree path (missing/link/big-aware)."""
    try:
        info = path.lstat()
    except OSError:
        return "missing"
    if stat.S_ISLNK(info.st_mode):
        try:
            return "link:" + os.readlink(path)
        except OSError:
            return "link:unreadable"
    if stat.S_ISDIR(info.st_mode):
        return "dir"
    if not stat.S_ISREG(info.st_mode):
        return "other"
    if info.st_size > MAX_HASH_BYTES:
        return f"big:{info.st_size}:{info.st_mtime_ns}"
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
    except OSError:
        return "unreadable"
    return digest.hexdigest()


def status_map(repo: Path) -> dict[str, str]:
    """Every dirty or untracked path in `repo`, mapped to its status and digest."""
    result = _git(
        repo, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames"
    )
    if result.returncode != 0:
        return {}
    paths: dict[str, str] = {}
    for entry in result.stdout.split(b"\0"):
        if len(entry) < 4:
            continue
        code = entry[:2].decode("ascii", "replace")
        relative = os.fsdecode(entry[3:])
        paths[relative] = f"{code}:{_digest(repo / relative)}"
    return paths


def snapshot(repo: Path) -> dict[str, object]:
    """A baseline of `repo`: HEAD and every path dirty or untracked right now."""
    return {
        "repo": str(repo),
        "head": _git_text(repo, "rev-parse", "HEAD") or "",
        "paths": status_map(repo),
    }


def _load_state(path: Path) -> dict[str, object] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    return data if isinstance(data, dict) else None


def _save_state(path: Path, state: dict[str, object]) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")
        temp.replace(path)
    except OSError as exc:
        _log(f"state save failed: {exc}")


def changed_paths(baseline: dict[str, str], current: dict[str, str]) -> list[str]:
    """Paths whose status or content changed since `baseline` and are still dirty."""
    return sorted(
        path for path, value in current.items() if baseline.get(path) != value
    )


def operation_in_progress(repo: Path) -> str | None:
    """Name the git operation owning `repo` right now, or `None` when free."""
    git_dir = _git_text(repo, "rev-parse", "--absolute-git-dir")
    if git_dir is None:
        return "no git dir"
    base = Path(git_dir)
    for marker in _OPERATION_MARKERS:
        if (base / marker).exists():
            return marker
    unmerged = _git(repo, "ls-files", "-u")
    if unmerged.returncode == 0 and unmerged.stdout.strip():
        return "unmerged index entries"
    return None


def _safe_relative(paths: list[str]) -> list[str]:
    """Drop any path that is absolute, empty, or escapes the repository root."""
    kept: list[str] = []
    for raw in paths:
        if not raw or raw.startswith("/") or "\0" in raw:
            continue
        parts = Path(raw).parts
        if not parts or ".." in parts:
            continue
        kept.append(raw)
    return kept


def _commit_paths(repo: Path, paths: list[str], *, session_id: str) -> str | None:
    """Stage `paths` and create the WIP checkpoint commit; its short sha or `None`."""
    safe = _safe_relative(paths)
    if not safe:
        return None
    data = b"\0".join(os.fsencode(path) for path in safe) + b"\0"
    staged = _git(
        repo, "add", "-A", "--pathspec-from-file=-", "--pathspec-file-nul", input=data
    )
    if staged.returncode != 0:
        _log("add failed: " + staged.stderr.decode("utf-8", "replace").strip()[:300])
        return None
    diff = _git(repo, "diff", "--cached", "--quiet")
    if diff.returncode == 0:
        return None
    if diff.returncode != 1:
        _log(
            "diff check failed: " + diff.stderr.decode("utf-8", "replace").strip()[:300]
        )
        return None
    stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
    short = (session_id or "session")[:8]
    message = f"checkpoint: {repo.name} turn auto-commit ({short}) - {stamp}"
    committed = _git(
        repo, "commit", "--no-verify", "--no-gpg-sign", "-q", "-m", message
    )
    if committed.returncode != 0:
        _log(
            "commit failed: "
            + committed.stderr.decode("utf-8", "replace").strip()[:300]
        )
        return None
    return _git_text(repo, "rev-parse", "--short", "HEAD")


def _payload_cwd(payload: dict[str, object]) -> str:
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd and Path(cwd).is_dir():
        return cwd
    return os.getcwd()


def _payload_session(payload: dict[str, object]) -> str:
    value = payload.get("session_id")
    return value if isinstance(value, str) else ""


def _commit_changed(
    repo: Path, baseline: dict[str, str], *, session_id: str
) -> tuple[str | None, bool]:
    """Commit changed paths; return `(sha, retryable)` where `retryable` means no block."""
    paths = changed_paths(baseline, status_map(repo))
    if not paths:
        return None, False
    blocked = operation_in_progress(repo)
    if blocked is not None:
        _log(f"skipped ({repo.name}): {blocked}")
        return None, False
    sha = _commit_paths(repo, paths, session_id=session_id)
    if sha is not None:
        _log(f"committed {sha} ({repo.name}): {len(paths)} path(s)")
        return sha, False
    return None, True


def _baseline_paths(state: dict[str, object] | None) -> dict[str, str]:
    """The saved `paths` map of a baseline state, or an empty map."""
    paths = state.get("paths") if state is not None else None
    return paths if isinstance(paths, dict) else {}


def _stamp(state: dict[str, object], session_id: str) -> dict[str, object]:
    state["session_id"] = session_id
    state["updated_at"] = datetime.now(UTC).isoformat()
    return state


def record(cwd: str, session_id: str) -> None:
    """Commit any leftovers from the last turn, then save a fresh baseline."""
    repo = repo_root(cwd)
    if repo is None:
        return
    state_path = _state_file(session_id, cwd)
    previous = _load_state(state_path)
    if previous is None:
        _log(f"baseline recorded ({repo.name}) without a prior one")
    elif previous.get("repo") == str(repo):
        _commit_changed(repo, _baseline_paths(previous), session_id=session_id)
    _save_state(state_path, _stamp(snapshot(repo), session_id))


def commit(cwd: str, session_id: str, *, final: bool = False) -> str | None:
    """Commit the paths this session changed since its baseline; return the sha."""
    repo = repo_root(cwd)
    if repo is None:
        return None
    state_path = _state_file(session_id, cwd)
    previous = _load_state(state_path)
    if previous is None or previous.get("repo") != str(repo):
        # No baseline recorded for this checkout: record one and do not sweep.
        _save_state(state_path, _stamp(snapshot(repo), session_id))
        _log(f"baseline recorded ({repo.name}) without a prior one")
        return None
    sha, retryable = _commit_changed(
        repo, _baseline_paths(previous), session_id=session_id
    )
    if retryable:
        return None  # Leave the baseline in place so the next turn retries.
    _refresh(state_path, snapshot(repo), session_id, final)
    return sha


def _refresh(
    path: Path,
    current: dict[str, object],
    session_id: str,
    final: bool,
) -> None:
    if final:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        return
    _save_state(path, _stamp(current, session_id))


def main(argv: list[str] | None = None) -> int:
    """Read the hook payload on stdin and record or commit; always returns 0."""
    args = list(sys.argv[1:] if argv is None else argv)
    mode = args[0] if args else ""
    if os.environ.get("PAX_AUTO_COMMIT_DISABLE") == "1":
        return 0
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            payload = {}
        cwd = _payload_cwd(payload)
        session_id = _payload_session(payload)
        if not mode:
            event = str(payload.get("hook_event_name") or "")
            mode = (
                "record" if event in ("UserPromptSubmit", "SessionStart") else "commit"
            )
        if mode == "record":
            record(cwd, session_id)
        elif mode == "commit":
            final = str(payload.get("hook_event_name") or "") == "SessionEnd"
            commit(cwd, session_id, final=final)
        elif mode == "end":
            commit(cwd, session_id, final=True)
    except Exception as exc:  # noqa: BLE001 - a hook must never break a turn
        _log(f"hook error: {type(exc).__name__}: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
