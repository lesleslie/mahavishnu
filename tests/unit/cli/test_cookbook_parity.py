"""Cookbook ↔ demo parity (REQ-C15).

``docs/cookbook/workflows.md`` is the worked-example layer: the only place
a reader learns what a workflow looks like end to end. Before this test a
recipe could describe a command that no longer exists (or a demo could
ship with no recipe) and nothing failed — the same drift that hid the dark
adapters, one layer down.

This test is deterministic and runs in both directions:

- every ``mahavishnu demo <name>`` command appearing in a recipe resolves
  to a real registered demo command;
- every workflow / terminal-worker demo in ``demo_cli.py`` has a recipe.
"""

from __future__ import annotations

from pathlib import Path
import re

import pytest

from mahavishnu.cli.demo_cli import demo_app

pytestmark = pytest.mark.unit

COOKBOOK = Path(__file__).resolve().parents[3] / "docs" / "cookbook" / "workflows.md"

_DEMO_COMMAND_RE = re.compile(r"mahavishnu\s+demo\s+([a-z][a-z0-9-]*)")


def _cookbook_text() -> str:
    assert COOKBOOK.is_file(), f"cookbook missing at {COOKBOOK}"
    return COOKBOOK.read_text(encoding="utf-8")


def _registered_demo_names() -> set[str]:
    return {cmd.name for cmd in demo_app.registered_commands}


def _cookbook_demo_names() -> set[str]:
    return set(_DEMO_COMMAND_RE.findall(_cookbook_text()))


@pytest.mark.req(["REQ-C15"])
def test_every_cookbook_demo_command_is_registered() -> None:
    """Every `mahavishnu demo <name>` in the cookbook is a real demo."""
    named = _cookbook_demo_names()
    assert named, "no `mahavishnu demo <name>` command found in the cookbook"
    unknown = named - _registered_demo_names()
    assert not unknown, (
        f"cookbook names demo command(s) that are not registered: {sorted(unknown)}"
    )


@pytest.mark.req(["REQ-C15"])
def test_every_workflow_demo_has_a_cookbook_recipe() -> None:
    """Every workflow / terminal-worker demo in demo_cli.py has a recipe."""
    required = {
        name
        for name in _registered_demo_names()
        if name.startswith(("workflow-", "terminal-"))
    }
    assert required, "no workflow or terminal demo registered"
    missing = required - _cookbook_demo_names()
    assert not missing, (
        "workflow/terminal demo(s) have no recipe in docs/cookbook/workflows.md: "
        f"{sorted(missing)}"
    )


def test_recipe_index_matches_recipe_sections() -> None:
    """The index has one row per recipe section (no orphan recipes)."""
    text = _cookbook_text()
    index_rows = re.findall(
        r"^\|\s*\d+\s*\|\s*\[[^\]]+\]\(#recipe-[a-z0-9_-]+\)", text, re.MULTILINE
    )
    sections = re.findall(r"^## Recipe \d+:", text, re.MULTILINE)
    assert index_rows, "recipe index rows missing"
    assert len(index_rows) == len(sections), (
        f"recipe index has {len(index_rows)} rows but the file has "
        f"{len(sections)} recipe sections"
    )
