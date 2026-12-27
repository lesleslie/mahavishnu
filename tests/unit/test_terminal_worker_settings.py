"""Tests for CLI worker env-injection after the Bifrost retirement.

The per-worker env dict built by ``TerminalManager._resolve_worker_env`` no
longer consults a gateway; CLI workers inherit the operator's direct-provider
configuration unchanged.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from mahavishnu.terminal.manager import _resolve_worker_env


def test_no_gateway_env_injection() -> None:
    """No worker type receives a retired-gateway base URL override."""
    for worker_type in (
        "terminal-claude",
        "terminal-qwen",
        "terminal-codex",
        "terminal-goose",
        "terminal-crackerjack",
        "",
    ):
        assert _resolve_worker_env(worker_type) == {}


def test_signature_has_no_bifrost() -> None:
    """The signature stays ``_resolve_worker_env(worker_type: str)``."""
    with pytest.raises(TypeError):
        _resolve_worker_env("terminal-claude", bifrost=None)


def test_terminal_manager_constructor_has_no_bifrost() -> None:
    """The constructor stays ``TerminalManager(adapter, config=None)``."""
    from mahavishnu.terminal.backends.base import TerminalBackend
    from mahavishnu.terminal.manager import TerminalManager

    adapter = MagicMock(spec=TerminalBackend)
    with pytest.raises(TypeError):
        TerminalManager(adapter=adapter, bifrost=None)


def test_launch_sessions_threads_env_to_adapter() -> None:
    """TerminalManager.launch_sessions forwards env overrides to the adapter."""
    from mahavishnu.terminal.backends.base import TerminalBackend
    from mahavishnu.terminal.manager import TerminalManager

    adapter = MagicMock(spec=TerminalBackend)
    adapter.adapter_name = "tmux"
    adapter.launch_session = AsyncMock(return_value="worker-1")
    manager = TerminalManager(adapter=adapter)

    async def _run() -> list[str]:
        return await manager.launch_sessions(
            command="claude --version",
            count=2,
            worker_type="terminal-claude",
            env_overrides={"CUSTOM_FLAG": "1"},
        )

    session_ids = asyncio.run(_run())
    assert session_ids == ["worker-1", "worker-1"]
    for call in adapter.launch_session.await_args_list:
        env = call.kwargs.get("env", {})
        assert env == {"CUSTOM_FLAG": "1"}
        assert call.kwargs.get("worker_type") == "terminal-claude"
