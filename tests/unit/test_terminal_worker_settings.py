"""Phase 3 (REQ-BIFROST-006) tests for AI-CLI worker env-injection.

Per the bifrost plan §5 Phase 3, the per-worker env dict built by
``TerminalManager._resolve_worker_env`` is sourced from the oneiric
``BifrostLLMRouter``. The ``bifrost: BifrostConfig | None``
parameter on both ``_resolve_worker_env`` and ``TerminalManager.__init__``
is removed (REQ-BIFROST-004, REQ-BIFROST-023) — caller-spoofable
settings were a real attack surface. These tests assert the
router-driven env dict.

The verification gate test
(``test_qwen_actual_dispatch_emits_caller_id``) requires a live
Bifrost gateway AND a real Qwen CLI dispatch — both out of scope
for an offline unit test. The QWEN_ROUTE flag is enabled only
when this gate passes end-to-end.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from mahavishnu.terminal.manager import _resolve_worker_env

# ============================================================================
# Fixtures / helpers
# ============================================================================


def _enable_bifrost(
    monkeypatch: pytest.MonkeyPatch,
    *,
    routes: tuple[str, ...] = ("claude_route",),
) -> None:
    """Enable the oneiric Bifrost router via env vars + clear the
    process-cached singleton so the test sees a fresh router.
    """
    from oneiric.adapters.llm.bifrost import reset_router_for_tests

    monkeypatch.setenv("ONEIRIC_BIFROST_ENABLED", "true")
    monkeypatch.setenv("ONEIRIC_BIFROST_ROUTES", ",".join(routes))
    monkeypatch.delenv("BIFROST_ALLOW_REMOTE", raising=False)
    reset_router_for_tests()


def _disable_bifrost(monkeypatch: pytest.MonkeyPatch) -> None:
    from oneiric.adapters.llm.bifrost import reset_router_for_tests

    monkeypatch.delenv("ONEIRIC_BIFROST_ENABLED", raising=False)
    reset_router_for_tests()


# ============================================================================
# _resolve_worker_env unit tests
# ============================================================================


def test_claude_code_inherits_anthropic_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``ANTHROPIC_BASE_URL`` is set when CLAUDE_ROUTE is in the routes set.

    The router's anthropic_base_url default is
    ``http://127.0.0.1:8471/anthropic`` (matches the v1.5 spec).
    """
    _enable_bifrost(monkeypatch, routes=("claude_route",))
    env = _resolve_worker_env("terminal-claude")
    assert env.get("ANTHROPIC_BASE_URL") == "http://127.0.0.1:8471/anthropic"


def test_claude_code_default_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    """``ANTHROPIC_BASE_URL`` is absent when CLAUDE_ROUTE is not configured."""
    _enable_bifrost(monkeypatch, routes=("qwen_route",))
    env = _resolve_worker_env("terminal-claude")
    assert "ANTHROPIC_BASE_URL" not in env


def test_bifrost_disabled_returns_empty_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """When the router is disabled (REQ-BIFROST-003 dead-flag regression),
    no env is injected regardless of which routes are configured.
    """
    _enable_bifrost(monkeypatch, routes=("claude_route", "qwen_route"))
    _disable_bifrost(monkeypatch)
    # Even though the test set routes, the router is now disabled
    # — the empty dict proves the dead-flag fix.
    assert _resolve_worker_env("terminal-claude") == {}


def test_unknown_worker_type_returns_empty_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Worker types other than terminal-claude get no env override.

    ``terminal-qwen`` and ``terminal-codex`` used to receive the
    OpenAI-compatible base URL under QWEN_ROUTE; both rows were retired
    by the row review of 2026-12-15 and the branch went with them.
    """
    _enable_bifrost(monkeypatch, routes=("claude_route", "qwen_route"))
    for worker_type in (
        "terminal-qwen",
        "terminal-codex",
        "terminal-goose",
        "terminal-crackerjack",
        "",
    ):
        env = _resolve_worker_env(worker_type)
        assert env == {}, f"unexpected env for {worker_type!r}: {env!r}"


# ============================================================================
# New-architecture signature contracts (REQ-BIFROST-004, REQ-BIFROST-023)
# ============================================================================


def test_signature_has_no_bifrost() -> None:
    """The new function signature is ``_resolve_worker_env(worker_type: str) -> dict[str,str]``.

    The prior signature was
    ``_resolve_worker_env(worker_type, bifrost: BifrostConfig | None)``.
    Passing ``bifrost=`` now raises ``TypeError`` — caller-spoofable
    settings were a real attack surface.
    """
    with pytest.raises(TypeError):
        _resolve_worker_env("terminal-claude", bifrost=None)


def test_terminal_manager_constructor_has_no_bifrost() -> None:
    """The new constructor signature is ``TerminalManager(adapter, config=None)``.

    The prior signature was
    ``TerminalManager(adapter, config=None, bifrost=None)``.
    """
    from mahavishnu.terminal.backends.base import TerminalBackend
    from mahavishnu.terminal.manager import TerminalManager

    adapter = MagicMock(spec=TerminalBackend)
    with pytest.raises(TypeError):
        TerminalManager(adapter=adapter, bifrost=None)


# ============================================================================
# launch_sessions threading test (adapter path)
# ============================================================================


def test_launch_sessions_threads_env_to_adapter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TerminalManager.launch_sessions forwards the env dict to the adapter.

    The adapter is mocked; we assert launch_session is called with
    the env dict built by ``_resolve_worker_env``. This is the
    wiring chain: ``_resolve_worker_env`` → ``launch_sessions``
    → ``adapter.launch_session(env=...)`` → ``manager.spawn(env=...)``
    → ``create_session(env=...)`` → ``tmux set-environment``.
    """
    from mahavishnu.terminal.backends.base import TerminalBackend
    from mahavishnu.terminal.manager import TerminalManager

    _enable_bifrost(monkeypatch, routes=("claude_route",))

    adapter = MagicMock(spec=TerminalBackend)
    adapter.adapter_name = "tmux"
    adapter.launch_session = AsyncMock(return_value="worker-1")
    manager = TerminalManager(adapter=adapter)

    async def _run() -> list[str]:
        return await manager.launch_sessions(
            command="claude --version",
            count=2,
            worker_type="terminal-claude",
        )

    session_ids = asyncio.run(_run())
    assert session_ids == ["worker-1", "worker-1"]
    # Both launches must have received the ANTHROPIC_BASE_URL env
    # var (built by _resolve_worker_env) and the worker_type kwarg.
    for call in adapter.launch_session.await_args_list:
        env = call.kwargs.get("env", {})
        assert env.get("ANTHROPIC_BASE_URL") == "http://127.0.0.1:8471/anthropic"
        assert call.kwargs.get("worker_type") == "terminal-claude"
