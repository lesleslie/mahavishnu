"""Tests for the Pax harness_hooks session-end path.

Covers Phase 2 of the host-integration consolidation:

- a normal close runs the session_end hooks once and completes the session
- an interrupted session (eof/error) also runs them once
- a plugin unload/reload, or an unrelated ``close`` frame, runs nothing and
  leaves the marker for a later real close
- a session_end failure keeps the marker so the next start records a missed
  session_end
- a killed Pax (no ``on_session_end``) is recorded by the missed-event
  detector on the next session start
"""

from __future__ import annotations

import asyncio
import errno
import importlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import types
from types import FunctionType, SimpleNamespace
from typing import Any, ClassVar

from pydantic import BaseModel
import pytest

pytestmark = pytest.mark.unit

_PLUGIN = (
    Path(__file__).resolve().parents[3]
    / ".pax"
    / "home-assets"
    / "pax"
    / "plugins"
    / "harness_hooks.py"
)
_PROJECT_HOOKS_MANIFEST = _PLUGIN.parents[3] / "hooks" / "hooks.json"


def _stub_module(name: str) -> types.ModuleType:
    module = types.ModuleType(name)
    module.__path__ = []  # ty: ignore[missing-attribute]
    return module


def _install_stubs(monkeypatch: pytest.MonkeyPatch) -> None:
    class AbstractCapability:
        def __class_getitem__(cls, item: object) -> type:
            return cls

        def __init__(self, **kwargs: object) -> None:
            self.__dict__.update(kwargs)

    class SkipToolExecution(Exception):
        pass

    class UserError(Exception):
        pass

    class InstructionCapabilityPart:
        def __init_subclass__(cls, **kwargs: object) -> None:
            pass

        def __init__(self, **kwargs: object) -> None:
            self.__dict__.update(kwargs)

    class OperatorText:
        def __init__(self, text: str = "") -> None:
            self.text = text

    class UserSource:
        pass

    class Placeholder:
        def __init__(self, **kwargs: object) -> None:
            self.__dict__.update(kwargs)

    class Plugin:
        def __class_getitem__(cls, item: object) -> type:
            return cls

        def __init__(self, host: object = None, settings: object = None) -> None:
            self.host = host
            self.settings = settings

    class RunContext:
        def __class_getitem__(cls, item: object) -> type:
            return cls

    capabilities = _stub_module("pydantic_ai.capabilities")
    capabilities.AbstractCapability = AbstractCapability  # ty: ignore[missing-attribute]
    exceptions = _stub_module("pydantic_ai.exceptions")
    exceptions.SkipToolExecution = SkipToolExecution  # ty: ignore[missing-attribute]
    exceptions.UserError = UserError  # ty: ignore[missing-attribute]
    messages = _stub_module("pydantic_ai.messages")
    for name in (
        "ModelRequest",
        "ModelResponse",
        "TextPart",
        "ToolCallPart",
        "ToolReturnPart",
        "UserPromptPart",
    ):
        setattr(messages, name, Placeholder)
    messages.InstructionCapabilityPart = InstructionCapabilityPart  # ty: ignore[missing-attribute]
    messages.OperatorText = OperatorText  # ty: ignore[missing-attribute]
    messages.UserSource = UserSource  # ty: ignore[missing-attribute]
    tools = _stub_module("pydantic_ai.tools")
    tools.RunContext = RunContext  # ty: ignore[missing-attribute]
    pydantic_ai = _stub_module("pydantic_ai")
    pydantic_ai.capabilities = capabilities  # ty: ignore[missing-attribute]
    pydantic_ai.exceptions = exceptions  # ty: ignore[missing-attribute]
    pydantic_ai.messages = messages  # ty: ignore[missing-attribute]
    pydantic_ai.tools = tools  # ty: ignore[missing-attribute]

    plugins = _stub_module("pydantic_ai_pax.plugins")
    for name in (
        "HistoryReplaced",
        "SessionEnd",
        "SessionStart",
        "TurnEnd",
        "TurnStart",
    ):
        setattr(plugins, name, Placeholder)
    plugins.Plugin = Plugin  # ty: ignore[missing-attribute]
    pydantic_ai_pax = _stub_module("pydantic_ai_pax")
    pydantic_ai_pax.plugins = plugins  # ty: ignore[missing-attribute]

    for name, module in {
        "pydantic_ai": pydantic_ai,
        "pydantic_ai.capabilities": capabilities,
        "pydantic_ai.exceptions": exceptions,
        "pydantic_ai.messages": messages,
        "pydantic_ai.tools": tools,
        "pydantic_ai_pax": pydantic_ai_pax,
        "pydantic_ai_pax.plugins": plugins,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)


def _harness_module(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> types.ModuleType:
    _install_stubs(monkeypatch)
    monkeypatch.setenv("PAX_HARNESS_HOOKS_STATE_DIR", str(tmp_path / "state"))
    spec = importlib.util.spec_from_file_location("pax_harness_hooks_test", _PLUGIN)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "pax_harness_hooks_test", module)
    spec.loader.exec_module(module)
    return module


class _Host:
    def __init__(self, directory: Path, session_id: str) -> None:
        self.directory = directory
        self.session_id = session_id
        self.conversation = SimpleNamespace(messages=[])
        self.warnings: list[str] = []

    def warn(self, message: str) -> None:
        self.warnings.append(message)


class _Runner:
    servers: ClassVar[list[str]] = []

    def __init__(
        self,
        events: list[tuple[str, str]],
        result_type: Any,
        *,
        fail_on: str | None = None,
        returncode: int = 0,
    ) -> None:
        self.entries = [
            {
                "event": event,
                "tools": None,
                "command": ["true"],
                "timeout": 5.0,
                "root": Path("/"),
                "source": "test",
                "_name": name,
            }
            for name, event in events
        ]
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._result_type = result_type
        self._fail_on = fail_on
        self._returncode = returncode

    def set_workspace(self, directory: Path) -> None:
        pass

    def matching(
        self, event: str, claude_tool: str | None = None
    ) -> list[dict[str, Any]]:
        del claude_tool
        return [entry for entry in self.entries if entry["event"] == event]

    async def run(
        self, entry: dict[str, Any], payload: dict[str, Any], cwd: str
    ) -> Any:
        del cwd
        if entry["_name"] == self._fail_on:
            raise RuntimeError("hook blew up")
        # Mirror HookRunner._run_process: the payload sent to a hook is JSON.
        json.dumps(payload)
        self.calls.append((entry["_name"], payload))
        return self._result_type(self._returncode, "", "")


def _plugin(
    module: types.ModuleType,
    tmp_path: Path,
    session_id: str,
    **runner_kwargs: Any,
):
    runner = _Runner(
        [
            ("agent-merge-on-end", "session_end"),
            ("jot-session-start", "session_start"),
        ],
        module.HookResult,
        **runner_kwargs,
    )
    host = _Host(tmp_path, session_id)
    plugin = module.HarnessHooks(host, None)
    plugin._runner = runner
    return plugin, host, runner


def _loader_function(name: str) -> Any:
    """A coroutine named ``name`` in Pax's plugin-loader module.

    ``_is_real_close`` matches ``close`` only in that module, like
    ``SessionPlugins.close``; ``unload`` stands for Pax's plugin unload path.
    """
    loader = types.ModuleType("pydantic_ai_pax.plugins.loader")

    async def close(plugin: Any, event: Any) -> None:
        await plugin.on_session_end(event)

    code = close.__code__.replace(co_name=name, co_qualname=name)
    return FunctionType(code, loader.__dict__, name)


def _session_end_calls(runner: _Runner) -> list[tuple[str, dict[str, Any]]]:
    return [call for call in runner.calls if call[0] == "agent-merge-on-end"]


def _missed_entries(tmp_path: Path, module: types.ModuleType) -> list[dict[str, Any]]:
    path = tmp_path / "state" / module._MISSED_EVENTS_FILE
    if not path.exists():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


@pytest.mark.req(["REQ-HOSTINT-002"])
async def test_normal_exit_runs_session_end_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = _harness_module(monkeypatch, tmp_path)
    plugin, host, runner = _plugin(module, tmp_path, "sess-normal")
    await plugin.on_session_start(SimpleNamespace(reason="startup"))
    marker = module._session_marker_path("sess-normal")
    assert marker.is_file()
    assert json.loads(marker.read_text(encoding="utf-8"))["pid"] == os.getpid()

    close = _loader_function("close")
    event = SimpleNamespace(reason="exit")
    await close(plugin, event)

    calls = _session_end_calls(runner)
    assert len(calls) == 1
    payload = calls[0][1]
    assert payload["hook_event_name"] == "SessionEnd"
    assert payload["reason"] == "exit"
    assert payload["session_id"] == "sess-normal"
    transcript = Path(payload["transcript_path"])
    assert transcript.is_file()
    assert transcript.parent == tmp_path / "state" / "transcripts"
    assert not marker.exists()
    assert _missed_entries(tmp_path, module) == []

    # A second close delivery must not run the merge trigger again.
    await close(plugin, event)
    assert len(_session_end_calls(runner)) == 1
    assert host.warnings == []


@pytest.mark.req(["REQ-HOSTINT-002"])
@pytest.mark.parametrize("reason", ["eof", "error"])
async def test_interrupted_session_runs_session_end_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, reason: str
) -> None:
    module = _harness_module(monkeypatch, tmp_path)
    plugin, host, runner = _plugin(module, tmp_path, f"sess-{reason}")
    await plugin.on_session_start(SimpleNamespace(reason="startup"))
    marker = module._session_marker_path(f"sess-{reason}")
    assert marker.is_file()

    await _loader_function("close")(plugin, SimpleNamespace(reason=reason))

    calls = _session_end_calls(runner)
    assert len(calls) == 1
    assert calls[0][1]["reason"] == reason
    assert not marker.exists()
    assert host.warnings == []


@pytest.mark.req(["REQ-HOSTINT-002"])
async def test_unload_or_non_loader_close_does_not_trigger(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = _harness_module(monkeypatch, tmp_path)
    plugin, host, runner = _plugin(module, tmp_path, "sess-reload")
    await plugin.on_session_start(SimpleNamespace(reason="startup"))
    marker = module._session_marker_path("sess-reload")
    assert marker.is_file()

    # A plugin reload reaches on_session_end through the loader's unload path,
    # which has no close frame.
    await _loader_function("unload")(plugin, SimpleNamespace(reason="exit"))
    assert _session_end_calls(runner) == []
    assert marker.is_file()

    # A close-named function outside Pax's loader is not a real close either.
    async def close() -> None:
        await plugin.on_session_end(SimpleNamespace(reason="exit"))

    await close()
    assert _session_end_calls(runner) == []
    assert marker.is_file()

    # A later real close still fires, exactly once -- the guard was not spent.
    await _loader_function("close")(plugin, SimpleNamespace(reason="exit"))
    assert len(_session_end_calls(runner)) == 1
    assert not marker.exists()
    assert host.warnings == []


@pytest.mark.req(["REQ-HOSTINT-002"])
async def test_session_end_hook_failure_keeps_marker_for_detector(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = _harness_module(monkeypatch, tmp_path)
    plugin, host, runner = _plugin(
        module, tmp_path, "sess-hook-fail", fail_on="agent-merge-on-end"
    )
    await plugin.on_session_start(SimpleNamespace(reason="startup"))
    await plugin.on_turn_start(SimpleNamespace(text="hi", automated=False))
    marker = module._session_marker_path("sess-hook-fail")
    assert marker.is_file()

    close = _loader_function("close")
    await close(plugin, SimpleNamespace(reason="exit"))

    assert any("session_end failed" in w for w in host.warnings)
    assert marker.is_file()
    # The handler does not retry on a second close.
    await close(plugin, SimpleNamespace(reason="exit"))
    assert _session_end_calls(runner) == []

    # The marker is still dead-process-detectable by a later session start.
    data = json.loads(marker.read_text(encoding="utf-8"))
    data["pid"] = 999_999
    marker.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(module, "_pid_alive", lambda pid: False)
    next_plugin, next_host, _ = _plugin(module, tmp_path, "sess-after-fail")
    await next_plugin.on_session_start(SimpleNamespace(reason="startup"))
    entries = _missed_entries(tmp_path, module)
    assert [entry["session_id"] for entry in entries] == ["sess-hook-fail"]
    assert any("missed session_end" in w for w in next_host.warnings)


@pytest.mark.req(["REQ-HOSTINT-002"])
async def test_transcript_write_failure_keeps_marker(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = _harness_module(monkeypatch, tmp_path)
    plugin, host, runner = _plugin(module, tmp_path, "sess-transcript-fail")
    await plugin.on_session_start(SimpleNamespace(reason="startup"))
    marker = module._session_marker_path("sess-transcript-fail")
    assert marker.is_file()
    monkeypatch.setattr(
        plugin,
        "write_transcript",
        lambda: (_ for _ in ()).throw(OSError("disk full")),
    )

    await _loader_function("close")(plugin, SimpleNamespace(reason="exit"))

    assert any("session_end failed" in w for w in host.warnings)
    assert _session_end_calls(runner) == []
    assert marker.is_file()


@pytest.mark.req(["REQ-HOSTINT-002"])
async def test_killed_session_is_recorded_by_missed_event_detector(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = _harness_module(monkeypatch, tmp_path)
    killed, _, killed_runner = _plugin(module, tmp_path, "sess-killed")
    await killed.on_session_start(SimpleNamespace(reason="startup"))
    await killed.on_turn_start(SimpleNamespace(text="hi", automated=False))
    marker = module._session_marker_path("sess-killed")
    data = json.loads(marker.read_text(encoding="utf-8"))
    data["pid"] = 999_999
    marker.write_text(json.dumps(data), encoding="utf-8")
    assert _session_end_calls(killed_runner) == []

    # The killed process is gone by the time the next Pax starts.
    monkeypatch.setattr(module, "_pid_alive", lambda pid: pid == os.getpid())
    next_plugin, next_host, next_runner = _plugin(module, tmp_path, "sess-next")
    await next_plugin.on_session_start(SimpleNamespace(reason="startup"))

    assert not marker.exists()
    assert module._session_marker_path("sess-next").is_file()
    entries = _missed_entries(tmp_path, module)
    assert len(entries) == 1
    entry = entries[0]
    assert entry["session_id"] == "sess-killed"
    assert entry["pid"] == 999_999
    assert entry["reason"] == "missing_session_end"
    assert entry["started_at"]
    assert entry["detected_at"]
    assert any(
        "missed session_end" in warning and "sess-killed" in warning
        for warning in next_host.warnings
    )
    assert _session_end_calls(next_runner) == []
    assert module.detect_missed_session_ends() == []
    assert len(_missed_entries(tmp_path, module)) == 1


@pytest.mark.req(["REQ-HOSTINT-002"])
def test_detector_keeps_live_and_own_session_markers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = _harness_module(monkeypatch, tmp_path)
    live = module._write_session_marker("sess-live", tmp_path)
    data = json.loads(live.read_text(encoding="utf-8"))
    data["pid"] = 123_456
    live.write_text(json.dumps(data), encoding="utf-8")
    own = module._write_session_marker("sess-own", tmp_path)
    own_data = json.loads(own.read_text(encoding="utf-8"))
    own_data["pid"] = os.getpid()
    own.write_text(json.dumps(own_data), encoding="utf-8")
    monkeypatch.setattr(module, "_pid_alive", lambda pid: pid == 123_456)

    assert module.detect_missed_session_ends() == []
    assert live.is_file()
    assert own.is_file()
    assert _missed_entries(tmp_path, module) == []


@pytest.mark.req(["REQ-HOSTINT-002"])
def test_detector_skips_malformed_markers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = _harness_module(monkeypatch, tmp_path)
    markers = module._session_markers_dir()
    markers.mkdir(parents=True, exist_ok=True)
    (markers / "corrupt.json").write_text("{not json", encoding="utf-8")
    (markers / "list.json").write_text("[]", encoding="utf-8")
    (markers / "boolpid.json").write_text(json.dumps({"pid": True}), encoding="utf-8")
    (markers / "nopid.json").write_text(
        json.dumps({"session_id": "x"}), encoding="utf-8"
    )

    assert module.detect_missed_session_ends() == []
    assert _missed_entries(tmp_path, module) == []


@pytest.mark.req(["REQ-HOSTINT-002"])
def test_detector_keeps_marker_when_record_write_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = _harness_module(monkeypatch, tmp_path)
    dead = module._write_session_marker("sess-dead", tmp_path)
    data = json.loads(dead.read_text(encoding="utf-8"))
    data["pid"] = 999_999
    dead.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(module, "_pid_alive", lambda pid: False)
    monkeypatch.setattr(module, "_record_missed_session_end", lambda entry: False)

    assert module.detect_missed_session_ends() == []
    assert dead.is_file()
    assert _missed_entries(tmp_path, module) == []


@pytest.mark.req(["REQ-HOSTINT-002"])
def test_pid_alive_branches(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    module = _harness_module(monkeypatch, tmp_path)

    assert module._pid_alive(0) is False
    assert module._pid_alive(-1) is False

    def raising(error: BaseException) -> Any:
        def fake_kill(pid: int, sig: int) -> None:
            raise error

        return fake_kill

    monkeypatch.setattr(
        module.os, "kill", raising(ProcessLookupError(errno.ESRCH, "gone"))
    )
    assert module._pid_alive(42) is False
    monkeypatch.setattr(module.os, "kill", raising(PermissionError()))
    assert module._pid_alive(42) is True
    monkeypatch.setattr(module.os, "kill", raising(OSError("other")))
    assert module._pid_alive(42) is False
    monkeypatch.setattr(module.os, "kill", lambda pid, sig: None)
    assert module._pid_alive(42) is True


@pytest.mark.req(["REQ-HOSTINT-002"])
def test_project_manifest_registers_merge_trigger_on_session_end() -> None:
    data = json.loads(_PROJECT_HOOKS_MANIFEST.read_text(encoding="utf-8"))
    session_end_commands = [
        entry["command"]
        for entry in data["hooks"]
        if entry.get("event") == "session_end"
    ]
    assert any(
        "mahavishnu.core.merge_hook" in command
        for command in session_end_commands
    )


class _QuestionLike(BaseModel):
    header: str
    options: list[dict[str, str]]


@pytest.mark.req(["REQ-HOSTINT-002"])
async def test_before_tool_hook_payload_serializes_validated_models(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = _harness_module(monkeypatch, tmp_path)
    runner = _Runner([("before-tool-hook", "before_tool")], module.HookResult)
    host = _Host(tmp_path, "sess-jsonable")
    plugin = module.HarnessHooks(host, None)
    plugin._runner = runner
    capability = module.HookContextCapability(plugin=plugin)
    question = _QuestionLike(header="pick", options=[{"label": "one"}])

    await capability.before_tool_execute(
        None,
        call=SimpleNamespace(tool_name="ask_user_question"),
        tool_def=None,
        args={"questions": [question]},
    )

    assert len(runner.calls) == 1
    _name, payload = runner.calls[0]
    assert payload["tool_name"] == "ask_user_question"
    assert payload["tool_input"] == {
        "questions": [{"header": "pick", "options": [{"label": "one"}]}]
    }


@pytest.mark.req(["REQ-HOSTINT-002"])
def test_installed_pax_close_matches_real_close_module() -> None:
    loader = pytest.importorskip("pydantic_ai_pax.plugins.loader")
    assert loader.SessionPlugins.close.__module__ == ("pydantic_ai_pax.plugins.loader")
    assert loader.SessionPlugins.close.__code__.co_name == "close"


@pytest.mark.req(["REQ-HOSTINT-002"])
async def test_zero_turn_session_marker_is_discarded_not_missed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = _harness_module(monkeypatch, tmp_path)
    plugin, _host, _runner = _plugin(module, tmp_path, "sess-zero-turn")
    await plugin.on_session_start(SimpleNamespace(reason="startup"))
    marker = module._session_marker_path("sess-zero-turn")
    data = json.loads(marker.read_text(encoding="utf-8"))
    assert data["turn_started"] is False

    # Simulate a process that exits before starting a turn.
    data["pid"] = 999_999
    marker.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(module, "_pid_alive", lambda pid: pid == os.getpid())
    next_plugin, next_host, _next_runner = _plugin(module, tmp_path, "sess-next")
    await next_plugin.on_session_start(SimpleNamespace(reason="startup"))

    assert not marker.exists()
    assert _missed_entries(tmp_path, module) == []
    assert not any("missed session_end" in w for w in next_host.warnings)


class _GateRunner(_Runner):
    """Runner whose session_start hook blocks until the test releases `gate`."""

    def __init__(
        self,
        events: list[tuple[str, str]],
        result_type: Any,
        *,
        gate: asyncio.Event,
        started: asyncio.Event,
        outputs: dict[str, str] | None = None,
    ) -> None:
        super().__init__(events, result_type)
        self._gate = gate
        self._started = started
        self._outputs = outputs or {}

    async def run(
        self, entry: dict[str, Any], payload: dict[str, Any], cwd: str
    ) -> Any:
        del cwd
        json.dumps(payload)
        self.calls.append((entry["_name"], payload))
        event = entry["event"]
        if event == "session_start":
            self._started.set()
            await self._gate.wait()
        return self._result_type(0, self._outputs.get(event, ""), "")


def _context_stdout(event: str, text: str) -> str:
    return json.dumps(
        {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}
    )


@pytest.mark.req(["REQ-HOSTINT-002"])
async def test_session_start_returns_before_hooks_finish(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = _harness_module(monkeypatch, tmp_path)
    gate = asyncio.Event()
    started = asyncio.Event()
    runner = _GateRunner(
        [("jot-session-start", "session_start")],
        module.HookResult,
        gate=gate,
        started=started,
        outputs={"session_start": _context_stdout("SessionStart", "kit context")},
    )
    host = _Host(tmp_path, "sess-bg")
    plugin = module.HarnessHooks(host, None)
    plugin._runner = runner

    await asyncio.wait_for(
        plugin.on_session_start(SimpleNamespace(reason="startup")), timeout=1.0
    )
    # Setup is synchronous even while the hook subprocess is blocked.
    assert module._session_marker_path("sess-bg").is_file()
    await asyncio.wait_for(started.wait(), timeout=1.0)
    assert plugin.take_pending() == []

    gate.set()
    await asyncio.wait_for(plugin.wait_session_start(), timeout=1.0)
    assert plugin.take_pending() == ["kit context"]
    assert host.warnings == []


@pytest.mark.req(["REQ-HOSTINT-002"])
async def test_for_run_waits_for_session_start_context(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = _harness_module(monkeypatch, tmp_path)
    gate = asyncio.Event()
    started = asyncio.Event()
    runner = _GateRunner(
        [("jot-session-start", "session_start")],
        module.HookResult,
        gate=gate,
        started=started,
        outputs={"session_start": _context_stdout("SessionStart", "kit context")},
    )
    host = _Host(tmp_path, "sess-for-run")
    plugin = module.HarnessHooks(host, None)
    plugin._runner = runner
    await plugin.on_session_start(SimpleNamespace(reason="startup"))
    await asyncio.wait_for(started.wait(), timeout=1.0)

    capability = module.HookContextCapability(plugin=plugin)
    run_task = asyncio.create_task(capability.for_run(None))
    await asyncio.sleep(0)
    assert not run_task.done()

    gate.set()
    copy = await asyncio.wait_for(run_task, timeout=1.0)
    assert copy._lines == ("kit context",)
    assert plugin.take_pending() == []


@pytest.mark.req(["REQ-HOSTINT-002"])
async def test_turn_start_waits_and_orders_session_start_before_prompt_context(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = _harness_module(monkeypatch, tmp_path)
    gate = asyncio.Event()
    started = asyncio.Event()
    runner = _GateRunner(
        [
            ("jot-session-start", "session_start"),
            ("prompt-hook", "user_prompt_submit"),
        ],
        module.HookResult,
        gate=gate,
        started=started,
        outputs={
            "session_start": _context_stdout("SessionStart", "kit context"),
            "user_prompt_submit": _context_stdout("UserPromptSubmit", "prompt context"),
        },
    )
    host = _Host(tmp_path, "sess-order")
    plugin = module.HarnessHooks(host, None)
    plugin._runner = runner
    await plugin.on_session_start(SimpleNamespace(reason="startup"))
    await asyncio.wait_for(started.wait(), timeout=1.0)

    turn_task = asyncio.create_task(
        plugin.on_turn_start(SimpleNamespace(text="hello", automated=False))
    )
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert not turn_task.done()
    assert [name for name, _ in runner.calls] == ["jot-session-start"]

    gate.set()
    await asyncio.wait_for(turn_task, timeout=1.0)
    assert [name for name, _ in runner.calls] == ["jot-session-start", "prompt-hook"]
    assert plugin.take_pending() == ["kit context", "prompt context"]
    assert host.warnings == []


@pytest.mark.req(["REQ-HOSTINT-002"])
async def test_session_start_failure_warns_without_breaking_startup(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = _harness_module(monkeypatch, tmp_path)
    runner = _Runner([("failing-start", "session_start")], module.HookResult)
    host = _Host(tmp_path, "sess-start-fail")
    plugin = module.HarnessHooks(host, None)
    plugin._runner = runner
    plugin._runner._fail_on = "failing-start"

    await plugin.on_session_start(SimpleNamespace(reason="startup"))
    await asyncio.wait_for(plugin.wait_session_start(), timeout=1.0)

    assert any("session_start failed" in warning for warning in host.warnings)
    assert module._session_marker_path("sess-start-fail").is_file()


@pytest.mark.req(["REQ-HOSTINT-002"])
async def test_turn_start_marks_session_real(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = _harness_module(monkeypatch, tmp_path)
    plugin, _host, _runner = _plugin(module, tmp_path, "sess-turn-start")
    await plugin.on_session_start(SimpleNamespace(reason="startup"))
    marker = module._session_marker_path("sess-turn-start")
    assert json.loads(marker.read_text(encoding="utf-8"))["turn_started"] is False

    await plugin.on_turn_start(SimpleNamespace(text="hello", automated=False))
    data = json.loads(marker.read_text(encoding="utf-8"))
    assert data["turn_started"] is True
    assert data["pid"] == os.getpid()
