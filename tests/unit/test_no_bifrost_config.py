"""Guard: the retired Bifrost gateway's configuration is gone from the fleet.

The Bifrost gateway was shut down on 2026-11-27 and its launch agents were
unloaded on 2026-11-28. Nothing in the fleet may point an LLM caller at it
any more:

* no MCP server's launchd plist declares a ``ONEIRIC_BIFROST_*`` key;
* the plist generator emits no retired key, and drops the retired keys when
  it rewrites a plist;
* the gateway's own launch agents are not installed;
* the shipped settings carry no live ``bifrost:`` block;
* the probe guard that kept a client off the gateway's Anthropic surface is
  gone, and no Claude Code settings file still registers it.

Two of those assertions are about the operator's own machine
(``~/Library/LaunchAgents`` and the generator under ``~/.claude``), so they
skip when the thing they inspect is not there. The settings assertion is
repo-relative and always runs.

Plan: ``docs/plans/2026-11-28-native-llm-routing-service-implementation.md``
(Task 3, extended by Task 10).
"""

from __future__ import annotations

from pathlib import Path
import re
import shlex
import shutil
import subprocess

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

#: The retired prefix. A key under it points a service's LLM traffic at the
#: gateway that no longer exists.
RETIRED_KEY_PREFIX = "ONEIRIC_BIFROST_"

#: The launch agents the gateway owned. They went with the gateway.
RETIRED_LAUNCH_AGENTS = (
    "ai.bifrost.gateway.plist",
    "ai.bifrost.cache-sweep.plist",
)

#: The launchd plists that make up the MCP fleet's services.
FLEET_PLIST_PATTERN = "com.mcp.*.plist"

#: The generator that writes the fleet's plists.
GENERATOR_RELATIVE_PATH = Path(".claude") / "scripts" / "mcp-launchd" / "mcp-ctl.sh"

#: The servers the generator writes an environment block for.
GENERATED_SERVERS = ("mahavishnu", "akosha", "session-buddy", "crackerjack")

#: The settings files the deployment is built from. ``settings/local.yaml``
#: is deliberately absent: it is operator-local and gitignored.
SETTINGS_FILES = (
    "settings/mahavishnu.yaml",
    "settings/mahavishnu.yaml.example",
)

#: The hook that kept a client off the retired gateway's Anthropic
#: surface. It existed only to guard a gateway that no longer runs.
PROBE_GUARD_FILENAME = "bifrost-anthropic-probe-guard.py"

#: The repository's copy of that hook.
REPO_PROBE_GUARD = Path(".claude") / "hooks" / PROBE_GUARD_FILENAME

#: The operator's installed copy of that hook.
HOME_PROBE_GUARD = Path.home() / ".claude" / "hooks" / PROBE_GUARD_FILENAME

#: The repository's Claude Code settings file.
REPO_CLAUDE_SETTINGS = Path(".claude") / "settings.json"

#: The operator's Claude Code settings file.
HOME_CLAUDE_SETTINGS = Path.home() / ".claude" / "settings.json"

_RETIRED_KEY_RE = re.compile(rf"{RETIRED_KEY_PREFIX}[A-Z0-9_]*")


def _launch_agents_dir() -> Path:
    """The operator's launchd agent directory."""
    return Path.home() / "Library" / "LaunchAgents"


def _generator_path() -> Path:
    """The fleet plist generator, wherever the operator keeps it."""
    return Path.home() / GENERATOR_RELATIVE_PATH


def _retired_keys(text: str) -> set[str]:
    """The retired Bifrost keys a body of text declares."""
    return set(_RETIRED_KEY_RE.findall(text))


def _retired_key_violations(agents_dir: Path) -> dict[str, set[str]]:
    """The retired keys each fleet plist declares, as plist name -> keys."""
    violations: dict[str, set[str]] = {}
    for plist in sorted(agents_dir.glob(FLEET_PLIST_PATTERN)):
        keys = _retired_keys(plist.read_text(encoding="utf-8", errors="replace"))
        if keys:
            violations[plist.name] = keys
    return violations


def _extract_shell_function(script: str, name: str) -> str | None:
    """The shell function *name*'s definition, or None when it is absent.

    The generator is a shell script the operator keeps outside the repo, so
    the function is lifted out of it textually and run on its own. The
    closing brace is the first line that is exactly ``}`` -- the generator
    writes its functions that way.
    """
    lines = script.splitlines()
    start: int | None = None
    for index, line in enumerate(lines):
        if line.startswith((f"{name}()", f"function {name}()")):
            start = index
            break
    if start is None:
        return None
    for index in range(start + 1, len(lines)):
        if lines[index].strip() == "}":
            return "\n".join(lines[start : index + 1])
    return None


def _generator_env_lines(generator: Path) -> list[str]:
    """The environment lines the generator writes for every server."""
    script = generator.read_text(encoding="utf-8", errors="replace")
    function = _extract_shell_function(script, "_server_env_lines")
    if function is None:
        pytest.skip(f"{generator} declares no _server_env_lines function")
    servers = " ".join(GENERATED_SERVERS)
    completed = subprocess.run(
        [
            "bash",
            "-c",
            f'{function}\nfor name in {servers}; do _server_env_lines "$name"; done',
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return [line for line in completed.stdout.splitlines() if line.strip()]


def test_no_fleet_service_declares_a_bifrost_setting() -> None:
    """No MCP server's plist may carry a retired Bifrost key."""
    agents_dir = _launch_agents_dir()
    if not agents_dir.is_dir():
        pytest.skip(f"{agents_dir} does not exist on this machine")

    violations = _retired_key_violations(agents_dir)

    assert not violations, (
        "retired Bifrost keys in the fleet's launch agents: "
        + ", ".join(
            f"{name}: {sorted(keys)}" for name, keys in sorted(violations.items())
        )
    )


def test_retired_key_scan_reports_a_planted_key(tmp_path: Path) -> None:
    """The scan is not vacuous: a planted retired key is reported.

    The real scan reads the operator's launch agents, where nothing
    retired is left to find. Without this control the guard would pass
    just as happily on a machine that still declares the retired key.
    """
    planted = tmp_path / "com.mcp.example.plist"
    planted.write_text(
        "    <key>ONEIRIC_BIFROST_ENABLED</key>\n    <string>true</string>\n",
        encoding="utf-8",
    )

    violations = _retired_key_violations(tmp_path)

    assert violations == {"com.mcp.example.plist": {"ONEIRIC_BIFROST_ENABLED"}}


def test_generator_emits_no_retired_bifrost_setting() -> None:
    """The plist generator's own environment block carries no retired key."""
    generator = _generator_path()
    if not generator.is_file():
        pytest.skip(f"{generator} is not present on this machine")
    if shutil.which("bash") is None:
        pytest.skip("bash is not available to run the generator's function")

    env_lines = _generator_env_lines(generator)

    retired = _retired_keys("\n".join(env_lines))
    assert not retired, f"the generator emits retired keys: {sorted(retired)}"


def test_generator_drops_the_retired_keys_when_it_rewrites_a_plist() -> None:
    """The generator still lists the retired keys as retired.

    The generator filters the retired keys out of every plist it writes.
    Without that filter a regeneration would hand the whole fleet a
    ``ONEIRIC_BIFROST_ENABLED=true`` again.
    """
    generator = _generator_path()
    if not generator.is_file():
        pytest.skip(f"{generator} is not present on this machine")

    script = generator.read_text(encoding="utf-8", errors="replace")
    match = re.search(r"^_RETIRED_ENV_KEYS=(.*)$", script, re.MULTILINE)

    assert match is not None, "the generator no longer declares _RETIRED_ENV_KEYS"
    retired = " ".join(shlex.split(match.group(1))).split()
    assert retired, "_RETIRED_ENV_KEYS is empty"
    assert "ONEIRIC_BIFROST_ENABLED" in retired, sorted(retired)
    assert any(key.startswith(RETIRED_KEY_PREFIX) for key in retired), sorted(retired)


def test_no_bifrost_launch_agent_or_settings_block() -> None:
    """The gateway's launch agents and settings block are gone."""
    agents_dir = _launch_agents_dir()
    if agents_dir.is_dir():
        for name in RETIRED_LAUNCH_AGENTS:
            assert not (agents_dir / name).exists(), f"{name} is still installed"

    for relative in SETTINGS_FILES:
        settings_path = REPO_ROOT / relative
        assert settings_path.is_file(), f"{relative} is missing"
        document = yaml.safe_load(settings_path.read_text(encoding="utf-8"))
        assert isinstance(document, dict), f"{relative} is not a mapping"
        assert "bifrost" not in document, f"{relative} still declares a bifrost block"


def test_the_probe_guard_hook_is_gone() -> None:
    """The retired gateway's probe guard is gone from the repository.

    The hook existed to stop a client asking the gateway's Anthropic
    surface for a model it does not serve. The gateway is gone, so the
    hook has nothing to guard.
    """
    hook = REPO_ROOT / REPO_PROBE_GUARD
    assert not hook.exists(), f"{hook} still exists"


def test_the_installed_probe_guard_hook_is_gone() -> None:
    """The operator's installed copy of the probe guard is gone too.

    Skipped when the operator keeps no ``~/.claude/hooks`` directory, so a
    machine that never had the hook still behaves like CI.
    """
    hooks_dir = HOME_PROBE_GUARD.parent
    if not hooks_dir.is_dir():
        pytest.skip(f"{hooks_dir} does not exist on this machine")

    assert not HOME_PROBE_GUARD.exists(), f"{HOME_PROBE_GUARD} is still installed"


def test_the_repo_claude_settings_do_not_register_the_probe_guard() -> None:
    """The repository's Claude Code settings name no probe guard.

    A registration left behind would make Claude Code run a hook whose
    script no longer exists, on every Bash call.
    """
    settings_path = REPO_ROOT / REPO_CLAUDE_SETTINGS
    if not settings_path.is_file():
        pytest.skip(f"{settings_path} is not present in this checkout")

    document = settings_path.read_text(encoding="utf-8")
    assert PROBE_GUARD_FILENAME not in document, (
        f"{settings_path} still registers {PROBE_GUARD_FILENAME}"
    )


def test_the_operator_claude_settings_do_not_register_the_probe_guard() -> None:
    """The operator's Claude Code settings name no probe guard either.

    Skipped when the operator keeps no Claude Code settings file, so a
    machine that never had one still behaves like CI.
    """
    if not HOME_CLAUDE_SETTINGS.is_file():
        pytest.skip(f"{HOME_CLAUDE_SETTINGS} is not present on this machine")

    document = HOME_CLAUDE_SETTINGS.read_text(encoding="utf-8")
    assert PROBE_GUARD_FILENAME not in document, (
        f"{HOME_CLAUDE_SETTINGS} still registers {PROBE_GUARD_FILENAME}"
    )
