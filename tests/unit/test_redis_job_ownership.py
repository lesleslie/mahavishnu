"""Guard: the fleet's Redis is plain Redis under Homebrew, not a Bifrost job.

req: REQ-ROUTING-009

The Bifrost gateway is being dismantled, and its Redis Stack instance went with
it. The *server* on 6379 stayed — it is shared fleet infrastructure, not the
gateway's to delete — but it is now plain Redis 8.12.1 (core only, no Stack
modules) running as the Homebrew service ``sh.brew.redis``.

Two classes of assertion live here:

- The repository must not reintroduce the Bifrost-era machinery. These run
  everywhere and need nothing installed.
- The live service, when one is reachable, must serve plain Redis on
  loopback. These skip when Redis is not running, so CI stays green.

The repo-side assertions are the ones that bite: the failure mode this guards
against is somebody re-adding a ``ai.bifrost.redis-stack`` plist or a
``redis-stack-ctl`` script without noticing that the whole point was for
Homebrew to own the service.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

#: The launchd job's own files, retired 2026-12-05.
RETIRED_FILES = (
    "config/launchd/ai.bifrost.redis-stack.plist",
    "mahavishnu/launchd_templates/ai.bifrost.redis-stack.plist",
    "scripts/redis-stack-bifrost.zsh",
    "scripts/redis-stack-ctl",
)

#: The launchd label the retirement was about.
RETIRED_LABEL = "ai.bifrost.redis-stack"

#: Directories that could reintroduce the label.
LAUNCHD_AND_SCRIPT_DIRS = (
    "config/launchd",
    "mahavishnu/launchd_templates",
    "scripts",
    ".claude",
)

#: Modules the Stack build carried. The fleet issues no FT.*/JSON.*/TS.*/BF.*
#: command, so a plain Redis has no reason to load any of them.
STACK_MODULES = ("search", "json", "timeseries", "bf")


def _redis_cli() -> str | None:
    """Return a usable redis-cli path, or None."""
    candidates = (
        "/usr/local/opt/redis/bin/redis-cli",
        "/opt/homebrew/opt/redis/bin/redis-cli",
        shutil.which("redis-cli") or "",
    )
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def _redis_cli_output(*args: str) -> str | None:
    """Run redis-cli and return its stdout, or None if it could not connect."""
    cli = _redis_cli()
    if cli is None:
        return None
    try:
        proc = subprocess.run(
            [cli, *args],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except OSError, subprocess.SubprocessError:
        return None
    if "Could not connect" in proc.stdout or "Connection refused" in proc.stdout:
        return None
    return proc.stdout


def test_retired_redis_files_are_absent() -> None:
    """The retired launchd job's files must not come back."""
    still_present = [
        relative for relative in RETIRED_FILES if (REPO_ROOT / relative).exists()
    ]
    assert not still_present, f"the retired Redis job's files are back: {still_present}"


def test_no_repo_file_declares_the_retired_job_label() -> None:
    """No plist or script may reintroduce the Bifrost-named Redis job."""
    offenders: list[str] = []
    for directory in LAUNCHD_AND_SCRIPT_DIRS:
        base = REPO_ROOT / directory
        if not base.is_dir():
            continue
        for pattern in ("**/*.plist", "**/*.zsh", "**/*.sh"):
            for path in base.glob(pattern):
                # Skip vendored trees and other sessions' worktree checkouts
                # under .claude/worktrees — those are separate checkouts of
                # this repo at other commits, not files this tree ships.
                if ".venv" in path.parts or "node_modules" in path.parts:
                    continue
                if "worktrees" in path.parts:
                    continue
                try:
                    text = path.read_text(errors="ignore")
                except OSError:
                    continue
                if RETIRED_LABEL in text:
                    offenders.append(str(path.relative_to(REPO_ROOT)))
    assert not offenders, f"these files still declare {RETIRED_LABEL}: {offenders}"


@pytest.mark.skipif(sys.platform != "darwin", reason="launchctl is macOS-only")
def test_no_retired_launchd_job_is_loaded() -> None:
    """The retired job must not be registered with launchd."""
    if shutil.which("launchctl") is None:
        pytest.skip("launchctl not available")
    proc = subprocess.run(
        ["launchctl", "list"],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert RETIRED_LABEL not in proc.stdout, (
        f"{RETIRED_LABEL} is loaded again; Homebrew owns this service now"
    )


def test_running_redis_loads_no_stack_modules() -> None:
    """The live server must not carry the Stack modules."""
    output = _redis_cli_output("MODULE", "LIST")
    if output is None:
        pytest.skip("no reachable Redis on 6379")
    lowered = output.lower()
    loaded = [
        module
        for module in STACK_MODULES
        if f"name\n{module}" in lowered or f" {module} " in lowered
    ]
    assert not loaded, f"the running server loaded Stack modules: {loaded}"


def test_running_redis_binds_to_loopback_only() -> None:
    """The fleet's Redis must not be reachable off-host."""
    output = _redis_cli_output("CONFIG", "GET", "bind")
    if output is None:
        pytest.skip("no reachable Redis on 6379")
    # CONFIG GET answers "<key>\n<value>"; the value is one or more addresses.
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if len(lines) < 2:
        pytest.skip("bind not reported")
    addresses = lines[1].split()
    if not addresses:
        pytest.skip("bind not reported")
    for address in addresses:
        assert address.startswith("127.") or address in ("::1", "-::1"), (
            f"Redis is bound to {address}, not loopback"
        )
