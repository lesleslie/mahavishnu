"""Tests for the betterleaks config default in the quality CLI."""

from __future__ import annotations

from pathlib import Path

import pytest

from mahavishnu.cli.quality_cli import _find_betterleaks_config

pytestmark = pytest.mark.unit


def test_finds_nearest_betterleaks_config_from_child_path(tmp_path: Path) -> None:
    config = tmp_path / ".betterleaks.toml"
    config.write_text("title = 'x'\n", encoding="utf-8")
    child = tmp_path / "src" / "pkg"
    child.mkdir(parents=True)

    assert _find_betterleaks_config(child) == config
    assert _find_betterleaks_config(child / "module.py") == config


def test_returns_none_when_no_config_exists(tmp_path: Path) -> None:
    child = tmp_path / "src"
    child.mkdir()

    assert _find_betterleaks_config(child) is None
