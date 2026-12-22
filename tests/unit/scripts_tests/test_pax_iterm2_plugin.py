"""Tests for the Pax iTerm2 plugin's status-dot and outline behavior."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import importlib.util
from pathlib import Path
import sys
import types
from typing import Any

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
    module.__path__ = []  # type: ignore[attr-defined]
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
    capabilities.AbstractCapability = AbstractCapability  # type: ignore[attr-defined]
    capabilities.AgentCapability = AgentCapability  # type: ignore[attr-defined]
    capabilities.on_event = on_event  # type: ignore[attr-defined]
    pydantic_ai = _stub_module("pydantic_ai")
    pydantic_ai.capabilities = capabilities  # type: ignore[attr-defined]

    class TaskStatus(Enum):
        pending = "pending"
        in_progress = "in_progress"
        completed = "completed"
        cancelled = "cancelled"
        blocked = "blocked"

    class PlanItem:
        pass

    planning = _stub_module("pydantic_ai_harness.planning")
    planning.PlanCreatedEvent = type("PlanCreatedEvent", (), {})  # type: ignore[attr-defined]
    planning.PlanDeletedEvent = type("PlanDeletedEvent", (), {})  # type: ignore[attr-defined]
    planning.PlanItem = PlanItem  # type: ignore[attr-defined]
    planning.PlanUpdatedEvent = type("PlanUpdatedEvent", (), {})  # type: ignore[attr-defined]
    planning.TaskStatus = TaskStatus  # type: ignore[attr-defined]
    harness = _stub_module("pydantic_ai_harness")
    harness.planning = planning  # type: ignore[attr-defined]

    class RunWaits:
        def __init__(self, on_change: object = None) -> None:
            self.on_change = on_change
            self.has_approvals = False
            self.has_questions = False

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
        "TurnEnd",
        "TurnStart",
    ):
        setattr(plugins, name, type(name, (), {}))
    plugins.Plugin = Plugin  # type: ignore[attr-defined]
    builtin_planning = _stub_module("pydantic_ai_pax.builtin_plugins.planning")
    builtin_planning.run_planning = lambda ctx: None  # type: ignore[attr-defined]
    run_waits = _stub_module("pydantic_ai_pax.builtin_plugins.run_waits")
    run_waits.RunWaits = RunWaits  # type: ignore[attr-defined]
    run_waits.RunWaitsCapability = RunWaitsCapability  # type: ignore[attr-defined]
    builtin_plugins = _stub_module("pydantic_ai_pax.builtin_plugins")
    builtin_plugins.planning = builtin_planning  # type: ignore[attr-defined]
    builtin_plugins.run_waits = run_waits  # type: ignore[attr-defined]
    commands = _stub_module("pydantic_ai_pax.commands")
    commands.Command = Command  # type: ignore[attr-defined]
    process_plugins = _stub_module("pydantic_ai_pax.plugins.process_plugins")
    process_plugins.handled_session = lambda: None  # type: ignore[attr-defined]
    terminal_osc = _stub_module("pydantic_ai_pax.ui.terminal_osc")
    terminal_osc.terminal_writable = lambda console: writable  # type: ignore[attr-defined]
    terminal_osc.tmux_passthrough = lambda sequence: sequence  # type: ignore[attr-defined]
    terminal_osc.write_terminal_osc = (  # type: ignore[attr-defined]
        lambda console, data: writes.append(data) or True
    )
    ui = _stub_module("pydantic_ai_pax.ui")
    ui.terminal_osc = terminal_osc  # type: ignore[attr-defined]
    pax = _stub_module("pydantic_ai_pax")
    pax.builtin_plugins = builtin_plugins  # type: ignore[attr-defined]
    pax.commands = commands  # type: ignore[attr-defined]
    pax.plugins = plugins  # type: ignore[attr-defined]
    pax.ui = ui  # type: ignore[attr-defined]

    for name, module in {
        "pydantic_ai": pydantic_ai,
        "pydantic_ai.capabilities": capabilities,
        "pydantic_ai_harness": harness,
        "pydantic_ai_harness.planning": planning,
        "pydantic_ai_pax": pax,
        "pydantic_ai_pax.builtin_plugins": builtin_plugins,
        "pydantic_ai_pax.builtin_plugins.planning": builtin_planning,
        "pydantic_ai_pax.builtin_plugins.run_waits": run_waits,
        "pydantic_ai_pax.commands": commands,
        "pydantic_ai_pax.plugins": plugins,
        "pydantic_ai_pax.plugins.process_plugins": process_plugins,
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


def test_tab_indicator_sequence(monkeypatch: pytest.MonkeyPatch) -> None:
    plugin, _ = _load_plugin(monkeypatch)
    assert plugin._set_tab_indicator("A06BFF") == "\x1b]21337;indicator=#A06BFF\x1b\\"
    assert plugin._set_tab_indicator("") == "\x1b]21337;indicator=\x1b\\"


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


def test_clear_resets_legacy_tint_and_dot(monkeypatch: pytest.MonkeyPatch) -> None:
    plugin, writes = _load_plugin(monkeypatch)
    instance = plugin.Iterm2(_Host(), plugin.Iterm2Settings())
    writes.clear()
    instance._clear()
    data = "".join(writes)
    assert "1337;SetColors=tab=default" in data
    assert "\x1b]21337;indicator=\x1b\\" in data


def test_get_capabilities_includes_tool_tracker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin, _ = _load_plugin(monkeypatch)
    instance = plugin.Iterm2(_Host(), plugin.Iterm2Settings())
    capabilities = instance.get_capabilities()
    assert any(isinstance(cap, plugin._ToolTracker) for cap in capabilities)
