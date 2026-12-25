"""Tests for the new capability-driven worker lookup API.

This module pins the public contract added in Task 2.5:

- ``get_worker_entry(worker_type, *, settings=None) -> WorkerEntry`` raises
  :class:`MahavishnuError` (NOT ``KeyError``) on miss.
- ``list_worker_types(*, settings=None) -> list[str]`` returns the new
  no-``category`` capability-driven lookup.
- The legacy ``list_worker_types(category=...)`` signature remains
  available for back-compat testing.
"""

from __future__ import annotations

import pytest

from mahavishnu.core.config import MahavishnuSettings
from mahavishnu.core.errors import MahavishnuError
from mahavishnu.workers.registry import (
    PROMPT_ENV_VAR,
    WORKER_REGISTRY,
    get_worker_entry,
    list_worker_types,
)


def test_get_worker_entry_loads_from_settings() -> None:
    s = MahavishnuSettings.model_validate(
        {
            "worker_registry": {
                "entries": [
                    {
                        "worker_type": "example-shell",
                        "name": "Bash",
                        "command_argv": ["bash"],
                    },
                ]
            },
        }
    )
    entry = get_worker_entry("example-shell", settings=s)
    assert entry.name == "Bash"


def test_get_worker_entry_raises_for_unknown() -> None:
    """Missing worker_type raises MahavishnuError(RESOURCE_NOT_FOUND), NOT KeyError."""
    s = MahavishnuSettings()
    with pytest.raises(MahavishnuError):
        get_worker_entry("does-not-exist", settings=s)


def _loaded_registry_settings() -> MahavishnuSettings:
    """The LOADED worker registry, from the committed ``worker_registry:`` block.

    A bare ``MahavishnuSettings()`` carries field DEFAULTS only -- it is a
    pydantic-settings model and does not read YAML. Its
    ``worker_registry.entries`` is therefore empty, which is why the
    capability-driven lookups are defined against the Oneiric-loaded
    registry instead. This helper loads the committed block directly so
    the test is hermetic: it does not touch ``~/.config`` or the
    process-wide settings cache.
    """
    from pathlib import Path

    import yaml

    repo_root = Path(__file__).resolve().parents[3]
    data = yaml.safe_load((repo_root / "settings" / "mahavishnu.yaml").read_text())
    return MahavishnuSettings.model_validate(
        {"worker_registry": data["worker_registry"]}
    )


def test_list_worker_types_returns_all_registered() -> None:
    s = _loaded_registry_settings()
    types_ = list_worker_types(settings=s)
    # After the row review of 2026-12-15 the committed block carried
    # terminal-claude alone; Task 17 added terminal-pax on 2026-12-16.
    assert types_ == ["terminal-claude", "terminal-pax"]


def test_legacy_list_worker_types_with_category_still_works() -> None:
    """The existing list_worker_types(category=...) signature is preserved."""
    from mahavishnu.workers.registry import list_worker_types as legacy

    s = MahavishnuSettings()
    types_ = legacy(settings=s, category="ai-context")  # may be empty, must not raise
    assert isinstance(types_, list)


# ---------------------------------------------------------------------------
# The two registries must not drift
# ---------------------------------------------------------------------------
#
# Two registries describe the same workers: the Oneiric-loaded
# ``worker_registry:`` block in settings/mahavishnu.yaml, and the in-code
# ``WORKER_REGISTRY``. Dispatch builds the command from the in-code one,
# so the YAML copy is a duplicate that drifts silently -- which is exactly
# what happened to the five agent commands when the prompt became an env
# var and the permission mode became a placeholder. The YAML still said
# ``"$1"`` and a hardcoded ``acceptEdits``.


def _inner_shell_command(command: str) -> str:
    """The ``sh -lc '...'`` payload of a registry command."""
    prefix = "sh -lc '"
    if not command.startswith(prefix) or not command.endswith("'"):
        raise AssertionError(f"not an `sh -lc` command: {command!r}")
    return command[len(prefix) : -1]


def test_every_yaml_command_matches_the_code_registry() -> None:
    """The YAML's ``command_argv`` must be the code registry's command."""
    settings = _loaded_registry_settings()

    checked = 0
    for entry in settings.worker_registry.entries:
        code_config = WORKER_REGISTRY.get(entry.worker_type)
        if code_config is None or not entry.command_argv:
            continue
        argv = list(entry.command_argv)
        if argv[:2] == ["sh", "-lc"]:
            yaml_command = argv[2]
            code_command = _inner_shell_command(code_config.command)
        else:
            yaml_command = " ".join(argv)
            code_command = code_config.command
        assert yaml_command == code_command, (
            f"{entry.worker_type}: settings/mahavishnu.yaml says {yaml_command!r} "
            f"but the code registry says {code_command!r}"
        )
        checked += 1

    # terminal-claude is the only entry with a code twin; terminal-pax's
    # settings entry carries no command_argv.
    assert checked == 1, "the guard must actually be comparing something"


def test_no_yaml_command_interpolates_the_prompt() -> None:
    """The prompt is data (``$MAHAVISHNU_PROMPT``), never shell text.

    A ``$1`` or ``{prompt}`` in the YAML copy would be the stale form of
    the same injection the code registry was fixed for.
    """
    settings = _loaded_registry_settings()

    offenders = [
        entry.worker_type
        for entry in settings.worker_registry.entries
        if any("{prompt}" in part or '"$1"' in part for part in entry.command_argv)
    ]
    assert offenders == [], (
        f"{offenders} pass the prompt as shell text; it must arrive as "
        f"${PROMPT_ENV_VAR}"
    )


def test_legacy_projection_uses_the_yaml_shell_argv_shape() -> None:
    """The legacy fallback projects commands as ``["sh", "-lc", script]``."""
    settings = MahavishnuSettings()

    claude_entry = get_worker_entry("terminal-claude", settings=settings)
    claude_cfg = WORKER_REGISTRY["terminal-claude"]
    assert claude_entry.command_argv == [
        "sh",
        "-lc",
        _inner_shell_command(claude_cfg.command),
    ]

    pax_entry = get_worker_entry("terminal-pax", settings=settings)
    pax_cfg = WORKER_REGISTRY["terminal-pax"]
    assert pax_entry.command_argv == ["sh", "-lc", pax_cfg.command]


def test_legacy_projection_empty_command_has_empty_argv() -> None:
    from mahavishnu.workers.registry import WorkerCategory, WorkerConfig

    empty = WorkerConfig(
        name="Empty",
        worker_type="empty",
        command="",
        category=WorkerCategory.SHELL,
    )
    from mahavishnu.workers.registry import _legacy_config_to_entry

    assert _legacy_config_to_entry(empty).command_argv == []
