"""Shared helpers for scanning the tracked tree in a leak guard.

Two guards scan the tracked tree for a secret: the one for proprietary
repository names, and the one for absolute home paths. They must agree on
*what* is scanned, or a file one of them ignores is a hole in the other.
So the enumeration lives here, once.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

#: Files larger than this are not prose and are not scanned.
MAX_SCAN_BYTES = 2 * 1024 * 1024


def committable_files(repo_root: Path) -> list[Path]:
    """Files git would accept a commit of, as absolute paths.

    The guards scan this set rather than the raw filesystem. A filesystem
    walk reaches into archives, virtualenvs and caches -- every one of
    them is gitignored, and each is a chance for a guard to fail on
    content nobody can commit.
    """
    completed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=repo_root,
        capture_output=True,
        check=True,
        text=True,
    )
    return [repo_root / name for name in completed.stdout.split("\0") if name]


def read_text(path: Path) -> str | None:
    """The file's text, or None when it is not text worth scanning."""
    try:
        if path.stat().st_size > MAX_SCAN_BYTES:
            return None
        raw = path.read_bytes()
    except OSError:
        return None
    if b"\0" in raw[:8192]:
        return None
    return raw.decode("utf-8", errors="replace")
