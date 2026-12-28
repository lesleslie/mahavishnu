"""Tests for the Pax iTerm2 plugin's status-dot and outline behavior."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum
import importlib.util
import json
from pathlib import Path
import sys
import types
from typing import Any, Self

import pytest

pytestmark = pytest.mark.unit

_PLUGIN = (
    Path(__file__).resolve().parents[3]
    / ".pax"
    / "home-assets"
    / "pax"
    / "plugins"
    / "iterm2.py"
)


def _stub_module(name: str) -> types.ModuleType:
    module = types.ModuleType(name)
    module.__path__ = []  # ty: ignore[missing-attribute]
    return module


def _install_stubs(
    monkeypatch: pytest.MonkeyPatch, *, writable: bool = True
) -> list[str]:
    writes: list[str] = []

    class AbstractCapability:
        def __class_getitem__(cls, item: object) -> type:
            return cls

    class AgentCapability(AbstractCapability):
        pass

    def on_event(*args: object, **kwargs: object) -> Any:
        def decorate(func: Any) -> Any:
            return func

        return decorate

    capabilities = _stub_module("pydantic_ai.capabilities")
    capabilities.AbstractCapability = AbstractCapability  # ty: ignore[missing-attribute]
    capabilities.AgentCapability = AgentCapability  # ty: ignore[missing-attribute]
    capabilities.on_event = on_event  # ty: ignore[missing-attribute]
    pydantic_ai = _stub_module("pydantic_ai")
    pydantic_ai.capabilities = capabilities  # ty: ignore[missing-attribute]
    pydantic_ai.RunContext = type("RunContext", (), {})  # ty: ignore[missing-attribute]
    pydantic_ai.DeferredToolRequestsEvent = type(  # ty: ignore[missing-attribute]
        "DeferredToolRequestsEvent", (), {}
    )
    pydantic_ai.DeferredToolResultsEvent = type(  # ty: ignore[missing-attribute]
        "DeferredToolResultsEvent", (), {}
    )

    class TaskStatus(Enum):
        pending = "pending"
        in_progress = "in_progress"
        completed = "completed"
        cancelled = "cancelled"
        blocked = "blocked"

    class PlanItem:
        pass

    planning = _stub_module("pydantic_ai_harness.planning")
    planning.PlanCreatedEvent = type("PlanCreatedEvent", (), {})  # ty: ignore[missing-attribute]
    planning.PlanDeletedEvent = type("PlanDeletedEvent", (), {})  # ty: ignore[missing-attribute]
    planning.PlanItem = PlanItem  # ty: ignore[missing-attribute]
    planning.PlanUpdatedEvent = type("PlanUpdatedEvent", (), {})  # ty: ignore[missing-attribute]
    planning.TaskStatus = TaskStatus  # ty: ignore[missing-attribute]
    harness = _stub_module("pydantic_ai_harness")
    harness.planning = planning  # ty: ignore[missing-attribute]
    ask_user = _stub_module("pydantic_ai_harness.ask_user")
    ask_user.AskUserRequestedEvent = type("AskUserRequestedEvent", (), {})  # ty: ignore[missing-attribute]
    ask_user.AskUserAnsweredEvent = type("AskUserAnsweredEvent", (), {})  # ty: ignore[missing-attribute]
    permissions = _stub_module("pydantic_ai_harness.permissions")
    permissions.permission_requests = lambda requests: []  # ty: ignore[missing-attribute]
    harness.ask_user = ask_user  # ty: ignore[missing-attribute]
    harness.permissions = permissions  # ty: ignore[missing-attribute]

    class RunWaits:
        def __init__(self, on_change: object = None) -> None:
            self.on_change = on_change
            self.has_approvals = False
            self.has_questions = False
            self.approvals: dict[str, object] = {}
            self.questions: dict[str, object] = {}

    class RunWaitsCapability:
        def __init__(self, waits: object) -> None:
            self.waits = waits

    class Command:
        def __init__(self, **kwargs: object) -> None:
            self.kwargs = kwargs

    class Plugin:
        def __class_getitem__(cls, item: object) -> type:
            return cls

        def __init__(self, host: object = None, settings: object = None) -> None:
            self.host = host
            self.settings = settings

    plugins = _stub_module("pydantic_ai_pax.plugins")
    for name in (
        "CommandEnd",
        "ConversationChanged",
        "PluginHost",
        "SessionEnd",
        "SessionStart",
        "TaskProgress",
        "TurnEnd",
        "TurnStart",
    ):
        setattr(plugins, name, type(name, (), {}))

    class FieldRow:
        def __init__(self, **kwargs: object) -> None:
            self.__dict__.update(kwargs)

    class ModelFieldSource:
        def __class_getitem__(cls, item: object) -> type:
            return cls

        def __init__(self, host: object, model: object, **kwargs: object) -> None:
            self._host = host
            self._model = model
            self.title = kwargs.get("title")
            self._rows = kwargs.get("rows", ())

        @property
        def settings(self):
            return self._host.settings(self._model)

        def rows(self):
            return self._rows

        def current(self, row: object) -> str:
            return ""

        def parse(self, row: object, raw: str) -> object:
            return raw

        def problem(self, row: object, text: str) -> str | None:
            return None

        def apply(self, row: object, raw: str) -> str:
            return "saved"

        def reset(self, row: object) -> str:
            return "reset"

        def save(self, settings: object) -> None:
            self._host.save_settings(settings)

    class SettingsMenu:
        def __init__(self, **kwargs: object) -> None:
            self.__dict__.update(kwargs)

    plugins.Plugin = Plugin  # ty: ignore[missing-attribute]
    plugins.FieldRow = FieldRow  # ty: ignore[missing-attribute]
    plugins.ModelFieldSource = ModelFieldSource  # ty: ignore[missing-attribute]
    plugins.SettingsMenu = SettingsMenu  # ty: ignore[missing-attribute]
    sign_in = _stub_module("pydantic_ai_pax.plugins.sign_in")
    sign_in.SIGNING_IN = "signing_in"  # ty: ignore[missing-attribute]
    plugins.sign_in = sign_in  # ty: ignore[missing-attribute]
    builtin_planning = _stub_module("pydantic_ai_pax.builtin_plugins.planning")
    builtin_planning.run_planning = lambda ctx: None  # ty: ignore[missing-attribute]
    run_waits = _stub_module("pydantic_ai_pax.builtin_plugins.run_waits")
    run_waits.RunWaits = RunWaits  # ty: ignore[missing-attribute]
    run_waits.RunWaitsCapability = RunWaitsCapability  # ty: ignore[missing-attribute]
    builtin_plugins = _stub_module("pydantic_ai_pax.builtin_plugins")
    builtin_plugins.planning = builtin_planning  # ty: ignore[missing-attribute]
    builtin_plugins.run_waits = run_waits  # ty: ignore[missing-attribute]
    commands = _stub_module("pydantic_ai_pax.commands")
    commands.Command = Command  # ty: ignore[missing-attribute]
    process_plugins = _stub_module("pydantic_ai_pax.plugins.process_plugins")
    process_plugins.handled_session = lambda: None  # ty: ignore[missing-attribute]
    terminal_osc = _stub_module("pydantic_ai_pax.ui.terminal_osc")
    terminal_osc.terminal_writable = lambda console: writable  # ty: ignore[missing-attribute]
    terminal_osc.tmux_passthrough = lambda sequence: sequence  # ty: ignore[missing-attribute]
    terminal_osc.write_terminal_osc = (  # ty: ignore[missing-attribute]
        lambda console, data: writes.append(data) or True
    )
    ui = _stub_module("pydantic_ai_pax.ui")
    ui.terminal_osc = terminal_osc  # ty: ignore[missing-attribute]
    pax = _stub_module("pydantic_ai_pax")
    pax.builtin_plugins = builtin_plugins  # ty: ignore[missing-attribute]
    pax.commands = commands  # ty: ignore[missing-attribute]
    pax.plugins = plugins  # ty: ignore[missing-attribute]
    pax.ui = ui  # ty: ignore[missing-attribute]

    for name, module in {
        "pydantic_ai": pydantic_ai,
        "pydantic_ai.capabilities": capabilities,
        "pydantic_ai_harness": harness,
        "pydantic_ai_harness.ask_user": ask_user,
        "pydantic_ai_harness.permissions": permissions,
        "pydantic_ai_harness.planning": planning,
        "pydantic_ai_pax": pax,
        "pydantic_ai_pax.builtin_plugins": builtin_plugins,
        "pydantic_ai_pax.builtin_plugins.planning": builtin_planning,
        "pydantic_ai_pax.builtin_plugins.run_waits": run_waits,
        "pydantic_ai_pax.commands": commands,
        "pydantic_ai_pax.plugins": plugins,
        "pydantic_ai_pax.plugins.process_plugins": process_plugins,
        "pydantic_ai_pax.plugins.sign_in": sign_in,
        "pydantic_ai_pax.ui": ui,
        "pydantic_ai_pax.ui.terminal_osc": terminal_osc,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)
    return writes


def _load_plugin(
    monkeypatch: pytest.MonkeyPatch, *, writable: bool = True
) -> tuple[types.ModuleType, list[str]]:
    writes = _install_stubs(monkeypatch, writable=writable)
    monkeypatch.setenv("TERM_PROGRAM", "iTerm.app")
    for key in ("LC_TERMINAL", "LC_TERMINAL_PROGRAM"):
        monkeypatch.delenv(key, raising=False)
    spec = importlib.util.spec_from_file_location("pax_iterm2_plugin_test", _PLUGIN)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["pax_iterm2_plugin_test"] = module
    spec.loader.exec_module(module)
    return module, writes


@dataclass
class _Conversation:
    conversation_id: str = "conv-test"
    title: str | None = None


class _Host:
    conversation = _Conversation()
    directory = Path("/tmp/pax-iterm2-plugin-test")
    console = object()

    async def default_model_name(self) -> str:
        return "test-model"


@pytest.mark.req(["REQ-ITERM2HUD-004"])
def test_tool_color_matches_palette_and_families(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin, _ = _load_plugin(monkeypatch)
    assert plugin._tool_color("run_code") == "2A55FF"
    assert plugin._tool_color("shell") == "A06BFF"
    assert plugin._tool_color("write_file") == "38D39F"
    assert plugin._tool_color("mcp__read_something") == "6B93FF"
    assert plugin._tool_color("write_plan") == "FFC857"
    assert plugin._tool_color("delegate_task") == "FF9500"
    assert plugin._tool_color("mcp__unknown") == "6B93FF"


@pytest.mark.req(["REQ-ITERM2HUD-002"])
def test_tab_indicator_sequence(monkeypatch: pytest.MonkeyPatch) -> None:
    plugin, _ = _load_plugin(monkeypatch)
    assert plugin._set_tab_indicator("A06BFF") == "\x1b]21337;indicator=#A06BFF\x1b\\"
    assert plugin._set_tab_indicator("") == "\x1b]21337;indicator=\x1b\\"


@pytest.mark.req(["REQ-ITERM2HUD-002"])
def test_report_uses_outline_not_static_tab_color(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin, writes = _load_plugin(monkeypatch)
    instance = plugin.Iterm2(_Host(), plugin.Iterm2Settings())
    writes.clear()
    instance._report()
    data = "".join(writes)
    assert "1337;SetColors=tab=" not in data
    assert "\x1b]21337;indicator=#00D75F\x1b\\" in data


@pytest.mark.req(["REQ-ITERM2HUD-004"])
def test_active_tool_colors_dot_and_restores_working_color(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin, writes = _load_plugin(monkeypatch)
    instance = plugin.Iterm2(_Host(), plugin.Iterm2Settings())
    instance._turns = 1
    instance._last_state = None
    writes.clear()
    instance._set_active_tool("shell")
    first = "".join(writes)
    assert "\x1b]21337;indicator=#A06BFF\x1b\\" in first
    assert "1337;SetColors=tab=" not in first
    writes.clear()
    instance._clear_active_tool("shell")
    second = "".join(writes)
    assert "\x1b]21337;indicator=#FF9500\x1b\\" in second
    assert "1337;SetColors=tab=" not in second


@pytest.mark.req(["REQ-ITERM2HUD-002"])
def test_clear_resets_legacy_tint_and_dot(monkeypatch: pytest.MonkeyPatch) -> None:
    plugin, writes = _load_plugin(monkeypatch)
    instance = plugin.Iterm2(_Host(), plugin.Iterm2Settings())
    writes.clear()
    instance._clear()
    data = "".join(writes)
    assert "1337;SetColors=tab=default" in data
    assert "\x1b]21337;indicator=\x1b\\" in data


@pytest.mark.req(["REQ-ITERM2HUD-004"])
def test_get_capabilities_includes_tool_tracker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin, _ = _load_plugin(monkeypatch)
    instance = plugin.Iterm2(_Host(), plugin.Iterm2Settings())
    capabilities = instance.get_capabilities()
    assert any(isinstance(cap, plugin._ToolTracker) for cap in capabilities)
    assert any(isinstance(cap, plugin._WaitTracker) for cap in capabilities)


@pytest.mark.req(["REQ-ITERM2HUD-001"])
def test_settings_preserve_dot_color_and_normalize_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin, _ = _load_plugin(monkeypatch)
    settings = plugin.Iterm2Settings(dot_color=False)
    assert settings.dot_color is False
    assert settings.hud_fields == list(plugin.FALLBACK_DEFAULT_FIELDS)
    normalized = plugin.Iterm2Settings(hud_fields=["40", "bogus", "10", "10"])
    assert normalized.hud_fields == ["10", "40"]


@pytest.mark.req(["REQ-ITERM2HUD-001", "REQ-ITERM2HUD-008"])
def test_settings_menu_toggles_fields_and_presets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin, _ = _load_plugin(monkeypatch)

    class MenuHost(_Host):
        def __init__(self) -> None:
            self.current: object = plugin.Iterm2Settings()

        def settings(self, model: object) -> object:
            return self.current

        def save_settings(self, settings: object) -> None:
            self.current = settings

    host = MenuHost()
    source = plugin._Iterm2FieldSource(host)
    rows = {row.key: row for row in source.rows()}
    assert "field.10" in rows
    assert "preset" in rows
    assert source.current(rows["field.10"]) == "true"
    source.apply(rows["field.10"], "false")
    assert "10" not in host.current.hud_fields
    source.apply(rows["preset"], "minimal")
    assert host.current.hud_fields == ["10", "11", "13"]


@pytest.mark.req(["REQ-ITERM2HUD-002", "REQ-ITERM2HUD-005"])
def test_blocked_detail_and_plan_shape_vars(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    plugin, _ = _load_plugin(monkeypatch)
    instance = plugin.Iterm2(_Host(), plugin.Iterm2Settings())
    instance._waits.has_approvals = True
    instance._approval_labels = {"call-1": "shell"}
    instance._turns = 1
    instance._turn_started = 900.0
    instance._state_since = 900.0
    instance._blocked_since = 900.0
    TaskStatus = plugin.TaskStatus
    instance._plan_items = (
        SimpleNamespace(
            status=TaskStatus.completed,
            content="one",
            active_form="one",
        ),
        SimpleNamespace(
            status=TaskStatus.in_progress,
            content="two",
            active_form="doing two",
        ),
        SimpleNamespace(
            status=TaskStatus.blocked,
            content="three",
            active_form="three",
        ),
    )
    values = instance._desired_vars("approval")
    assert values["pax_blocked"] == "approval: shell"
    assert values["pax_blocked_count"] == "1 approval"
    assert values["pax_unread"] == "1"
    assert values["pax_plan"] == "1/3"
    assert values["pax_plan_blocked"] == "1"
    assert values["pax_plan_next"] == "doing two"
    assert values["pax_hud_fields"] == "10,11,12,13,14,20,31,40"
    assert values["pax_pid"]


@pytest.mark.req(["REQ-ITERM2HUD-006", "REQ-ITERM2HUD-007"])
def test_host_label_ssh_and_pool_summary(
    monkeypatch: pytest.MonkeyPatch, tmp_path: object
) -> None:
    plugin, _ = _load_plugin(monkeypatch)
    monkeypatch.setenv("SSH_CONNECTION", "1 2 3 4")
    assert plugin._host_label().startswith("ssh: ")
    assert plugin._summarize_pool({"total_workers": 3}) == "pool 3 workers"
    assert plugin._summarize_pool({"status": "degraded"}) == "pool degraded"


@pytest.mark.req(["REQ-ITERM2HUD-006"])
def test_sanitize_and_git_state_non_repo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin, _ = _load_plugin(monkeypatch)
    assert plugin._sanitize(" a\x1b[31m\nb ", 40) == "a[31m b"
    assert plugin._compute_git_state(Path("/tmp/pax-not-a-repo")) == ""


@pytest.mark.req(["REQ-ITERM2HUD-004", "REQ-ITERM2HUD-005"])
def test_tool_tracking_errors_and_task_summary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin, _ = _load_plugin(monkeypatch)

    class RunningTask:
        status = "running"
        agent = "Explore"
        activity = "reading"
        started_at = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)

    class Tasks:
        def listing(self) -> list[object]:
            return [RunningTask(), types.SimpleNamespace(status="completed")]

    class TaskHost(_Host):
        tasks = Tasks()

    instance = plugin.Iterm2(TaskHost(), plugin.Iterm2Settings())
    instance._set_active_tool("shell", "call-1")
    instance._set_active_tool("read_file", "call-2")
    instance._clear_active_tool(
        "shell", "call-1", types.SimpleNamespace(outcome="error")
    )
    assert [item[1] for item in instance._active_tools] == ["read_file"]
    assert instance._tool_count == 2
    assert instance._tool_errors == 1
    instance._refresh_tasks()
    values = instance._desired_vars("working")
    assert values["pax_tool"] == "read_file"
    assert values["pax_tool_count"] == "2"
    assert values["pax_tool_errors"] == "1"
    assert values["pax_tasks_count"] == "1"
    assert values["pax_tasks_label"] == "Explore"
    assert values["pax_tasks_started"] == str(
        int(datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC).timestamp())
    )


@pytest.mark.req(["REQ-ITERM2HUD-007"])
async def test_fleet_probe_gating_and_cancellation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin, _ = _load_plugin(monkeypatch)

    class Response:
        status_code = 200

    class FakeClient:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *args: object) -> bool:
            return False

        async def get(self, url: str) -> Response:
            return Response()

    fake_httpx = types.ModuleType("httpx")
    fake_httpx.AsyncClient = FakeClient  # ty: ignore[missing-attribute]
    fake_httpx.Timeout = object  # ty: ignore[missing-attribute]
    monkeypatch.setitem(sys.modules, "httpx", fake_httpx)

    async def fake_pool() -> str:
        return "pool 3 workers"

    monkeypatch.setattr(plugin, "_probe_pool", fake_pool)
    disabled = plugin.Iterm2(_Host(), plugin.Iterm2Settings(hud_fields=["10"]))
    disabled._iterm = True
    assert disabled._should_probe_fleet() is False
    no_probe = plugin.Iterm2(
        _Host(), plugin.Iterm2Settings(hud_fields=["62"], fleet_probe=False)
    )
    no_probe._iterm = True
    assert no_probe._should_probe_fleet() is False
    enabled = plugin.Iterm2(_Host(), plugin.Iterm2Settings(hud_fields=["62"]))
    enabled._iterm = True
    assert enabled._should_probe_fleet() is True
    data = await plugin._probe_fleet()
    assert data["fleet"] == "fleet 6/6"
    assert data["mcp"] == "mcp 5/5"
    assert data["pool"] == "pool 3 workers"
    detail = json.loads(data["detail"])
    assert detail["services"]["mahavishnu"] == "ok"
    assert len(detail["services"]) == 6
    task = asyncio.create_task(asyncio.sleep(60))
    enabled._fleet_task = task
    enabled._cancel_fleet()
    assert enabled._fleet_task is None
    with pytest.raises(asyncio.CancelledError):
        await task
