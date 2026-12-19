from __future__ import annotations

from pathlib import Path

from pydantic import ValidationError
import pytest
import yaml

from mahavishnu.core.config import MahavishnuSettings
from mahavishnu.pools.base import PoolConfig
from mahavishnu.workers.registry import RuntimeKind, get_worker_config


def test_settings_accepts_worker_registry_block() -> None:
    s = MahavishnuSettings.model_validate({"worker_registry": {"entries": []}})
    assert hasattr(s, "worker_registry")


def test_settings_rejects_unknown_worker_block_keys() -> None:
    with pytest.raises(ValidationError):
        MahavishnuSettings.model_validate({"worker_registry": {"unknown_field": "x"}})


def test_worker_entry_rejects_invalid_capability_id() -> None:
    """provides list values must match CapabilityId pattern ^[a-z]+:[a-z0-9._-]+$."""
    with pytest.raises(ValidationError):
        MahavishnuSettings.model_validate(
            {
                "worker_registry": {
                    "entries": [
                        {
                            "worker_type": "x",
                            "command_argv": ["bash"],
                            "provides": ["BAD-ID"],
                        },
                    ]
                },
            }
        )


def test_worker_entry_accepts_valid_capability_id() -> None:
    s = MahavishnuSettings.model_validate(
        {
            "worker_registry": {
                "entries": [
                    {
                        "worker_type": "x",
                        "command_argv": ["bash"],
                        "provides": ["worker:bash"],
                    },
                ]
            },
        }
    )
    assert s.worker_registry.entries[0].provides == ["worker:bash"]


def test_worker_entry_name_is_optional() -> None:
    """name is optional — the Pydantic default is empty string."""
    s = MahavishnuSettings.model_validate(
        {
            "worker_registry": {
                "entries": [
                    {
                        "worker_type": "x",
                        "command_argv": ["bash"],
                        "provides": ["worker:bash"],
                    },
                ]
            },
        }
    )
    assert s.worker_registry.entries[0].name == ""


def test_shipped_pax_worker_is_opt_in_and_checks_the_coding_cli() -> None:
    root = Path(__file__).resolve().parents[2]
    shipped = yaml.safe_load((root / "settings/mahavishnu.yaml").read_text())
    settings = MahavishnuSettings.model_validate(
        {"worker_registry": shipped["worker_registry"]}
    )
    entries = {entry.worker_type: entry for entry in settings.worker_registry.entries}
    config = get_worker_config("terminal-pax")
    assert config is not None
    assert config.runtime_kind is RuntimeKind.SHELL
    assert config.one_shot and entries["terminal-pax"].one_shot
    assert (
        config.requires_tool
        == entries["terminal-pax"].requires_tool
        == "pydantic-ai-pax"
    )
    assert entries["terminal-pax"].command_argv == []
    assert "worker:pax-oneshot" in entries["terminal-pax"].provides
    assert "$MAHAVISHNU_PAX_EXECUTABLE" in config.command
    assert "{prompt}" not in config.command
    # The only other shipped row, after the row review of 2026-12-15.
    assert "terminal-claude" in entries
    assert (
        PoolConfig(name="test", pool_type="mahavishnu").worker_type
        == "terminal-shepherd"
    )
