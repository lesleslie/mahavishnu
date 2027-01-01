---
status: active
role: implementation
kind: plan
date: 2026-12-30
last_reviewed: 2026-12-31
superseded_by:
blocks_on: []
topic: pax-adoption
authorization: operator_required
title: "Pax composer hints: short key legend in the bottom rule and scroll hint pinned to the top rule"
related:
  - docs/decisions/2026-12-28-penny-theme-palette.md
  - docs/decisions/wire-up-contract.md
  - docs/plans/2026-12-24-penny-pax-iterm2-hud-fields.md
requirements:
  - id: REQ-PAXHINTS-001
    title: "Default short key-hint form for every terminal width (compact glyphs, middle-dot separators, default Delivery fragment omitted, /input retained), derived by compacting the stock input_hint state fragments rather than re-implementing state selection"
  - id: REQ-PAXHINTS-002
    title: "Short key hints render inside the bottom prompt rule via an updated _bottom_bar_with_hint (status left, at least three rule cells, hint flush right), the separate stock hint row is removed outside shell mode, and shell mode is literally unchanged"
  - id: REQ-PAXHINTS-003
    title: "Scroll hint is pinned to a validated composer top rule, right-aligned to the same last cell as the bottom hint, fitted to the space remaining right of the left-aligned Working/Interrupting title, with the transcript fallback kept when no composer top rule is visible"
  - id: REQ-PAXHINTS-004
    title: "Narrow-width, long-title, non-default keyboard binding, and stacked-state collision rules drop fragments by priority without truncating key tokens or overwriting status/title; PENNY_PROMPT_HINTS=0 restores the separate stock hint row and the existing launcher scroll-hint placement/style"
  - id: REQ-PAXHINTS-005
    title: "Unit tests cover compact strings, bottom/top embedding, collision boundaries, state table, kill switch and shell mode; README records the rendered contract; indexes are regenerated; home assets are published and verified live at 80 and 120 columns"
---

# Pax composer hints: short key legend in the bottom rule and scroll hint pinned to the top rule

**Date:** 2026-12-30
**Status:** Active — reviewer rounds 1–4 complete; all three reviewers READY; ready for implementation
**Owner:** Penny Pax (operator customization layer)
**Scope:** `.pax/home-assets/pax/penny-pax-launch.py`
(`_patch_live_prompt`, `_patch_prompt_surface`, `_bottom_bar_with_hint`,
`_take_hint_rows`, new compact-hint helper, `PATCHES`),
`.pax/home-assets/pax/README.md`, tests under
`tests/unit/scripts_tests/test_pax_penny_pax_assets.py`, and the home-asset
publish step. No Pax core/installed-package changes and no Mahavishnu
application-code changes.

Coordination note: the white prompt rules (`_bottom_rule` wrapper) and the
footer context colouring live on `feat/pax-hud-footer-style`; implement this
plan rebased on that branch (or on `main` once it lands), not on an older
checkout of the launcher.

## 1. Outcome

Today the composer's key legend is a separate muted row under the bottom
rule (`Return: send - F4 Delivery - Shift+Return newline - /input`), which
adds a full-width line above the fixed-width footer and competes with the
footer and prompt rules for attention. The transcript scroll hint sometimes
lands on the top rule and sometimes on the bottom rule, so when both appear
in the same right-hand column the composer looks noisy and the placement
moves as the transcript scrolls.

When this plan ships, normal Penny composer chrome looks like this (idle,
empty draft, send route `send`; top rule and bottom rule end in the same
last cell; when work is running the `Working …` title stays left-aligned
as it is today):

```
────────────────────────────────────────────────── ↓ more below · Fn+↓ page down
❯
─────────────────────────────────────────────────── ⏎ send · ⇧⏎ newline · /input
```

(Schematic at 80 columns with mac labels, idle empty-draft frame; both
chrome lines end in column 80. The top hint comes from the stock
`scrolled_hint` cascade, so a wide remaining space selects the full
`↓ more below · <page-down key> page down` variant rather than the bare
`↓ more below`. With a `Working …` title, the hint is fitted to the
remaining space after the left title and may shorten to `↓ <key>`, `↓`, or
be hidden.)

- **Bottom rule, right:** the short key-hint legend, embedded in the rule
  itself via the updated `_bottom_bar_with_hint` (status stays left, at
  least three `─` cells separate the status space from the hint space, hint
  is muted and its last glyph sits in column `width - 1`). The separate
  stock hint row is gone.
- **Legend visibility:** rendered for **every non-shell composer frame**
  where at least one compact fragment fits, regardless of `input_changed()`
  or spare height (an intentional change from stock, which hides the row
  unless input settings differ from defaults or a question waits). This is
  what makes the short legend the standard/default at every width.
- **Top rule, right:** the transient transcript scroll hint
  (`↓ more below`, shortened through the stock cascade, or `↓`, or hidden),
  always painted on a validated composer top rule, never on the bottom
  rule. It sits to the right of the left-aligned `Working …` /
  `Interrupting …` title with a 2-cell minimum gap; when the title leaves
  less than 1 cell for a hint, the hint is hidden — the title is never
  trimmed or overwritten.
- **Default short form at every width:** the legend prefers
  `⏎ send · ⇧⏎ newline · /input` (dynamic route verb kept; known key
  labels shortened to glyphs; the default `{queue_label} Delivery`
  fragment omitted; `/input` retained and dropped last when fitting).
  There is no long-form default that only switches to short on narrow
  terminals.
- **Non-default states keep their meaning:** editing, queued messages, and
  the pending question menu derive fragments from stock `input_hint()`
  wording and order, compacted the same way. Focused/routing question
  menus keep the composer visible when their rows fit, so the bottom
  legend compacts their stock hints (`⏎ choose · F2 composer · ⇧⏎ newline`
  / `a Answer · q Follow-up · r Remember · Esc cancel`); only when
  `input_control_frame` takes over the whole frame (`len(rows) > height - 6 - editing`), or for the queue panel or calibration, are there no
  bottom legend and no top-rule scroll hint and those rows stay
  untouched. Shell mode keeps its stock rule and any stock hint row
  untouched.
- **Rollback:** `PENNY_PROMPT_HINTS=0` disables only the new hint
  behaviour (read per render): the stock separate hint row stays, the
  bottom rule keeps today's white recolor with no embedded legend, and
  `_patch_prompt_surface` keeps today's launcher placement/style (rule
  colour, no reverse video, last all-dash rule). Title colours, markers,
  white rules, and pets stay installed.

**How we will know:**

- Unit tests pin the compact strings for default/queue/edit/question
  states and the closed set of keyboard bindings, the bottom-rule layout
  and exact drop ladder at 40/50/60/80/120 columns, the top-rule lookup
  and title collision boundary, right-edge alignment, shell-mode no-op,
  and the `PENNY_PROMPT_HINTS=0` restore path.
- A fresh Pax session shows the two cases above (with and without
  scrolling, with and without a draft) and no separate hint row.
- `python scripts/publish_home_assets.py --check` shows only the expected
  asset drift before publishing and no drift after.

## 2. Goals

1. Remove the extra full-width muted hint row from the prompt composer
   without losing control discoverability, while keeping the legend
   present as standard composer chrome in non-shell mode.
2. Render the key legend inside the bottom rule with the same last cell
   as the scroll hint in the top rule, using the short form as the single
   default for all terminal widths.
3. Make scroll-hint placement deterministic: a validated composer top
   rule when one is visible; keep the transcript fallback only where no
   composer rule exists (full-screen frames without a composer rule such
   as `LineInput`, focused/routing menus only when they take over the
   frame, queue panel, calibration).
4. Prevent collisions with existing rule chrome: left-aligned `Working …`
   / `Interrupting …` title and status text on the top/bottom rule,
   long steering text, shell-mode rule, and narrow widths.
5. Keep a one-variable rollback (`PENNY_PROMPT_HINTS=0`) and test
   coverage for every layout rule, state, and binding family.

## 3. Non-Goals

1. No changes to installed `pydantic_ai_pax` source, no upstream PR, and no
   new plugin module — everything stays in the Penny launcher patch layer.
2. No change to key bindings, `send_route()` semantics, delivery
   semantics, or the wording inside `/input`; `LivePrompt.input_hint`
   stays unpatched.
3. No change to `Working …` alignment or candidate selection (it stays
   left-aligned; see §4.1). In particular, do **not** pass a reduced
   width to `_working_title` to make room for the scroll hint; hide the
   hint instead. If the operator later wants the scroll hint visible
   beside a long working title, that is a separate change.
4. No change to the white rule colour, footer fields, or iTerm2 status
   bar; no redesign of focused/routing question menus, the queue panel,
   calibration frames, or `LineInput`.
5. No change to the existing footer/context-colouring work on
   `feat/pax-hud-footer-style`.

## 4. Current Findings

### 4.1 `Working …` is already left-aligned; Penny does not centre it

- Upstream `LivePrompt._working_title` builds the title from
  `head = "─ Working "` (or `"─ Interrupting "`) and returns it from
  column 0; it has no centring or padding
  (`pydantic_ai_pax/ui/prompt/live_prompt.py:1352-1369`). The child
  `_working_title_candidates` only selects text (`:1384-1403`).
- The launcher wrapper `_working_title` (`penny-pax-launch.py:3058-3074`)
  re-colours the rule and glyph; it preserves the left alignment and only
  rewrites the `─ Working ` head (not `─ Interrupting `). No Penny plugin
  repositions it.
- Consequence: the top-rule scroll hint only has to avoid the **left**
  title. At 80 columns with a draft, `_working_title` can select a
  candidate nearly filling the width, so the scroll hint may legitimately
  reduce to `↓` or be hidden; it must not overwrite title cells.

### 4.2 Stock composer layout, hint row, and `input_changed()`

- `LivePrompt.frame()` appends composer rows (top rule, draft rows,
  completion popup, bottom rule), then pinned row, footer, and finally
  inserts the hint row before the footer only when
  `len(rows) < height - 2 and (input_changed() or questions.menu is not None)` (`live_prompt.py:1248-1258`); the insertion is `:1256-1257`.
- `input_changed()` means **input settings differ from defaults**, not
  “the user typed” (`ui/prompt/terminal.py:206-212`). With stock defaults
  Pax shows no hint row at all until a question waits; the operator sees
  the legend today because their `keyboard_labels='mac'` differs from the
  default `'neutral'` (`config/__init__.py:193-196`).
- `LivePrompt.input_hint()` produces the long prose legend joined with
  `" - "` and varies by state (editing / questions / queued / default)
  (`live_prompt.py:1429-1454`). `describe_send_route(self.send_route())`
  supplies the dynamic route verb: `send`, `after turn`, `next checkpoint`,
  `save queued edit`, or a question hint (`SendRoute` has no `queue`
  value; `input_setup.py:11-29`).
- `input_hint(width=w)` applies `fit_hints`, which keeps leading fragments
  and drops trailing ones first (`control_hints.py:139-147`) — the
  opposite of the desired drop order. The compact helper must therefore
  call `self.input_hint()` with no width, split on `" - "`, and do its own
  fitting.
- `LivePrompt._bottom_rule()` returns `muted + status + dashes` (or the
  shell-mode label with its own text) (`live_prompt.py:1298-1350`). The
  Penny launcher wraps it to repaint the rule bold white
  (`penny-pax-launch.py:3076-3104`).
- Launcher helpers: `_bottom_bar_with_hint` (`:1299-1316`) currently
  accepts when `len(status) + len(hint) + 3 <= width` (which yields only
  **1** dash of gap) and its fallback emits a trailing space after
  `status`; `_take_hint_rows` (`:1322-1330`) removes rows by plain-text
  match and returns `False` for an empty hint; `_replace_bottom_rule`
  (`:1333-1343`) is unused and is removed by this plan once
  `_bottom_bar_with_hint` is wired in. None are wired into
  `_patch_live_prompt` today.
- Existing launcher tests live in
  `tests/unit/scripts_tests/test_pax_penny_pax_assets.py`:
  `test_launcher_bottom_bar_floats_hint_right` (`:205-227`),
  `test_launcher_takes_hint_row_out_of_frame` (`:230-241`),
  `test_launcher_live_prompt_keeps_stock_hint_text` (`:244-256`), and
  `test_launcher_live_prompt_bottom_rule_is_bold_white` (`:259-296`).
  The last uses a fake `Prompt` with only `_bottom_rule` and expects the
  byte-identical white rule, so the wrapper must guard missing hint APIs.

### 4.3 Scroll hint placement today

- Upstream `_show_scrolled_hint` (`prompt_surface.py:722-736`) finds every
  pinned row equal to `"─" * width`, picks the **last** one, paints a muted
  reverse-video `scrolled_hint` at its right edge, and returns `y < top` to
  indicate it covered a transcript row.
- Its only caller is `PromptSurface._paint_inner` (`:564-566`), after the
  inline/compact early return (`:538-539`). The inline/compact path never
  shows a scroll hint; the real fallback surfaces are full-screen frames
  with pinned frames that have no composer rule (`LineInput`,
  focused/routing menus only when they take over the frame, queue panel,
  calibration).
- `scrolled_hint` already has a width cascade:
  `' ↓ more below · <key> '`, `' ↓ <key> '`, `' ↓ <label> '`,
  `' ↓ more below '`, `' ↓ '` (`control_hints.py:150-162`), all padded
  with leading and trailing spaces.
- The launcher's `_patch_prompt_surface` (`penny-pax-launch.py:3169-3192`)
  re-paints it in the rule style with no reverse video. Once the bottom
  rule embeds key hints it is no longer all `─`, so the “last all-dash
  rule” lookup is no longer reliable: if the top rule is bare it may
  accidentally pick the top rule, and if the top rule carries a title it
  finds no rule and paints over the last transcript row (`y = top - 1`).
  Placement must become explicit.

## 4.5 Requirements

Mirror of the frontmatter declaration (frontmatter is authoritative):

- `REQ-PAXHINTS-001` — short key-hint form for all widths, derived from
  stock `input_hint()` state fragments.
- `REQ-PAXHINTS-002` — bottom-rule embedding via updated
  `_bottom_bar_with_hint`, stock hint row removed outside shell mode,
  shell mode unchanged.
- `REQ-PAXHINTS-003` — scroll hint pinned to a validated top rule, same
  last cell, fitted beside left-aligned title, transcript fallback kept.
- `REQ-PAXHINTS-004` — collision/priority rules, closed bindable-label
  coverage, and `PENNY_PROMPT_HINTS=0` rollback.
- `REQ-PAXHINTS-005` — unit coverage, README, index regeneration, publish
  and live check.

## 5. Implementation Phases

### Phase 1: Compact hint form and bottom-rule embedding

**Goal:** Replace the separate stock hint row with the compact key legend
embedded at the right of the bottom rule, in every non-shell composer
frame.

**Tasks:**

1. **Compact helper contract** (one pure helper, e.g.
   `_compact_hints(self, module) -> list[str]`):

   - Read `raw = self.input_hint()` **without width** (stock state
     selection, order, verbs, and `/input` presence stay upstream's).
   - Split on `" - "` into fragments.
   - Remove the default delivery fragment only: discard a fragment whose
     entire text equals `f"{self.key_label('queue')} Delivery"` (computed
     from the current binding, so `F4 Delivery`, `Alt+Q Delivery`, etc.
     are omitted). Do not suffix-match `Delivery`; the queued-state
     fragment `F4 Queue: Edit / Remove / Steer / Delivery` is preserved.
   - Transform each remaining fragment:
     - If it begins with a recognised key label followed by `": "`,
       render `{short(label)} {rest}` (colon dropped; `rest` kept verbatim
       — e.g. `Return: send` → `⏎ send`, `Enter: Save/requeue` →
       `⏎ Save/requeue`, `Return: after turn` → `⏎ after turn`).
     - Else if it begins with a recognised key label followed by a space
       (e.g. `Shift+Return newline`), render `{short(label)} {rest}`.
     - Else keep the fragment verbatim (`/input`, `Clear to remove`,
       `a Answer`, `Esc cancel`, `F2 choices`, `Alt+Q Delivery` when it
       appears in a non-default state after exact removal, …).
   - Join the transformed fragments with `" · "`.

   **Ordered whole-label shortening table** (longest-first, applied to
   the label token only; the recognised set is the ordered table's keys:
   the closed bindable set in `config/input_bindings.py` plus control-hint
   labels such as `Ctrl+Enter`/`Ctrl+Return` and `Esc`):

   | Label(s) | Short form |
   |---|---|
   | `Alt+Shift+Enter`, `Option+Shift+Return`, `Alt+Shift+Return`, `Option+Shift+Enter` | `⌥⇧⏎` |
   | `Shift+Return`, `Shift+Enter` | `⇧⏎` |
   | `Alt+Return`, `Alt+Enter`, `Option+Return`, `Option+Enter` | `⌥⏎` |
   | `Ctrl+Enter`, `Ctrl+Return` (incl. `ctrl-enter` from the launcher's control-hint patch) | `⌃⏎` |
   | `Return`, `Enter` | `⏎` |
   | `Ctrl+J`, `Ctrl+S`, `Ctrl+T` (general `Ctrl+` prefix) | `⌃J`, `⌃S`, `⌃T` |
   | `F2`, `F3`, `F4`, `Esc`, `Super+…`/`Win+…`/`Cmd+…` compounds | verbatim |

   Any label not in the table stays verbatim (forward-compatible). Use
   `module.visible_length` for all widths and drawing, never `len`.

   **State examples** (with mac-style labels; tests parameterise the
   closed binding set rather than arbitrary strings):

   - default: `⏎ send · ⇧⏎ newline · /input`; other stock routes give
     `⏎ after turn · ⇧⏎ newline · /input`,
     `⏎ next checkpoint · ⇧⏎ newline · /input`, and
     `⏎ save queued edit · ⇧⏎ newline · /input` (the editing branch uses
     `⏎ Save/requeue` instead).
   - editing: `⏎ Save/requeue · Esc Stop editing · ⌥⏎ Steer/send · Clear to remove`.
   - queued: `F4 Queue: Edit / Remove / Steer / Delivery · ⇧⏎ newline · /input setup`.
   - pending question: `⏎ answer or follow-up · F2 choices · ⇧⏎ newline`
     (the action word comes from stock `questions.hints`).
   - focused question menu while the composer still renders (menu rows
     fit): `⏎ choose · F2 composer · ⇧⏎ newline`.
   - routing question menu while the composer still renders:
     `a Answer · q Follow-up · r Remember · Esc cancel`.
   - focused/routing question rows take over the whole frame only when
     `len(rows) > height - 6 - (self._editing is not None)`
     (`input_control_frame` early return); the queue panel and
     calibration also replace the composer. Only then are there no bottom
     legend and no top scroll hint, and those rows are untouched.
   - shell mode: no embedding and no hint-row removal (see task 4).

2. **Bottom rule layout** (update `_bottom_bar_with_hint` and call it from
   the `_bottom_rule` wrapper, non-shell mode):

   - Derive the plain `status` from the stock row produced by
     `original_bottom(...)`: strip the leading `muted` SGR prefix and
     trailing `reset`, take the plain text minus its trailing `─` run
     (preserving stock truncation). Do not re-call `steering_status`.
   - Layout, measured with `visible_length`: let
     `left = f"{status} " if status else ""` (no leading blank cell when
     the idle frame has no steering status — `steering_status()` returns
     `''`). Draw `{rule}{left}{rule}{'─' * gap}{reset} {muted}{hint}{reset}`
     where
     `gap = width - visible_length(left) - visible_length(hint) - 1`.
     Accept only when `gap >= 3` (gate:
     `visible_length(left) + visible_length(hint) + 4 <= width`; for a
     non-empty status this is `status + hint + 5`, for empty status
     `hint + 4`). The hint ends in column `width - 1`.
   - Fitting: start with the compact fragment list. Drop fragments
     right-to-left from the displayed list, **except** a fragment
     starting with `/input`, which is always dropped last; never truncate
     a fragment or key token. Recompute `gap` after each drop; at the
     first fitting list, draw it. If no fragments remain, draw the plain
     rule byte-identically to today's white-rule fallback:
     `{rule}{status}{'─' * max(0, width - visible_length(status))}{reset}`
     (no extra space after status, no second rule SGR).
   - Expected strings with status `Steering at next checkpoint: 1`
     (30 cells) and the default legend:
     - 120 / 80 / 63 columns: full `⏎ send · ⇧⏎ newline · /input`
       (needs 30 + 28 + 5 = 63).
     - 60 / 50 columns: `⏎ send · /input` (drop `newline`; 15 cells;
       needs 30 + 15 + 5 = 50).
     - 49 / 41 columns: `/input` (drop `send`; needs 30 + 6 + 5 = 41).
     - 40 columns: plain rule.
   - Empty-status (idle) frames, default legend:
     - 40 / 32 columns: full legend (needs 28 + 4 = 32).
     - 31 / 19 columns: `⏎ send · /input` (needs 15 + 4 = 19).
     - 18 / 10 columns: `/input` (needs 6 + 4 = 10).
     - 9 columns: plain rule.
   - Guards: if `self` lacks `input_hint` (existing minimal test fake), or
     hints are disabled, return the existing white-recolored stock row
     unchanged. Keep the shell-mode path (`shell_mode=True`) on the stock
     rule with no embedding.

3. **Remove the stock hint row** in the `frame` patch:

   - Compute the stock insertion: `stock_hint = self.input_hint(width=width)`
     when `input_changed() or questions.menu is not None` (guarded by
     `getattr`); remove the row matching `muted + stock_hint + reset` via
     `_take_hint_rows`, or the empty styled row at the insertion slot
     when `stock_hint == ''`.
   - Skip both row removal and bottom embedding when the draft is in
     shell mode (`_shell_prefix(self.buffer.text)` / `!`/`!!` marker), so
     shell mode is literally unchanged (its stock rule and any stock hint
     row stay).
   - Other frame chrome (rule recolour, markers, pets, titles) is
     unchanged.

4. **Kill switch** `PENNY_PROMPT_HINTS` via a per-render helper
   `_prompt_hints_enabled()` → `os.environ.get("PENNY_PROMPT_HINTS") != "0"`
   (matching `_task_attribution_enabled` conventions). `_patch_live_prompt`
   and `_patch_prompt_surface` stay installed under `PENNY_COLOURS`;
   when disabled:

   - `_bottom_rule`: white recolor still applied, no embedded legend;
   - `frame`: titles/markers/pets still processed, stock hint row not
     removed;
   - `_patch_prompt_surface`: existing launcher placement/style (rule
     colour, no reverse video, last all-dash rule), not upstream's muted
     reverse-video look.

5. **Cleanup and comments:** update the launcher's `_patch_live_prompt`
   docstring (currently says “The input hint stays stock Pax…”), remove
   the now-dead `_replace_bottom_rule` helper and its test, and add
   `# Implements: REQ-PAXHINTS-001, REQ-PAXHINTS-002, REQ-PAXHINTS-003, REQ-PAXHINTS-004` near the helpers. Update `.pax/home-assets/pax/README.md`
   rows 97 (`ui.prompt.live_prompt`) and 99 (`ui.prompt.prompt_surface`)
   in this phase so code and README land together.

**Exit criteria:** The bottom rule shows the compact legend with the
correct dynamic verb at 60/80/120 columns and the plain rule at 40,
including empty-status frames; no separate hint row appears in non-shell
mode; shell mode is byte-for-byte unchanged; focused/routing menu rows
keep their own rendering and compact into the composer legend when the
composer still renders, while queue-panel/calibration and focused/routing
overflow paths are untouched; tests cover the helper, drop ladder, status
extraction, shell mode, and kill switch.

#### Integration Contract

- **Triggered from:** Pax launches via `~/.local/bin/penny-pax-launch.py`;
  `PATCHES` installs `_patch_live_prompt` on
  `pydantic_ai_pax.ui.prompt.live_prompt`, whose `LivePrompt.frame()` calls
  `_bottom_rule` and inserts/removes the hint row on every repaint.
- **Returns to / updates:** the rendered row tuples returned by
  `LivePrompt.frame()` and painted by `PromptSurface.paint`; no persisted
  state or files are written.
- **Demonstrable by:**
  `uv run pytest tests/unit/scripts_tests/test_pax_penny_pax_assets.py -q --no-cov`
  plus a fresh Pax launch showing the compact legend in the bottom rule
  and no separate hint row.
- **Rollback signal:** set `PENNY_PROMPT_HINTS=0` and confirm the stock
  hint row and existing launcher scroll placement return; automated
  signal is the kill-switch test and a screenshot diff of the prompt
  frame at 80 columns.
- **Observability added:** none in OTel (local terminal chrome); the
  verification surface is the unit-test frame output and the live
  session check.
- **Fulfils**: REQ-PAXHINTS-001, REQ-PAXHINTS-002, REQ-PAXHINTS-004.

### Phase 2: Pin the scroll hint to the top rule

**Goal:** Make the scroll hint deterministic and collision-free.

**Tasks:**

1. Update `_patch_prompt_surface`'s `_show_scrolled_hint` replacement:
   - **Locate the composer top rule** in pinned rows (`top` is the first
     pinned row in `ScreenBuffer` coordinates): scan upward from
     `frame.height - 1` down to `top + 1` for a draft-marker row whose
     plain `row_text(y)` starts with `❯ `, `! `, or `!! ` **and** whose
     predecessor satisfies `y - 1 >= top` and
     `row_text(y - 1).startswith("─")`. Use the lowest such pair
     (`rule_y = y - 1`). This avoids matching a task-panel row such as
     `! 1 undelivered task report` above the composer and handles
     multi-row drafts. Do not use a “first rule-shaped row above the
     footer” fallback; there is no footer input to this function.
   - If the composer rule is cropped by `_fit` (`y - 1 < top`) or no
     validated pair exists (rule-less `LineInput`, focused/routing menu
     only when it takes over the frame, queue panel, calibration), use the
     existing transcript fallback: paint on `y = top - 1` and return
     `True` when a hint was painted (`False` when none fits / width is too
     small).
   - **Fit beside the left title** when the composer top rule is found:
     - `plain = frame.row_text(rule_y)`; `title_len = visible_length(plain.rstrip("─").rstrip())`
       (0 for a bare rule).
     - Reserve a 2-cell gap plus the leading separator space before the
       hint: `max_hint = width - title_len - 3`. If `max_hint < 1`, paint
       nothing and return `False`.
     - Choose the variant via `scrolled_hint(width=max_hint + 2, keyboard=keyboard)`
       (its padded strings are `" " + text + " "`), then `.strip()` it.
       If empty, paint nothing and return `False`.
     - Paint `block = " " + trimmed` at
       `x = width - visible_length(trimmed) - 1`, so the last glyph sits
       in column `width - 1` (same last cell as the bottom hint) and the
       gap after the title is at least 2 cells. Use the existing
       launcher `_rule_style` weight with no reverse video (today's
       launcher look; shell-mode top rule keeps its shell colour while
       the hint remains rule-white, as today).
     - The hint is suppressed rather than resizing/trimming the title.
       With an 80-column frame and a nearly full `Working …` title, the
       expected result is `↓` or nothing; tests pin the boundary.
   - Return `False` when the hint lands on the pinned composer top rule
     (so `_hint_on_transcript` stays `False` for URL hit-testing); return
     `y < top` only for the transcript fallback. If a composer rule
     exists but no variant fits, paint nothing and return `False` (never
     fall through to the transcript).
2. Keep the bottom legend and scroll hint on different rows only: top
   rule for scroll, bottom rule for key legend; both end in column
   `width - 1` so they line up as a vertical column when both are
   visible.
3. Update the launcher docstring/README prompt-surface note for the new
   placement; leave the inline/compact path unchanged (it never called
   `_show_scrolled_hint`).

**Exit criteria:** Scrolling shows the hint on the top rule only, at the
same last cell as the bottom legend; long `Working …` titles shorten or
hide the scroll hint without overlap; rule-less full-screen frames
(`LineInput`, focused/routing menu overflow, queue panel, calibration)
use the transcript fallback and return `True` only when painted there; a
cropped top rule falls back safely; focused/routing menus that fit keep
the composer top rule and render the question-hint legend below.

#### Integration Contract

- **Triggered from:** `PromptSurface._paint_inner` calls the patched
  `pydantic_ai_pax.ui.prompt.prompt_surface._show_scrolled_hint(frame, top=bottom, keyboard=...)` on the full-screen paint path only (not the
  inline/compact path).
- **Returns to / updates:** the painted `ScreenBuffer` region on the
  composer top rule (and the `_hint_on_transcript` return value
  controlling transcript URL hit-testing); no persistent state.
- **Demonstrable by:** unit tests calling the patched
  `_show_scrolled_hint` with a fake frame at 40/50/60/80/120 columns,
  long titles, `! 1 undelivered task report` panel rows, cropped top
  rules, and rule-less frames; plus a live Pax session with output above
  the fold showing the scroll hint on the top rule only.
- **Rollback signal:** `PENNY_PROMPT_HINTS=0` restores the existing
  launcher last-all-dash-rule placement/style; automated signal is the
  top-rule placement test and a screenshot diff of a scrolled transcript.
- **Observability added:** none in OTel; frame rows and the return flag
  are asserted by tests.
- **Fulfils**: REQ-PAXHINTS-003, REQ-PAXHINTS-004.

### Phase 3: Docs, publish and live verification

**Goal:** Land the documented contract, publish the home assets, and
prove the live result.

**Tasks:**

1. Update `.pax/home-assets/pax/README.md` (`ui.prompt.live_prompt` and
   `ui.prompt.prompt_surface` rows): replace the “input hint stays stock
   Pax” note with the rendered bottom-rule short legend, top-rule
   scroll-hint contract, shell-mode no-op, and `PENNY_PROMPT_HINTS=0`
   rollback. (Phase 1 already updates the rows alongside the code; this
   phase verifies them against the final rendered strings.)
2. Extend `tests/unit/scripts_tests/test_pax_penny_pax_assets.py` with
   requirement markers (`@pytest.mark.req([...])`):
   - compact strings for default across all `SendRoute` values (`send`,
     `after-turn`, `next-checkpoint`, `save`), editing (`Esc Stop editing`,
     not `Esc to stop editing`), queued, pending/focused/routing/approval
     question states, and every binding in the closed bindable-label set
     plus control-hint labels (neutral/mac/pc), including exact
     `{queue_label} Delivery` omission and preserved queued `…/Delivery`
     fragment;
   - bottom-rule layout and drop ladder with the width table in Phase 1,
     boundary cases (gap `>= 3`, exact fit, status-truncation preserved,
     plain-rule fallback byte-identical to today's white rule);
   - stock hint row removal (`_take_hint_rows` including empty-hint
     case), guard for minimal fake `Prompt` without `input_hint`;
   - top-rule lookup: `! 1 undelivered task report` panel above
     composer, multi-row draft, cropped top rule, rule-less `LineInput`
     and queue/calibration frames, focused/routing overflow frames
     (transcript fallback), plus focused/routing menus that fit (composer
     visible with compacted question legend), title-collision boundary
     (80-column near-full title → `↓` or none), same-last-cell alignment,
     return flag `False` on top rule / `True` on transcript fallback /
     `False` when nothing fits;
   - shell mode no-op and `PENNY_PROMPT_HINTS=0` restore;
   - test harness: fake `ScreenBuffer` (`width`, `height`, `row_text`,
     `Rect`, `region().ansi` recorder), fake `scrolled_hint`, fake
     `prompt_surface` module, and `visible_length`/stub measurement (the
     repo venv has no `termflow`).
   - update/replace the existing tests named in §4.2: rename/replace
     `test_launcher_live_prompt_keeps_stock_hint_text` with the compact
     contract; update `test_launcher_bottom_bar_floats_hint_right` for
     `gap >= 3`; keep
     `test_launcher_live_prompt_bottom_rule_is_bold_white` passing via
     the missing-API guard; remove the `_replace_bottom_rule` test.
3. Run `ruff check` / `ruff format --check`, the targeted pytest file,
   the plan/requirement audits listed in §7, and
   `python scripts/publish_home_assets.py --check`; publish with
   `python scripts/publish_home_assets.py --publish` after the branch
   lands (coordinating with any concurrent session holding home-asset
   edits; publish only the launched asset files if the full publish
   would overwrite another session's newer drift).
4. Regenerate `docs/plans/PLAN_INDEX.md` and
   `docs/plans/EXECUTION_INDEX.md` when this plan is committed (draft
   plans belong in both indexes).
5. Live check in a fresh Pax session at 120 and 80 columns: typed and
   empty draft (empty steering status), long `Working …` title, scrolled
   output, pending question menu, focused/routing question menu (fit and
   overflow), queued/editing states, shell mode, and
   `PENNY_PROMPT_HINTS=0`.

**Exit criteria:** README matches the rendered contract; all targeted
tests pass; audits and indexes are clean; no unexpected home-asset drift;
live session matches the reference rendering in §1.

#### Integration Contract

- **Triggered from:** the documented publish command
  `python scripts/publish_home_assets.py --publish` and the next
  `~/.local/bin/penny-pax-launch.py` launch.
- **Returns to / updates:** home assets under `~/.config/pydantic-ai-pax/`
  and `~/.local/bin/penny-pax-launch.py`; README and test files in the
  repo; regenerated plan indexes.
- **Demonstrable by:** `python scripts/publish_home_assets.py --check`
  reports no drift, and a fresh Pax launch shows the §1 layout at 80 and
  120 columns.
- **Rollback signal:** `PENNY_PROMPT_HINTS=0`; git revert of the launcher
  commit restores the previous published assets.
- **Observability added:** none in OTel; publish report and live visual
  check are the evidence.
- **Fulfils**: REQ-PAXHINTS-005.

## 6. Required Code Changes

- [ ] `.pax/home-assets/pax/penny-pax-launch.py`
  - [ ] compact helper (`_compact_hints` or equivalent) using
    `input_hint()` without width; exact Delivery-fragment removal;
    ordered whole-label glyph table; closed bindable-label coverage;
    `visible_length` measurement
  - [ ] update `_bottom_bar_with_hint`: `left = f"{status} " if status else ""`, gate `visible_length(left) + hint + 4 <= width` /
    `gap >= 3`, byte-identical plain-rule fallback; wire into the
    `_bottom_rule` wrapper with plain-status extraction and minimal-fake
    guard
  - [ ] remove stock hint row in `frame` outside shell mode via
    `_take_hint_rows` (including empty-hint slot); leave shell mode
    untouched
  - [ ] `_patch_prompt_surface._show_scrolled_hint`: bottom-up validated
    top-rule lookup, title-fit formula `max_hint = width - title_len - 3`,
    `scrolled_hint(width=max_hint + 2)` + strip, same last cell,
    fallback/return semantics
  - [ ] `PENNY_PROMPT_HINTS=0` read per render via
    `_prompt_hints_enabled()`; only new hint behaviour disabled
  - [ ] remove unused `_replace_bottom_rule`; update
    `_patch_live_prompt` docstring; add
    `# Implements: REQ-PAXHINTS-001, REQ-PAXHINTS-002,     REQ-PAXHINTS-003, REQ-PAXHINTS-004`
- [ ] `.pax/home-assets/pax/README.md`
  - [ ] update `ui.prompt.live_prompt` and `ui.prompt.prompt_surface`
    rows; document `PENNY_PROMPT_HINTS=0`; remove the stock-hint
    sentence
- [ ] `tests/unit/scripts_tests/test_pax_penny_pax_assets.py`
  - [ ] new compact/bottom/top/lookup/shell/kill-switch tests with
    requirement markers; update the existing tests listed in §5
    Phase 3; fake frame/scrolled_hint/prompt_surface harness; no
    `termflow` import
- [ ] `docs/plans/PLAN_INDEX.md` and `docs/plans/EXECUTION_INDEX.md`
  - [ ] regenerate when this plan is committed (draft plans included)

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `uv run ruff check .pax/home-assets/pax/penny-pax-launch.py tests/unit/scripts_tests/test_pax_penny_pax_assets.py` | exit 0, no findings | command output |
| `uv run ruff format --check .pax/home-assets/pax/penny-pax-launch.py tests/unit/scripts_tests/test_pax_penny_pax_assets.py` | exit 0 | command output |
| `uv run pytest tests/unit/scripts_tests/test_pax_penny_pax_assets.py -q --no-cov` | all pass, including new composer-hint tests | command output |
| `python scripts/verify_plan_blocks.py docs/plans/2026-12-30-pax-composer-hints.md` | exit 0 | command output |
| `uv run mdformat --check docs/plans/2026-12-30-pax-composer-hints.md` | exit 0 | command output |
| `python scripts/audit_contract_requirements.py` | exit 0 (all three `**Fulfils**:` lines linked) | command output |
| `python scripts/audit_requirements.py --plans docs/plans --include-tests` | exit 0; REQ-PAXHINTS-001..005 marked in code/tests | command output |
| `python scripts/audit_doc_frontmatter.py` | exit 0 | command output |
| `python scripts/audit_plan_index.py` + `python scripts/regenerate_plan_index.py --check` + `python scripts/regenerate_execution_index.py --check` | exit 0 after index regeneration | command output |
| `python scripts/publish_home_assets.py --check` (pre/post publish) | only expected asset drift before, no drift after | publish report |
| Live Pax 120 and 80 columns: typed/empty draft, long `Working …` title, scrolled output, pending/focused question menu, queued/editing, shell mode | short legend in bottom rule, scroll hint top rule only, same last cell, no extra hint row, no title/status overlap | screenshot / operator session |
| Live with `PENNY_PROMPT_HINTS=0` | stock hint row and existing launcher scroll placement return; titles/rules/pets still styled | screenshot / operator session |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Bottom-up marker lookup matches a panel/menu row or misses when the top rule is cropped by `_fit` | Medium | Require marker prefix and `row_text(y - 1).startswith("─")` with `y - 1 >= top`; choose the lowest valid pair; fall back to transcript on any miss; tests include `! 1 undelivered task report`, multi-row draft, cropped top rule, and rule-less frames |
| Long `Working …` title leaves no room for the scroll hint at 80 columns | High (expected) | `max_hint = width - title_len - 3`; hint reduces to `↓` or is hidden; title is never trimmed; boundary tests pin the 80-column behavior |
| Embedded bottom hint changes stock scroll-hint detection | High if unhandled | Explicit top-rule lookup (Phase 2) removes dependence on `"─" * width`; kill switch restores today's behavior |
| Fit math off-by-one across glyphs/padding | Medium | Single formula using `visible_length`: bottom `left = status + " "` (or empty) and `gap = width - visible_length(left) - hint - 1` with `gap >= 3`; top `max_hint = width - title_len - 3`, `scrolled_hint(width=max_hint + 2)` + strip, paint at `width - visible_length(trimmed) - 1`; boundary tests at exact fit including empty status |
| Non-default bindings or future labels break the shortening table | Low–Medium | Whole-label longest-first table for the closed bindable-label set plus control-hint labels (`Ctrl+Enter`, `Esc`); unknown labels verbatim; tests over neutral/mac/pc; all four glyphs are width 1 under wcswidth (`⏎ ⇧ ⌃ ⌥` are not previously used in Pax terminal chrome — font support belongs to the operator's terminal) |
| Minimal test fake or missing hint APIs raise in the wrapper | Medium | Guard `getattr` on `input_hint`/frame fields; existing white-rule test must pass unchanged via the guard; add explicit test for the minimal fake |
| Concurrent Pax session edits/publishes the same launcher assets in `main` | Medium | Rebase on latest `main`/`feat/pax-hud-footer-style`; publish only asset files that differ from this branch when another session has newer drift; coordinate before publishing |
| `PENNY_PROMPT_HINTS=0` still alters layout through the existing white-rule patch | Low | Kill switch read per render disables only row removal, bottom embedding and top-rule placement/title-fit; tests assert white rule, title, markers, pets remain and stock hint row/placement return |

## 9. Decision Rule

This plan is “done enough” when the compact key legend is embedded in
the bottom rule ending in the same last cell as a top-rule-only scroll
hint, the separate hint row is gone outside shell mode, `Working …` stays
left-aligned and never overlaps the scroll hint at 80 columns, focused/
routing question, queue-panel, calibration and shell surfaces are
unchanged, `PENNY_PROMPT_HINTS=0` restores stock hint rendering, and the
targeted tests, audits, index regeneration and live check pass. If scope
pressure forces a cut, keep Phase 1 and Phase 2's top-rule
placement/alignment/return tests and defer only README polish and extra
live-state matrix coverage — do not ship the bottom embedding without the
top-rule collision guard.
