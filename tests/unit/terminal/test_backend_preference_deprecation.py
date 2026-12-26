"""The renamed terminal preference key must not fall back silently.

Plan 6 Phase 3 renamed ``terminal.adapter_preference`` to
``terminal.backend_preference``. A config that still carries the old key is
not honoured -- the settings loader drops it as an unknown sub-key -- so the
loader has to say so: the plan's exit criterion is a warning naming the old
key, not a silent fall back to the default.

Both loggers involved (``mahavishnu.core.config`` and
``mahavishnu.terminal.config``) are stdlib loggers, so pytest's ``caplog``
captures their records.
"""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING

import pytest

from mahavishnu.core.config import get_settings, reset_settings
from mahavishnu.terminal.config import TerminalSettings

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

pytestmark = pytest.mark.unit

#: The exact message the plan's Integration Contract requires.
DEPRECATION_MESSAGE = (
    "terminal.adapter_preference is deprecated; use terminal.backend_preference"
)
_LOADER_LOGGER = "mahavishnu.core.config"
_MODEL_LOGGER = "mahavishnu.terminal.config"


def _write_settings(root: Path, terminal_block: str) -> None:
    """Write a ``settings/mahavishnu.yaml`` holding only ``terminal_block``."""
    settings_dir = root / "settings"
    settings_dir.mkdir(parents=True, exist_ok=True)
    (settings_dir / "mahavishnu.yaml").write_text(terminal_block, encoding="utf-8")


def _messages(caplog: pytest.LogCaptureFixture, logger_name: str) -> list[str]:
    """Return every message the named logger emitted inside the window."""
    return [r.getMessage() for r in caplog.records if r.name == logger_name]


@pytest.fixture
def hermetic_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Path]:
    """A project root with no inherited env vars and an empty XDG config dir."""
    for key in list(os.environ):
        if key.startswith("MAHAVISHNU_"):
            monkeypatch.delenv(key, raising=False)
    xdg_dir = tmp_path / "xdg"
    xdg_dir.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg_dir))
    reset_settings()
    yield tmp_path
    reset_settings()


def test_loader_warns_and_falls_back_for_the_old_key(
    hermetic_root: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A YAML config carrying the old key warns and gets the default."""
    _write_settings(hermetic_root, 'terminal:\n  adapter_preference: "crow"\n')

    with caplog.at_level(logging.WARNING, logger=_LOADER_LOGGER):
        settings = get_settings(project_root=hermetic_root)

    assert DEPRECATION_MESSAGE in _messages(caplog, _LOADER_LOGGER)
    # Not honoured: the model default wins, loudly.
    assert settings.terminal.backend_preference == "mock"


def test_loader_honours_the_new_key_without_warning(
    hermetic_root: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The renamed key is read and produces no deprecation warning."""
    _write_settings(hermetic_root, 'terminal:\n  backend_preference: "crow"\n')

    with caplog.at_level(logging.WARNING, logger=_LOADER_LOGGER):
        settings = get_settings(project_root=hermetic_root)

    assert DEPRECATION_MESSAGE not in _messages(caplog, _LOADER_LOGGER)
    assert settings.terminal.backend_preference == "crow"


def test_env_override_with_the_old_name_warns(
    hermetic_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The pre-rename env var warns too, and does not override the new key."""
    _write_settings(hermetic_root, 'terminal:\n  backend_preference: "tmux"\n')
    monkeypatch.setenv("MAHAVISHNU_TERMINAL__ADAPTER_PREFERENCE", "crow")

    with caplog.at_level(logging.WARNING, logger=_LOADER_LOGGER):
        settings = get_settings(project_root=hermetic_root)

    assert DEPRECATION_MESSAGE in _messages(caplog, _LOADER_LOGGER)
    assert settings.terminal.backend_preference == "tmux"


def test_model_warns_for_the_old_key(caplog: pytest.LogCaptureFixture) -> None:
    """Direct construction with the old key warns and gets the default."""
    with caplog.at_level(logging.WARNING, logger=_MODEL_LOGGER):
        settings = TerminalSettings(adapter_preference="crow")

    assert DEPRECATION_MESSAGE in _messages(caplog, _MODEL_LOGGER)
    assert settings.backend_preference == "mock"
