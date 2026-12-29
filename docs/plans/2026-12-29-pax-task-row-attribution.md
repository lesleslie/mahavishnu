---
status: draft
role: implementation
kind: plan
date: 2026-12-29
last_reviewed: 2026-12-29
superseded_by:
blocks_on: []
topic: pax-adoption
authorization: operator_required
title: "Pax task-row attribution: per-task colour and [id] tags on sub-agent transcript rows"
related:
  - docs/plans/2026-12-20-pax-constellation-layout.md
  - docs/decisions/2026-12-28-penny-theme-palette.md
  - docs/decisions/wire-up-contract.md
requirements:
  - id: REQ-PAXATTR-001
    title: "Deterministic 12-colour per-task accent palette from the task's 8-char id, resolved for palette themes and light backgrounds, degrading to muted without truecolour, without modifying the 16-slot penny palette"
  - id: REQ-PAXATTR-002
    title: "Sub-agent transcript tool headers carry the task [id] and accent; diff blocks carry an accent gutter; main-agent rows are unchanged"
  - id: REQ-PAXATTR-003
    title: "Bottom task panel, /tasks view, lifecycle rows, question rows, and delivered task-report rows show the task's 8-char id in the same accent (bracketed where the surface already brackets it, bare in /tasks)"
  - id: REQ-PAXATTR-004
    title: "Degraded paths: tags remain without colour, accents degrade to muted without truecolour, light/palette themes keep contrast, and PENNY_TASK_ATTRIBUTION=0 restores the previous rendering on transcript and launcher surfaces"
  - id: REQ-PAXATTR-005
    title: "Unit coverage with requirement markers, index regeneration, published home assets, and an operator live check with concurrent background tasks"
---

# Pax task-row attribution: per-task colour and `[id]` tags on sub-agent transcript rows

**Date:** 2026-12-29
**Status:** Draft — three reviewer passes complete (round 1 and 2: five
reviewers each, all REVISE; round 3: two READY and three REVISE with P2-only
and one P1 item, all folded in); implemented on
`feat/pax-task-row-attribution-2026-12-29` with the post-implementation
review fixes (diff fold instead of crop, intensity reset before the id,
per-test req markers, disabled-env coverage); awaiting merge
**Owner:** Penny Pax (operator customization layer)
**Scope:** `.pax/home-assets/pax/plugins/run_summary.py`,
`.pax/home-assets/pax/penny-pax-launch.py` (`_recolour_theme`, `_style_sgr`,
`_patch_tasks`, `_patch_task_view`, new `_patch_task_reports`, `PATCHES`),
`.pax/home-assets/pax/README.md`, tests under `tests/unit/scripts_tests/`,
`docs/plans/PLAN_INDEX.md`, `docs/plans/EXECUTION_INDEX.md`, the
home-asset publish step, plus Phase 0 reconciliation of `plugins/penny.py`
and `plugins/iterm2.py` drift (no functional change). No Pax core or
Mahavishnu application-code changes.

## 1. Outcome

Today a delegated (sub-agent) task's tool rows and diffs print into the main
transcript looking exactly like the main agent's rows. The only place a task
is identified is the bottom task panel (`general-purpose [939ce178] 29m 39s · background · thinking`), the task lifecycle row, `/tasks`, `ask_parent`
question rows, and delivered task-report rows. With several background tasks
running at once, the operator cannot tell which console line or diff came
from which task.

When this plan ships:

- Every transcript row a delegated task prints is attributable at a glance.
  Tool-call headers carry the task's canonical 8-character `[id]` in the
  task's accent colour, in front of the summary, after the tool name; the
  `●` marker uses the same accent:

  ```
  ● run_code [939ce178] · Locating installed Pax package and inspecting plugin API
  ● edit_file [256b450f] · /Users/les/.../test_otlp_receiver.py
  ```

- Diff blocks a task prints carry a 1-cell left gutter (`▎`) in the same
  accent colour on every diff line, so interleaved output from another task
  cannot be mistaken for that diff.

- The bottom task panel row, the `/tasks` inspector row, the task lifecycle
  row, the question row, and a delivered task-report row colour the task's
  8-character id with the same accent (the panel, lifecycle, question and
  report rows bracket it; `/tasks` shows it bare as it does today, to keep
  the constellation plan's `/tasks` head format).

- Main-agent transcript rows, tool-family colours (`run_code` blue, `shell`
  violet, `edit_file` orange, …), diff `+`/`−` colours, and state colours
  (running/error/warning) are unchanged.

The `[id]` tag is the exact signal; the accent colour is a glance aid.
With 12 accents and many concurrent tasks two live tasks can share an accent
(§4.4 has the collision arithmetic) — the tags still disambiguate. The
operator keeps seeing the current task/tool summaries; nothing is folded or
hidden.

**How we will know:**

- Unit tests pin the rendered text and styles of child header rows, the
  bullet, diff gutters, panel/lifecycle/question/`/tasks`/report-row ids,
  the 12-entry palette resolution (dark, light, `penny` palette, non-truecolour
  muted fallback),
  the kill switch on every surface, and that main-agent rows are unchanged.
- A live Pax session with two or more concurrent background tasks shows
  distinct `[id]` tags with matching accents in the transcript, in the
  bottom panel, and in `/tasks`.
- `python scripts/publish_home_assets.py --check` reports only the expected
  drift before publish and no drift after (see Phase 4 baseline note).
- `PLAN_INDEX.md` and `EXECUTION_INDEX.md` are regenerated and pass their
  checks.

## 2. Goals

1. Attribute each delegated task's transcript rows with the canonical
   `[id]` (first 8 characters of `TaskInfo.id`) already shown in the panel,
   `/tasks`, lifecycle rows, question rows, and report rows — no second
   identifier scheme.
2. Add a deterministic per-task accent colour as a secondary cue: derived
   from the task ID, stable across re-renders and resumed sessions, and the
   same hue in transcript, panel, `/tasks`, lifecycle rows, question rows,
   and report rows.
3. Keep colour advisory: the `[id]` tag is always printed and is the primary
   signal (works without colour, survives copy/paste, matches `/tasks`).
4. Respect the terminal and theme: the `penny`/`penny-rrt` palette contract is
   untouched; accents render truecolour under palettes and on light terminals,
   degrade to muted without truecolour (`theme.truecolor()` false);
   `PENNY_COLOURS=0` degrades to tag-only; `PENNY_TASK_ATTRIBUTION=0`
   restores today's exact output.
5. Stay in the Penny plugin/launcher layer (the surface the operator runs),
   with no Pax core edits and no new runtime dependency.

## 3. Non-Goals

- Changing which rows are shown, collapsing or folding child output, or
  hiding child rows from the transcript. The operator wants to keep seeing
  and monitoring the task and tool summaries as they are today.
- Changing the bottom panel's layout, order, task IDs, or `/tasks` controls.
  In particular `/tasks` keeps its bare `{agent} {id[:8]}` head (required by
  `docs/plans/2026-12-20-pax-constellation-layout.md` Phase 3 task 4); only
  the id's colour changes there.
- Adding or changing `_SLOTS` / `PENNY_PALETTE_ANSI` entries. The `penny`
  palette's 16-slot paired contract
  (`docs/decisions/2026-12-28-penny-theme-palette.md`) is not modified; task
  accents bypass slot resolution.
- Keeping the accent colour on non-truecolour terminals (256/16-colour). The
  accent is a truecolour enhancement; without `theme.truecolor()` the task id
  renders muted and the `[id]` tag remains the signal.
- Introducing a short ordinal alias (`[1]`…`[9]`) distinct from the hex ID,
  or sequentially assigned colours (§4.4).
- Indenting transcript rows by nested-task depth (cut in round-1 review; the
  panel tree already shows depth, and a 2-level indent collides with the
  sandbox-child `NESTED_INDENT`).
- Restyling failure-group rows (`runtime/tasks.py` `_failure_member`,
  `DelegationFinishedEvent` error rows), or `_tool_panel_row` background-tool
  ids (only task ids get the accent).
- Recolouring whole summary lines, tool names, or the diff `+`/`−` markers.
- A settings-menu UI for the feature (environment kill-switches only).
- Pax core changes, an upstream PR, or a new plugin file.
- Changing `RunSummary.render_task`'s event coverage (which events render).

## 4. Current Findings

Verified against the installed Pax `1.1.1.dev39+57814cd773` and the tracked
home assets at `main` (`b8bd61c35`) on 2026-12-29. Line numbers are from the
tracked copies then (Phase 0 re-anchors them after reconciling the newer
installed copies); launcher patches are guarded by `getattr` where the
target allows and must be re-verified after a Pax upgrade.

- **Where sub-agent transcript rows come from.** Delegated-task rows are
  rendered by `RunSummary.render_task(event: TaskProgress)` in
  `.pax/home-assets/pax/plugins/run_summary.py:1139`, called by Pax's
  `pydantic_ai_pax/runtime/tasks.py` `Tasks._deliver_row` →
  `_first_rendered(task_renderers, progress)` (call site `tasks.py:976`,
  definition `tasks.py:1609`).
  - `FunctionToolCallEvent` → `_task_call_summary` (`run_summary.py:978`) →
    `_header(...)` (`:885`) → `_ToolHeader` (`:848-882`).
  - `FileEditedEvent` / `FileWrittenEvent` → `_task_diff` (`:1134`) →
    `_ToolDiff` (`:1018-1034`).
  - `TaskProgress.task` is a `TaskInfo` (`pydantic_ai_pax/plugins/__init__.py:763`)
    carrying `id`, `parent_id`, `agent`, `status`, `outcome`, `background`.
- **Why child rows are indistinguishable.** Main-agent rows come from
  `RunSummary.render(event)` (`run_summary.py:1104`) → `_summary_for` →
  the same `_ToolHeader` class, with no task context. `_ToolHeader` renders
  `● <tool> · <summary>` and wraps long summaries with continuation lines
  whose indent is `Text(" " * prefix.cell_len)` and wrap width
  `max(options.max_width - prefix.cell_len, 20)` (`run_summary.py:874-875`);
  it accepts a nested `indent` for sandbox child calls (`_call_indent`).
  `_ToolDiff` yields one `Text.from_ansi(rendered)` (`run_summary.py:1032`)
  rendered by `theme.diff_renderer(width=options.max_width)`. The Penny
  plain-diff patch (`_patch_plain_diff`, `penny-pax-launch.py:3361-3430`)
  pads each painted diff row to the renderer width
  (`PlainDiffRenderer._paint`, `:3392-3401`, padding `:3396-3400`), so any
  left gutter must reduce the diff renderer width by the gutter width.
- **Where the task id already appears.**
  - Bottom panel: `Tasks._panel_row`, patched by `_patch_tasks`
    (`penny-pax-launch.py:3144`; `_panel_row` body `:3158-3194`) renders
    `[{record.id[:8]}]` inside the one `theme.MUTED` f-string that also
    carries elapsed/mode/state; the agent name uses `_task_name_colour`.
  - Lifecycle start row: Pax's `task_row` (`runtime/tasks.py:180-203`) builds
    `● <agent> [<task_id[:8]>][ · <model>] <prompt>` (`tasks.py:188-191`);
    Penny's `_patch_tasks` `task_row` wrapper (`penny-pax-launch.py:3234-3262`)
    replaces `task` with `· <summary>` (`:3249`) and already `stylize`s the
    general-purpose name span (`:3259`) on the Rich `Text` row.
  - Question row: `question_row` (`runtime/tasks.py:215-224`) builds
    `? <agent> [<task_id[:8]>] asks: <question>` (`tasks.py:221-223`);
    Penny wraps it at `penny-pax-launch.py:3264-3276`.
  - `/tasks` view: `_patch_task_view._row_lines` (`penny-pax-launch.py:3283-3323`)
    renders `name = terminal_text(f"{info.agent} {info.id[:8]}", keep="")`
    (`:3311`) in `_task_name_colour`; `gap` is computed from `len(name)`
    (`:3312`). This patch replaces `module._row_lines` unconditionally
    (`:3357-3358`), with no `getattr` guard.
  - Delivered task report: `pydantic_ai_pax/ui/rendering/task_reports.py`
    `_header_line` (`:92-111`) appends
    `f' [{state.task_id}] · {state.outcome}'` in `theme.MUTED` (`:101`);
    the label helper is `task_report_label` (`:44-49`). Rendered through the
    shared `TaskReports.print` path used by both live delivery and replay.
- **Colour plumbing.**
  - `theme.color(role)` (`theme.py:81-91`) resolves a role in `_SLOTS`
    through `palette.ansi[slot]` when a palette is active, through
    `_ON_LIGHT` on a light terminal with no palette, and returns the role
    unchanged otherwise. `theme.sgr(role, bold=…)` (`theme.py:392-410`)
    mirrors that for raw escape output and uses `_BASIC[resolved]` when
    nothing else matches; `theme.truecolor()` (`:387-389`) gates 24-bit SGR.
  - Penny's effective roles are `PENNY_ROLES` (`penny-pax-launch.py:105-116`):
    ACCENT `#6B93FF` (bold), INFO `#2A55FF`, THINKING `#22D3EE`, SUCCESS
    `#2CF54A`, WARNING `#FFF566`, ERROR `#FF2424`, MUTED `#9A9086`; plus
    SHELL_VIOLET `#A06BFF`, EDIT_ORANGE `#FF9E2E`, AMBER `#FFB347` and the
    palette's bright red slot 9 `#FF5555`. The launcher's `TOOL_ACCENTS`
    (`penny-pax-launch.py:160`) and `run_summary.py`'s `TOOL_COLORS`
    (`run_summary.py:67-84`) map tool families onto these.
  - `PENNY_PALETTE_ANSI` (`penny-pax-launch.py:134-151`) fills all 16 slots,
    and `_recolour_theme` (`:381-464`) maps roles onto them (`:391-404`).
    The 16 slots are all claimed (0,1,3,4,5,6,7,8,10,11,12,13,14,15 are in
    `_SLOTS` after `_recolour_theme`; only 2 and 9 are free, and they are
    green and bright red). `theme.py:403-405` derives 16-colour codes from
    slot indices, so `_SLOTS` values must be 0–15. Twenty-four new hexes
    (12 accents × dark/light) cannot get distinct palette slots — so the 12
    task accents must **not** go into
    `_SLOTS`. In addition, `_Report.task_id` is already truncated to 8
    characters at `ui/rendering/task_reports.py:48,167`, while `TaskInfo.id`
    is a full `uuid4().hex`: the accent hash must therefore key on the
    8-character tag, not the full id.
  - `_BASIC_HEX` (`penny-pax-launch.py:1212-1220`) is a launcher module
    global (not a theme attribute), used by `_style_sgr`
    (`penny-pax-launch.py:1223-1236`): truecolour when `theme.truecolor()`,
    else `_BASIC_HEX[hex]`, else `theme.sgr(colour)`, else a bright-white
    `\x1b[97m` fallback. `RUN_CODE_BLUE` appears in `_SLOTS` (`:399`) and
    `_BASIC_HEX` (`:1217`) only.
  - The launcher mutates the `pydantic_ai_pax.ui.rendering.theme` module in
    place; `run_summary.py:60`, `runtime/tasks.py:79`,
    `ui/menus/task_view.py:53`, and `ui/rendering/task_reports.py:17` all
    import the same module object, so a helper attached to it in
    `_recolour_theme` is visible to plugin and launcher alike — except when
    `PENNY_COLOURS=0` skips the theme patch (`penny-pax-launch.py:4231-4244`).
- **Test harness.**
  `tests/unit/scripts_tests/test_pax_run_summary_plugin.py` loads the plugin
  with stubbed `pydantic_ai_pax` modules:
  `_FakeTheme.diff_renderer` (`:92-95`) discards `width`;
  `_FakeTheme` (`:82-95`) has only `THINKING`, `ACCENT`, `MUTED`, `SUCCESS`,
  `color()`, `diff_renderer()`; `_plugin_instance` (`:175-181`) sets
  `host = SimpleNamespace(setting=lambda key: None)` (no `tasks` attribute);
  `_task(event)` (`:184-185`) returns `SimpleNamespace(event=event)` with no
  `.task`; `_render` (`:188-191`) uses `force_terminal=False`, stripping
  styles. Several existing tests call `render_task(_task(...))`.
  `tests/unit/scripts_tests/test_pax_penny_pax_assets.py` tests `_panel_row`
  (`:379-420`) with a small fake theme (no `task_accent`) and `_recolour_theme`
  (`~:4010-4070`); `_patch_task_view` has no existing tests or stubs.
- **Existing environment switches.** `PENNY_COLOURS=0`
  (`penny-pax-launch.py:4231-4246`) skips `_recolour_theme`, `_patch_tasks`,
  and `_patch_task_view`; `PENNY_DIFF_*` configures diff limits;
  `run_summary.py` has no `import os` (imports at `:44-62`).
- **Baseline publish drift (home ahead of tracked).** `python scripts/publish_home_assets.py --check` on 2026-12-29 (after the
  `pa-phase-*` merges to main) reports drift in `pax-plugins: iterm2.py`,
  `pax-plugins: penny.py`, and `pax/penny-pax-launch.py`. The installed
  copies of `penny.py` (99,542 B vs 66,552 B tracked) and
  `penny-pax-launch.py` (4,386 lines vs 4,273 tracked) are newer and carry
  the constellation Phase 3 work (token counts, `_task_usage_total`, token
  suffix in `_panel_row`/`_row_lines`) that the tracked copies lack. A bare
  `--publish` would overwrite that newer work, and the tracked launcher's
  line numbers no longer match the installed copy. Phase 0 reconciles this
  before any edit; `--check` must be re-measured at execution time and any
  drift other than the files this plan touches confirmed with the operator.
- **Overlapping active plan.** `docs/plans/2026-12-20-pax-constellation-layout.md`
  (status `active`) Phase 3 tasks 3–6 edit the same `_panel_row` and
  `_patch_task_view._row_lines`, add `tests/unit/scripts_tests/test_pax_penny_constellation.py`
  (not present yet), change the `/tasks` row math to `cell_len` with a
  34-column sidebar, and require the `/tasks` head to stay
  `{agent} {id[:8]}` without brackets. This plan coordinates with it:
  land/rebase the constellation Phase 3 work first (it owns the newer
  installed copies — see the drift bullet), keep the bare `/tasks` format,
  and only recolour ids using the post-rebase line anchors.
- **Delivery.** `.pax/home-assets/pax/` is the source of truth;
  `.pax/home-assets/manifest.json` maps `pax/plugins` →
  `~/.config/pydantic-ai-pax/plugins` and `pax/penny-pax-launch.py` →
  `~/.local/bin/penny-pax-launch.py`; `scripts/publish_home_assets.py --check|--dry-run|--publish` reports drift and copies. Pax core is never
  edited (Penny convention).

## 4.4 Design decisions and rejected alternatives

- **Tag placement is `● <tool> [id] · <summary>`.** It matches the lifecycle
  row as Penny renders it (`● general-purpose [939ce178] · <prompt>` after
  `_patch_tasks` substitutes the summary, `penny-pax-launch.py:3249`; Pax's
  own row is `● <agent> [<id>] <model> <prompt>`, `runtime/tasks.py:191`)
  and the panel (`general-purpose [939ce178] 29m 39s …`). Putting the tag
  ahead of the bullet would break the column bullets and names align on.
  The tag column is therefore ragged (it follows the variable-width tool
  name); tag-first (`● [id] run_code · …`) was considered and rejected to
  keep the bullet + tool name adjacent. Accepted for v1.

- **Full 8-character ID, not a 4-character abbreviation or ordinal.** Four
  hex characters collide in principle and would not match `/tasks`, the
  panel, or the `resume` prompt, which all use 8. The tag costs 11 cells
  (space + brackets + 8) on every child tool-call header; those 11 cells
  also shift wrapped continuation lines right and reduce their wrap width
  (`run_summary.py:874-875`). That is accepted; the alternative (tag only on
  the first row of a burst) was rejected because the operator asked to see
  the attribution in front of the summaries and to scan/copy lines that
  stay self-describing.

- **Accent on the `●` marker and the `[id]` tag only, not the whole line.**
  Whole-line colour would fight tool-family colours, diff `+`/`−` colours,
  and muted/active state styling. Colouring the 1-cell bullet as well makes
  the hue scannable without widening the row.

- **12 fixed accents, hashed by task ID; not `_SLOTS`.** The `penny` palette
  has no free slots (above). Instead, `TASK_ACCENTS` is a 12-entry palette
  (3 free hue bands × 4 hues with alternating lightness) in the launcher:

  | idx | hue | dark hex | contrast on `#000` | light hex | contrast on `#FFF` |
  |---|---|---|---|---|---|
  | 0 | 78° | `#678621` | 5.0 | `#5D791C` | 5.0 |
  | 1 | 89° | `#6EAC2B` | 7.6 | `#4E7C1D` | 5.0 |
  | 2 | 100° | `#468B23` | 5.0 | `#3D7D1D` | 5.1 |
  | 3 | 111° | `#40B22C` | 7.6 | `#2D801E` | 5.0 |
  | 4 | 141° | `#238D49` | 5.0 | `#1E8040` | 5.0 |
  | 5 | 152° | `#2CB173` | 7.6 | `#1E7F51` | 5.0 |
  | 6 | 163° | `#238B6E` | 5.0 | `#1D7D62` | 5.0 |
  | 7 | 174° | `#2BADA0` | 7.6 | `#1D7D73` | 5.0 |
  | 8 | 287° | `#BB46DC` | 5.0 | `#AE34CF` | 5.0 |
  | 9 | 301° | `#E36EE2` | 7.6 | `#BC2CBA` | 5.0 |
  | 10 | 315° | `#D832AF` | 5.0 | `#C32E9D` | 5.0 |
  | 11 | 329° | `#E578B0` | 7.6 | `#CA2F7F` | 5.0 |

  The hue bands (lime 78–111°, teal-green 141–174°, pink 287–329°) avoid
  every `PENNY_ROLES`/tool hue, leaving ≥ 12° to the nearest role hue
  (idx 4 141° vs SUCCESS 129°, idx 7 174° vs THINKING 188°; 25° from
  SHELL_VIOLET 262°); the alternating 5.0/7.6:1 contrast levels keep the
  accent dimmer than SUCCESS (14.3:1), THINKING (11.6:1) and WARNING
  (18.5:1) and separate adjacent hues by lightness as well as hue. Several
  role colours overlap the accent contrast band (ACCENT 7.2:1, MUTED 6.7:1,
  SHELL_VIOLET 6.0:1, ERROR 5.5:1), so the `[id]` tag remains the
  discriminator. Contrast targets are 5.0–7.6:1 on black and ≥ 4.9:1 on
  white (floor asserted at 4.5:1). Index = first byte of
  `blake2b(task_id[:8].encode(), digest_size=1)` mod 12 — hashing the
  canonical 8-character tag so the transcript/panel/lifecycle/`/tasks`
  (full `uuid4().hex` id) and the report row (already truncated to 8 at
  `task_reports.py:167`) resolve to the same accent. Pinned vectors:
  `939ce178`→5, `256b450f`→6, `c14c4e48`→3, `a3a42464`→2, `00000001`→1,
  `ffffffff`→2; six distinct-index sample ids: `00000000`→1, `00000002`→0,
  `00000004`→4, `00000009`→5, `0000000e`→3, `00000012`→2.
  Collision arithmetic is stated honestly: with 12 accents,
  P(all of n live tasks have distinct accents) = 0.76 for n=3, 0.22 for
  n=6, 0.015 for n=9. Accent reuse is expected on a busy fleet; the `[id]`
  tag is the unambiguous discriminator, and sequential assignment was
  rejected because it breaks determinism across transcript replay/resume and
  requires shared state between plugin and launcher.

- **Accent selection bypasses `theme.color()` and is truecolour-only.**
  `theme.task_accent(task_id)` resolves `idx` from the 8-char tag and: if
  `theme.truecolor()` is false, returns `theme.color(theme.MUTED)`, so
  non-truecolour terminals get muted ids on Rich surfaces (the tag still
  prints); otherwise, if a palette is active, chooses the light variant when `palette.bg` luminance > 128 (the same
  `0.299R+0.587G+0.114B > 128` rule `plain_diff.pair()` uses,
  `penny-pax-launch.py:3371-3385`), else chooses the light variant when
  `theme.light_background() is not None`, else the dark variant. The helper
  is attached in `_recolour_theme`; re-running `_recolour_theme` simply
  rebinds the attribute (idempotent, no wrapper recursion). Accents are not
  registered in `_SLOTS`, `_ON_LIGHT`, or `PENNY_PALETTE_ANSI` (the
  `_ON_LIGHT` 256-index entries 64 and 134 fail 4.5:1 on white, and accents
  never reach `theme.color()` anyway). All 24 hexes are mapped to code 90
  (dim grey/MUTED) in `_BASIC_HEX` and in the theme's `_BASIC` map (inside
  the existing `if "_BASIC" in namespace` block) so a stray non-truecolour
  `_style_sgr` path degrades to muted rather than the white `97` fallback.
  Raw-SGR launcher surfaces call a launcher helper
  `_task_accent_sgr(theme, task_id)` instead of `_style_sgr` directly: when
  attribution is off, `theme.task_accent` is absent, or `theme.truecolor()`
  is false, it returns `theme.sgr(theme.MUTED)` (today's exact muted code on
  every path — palette slot 8 → 90, light → `38;5;242`, dark → 90),
  avoiding the light-shade `theme.color(theme.MUTED)` KeyError and white
  `97` fallback; otherwise it returns
  `_style_sgr(theme, theme.task_accent(task_id))`.

- **Degraded-path matrix.**

  | condition | tag | accent | panel/`/tasks`/report ids |
  |---|---|---|---|
  | normal, truecolour | yes | accent hex | accent (Rich style / SGR) |
  | no `COLORTERM` / non-truecolour (256/16-colour) | yes | muted (`theme.color(theme.MUTED)` on Rich; `theme.sgr(theme.MUTED)` on launcher surfaces) — accents are a truecolour enhancement | muted |
  | `NO_COLOR` | yes | Rich strips colour (pre-existing plugin path); launcher raw SGR still paints (pre-existing; not claimed otherwise) | unchanged |
  | `PENNY_COLOURS=0` | yes, muted (`theme.color(theme.MUTED)`) | none (`theme.task_accent` absent → muted, never bold `ACCENT`) | muted (launcher patches skipped) |
  | `PENNY_TASK_ATTRIBUTION=0` | none — today's exact output | none | muted — today's exact output |

- **Bullet precedence and child rows.** Child rows reach the console via
  `Tasks._show_renderable` → `console.print`, never through
  `StreamRenderer._render_with_plugins`, so `dot_style` is `None` on them
  and the accent bullet shows. The precedence
  `self.dot_style or task_style or muted` keeps the live-dot pulse if a
  future Pax routes child rows through the live-header path; a Phase 2
  test pins it.

- **Diff blocks get a per-line accent gutter, not a repeated tag.** `_ToolDiff`
  gains an optional `task_style`; when set, each line is built as
  `row = Text("▎", style=task_style) + Text.from_ansi(line)` and
  `no_wrap=False` / `overflow="fold"` are set on the combined `Text` (Rich's
  `Text.__add__` copies the left operand and drops the right operand's
  attributes, so set them on the combined `Text` — setting them on the
  `Text.from_ansi` right operand would be lost). The diff renderer width is
  `max(options.max_width - 1, 1)`, the trailing empty split element is
  dropped, and the `Diff truncated.` note gets the gutter too. The 1-cell
  gutter abuts the diff `+`/`-` markers (`▎+ new`); accepted, as a 2-cell
  gutter would cost another column on every diff line. Rows that still
  exceed the width fold rather than crop: the plain-diff renderer pads each
  row to `width - 1`, so normal rows fill exactly `max_width` and never
  wrap, while an over-long line folds and keeps its tail (the round-3
  implementation review caught `crop` silently losing diff content); a
  folded continuation row does not repeat the gutter. `▎` (U+258E) is
  width-ambiguous in CJK terminals; Phase 4 adds a note in the README's
  `## Knobs` section (cropping cannot prevent the terminal itself folding
  the glyph).

- **`/tasks` keeps its bare id.** Constellation plan Phase 3 task 4 pins the
  head as `{agent} {id[:8]}`; this plan only colours the id portion there.

- **Rich vs raw styling.** `_ToolHeader`, `_ToolDiff`, `task_row`,
  `question_row`, and `task_reports._header_line` are Rich `Text` (styles are
  Rich style strings or `row.stylize(accent, start, end)` — never raw SGR,
  which would be counted in `cell_len` and cut by truncation). `_panel_row`
  and `_row_lines` emit raw ANSI via `_style_sgr`. In the lifecycle/question
  rows the id span is computed by offset from the prefix (`● ` + name +
  ` [`), never substring search, because the prompt/question text may itself
  contain a bracketed id.

- **Nested-depth indentation is cut from v1.** The panel tree already shows
  depth; a 2-level transcript indent is byte-identical to the existing
  sandbox-child `NESTED_INDENT = "    "` (`penny-pax-launch.py:479`) and
  would move the child bullet column off the main-agent bullet column.

## 4.5 Requirements

Declared in the frontmatter `requirements:` list (authoritative for
`scripts/audit_requirements.py`): REQ-PAXATTR-001 … REQ-PAXATTR-005.

**Sequencing:** `audit_requirements.py` scans plans on disk (not git), and
reports an orphan for a declared REQ that has at least one referenced plan
entry but no code marker (a wholly unreferenced plan table is filtered).
Commit state is therefore irrelevant: land the plan alone or with all of
Phases 1–3, and never with a partial implementation (that makes every
unmarked REQ an orphan). Marker assignment by phase:

- Phase 1 source: `# Implements: REQ-PAXATTR-001, REQ-PAXATTR-004`;
  Phase 1 tests: `@pytest.mark.req(["REQ-PAXATTR-001", "REQ-PAXATTR-004"])`.
- Phase 2 source: `# Implements: REQ-PAXATTR-002, REQ-PAXATTR-004`;
  Phase 2 tests: `@pytest.mark.req(["REQ-PAXATTR-002", "REQ-PAXATTR-004", "REQ-PAXATTR-005"])`.
- Phase 3 source: `# Implements: REQ-PAXATTR-003`; Phase 3 tests:
  `@pytest.mark.req(["REQ-PAXATTR-003", "REQ-PAXATTR-005"])`.
- Phase 4 publish/live check is verified by the operator and the note in
  the plan; no new marker needed beyond Phase 2/3's REQ-005 marker.

## 5. Implementation Phases

### Phase 0 — Home-asset drift reconciliation (pre-flight)

**Goal:** the tracked `.pax/home-assets/pax/` copies match (or are reconciled
with) the newer installed home copies before any line-anchored edit or
publish, so the plan's Phase 1–3 anchors hold and `--publish` cannot clobber
the constellation Phase 3 work.

**Tasks:**

1. Run `python scripts/publish_home_assets.py --check` and record the drifted
   set (measured 2026-12-29: `pax-plugins: iterm2.py`,
   `pax-plugins: penny.py`, `pax/penny-pax-launch.py`).
2. For each drifted file, diff both directions and port the newer installed
   code into the tracked copy (the constellation Phase 3 token-count work is
   installed-only: `_task_usage_total`, `_format_tokens`, `_cell_len`, the
   token suffix in `_panel_row`/`_row_lines`); or, if the operator confirms
   the tracked copy is the intended baseline, record that disposition in the
   plan. Do not silently overwrite a newer installed file.
3. Re-anchor this plan's launcher line citations to the reconciled tracked
   copy (the installed launcher's `_row_lines` sits ~104 lines lower than
   the tracked copy's today), and re-run `--check` to confirm the reconciled
   baseline before editing.

**Reconciliation record (2026-12-29):** `--check` still reported the same
three drifted files. The newer installed `penny.py` / `penny-pax-launch.py`
are the `feat/rank7-constellation-2026-12-29` branch (constellation Phase 3,
tip `0d5a2af0a`), an active worktree still being edited. Rather than port or
overwrite that in-flight work, implementation is stacked on that branch's tip
in its own worktree (`feat/pax-task-row-attribution-2026-12-29`), so the
tracked copies already carry the constellation Phase 3 code; the installed
copies predate the branch's formatter commit and will be superseded at the
Phase 4 publish. `plugins/iterm2.py` tracked is newer than installed (badge
watermark work), so publishing updates it forward.

**Anchors after reconciliation** (tracked copies, post-implementation):

- launcher: `TASK_REPORTS_MODULE` :45, `TASK_ACCENTS` :188,
  `TASK_ACCENTS_LIGHT` :203, `_recolour_theme` :419, `_BASIC_HEX` :1258,
  `_style_sgr` :1270, `_task_accent_index` :1364, `_task_accent_hex` :1382,
  `_task_accent_sgr` :1398, `_patch_tasks` :3340, `_patch_task_view` :3515,
  `_patch_task_reports` :3624, `PATCHES` :4542;
- `run_summary.py`: `_task_attribution_enabled` :855, `_ToolHeader` :860,
  `_header` :912, `_run_code_summary` :965, `_task_call_summary` :1018,
  `_ToolDiff` :1065, `render_task` :1222.

**Exit criteria:** `--check` reports no drift, or only a set explicitly
accepted by the operator; every line citation in this plan matches the
tracked file being edited.

#### Integration Contract — Phase 0

- **Triggered from:** the operator or worker running `python scripts/publish_home_assets.py --check` before Phase 1; reconciliation
  edits under `.pax/home-assets/pax/`.
- **Returns to / updates:** the tracked home assets
  (`.pax/home-assets/pax/penny-pax-launch.py`,
  `.pax/home-assets/pax/plugins/penny.py`,
  `.pax/home-assets/pax/plugins/iterm2.py`), reconciled with the installed
  copies.
- **Demonstrable by:** `python scripts/publish_home_assets.py --check` shows
  no target-newer files before Phase 1 starts.
- **Rollback signal:** `--check` still listing a target-newer file, or the
  constellation plan's `test_pax_penny_constellation.py` failing after
  reconciliation.
- **Observability added:** none.
- **Fulfils**: REQ-PAXATTR-005.

### Phase 1 — Task accent palette and `task_accent()` helper

**Goal:** one deterministic, theme-safe task hue lookup shared by launcher
and plugin, without touching the `penny` palette's slot map.

**Tasks:**

1. In `.pax/home-assets/pax/penny-pax-launch.py`, define `TASK_ACCENTS`
   (12 dark hexes) and `TASK_ACCENTS_LIGHT` (12 light hexes) exactly as the
   table in §4.4, plus a comment on the constraint set (avoid `PENNY_ROLES`
   and tool hues; contrast 5–8:1 dark, ≥ 4.5:1 light; alternating levels).
2. Add all 24 hexes to `_BASIC_HEX` (`penny-pax-launch.py:1212-1220`) mapped
   to `90` (the 16-colour dim-grey/MUTED code), and add the same 24 entries
   to the theme module's `_BASIC` map inside the existing
   `if "_BASIC" in namespace:` block (`penny-pax-launch.py:414`). Do **not**
   add anything to `_SLOTS`, `_ON_LIGHT`, or `PENNY_PALETTE_ANSI`.
3. Add `_task_accent_index(task_id: str) -> int` (`blake2b( str(task_id)[:8].encode(), digest_size=1).digest()[0] % 12`) and
   `_task_accent_hex(theme_module, task_id: str) -> str`: when
   `theme.truecolor()` is false, return `theme.color(theme.MUTED)`; else if
   `theme.current()` is not None, choose light when the palette's `bg`
   luminance (`0.299R+0.587G+0.114B`) > 128 else dark; else choose light
   when `theme.light_background() is not None` else dark; default dark when
   a theme stub lacks those attributes. In `_recolour_theme`, assign
   `module.task_accent = lambda task_id: _task_accent_hex(module, task_id)`
   unconditionally (a reload rebinds the attribute; there is no recursion).
4. Add `_task_attribution_enabled() -> bool`:
   `os.environ.get("PENNY_TASK_ATTRIBUTION") != "0"`, read at render time,
   and `_task_accent_sgr(theme_module, task_id: str) -> str`: when
   attribution is off, `theme.task_accent` is absent, or
   `theme.truecolor()` is false, return `theme.sgr(theme.MUTED)`; otherwise
   return `_style_sgr(theme_module, theme.task_accent(task_id))`. Add
   `# Implements: REQ-PAXATTR-001, REQ-PAXATTR-004` at the module top.
5. Tests (`tests/unit/scripts_tests/test_pax_penny_pax_assets.py`), named
   `test_task_accent_*` so `-k task_accent` collects them:
   - hash pin vectors from §4.4 (exact index per id), plus the same index
     for a full 32-char id and its 8-char prefix, plus the six
     distinct-index sample ids;
   - every accent hex (dark and light) maps to `90` in `_BASIC_HEX` and
     theme `_BASIC`; no accent hex is in `_SLOTS` or `_ON_LIGHT`;
   - under a theme stub with a `penny`-like dark palette and
     `truecolor() == True`, the six distinct sample ids resolve to six
     distinct hexes and none equals any `PENNY_ROLES` hex;
   - with `theme.truecolor()` false, `task_accent` returns the muted colour
     for every accent hex;
   - selection precedence: dark palette + `light_background() == "#FFFFFF"`
     → dark hex; no palette + `light_background()` set → light hex; palette
     with light `bg` → light hex; light hex contrast ≥ 4.5:1 against white
     (assert via a contrast helper or pinned ratios);
   - `_style_sgr(theme, accent_hex)` with `truecolor()` false returns code
     `90`, never the `\x1b[97m` fallback, for all 24 hexes;
   - `_task_accent_sgr(theme, id)` with `truecolor()` false returns
     `theme.sgr(theme.MUTED)` on both a dark stub and a light stub
     (`light_background()` set), never `\x1b[97m` — the light resolved muted
     shade is not in `_BASIC_HEX`/`_BASIC`, so the helper (not raw
     `_style_sgr` on `theme.color(theme.MUTED)`) is required; with
     `truecolor()` true it equals
     `_style_sgr(theme, theme.task_accent(id))`; with
     `PENNY_TASK_ATTRIBUTION=0` it returns `theme.sgr(theme.MUTED)`;
   - `_recolour_theme` called twice leaves one working `task_accent`
     attribute;
   - `@pytest.mark.req(["REQ-PAXATTR-001", "REQ-PAXATTR-004"])`.

**Exit criteria:** the tests above pass; `_SLOTS` and `PENNY_PALETTE_ANSI`
are byte-identical to before; main-agent rendering untouched.

#### Integration Contract — Phase 1

- **Triggered from:** `penny-pax-launch.py` `_recolour_theme(module)` when
  Pax imports `pydantic_ai_pax.ui.rendering.theme` via `_PennyLoader`.
  Consumed by `RunSummary.render_task` and the launcher's `_patch_tasks` /
  `_patch_task_view` / `_patch_task_reports` via `theme.task_accent(task_id)`
  and `_task_attribution_enabled()`.
- **Returns to / updates:** in-process theme module attributes (`_BASIC`,
  `task_accent`) and launcher module `_BASIC_HEX`. No files or persistent
  state.
- **Demonstrable by:** `uv run pytest --no-cov tests/unit/scripts_tests/test_pax_penny_pax_assets.py -k task_accent`.
- **Rollback signal:** a `KeyError`/`AttributeError` during `_recolour_theme`
  at Pax startup, or that pytest selection failing after a Pax upgrade;
  `PENNY_COLOURS=0` skips `_recolour_theme` entirely.
- **Observability added:** none (UI-only); a missing `_BASIC_HEX` entry maps
  to muted code `90`; the test above pins the mapping.
- **Fulfils**: REQ-PAXATTR-001, REQ-PAXATTR-004.

### Phase 2 — Transcript attribution in `run_summary.py`

**Goal:** child-task transcript rows carry the tag and accent; main-agent
rows are byte-identical to before.

**Tasks:**

1. Add `import os` to `run_summary.py` and a module helper
   `_task_attribution_enabled()` reading `PENNY_TASK_ATTRIBUTION != "0"` at
   render time (the same name and predicate as the launcher's helper).
2. `_ToolHeader` (`run_summary.py:848-882`): add optional keyword parameters
   `task_tag: str | None = None` and `task_style: str | None = None`. When
   `task_tag` is set: render the bullet `●` with precedence
   `self.dot_style or task_style or muted`; append ` [<task_tag>]` after the
   tool name and **before** the `if not self.summary:` early return
   (`run_summary.py:870-872`), styled with `task_style`. The continuation
   indent/wrap-width derivation from `prefix.cell_len` (`:874-875`) stays;
   for a tagged header clamp the wrap width to
   `max(options.max_width - prefix.cell_len, 1)` (the existing 20-column
   floor would overflow once the tag pushes the prefix past ~35 columns),
   leaving untagged behaviour byte-identical. (Child rows never get
   `dot_style` today — they print via `Tasks._show_renderable` — so the
   accent bullet shows; the precedence keeps the live pulse if a future Pax
   routes child rows through the live-header path.)
3. Thread `task_tag`/`task_style` through `_task_call_summary` (`:978`) and
   its helpers (`_run_code_summary:931`, `_header:885`, `_ToolHeader`) from
   `RunSummary.render_task` (`:1139`):
   - `task = getattr(event, "task", None)`; if absent or attribution is
     disabled, `tag = None`;
   - `tag = task.id[:8]` when truthy;
   - `accent = getattr(theme, "task_accent", None)`; if callable,
     `task_style = accent(task.id)` (the helper hashes `task.id[:8]`
     internally; returns a hex when truecolour, else
     `theme.color(theme.MUTED)`); otherwise
     `task_style = theme.color(theme.MUTED)` (never `theme.ACCENT`, which is
     bold);
   - pass `task_tag`/`task_style` into `_task_call_summary`; return the
     tag-less renderables exactly as today when `tag is None`.
4. `_task_diff` / `_ToolDiff` (`run_summary.py:1018-1034, 1134`): add an
   optional `task_style`. When set: gutter is one cell, `▎` (no trailing
   space), styled `task_style`; render the diff with
   `theme.diff_renderer(width=max(options.max_width - 1, 1))`, split the
   rendered ANSI on `\n`, drop a trailing empty element, and for each line
   build `row = Text("▎", style=task_style) + Text.from_ansi(line)` then set
   `row.no_wrap = False` and `row.overflow = "fold"` on the combined `Text`
   (`Text.__add__` copies the left operand and drops the right operand's
   attributes, so set them on the combined `Text`; fold, not crop, so an
   over-long line keeps its tail); the `Diff truncated.`
   note gets the gutter as
   well; an empty diff line still gets the gutter. Without `task_style`,
   behave exactly as today.
5. `RunSummary.render` (`:1104`) — the main-agent path — passes no tag or
   style; do not touch `_summary_for`.
6. Add `# Implements: REQ-PAXATTR-002, REQ-PAXATTR-004` at the module top.
7. Tests (`tests/unit/scripts_tests/test_pax_run_summary_plugin.py`), named
   `test_task_attribution_*` so `-k task_attribution` collects them. First
   fix the harness:
   - `_task(event, task=None)` (`:184-185`) returns
     `SimpleNamespace(event=event, task=task)`; the default stays `None` so
     the ~15 existing `render_task` tests keep their exact output, and new
     tests pass `task=SimpleNamespace(id="939ce1780000000000000000000000ab", parent_id=None)`
     explicitly;
   - `_plugin_instance` (`:175-181`) sets `plugin.host = SimpleNamespace(setting=lambda key: None, tasks=None)`;
   - `_FakeTheme.diff_renderer` (`:92-95`) records the `width` (a
     class-level list) instead of `del width`; `_FakeRenderer.render`
     (`:77-79`) takes no width and stays as is;
   - `_FakeTheme` (`:82-95`, already has `MUTED`) gains `truecolor`,
     `light_background`, `current`, and `task_accent` as a lookup/call-log
     keyed on `task_id[:8]` (so two ids yield two different accents and
     calls are recorded), plus a `color()` that distinguishes role tokens
     from hexes;
   - add a `_render_styled` helper (or inspect `Text.spans`) using
     `Console(..., force_terminal=True, color_system="truecolor")` so style
     assertions are possible.
     New tests:
   - `render_task` for a `FunctionToolCallEvent` yields plain text
     `● run_code [939ce178] · <summary>` and the tag span and bullet carry
     the accent style;
   - a wrapped child summary at 60 and at 40 columns keeps continuation
     lines aligned under the summary start and does not exceed the width;
   - a header with an empty summary still shows the tag;
   - `render` (main agent) for the same event contains no `[` tag;
   - `render_task` for `FileEditedEvent` yields lines starting `▎` in the
     accent, the fake diff renderer received `width - 1`, and a multi-line
     per-line-coloured diff fixture keeps each line's SGR; the yielded rows
     have `no_wrap` false and `overflow == "fold"`; a diff rendered at 60
     and 40 columns through a real `Console` stays within the width and
     folds an over-long line so its tail is kept;
   - bullet precedence: `_ToolHeader` with `dot_style` set and `task_style`
     set styles the bullet with `dot_style` and the tag with `task_style`;
   - empty lines and `Diff truncated.` carry the gutter;
   - `PENNY_TASK_ATTRIBUTION=0` restores byte-identical output;
   - an event without a `.task` attribute (a bare
     `SimpleNamespace(event=event)`, not `_task(...)`, whose result always
     has a `task` attribute) renders without a tag (no crash);
   - two task ids produce two different accents;
   - a task id shorter than 8 characters yields a safe tag;
   - when `theme.task_accent` is absent the tag renders in
     `theme.color(theme.MUTED)` (with a stub whose `color()` distinguishes
     role tokens from hexes);
   - `@pytest.mark.req(["REQ-PAXATTR-002", "REQ-PAXATTR-004", "REQ-PAXATTR-005"])`.

**Exit criteria:** tests pass; `RunSummary.render` output unchanged.

#### Integration Contract — Phase 2

- **Triggered from:** `RunSummary.render_task(event: TaskProgress)` — called
  by Pax's `Tasks._deliver_row` → `_first_rendered(renderers, progress)`
  (`pydantic_ai_pax/runtime/tasks.py:976`, definition `:1609`) for each
  event a delegated task streams, after `RunSummary` is loaded from
  `~/.config/pydantic-ai-pax/plugins/run_summary.py`.
- **Returns to / updates:** Rich renderables printed to the session console
  by Pax's `Tasks._show_renderable` (`tasks.py:1024`). No persistent state;
  per-instance state remains only the plugin's existing `_changes` and
  `_shown_run_codes`.
- **Demonstrable by:** `uv run pytest --no-cov tests/unit/scripts_tests/test_pax_run_summary_plugin.py -k task_attribution`.
- **Rollback signal:** `PENNY_TASK_ATTRIBUTION=0` restores the previous
  rendering without republishing; unit test failures;
  `publish_home_assets.py --check` drift.
- **Observability added:** none beyond the UI tag itself (the tag is the
  visible evidence the wiring ran).
- **Fulfils**: REQ-PAXATTR-002, REQ-PAXATTR-004, REQ-PAXATTR-005.

### Phase 3 — Panel, `/tasks`, lifecycle, question, and report rows

**Goal:** the same id and accent in every other place a task is listed.

**Tasks:**

1. `_patch_tasks._panel_row` (def `penny-pax-launch.py:3160-3192`,
   reassignment `:3194`): keep the exact plain text; split the muted
   f-string so `[{record.id[:8]}]` is emitted with
   `_task_accent_sgr(theme, record.id)` (which returns
   `theme.sgr(theme.MUTED)` when attribution is off, the helper is absent,
   or `truecolor()` is false; else the accent SGR from
   `theme.task_accent(record.id)`), then re-emit `{muted}` after the id so
   elapsed/mode/suffix do not inherit the accent SGR, and put `\x1b[22m`
   before the accent (the name may be bold; the id keeps the plain accent).
   Leave the marker,
   name, state colour, elapsed/mode/suffix unchanged.
2. `_patch_tasks`'s `task_row` wrapper (def `:3237`, body `:3237-3262`):
   after the original row is built, and only when
   `isinstance(event, DelegationStartedEvent)` (Pax's `task_row` also returns
   `? … asks:` and `└ …` finish rows for other events), attribution is
   enabled, `event.task_id` is truthy (`event.task_id or ""`), and
   `len(name) + 4 + id_len <= len(row.plain)`, stylize the id token by
   offset on the Rich `Text` — the start row is `● <name> [<id>]...`, so the
   id starts at `len(name) + 4` (2 for `● `, `len(name)`, 2 for ` [`),
   length `min(len(event.task_id), 8)` — with
   `theme.task_accent(event.task_id)` as a Rich style (the same mechanism
   the general-purpose name uses at `:3259`). Note `_task_display_name`
   resolves to `task_report_agent` in this install, the same base Pax uses;
   the test asserts that equality on the stub.
3. `_patch_tasks`'s `question_row` wrapper (def `:3268`, body `:3268-3276`):
   same offset rule for `? <name> [<id>] asks: …` (id starts at
   `len(name) + 4`), applied in both branches — including the no-summary
   early return at `:3271-3273` that currently returns the original row.
4. `_patch_task_view._row_lines` (`:3283-3323`): keep `name` plain for the
   `gap` arithmetic (`:3312`); build the head with the agent name in
   `_task_name_colour` and the bare `info.id[:8]` in
   `_task_accent_sgr(theme, info.id)` (the helper hashes the 8-char prefix
   and returns muted when attribution is off or non-truecolour), with
   `\x1b[22m` before the accent so a bold name style does not bleed into
   the id. Keep the
   `/tasks` head unbracketed per the constellation plan. Re-anchor these
   lines after rebasing the constellation Phase 3 `_row_lines` rewrite.
5. New `_patch_task_reports` + `TASK_REPORTS_MODULE = "pydantic_ai_pax.ui.rendering.task_reports"` added to `PATCHES` under the
   `PENNY_COLOURS` gate. Guard with `callable(getattr(module, "_header_line", None))`; wrap `_header_line` so that, when attribution is
   on, a single report is shown, and `state.task_id` is non-empty, the
   `[<state.task_id>]` token appended at `task_reports.py:101` is restyled
   with `row.stylize(theme.task_accent(state.task_id), start, end)` — a
   Rich style, not raw SGR: the id inside `[<state.task_id>]` starts at
   `start = 2 + len(state.agent) + 2`, `end = start + len(state.task_id)`
   (brackets stay muted, matching the lifecycle span), guarded by
   `row.plain[start:end] == state.task_id`; `state.task_id` is already the
   8-char prefix. Leave the multi-report
   `N sub-agents` line and everything else untouched. Add a row to the
   README patch catalogue for it.
6. Add `# Implements: REQ-PAXATTR-003` at the launcher module top.
7. Tests (`tests/unit/scripts_tests/test_pax_penny_pax_assets.py`), named
   `test_task_accent_*`:
   - `_panel_row`: plain text identical to today's for the same record;
     `[939ce178]` wrapped in the accent SGR; the SGR immediately after the
     id equals `theme.sgr(theme.MUTED)` (no accent bleed into
     elapsed/mode/suffix); two records get different accents;
     `PENNY_TASK_ATTRIBUTION=0` gives today's muted output; a theme stub
     lacking `task_accent` falls back to muted (existing test at `:379-420`
     stays green);
   - `task_row` start row: id span stylised at the offset, rest unchanged;
     a finish/`└` row and a question row are not mis-styled by the start-row
     rule; empty `task_id` guarded; `_task_display_name` equals
     `task_report_agent` on the stub; `question_row` styled in both
     branches;
   - `_row_lines`: id portion styled, agent name unchanged, gap/plain
     width unchanged; add the missing stubs (`ToolRow`, `_SETTLED`,
     `_RESET`, `datetime`, `UTC`, `terminal_text`, `format_duration`,
     `time`) and a theme stub with `ACCENT/ERROR/MUTED/SUCCESS/WARNING`,
     `color`, `sgr`, `truecolor`, `current`, `light_background`,
     `task_accent`;
   - `_patch_task_reports`: single-report header id stylised via
     `row.stylize`; multi-report line untouched; empty `task_id` guarded;
     disabled env untouched; missing `_header_line` guarded;
   - cross-surface consistency (launcher side): every launcher surface —
     `_panel_row` SGR, `_row_lines` SGR, lifecycle span, report header
     style — equals the pinned `_task_accent_sgr`/`_task_accent_hex` value
     for one task id; a full id and its 8-char prefix give the same accent
     (the transcript-tag side is covered by the Phase 2 plugin test);
   - `@pytest.mark.req(["REQ-PAXATTR-003", "REQ-PAXATTR-005"])`.

**Exit criteria:** tests pass; panel/`/tasks`/lifecycle/question/report
layouts unchanged in plain text.

#### Integration Contract — Phase 3

- **Triggered from:** `Tasks._panel_row` / `Tasks._task_rows` (bottom panel
  repaint), `Tasks._show_row` → `task_row` (`runtime/tasks.py:1030`);
  `ui.menus.task_view._row_lines` (the `/tasks` inspector);
  `ui.rendering.task_reports._header_line` (live delivery and replay of a
  task report), all running with the launcher patches installed.
- **Returns to / updates:** ANSI/Rich strings printed to the terminal. No
  persistent state.
- **Demonstrable by:** `uv run pytest --no-cov tests/unit/scripts_tests/test_pax_penny_pax_assets.py -k task_accent`.
- **Rollback signal:** `PENNY_TASK_ATTRIBUTION=0` (every launcher surface
  falls back to today's muted id); unit test failures; republish previous
  home assets.
- **Observability added:** none.
- **Fulfils**: REQ-PAXATTR-003, REQ-PAXATTR-005.

### Phase 4 — Documentation, index regeneration, publish, live verification

**Goal:** the operator's running Pax gets the change, indexes are clean,
and it is visibly verified with concurrent tasks.

**Tasks:**

1. `.pax/home-assets/pax/README.md`: document `PENNY_TASK_ATTRIBUTION=0` in
   the `## Knobs` table (`.pax/home-assets/pax/README.md:367`; set before
   launching `penny-pax`), the 12-colour truecolour-only palette/tag format
   (muted without truecolour), add a degraded-path note to that section (it
   does not exist today) covering the `▎` ambiguous width on CJK terminals,
   and add the `_patch_task_reports` row to the patch catalogue.
2. Regenerate the indexes in the same commit that adds the plan: `git add`
   the plan first (`regenerate_plan_index.py` reads the git-tracked corpus,
   and it indexes `status: draft` plans in `docs/plans/`), then
   `python scripts/regenerate_plan_index.py`, then
   `python scripts/regenerate_execution_index.py`; verify with
   `python scripts/audit_plan_index.py` and
   `python scripts/regenerate_execution_index.py --check`.
3. Publish, after Phase 0 has reconciled the drifted home assets: run
   `python scripts/publish_home_assets.py --check` at execution time and
   enumerate every drifted file; any drift other than this plan's files
   (`run_summary.py`, `penny-pax-launch.py`) must be individually confirmed
   with the operator, and any target newer than its source must be
   reconciled first rather than overwritten. Then `--dry-run`, `--publish`;
   after publish, `--check` must report no drift.
4. Live check in a new `penny-pax` session with at least two concurrent
   background `delegate_task` sub-agents:
   - transcript tool headers show distinct `[id]` tags with matching accent
     bullets; diff blocks show the accent gutter;
   - the bottom panel, `/tasks`, lifecycle row, question row, and a delivered
     report row show the matching accent on the task id;
   - main-agent rows unchanged;
   - a light terminal profile (OSC 11 / `COLORFGBG`, not `/theme`) renders
     the light accent variants; a `COLORTERM`-less (non-truecolour) terminal
     renders muted ids (legible, tag visible);
   - `PENNY_TASK_ATTRIBUTION=0` (set before launch) restores today's rows;
   - `PENNY_COLOURS=0` leaves the tag muted and the panel untouched.
     Record the observations in a status note or follow-up comment.
5. When the plan is promoted to `active`, run
   `python scripts/audit_plan_citations.py --baseline docs/audit-inventory/plan-citation-baseline.json` (it scans active/partial
   plans only).

**Exit criteria:** indexes pass their checks; `publish_home_assets.py --check` has no drift after publish; live check observations recorded.

#### Integration Contract — Phase 4

- **Triggered from:** operator runs
  `python scripts/publish_home_assets.py --publish` from the Mahavishnu repo
  and restarts `penny-pax`; the launcher loads the patched theme module and
  Pax loads `run_summary.py` from `~/.config/pydantic-ai-pax/plugins/`.
- **Returns to / updates:** home asset copies
  (`~/.config/pydantic-ai-pax/plugins/run_summary.py`, the `pax/plugins`
  tree, `~/.local/bin/penny-pax-launch.py`), per
  `.pax/home-assets/manifest.json`; `docs/plans/PLAN_INDEX.md` and
  `docs/plans/EXECUTION_INDEX.md`.
- **Demonstrable by:** `python scripts/publish_home_assets.py --check`
  reports no drift, and a new `penny-pax` session's transcript shows the
  `[id]` on a delegated task's tool row.
- **Rollback signal:** restore the previous tracked files and republish, or
  set `PENNY_TASK_ATTRIBUTION=0` before launch for an immediate
  non-persistent disable.
- **Observability added:** none (terminal UI only).
- **Fulfils**: REQ-PAXATTR-005.

## 6. Required Code Changes

- [x] `.pax/home-assets/pax/` — Phase 0 reconciliation of drifted tracked
  files (`penny-pax-launch.py`, `plugins/penny.py`, `plugins/iterm2.py`)
  against newer installed copies before editing.
- [x] `.pax/home-assets/pax/penny-pax-launch.py` — `TASK_ACCENTS` /
  `TASK_ACCENTS_LIGHT`, `_BASIC_HEX` entries (code 90) and theme
  `_BASIC` entries in `_recolour_theme` (never `_SLOTS`/`_ON_LIGHT`),
  `_task_accent_index`, `_task_accent_hex`, `_task_accent_sgr`,
  `theme.task_accent`,
  `_task_attribution_enabled`, `_patch_tasks._panel_row` / `task_row` /
  `question_row` id styling, `_patch_task_view._row_lines` id styling,
  new `_patch_task_reports` + `TASK_REPORTS_MODULE` + `PATCHES` entry.
- [x] `.pax/home-assets/pax/plugins/run_summary.py` — `import os`,
  `_task_attribution_enabled`, `render_task` tag/style wiring,
  `_ToolHeader` tag + bullet styling, `_ToolDiff` accent gutter, guards
  for absent `task` / absent `theme.task_accent`.
- [x] `.pax/home-assets/pax/README.md` — env var, tag format, patch
  catalogue row.
- [x] `tests/unit/scripts_tests/test_pax_run_summary_plugin.py` — harness
  updates + Phase 2 tests.
- [x] `tests/unit/scripts_tests/test_pax_penny_pax_assets.py` — Phase 1 and
  Phase 3 tests (and `_patch_task_view` stubs).
- [x] `docs/plans/PLAN_INDEX.md` and `docs/plans/EXECUTION_INDEX.md` —
  regenerated in the same commit as the plan.

No changes to `mahavishnu/` application code, no Pax core patches.

## 7. Validation Matrix

| Command / check | Expected outcome | Evidence location |
|---|---|---|
| `uv run pytest --no-cov tests/unit/scripts_tests/test_pax_run_summary_plugin.py` | all pass; new task-attribution tests pass (`--no-cov` because the repo's `--cov-fail-under=88` floor is for the full suite) | pytest output |
| `uv run pytest --no-cov tests/unit/scripts_tests/test_pax_penny_pax_assets.py` | all pass; palette, `_panel_row`, `task_row`, `question_row`, `_row_lines`, `_patch_task_reports` assertions pass | pytest output |
| `uv run pytest --no-cov tests/unit/scripts_tests/` | no regressions in other Pax asset tests | pytest output |
| `uv run ruff check tests/unit/scripts_tests/test_pax_run_summary_plugin.py tests/unit/scripts_tests/test_pax_penny_pax_assets.py` and `uv run ruff format --check` on the same files | clean | command output |
| `python scripts/audit_doc_frontmatter.py` | this plan's frontmatter valid | script output |
| `python scripts/audit_contract_requirements.py` | all phase Integration Contracts linked (including `Fulfils` lines) | script output |
| `python scripts/verify_plan_blocks.py docs/plans/2026-12-29-pax-task-row-attribution.md` | no failing blocks | script output |
| `python scripts/audit_requirements.py` | REQ-PAXATTR-001…005 verified; no new orphan/phantom (only after the implementation markers from Phases 1–3 land — see §4.5 sequencing) | script output |
| `python scripts/regenerate_plan_index.py` then `python scripts/audit_plan_index.py` | plan listed in `PLAN_INDEX.md`; audit clean | script output |
| `python scripts/regenerate_execution_index.py` then `python scripts/regenerate_execution_index.py --check` | execution index current | script output |
| `python scripts/publish_home_assets.py --check` before publish | drift enumerated at execution time and reconciled (Phase 0); no target file newer than its tracked source; drift other than `run_summary.py` and `penny-pax-launch.py` confirmed with the operator | command output |
| `python scripts/publish_home_assets.py --publish` then `--check` | no drift | command output |
| `python scripts/audit_plan_citations.py --baseline docs/audit-inventory/plan-citation-baseline.json` (at promotion to `active`) | citations resolve | script output |
| Live `penny-pax` session, 2+ concurrent background tasks | distinct `[id]` tags/accent bullets in transcript, panel, `/tasks`, lifecycle/report rows; diffs guttered; main rows unchanged; light profile, 16-colour, `PENNY_COLOURS=0`, `PENNY_TASK_ATTRIBUTION=0` behave per §4.4 | operator observation / transcript excerpt |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Accent reuse among concurrent tasks (12 accents; with 9 live tasks two or more will share) | High | The `[id]` tag is the exact discriminator and is always printed; accent is a glance aid; bullet carries the accent for scannability; 12 accents declared and collision arithmetic stated in §4.4 |
| Accent hue sits near a role/tool hue on some theme | Medium | Palette hues restricted to the three free bands (≥ 12° from the nearest role hue, 25° from SHELL_VIOLET) and dimmer than SUCCESS/THINKING/WARNING; some roles overlap the contrast band, so the `[id]` tag remains primary; test asserts accents differ from `PENNY_ROLES` hexes under `penny` |
| Light-background contrast or palette theme resolution unreadable | Medium | Helper selects the light variant when the active palette's `bg` is light, else when `light_background()` is set, else dark; `_BASIC`/`_BASIC_HEX` map all 24 hexes to muted code 90; tests assert light-hex contrast ≥ 4.5:1, selection precedence, and that `_style_sgr` never falls to white `97` |
| Non-truecolour terminals (256/16-colour) lose the accent (renders muted on both Rich and launcher surfaces) | Medium | Accents are a truecolour enhancement; the tag is the signal; matrix documents it; tests assert the muted fallback, never white `97` |
| Diff gutter breaks full-width padding or re-wraps at narrow widths | Medium | Renderer width `max(max_width - 1, 1)`; per-line `Text` with `no_wrap=False, overflow="fold"` (fold, not crop, so over-long lines keep their tail); trailing empty split element dropped; tests at 60/40 columns with a real `Console` |
| Adding the tag shifts continuation lines 11 cells and shrinks wrap width | Low–Medium | Accepted (§4.4); 60/40-col wrap tests pin alignment; untagged headers keep the 20-column floor, tagged headers clamp to `max(..., 1)` |
| Existing test harness breaks (`_task()` has no `.task`, host lacks `tasks`, `_FakeTheme.diff_renderer` discards `width`) | High | Phase 2 task 7 fixes the harness and adds a taskless-event test; `render_task` guards `getattr(event, "task", None)` |
| Pax upgrade moves `render_task`, `TaskInfo`, `_panel_row`, `task_reports._header_line` | Medium | `getattr` guards in launcher patches (except `_patch_task_view`, which already replaces unconditionally); run the unit tests and import smoke check after upgrades |
| Overlap with the active constellation plan editing `_panel_row` and `_row_lines` (and adding `test_pax_penny_constellation.py`) | Medium | Phase 0 reconciliation; land/rebase constellation Phase 3 first; re-anchor `_row_lines` lines; keep `/tasks` bare head per its task 4; re-run both test files |
| `_patch_task_view` replaces targets without `getattr` guard | Low | Same risk as today; add stubs and tests; no new patch point without guards |
| `publish_home_assets.py --publish` also pushes the unrelated baseline `iterm2.py` drift | Medium | Phase 4 requires operator confirmation before publish; expected drift set pinned and checked |
| A project plugin loaded before `run_summary.py` returns its own `render_task` renderable, hiding the tag | Low | Note in README/plan; not present in this install (`run_summary.py` is the only renderer for these events) |
| `_style_sgr` misconfigured hex falls back to white `97` | Low | Phase 1 test asserts every accent/light hex is in `_BASIC_HEX` and `_style_sgr` never returns the fallback |
| Installed home assets newer than tracked (`penny.py`, `penny-pax-launch.py` carry constellation Phase 3 work) — a bare publish would clobber it | High | Phase 0 reconciles tracked against installed before edits; Phase 4 publish rule refuses target-newer files and requires operator confirmation for unrelated drift |
| Accent hash differs between full task id and truncated report id | Medium | `_task_accent_index` keys on the 8-char tag (`task_id[:8]`); cross-surface test covers a full id and its prefix |
| Dark palette on a light terminal picks the light accent variant | Medium | When a palette is active the palette `bg` luminance decides; test covers dark palette + `light_background() == "#FFFFFF"` |
| `PENNY_TASK_ATTRIBUTION` read inconsistently between plugin and launcher | Medium | `_task_attribution_enabled()` in both files, read at render time; Phase 3 tests cover the off state on every launcher surface |

## 9. Decision Rule

Done when: child tool-call headers carry `[id]` with the accent tag and
bullet, diff blocks carry the accent gutter, the panel/`/tasks`/lifecycle/
question/report rows share the same id accent, tests pass, indexes are
current, and the published assets survive a live check with concurrent
tasks. If scope must be cut, cut in this order: (1) task-report row patch,
(2) diff gutter, (3) `/tasks` row colour, (4) lifecycle/question id colour —
keeping the tag and bullet accent on child headers and the panel's accent,
which are the minimum for the operator to tell the agents apart. Any cut
must amend the frontmatter requirement titles and the affected
`Fulfils` lines in the same change.
