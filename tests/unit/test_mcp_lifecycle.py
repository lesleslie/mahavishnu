from __future__ import annotations

import asyncio
import logging
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from mahavishnu.core.config import TaskOrphanSweeperSettings
from mahavishnu.mcp.lifecycle import (
    build_post_start_lifespan,
    register_worktree_tools,
    start_server,
    stop_change_point_tick_loop,
    stop_server,
)


@pytest.mark.asyncio
async def test_start_server_uses_profile_registration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class DummyProfile:
        value = "full"

    profile = DummyProfile()
    run_http_async = AsyncMock()
    server = SimpleNamespace(
        _active_profile=None,
        _update_registered_tool_metrics=Mock(),
        server=SimpleNamespace(run_http_async=run_http_async),
        app=SimpleNamespace(config=SimpleNamespace(pools_enabled=False)),
    )
    monkeypatch.setattr(
        "mahavishnu.mcp.lifecycle._register_profile_tools_helper",
        AsyncMock(),
        raising=True,
    )
    monkeypatch.setattr(
        "mahavishnu.mcp.lifecycle.get_active_profile",
        Mock(return_value=profile),
    )
    monkeypatch.setattr(
        "mahavishnu.mcp.lifecycle.PROFILE_REGISTRATIONS",
        {profile: ["alpha"]},
    )

    await start_server(server, host="127.0.0.1", port=3000)

    server._update_registered_tool_metrics.assert_called_once()
    run_http_async.assert_awaited_once()


@pytest.mark.asyncio
async def test_lifespan_spawns_task_orphan_sweeper(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Task 10 — the post-start lifespan (returned by
    ``build_post_start_lifespan``) must construct a ``TaskOrphanSweeper``,
    init it, and schedule its ``run_forever()`` loop on the event loop.

    The fake sweeper captures the kwargs it was constructed with so the
    test can assert (a) ``session_buddy_client=get_session_buddy_client()``
    was passed (per the inline stub) and (b) ``init()`` was awaited.
    The server-side attributes (``_task_orphan_sweeper`` and
    ``_task_orphan_sweeper_task``) are stashed on the server so the
    lifespan teardown can find them later.

    Pre-2026-10-04 this assertion lived in
    ``test_start_server_spawns_task_orphan_sweeper`` and called
    ``start_server`` directly. The lifespan refactor moved sweeper
    spawn out of ``start_server`` into the post-listener lifespan so
    ``MCPKvClient`` (plan_index init, also in the lifespan) can reach a
    live server. The test follows.
    """
    fake_sweeper_instance = SimpleNamespace(
        init=AsyncMock(),
        cleanup=AsyncMock(),
        health=AsyncMock(return_value=True),
        run_forever=AsyncMock(side_effect=lambda: asyncio.sleep(0)),
    )
    created_kwargs: dict[str, object] = {}

    def fake_sweeper_factory(**kwargs: object) -> object:
        created_kwargs.update(kwargs)
        return fake_sweeper_instance

    server = SimpleNamespace(
        _active_profile=None,
        server=SimpleNamespace(),
        app=SimpleNamespace(config=SimpleNamespace(pools_enabled=False)),
    )
    # ``init_signer_feed_state`` and friends are lazy-imported inside
    # the lifespan to keep startup import-light, so the mock target
    # is the *defining* module, not ``mahavishnu.mcp.lifecycle``.
    monkeypatch.setattr(
        "mahavishnu.mcp.signer_feed.init_signer_feed_state",
        Mock(),
    )
    monkeypatch.setattr(
        "mahavishnu.mcp.signer_feed.reset_signer_feed_state",
        Mock(),
    )
    # plan_index init requires Path("docs/plans").is_dir() — make
    # sure the test runs from the repo root so it falls back to None
    # cleanly (zero-record cycle that still flips ``is_ok``).
    monkeypatch.setattr(
        "mahavishnu.mcp.lifecycle.TaskOrphanSweeper",
        fake_sweeper_factory,
    )
    # Hermetic settings: the sweeper's block is read from the layered
    # config, and the machine's own settings/local.yaml must not leak
    # into the assertion.
    monkeypatch.setattr(
        "mahavishnu.mcp.lifecycle._load_sweeper_settings",
        Mock(
            return_value=TaskOrphanSweeperSettings(
                enabled=True,
                stream="configured:stream",
                consumer_group="configured-group",
                block_ms=1234,
                count=7,
            )
        ),
    )

    lifespan = build_post_start_lifespan(server)
    # Drive the async context manager manually so we can also exercise
    # the teardown half (where ``cleanup()`` and the cancel are awaited).
    # The lifespan takes the FastMCP server as a positional arg
    # (FastMCP's _lifespan_manager calls it via
    # ``await stack.enter_async_context(self._lifespan(self))``).
    from mahavishnu.mcp.hook_bridge_feed import (
        get_hook_bridge_feed_state,
        reset_hook_bridge_feed_state,
    )

    reset_hook_bridge_feed_state()
    cm = lifespan(server)
    try:
        await cm.__aenter__()
        # The lifespan registers the hook-bridge feed, so the bridge's
        # errors_total / publish_failures_total counters are real here.
        assert get_hook_bridge_feed_state() is not None
    finally:
        reset_hook_bridge_feed_state()
        # Ensure the background task is cancelled and the lifespan
        # teardown runs, even on test failure.
        try:
            await cm.__aexit__(None, None, None)
        except Exception as exc:  # best-effort operation — broad catch is the documented contract  # noqa: BLE001, RUF100
            logging.getLogger(__name__).debug(
                "lifespan teardown raised during test cleanup: %s", exc
            )

    # The sweeper factory is called with a REAL session-buddy client.
    #
    # It used to be called with None — an inline stub — which meant the
    # sweeper consumed every ``task.handoff_orphan`` event off the Redis
    # stream and dropped it with a log line, so the v1.1 error-handling
    # matrix never ran. The client is now the same one the handoff tool
    # uses, so the two cannot drift onto different session-buddy
    # instances.
    from mahavishnu.mcp.tools.tasks_session_buddy_client import (
        SessionBuddyTaskClient,
    )

    assert set(created_kwargs) == {
        "session_buddy_client",
        "stream",
        "consumer_group",
        "enabled",
        "block_ms",
        "count",
    }
    assert isinstance(created_kwargs["session_buddy_client"], SessionBuddyTaskClient)
    # The sweeper's block in settings/mahavishnu.yaml used to be dead
    # config: the lifespan built the sweeper from constructor defaults
    # only, and the defaults happened to match the YAML — so the block
    # looked honoured while changing any of it did nothing. The
    # configured values must reach the constructor.
    assert created_kwargs["stream"] == "configured:stream"
    assert created_kwargs["consumer_group"] == "configured-group"
    assert created_kwargs["enabled"] is True
    assert created_kwargs["block_ms"] == 1234
    assert created_kwargs["count"] == 7
    # init() awaited once before the loop started; run_forever() is
    # the body of the scheduled background task (we can't directly
    # observe the call from here, but the task attribute below proves
    # the create_task path completed).
    fake_sweeper_instance.init.assert_awaited_once()
    assert server._task_orphan_sweeper is fake_sweeper_instance
    assert isinstance(server._task_orphan_sweeper_task, asyncio.Task)
    # The teardown half cancelled the task and called ``cleanup()``.
    fake_sweeper_instance.cleanup.assert_awaited_once()


@pytest.mark.asyncio
async def test_stop_server_cancels_task_orphan_sweeper() -> None:
    """Task 10 — stop_server must cancel the sweeper background task
    (catching CancelledError) and await ``sweeper.cleanup()``.

    The test uses a real ``asyncio.Task`` so the cancellation path is
    exercised end-to-end. ``run_forever`` is patched to a sleep loop
    that respects cancellation.
    """

    async def run_forever_loop() -> None:
        while True:
            await asyncio.sleep(60)

    sweeper = SimpleNamespace(
        cleanup=AsyncMock(),
        health=AsyncMock(return_value=True),
    )
    sweeper_task = asyncio.create_task(run_forever_loop(), name="task_orphan_sweeper")
    server = SimpleNamespace(
        _task_orphan_sweeper=sweeper,
        _task_orphan_sweeper_task=sweeper_task,
    )

    await stop_server(server)

    assert sweeper_task.cancelled() is True
    sweeper.cleanup.assert_awaited_once()


@pytest.mark.asyncio
async def test_stop_server_noops_when_sweeper_absent() -> None:
    """When start_server never ran (or failed before the spawn point),
    stop_server must not blow up trying to cancel a non-existent task.
    """
    server = SimpleNamespace()  # no _task_orphan_sweeper / no _task_orphan_sweeper_task

    # Should not raise.
    await stop_server(server)


@pytest.mark.asyncio
async def test_stop_server_handles_sweeper_task_failure() -> None:
    """If awaiting the cancelled task raises something other than
    CancelledError, stop_server must log a warning and continue rather
    than aborting the rest of the teardown.
    """

    async def run_forever_loop() -> None:
        raise RuntimeError("simulated non-cancel error")

    sweeper = SimpleNamespace(
        cleanup=AsyncMock(),
        health=AsyncMock(return_value=True),
    )
    sweeper_task = asyncio.create_task(run_forever_loop(), name="task_orphan_sweeper")
    server = SimpleNamespace(
        _task_orphan_sweeper=sweeper,
        _task_orphan_sweeper_task=sweeper_task,
    )

    # Should not raise even though the task body raised.
    await stop_server(server)

    sweeper.cleanup.assert_awaited_once()


@pytest.mark.asyncio
async def test_stop_server_handles_client_stop() -> None:
    client = SimpleNamespace(_client=SimpleNamespace(stop=AsyncMock()))
    server = SimpleNamespace(mcp_client=client)

    await stop_server(server)

    client._client.stop.assert_awaited_once()


@pytest.mark.asyncio
async def test_stop_server_handles_client_stop_failure() -> None:
    from structlog.testing import capture_logs

    async def _boom() -> None:
        raise RuntimeError("boom")

    client = SimpleNamespace(_client=SimpleNamespace(stop=_boom))
    server = SimpleNamespace(mcp_client=client)

    # ``mahavishnu.mcp.lifecycle`` logs through structlog (oneiric's
    # ``get_logger``), so the stdlib ``caplog`` fixture never sees the
    # record -- capture the structlog events instead.
    with capture_logs() as logs:
        await stop_server(server)

    assert any(
        "Error stopping embedded MCP client" in entry.get("event", "") for entry in logs
    )


@pytest.mark.asyncio
async def test_stop_server_stops_monitoring_service() -> None:
    monitoring = SimpleNamespace(stop=AsyncMock())
    server = SimpleNamespace(app=SimpleNamespace(monitoring_service=monitoring))

    await stop_server(server)

    monitoring.stop.assert_awaited_once()


@pytest.mark.asyncio
async def test_register_worktree_tools_skips_without_coordinator() -> None:
    server = SimpleNamespace(app=SimpleNamespace(worktree_coordinator=None))

    await register_worktree_tools(server)


@pytest.mark.asyncio
async def test_register_worktree_tools_registers_with_coordinator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_module = ModuleType("mahavishnu.mcp.tools.worktree_tools")
    fake_register = Mock()
    fake_module.register_worktree_tools = fake_register
    monkeypatch.setitem(sys.modules, "mahavishnu.mcp.tools.worktree_tools", fake_module)

    server = SimpleNamespace(
        app=SimpleNamespace(worktree_coordinator=object()),
        server=SimpleNamespace(),
    )

    await register_worktree_tools(server)

    fake_register.assert_called_once_with(server.server, server.app)


@pytest.mark.asyncio
async def test_start_server_honors_passed_uvicorn_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C1 (2026-10-03) — start_server must forward a caller-supplied
    ``uvicorn_config`` dict verbatim to ``server.server.run_http_async``.

    Before the refactor, ``lifecycle.start_server`` hardcoded
    ``{"timeout_graceful_shutdown": 30}`` and ignored launcher-passed
    kwargs. The wrapper worked around this with ``_RunAsyncAdapter``,
    which bypassed ``start()`` entirely and left the three /health
    feeds in permanent ``warming_up``. Threading the kwarg through
    lets the launcher's ``timeout_graceful_shutdown=30`` win end-to-end
    while restoring the lifecycle path. Default-None callers still see
    the historical 30s dict (covered by
    ``test_start_server_uses_profile_registration``).
    """

    class DummyProfile:
        value = "full"

    profile = DummyProfile()
    run_http_async = AsyncMock()
    server = SimpleNamespace(
        _active_profile=None,
        _update_registered_tool_metrics=Mock(),
        server=SimpleNamespace(run_http_async=run_http_async),
        app=SimpleNamespace(config=SimpleNamespace(pools_enabled=False)),
    )
    monkeypatch.setattr(
        "mahavishnu.mcp.lifecycle._register_profile_tools_helper",
        AsyncMock(),
        raising=True,
    )
    monkeypatch.setattr(
        "mahavishnu.mcp.lifecycle.get_active_profile",
        Mock(return_value=profile),
    )
    monkeypatch.setattr(
        "mahavishnu.mcp.lifecycle.PROFILE_REGISTRATIONS",
        {profile: ["alpha"]},
    )

    custom_uvicorn_config = {
        "timeout_graceful_shutdown": 45,
        "h11_max_incomplete_event_size": 16384,
    }
    await start_server(
        server, host="127.0.0.1", port=3000, uvicorn_config=custom_uvicorn_config
    )

    run_http_async.assert_awaited_once_with(
        host="127.0.0.1",
        port=3000,
        uvicorn_config=custom_uvicorn_config,
    )


@pytest.mark.asyncio
async def test_start_server_none_uvicorn_config_uses_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C1 — when ``uvicorn_config`` is None (the historical call shape
    used by ``mahavishnu mcp start`` and by tests), start_server falls
    back to ``{"timeout_graceful_shutdown": 30}`` so pre-C1 callers
    behave identically.
    """

    class DummyProfile:
        value = "full"

    profile = DummyProfile()
    run_http_async = AsyncMock()
    server = SimpleNamespace(
        _active_profile=None,
        _update_registered_tool_metrics=Mock(),
        server=SimpleNamespace(run_http_async=run_http_async),
        app=SimpleNamespace(config=SimpleNamespace(pools_enabled=False)),
    )
    monkeypatch.setattr(
        "mahavishnu.mcp.lifecycle._register_profile_tools_helper",
        AsyncMock(),
        raising=True,
    )
    monkeypatch.setattr(
        "mahavishnu.mcp.lifecycle.get_active_profile",
        Mock(return_value=profile),
    )
    monkeypatch.setattr(
        "mahavishnu.mcp.lifecycle.PROFILE_REGISTRATIONS",
        {profile: ["alpha"]},
    )

    await start_server(server, host="127.0.0.1", port=3000, uvicorn_config=None)

    run_http_async.assert_awaited_once_with(
        host="127.0.0.1",
        port=3000,
        uvicorn_config={"timeout_graceful_shutdown": 30},
    )


# ============================================================================
# Narrowed BLE001 boundaries — typed errors degrade, anything else propagates
# ============================================================================


def _lifespan_server() -> SimpleNamespace:
    return SimpleNamespace(
        app=SimpleNamespace(
            config=SimpleNamespace(pools_enabled=False),
            start_change_point_tick_loop=AsyncMock(),
            stop_change_point_tick_loop=AsyncMock(),
            report_runtime_facts=AsyncMock(),
        ),
        server=SimpleNamespace(),
    )


def _stub_lifespan_background(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    async def _idle_loop() -> None:
        await asyncio.sleep(0)

    sweeper = SimpleNamespace(
        init=AsyncMock(),
        cleanup=AsyncMock(),
        run_forever=_idle_loop,
    )
    monkeypatch.setattr(
        "mahavishnu.mcp.lifecycle.TaskOrphanSweeper",
        lambda **_kwargs: sweeper,
    )
    monkeypatch.setattr(
        "mahavishnu.mcp.lifecycle.get_session_buddy_client",
        Mock(return_value=None),
    )
    monkeypatch.setattr(
        "mahavishnu.mcp.lifecycle._load_sweeper_settings",
        Mock(return_value=TaskOrphanSweeperSettings(enabled=False)),
    )
    monkeypatch.setattr("mahavishnu.mcp.signer_feed.init_signer_feed_state", Mock())
    monkeypatch.setattr("mahavishnu.mcp.eval_feed.init_eval_feed_state", Mock())
    monkeypatch.setattr("mahavishnu.mcp.signer_feed.reset_signer_feed_state", Mock())
    return sweeper


@pytest.mark.asyncio
async def test_lifespan_schedules_runtime_facts_boot_push(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_lifespan_background(monkeypatch)
    server = _lifespan_server()
    cm = build_post_start_lifespan(server)(server)
    try:
        await cm.__aenter__()
        await server._runtime_facts_boot_task
        server.app.report_runtime_facts.assert_awaited_once()
    finally:
        await cm.__aexit__(None, None, None)


@pytest.mark.asyncio
async def test_stop_change_point_loop_swallows_a_typed_stop_error() -> None:
    from structlog.testing import capture_logs

    app = SimpleNamespace(
        stop_change_point_tick_loop=AsyncMock(
            side_effect=RuntimeError("coroutine already running")
        )
    )

    with capture_logs() as logs:
        await stop_change_point_tick_loop(SimpleNamespace(app=app))

    assert any(
        "Error stopping change-point tick loop" in entry.get("event", "")
        for entry in logs
    )


@pytest.mark.asyncio
async def test_stop_change_point_loop_propagates_an_unexpected_error() -> None:
    app = SimpleNamespace(
        stop_change_point_tick_loop=AsyncMock(side_effect=KeyError("bug"))
    )

    with pytest.raises(KeyError):
        await stop_change_point_tick_loop(SimpleNamespace(app=app))


@pytest.mark.asyncio
async def test_lifespan_logs_a_typed_signer_init_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from structlog.testing import capture_logs

    _stub_lifespan_background(monkeypatch)
    monkeypatch.setattr(
        "mahavishnu.mcp.signer_feed.init_signer_feed_state",
        Mock(side_effect=OSError("permission denied")),
    )
    monkeypatch.setattr(
        "mahavishnu.core.bootstrap.resolve_mcp_url",
        Mock(side_effect=ValueError("bad mcp url")),
    )
    server = _lifespan_server()
    cm = build_post_start_lifespan(server)(server)

    with capture_logs() as logs:
        await cm.__aenter__()
        await server._plan_index_init_task
        await cm.__aexit__(None, None, None)

    assert any(
        "Failed to initialize skills_signer feed state" in entry.get("event", "")
        for entry in logs
    )


@pytest.mark.asyncio
async def test_lifespan_propagates_an_unexpected_signer_init_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_lifespan_background(monkeypatch)
    monkeypatch.setattr(
        "mahavishnu.mcp.signer_feed.init_signer_feed_state",
        Mock(side_effect=KeyError("bug")),
    )
    server = _lifespan_server()
    cm = build_post_start_lifespan(server)(server)

    with pytest.raises(KeyError):
        await cm.__aenter__()


@pytest.mark.asyncio
async def test_lifespan_logs_a_typed_eval_init_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from structlog.testing import capture_logs

    _stub_lifespan_background(monkeypatch)
    monkeypatch.setattr(
        "mahavishnu.mcp.eval_feed.init_eval_feed_state",
        Mock(side_effect=RuntimeError("eval feed boom")),
    )
    monkeypatch.setattr(
        "mahavishnu.core.bootstrap.resolve_mcp_url",
        Mock(side_effect=ValueError("bad mcp url")),
    )
    server = _lifespan_server()
    cm = build_post_start_lifespan(server)(server)

    with capture_logs() as logs:
        await cm.__aenter__()
        await server._plan_index_init_task
        await cm.__aexit__(None, None, None)

    assert any(
        "Failed to initialize eval feed state" in entry.get("event", "")
        for entry in logs
    )


@pytest.mark.asyncio
async def test_lifespan_plan_index_init_swallows_a_typed_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from structlog.testing import capture_logs

    _stub_lifespan_background(monkeypatch)
    monkeypatch.setattr(
        "mahavishnu.core.bootstrap.resolve_mcp_url",
        Mock(side_effect=ValueError("bad mcp url")),
    )
    server = _lifespan_server()
    cm = build_post_start_lifespan(server)(server)

    with capture_logs() as logs:
        await cm.__aenter__()
        await server._plan_index_init_task
        await cm.__aexit__(None, None, None)

    assert any(
        "Failed to start plan_index subsystem" in entry.get("event", "")
        for entry in logs
    )


@pytest.mark.asyncio
async def test_lifespan_plan_index_init_propagates_an_unexpected_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_lifespan_background(monkeypatch)
    monkeypatch.setattr(
        "mahavishnu.core.bootstrap.resolve_mcp_url",
        Mock(side_effect=KeyError("bug")),
    )
    server = _lifespan_server()
    cm = build_post_start_lifespan(server)(server)

    await cm.__aenter__()
    with pytest.raises(KeyError):
        await server._plan_index_init_task
    await cm.__aexit__(None, None, None)


@pytest.mark.asyncio
async def test_lifespan_runner_stop_swallows_a_typed_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from structlog.testing import capture_logs

    _stub_lifespan_background(monkeypatch)
    monkeypatch.setattr(
        "mahavishnu.core.bootstrap.resolve_mcp_url",
        Mock(side_effect=ValueError("bad mcp url")),
    )
    server = _lifespan_server()
    cm = build_post_start_lifespan(server)(server)
    await cm.__aenter__()
    await server._plan_index_init_task
    server._plan_index_runner = SimpleNamespace(
        stop=AsyncMock(side_effect=ValueError("rebuild locked"))
    )

    with capture_logs() as logs:
        await cm.__aexit__(None, None, None)

    assert any(
        "Error stopping plan_index runner" in entry.get("event", "") for entry in logs
    )


@pytest.mark.asyncio
async def test_lifespan_reset_signer_feed_error_is_logged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from structlog.testing import capture_logs

    _stub_lifespan_background(monkeypatch)
    monkeypatch.setattr(
        "mahavishnu.mcp.signer_feed.reset_signer_feed_state",
        Mock(side_effect=RuntimeError("reset boom")),
    )
    monkeypatch.setattr(
        "mahavishnu.core.bootstrap.resolve_mcp_url",
        Mock(side_effect=ValueError("bad mcp url")),
    )
    server = _lifespan_server()
    cm = build_post_start_lifespan(server)(server)
    await cm.__aenter__()
    await server._plan_index_init_task

    with capture_logs() as logs:
        await cm.__aexit__(None, None, None)

    assert any(
        "Error resetting signer_feed_state" in entry.get("event", "") for entry in logs
    )


@pytest.mark.asyncio
async def test_stop_server_runner_stop_swallows_a_typed_error() -> None:
    from structlog.testing import capture_logs

    server = SimpleNamespace(
        _plan_index_runner=SimpleNamespace(
            stop=AsyncMock(side_effect=ValueError("rebuild locked"))
        )
    )

    with capture_logs() as logs:
        await stop_server(server)

    assert any(
        "Error stopping plan_index runner" in entry.get("event", "") for entry in logs
    )


@pytest.mark.asyncio
async def test_stop_server_runner_stop_propagates_an_unexpected_error() -> None:
    server = SimpleNamespace(
        _plan_index_runner=SimpleNamespace(stop=AsyncMock(side_effect=KeyError("bug")))
    )

    with pytest.raises(KeyError):
        await stop_server(server)


@pytest.mark.asyncio
async def test_stop_server_sweeper_cleanup_swallows_a_typed_error() -> None:
    from structlog.testing import capture_logs

    sweeper = SimpleNamespace(
        cleanup=AsyncMock(side_effect=OSError("connection closed"))
    )
    server = SimpleNamespace(_task_orphan_sweeper=sweeper)

    with capture_logs() as logs:
        await stop_server(server)

    assert any(
        "Error stopping task_orphan_sweeper" in entry.get("event", "") for entry in logs
    )


@pytest.mark.asyncio
async def test_stop_server_sweeper_cleanup_propagates_an_unexpected_error() -> None:
    sweeper = SimpleNamespace(cleanup=AsyncMock(side_effect=KeyError("bug")))
    server = SimpleNamespace(_task_orphan_sweeper=sweeper)

    with pytest.raises(KeyError):
        await stop_server(server)


@pytest.mark.asyncio
async def test_stop_server_client_stop_propagates_an_unexpected_error() -> None:
    client = SimpleNamespace(
        _client=SimpleNamespace(stop=AsyncMock(side_effect=KeyError("bug")))
    )
    server = SimpleNamespace(mcp_client=client)

    with pytest.raises(KeyError):
        await stop_server(server)
