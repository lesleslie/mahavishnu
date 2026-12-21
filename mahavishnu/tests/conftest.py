"""Pytest configuration for the legacy ``mahavishnu/tests`` tree.

These tests sit outside the default ``testpaths = ["tests"]`` but can be run
explicitly. They exercise the hook bridge, whose feed now persists to the app
state directory, so redirect the feed state path to a per-test temp file to
keep the legacy tree hermetic like the main ``tests/`` tree.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from mahavishnu.mcp.hook_bridge_feed import (
    HOOK_BRIDGE_FEED_STATE_PATH_ENV,
    reset_hook_bridge_feed_state,
)

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture(autouse=True)
def _isolate_hook_bridge_feed_state(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[None]:
    """Keep bridge publish recording out of the real app state directory."""
    monkeypatch.setenv(
        HOOK_BRIDGE_FEED_STATE_PATH_ENV,
        str(tmp_path / "hook_bridge_feed.json"),
    )
    reset_hook_bridge_feed_state()
    yield
    reset_hook_bridge_feed_state()
