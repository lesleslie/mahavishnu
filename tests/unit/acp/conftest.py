"""Shared fixtures for the ACP unit tests."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def _isolate_acp_sessions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point the JSONL session store at a per-test directory."""
    monkeypatch.setenv("MAHAVISHNU_ACP_SESSIONS_DIR", str(tmp_path / "acp-sessions"))
