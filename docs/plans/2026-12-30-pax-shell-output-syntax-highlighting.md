---
status: active
role: implementation
kind: plan
date: 2026-12-30
last_reviewed: 2027-01-01
superseded_by:
blocks_on: []
topic: pax-adoption
authorization: authorized
title: "Penny Pax shell-output syntax highlighting"
related:
  - docs/plans/2026-12-30-pax-log-viewer.md
  - docs/decisions/wire-up-contract.md
  - .pax/home-assets/pax/penny-pax-launch.py
  - .pax/home-assets/pax/plugins/run_summary.py
---

# Plan: syntax highlighting for Penny Pax's shell tool console output

- Date: 2026-12-30
- Status: active — implemented and merged to local main (merge commit `4f9c41b00`; branch `penny-shell-output-syntax`).
- Delivery target: **Penny assets in Mahavishnu** (`.pax/home-assets/pax/`), published to `~/.local/bin/penny-pax-launch.py` and `~/.config/pydantic-ai-pax/plugins/`.
- No edits to the installed `pydantic_ai_pax` package (Pax install is never modified; Penny layers over it). Pax core changes only if a real bug or required upstream feature is found.
- Inspected artifact: installed `pydantic_ai_pax` 1.1.1.dev62 (`~/.local/share/uv/tools/pydantic-ai-pax/lib/python3.15/site-packages/pydantic_ai_pax`, release tarball `ef5b3405d6`).
- Related: `mahavishnu/docs/plans/2026-12-30-pax-log-viewer.md` (may touch shell result rows / log tokens); check `mahavishnu/docs/plans/PLAN_INDEX.md` and `EXECUTION_INDEX.md` for overlap before implementation.

## 1. Objective

Add syntax highlighting to the **shell tool's console output** (stdout/stderr as rendered in Penny Pax's transcript):

- Ctrl+O expanded shell output in the live prompt;
- expanded shell output in the compact transcript;
- optionally, background command completion output.

Out of scope: the shell command line (already highlighted), model-facing tool results, log files, grep/diff renderers, the one-line activity tail, and any Pax package source change unless a bug is found.

## 2. Penny extension architecture (verified)

Per `.pax/home-assets/pax/README.md`: "The installed Pax package is never edited: everything is layered from the home directory through a launcher shim and drop-in plugins."

- **Launcher** (`~/Projects/mahavishnu/.pax/home-assets/pax/penny-pax-launch.py` → `~/.local/bin/penny-pax-launch.py`):
  - Installs `_PennyFinder` (a `MetaPathFinder`) before importing `pydantic_ai_pax.__main__`; `_PennyLoader.exec_module` imports the real module then runs its patch from `PATCHES = _patches()`.
  - Already patches `ui.rendering.tool_output` (`_patch_tool_output`) and `ui.rendering.command_syntax` (`_patch_command_syntax`) under `PENNY_COLOURS != "0"`.
  - `_patch_command_syntax` replaces `_lex` to use Termflow's true-colour highlighter from `theme.diff_renderer().highlighter.highlight_block(code, language)` (returns ANSI → `Text.from_ansi`) and sets `_SECONDARY = Style(underline=False)` (no dimming). Test: `tests/unit/scripts_tests/test_pax_penny_pax_assets.py::test_launcher_shell_code_uses_diff_highlighter_without_dimming`.
  - `_patch_tool_output` already overrides `ToolOutput.header`, `draw_result_row`, `_row`, `discard_call`, `render`, `abort` for live dots/indent/success colour. It does **not** currently touch `print_expanded_shell`.
  - `PATCHES` has no entry for `pydantic_ai_pax.ui.rendering.compact_transcript` yet; adding one is the launcher-consistent way to patch compact transcript rendering.
- **Plugins** (`~/Projects/mahavishnu/.pax/home-assets/pax/plugins/*.py` → `~/.config/pydantic-ai-pax/plugins/`):
  - Plugin loader collects `Plugin.render` as a `Renderer` (`plugins/loader.py:799`: "Consulted before the default display, in load order"). That is useful for observing events (e.g. recording each shell call's command), but returning a renderable preempts the default display and bypasses `ToolOutput` state/Rows/compact transcript — not suitable as the highlighting path.
  - `run_summary.py` (source `.pax/home-assets/pax/plugins/run_summary.py`) monkeypatches Pax through `install_tool_output()` (line ~1231), called from `RunSummary.__init__`. It replaces `ToolOutput._row` and `ToolOutput._shell_line`, and defines its own `print_expanded` (indented copy of `tool_output.print_expanded_shell`) and `row_ansi`. So highlighting only `tool_output.print_expanded_shell` misses the run_summary path; its `print_expanded` must also be covered (or shared helper used by both).
  - `render_layout_fix.py` patches `StreamRenderer._render_with_plugins` because plugin APIs alone cannot reach some surfaces; its docstring notes a known upstream limitation ("Remove when upstream provides a supported shell-header hook").
  - Plugins load at process start and can reload; patches are in-process and global (idempotent install pattern used by existing plugins).
- **Publishing/verification**:
  - Edit tracked copies under `.pax/home-assets/pax/`; publish with `uv run python scripts/publish_home_assets.py --publish`; check with `--check` / `--dry-run`. Nothing is symlinked.
  - Tests live in `~/Projects/mahavishnu/tests/unit/scripts_tests/`: `test_pax_penny_pax_assets.py` (launcher patches), `test_pax_run_summary_plugin.py` (plugin output/indent/diff behaviour), `test_publish_home_assets.py`.
  - README includes a non-TUI import smoke test using `PENNY_LAUNCH=1` and the Pax interpreter, compiling launcher/plugin and importing every patched module through the launcher's finder.
- **Current Pax rendering facts** (from installed package; verify in source repo / installed version):
  - Command header highlighted via `ui/rendering/command_syntax.py:highlight_command` → `print_shell_header` (`tool_output.py:183-231`).
  - Output paths: live preview `ToolOutput._shell_line`; expanded live row `_row` → `_row_ansi` → `print_expanded_shell(console, source)`; compact transcript `compact_transcript._render_expanded_shell` → `print_expanded_shell(console, entry.shell_output, limit=...)`; background completion via `render_background_completion` → `_row`.
  - `compact_transcript.py` imports `print_expanded_shell` by name from `tool_output`, so patching `tool_output.print_expanded_shell` alone does not affect compact transcript (patch both, or patch `compact_transcript` via the launcher's `PATCHES`).
  - `print_expanded_shell` decodes ANSI SGR via `shell_text`/Rich `AnsiDecoder`, escapes other controls via `terminal_text`, prints each line with 4-space indent, `style=muted`, `no_wrap=True`, `overflow='ignore'`, `crop=False`, clip after `limit` with `… +N more lines`.
  - `DisplaySettings` (`config/__init__.py`): `display.tool_output` (False), `display.shell_lines` (20), `display.tool_calls` (detailed), etc. `theme.syntax_theme()` is Penny-overridden for `penny-rrt`; `theme.diff_renderer()` chooses light-palette-safe highlighters.

## 3. Brainstorm: choosing a lexer for arbitrary output

Arbitrary stdout has no declared language. Options:

1. **Command-derived hint + conservative content sniff (recommended)**
   - Derive from the producing command where unambiguous: file-reading commands (`cat`, `head`, `tail`, `less`, `more`, `bat`, `sed`, `awk`) with a known-extension file arg → lexer by extension (reuse existing `_NAMES` / `_extension_language` / `command_segments` helpers from `ui/rendering/command_syntax.py`, which Penny's `_patch_command_syntax` leaves intact); `jq` / `python -m json.tool` → `json`; `git diff` / `git show --patch` / `diff` → `diff`. Interpreters (`python script.py`) give no hint.
   - Content sniff fallback (no command hint / background completions): valid JSON object/array via `json.loads`, or unified diff header (`diff --git`, `---`/`+++`/`@@`).
   - Else keep today's plain/ANSI-preserving rendering.
2. Sniff only — lower recall; folded into fallback.
3. Pygments `guess_lexer` — **reject**: slow on large output, unreliable, noisy colour, conflicts with existing ANSI.
4. Fixed lexer — no value.
5. Per-tool structured renderers (pytest/SQL/table/JSON pretty-print) — separate scope; overlaps grep/diff/log-viewer work; defer.

Policy decisions:

- **Existing ANSI wins**: if the displayed output slice contains SGR codes (`\x1b[…m`), keep the existing `shell_text()` decode path and do not layer Pygments/Termflow highlighting over it (command already coloured itself; avoids double styling).
- **Escape controls before lexing**: non-SGR terminal controls stay escaped (`terminal_text`) so untrusted output cannot inject escapes.
- **No interpreter guessing**.
- **Live streaming preview stays plain in phase 1** (lines print as they arrive and cannot be repainted; line-by-line lexing mis-colours multi-line constructs). Apply to expanded/static views (Ctrl+O live row + compact transcript + optional background completion) where the whole output exists — matching Pax's code-fence policy.
- **No Pax config setting**: if a toggle is needed, use a Penny knob (`PENNY_SHELL_OUTPUT_SYNTAX=0`, matching `PENNY_COLOURS=0` / `PENNY_TASK_ATTRIBUTION=0`).

## 4. Design (Penny-local)

### 4.1 Language inference + highlighter helper

- Implement as a small pure helper (functions) in the chosen Penny asset(s):
  - `output_language(command: str | None, output: str) -> str | None` — command-derived hint first (reusing installed `command_syntax` helpers), conservative JSON/diff sniff second.
  - `highlight_output(output: str, language: str) -> list[Text] | None` — `None` if the slice has ANSI SGR. Else sanitize controls (`terminal_text`), highlight whole block with **Termflow's true-colour highlighter** (same one Penny's `_patch_command_syntax` uses: `theme.diff_renderer().highlighter.highlight_block(code, language)` → `Text.from_ansi`, alt `theme.syntax_theme()` + Rich `Syntax.highlight` for consistency if Termflow API behaves poorly), crop trailing newline the lexer adds, split into lines preserving spans, keep tabs unexpanded (`tab_size=0` or equivalent), apply no underline/dim if matching Penny's command style.
- Where it lives: either duplicated in launcher patch + `run_summary.py` (Penny already duplicates output helpers), or a small shared plugin module imported by both if plugin loader supports sibling imports — verify in Phase 0. Keep it minimal; avoid a new package dependency.

### 4.2 Rendering integration (Penny launcher + plugin, no Pax edits)

- **Base path (launcher `_patch_tool_output`)**:
  - Capture each shell call's command/language (e.g. wrap `ToolOutput.render_call`/`_shell_started` or record from `FunctionToolCallEvent` arguments via `DisplayArgs.command`); keyed by `tool_call_id`, cleared on `abort`/`discard_call`/handoff (launcher already wraps some of these).
  - Wrap `tool_output.print_expanded_shell(console, output, *, limit=None)` (or replace with language-aware copy) to accept/obtain the per-call language and print highlighted lines with existing indent/no-wrap/muted/limit logic. Since `module._row_ansi` calls module-global `print_expanded_shell` directly, patching the module global covers the launcher's `_row` path; capture the language in the `_row` expanded closure (e.g. extend partial/row_ansi in `_patch_tool_output`).
  - Alternatively add a launcher patch entry for `ui.rendering.compact_transcript` (`COMPACT_TRANSCRIPT_MODULE`) that wraps `_render_expanded_shell` (or replaces its `print_expanded_shell` binding) and passes the language derived from `entry.argument`/stored map.
- **`run_summary.py` plugin path**:
  - Update its `print_expanded` (and, if needed, `row_ansi`/`_row` to supply language from `_HEADER_INDENTS`-style call state or stored command map) to use the same helper; or wrap its module-level `print_expanded` from the launcher/plugin after import. Must verify behaviour with `run_summary` enabled and with `PENNY_COLOURS=0` (launcher patches skipped — decide whether feature is part of colour/UX patches; likely yes).
  - Note: `run_summary`'s `_row` replaces `ToolOutput._row` when loaded, so integration must cover that override rather than only base.
- **Background completions**: `render_background_completion` → launcher `_row`; command context may be limited to `BackgroundCompletionInfo.preview`; content sniff fallback (JSON/diff) or none.
- **Out of scope**: live preview `_shell_line` stays as-is (still `shell_text`); activity tail unchanged.

### 4.3 Optional upstream (Pax) notes — not blockers

Do not change Pax core for this. If the operator wants to reduce patch fragility later, potential feature requests:

- a supported hook/parameter on `print_expanded_shell` / `ToolOutput` for a per-call output language/display hint (or a plugin hook for tool-output body rendering), so plugins don't have to monkeypatch internals;
- module-qualified import of `print_expanded_shell` in `compact_transcript` so one patch suffices;
- a supported shell-header/output hook (already noted in `render_layout_fix.py` docstring as an existing upstream limitation).
  No Pax bug is currently identified; Phase 0/implementation may surface one.

## 5. Phases (Penny-local)

### Phase 0 — Verify in tracked Penny sources and running Pax

- Confirm installed Pax version, launcher patch map (`_patches`/`PATCHES`), `_patch_tool_output`/`_patch_command_syntax`, `run_summary.install_tool_output` composition, and `compact_transcript` import binding.
- Check `mahavishnu/docs/plans/PLAN_INDEX.md` / `EXECUTION_INDEX.md` and `2026-12-30-pax-log-viewer.md` for overlap (it edits shell result rows/log tokens near `_shell_finished`; coordinate merge order if both proceed).
- Confirm existing tests (`test_pax_penny_pax_assets.py`, `test_pax_run_summary_plugin.py`) and `publish_home_assets.py --check`.
- Integration Contract: read-only verification; demonstrable by notes/file:line evidence.

### Phase 1 — Inference + highlighting helper (Penny asset code + unit tests)

- Implement `output_language` and `highlight_output` (Termflow highlighter like `_patch_command_syntax`; ANSI precedence; controls escaped).
- Tests in `tests/unit/scripts_tests/test_pax_penny_pax_assets.py` (launcher helper) or new plugin test file (`test_pax_*.py`):
  - `cat src/a.py` → python; `head -50 data.json` → json; `sed -n '1,20p' cfg.yaml` → yaml; `git diff` → diff; `jq .` → json; unknown + plain → None; unknown + valid JSON → json; `{not json}` → None; pipes; interpreters no hint; ANSI detection.
- Integration Contract: pure helpers; demonstrable by pytest; no runtime change until wired.

### Phase 2 — Wire expanded shell views (Penny launcher + plugin)

- Launcher `_patch_tool_output`: per-call command/language state; pass language to expanded `print_expanded_shell` path; clear on abort/discard/handoff.
- Launcher patch for `ui.rendering.compact_transcript` (add module constant + `_patch_compact_transcript` to `_patches()`), pass language from entry command/output.
- Update `run_summary.py`'s `print_expanded`/`row_ansi` to use same helper (with nested indent preserved). Behaviour must work whether `run_summary` is enabled or not, and with `PENNY_COLOURS=0` (decide and test expected gating).
- Background completion sniff fallback.
- Tests: rendered token spans inside indent; ANSI output untouched; controls escaped; limit clipping; trailing newline/empty output; theme switch (penny/penny-rrt); no background/underline; run_summary path and base path; compact transcript path; language state cleared.
- Integration Contract: Triggered from shell command start/expanded output; Returns to console transcript; Demonstrable by unit tests + live `penny-pax` check (`cat file.py`, `jq .`, `pytest`, `echo plain`, Ctrl+O and compact transcript); Rollback = remove launcher patch/plugin edit and republish; Observability added: none.

### Phase 3 — Verify, publish, doc knobs

- `uv run python scripts/publish_home_assets.py --dry-run` then `--publish`; `publish_home_assets.py --check` clean.
- Run targeted tests (`test_pax_penny_pax_assets.py`, `test_pax_run_summary_plugin.py`, `test_publish_home_assets.py`), README's `PENNY_LAUNCH=1` import smoke test, then repo gates (`pytest`, ruff, `ty`, `crackerjack run -v -f`, coverage 88%).
- Update `.pax/home-assets/pax/README.md` patch catalogue/knobs table (e.g. `PENNY_SHELL_OUTPUT_SYNTAX=0` if added; document `_patch_tool_output`/compact transcript changes and plugin behaviour).
- Restart `penny-pax` and do a live check; record any upstream Pax bug/feature-request notes separately if found.

## 6. Risks / open questions

- Patch composition: `run_summary.py` replaces `ToolOutput._row` and owns `print_expanded`; the highlight integration must cover both base and run_summary paths without double-wrapping or load-order breakage. Verify with run_summary enabled/disabled and reload.
- Patch fragility across Pax upgrades (existing Penny risk; README says re-run smoke test after upgrades; guard attribute lookups).
- Existing ANSI output overlaps with Termflow highlighter output; precedence rule avoids double styling.
- Snapshot/ANSI tests may need updates; ensure no change to model-facing output/log files or live preview.
- `BackgroundCompletionInfo` lacks full command; sniff-only fallback.
- Pax source checkout not present under `~/Projects`; work targets Mahavishnu `.pax/home-assets/pax/` tracked assets and uses installed Pax for verification.

## 7. Implementation outcome (2027-01-01)

Implemented Penny-locally and merged to local `main` (`4f9c41b00`, from branch `penny-shell-output-syntax`, commit `a091a3704`):

- `.pax/home-assets/pax/penny-pax-launch.py`: command-derived language inference + JSON/diff sniffing; whole-block Termflow highlighting with ANSI precedence; language-aware expanded shell renderer used by live rows and compact transcript (`_patch_compact_transcript`); per-call command tracking with cleanup; `PENNY_SHELL_OUTPUT_SYNTAX=0` opt-out.
- `.pax/home-assets/pax/plugins/run_summary.py`: module-level bounded `_SHELL_COMMANDS`; command capture from shell events; `print_expanded` delegates to the launcher helper when present with nested indent preserved and plain fallback.
- `.pax/home-assets/pax/README.md`: patch catalogue and knob documentation.
- Tests added in `tests/unit/scripts_tests/test_pax_penny_pax_assets.py` and `test_pax_run_summary_plugin.py`.
- Verified: 169 focused tests and 257 Pax-related tests passed; `ruff check` clean; README `PENNY_LAUNCH=1` smoke passed (25 patched modules); real-Pax smoke verified highlighting, sniffing, ANSI precedence, and compact transcript rendering. Three pre-existing unrelated `test_pax_asset_alignment.py` failures remain.
- Home assets published by targeted copy of the launcher and `run_summary.py` to avoid overwriting concurrent `/colors` work: `~/.local/bin/penny-pax-launch.py`, `~/.config/pydantic-ai-pax/plugins/run_summary.py`.
