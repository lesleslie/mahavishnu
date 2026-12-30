---
status: draft
role: implementation
kind: plan
date: 2026-12-30
last_reviewed: 2026-12-30
superseded_by:
blocks_on: []
topic: pax-adoption
authorization: operator_required
title: "Pax shell log link and in-Pax log viewer (pager, follow, action menu)"
related:
  - docs/specs/2026-12-30-pax-log-viewer-design.md
  - docs/decisions/wire-up-contract.md
requirements:
  - id: REQ-LOGV-001
    title: "Shell result row shows a shortened log token on one line with an OSC 8 file link, records {path,row_text,running} in ToolOutput._penny_log_targets, and keeps the launcher's exit-0 success colour"
  - id: REQ-LOGV-002
    title: "Clicking the log token routes through PromptSurface to the configured log_action (pager|follow|menu|system), opening in Pax via run_worker with system-open fallback; /log opens the viewer by keyboard"
  - id: REQ-LOGV-003
    title: "Termflow pager overlay shows line-numbered log lines with error/warning highlighting, n/N error jump, / search, r raw/pretty toggle, e editor, y copy path; display-only fidelity"
  - id: REQ-LOGV-004
    title: "Follow mode tails a growing log for running/background commands, autoscrolling at the bottom and pausing when scrolled up"
  - id: REQ-LOGV-005
    title: "Action menu (view, follow, edit, copy path, reveal, system), plugin settings menu and PENNY_LOG_ACTION override, unit tests, and live sync of both plugin files"
---

# Pax shell log link and in-Pax log viewer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Shorten the shell result row's `log <path>` into a one-line clickable link and open the log inside Pax in a Termflow pager or follow view (with an action menu and system-app fallback), driven by a configurable plugin setting and a new drop-in plugin.

**Architecture:** `run_summary.py` already owns the `ToolOutput._row`/`_shell_line` patch; it shortens the log token, links it (OSC 8), and records `{path, row_text, running}` in a capped registry on `ToolOutput._penny_log_targets`. A new `log_viewer.py` drop-in plugin reads that registry, patches `PromptSurface._url_at`/`__init__` to route `pax-log://` clicks to the chosen action, renders logs with Termflow `Pager`/`FollowPager`/`MenuBuilder` through `run_worker`, exposes `/log`, and offers its settings via `settings_menu()`.

**Tech Stack:** Python plugin files (`.pax/home-assets/pax/plugins/`), Rich `Text`/`Style`, Termflow `Pager`/`MenuBuilder`, Pax `Plugin`/`SettingsMenu`/`run_worker`, pytest with stubbed `pydantic_ai_pax`/`termflow` modules.

**Spec:** `docs/specs/2026-12-30-pax-log-viewer-design.md`

## Global Constraints

- No upstream Pax change; only `.pax/home-assets/pax/plugins/run_summary.py` (modify), new `.pax/home-assets/pax/plugins/log_viewer.py`, tests, and the two-copy sync to `~/.config/pydantic-ai-pax/plugins/`.
- Private targets are pinned to the installed Pax version: `ToolOutput._row`, `ToolOutput._shell_line`, `PromptSurface._url_at`, `PromptSurface.__init__`, `PromptSurface.open_url`, `ToolOutput._penny_log_targets`.
- Registry capped at 256 entries; ambiguous display token resolves to no target (`None`).
- Untrusted log text is escaped (controls inert) before any styling; never re-emit raw SGR unless the user asked for it.
- Display-only copy fidelity (operator decision): the log file is never rewritten; gutter/truncation are display only; `e` opens `$EDITOR`/`$VISUAL` for exact bytes.
- Preserve the launcher's `exit 0` success colour in `run_summary.draw_row` (`penny-pax-launch.py`'s `draw_result_row` greened `exit 0`).
- Compact transcript mode is out of scope; do not change `compact_transcript` paths.
- Plugin settings: `LogViewerSettings` is strict (`ConfigDict(extra="forbid", frozen=True, strict=True)`), `log_action` ∈ `pager|follow|menu|system` default `pager`, `follow_running: bool = True`; `PENNY_LOG_ACTION` env overrides `log_action` when valid.
- Tests never need a real terminal: stub `pydantic_ai_pax`/`termflow` modules and inject scripted key sources/runners, following `tests/unit/scripts_tests/test_pax_run_summary_plugin.py`.

## Review Focus

- **Narrow widths (< 40 cols):** the row must truncate, never wrap, and keep `· log <token>` visible; a 10-col terminal must not raise.
- **Paths with spaces/non-ASCII:** token parsing and OSC 8 link targets must round-trip (`quote`/`unquote`), and menu/pager commands must handle spaces.
- **Missing/unreadable/deleted log file:** click or `/log` falls back to the system opener (or a notice) without crashing the prompt; menu rows are disabled with a reason.
- **Huge logs:** reading/formatting is bounded (display cap ~2 MB / 20k lines) with a footer note when cut; no blocking of the prompt loop beyond the worker's own thread.
- **Plugin reload / concurrent sync:** `install()` patches are idempotent, saved originals are reused, registry survives or resets cleanly, and both plugin copies carry `install_tool_output` before sync.

## File Structure

- Modify `.pax/home-assets/pax/plugins/run_summary.py` — log token shortening + OSC 8 link, `_result_role` (exit-0 green), `ToolOutput._penny_log_targets` registry, `_log_token`/`_record_log_target`.
- Create `.pax/home-assets/pax/plugins/log_viewer.py` — settings model + env override, target lookup `log_target_at`, `log_lines` formatting, `PagerState`, pager builder/flow, `FollowPager`/`file_is_growing`/`wants_follow`, `build_log_menu`/`run_log_action`, `open_system`, `dispatch_log`, `install_prompt_patches`, `LogViewer(Plugin)` with `/log` and `settings_menu()`.
- Modify `tests/unit/scripts_tests/test_pax_run_summary_plugin.py` — tool_output/prompt_surface stubs in `_install_stubs`, new log-row tests with `@pytest.mark.req(["REQ-LOGV-001"])`.
- Create `tests/unit/scripts_tests/test_pax_log_viewer.py` — stubbed pax/termflow harness, pure-helper, pager, follow, click-routing, menu, plugin tests with `@pytest.mark.req([...])`.

______________________________________________________________________

## Phase 1: Row log link and registry

### Task 1: Shorten the log token, link it, and record its metadata

**Files:**

- Modify: `.pax/home-assets/pax/plugins/run_summary.py` (near `_body_indent`/`install_tool_output`'s `draw_row`)
- Test: `tests/unit/scripts_tests/test_pax_run_summary_plugin.py`

**Interfaces:**

- Consumes: existing `install_tool_output()` `draw_row(console, *, text, role, label, log, hint, indent)` and `ToolOutput`.

- Produces:

  - `LOG_TARGETS_ATTR = "_penny_log_targets"` (module constant in both plugins; value `"_penny_log_targets"`)
  - `def _result_role(role: str, text: str) -> str` — returns `theme.SUCCESS` when `role == theme.MUTED and text.startswith("exit 0")`, else `role`.
  - `def _log_token(path: str, *, available: int) -> str` — candidates in order: `f"…/{basename(dirname(path))[:8]}…/output.log"`, `"…/output.log"`, `"output.log"`; returns the first whose `len` ≤ `available`, else `"output.log"`.
  - `def _record_log_target(token: str, path: str, *, row_text: str, running: bool) -> None` — stores `{"path": path, "row_text": row_text, "running": running}` in `getattr(ToolOutput, LOG_TARGETS_ATTR)` keyed by `token`; if the token already maps to a different path, stores `None` (ambiguous); caps at 256 by popping the oldest.
  - `ToolOutput._penny_log_targets: dict[str, dict | None]`.

- [ ] **Step 1: Add tool_output/prompt_surface stubs to the test harness**

In `_install_stubs`, add a fake `pydantic_ai_pax.ui.rendering.tool_output` module exposing `ToolOutput` (a plain class with `_row`/`_shell_line` placeholders), `PromptSurface` (a class), `EXPAND_HINT = "ctrl+o to expand"`, `color_system`, `render_to_ansi`, `shell_text`, `terminal_text = lambda text, keep="": text`; attach it to `rendering` and `sys.modules["pydantic_ai_pax.ui.rendering.tool_output"]`. Add `pydantic_ai_pax.ui.prompt` and `.prompt_surface` with `PromptSurface`, attached to `ui`.

- [ ] **Step 2: Write the failing tests**

```python
@pytest.mark.req(["REQ-LOGV-001"])
def test_log_token_shortens_to_fit():
    module = _load_plugin(monkeypatch)
    path = "/tmp/x/.pydantic-ai-harness/shell/f9566bfd000000000000000000000000/output.log"
    assert module._log_token(path, available=80) == "…/f9566bfd…/output.log"
    assert module._log_token(path, available=15) == "…/output.log"
    assert module._log_token(path, available=5) == "output.log"


@pytest.mark.req(["REQ-LOGV-001"])
def test_log_row_renders_one_line_and_registers_target(monkeypatch):
    module = _load_plugin(monkeypatch)
    module.install_tool_output()
    from pydantic_ai_pax.ui.rendering.tool_output import ToolOutput
    out = Console(file=StringIO(), width=90, force_terminal=True)
    row = ToolOutput.__new__(ToolOutput)
    row.console = out
    row._labels, row._blank_owed, row._owed = {}, True, "call-1"
    path = "/tmp/x/.pydantic-ai-harness/shell/f9566bfd000000000000000000000000/output.log"
    row._row("call-1", "exit 0 · 51 lines, 20 shown", role=_FakeTheme.MUTED, log=path)
    rendered = out.file.getvalue()
    assert len(rendered.splitlines()) == 1
    assert "· log …/f9566bfd…/output.log" in rendered
    assert "file://" + path in rendered  # OSC 8 link target
    assert ToolOutput._penny_log_targets["…/f9566bfd…/output.log"] == {
        "path": path,
        "row_text": "exit 0 · 51 lines, 20 shown",
        "running": False,
    }


@pytest.mark.req(["REQ-LOGV-001"])
def test_log_row_narrow_width_never_wraps(monkeypatch):
    module = _load_plugin(monkeypatch)
    module.install_tool_output()
    from pydantic_ai_pax.ui.rendering.tool_output import ToolOutput
    out = Console(file=StringIO(), width=24, force_terminal=False)
    row = ToolOutput.__new__(ToolOutput)
    row.console, row._labels, row._blank_owed, row._owed = out, {}, True, "c"
    row._row("c", "exit 0 · 51 lines", role=_FakeTheme.MUTED, log="/tmp/s/abcdef0123/output.log")
    assert len(out.file.getvalue().splitlines()) == 1


@pytest.mark.req(["REQ-LOGV-001"])
def test_result_role_greens_exit_zero(monkeypatch):
    module = _load_plugin(monkeypatch)
    assert module._result_role(_FakeTheme.MUTED, "exit 0 · 3 lines") == _FakeTheme.SUCCESS
    assert module._result_role(_FakeTheme.ERROR, "exit 1 · 3 lines") == _FakeTheme.ERROR
    assert module._result_role(_FakeTheme.MUTED, "exit 1 · 3 lines") == _FakeTheme.MUTED


@pytest.mark.req(["REQ-LOGV-001"])
def test_record_log_target_marks_ambiguous_token(monkeypatch):
    module = _load_plugin(monkeypatch)
    from pydantic_ai_pax.ui.rendering.tool_output import ToolOutput
    module._record_log_target("…/output.log", "/a/output.log", row_text="exit 0", running=False)
    assert ToolOutput._penny_log_targets["…/output.log"]["path"] == "/a/output.log"
    module._record_log_target("…/output.log", "/b/output.log", row_text="exit 0", running=False)
    assert ToolOutput._penny_log_targets["…/output.log"] is None
```

- [ ] **Step 3: Run tests and verify they fail**

Run: `cd /Users/les/Projects/mahavishnu && .venv/bin/python -m pytest tests/unit/scripts_tests/test_pax_run_summary_plugin.py -q --no-cov -k "log_token or log_row or result_role or record_log_target"`
Expected: FAIL with `AttributeError: module ... has no attribute '_log_token'` (or similar).

- [ ] **Step 4: Implement in `run_summary.py`**

Add `from rich.style import Style` inside `install_tool_output` (or at module top) if not present; add `LOG_TARGETS_ATTR = "_penny_log_targets"`, `_result_role`, `_log_token`, `_record_log_target` (import `ToolOutput` lazily inside `_record_log_target`, matching `install_tool_output`). In `draw_row`:

```python
role = _result_role(role, text)
...
if log is None:
    console.print(row, overflow="ellipsis", no_wrap=True)
else:
    available = console.width - row.cell_len - len(" · log ")
    token = _log_token(log, available=available)
    _record_log_target(
        token, log, row_text=text, running="running in background" in text
    )
    suffix = f" · log {token}"
    if row.cell_len + len(suffix) > console.width:
        row.truncate(max(0, console.width - len(suffix)), overflow="ellipsis")
    row.append(suffix, style=Style(color=theme.color(theme.MUTED), link=f"file://{log}"))
    console.print(row, overflow="ellipsis", no_wrap=True)
```

Add `# Implements: REQ-LOGV-001` near `LOG_TARGETS_ATTR`.

- [ ] **Step 5: Run tests and verify they pass**

Run: `cd /Users/les/Projects/mahavishnu && .venv/bin/python -m pytest tests/unit/scripts_tests/test_pax_run_summary_plugin.py -q --no-cov`
Expected: all pass (27 existing + new).

- [ ] **Step 6: Commit**

```bash
git add .pax/home-assets/pax/plugins/run_summary.py tests/unit/scripts_tests/test_pax_run_summary_plugin.py
git commit -m "feat(pax): shorten shell log link, register target, keep exit-0 colour"
```

______________________________________________________________________

## Phase 2: Log viewer core, pager, and follow mode

### Task 2: `log_viewer.py` settings, target lookup, and line formatting

**Files:**

- Create: `.pax/home-assets/pax/plugins/log_viewer.py`
- Test: `tests/unit/scripts_tests/test_pax_log_viewer.py`

**Interfaces:**

- Produces:

  - `LOG_TARGETS_ATTR = "_penny_log_targets"`, `LOG_ACTIONS = ("pager", "follow", "menu", "system")`, `ENV_OVERRIDE = "PENNY_LOG_ACTION"`, `DISPLAY_LINE_CAP = 20_000`, `DISPLAY_BYTE_CAP = 2_000_000`.
  - `class LogViewerSettings(BaseModel)`: `log_action: Literal["pager","follow","menu","system"] = "pager"`, `follow_running: bool = True`.
  - `def current_log_action(settings: LogViewerSettings, environ: Mapping[str, str] | None = None) -> str`
  - `def log_target_at(row_text: str, column: int, targets: Mapping[str, dict | None]) -> dict | None` — marker `" · log "`; token = remainder `.rstrip()`; requires `column` within the token's span; returns `targets.get(token)` if it is a `dict`, else `None`.
  - `def safe_log_text(text: str) -> str` — lazily imports `terminal_text` from `pydantic_ai_pax.ui.rendering.tool_output` and returns `terminal_text(text)`.
  - `def is_structured(text: str) -> bool` — whole text parses as JSON (`json.loads`) or Python literal (`ast.literal_eval`).
  - `def classify_line(line: str) -> Literal["error", "warning", "plain"]` — error on `Traceback (most recent call last)`, `^\w*(Error|Exception)\b`, `^E\s`, `FAILED`, `\berror:`; warning on `\bwarn(ing)?\b`/`WARNING`; else `plain`.
  - `def log_lines(text: str, *, formatted: bool = True) -> list[str]` — pretty-print when `formatted and is_structured(text)` (JSON `indent=2`, Python `pprint.pformat(width=88, sort_dicts=False)`); escape via `safe_log_text`; prepend right-aligned muted gutter `f"{n:>{w}} │ "`; paint error lines with `theme.ERROR`, warnings with `theme.WARNING`, using `theme.paint(text, role=...)` when available.
  - `def error_line_indexes(raw_lines: Sequence[str]) -> list[int]` and `def next_error_line(indexes: Sequence[int], *, top: int, reverse: bool = False) -> int | None`.

- [ ] **Step 1: Write the failing tests** (new file; stub `pydantic_ai_pax.plugins` with `Plugin`, `SettingsMenu` (recording `source`/`actions`), `ModelFieldSource` (recording `host`/`model`/`title`/`rows`, with `rows` stored as a tuple attribute), `FieldRow` (recording `key`/`label`/`description`/`default`/`choices`), `NoSettings`, `Command`; `pydantic_ai_pax.commands.Command`; `pydantic_ai_pax.ui.rendering.theme` with `MUTED/ERROR/WARNING/SUCCESS/ACCENT` constants, `color`, and a recording `paint(text, role=...)`; `pydantic_ai_pax.ui.rendering.tool_output.ToolOutput` + `terminal_text = lambda t, keep="": t`; `pydantic_ai_pax.ui.prompt.prompt_surface.PromptSurface` with `__init__(self, *a, open_url=None, **kw)` setting `self.open_url = open_url or (lambda url: None)` and `_url_at(self, cell) -> None`; `pydantic_ai_pax.ui.menus.menu_worker.run_worker`/`menu_key`; and a stub `termflow.tui`/`termflow.tui.pager`/`termflow.tui.menu` whose `Pager` mirrors `_lines`, `_replace_lines`, `scroll`, `top`, `_max_top`, `_content_width`, `_wait_key`, with `PagerResult(key=..., cancelled=...)`, `MenuItem(label, value, description, disabled)`, `MenuResult(item, cancelled)`, `MenuBuilder`, and `TextInputBuilder` as simple recorders)

```python
@pytest.mark.req(["REQ-LOGV-002"])
def test_current_log_action_env_override(monkeypatch):
    module = _load_plugin(monkeypatch)
    settings = module.LogViewerSettings()
    assert settings.log_action == "pager"
    assert module.current_log_action(settings, {"PENNY_LOG_ACTION": "menu"}) == "menu"
    assert module.current_log_action(settings, {"PENNY_LOG_ACTION": "bogus"}) == "pager"
    assert module.current_log_action(settings, {}) == "pager"


@pytest.mark.req(["REQ-LOGV-002"])
def test_log_target_at_reads_only_the_token_span(monkeypatch):
    module = _load_plugin(monkeypatch)
    targets = {"…/f9566bfd…/output.log": {"path": "/tmp/o.log", "row_text": "exit 0", "running": False}}
    row = "  ⎿ exit 0 · 51 lines, 20 shown · log …/f9566bfd…/output.log"
    col = row.index("output.log")
    assert module.log_target_at(row, col, targets)["path"] == "/tmp/o.log"
    assert module.log_target_at(row, 5, targets) is None
    assert module.log_target_at(row, col, {"…/f9566bfd…/output.log": None}) is None


@pytest.mark.req(["REQ-LOGV-003"])
def test_log_lines_formats_json_and_raw(monkeypatch):
    module = _load_plugin(monkeypatch)
    text = '{"b": 2, "a": [1, 2]}'
    pretty = module.log_lines(text, formatted=True)
    assert any('"a": [' in line for line in pretty)
    assert len(pretty) > 1
    raw = module.log_lines(text, formatted=False)
    assert len(raw) == 1 and "1 │ " in raw[0]


@pytest.mark.req(["REQ-LOGV-003"])
def test_classify_and_error_jump(monkeypatch):
    module = _load_plugin(monkeypatch)
    lines = ["ok", "Traceback (most recent call last):", "ValueError: bad", "warning: slow"]
    assert module.classify_line(lines[1]) == "error"
    assert module.classify_line(lines[2]) == "error"
    assert module.classify_line(lines[3]) == "warning"
    indexes = module.error_line_indexes(lines)
    assert indexes == [1, 2]
    assert module.next_error_line(indexes, top=0) == 1
    assert module.next_error_line(indexes, top=1) == 2
    assert module.next_error_line(indexes, top=2, reverse=True) == 1


@pytest.mark.req(["REQ-LOGV-003"])
def test_log_lines_paints_error_and_warning_roles(monkeypatch):
    module = _load_plugin(monkeypatch)
    _FakeTheme.painted.clear()
    styled = module.log_lines("ok\nValueError: bad\nwarning: slow\n", formatted=False)
    assert len(styled) == 3
    roles = [role for role, _ in _FakeTheme.painted]
    assert _FakeTheme.ERROR in roles and _FakeTheme.WARNING in roles
```

- [ ] **Step 2: Run tests and verify they fail**

Run: `cd /Users/les/Projects/mahavishnu && .venv/bin/python -m pytest tests/unit/scripts_tests/test_pax_log_viewer.py -q --no-cov`
Expected: FAIL (file missing / attributes absent).

- [ ] **Step 3: Implement the module header, settings, pure helpers, and `log_lines`**

Module docstring explains the plugin's role and the display-only decision; `# Implements: REQ-LOGV-002` on settings helpers and `# Implements: REQ-LOGV-003` on formatting. Use `Path.read_text` helper `def read_log(path: str) -> str` that reads at most `DISPLAY_*` caps and appends a `… output cut for display` marker line when truncated (used later by pager).

- [ ] **Step 4: Run tests and verify they pass**

Run: `cd /Users/les/Projects/mahavishnu && .venv/bin/python -m pytest tests/unit/scripts_tests/test_pax_log_viewer.py -q --no-cov`
Expected: pass.

- [ ] **Step 5: Commit**

```bash
git add .pax/home-assets/pax/plugins/log_viewer.py tests/unit/scripts_tests/test_pax_log_viewer.py
git commit -m "feat(pax): add log_viewer settings, target lookup, log formatting"
```

### Task 3: Pager overlay and viewer flow

**Files:**

- Modify: `.pax/home-assets/pax/plugins/log_viewer.py`
- Test: `tests/unit/scripts_tests/test_pax_log_viewer.py`

**Interfaces:**

- Produces:

  - `@dataclass class PagerState: formatted: bool = True; search: str | None = None`
  - `def viewer_title(path: str, entry: dict | None) -> str` — `shell log · <row_text> · …/<id8>…/output.log` (omits row_text when entry is `None`).
  - `def open_editor(path: str, *, platform: str = sys.platform, env: Mapping[str, str] = os.environ, run=subprocess.run) -> bool` — `$VISUAL`/`$EDITOR` split with `shlex.split`, fallback `open_system`.
  - `def build_pager(path: str, entry: dict | None, state: PagerState, *, follow: bool = False, key_source=None, size=None) -> Pager` — builds lines via `read_log`/`log_lines`; `on_key('e')→PagerResult(key='edit')`, `on_key('r')→PagerResult(key='format')`, `on_key('/')→PagerResult(key='search')`, `on_key('y')` copies `path` via `copy_text`, `on_key('n'/'N')` scrolls to next/prev error line; default `key_source` is `menu_key` from `pydantic_ai_pax.ui.menus.menu_worker`; footer hint `j/k scroll · / search · n/N error · r raw/pretty · e edit · y copy path · q close`. `follow=True` returns `FollowPager`.
  - `async def run_log_viewer(path: str, entry: dict | None, *, runner=None, read=read_log, editor=open_editor, state: PagerState | None = None, copy=None) -> None` — loops `await runner(lambda: pager.run())`; `format` toggles `state.formatted`; `search` asks via `await runner(lambda: text_input().run())` and reopens at first matching line; `edit` calls `editor(path)` and returns; `q`/Esc/Enter return.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.req(["REQ-LOGV-003"])
async def test_run_log_viewer_toggles_format_and_edits(monkeypatch, tmp_path):
    module = _load_plugin(monkeypatch)
    log = tmp_path / "output.log"
    log.write_text('{"a": 1}')
    results = iter([FakePagerResult(key="format"), FakePagerResult(key="edit")])
    seen_states = []

    async def runner(op):
        seen_states.append(op)
        return next(results)

    edited = []
    await module.run_log_viewer(
        str(log), None, runner=runner,
        editor=lambda p: edited.append(p) or True,
    )
    assert len(seen_states) == 2
    assert edited == [str(log)]


@pytest.mark.req(["REQ-LOGV-003"])
async def test_run_log_viewer_search_reopens_at_match(monkeypatch, tmp_path):
    ...
    # scripted: PagerResult(key="search"), TextInputResult(value="needle"), PagerResult(key="q")
    # assert second pager received scroll to the matching line (fake Pager records scroll(target))
```

- [ ] **Step 2: Run tests and verify they fail**

Run: `.venv/bin/python -m pytest tests/unit/scripts_tests/test_pax_log_viewer.py -q --no-cov -k "viewer"`
Expected: FAIL (`run_log_viewer` missing).

- [ ] **Step 3: Implement `PagerState`, `viewer_title`, `open_editor`, `build_pager`, `run_log_viewer`**

Follow `dialogs.build_pager` conventions (`PagerBuilder(title)`, `style`, `reflow` or `lines`, `footer_hint`, `key_source`); use `run_worker` from `pydantic_ai_pax.ui.menus.menu_worker` as the default runner. `# Implements: REQ-LOGV-003` on `run_log_viewer`.

- [ ] **Step 4: Run tests and verify they pass**

Run: `.venv/bin/python -m pytest tests/unit/scripts_tests/test_pax_log_viewer.py -q --no-cov`
Expected: pass.

- [ ] **Step 5: Commit**

```bash
git add .pax/home-assets/pax/plugins/log_viewer.py tests/unit/scripts_tests/test_pax_log_viewer.py
git commit -m "feat(pax): add Termflow log pager overlay and viewer flow"
```

### Task 4: Follow mode for growing logs

**Files:**

- Modify: `.pax/home-assets/pax/plugins/log_viewer.py`
- Test: `tests/unit/scripts_tests/test_pax_log_viewer.py`

**Interfaces:**

- Produces:

  - `def file_is_growing(path: str, *, interval: float = 0.1, stat=os.stat, sleep=time.sleep) -> bool` — returns True when `(st_size, st_mtime_ns)` changes between samples; False on OSError.
  - `def wants_follow(entry: dict | None, path: str, *, settings: LogViewerSettings, growing=None) -> bool` — `bool(entry and entry.get("running"))` or `(settings.follow_running and growing(path))`.
  - `def build_follow_pager(path: str, entry: dict | None, state: PagerState, *, poll_interval: float = 0.25, key_source=None, size=None) -> FollowPager`
  - `class FollowPager(Pager)` — constructed with `path`, `state`, `read=read_log`, `stat=os.stat`, `poll_interval=0.25`; overrides `_wait_key` to refresh while idle (re-reads when `(size, mtime_ns)` changes, replaces lines, autoscrolls to bottom while `top >= max_top`); tracks `following: bool`; footer reflects `following`/`paused`; `G`/`f` resumes follow; exposes `refresh_if_changed() -> bool`. `build_pager(..., follow=True)` returns a `FollowPager`.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.req(["REQ-LOGV-004"])
def test_file_is_growing_compares_two_samples(monkeypatch):
    module = _load_plugin(monkeypatch)
    samples = iter([FakeStat(10, 1), FakeStat(20, 2)])
    assert module.file_is_growing("/x", stat=lambda p: next(samples), sleep=lambda s: None)
    samples2 = iter([FakeStat(10, 1), FakeStat(10, 1)])
    assert not module.file_is_growing("/x", stat=lambda p: next(samples2), sleep=lambda s: None)
    assert not module.file_is_growing("/missing", stat=lambda p: (_ for _ in ()).throw(OSError()))


@pytest.mark.req(["REQ-LOGV-004"])
def test_wants_follow_running_or_growing(monkeypatch):
    module = _load_plugin(monkeypatch)
    settings = module.LogViewerSettings()
    assert module.wants_follow({"running": True}, "/x", settings=settings, growing=lambda p: False)
    assert module.wants_follow({"running": False}, "/x", settings=settings, growing=lambda p: True)
    off = module.LogViewerSettings(follow_running=False)
    assert not module.wants_follow({"running": False}, "/x", settings=off, growing=lambda p: True)


@pytest.mark.req(["REQ-LOGV-004"])
def test_follow_pager_refreshes_and_autoscrolls(monkeypatch, tmp_path):
    module = _load_plugin(monkeypatch)
    log = tmp_path / "output.log"
    log.write_text("one\ntwo\n")
    pager = module.build_follow_pager(str(log), None, module.PagerState(), poll_interval=0.0)
    assert pager.following
    log.write_text("one\ntwo\nthree\n")
    pager.refresh_if_changed()
    assert "three" in "\n".join(pager._lines)
    pager.scroll(-2)  # user scrolled up
    pager.refresh_if_changed()
    assert not pager.following
```

- [ ] **Step 2: Run tests and verify they fail**

Run: `.venv/bin/python -m pytest tests/unit/scripts_tests/test_pax_log_viewer.py -q --no-cov -k "growing or follow or wants_follow"`
Expected: FAIL.

- [ ] **Step 3: Implement `file_is_growing`, `wants_follow`, `FollowPager`, `build_follow_pager`**

`# Implements: REQ-LOGV-004` on `FollowPager`. Polling uses the pager's key-source timeout; no busy loop (`time.sleep(poll_interval)` only when no key).

- [ ] **Step 4: Run tests and verify they pass**

Run: `.venv/bin/python -m pytest tests/unit/scripts_tests/test_pax_log_viewer.py -q --no-cov`
Expected: pass.

- [ ] **Step 5: Commit**

```bash
git add .pax/home-assets/pax/plugins/log_viewer.py tests/unit/scripts_tests/test_pax_log_viewer.py
git commit -m "feat(pax): follow growing shell logs in the log pager"
```

______________________________________________________________________

## Phase 3: Click routing, action menu, plugin wiring

### Task 5: Route `log` clicks through `PromptSurface` to the configured action

**Files:**

- Modify: `.pax/home-assets/pax/plugins/log_viewer.py`
- Test: `tests/unit/scripts_tests/test_pax_log_viewer.py`

**Interfaces:**

- Produces:

  - `def open_system(path: str, *, platform: str = sys.platform, run=subprocess.run) -> bool` — `open <path>` on darwin, `xdg-open <path>` elsewhere; True when returncode 0; catches OSError → False.
  - `def log_target_from_url(url: str) -> str | None` — parses `pax-log://<quoted path>` via `urllib.parse`.
  - `def install_prompt_patches(dispatch) -> None` — idempotent (saved originals on class attributes `_pax_log_viewer_original_url_at` / `_pax_log_viewer_original_init`); wraps `PromptSurface._url_at` to check the original first, then `log_target_at(self._frame.row_text(cell[0]), cell[1], log_targets())` and return `pax-log://` quoted path when resolved; wraps `PromptSurface.__init__` to wrap `self.open_url` so `pax-log://` calls `dispatch(path)` and other URLs call the original.
  - `def make_dispatch(path: str, *, settings_provider, runner, open_system_fn=open_system) -> ...` or `async def handle_log_open(path: str, *, settings, runner=None, fallback=open_system) -> None` — resolves action via `current_log_action`, chooses follow vs pager via `wants_follow`; catches any exception and calls `fallback(path)`.
  - Scheduling helper: click handler runs in a sync method; `dispatch` schedules `asyncio.create_task(handle_log_open(...))` when a loop is running, else calls `fallback(path)`.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.req(["REQ-LOGV-002"])
def _patched_surface(monkeypatch, row: str, target_path: str = "/tmp/o.log"):
    module = _load_plugin(monkeypatch)
    hits = []
    module.install_prompt_patches(lambda path: hits.append(path))
    from pydantic_ai_pax.ui.prompt.prompt_surface import PromptSurface
    from pydantic_ai_pax.ui.rendering.tool_output import ToolOutput
    surface = PromptSurface()
    surface._frame = FakeFrame(row)
    surface._links = []
    surface._code_rows = {}
    surface._transcript_rows = 1
    surface._joins = (False, False)
    ToolOutput._penny_log_targets = {
        "…/f9566bfd…/output.log": {"path": target_path, "row_text": "exit 0 · 3 lines", "running": False}
    }
    return module, surface, hits


@pytest.mark.req(["REQ-LOGV-002"])
def test_url_at_patch_resolves_log_target_and_routes_click(monkeypatch):
    row = "  ⎿ exit 0 · 3 lines · log …/f9566bfd…/output.log"
    module, surface, hits = _patched_surface(monkeypatch, row)
    col = row.index("output.log")
    assert surface._url_at((0, col)) == "pax-log:///tmp/o.log"
    surface.open_url(surface._url_at((0, col)))
    assert hits == ["/tmp/o.log"]
    assert surface._url_at((0, 5)) is None


@pytest.mark.req(["REQ-LOGV-002"])
def test_install_prompt_patches_is_idempotent(monkeypatch):
    row = "  ⎿ exit 0 · 3 lines · log …/f9566bfd…/output.log"
    module, surface, hits = _patched_surface(monkeypatch, row)
    module.install_prompt_patches(lambda path: hits.append(("second", path)))
    col = row.index("output.log")
    surface.open_url(surface._url_at((0, col)))
    assert hits == ["/tmp/o.log"]  # one dispatch, not two


@pytest.mark.req(["REQ-LOGV-002"])
def test_open_system_and_handle_log_open_fall_back(monkeypatch, tmp_path):
    module = _load_plugin(monkeypatch)
    calls = []
    ok = types.SimpleNamespace(returncode=0)
    assert module.open_system("/x", platform="darwin", run=lambda cmd, **kw: calls.append(cmd) or ok)
    assert calls == [["open", "/x"]]
    fell_back = []

    async def failing_runner(op):
        raise RuntimeError("no tty")

    await module.handle_log_open(
        str(tmp_path / "missing.log"),
        settings=module.LogViewerSettings(),
        runner=failing_runner,
        fallback=lambda path: fell_back.append(path),
    )
    assert fell_back == [str(tmp_path / "missing.log")]
```

- [ ] **Step 2: Run tests and verify they fail**

Run: `.venv/bin/python -m pytest tests/unit/scripts_tests/test_pax_log_viewer.py -q --no-cov -k "url_at or idempotent or open_system or handle_log"`
Expected: FAIL.

- [ ] **Step 3: Implement `open_system`, `log_target_from_url`, `install_prompt_patches`, `handle_log_open`, `log_targets`**

`# Implements: REQ-LOGV-002` on `handle_log_open`. Use `urllib.parse.quote`/`unquote` for the URL. `log_targets()` reads `getattr(ToolOutput, LOG_TARGETS_ATTR, {})` lazily.

- [ ] **Step 4: Run tests and verify they pass**

Run: `.venv/bin/python -m pytest tests/unit/scripts_tests/test_pax_log_viewer.py -q --no-cov`
Expected: pass.

- [ ] **Step 5: Commit**

```bash
git add .pax/home-assets/pax/plugins/log_viewer.py tests/unit/scripts_tests/test_pax_log_viewer.py
git commit -m "feat(pax): route log-link clicks to the configured viewer action"
```

### Task 6: Action menu, `/log` command, settings menu

**Files:**

- Modify: `.pax/home-assets/pax/plugins/log_viewer.py`
- Test: `tests/unit/scripts_tests/test_pax_log_viewer.py`

**Interfaces:**

- Produces:

  - `LOG_MENU_ITEMS` order with values: `"view"`, `"follow"`, `"edit"`, `"copy_path"`, `"reveal"`, `"system"`; labels `View in Pax`, `Follow`, `Open in editor`, `Copy path`, `Reveal in Finder`, `Open with system app`.
  - `def build_log_menu(path: str, entry: dict | None, *, platform: str = sys.platform, exists=None) -> Menu` — includes `follow` when `entry` is running or log growing; includes `reveal` only on darwin; when the file does not exist, marks items `disabled=True` with a description naming the path; preview/label shows the path.
  - `def menu_actions(path, entry, *, platform=..., exists=...) -> list[tuple[str, str, bool]]` — pure helper returning `(value, label, disabled)` so tests don't need Termflow.
  - `async def run_log_action(action: str, path: str, entry: dict | None, *, runner=None, editor=open_editor, fallback=open_system, copy=copy_text, platform=sys.platform, settings: LogViewerSettings | None = None) -> None` — dispatches `view`, `follow`, `edit`, `copy_path`, `reveal` (`open -R path` on darwin), `system`.
  - `async def run_log_menu(path, entry, *, runner=None, ...)` — loops `await runner(lambda: build_log_menu(...).run())` building the menu until chosen/cancelled; then calls `run_log_action`.
  - `async def log_command(args: Sequence[str], *, settings: LogViewerSettings, viewer=run_log_viewer, targets=None) -> str` — empty or `last` → most recent registry entry (last `dict` value in `_penny_log_targets`); else treat `args[0]` as a path and check `Path(path).is_file()`; returns a clear error string (`No shell log ...`, `Not a file: ...`) when unresolved, else awaits `viewer(path, entry, ...)` and returns `""`.
  - `class LogViewer(Plugin[LogViewerSettings])` — `__init__` calls `super().__init__` then `install_prompt_patches(self._dispatch_click)`; `get_commands()` returns `[Command(name="log", description="Open a shell command's log", handler=self._log_command, during_turn=True)]`; `settings_menu()` returns `SettingsMenu(source=ModelFieldSource(self.host, LogViewerSettings, title="Log viewer", rows=(FieldRow(key="log_action", label="Log link action", description=..., default="pager", choices=LOG_ACTIONS), FieldRow(key="follow_running", label="Follow running logs", description=..., default="true", choices=("true", "false")))))` (FieldRow values are strings; `ModelFieldSource` coerces bools); `_log_command` delegates to `log_command(args, settings=self.current_settings())`; `_dispatch_click(path)` schedules `handle_log_open(path, settings=self.current_settings())` on the running loop, falling back to `open_system(path)` when there is no loop.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.req(["REQ-LOGV-005"])
def test_menu_actions_order_and_reveal(monkeypatch, tmp_path):
    module = _load_plugin(monkeypatch)
    log = tmp_path / "output.log"
    log.write_text("x")
    actions = module.menu_actions(str(log), {"running": True, "path": str(log)}, platform="darwin")
    assert [a[0] for a in actions] == ["view", "follow", "edit", "copy_path", "reveal", "system"]
    assert all(not disabled for _, _, disabled in actions)
    linux = module.menu_actions(str(log), None, platform="linux")
    assert [a[0] for a in linux] == ["view", "edit", "copy_path", "system"]
    missing = module.menu_actions(str(tmp_path / "nope.log"), None, platform="darwin")
    assert all(disabled for _, _, disabled in missing)


@pytest.mark.req(["REQ-LOGV-005"])
async def test_log_command_last_and_missing_path(monkeypatch, tmp_path):
    module = _load_plugin(monkeypatch)
    from pydantic_ai_pax.ui.rendering.tool_output import ToolOutput
    log = tmp_path / "output.log"
    log.write_text("x")
    ToolOutput._penny_log_targets = {
        "…/f9566bfd…/output.log": {"path": str(log), "row_text": "exit 0", "running": False}
    }
    opened = []

    async def fake_viewer(path, entry, **kw):
        opened.append((path, entry))

    settings = module.LogViewerSettings()
    assert "No shell log" in await module.log_command([], settings=settings, viewer=fake_viewer, targets={})
    assert "Not a file" in await module.log_command(
        ["/definitely/missing.log"], settings=settings, viewer=fake_viewer
    )
    assert await module.log_command(["last"], settings=settings, viewer=fake_viewer) == ""
    assert opened == [(str(log), ToolOutput._penny_log_targets["…/f9566bfd…/output.log"])]


@pytest.mark.req(["REQ-LOGV-005"])
def test_settings_menu_rows(monkeypatch):
    module = _load_plugin(monkeypatch)
    plugin = object.__new__(module.LogViewer)
    plugin.host = types.SimpleNamespace(setting=lambda key: None)
    menu = plugin.settings_menu()
    source = menu.source
    assert source.model is module.LogViewerSettings
    assert [row.key for row in source.rows] == ["log_action", "follow_running"]
    assert source.rows[0].choices == module.LOG_ACTIONS
```

- [ ] **Step 2: Run tests and verify they fail**

Run: `.venv/bin/python -m pytest tests/unit/scripts_tests/test_pax_log_viewer.py -q --no-cov -k "menu or log_command or settings_menu"`
Expected: FAIL.

- [ ] **Step 3: Implement `menu_actions`, `build_log_menu`, `run_log_action`, `run_log_menu`, `LogViewer`**

`# Implements: REQ-LOGV-005` on `LogViewer`. `__init__` installs the prompt patches with a dispatch that schedules `handle_log_open` on the running loop and falls back to `open_system`.

- [ ] **Step 4: Run tests and verify they pass**

Run: `.venv/bin/python -m pytest tests/unit/scripts_tests/test_pax_log_viewer.py -q --no-cov`
Expected: pass.

- [ ] **Step 5: Commit**

```bash
git add .pax/home-assets/pax/plugins/log_viewer.py tests/unit/scripts_tests/test_pax_log_viewer.py
git commit -m "feat(pax): log action menu, /log command, and plugin settings"
```

______________________________________________________________________

## Phase 4: Sync, verification, indexes

### Task 7: Sync the two plugin files live and verify end to end

**Files:**

- Modify: `~/.config/pydantic-ai-pax/plugins/run_summary.py`, `~/.config/pydantic-ai-pax/plugins/log_viewer.py` (copies of the canonical files)
- Update: `docs/plans/PLAN_INDEX.md`, `docs/plans/EXECUTION_INDEX.md` (regenerate with `scripts/regenerate_plan_index.py` if present; check its usage first)

**Interfaces:**

- Consumes: both plugin files from Phase 1–3.

- [ ] **Step 1: Verify canonical copies carry the indent patch and new plugin compiles**

Run:

```bash
grep -c install_tool_output .pax/home-assets/pax/plugins/run_summary.py   # >= 1
/Users/les/.local/share/uv/tools/pydantic-ai-pax/bin/python -m py_compile .pax/home-assets/pax/plugins/run_summary.py .pax/home-assets/pax/plugins/log_viewer.py
```

Expected: count ≥ 1, compile exits 0.

- [ ] **Step 2: Run the unit suites**

Run: `cd /Users/les/Projects/mahavishnu && .venv/bin/python -m pytest tests/unit/scripts_tests/test_pax_run_summary_plugin.py tests/unit/scripts_tests/test_pax_log_viewer.py -q --no-cov`
Expected: all pass.

- [ ] **Step 3: Sync the two files to the live plugin folder**

Run:

```bash
for f in run_summary.py log_viewer.py; do
  cp ".pax/home-assets/pax/plugins/$f" "$HOME/.config/pydantic-ai-pax/plugins/$f.tmp" &&
  mv "$HOME/.config/pydantic-ai-pax/plugins/$f.tmp" "$HOME/.config/pydantic-ai-pax/plugins/$f"
done
diff -q .pax/home-assets/pax/plugins/run_summary.py "$HOME/.config/pydantic-ai-pax/plugins/run_summary.py"
diff -q .pax/home-assets/pax/plugins/log_viewer.py "$HOME/.config/pydantic-ai-pax/plugins/log_viewer.py"
```

Expected: both diffs silent. (Do not bulk-publish other drifted assets such as `penny-pax-launch.py`.)

- [ ] **Step 4: Operator live check (manual, in a restarted/reloaded Pax session)**

- Run a shell command whose output truncates (e.g. `seq 1 60`); confirm the result row is one line ending `· log …/<8hex>…/output.log`.

- Click the log token → pager opens; check line numbers, error colour on a failing command (e.g. `python -c 'raise SystemExit("boom")'`), `n`/`N`, `/`, `r`, `e`, `y`, `q`.

- Run a background/long command (`for i in $(seq 1 30); do echo $i; sleep 1; done`), click `log` → follow mode autoscrolls, scrolling up pauses, `G` resumes.

- `/plugins configure log_viewer` → change `log_action` to `menu`; click `log` → menu appears; set to `system`; click `log` → system app opens; set `PENNY_LOG_ACTION=pager` → pager.

- `/log last` opens the last log without a mouse.

- [ ] **Step 5: Regenerate plan/execution indexes and commit**

```bash
python scripts/regenerate_plan_index.py
python scripts/regenerate_execution_index.py
git add docs/plans/2026-12-30-pax-log-viewer.md docs/plans/PLAN_INDEX.md docs/plans/EXECUTION_INDEX.md docs/specs/2026-12-30-pax-log-viewer-design.md
git commit -m "docs(plans): pax log viewer plan, design, and index entries"
```

______________________________________________________________________

## Integration Contracts

### Phase 1 — Row log link (REQ-LOGV-001)

- **Triggered from:** `ToolOutput._shell_finished` → patched `ToolOutput._row` → `run_summary.install_tool_output`'s `draw_row`.
- **Returns to / updates:** `ToolOutput._penny_log_targets` registry (keyed by display token) and the printed result row with OSC 8 `file://` link.
- **Demonstrable by:** `pytest tests/unit/scripts_tests/test_pax_run_summary_plugin.py -q --no-cov`; a truncated shell row prints one line ending `· log …/<id8>…/output.log`.
- **Rollback signal:** any wrapping row or `KeyError`/`AttributeError` in `_row` logs; revert the `run_summary.py` diff.
- **Observability added:** registry entries reachable at `ToolOutput._penny_log_targets` for the viewer tests.
- **Fulfils:** REQ-LOGV-001

### Phase 2 — Viewer core, pager, follow (REQ-LOGV-002/003/004)

- **Triggered from:** `run_log_viewer(path, entry, ...)` called by click dispatch and `/log`; `build_follow_pager` for running/background logs.
- **Returns to / updates:** terminal overlay via `run_worker`; returns to the prompt when the widget closes; no file mutation.
- **Demonstrable by:** `pytest tests/unit/scripts_tests/test_pax_log_viewer.py -q --no-cov -k "viewer or follow or log_lines"`.
- **Rollback signal:** widget failure logs once and falls back to `open_system`; remove plugin to restore Pax defaults.
- **Observability added:** one fallback/error log line per failed viewer dispatch.
- **Fulfils:** REQ-LOGV-002, REQ-LOGV-003, REQ-LOGV-004

### Phase 3 — Click routing, menu, plugin wiring (REQ-LOGV-002/005)

- **Triggered from:** left-click on the `log` token (`PromptSurface._url_at` → wrapped `open_url` → `dispatch`), `/log [last|<path>]`, `/plugins configure log_viewer`.
- **Returns to / updates:** `PromptSurface.open_url` routing, viewer/menu overlay via `run_worker`; settings stored by Pax plugin settings.
- **Demonstrable by:** unit tests for `install_prompt_patches`, `handle_log_open`, `menu_actions`, `/log`; the manual live check in Task 7 Step 4.
- **Rollback signal:** failed dispatch logs and calls `open_system`; `log_action=system` bypasses in-Pax viewers; `PENNY_LOG_ACTION` overrides without editing settings.
- **Observability added:** dispatch/fallback log lines.
- **Fulfils:** REQ-LOGV-002, REQ-LOGV-005

### Phase 4 — Sync and verification (REQ-LOGV-005)

- **Triggered from:** operator session restart or `/plugins reload` after copying the two files.
- **Returns to / updates:** `~/.config/pydantic-ai-pax/plugins/{run_summary,log_viewer}.py`; plan/execution indexes.
- **Demonstrable by:** `diff -q` silent for both files; the manual live checks in Task 7 Step 4.
- **Rollback signal:** deleting `log_viewer.py` and reverting `run_summary.py` restores the prior `log <path>` row; `log_action=system` is the non-destructive bypass.
- **Observability added:** plugin settings menu row shows the active `log_action`.
- **Fulfils:** REQ-LOGV-005
