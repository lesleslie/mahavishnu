"""Tests for the Pax run_summary plugin's delegated-task tool rows."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import importlib.util
from io import StringIO
import json
from pathlib import Path
import sys
import types
from typing import Any

import pytest
from rich.console import Console

pytestmark = pytest.mark.unit

_PLUGIN = (
    Path(__file__).resolve().parents[3]
    / ".pax"
    / "home-assets"
    / "pax"
    / "plugins"
    / "run_summary.py"
)


class _FakeToolCallPart:
    def __init__(
        self, tool_name: str, args: dict[str, Any], tool_call_id: str = "call-1"
    ) -> None:
        self.tool_name = tool_name
        self._args = args
        self.tool_call_id = tool_call_id

    def args_as_dict(self) -> dict[str, Any]:
        return dict(self._args)

    def args_as_json_str(self) -> str:
        return json.dumps(self._args)


class _FakeFunctionToolCallEvent:
    def __init__(self, part: _FakeToolCallPart) -> None:
        self.part = part


@dataclass(frozen=True)
class _FakeFileChangeRequestedEvent:
    tool_call_id: str | None = None
    path: str = ""
    root_dir: str = ""
    operation: str = "write"
    diff: str = ""
    truncated: bool = False
    cancelled: bool = False


@dataclass(frozen=True)
class _FakeFileEditedEvent:
    tool_call_id: str | None = None
    path: str = ""
    root_dir: str = ""
    diff: str = ""
    truncated: bool = False


@dataclass(frozen=True)
class _FakeFileWrittenEvent:
    tool_call_id: str | None = None
    path: str = ""
    root_dir: str = ""


class _FakeRenderer:
    def render(self, diff: str) -> str:
        return f"\x1b[32m{diff}\x1b[0m"


class _FakeTheme:
    THINKING = "cyan"
    ACCENT = "magenta"
    MUTED = "grey50"
    SUCCESS = "green"

    @staticmethod
    def color(value: str) -> str:
        return value

    @staticmethod
    def diff_renderer(*, width: int | None = None) -> _FakeRenderer:
        del width
        return _FakeRenderer()


def _stub_module(name: str) -> types.ModuleType:
    module = types.ModuleType(name)
    module.__path__ = []  # ty: ignore[missing-attribute]
    return module


def _install_stubs(monkeypatch: pytest.MonkeyPatch) -> None:
    class Capability:
        def __init__(self, **kwargs: object) -> None:
            self.kwargs = kwargs

        def __class_getitem__(cls, item: object) -> type:
            return cls

    class Plugin:
        def __init__(self, host: object = None, settings: object = None) -> None:
            self.host = host
            self.settings = settings

        def __class_getitem__(cls, item: object) -> type:
            return cls

    capabilities = _stub_module("pydantic_ai.capabilities")
    capabilities.AgentCapability = Capability  # ty: ignore[missing-attribute]
    capabilities.Capability = Capability  # ty: ignore[missing-attribute]
    pydantic_ai = _stub_module("pydantic_ai")
    pydantic_ai.AgentStreamEvent = object  # ty: ignore[missing-attribute]
    pydantic_ai.FunctionToolCallEvent = _FakeFunctionToolCallEvent  # ty: ignore[missing-attribute]
    pydantic_ai.capabilities = capabilities  # ty: ignore[missing-attribute]

    file_system = _stub_module("pydantic_ai_harness.file_system")
    file_system.FileChangeRequestedEvent = _FakeFileChangeRequestedEvent  # ty: ignore[missing-attribute]
    file_system.FileEditedEvent = _FakeFileEditedEvent  # ty: ignore[missing-attribute]
    file_system.FileWrittenEvent = _FakeFileWrittenEvent  # ty: ignore[missing-attribute]
    harness = _stub_module("pydantic_ai_harness")
    harness.file_system = file_system  # ty: ignore[missing-attribute]
    shell = _stub_module("pydantic_ai_harness.shell")
    shell.CommandStartedEvent = type("CommandStartedEvent", (), {})  # ty: ignore[missing-attribute]
    harness.shell = shell  # ty: ignore[missing-attribute]

    plugins = _stub_module("pydantic_ai_pax.plugins")
    plugins.NoSettings = type("NoSettings", (), {})  # ty: ignore[missing-attribute]
    plugins.Plugin = Plugin  # ty: ignore[missing-attribute]
    plugins.PluginHost = type("PluginHost", (), {})  # ty: ignore[missing-attribute]
    plugins.TaskProgress = type("TaskProgress", (), {})  # ty: ignore[missing-attribute]
    rendering = _stub_module("pydantic_ai_pax.ui.rendering")
    rendering.theme = _FakeTheme  # ty: ignore[missing-attribute]
    ui = _stub_module("pydantic_ai_pax.ui")
    ui.rendering = rendering  # ty: ignore[missing-attribute]
    pax = _stub_module("pydantic_ai_pax")
    pax.plugins = plugins  # ty: ignore[missing-attribute]
    pax.ui = ui  # ty: ignore[missing-attribute]

    for name, module in {
        "pydantic_ai": pydantic_ai,
        "pydantic_ai.capabilities": capabilities,
        "pydantic_ai_harness": harness,
        "pydantic_ai_harness.file_system": file_system,
        "pydantic_ai_harness.shell": shell,
        "pydantic_ai_pax": pax,
        "pydantic_ai_pax.plugins": plugins,
        "pydantic_ai_pax.ui": ui,
        "pydantic_ai_pax.ui.rendering": rendering,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)


def _load_plugin(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    _install_stubs(monkeypatch)
    spec = importlib.util.spec_from_file_location("pax_run_summary_test", _PLUGIN)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _plugin_instance(module: types.ModuleType) -> Any:
    plugin = object.__new__(module.RunSummary)
    plugin._changes = {}
    plugin._shell_calls = set()
    plugin._shown_run_codes = set()
    plugin.host = types.SimpleNamespace(setting=lambda key: None)
    return plugin


def _task(event: object) -> types.SimpleNamespace:
    return types.SimpleNamespace(event=event)


def _render(renderable: object) -> str:
    console = Console(file=StringIO(), width=80, force_terminal=False)
    console.print(renderable)  # ty: ignore[invalid-argument-type]
    return console.file.getvalue()


def test_task_edit_file_draws_header_then_diff(monkeypatch: pytest.MonkeyPatch) -> None:
    module = _load_plugin(monkeypatch)
    plugin = _plugin_instance(module)

    header = plugin.render_task(
        _task(
            _FakeFunctionToolCallEvent(
                _FakeToolCallPart("edit_file", {"path": "src/app.py"})
            )
        )
    )
    assert header.name == "edit_file"
    assert header.summary == "src/app.py"

    diff = plugin.render_task(
        _task(
            _FakeFileEditedEvent(
                tool_call_id="call-1",
                path="src/app.py",
                root_dir="/repo",
                diff="--- a/src/app.py\n+++ b/src/app.py\n@@ -1 +1 @@\n-old\n+new\n",
            )
        )
    )
    assert isinstance(diff, module._ToolDiff)
    rendered = _render(diff)
    assert "-old" in rendered
    assert "+new" in rendered


def test_task_write_file_diff_comes_from_its_change_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_plugin(monkeypatch)
    plugin = _plugin_instance(module)

    assert (
        plugin.render_task(
            _task(
                _FakeFileChangeRequestedEvent(
                    tool_call_id="call-2",
                    path="src/b.py",
                    root_dir="/repo",
                    operation="write",
                    diff="+hello\n",
                )
            )
        )
        is None
    )
    diff = plugin.render_task(
        _task(
            _FakeFileWrittenEvent(
                tool_call_id="call-2", path="src/b.py", root_dir="/repo"
            )
        )
    )
    assert isinstance(diff, module._ToolDiff)
    assert "+hello" in _render(diff)


def test_task_cancelled_or_mismatched_write_has_no_diff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_plugin(monkeypatch)
    plugin = _plugin_instance(module)

    plugin.render_task(
        _task(
            _FakeFileChangeRequestedEvent(
                tool_call_id="call-3",
                path="src/c.py",
                root_dir="/repo",
                operation="write",
                diff="+nope\n",
                cancelled=True,
            )
        )
    )
    assert (
        plugin.render_task(
            _task(
                _FakeFileWrittenEvent(
                    tool_call_id="call-3", path="src/c.py", root_dir="/repo"
                )
            )
        )
        is None
    )

    plugin.render_task(
        _task(
            _FakeFileChangeRequestedEvent(
                tool_call_id="call-4",
                path="src/d.py",
                root_dir="/repo",
                operation="write",
                diff="+nope\n",
            )
        )
    )
    assert (
        plugin.render_task(
            _task(
                _FakeFileWrittenEvent(
                    tool_call_id="call-4", path="src/other.py", root_dir="/repo"
                )
            )
        )
        is None
    )


def test_task_file_reads_and_shell_get_summary_lines(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_plugin(monkeypatch)
    plugin = _plugin_instance(module)

    read = plugin.render_task(
        _task(
            _FakeFunctionToolCallEvent(
                _FakeToolCallPart(
                    "read_file", {"path": "src/app.py", "offset": 10, "limit": 20}
                )
            )
        )
    )
    assert read.name == "read_file"
    assert read.summary == "src/app.py lines 10-29"

    listed = plugin.render_task(
        _task(
            _FakeFunctionToolCallEvent(
                _FakeToolCallPart("list_files", {"path": "src", "recursive": False})
            )
        )
    )
    assert listed.name == "list_files"
    assert listed.summary == "src not recursive"

    shell = plugin.render_task(
        _task(
            _FakeFunctionToolCallEvent(
                _FakeToolCallPart("shell", {"command": "pytest -q tests/unit"})
            )
        )
    )
    assert shell.name == "shell"
    assert "pytest" in shell.summary


def test_child_tool_header_indents_under_shown_run_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_plugin(monkeypatch)
    assert module._parent_call_id("call-1") is None
    assert module._parent_call_id("call-1__0") == "call-1"
    assert module._parent_call_id("call-1__spec_2") == "call-1"
    assert module._call_indent("call-1", shown_parents={"call-1"}) == ""
    assert module._call_indent("call-1__0", shown_parents=set()) == ""
    assert module._call_indent("call-1__0", shown_parents={"call-1"}) == "    "
    assert module._call_indent("call-1__spec_2", shown_parents={"call-1"}) == "    "
    header = module._header(
        "shell",
        "running pytest",
        module._call_indent("call-1__0", shown_parents={"call-1"}),
    )
    rendered = _render(header)
    assert rendered.startswith(("    ● ", "    \x1b["))
    assert "shell" in rendered


def test_child_rows_indent_only_after_run_code_header_renders(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_plugin(monkeypatch)
    plugin = _plugin_instance(module)

    hidden_parent = plugin.render(
        _FakeFunctionToolCallEvent(
            _FakeToolCallPart(
                "shell",
                {"command": "pytest -q"},
                tool_call_id="call-1__0",
            )
        )
    )
    assert hidden_parent.indent == ""

    wrapper = plugin.render(
        _FakeFunctionToolCallEvent(
            _FakeToolCallPart(
                "run_code",
                {"code": "# Purpose: listing\nawait shell('pytest -q')"},
                tool_call_id="call-2",
            )
        )
    )
    assert wrapper.indent == ""
    shown_parent = plugin.render(
        _FakeFunctionToolCallEvent(
            _FakeToolCallPart(
                "shell",
                {"command": "pytest -q"},
                tool_call_id="call-2__0",
            )
        )
    )
    assert shown_parent.indent == "    "


def test_task_other_tools_show_arguments_and_task_tools_stay_quiet(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_plugin(monkeypatch)
    plugin = _plugin_instance(module)

    grep = plugin.render_task(
        _task(
            _FakeFunctionToolCallEvent(
                _FakeToolCallPart("grep", {"pattern": "Popen", "path": "mahavishnu"})
            )
        )
    )
    assert grep.name == "grep"
    assert 'pattern="Popen"' in grep.summary

    assert (
        plugin.render_task(
            _task(
                _FakeFunctionToolCallEvent(
                    _FakeToolCallPart("delegate_task", {"task": "Purpose: x"})
                )
            )
        )
        is None
    )
    assert (
        plugin.render_task(
            _task(
                _FakeFunctionToolCallEvent(
                    _FakeToolCallPart("ask_parent", {"question": "Question: x"})
                )
            )
        )
        is None
    )


def test_task_diff_notes_truncation(monkeypatch: pytest.MonkeyPatch) -> None:
    module = _load_plugin(monkeypatch)
    plugin = _plugin_instance(module)

    diff = plugin.render_task(
        _task(
            _FakeFileEditedEvent(
                tool_call_id="call-5",
                path="src/big.py",
                root_dir="/repo",
                diff="+line\n",
                truncated=True,
            )
        )
    )
    assert "Diff truncated." in _render(diff)


# -- render_layout_fix must compose with Penny's live tool-call dots --


_PAX_DIR = Path(__file__).resolve().parents[3] / ".pax" / "home-assets" / "pax"
_LAUNCHER = _PAX_DIR / "penny-pax-launch.py"
_LAYOUT_FIX = _PAX_DIR / "plugins" / "render_layout_fix.py"


class _LivePart:
    def __init__(self, tool_call_id: str) -> None:
        self.tool_call_id = tool_call_id
        self.outcome = "success"


class _LiveEvent:
    def __init__(self, tool_call_id: str) -> None:
        self.part = _LivePart(tool_call_id)


class _LiveBlock:
    def __init__(self, render: Any) -> None:
        self.render = render
        self.written: list[str] = []
        self.invalidated = 0

    def write(self, text: str) -> None:
        self.written.append(text)

    def invalidate(self) -> None:
        self.invalidated += 1


class _LivePromptSurface:
    def __init__(self) -> None:
        self.blocks: list[_LiveBlock] = []

    def markdown(self, *, render: Any, width: int, expanded: Any = None) -> _LiveBlock:
        del width, expanded
        block = _LiveBlock(render)
        self.blocks.append(block)
        return block


class _LiveConsole:
    def __init__(self, surface: _LivePromptSurface) -> None:
        self.is_terminal = True
        self.file = surface
        self.width = 80
        self.printed: list[object] = []

    def print(self, *objects: object, **kwargs: object) -> None:
        del kwargs
        self.printed.extend(objects)


class _LiveTheme:
    SUCCESS = "#2CF54A"
    ERROR = "#FF2424"
    WARNING = "#FFFF00"
    MUTED = "grey50"
    ACCENT = "#00AAFF"
    THINKING = "cyan"
    EDIT_ORANGE = "#FFA500"

    def current(self) -> None:
        return None

    def light_background(self) -> None:
        return None

    def prompt_background(self) -> None:
        return None

    def color(self, value: str) -> str:
        return value

    def sgr(self, value: str) -> str:
        return value

    def truecolor(self) -> bool:
        return True


class _LiveBaseRenderer:
    async def _render_with_plugins(self, event: object) -> bool:
        del event
        return False

    def _render_result(self, event: object) -> None:
        del event


def _fresh_live_renderer_class() -> type:
    """A fresh StreamRenderer for one test, since the launcher patches it in place."""

    class StreamRenderer(_LiveBaseRenderer):
        pass

    return StreamRenderer


class _LiveHeader:
    _penny_header = True

    def __init__(self) -> None:
        self.name = "shell"
        self.summary = "running diff"
        self.indent = "    "
        self.dot_style: str | None = None


class _LiveToolOutput:
    def __init__(self) -> None:
        self._labels: dict[str, str] = {}
        self._owed: str | None = None
        self._blank_owed = False
        self.separate_calls = 0

    def separate(self) -> None:
        self.separate_calls += 1


class _LiveRendererMixin:
    def __init__(self, renderable: object) -> None:
        self._renderers = [lambda event: renderable]
        self.console = _LiveConsole(_LivePromptSurface())
        self._tool_output = _LiveToolOutput()
        self._compaction = types.SimpleNamespace(cancel=lambda: None)
        self.finished = 0
        self.stopped = 0
        self.before_events: list[object] = []
        self.printed_renderables: list[object] = []

    async def _before_plugin_renderable(self, event: object) -> None:
        self.before_events.append(event)

    async def finish(self) -> None:
        self.finished += 1

    def stop_loading(self) -> None:
        self.stopped += 1

    async def print_renderable(self, renderable: object) -> None:
        self.printed_renderables.append(renderable)


def _live_renderer(renderer_cls: type, renderable: object) -> Any:
    class Renderer(renderer_cls, _LiveRendererMixin):
        pass

    return Renderer(renderable)


def _install_live_stubs(
    monkeypatch: pytest.MonkeyPatch, renderer_cls: type
) -> list[tuple[object, object]]:
    """Stub Pax modules and return the static header prints made by the plugin."""

    class Plugin:
        def __class_getitem__(cls, item: object) -> type:
            return cls

    printed_rows: list[tuple[object, object]] = []

    def print_row(console: object, renderable: object) -> None:
        printed_rows.append((console, renderable))

    def render_to_ansi(
        draw: Any, *, width: int, colors: object, height: int | None = None
    ) -> str:
        del width, colors, height
        draw(_LiveConsole(_LivePromptSurface()))
        return "row\n"

    def _module(name: str, *, package: bool = False) -> types.ModuleType:
        module = types.ModuleType(name)
        if package:
            module.__path__ = []  # ty: ignore[missing-attribute]
        return module

    pydantic_ai = _module("pydantic_ai", package=True)
    messages = _module("pydantic_ai.messages")
    messages.FunctionToolCallEvent = _LiveEvent  # ty: ignore[missing-attribute]
    pydantic_ai.messages = messages  # ty: ignore[missing-attribute]

    plugins = _module("pydantic_ai_pax.plugins")
    plugins.Plugin = Plugin  # ty: ignore[missing-attribute]

    ui = _module("pydantic_ai_pax.ui", package=True)
    rendering_pkg = _module("pydantic_ai_pax.ui.rendering", package=True)
    rendering = _module("pydantic_ai_pax.ui.rendering.rendering")
    rendering.StreamRenderer = renderer_cls  # ty: ignore[missing-attribute]
    task_failures = _module("pydantic_ai_pax.ui.rendering.task_failures")
    task_failures.print_row = print_row  # ty: ignore[missing-attribute]
    tool_output = _module("pydantic_ai_pax.ui.rendering.tool_output")
    tool_output.render_to_ansi = render_to_ansi  # ty: ignore[missing-attribute]
    rendering_pkg.rendering = rendering  # ty: ignore[missing-attribute]
    rendering_pkg.task_failures = task_failures  # ty: ignore[missing-attribute]
    rendering_pkg.tool_output = tool_output  # ty: ignore[missing-attribute]
    ui.rendering = rendering_pkg  # ty: ignore[missing-attribute]

    pax = _module("pydantic_ai_pax", package=True)
    pax.plugins = plugins  # ty: ignore[missing-attribute]
    pax.ui = ui  # ty: ignore[missing-attribute]

    for name, module in {
        "pydantic_ai": pydantic_ai,
        "pydantic_ai.messages": messages,
        "pydantic_ai_pax": pax,
        "pydantic_ai_pax.plugins": plugins,
        "pydantic_ai_pax.ui": ui,
        "pydantic_ai_pax.ui.rendering": rendering_pkg,
        "pydantic_ai_pax.ui.rendering.rendering": rendering,
        "pydantic_ai_pax.ui.rendering.task_failures": task_failures,
        "pydantic_ai_pax.ui.rendering.tool_output": tool_output,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)
    return printed_rows


def _live_rendering_module(renderer_cls: type) -> types.SimpleNamespace:
    return types.SimpleNamespace(
        markdown_style=lambda: object(),
        theme=_LiveTheme(),
        MarkdownRenderer=types.SimpleNamespace(),
        terminal_text=lambda text: text,
        PROMPT_MARKER="> ",
        _print_prompt_rows=None,
        StreamRenderer=renderer_cls,
        FunctionToolCallEvent=_LiveEvent,
        PromptSurface=_LivePromptSurface,
        color_system=lambda console: "truecolor",
    )


def test_launcher_live_plugin_headers_keep_their_dot_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    renderer_cls = _fresh_live_renderer_class()
    _install_live_stubs(monkeypatch, renderer_cls)
    launcher = _load_launcher_module("pax_penny_pax_live_header_test")
    module = _live_rendering_module(renderer_cls)
    launcher._patch_markdown_style(module)

    header = _LiveHeader()
    renderer = _live_renderer(renderer_cls, header)
    event = _LiveEvent("call-1__0")

    assert asyncio.run(renderer._render_with_plugins(event)) is True
    assert header.dot_style is not None
    assert header.dot_style.startswith("#")
    state = launcher._DOT_STATES["call-1__0"]
    assert state.status == "running"
    assert state.block is not None

    block = renderer.console.file.blocks[0]
    launcher._settle_call("call-1__0", failed=False)
    assert state.status == "ok"
    assert block.invalidated == 1
    block.render(source="", width=80)
    assert header.dot_style == _LiveTheme.SUCCESS


def test_render_layout_fix_uses_live_header_hook_and_keeps_tool_output_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    renderer_cls = _fresh_live_renderer_class()
    printed_rows = _install_live_stubs(monkeypatch, renderer_cls)
    launcher = _load_launcher_module("pax_penny_pax_layout_test")
    module = _live_rendering_module(renderer_cls)
    launcher._patch_markdown_style(module)
    layout_fix = _load_layout_fix_module("pax_render_layout_fix_test")
    layout_fix.install()

    header = _LiveHeader()
    renderer = _live_renderer(renderer_cls, header)
    event = _LiveEvent("call-1__0")

    assert asyncio.run(renderer._render_with_plugins(event)) is True
    assert printed_rows == []
    assert renderer.printed_renderables == []
    assert header.indent == "    "
    assert header.dot_style is not None
    assert header.dot_style.startswith("#")
    assert "call-1__0" in launcher._DOT_STATES
    assert renderer._tool_output.separate_calls == 1
    assert renderer._tool_output._labels == {"call-1__0": "shell · running diff"}
    assert renderer._tool_output._owed == "call-1__0"
    assert renderer._tool_output._blank_owed is True

    header.dot_style = None
    static = _live_renderer(renderer_cls, header)
    static.console.is_terminal = False
    assert asyncio.run(static._render_with_plugins(event)) is True
    assert len(printed_rows) == 1


def test_render_layout_fix_falls_back_when_live_hook_is_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    renderer_cls = _fresh_live_renderer_class()
    printed_rows = _install_live_stubs(monkeypatch, renderer_cls)
    layout_fix = _load_layout_fix_module("pax_render_layout_fix_fallback_test")
    layout_fix.install()

    header = _LiveHeader()
    renderer = _live_renderer(renderer_cls, header)
    event = _LiveEvent("call-2")

    assert asyncio.run(renderer._render_with_plugins(event)) is True
    assert len(printed_rows) == 1
    assert printed_rows[0][1] is header
    assert renderer._tool_output._labels == {"call-2": "shell · running diff"}


def _load_launcher_module(name: str) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(name, _LAUNCHER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _load_layout_fix_module(name: str) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(name, _LAYOUT_FIX)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module
