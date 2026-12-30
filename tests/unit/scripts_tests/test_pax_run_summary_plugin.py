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
from typing import Any, ClassVar

import pytest
from rich.console import Console
from rich.text import Text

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
    def __init__(self, width: int | None = None) -> None:
        self.width = width

    def render(self, diff: str) -> str:
        return f"\x1b[32m{diff}\x1b[0m"


class _FakeTheme:
    THINKING = "cyan"
    ACCENT = "magenta"
    MUTED = "grey50"
    SUCCESS = "green"
    truecolour: bool = True
    light_background_value: str | None = None
    accent_calls: ClassVar[list[str]] = []
    diff_widths: ClassVar[list[int | None]] = []

    @staticmethod
    def color(value: str) -> str:
        return "#9A9086" if value == _FakeTheme.MUTED else value

    @staticmethod
    def truecolor() -> bool:
        return _FakeTheme.truecolour

    @staticmethod
    def light_background() -> str | None:
        return _FakeTheme.light_background_value

    @staticmethod
    def current() -> None:
        return None

    @staticmethod
    def task_accent(task_id: str) -> str:
        tag = str(task_id)[:8]
        _FakeTheme.accent_calls.append(tag)
        return f"#{tag[:6]}"

    @staticmethod
    def diff_renderer(*, width: int | None = None) -> _FakeRenderer:
        _FakeTheme.diff_widths.append(width)
        return _FakeRenderer(width)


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
    plugin.host = types.SimpleNamespace(setting=lambda key: None, tasks=None)
    return plugin


def _task(event: object, task: object = None) -> types.SimpleNamespace:
    return types.SimpleNamespace(event=event, task=task)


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


def test_python_heredoc_shell_gets_a_summary(monkeypatch: pytest.MonkeyPatch) -> None:
    module = _load_plugin(monkeypatch)
    plugin = _plugin_instance(module)

    command = "python3 - <<'PY'\nE = \"\\x1b[34m\"\nprint(E)\nPY"
    header = plugin.render(
        _FakeFunctionToolCallEvent(
            _FakeToolCallPart("shell", {"command": command}, tool_call_id="call-h")
        )
    )
    assert header is not None
    assert header.name == "shell"
    assert header.summary == "running a Python heredoc"

    chained = "python3 - <<'PY'\nprint('x')\nPY\nls /tmp"
    assert module._shell_summary(chained) == "running a Python heredoc; listing /tmp"


def test_heredoc_body_is_not_read_as_shell_steps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_plugin(monkeypatch)

    command = "python3 - <<'PY'\nsubprocess.run(['git', 'status'])\nprint('x')\nPY"
    assert module._shell_summary(command) == "running a Python heredoc"
    assert module._shell_summary("cat > notes.txt <<'EOF'\nbody line\nEOF") == (
        "reading files"
    )
    # A shift operator inside quotes is not a heredoc redirection.
    assert module._shell_summary("python3 -c 'x = a << b'\nls /tmp") == (
        "running a Python one-liner; listing /tmp"
    )


def test_heredoc_purpose_comment_names_the_summary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_plugin(monkeypatch)

    command = "python3 - <<'PY'\n# Purpose: checking ANSI colours\nprint('x')\nPY"
    assert module._shell_summary(command) == "checking ANSI colours"


def test_child_tool_header_indents_under_shown_run_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_plugin(monkeypatch)
    assert module._parent_call_id("call-1") is None
    assert module._parent_call_id("call-1__0") == "call-1"
    assert module._parent_call_id("call-1__spec_2") == "call-1"
    assert module._call_indent("call-1", shown_parents={"call-1"}) == ""
    assert module._call_indent("call-1__0", shown_parents=set()) == ""
    assert module._call_indent("call-1__0", shown_parents={"call-1"}) == "  "
    assert module._call_indent("call-1__spec_2", shown_parents={"call-1"}) == "  "
    header = module._header(
        "shell",
        "running pytest",
        module._call_indent("call-1__0", shown_parents={"call-1"}),
    )
    rendered = _render(header)
    assert rendered.startswith(("  ● ", "  \x1b["))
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
    assert shown_parent.indent == "  "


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


# -- task-row attribution: [id] tags, accent bullets, diff gutter --


_TASK_ID = "939ce1780000000000000000000000ab"
_TASK = types.SimpleNamespace(id=_TASK_ID, parent_id=None)


@pytest.fixture(autouse=True)
def _reset_fake_theme(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_FakeTheme, "truecolour", True)
    monkeypatch.setattr(_FakeTheme, "light_background_value", None)
    monkeypatch.setattr(_FakeTheme, "accent_calls", [])
    monkeypatch.setattr(_FakeTheme, "diff_widths", [])


def _render_styled(renderable: object, *, width: int = 80) -> str:
    console = Console(
        file=StringIO(),
        width=width,
        force_terminal=True,
        color_system="truecolor",
        legacy_windows=False,
    )
    console.print(renderable)  # ty: ignore[invalid-argument-type]
    return console.file.getvalue()


def _task_event() -> _FakeFunctionToolCallEvent:
    return _FakeFunctionToolCallEvent(
        _FakeToolCallPart("run_code", {"code": "# Purpose: test\nprint('x')"})
    )


@pytest.mark.req(["REQ-PAXATTR-002", "REQ-PAXATTR-004", "REQ-PAXATTR-005"])
def test_task_attribution_header_shows_tag_and_accent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_plugin(monkeypatch)
    plugin = _plugin_instance(module)

    header = plugin.render_task(_task(_task_event(), task=_TASK))

    assert header.task_tag == "939ce178"
    assert header.task_style == "#939ce1"
    assert _render(header) == "● run_code [939ce178] · test\n"
    console = Console(file=StringIO(), width=80)
    rows = list(header.__rich_console__(console, console.options))
    assert len(rows) == 1
    row = rows[0]
    assert row.plain == "● run_code [939ce178] · test"
    assert row.style == "#939ce1"
    tag_span = next(s for s in row.spans if row.plain[s.start : s.end] == "939ce178")
    assert tag_span.style == "#939ce1"
    for bracket in (" [", "]"):
        span = next(
            s for s in row.spans if row.plain[s.start : s.end] == bracket
        )
        assert span.style == "#9A9086"


@pytest.mark.req(["REQ-PAXATTR-002", "REQ-PAXATTR-004", "REQ-PAXATTR-005"])
def test_task_attribution_wraps_at_60_and_40_columns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_plugin(monkeypatch)
    plugin = _plugin_instance(module)
    summary = (
        "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu "
        "nu xi omicron pi rho sigma tau"
    )
    event = _FakeFunctionToolCallEvent(
        _FakeToolCallPart("run_code", {"code": f"# Purpose: {summary}\nprint('x')"})
    )
    header = plugin.render_task(_task(event, task=_TASK))
    prefix_len = len("● run_code [939ce178] · ")

    for width in (60, 40):
        lines = [
            Text.from_ansi(line).plain
            for line in _render_styled(header, width=width).splitlines()
        ]
        assert len(lines) > 1
        assert all(len(line) <= width for line in lines)
        assert lines[0].startswith("● run_code [939ce178] · ")
        assert all(line.startswith(" " * prefix_len) for line in lines[1:])


@pytest.mark.req(["REQ-PAXATTR-002", "REQ-PAXATTR-004", "REQ-PAXATTR-005"])
def test_task_attribution_empty_summary_still_shows_tag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_plugin(monkeypatch)

    header = module._header("shell", "", task_tag="939ce178", task_style="#939ce1")

    assert _render(header) == "● shell [939ce178]\n"


@pytest.mark.req(["REQ-PAXATTR-002", "REQ-PAXATTR-004", "REQ-PAXATTR-005"])
def test_task_attribution_main_render_has_no_tag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_plugin(monkeypatch)
    plugin = _plugin_instance(module)

    header = plugin.render(_task_event())

    assert header.task_tag is None
    assert _render(header) == "● run_code · test\n"


@pytest.mark.req(["REQ-PAXATTR-002", "REQ-PAXATTR-004", "REQ-PAXATTR-005"])
def test_task_attribution_diff_gutter(monkeypatch: pytest.MonkeyPatch) -> None:
    module = _load_plugin(monkeypatch)
    plugin = _plugin_instance(module)
    widths: list[int | None] = []

    class _PerLineRenderer:
        def render(self, diff: str) -> str:
            del diff
            return "\x1b[32m+new\x1b[0m\n\x1b[31m-old\x1b[0m\n"

    def fake_diff_renderer(*, width: int | None = None) -> _PerLineRenderer:
        widths.append(width)
        return _PerLineRenderer()

    monkeypatch.setattr(_FakeTheme, "diff_renderer", fake_diff_renderer)
    diff = plugin.render_task(
        _task(
            _FakeFileEditedEvent(
                tool_call_id="call-9",
                path="a.py",
                root_dir="/repo",
                diff="+new\n-old\n",
            ),
            task=_TASK,
        )
    )
    assert isinstance(diff, module._ToolDiff)
    assert diff.task_style == "#939ce1"
    console = Console(file=StringIO(), width=80)
    rows = list(diff.__rich_console__(console, console.options))
    assert widths == [79]
    assert [row.plain for row in rows] == ["▎+new", "▎-old"]
    assert all(row.no_wrap is False and row.overflow == "fold" for row in rows)
    assert all(row.style == "#939ce1" for row in rows)
    assert any(rows[0].plain[s.start : s.end] == "+new" for s in rows[0].spans)
    assert any(rows[1].plain[s.start : s.end] == "-old" for s in rows[1].spans)


@pytest.mark.req(["REQ-PAXATTR-002", "REQ-PAXATTR-004", "REQ-PAXATTR-005"])
def test_task_attribution_diff_empty_lines_and_truncated_gutter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_plugin(monkeypatch)
    plugin = _plugin_instance(module)

    class _Renderer:
        def render(self, diff: str) -> str:
            del diff
            return "\x1b[32m+new\x1b[0m\n\n\x1b[31m-old\x1b[0m"

    monkeypatch.setattr(
        _FakeTheme, "diff_renderer", staticmethod(lambda *, width=None: _Renderer())
    )
    diff = plugin.render_task(
        _task(
            _FakeFileEditedEvent(
                tool_call_id="call-10",
                path="a.py",
                root_dir="/repo",
                diff="+new\n\n-old\n",
                truncated=True,
            ),
            task=_TASK,
        )
    )
    console = Console(file=StringIO(), width=80)
    rows = [row.plain for row in diff.__rich_console__(console, console.options)]

    assert rows == ["▎+new", "▎", "▎-old", "▎Diff truncated."]


@pytest.mark.req(["REQ-PAXATTR-002", "REQ-PAXATTR-004", "REQ-PAXATTR-005"])
def test_task_attribution_env_disables(monkeypatch: pytest.MonkeyPatch) -> None:
    module = _load_plugin(monkeypatch)
    plugin = _plugin_instance(module)
    monkeypatch.setenv("PENNY_TASK_ATTRIBUTION", "0")

    header = plugin.render_task(_task(_task_event(), task=_TASK))

    assert header.task_tag is None
    assert header.task_style is None
    assert _render(header) == "● run_code · test\n"
    diff = plugin.render_task(
        _task(
            _FakeFileEditedEvent(
                tool_call_id="call-11",
                path="a.py",
                root_dir="/repo",
                diff="+x\n",
            ),
            task=_TASK,
        )
    )
    assert diff.task_style is None


@pytest.mark.req(["REQ-PAXATTR-002", "REQ-PAXATTR-004", "REQ-PAXATTR-005"])
def test_task_attribution_event_without_task_attr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_plugin(monkeypatch)
    plugin = _plugin_instance(module)

    header = plugin.render_task(types.SimpleNamespace(event=_task_event()))

    assert header.task_tag is None
    assert _render(header) == "● run_code · test\n"


@pytest.mark.req(["REQ-PAXATTR-002", "REQ-PAXATTR-004", "REQ-PAXATTR-005"])
def test_task_attribution_two_ids_two_accents(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_plugin(monkeypatch)
    plugin = _plugin_instance(module)
    first = plugin.render_task(
        _task(_task_event(), task=types.SimpleNamespace(id="939ce178" + "0" * 24))
    )
    second = plugin.render_task(
        _task(_task_event(), task=types.SimpleNamespace(id="256b450f" + "0" * 24))
    )

    assert first.task_style == "#939ce1"
    assert second.task_style == "#256b45"
    assert first.task_style != second.task_style


@pytest.mark.req(["REQ-PAXATTR-002", "REQ-PAXATTR-004", "REQ-PAXATTR-005"])
def test_task_attribution_short_id_is_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    module = _load_plugin(monkeypatch)
    plugin = _plugin_instance(module)

    header = plugin.render_task(
        _task(_task_event(), task=types.SimpleNamespace(id="abc"))
    )

    assert header.task_tag == "abc"
    assert _render(header) == "● run_code [abc] · test\n"


@pytest.mark.req(["REQ-PAXATTR-002", "REQ-PAXATTR-004", "REQ-PAXATTR-005"])
def test_task_attribution_falls_back_without_task_accent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_plugin(monkeypatch)
    plugin = _plugin_instance(module)
    monkeypatch.delattr(_FakeTheme, "task_accent")

    header = plugin.render_task(_task(_task_event(), task=_TASK))

    assert header.task_tag == "939ce178"
    assert header.task_style == "#9A9086"
    assert _render(header) == "● run_code [939ce178] · test\n"


@pytest.mark.req(["REQ-PAXATTR-002", "REQ-PAXATTR-004", "REQ-PAXATTR-005"])
def test_task_attribution_diff_folds_overlong_lines(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_plugin(monkeypatch)
    plugin = _plugin_instance(module)
    line = "- " + " + ".join(f"w{index}" for index in range(20))

    class _Renderer:
        def render(self, diff: str) -> str:
            del diff
            return f"\x1b[31m{line}\x1b[0m"

    monkeypatch.setattr(
        _FakeTheme, "diff_renderer", staticmethod(lambda *, width=None: _Renderer())
    )
    diff = plugin.render_task(
        _task(
            _FakeFileEditedEvent(
                tool_call_id="call-12",
                path="a.py",
                root_dir="/repo",
                diff=f"{line}\n",
            ),
            task=_TASK,
        )
    )
    for width in (60, 40):
        console = Console(
            file=StringIO(),
            width=width,
            force_terminal=True,
            color_system="truecolor",
            legacy_windows=False,
        )
        console.print(diff)
        lines = [
            Text.from_ansi(part).plain for part in console.file.getvalue().splitlines()
        ]
        assert len(lines) > 1
        assert all(len(part) <= width for part in lines)
        joined = "".join(lines).replace(" ", "")
        assert "w0" in joined
        assert "w19" in joined


@pytest.mark.req(["REQ-PAXATTR-002", "REQ-PAXATTR-004", "REQ-PAXATTR-005"])
def test_task_attribution_dot_style_wins_over_accent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_plugin(monkeypatch)
    header = module._header(
        "shell", "running", task_tag="939ce178", task_style="#939ce1"
    )
    header.dot_style = "red"
    console = Console(file=StringIO(), width=80)
    row = next(iter(header.__rich_console__(console, console.options)))

    assert row.style == "red"
    tag_span = next(s for s in row.spans if row.plain[s.start : s.end] == "939ce178")
    assert tag_span.style == "#939ce1"
    bracket_spans = [
        s for s in row.spans if row.plain[s.start : s.end] in (" [", "]")
    ]
    assert len(bracket_spans) == 2
    assert all(s.style == "#9A9086" for s in bracket_spans)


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
        self.indent = "  "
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
    assert header.indent == "  "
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


def test_run_summary_remembers_shell_command_for_expanded_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_plugin(monkeypatch)
    plugin = _plugin_instance(module)
    event = _FakeFunctionToolCallEvent(
        _FakeToolCallPart("shell", {"command": "cat src/a.py"}, tool_call_id="call-sh")
    )

    plugin.render(event)

    assert module._shell_command("call-sh") == "cat src/a.py"
    assert module._shell_command(None) is None
    module._remember_shell_command(
        _FakeFunctionToolCallEvent(
            _FakeToolCallPart("read_file", {"path": "src/a.py"}, tool_call_id="call-r")
        )
    )
    assert module._shell_command("call-r") is None


def test_run_summary_delegates_expanded_output_to_launcher_helper(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_plugin(monkeypatch)
    calls: list[tuple[str, int | None, str | None, str]] = []

    class PromptSurface:
        def markdown(self, *, render, width, expanded):
            self.expanded = expanded
            return types.SimpleNamespace(write=lambda *args, **kwargs: None)

    console = types.SimpleNamespace(
        is_terminal=True,
        file=None,
        width=80,
        color_system="truecolor",
        print=lambda *args, **kwargs: None,
    )
    surface = PromptSurface()
    console.file = surface

    class ToolOutput:
        pass

    tool_output = _stub_module("pydantic_ai_pax.ui.rendering.tool_output")
    tool_output.EXPAND_HINT = "ctrl+o to expand"  # ty: ignore[missing-attribute]
    tool_output.ToolOutput = ToolOutput  # ty: ignore[missing-attribute]
    tool_output.color_system = lambda current: "truecolor"  # ty: ignore[missing-attribute]
    tool_output.render_to_ansi = (  # ty: ignore[missing-attribute]
        lambda draw, *, width, colors: (draw(console), "")[1]
    )
    tool_output.shell_text = (  # ty: ignore[missing-attribute]
        lambda line, decoder: Text(line)
    )
    tool_output.terminal_text = (  # ty: ignore[missing-attribute]
        lambda text, keep="\n\t": text
    )
    tool_output._penny_print_expanded_shell = (  # ty: ignore[missing-attribute]
        lambda console, output, *, limit=None, command=None, indent="": calls.append(
            (output, limit, command, indent)
        )
    )
    prompt = _stub_module("pydantic_ai_pax.ui.prompt")
    prompt_surface = _stub_module("pydantic_ai_pax.ui.prompt.prompt_surface")
    prompt_surface.PromptSurface = PromptSurface  # ty: ignore[missing-attribute]
    prompt.prompt_surface = prompt_surface  # ty: ignore[missing-attribute]
    ui = sys.modules["pydantic_ai_pax.ui"]
    rendering = sys.modules["pydantic_ai_pax.ui.rendering"]
    rendering.tool_output = tool_output  # ty: ignore[missing-attribute]
    ui.prompt = prompt  # ty: ignore[missing-attribute]
    for name, stub in {
        "pydantic_ai_pax.ui.rendering.tool_output": tool_output,
        "pydantic_ai_pax.ui.prompt": prompt,
        "pydantic_ai_pax.ui.prompt.prompt_surface": prompt_surface,
    }.items():
        monkeypatch.setitem(sys.modules, name, stub)

    module._store_shell_command("call-1", "cat src/a.py")
    module.install_tool_output()
    fake = types.SimpleNamespace(
        _blank_owed=False,
        _owed=None,
        _labels={},
        console=console,
        separate=lambda: None,
    )

    block = ToolOutput._row(fake, "call-1", "exit 0", role="muted", expandable=True)

    assert block is not None
    surface.expanded(source="def f():\n    return 1", width=80)
    assert calls == [("def f():\n    return 1", None, "cat src/a.py", "  ")]
