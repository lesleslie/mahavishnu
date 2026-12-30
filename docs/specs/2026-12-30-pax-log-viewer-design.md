---
status: draft
role: canonical
kind: spec
date: 2026-12-30
last_reviewed: 2026-12-30
superseded_by:
blocks_on: []
topic: pax-log-viewer
title: "Pax shell log link and in-Pax log viewer — design"
---

# Pax shell log link and in-Pax log viewer — design

Date: 2026-12-30
Status: draft, awaiting approval
Scope: Penny Pax drop-in plugins and the `.pax/home-assets` plugin sources; no upstream Pax change.

## Intent and why

A finished shell tool call's result row currently ends with a long, wrapping path:

```
  ⎿ exit 0 · 51 lines, 20 shown · ctrl+o to expand · log /Users/les/Projects/.../shell/<id>/output.log
```

The path blows the row width onto a second line, and the only way to read more than the 20
preview lines is the global Ctrl+O toggle. The operator wants:

- the path shortened so the row stays one line, with `log` acting as a link to the file;
- clicking that link to open the log **inside Pax** in a Termflow viewer, with opening in the
  system app as the fallback;
- three viewer shapes now: a scrollable **pager** (1), a **follow/tail** mode for running and
  background commands (3), and an **action menu** (6) for choosing among them and the system
  app; the triage **inspector** (2) is held for a later cut;
- the **default click action configurable** among the available viewer shapes.

## Goals

1. The shell result row renders `log` + a shortened path on the same line, never wrapping;
   the full path is the link target (OSC 8 `file://` where the terminal handles it). This is
   the detailed tool-call transcript; compact transcript mode is out of scope (§5).
2. Clicking the link opens the configured default action: pager (default), follow, action
   menu, or system app. System open is always the fallback when the in-Pax viewer cannot run
   or a click cannot be routed.
3. In-Pax pager (1): full log in a Termflow `Pager` overlay with line numbers, error/warning
   highlighting, next/prev error jump, search, open in `$EDITOR`, copy path, and raw/pretty
   where the content is structured.
4. Follow mode (3): for a log whose command is still running (or picked explicitly), the
   pager tails the file, autoscrolling at the bottom and pausing when scrolled up.
5. Action menu (6): View in Pax · Follow · Open in editor · Copy path · Reveal in Finder ·
   Open with system app.
6. A plugin setting selects the default action; it is editable from the plugin's settings
   menu (`/plugins configure`) with an environment override.
7. All of it runs through our Penny setup (drop-in plugin + `run_summary.py` row patch), with
   no upstream Pax code change.

## Non-goals

- The output inspector (triage header + jump-list sidebar) — held.
- Per-row inline expand/collapse arrow — held (separate idea).
- Compact transcript mode's shell rows (Pax's `compact_transcript`, drawn by its own
  `draw_result_row` binding): out of scope; protect from regression, no link shortening or
  registry there.
- Any upstream Pax feature or API.
- Changing what the model sees; the log file itself is shown as written on disk.
- Changing preview line counts, `shell_lines`, or Ctrl+O behaviour.

## Anti-goals

- A second wrap bug: the row must never spill onto a second line.
- Rewriting or pretty-printing the raw log file contents by default in the viewer (a pretty
  toggle is opt-in and clearly marked); copy-paste from the viewer must remain the file's
  bytes.
- Breaking `run_summary`'s existing indentation, task-attribution, or compact-mode paths.
- Leaving a stale registry or leaking unbounded paths across a long session.

## Constraints (verified against installed Pax)

- Pax version in `~/.local/share/uv/tools/pydantic-ai-pax` (1.0.1.dev301-era). Private
  targets: `ToolOutput._row`, `ToolOutput._shell_line`, `draw_result_row` (copied into
  `run_summary.install_tool_output`), `PromptSurface._url_at`, `PromptSurface.open_url`,
  `PromptSurface.transcript_key`, `pydantic_ai_pax.ui.menus.menu_worker.run_worker`,
  `termflow.tui.pager.Pager`.
- `ToolOutput._row` is already patched by `run_summary.install_tool_output` (indent work,
  2026-12-30). The log row is drawn by that patch's `draw_row`, so the link text belongs
  there, not in a second `ToolOutput` patch.
- In the alt-screen (full-screen) transcript Pax paints its own cells and drops OSC 8; its
  click router only resolves painted `http(s)` links on pinned rows (`link_at`) and visible
  `http(s)` text (`url_at`), then calls `surface.open_url(url)` (default
  `open_in_browser`). So clicking the link in full-screen mode needs our own detection and
  dispatch; in inline scrollback the terminal handles the OSC 8 `file://` link itself.
- `transcript_key` is sync; `run_worker(operation)` is async and takes the live panel off
  the screen for the widget. Existing menu code (e.g. `plugin_menu.py`) bridges from a
  worker thread back to the loop with `asyncio.run_coroutine_threadsafe`; from the live key
  callback we can schedule `asyncio.create_task(run_worker(...))` when a loop is running.
- Drop-in plugin modules are imported under private names, so they must not import each
  other. Shared state between `run_summary.py` and the new plugin goes on a Pax class both
  already hold (proposed: `ToolOutput._penny_log_targets`) or is reconstructed from the
  clicked row text.
- Plugin settings pattern: `class Settings(BaseModel)` + `Plugin[Settings, DepsT]` +
  `current_settings()` + `settings_menu()` with `ModelFieldSource(self.host, Settings,
  title=..., rows=(FieldRow(...),))` (see `tool_execution_mode.py`).
- Termflow `Pager`: `PagerBuilder` supports `lines`, `text`, `reflow(width)`, `markdown`,
  `style`, `footer_hint`, `on_key(key, handler)` (handler returns `PagerResult | None`),
  `key_source`, `size`, `alt_screen`; built-ins j/k/space/b/d/u/g/G/q/Esc/Enter. Follow needs
  a `Pager` subclass or custom key source because `_wait_key` only repaints on resize.
- Clipboard: `pydantic_ai_pax.ui.prompt.text_clipboard.copy_text(text, output=...)`.

## Approaches considered

### Where the link opens (user picked 1, 3, 6; 2 held)

- **A. Termflow `Pager` overlay (1)** — reuses the widget Pax already uses for dialogs
  (`dialogs.build_pager`, `field_menu.run_pager`). Lowest layout risk, highest payoff.
  Chosen as the default destination.
- **B. Output inspector (2)** — header card + jump list; more custom painting; held.
- **C. Follow mode (3)** — `Pager` subclass that re-reads the file on its idle tick. Chosen
  as a viewer shape and automatic behaviour for running/background commands.
- **D. Action menu (6)** — `MenuBuilder` list of actions. Chosen as a viewer shape and the
  discoverable route to every action.
- Rejected: per-row inline expand (separate held idea); pretty-printing the raw log by
  default (rewrites bytes, breaks copy fidelity); handing clicks to the system app only (the
  operator wants in-Pax).

### Where the Pax-side work lives

- **Option 1 (chosen): a new drop-in plugin `log_viewer.py` plus the row change in
  `run_summary.py`.** The plugin owns settings, click routing (patching `PromptSurface`
  methods at load), the `/log` command, and the Termflow widgets. The launcher stays
  untouched; `run_summary.py` owns the row text/registry because it already draws the row.
- Option 2: put the click patch in the launcher's `_patch_prompt_surface` hook. Feasible
  (the hook exists and already patches `PromptSurface`), but splits one feature across the
  launcher and a plugin for no gain; kept as the fallback if plugin-load timing proves too
  late for `PromptSurface`.
- Option 3: upstream Pax change. Out of scope per the operator.

## Design

### 1. Row rendering and log target registry (`run_summary.py`)

In the patched `draw_row`/`_row`, where the log suffix is appended today:

- Display token: shorten to keep one row. Preferred `…/<8-hex-id>…/output.log`; if that does
  not fit the remaining cells, shorten further (`…/<id-prefix>/output.log`, then
  `…/output.log`, finally `output.log`). Never wrap: keep the row `no_wrap`, ellipsize at
  `console.width`.
- The displayed `log <token>` span carries an OSC 8 link (`rich.style.Style(link=f"file://{path}")`)
  so inline-scrollback terminals handle clicks natively.
- Record the mapping in `ToolOutput._penny_log_targets` (dict keyed by display token →
  entry `{path, row_text, running}`; `row_text` is the result-row label the viewer uses for
  its title, e.g. `exit 0 · 51 lines`; `running` is true when the label says `running in
  background`. Capped like `_HEADER_INDENTS`, oldest dropped past 256).
- Preserve the launcher's `_patch_tool_output` behaviour in `draw_row`: a muted `exit 0`
  role becomes `theme.SUCCESS` (see `penny-pax-launch.py`'s `draw_result_row`).
- Keep `ctrl+o to expand` when applicable.

### 2. Click routing (`log_viewer.py`)

At plugin load (idempotent, saved-original pattern like `render_layout_fix`):

- Patch `PromptSurface._url_at`: call the original; if it returns a URL, leave it. Otherwise
  read the clicked row's visible text from `self._frame` and match the `log <token>` span;
  resolve the token through `ToolOutput._penny_log_targets`; return `pax-log://<quoted path>`
  when resolved. The dispatch looks the path up in the same registry to recover the entry's
  `row_text`/`running` metadata; a path reached via `/log <path>` has no metadata and the
  viewer falls back to stat sampling for follow eligibility and omits exit/line counts.
  Ambiguous token (no 8-hex id in the display and several matches) → `None` so the click
  falls through rather than opening the wrong log.
- Patch `PromptSurface.__init__` to wrap `self.open_url`: URLs starting with `pax-log://`
  dispatch to the configured action; other URLs go to the original `open_url`. Dispatch
  scheduling: if a running asyncio loop exists, `asyncio.create_task(...)` to run the viewer
  through `run_worker`; otherwise (and on any failure to open a widget) fall back to the
  system opener (`open <path>` on macOS, `xdg-open` elsewhere). The override of
  `log_action=system` calls the system opener directly.
- Also register a `/log [last|<path>]` slash command (async handler using `run_worker`) so the
  viewer is reachable without a mouse and testable; `last` resolves the most recent
  `_penny_log_targets` entry.

### 3. Default action setting

`LogViewerSettings(BaseModel)` (strict, `extra="forbid"`):

- `log_action: Literal["pager", "follow", "menu", "system"] = "pager"`.
- `follow_running: bool = True` — when the action is `pager`/`follow` and the command's
  log is still growing (file mtime/size changes across two samples, or the row's
  background/started state), open in follow mode.
- `PENNY_LOG_ACTION` env var overrides the setting (same convention as
  `PENNY_TASK_ATTRIBUTION`); invalid values ignored with a warning.
- `settings_menu()` uses `ModelFieldSource` + `FieldRow` like `tool_execution_mode.py`.

### 4. Viewer widgets (Termflow)

- **Pager (1)**: `PagerBuilder("shell log · <row_text> · <short path>")` (row_text from the
  registry entry; omitted for `/log <path>`), content from
  the log file read as text. Rendering: terminal-safe escaping first (`terminal_text`), then
  spans only — muted line-number gutter, error lines (`Traceback`, `Error:`, `FAILED`,
  `Exception`) in the theme error role, warnings in the warning role, passing lines muted.
  Structured content (whole text parses as JSON or a Python repr) is highlighted with
  termflow's `Highlighter`/`theme` roles; otherwise stay plain. Bounded: cap lexed lines and
  size, cache highlighted lines per `(path, mtime, width)`. Footer hint lists keys.
  `e` opens `$EDITOR`/`$VISUAL` (fallback `open`), closing the pager first and reopening the
  prompt afterwards; `y` copies the path; `n`/`N` jump to next/previous error line; `/`
  closes the pager with `PagerResult(key="search")`, asks a termflow `TextInput` for a
  pattern, then reopens the pager scrolled to the first match; `r` toggles raw vs formatted
  (only when formatting applies), footer shows which is active.
- **Follow (3)**: `FollowPager(Pager)` (or custom `key_source` sentinel) that on each idle
  read tick stats the file; if it grew, re-reads the tail and repaints. Auto-follows the
  bottom while `top` is at the max; scrolling up pauses follow (`paused` in footer); `G`/`f`
  resumes. `q` leaves both the pager and follow mode.
- **Action menu (6)**: `MenuBuilder("Log")` items — View in Pax, Follow, Open in editor,
  Copy path, Reveal in Finder, Open with system app — each a `MenuItem` value; the plugin
  loops `run_worker` until an action ends the flow (`q`/Esc closes). Follow/Reveal only
  appear when applicable (file exists / macOS). Entries grey/disabled when path missing or
  unreadable, with the reason in the preview pane.

### 5. Sharing and file layout

- New: `.pax/home-assets/pax/plugins/log_viewer.py` (settings, click routing, `/log`
  command, `Pager`/`FollowPager`/menu builders, row-token matching helper).
- Changed: `.pax/home-assets/pax/plugins/run_summary.py` — shortened log token + OSC 8 link
  in `draw_row`, registry on `ToolOutput._penny_log_targets`, docstring note.
- Sync both to `~/.config/pydantic-ai-pax/plugins/` (copy only these two files, as with the
  indent change; do not bulk-publish drifted unrelated assets such as `penny-pax-launch.py`).
- Baseline reconciliation (2026-12-30): commit `1a782d69d` overwrote the canonical
  `.pax/home-assets/pax/plugins/run_summary.py` at 00:02 and dropped the indent patch
  (`install_tool_output`, `_HEADER_INDENTS`) that the live `~/.config` copy still had. The
  canonical copy was restored from the live copy (the diff was only that patch) and its 27
  tests pass. Before landing this feature, confirm both copies still carry
  `install_tool_output`, and commit the restored patch so a concurrent merge cannot drop it
  again. The launcher's older `_patch_tool_output` (`draw_result_row`/`ToolOutput._row`)
  stays in place: `run_summary.install_tool_output()` overrides `_row`/`_shell_line` at
  plugin load, which is why `draw_row` must keep the launcher's `exit 0` colouring.
- No launcher changes unless plugin-load timing fails the prototype (fallback: move the
  `PromptSurface` patch into the launcher's `_patch_prompt_surface`).

### 6. Errors, fallback, security

- Any failure opening an in-Pax widget (no TTY, `run_worker` refuses, file missing, parse
  error) logs once and falls back to the system opener; never crashes the prompt.
- Untrusted log bytes: `terminal_text`-style escaping before any styling; no SGR from the
  file is re-emitted unless `r` shows raw, and never unescaped controls.
- The viewer reads the real `output_path` (the same file the `log` link names); the file is
  raw/unmasked — note this in the docstring and keep the viewer local-only (no model
  output changes).
- Registry bounded to 256 entries; file reads bounded per render (list read for pager ≤ a
  configurable cap, default e.g. 2 MB, with a footer note when cut for display only).

### 7. Tests

- `tests/unit/scripts_tests/test_pax_run_summary_plugin.py`: row renders shortened token on
  one line, records registry, emits a link style; narrow widths shorten further without
  wrapping; full path unchanged in link target.
- New `tests/unit/scripts_tests/test_pax_log_viewer.py`: token matching and path resolution
  (unique, ambiguous, missing); `PromptSurface._url_at`/`__init__` patches are idempotent
  and route `pax-log://` to the configured action while leaving `http(s)` alone; settings
  model validation + env override; pager line building (line numbers, error/warning spans,
  raw/pretty toggle, search jump); follow loop with a fake file and scripted keys; menu
  items and dispatch for each action; fallback opens system path when `run_worker` raises.
- Tests must not require a real terminal; Termflow widgets accept injected key sources and
  output streams.

### 8. Rollback

- Remove `log_viewer.py` from both plugin folders and revert the `run_summary.py` row diff;
  or set `log_action=system` to bypass the in-Pax dispatch without removing code.
- Nothing in upstream Pax changes, so no Pax rollback is needed.

## Integration contract

- **Triggered from:** a click on the `log` link in a shell result row, or `/log
  [last|<path>]`.
- **Returns to / updates:** `PromptSurface` click dispatch -> plugin action -> Termflow
  overlay via `run_worker`; returns to the prompt when the widget closes.
- **Demonstrable by:** a shell command that truncates (`shell_lines` cut) shows a one-line
  `log …/<hash>…/output.log` row; clicking opens the pager; a background/long-running
  command's log follows; the menu reaches every action; setting `log_action=system` opens
  the system app instead.
- **Observability added:** one log line per failed dispatch/fallback path (stderr/logger).
- **Rollback signal:** removing the plugin restores Pax's plain wrapped `log <path>` row.

## Copy fidelity decision (operator-approved, 2026-12-30)

Display-only: the file on disk and the styled text are never rewritten. The line-number
gutter and Termflow `Pager`'s width truncation are terminal display only; `e` opens the file
in `$EDITOR`/`$VISUAL` for exact bytes. No raw-strip mode and no copy-content key in this
cut (`y` copies the path only). The `r` raw/pretty toggle governs formatting of the display
only, never the file.

## Left to the builder

- Exact shortened-token thresholds and ellipsis character choice.
- Whether follow mode is a `Pager` subclass overriding `_wait_key` or a sentinel key through
  `key_source`; follow polling interval.
- Search flow details (TextInput prompt vs in-pager buffer), and its fallback if TextInput
  cannot nest over the pager.
- Exact highlight regexes/allowlist and pager read cap constant.
- Whether `/log` is registered as a command with `during_turn=True` (read-only viewer).
- Test seam for scheduling `run_worker` from a click (injectable scheduler).
