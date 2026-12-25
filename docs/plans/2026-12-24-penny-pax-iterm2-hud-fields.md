---
status: complete
role: implementation
kind: plan
date: 2026-12-24
last_reviewed: 2026-12-24
superseded_by:
blocks_on: []
topic: pax-adoption
authorization: authorized
title: "Penny Pax iTerm2 HUD field system: settings, attention-first display, and expanded HUD data"
requirements:
  - id: REQ-ITERM2HUD-001
    title: "Stable HUD field-code registry with validated hud_fields setting, presets, and an iTerm2 field override knob"
  - id: REQ-ITERM2HUD-002
    title: "Attention-first HUD: blocker detail/count, waiting duration, turn/idle age, and unread indicator"
  - id: REQ-ITERM2HUD-003
    title: "Cross-tab attention aggregation with live-session filtering and a popover listing blocked sessions"
  - id: REQ-ITERM2HUD-004
    title: "Live tool tracking: current tool and elapsed time, turn tool count, and error count"
  - id: REQ-ITERM2HUD-005
    title: "Plan shape and running delegated-task/subagent summary"
  - id: REQ-ITERM2HUD-006
    title: "Richer git state and host/SSH identity in the HUD"
  - id: REQ-ITERM2HUD-007
    title: "Cached fleet/pool/MCP health summary with async probes and tolerant fallbacks"
  - id: REQ-ITERM2HUD-008
    title: "Popover detail, width-adaptive rendering, field-selection settings, and updated setup documentation"
  - id: REQ-ITERM2HUD-009
    title: "Unit, helper, and opt-in live iTerm2 verification for the selected V1 HUD fields"
---

# Penny Pax iTerm2 HUD field system

**Date:** 2026-12-24
**Status:** Active — operator approved 2026-12-24; first five-agent round returned REVISE, final revised round returned READY from all five
**Scope:** `.pax/home-assets/pax/plugins/iterm2.py`,
`.pax/home-assets/pax/iterm2/` (`helper.py`, new `fields.json`; `setup.sh`
remains unchanged), `.pax/home-assets/pax/README.md`, and tests under
`tests/unit/scripts_tests/`. No Pax core or Mahavishnu application-code changes
are required.

## 1. Outcome

The existing iTerm2 integration registers a `Pax` status-bar component, colours
the OSC 21337 tab-status dot from Pax state and the active tool, updates
`user.pax_*` variables, bounces the Dock while approval/question waits are open,
and serves `/peek` panes. Its status-bar HUD currently shows a fixed set —
state, elapsed time, model, branch, plan count — much of which duplicates Pax's
TUI footer or tab title. Commit `ba6195e3e` deliberately dropped the iTerm2
badge; the current plugin has `Iterm2Settings` fields `dot_color`, `attention`,
`hud` and no `tab_color` or `badge` setting.

When this plan ships:

- The operator can choose which HUD field codes are visible through Pax plugin
  settings (`hud_fields`, presets, per-field rows) and an iTerm2 component knob.
- The HUD renders an **attention-first** compact line, with full details in the
  click popover. Default visible fields are compact:
  `10, 11, 12, 13, 14, 20, 31, 40`.
- All 15 selected V1 data codes are available: `10, 11, 12, 13, 14, 16, 20, 22, 31, 32, 40, 62, 63, 64, 70`.
- Presentation behaviours retained: `80` (component knob), `81` (popover), `82`
  (width-adaptive variants), `84` (leave tab title to Pax), `85` (state/tool dot
  colour semantics). `83` (badge alternatives) is **deferred/dropped** because
  the badge feature was deliberately removed in `ba6195e3e`.

Explicitly deferred pending verification or plumbing: `35`, `53`, `54`, `61`,
`66`; `83` is deferred/dropped with the removed badge. Explicitly rejected:
`15`, `21`, `23–27`, `30`, `33`, `34`, `36`, `41–46`, `50–52`, `55–57`, `60`,
`65`, `67`, `71–77`. The complete defined-code disposition is in §5.

Success is: with a restarted Pax session in iTerm2, the status-bar line shows
only the selected fields; attention mode replaces the normal line while
blocked; the popover shows full detail; the settings menu and iTerm2 component
knob control visibility; existing legacy helper tests still pass through a
compatibility path; new tests cover every selected data source; and slow or
network work never runs inside the status-bar RPC callback.

## 2. Goals

1. Introduce a data-only field registry (`fields.json`) shared by the Pax plugin
   and the iTerm2 helper, with a validated `hud_fields` setting, presets, and
   per-field settings-menu controls.
2. Make the HUD attention-first: blocked sessions show what they need and for
   how long; working sessions show turn/tool elapsed time; idle/session age is
   optional; unread state is reflected natively on the iTerm2 component.
3. Add the selected V1 data sources: wait details, tool tracking, plan shape,
   delegated-task summary, git state, host/SSH identity, cached fleet/pool/MCP
   health, and cross-tab attention aggregation.
4. Keep status-bar rendering pure and width-adaptive, and keep slow/network work
   out of the RPC path: background tasks, caches, short timeouts, last-good
   fallbacks, and explicit cancellation.
5. Preserve compatibility with the current plugin/helper while adding an
   explicit legacy HUD path for absent field selection; update README/install
   guidance; add unit tests isolated from iTerm2/network and a separate opt-in
   live check.

## 3. Non-Goals

1. Re-introducing rejected or deferred field codes, including inline transcript
   images, model-chain/reasoning-mode probing, Kit inbox coupling, Crackerjack
   gate probing, and any badge implementation (`83`) in V1.
2. Changing Pax's TUI footer or tab-title logic. Field `30` and `50` are omitted
   because Pax's terminal-status plugin already sets the tab title to the active
   plan step or conversation title.
3. Replacing `/peek` or the existing helper locking/socket architecture.
4. Renaming or removing the existing `dot_color` setting; introducing
   `tab_color`; or adding a new iTerm2 runtime/dependency. `fastmcp` and `httpx`
   are verified present in the Pax plugin interpreter; the helper venv keeps
   only `iterm2`.
5. Automating the operator's visible iTerm2 desktop in pytest. Live iTerm2 API
   checks are a separate, explicitly opt-in manual/scripted check.

## 4. Current Findings

- HEAD `ba6195e3e` ("drop iTerm2 badge") removed badge support. The current
  plugin `.pax/home-assets/pax/plugins/iterm2.py` has:
  - `Iterm2Settings` with `ConfigDict(extra="forbid", frozen=True, strict=True)`
    and fields `dot_color`, `attention`, `hud` (lines 114–120).
  - `_set_tab_indicator` (OSC 21337 `indicator=#RRGGBB`), `STATE_DOT_COLORS`,
    `TOOL_COLORS`, `_ToolTracker`/`_active_tools` tracking active tools, and
    `_set_colors("tab", "default")` only as a reset (lines 60–79, 154–200,
    264–320, 356, 490–520). There is no `tab_color`, `badge`, or `_set_badge`.
  - `STATE_VARS` currently holds `pax_state`, `pax_model`, `pax_branch`,
    `pax_dir`, `pax_title`, `pax_plan`, `pax_started`; helper `STATE_KEYS`
    mirrors it.
- Existing helper `hud_variants(state, model, branch, directory, title, plan, started)` takes seven positional arguments; `_fmt_elapsed` formats `12s`,
  `1m00`, `1h00`; existing golden tests in
  `tests/unit/scripts_tests/test_pax_iterm2_helper.py` assert
  `pax working · 12s · gpt-6.2-sol · main · plan 2/5` and `["pax idle"]`, and
  the helper test stub lacks `StringKnob`/recording `StatusBarComponent`
  methods. Those tests can remain valid through the explicit legacy path below.
- Helper lifecycle: `main()` calls `connection.run(True, _serve_connection, False)`, which blocks for the life of the connection and then runs `main()`'s
  existing `finally` before reconnecting. `_serve_connection` registers the
  status bar, starts the Unix server, and returns immediately; teardown (close
  server, cancel poller/unread tasks, reset `_connection`) belongs in
  `main()`'s `finally`, not in a new `_serve_connection` `finally` that would
  close the socket at connect time.
- Home assets manifest `.pax/home-assets/manifest.json` already has a
  `pax-iterm2` **tree** entry (`source: pax/iterm2`, target
  `~/.config/pydantic-ai-pax/iterm2`, excluding venv/socket/log/peek files), so
  adding `fields.json` under `pax/iterm2` is automatically included in the
  published tree. `scripts/publish_home_assets.py` exists with
  `--check` (default), `--dry-run`, and `--publish`. Other validation CLIs
  verified: `audit_doc_frontmatter.py --repo-root`, `audit_plan_citations.py --repo-root`, `verify_plan_blocks.py <plan>`, `audit_requirements.py --plans ... --include-tests`, `regenerate_plan_index.py --check`, and
  `crackerjack run -v -f`.
- Verified installed APIs (parent inspection, 2026-12-24):
  - `Plugin.settings_menu` and `Plugin.on_task_progress` exist;
    `TaskProgress`, `AskUserRequest`, `AskUserResponse` are exported from
    `pydantic_ai_pax.plugins`.
  - `AskUserRequestedEvent` and `AskUserAnsweredEvent` are in
    `pydantic_ai_harness.ask_user`; `DeferredToolRequestsEvent` and
    `DeferredToolResultsEvent` are in `pydantic_ai`; `permission_requests` is
    in `pydantic_ai_harness.permissions`; `SIGNING_IN` is imported from
    `pydantic_ai_pax.plugins.sign_in` (as terminal_status does).
  - `TaskInfo`/`TaskCatalog.listing()` fields and `host.tasks is None` guard;
    `ToolReturnPart` has `outcome`, `retry`, `metadata`, `tool_call_id`.
  - iTerm2 `StatusBarComponent` / `StatusBarRPC` / `Reference` /
    `async_set_unread_count` / `async_open_popover` exist;
    `StringKnob(name, placeholder, default_value, key)` and
    `CheckboxKnob(name, default_value, key)` are the verified knob shapes.
  - `fastmcp` and `httpx` are importable in the Pax interpreter.
  - `mahavishnu_pool_health` exists at `mahavishnu/mcp/tools/pool_tools.py:1761`;
    Mahavishnu and five of the six core components expose HTTP MCP endpoints
    (Bodai-Kit's MCP is stdio and health-only; its `/health` still participates
    in fleet health).
- Pax's default footer fields are `model`, `workspace`, `permissions`,
  `context`, `output`, `cost`, `activity`, `plugins`, `updates`, `live`,
  `queued` (`assistant_age` is declared but off by default). Pax's
  terminal-status plugin uses OSC 0 titles for plan step/conversation title.
  Related plan `docs/plans/2026-12-20-pax-constellation-layout.md` covers TUI
  layout/footer and is not superseded by this plugin-only HUD plan; no previous
  iTerm2/HUD plan was found in the index. Current worktrees include separate
  pool/fleet review branches; this plan consumes existing endpoints/MCP tools
  and changes no Mahavishnu code, so `blocks_on: []` is recorded after verifying
  `mahavishnu_pool_health` exists on main.
- Plan is currently untracked/draft and absent from `PLAN_INDEX.md`; index
  promotion happens after operator approval. The `req` pytest marker is
  declared in `pyproject.toml`. New test files must be verified as tracked
  (`git check-ignore`/`git ls-files`).

## 4.5 Requirements

| ID | Requirement |
|---|---|
| REQ-ITERM2HUD-001 | Stable field-code registry, validated `hud_fields`, presets/menu controls, and iTerm2 knob override |
| REQ-ITERM2HUD-002 | Attention-first HUD with blocker detail/count, waiting duration, turn/idle age, and unread indicator |
| REQ-ITERM2HUD-003 | Cross-tab attention aggregation with live-session filtering and popover session list |
| REQ-ITERM2HUD-004 | Live tool tracking: current tool elapsed, turn tool count, and error count |
| REQ-ITERM2HUD-005 | Plan shape and running task/subagent summary |
| REQ-ITERM2HUD-006 | Richer git state and host/SSH identity |
| REQ-ITERM2HUD-007 | Cached fleet/pool/MCP health summary and fallbacks |
| REQ-ITERM2HUD-008 | Popover detail, width-adaptive rendering, field-selection settings, and docs |
| REQ-ITERM2HUD-009 | Unit, helper, and opt-in live iTerm2 verification |

Implementation adds `# Implements: REQ-ITERM2HUD-NNN` markers in touched modules
and `@pytest.mark.req(["REQ-ITERM2HUD-NNN"])` on covering tests.

## 5. Field Contract

### Shared registry — `iterm2/fields.json` (new)

Versioned JSON loaded by the plugin (settings validation) and helper (knob
override/render selection), with built-in fallbacks in both for a missing file
or unknown `version` (log once and use fallback; do not fail plugin load):

```json
{
  "version": 1,
  "default_fields": ["10", "11", "12", "13", "14", "20", "31", "40"],
  "presets": {
    "standard": ["10", "11", "12", "13", "14", "20", "31", "40"],
    "minimal": ["10", "11", "13"],
    "attention": ["10", "11", "12", "13", "14", "16"],
    "fleet": ["40", "62", "63", "64", "70"],
    "none": []
  },
  "fields": [
    {"code": "10", "label": "Blocked on", "group": "attention", "order": 10},
    {"code": "11", "label": "Pending count", "group": "attention", "order": 11}
  ]
}
```

`fields` declares the selectable V1 data codes `10,11,12,13,14,16,20,22,31,32, 40,62,63,64,70`. Selection values outside this set are ignored with a debug log
by the helper and normalized on plugin load (filter unknown codes, dedupe,
warn; one bad setting value must never disable `/peek` or the dot). Code `12`
is a native iTerm2 indicator, not a text fragment. Rendering order is registry
order; default selection is the compact default above; presets are
`standard`, `minimal` (keeps attention `10,11,13`), `attention`, `fleet`, and
`none` (baseline state only).

### Complete field-code disposition (fresh-reader appendix)

Codes are two digits, category first. Codes not listed in a category (for
example `17–19`, `28–29`, `37–39`, `47–49`, `58–59`, `68–69`, `78–79`) are
unassigned/reserved and are not valid selections.

- **1x attention:** `10` blocked detail — selected; `11` pending count —
  selected; `12` native unread indicator — selected; `13` waiting duration —
  selected; `14` turn elapsed / idle age — selected; `15` queued prompt count /
  oldest wait — rejected; `16` cross-tab attention count — selected.
- **2x live activity:** `20` current tool + elapsed — selected; `21` current
  tool directory/open file — rejected; `22` turn tool count/errors — selected;
  `23` last shell exit/test result — rejected; `24` token speed/burn — rejected;
  `25` turn cost/tokens — rejected; `26` compaction pressure bar — rejected;
  `27` streaming/provider state — rejected.
- **3x plan/delegated:** `30` current plan step text — rejected; `31` plan shape
  — selected; `32` running tasks/subagents — selected; `33` background forks —
  rejected; `34` queued background jobs — rejected; `35` files changed this turn
  — deferred; `36` delegation health — rejected.
- **4x repo/git/PR:** `40` richer git state — selected; `41` worktree name/repo
  - branch — rejected; `42` working-tree stats — rejected; `43` open PR + CI —
    rejected; `44` last commit summary — rejected; `45` upstream divergence —
    rejected; `46` repo identity color — rejected.
- **5x session/model/config:** `50` conversation title — rejected; `51` session
  short ID — rejected; `52` session uptime — rejected; `53` model chain/fallback
  — deferred; `54` reasoning effort/thinking/fast — deferred; `55` permission
  mode badge — rejected; `56` trust marker — rejected; `57` active spinner —
  rejected.
- **6x Bodai/Kit/fleet:** `60` Kit callsign/presence — rejected; `61` Kit unread
  inbox — deferred; `62` fleet health — selected; `63` pool capacity — selected;
  `64` MCP connectivity — selected; `65` Akosha anomalies — rejected; `66`
  Crackerjack gate — deferred; `67` cron/launchd — rejected.
- **7x host/environment:** `70` host/SSH — selected; `71` clock — rejected;
  `72` terminal profile/label — rejected; `73` battery/power/network — rejected;
  `74` calendar event — rejected; `75` pet mood — rejected; `76` pomodoro —
  rejected; `77` weather/AQI — rejected.
- **8x presentation:** `80` component knobs — selected; `81` click popover —
  selected; `82` width-adaptive variants — selected; `83` badge alternatives —
  deferred/dropped (badge removed in `ba6195e3e`); `84` leave tab title to Pax
  — selected; `85` state/tool dot colour semantics — selected.

### Per-field contract

| Code | Display / wire format | Inputs | Source, refresh, and lifecycle | Acceptance / tests |
|---|---|---|---|---|
| baseline | `pax <state>` always shown while active; states `idle`, `working`, `approval`, `question`, `sign_in` (display `pax signing in`), `done`, `error` | `pax_state`, `pax_state_since`, `pax_pid`, `pax_started`, `pax_hud_fields` | Existing turn/session/wait lifecycle; add `sign_in` from `live.waiting_for == SIGNING_IN` and extend `STATE_DOT_COLORS` (same blue as approval/question); emit `pax_pid` = process id for helper liveness filtering | State-transition emissions; dot color per state/tool; sign_in label/color test |
| **10** | Blocked detail: `approval: shell`, `question: pick model`, `sign-in needed`; label itself names state | `pax_blocked` | Plugin wait-detail capability from `DeferredToolRequestsEvent` + `permission_requests`, `AskUserRequestedEvent`, `AskUserAnsweredEvent`/`DeferredToolResultsEvent` cleanup, and sign-in detection. Precedence approvals > questions > sign_in; multiple open items shown by count 11 and first label here | Fake-host event tests for approval/question/sign-in, resolution clearing, precedence, and text sanitization |
| **11** | Pending count display string: `1 approval`, `2 approvals`, `1 question`, `2 approvals, 1 question`; empty when none | `pax_blocked_count` (display-ready string) | Same wait tracker; pending count changes also re-trigger Dock attention once when a new blocker opens (`_last_blocked_count` tracked) | Singular/plural/combined tests; attention once per transition/new blocker |
| **12** | Native iTerm2 unread count on the component; never rendered as text | `pax_unread` (integer string; V1 = pending approvals + questions, plus sign_in as 1) | Helper background poller only (not statusbar RPC), gated on field `12`: while selected, call `component.async_set_unread_count(session_id, count)` wrapped in suppress for sessions carrying `pax_*` vars, clearing to 0 on resolution/reconnect; when `12` is deselected, clear unread to 0 and stop sync | Fake component records set/clear; deselected clears/stops sync; helper tests for foreign sessions untouched; opt-in live API check; completion-while-unfocused extension deferred until focus signal verified |
| **13** | Waiting duration while blocked: `waiting 3m00` using existing `_fmt_elapsed` style | `pax_blocked_since` | Set when first blocker opens; do not reset on approval↔question transitions; cleared on resolve; helper computes from epoch | Frozen-clock helper tests; approval→question does not reset duration |
| **14** | Working elapsed using `pax_started`; idle/done/error age using `pax_state_since` (cap idle at `24h+`); suppressed while `approval`/`question`/`sign_in`; format `12s`, `2m14`, `1h00` | `pax_started`, `pax_state_since` | Plugin sets epochs; helper computes per tick; legacy path omits idle age and keeps existing golden strings | Frozen-clock tests for working/idle/done/error and blocked suppression; no per-second variable chatter from Pax; existing legacy tests pass |
| **16** | Cross-tab count from helper: `1 pax needs input` / `2 pax need input`; popover lists session/tab names and wait ages; no click-to-focus | Helper cache from `user.pax_state`, `user.pax_blocked_since`/`pax_state_since`, `pax_pid` across live iTerm2 sessions | Helper poller (2s interval; started in `_serve_connection`, cancelled in `main()`'s `finally`) scans live sessions present in the app model; ignores sessions whose `pax_pid` process is not alive (injected liveness seam); excludes current session at render time via RPC `_session_id`; missing/unparsable timestamp or missing `pax_pid` shows `age unknown` but is still counted; sessions no longer in app model disappear; no arbitrary 3600s drop; cache cleared on disconnect | Fake-app tests for count, pluralization, exclusion, dead-pid ignore, unknown age, popover HTML escaping; reconnect/poller cancellation test |
| **20** | Current tool + elapsed: `shell 42s` | `pax_tool`, `pax_tool_started` | Reuse existing `_ToolTracker`/`_active_tools` (already tracks open calls by name/id for dot color); sanitize tool name; clear on turn end | Nested/parallel/orphan call tests; elapsed frozen-clock test; null-tool empty display |
| **22** | Turn tool count/errors: `7 tools (1 failed)` | `pax_tool_count`, `pax_tool_errors` | Tool tracker increments on call start; failure signal from verified `ToolReturnPart.outcome`/`retry` (or retry-prompt event) recorded in Phase 0/4 notes; if classification is verified unreliable, defer only the failed count and keep tool count | Fixture tests for success/failure/retry/orphan/parallel events; reset on new turn; parent/child count |
| **31** | Plan shape: `2/5 done (1 blocked)` and popover next/active step; `pax_plan` remains `done/total` | `pax_plan` (existing), `pax_plan_blocked`, `pax_plan_next` | Existing `_PlanTracker` plan items; helper formats shape; next/active label sanitized; tab title remains Pax's active-step title | Plan fixtures pending/in_progress/completed/blocked/cancelled/delete/all-cancelled; helper format/truncation tests |
| **32** | Running task/subagent summary: `1 task (Explore 1m20)` / `2 tasks running` | `pax_tasks_count`, `pax_tasks_label`, `pax_tasks_started` | `host.tasks.listing()` on task/session events plus throttled `TaskProgress` (update only count/label/start changes; ignore text deltas); convert `started_at` datetime to epoch; handle `host.tasks is None`/listing errors; background tasks handled | Listing fixtures for running/finished/background/None/error/datetime; throttle test; helper elapsed format |
| **40** | Git state token: `main*↑2↓1`, detached short SHA, `MERGING`/`REBASING`/`CHERRY-PICKING` | `pax_git` (display-ready sanitized string; existing `pax_branch` retained for popover) | Plugin async tracked task at session start/turn start/end/conversation change; `subprocess.run(..., timeout=...)` inside `asyncio.to_thread` (thread-side timeout); worktree-aware; no work in status RPC; keep last value on error | Temp-repo tests clean/dirty/ahead/behind/detached/merge/worktree/non-repo/timeout/cancel; sanitize test |
| **62** | Fleet health summary: `fleet 5/6` or first failure `akosha: fail`; detail in popover | `pax_fleet`, `pax_fleet_detail` | Plugin background probe of six core `/health` endpoints (Bodai-Kit included as health-only), env overrides from Penny's endpoint conventions; 60s cache; 1.5s per-probe timeout; gate on `fleet_probe` + `hud` + selected `62/63/64`; tracked/coalesced task cancelled on session end | Mocked HTTP tests all-ok/partial/timeout/last-good freshness; cancellation/gating tests; constants drift test against `penny.py` endpoint constants |
| **63** | Pool capacity summary: `pool 3 workers` / `pool degraded` | `pax_pool` | Plugin background bounded FastMCP call to `mahavishnu_pool_health` on `MAHAVISHNU_MCP_URL` (default `http://127.0.0.1:8680/mcp`); `fastmcp`/`httpx` verified importable; lazy import with fallback disabling 63/log; same cache/gating/lifecycle | Mock client payload/timeout/error/import-guard tests; cancellation/gating; no blocking RPC |
| **64** | MCP connectivity summary: `mcp 5/5` — five HTTP MCP endpoints; Bodai-Kit is stdio/health-only and `n/a` for MCP | `pax_mcp`, `pax_fleet_detail` | Plugin background bounded MCP initialize probes for the five HTTP core endpoints using Penny's endpoint/env conventions; same cache/gating/lifecycle; detail includes per-service status | Mocked success/failure/timeout counts; denominator 5 asserted; last-good test |
| **70** | Host/SSH identity: `les@laptop` or `ssh: devbox` | `pax_host` | Plugin reads hostname (`split(".")[0]`), user, `SSH_CONNECTION`/`SSH_TTY`; static; sanitize; fallback `unknown` | Env fixture tests local/SSH/missing hostname |

### Wire formats, sanitisation, and variable ownership

- **Sanitisation rule** for all free-text vars (`pax_blocked`, `pax_blocked_count`,
  `pax_plan_next`, `pax_tasks_label`, `pax_tool`, `pax_git`, `pax_host`,
  `pax_fleet_detail`): strip C0/C1 control characters and ESC, collapse runs of
  whitespace/newlines to one space, truncate to bounded lengths (blocked label
  40 chars with question text capped 24; task label 24; plan next 40; git 48;
  fleet detail JSON cap 2 KB). `_set_user_var` base64 already prevents escape
  injection; popover HTML must escape all values.
- **New/changed user variables** (add to both plugin `STATE_VARS` and helper
  `STATE_KEYS`, and clear in `_clear`):
  `pax_state`, `pax_state_since`, `pax_pid`, `pax_blocked_since`, `pax_blocked`,
  `pax_blocked_count`, `pax_unread`, `pax_tool`, `pax_tool_started`,
  `pax_tool_count`, `pax_tool_errors`, `pax_plan` (existing `done/total`),
  `pax_plan_blocked`, `pax_plan_next`, `pax_tasks_count`, `pax_tasks_label`,
  `pax_tasks_started`, `pax_git`, `pax_host`, `pax_fleet`, `pax_pool`,
  `pax_mcp`, `pax_fleet_detail`, `pax_hud_fields`; existing `pax_model`,
  `pax_branch`, `pax_dir`, `pax_title`, `pax_started` retained. `pax_pid` is
  `str(os.getpid())` from the plugin, used by the helper poller to ignore
  crashed sessions.
- **`pax_hud_fields` semantics:** plugin always emits comma-separated selected
  codes, or `"none"` for an empty selection. Helper: absent/`None`/empty string
  selects the **legacy renderer** (old plugin/unset Reference compatibility;
  Phase 0 verifies what iTerm2 passes for an unset Reference; existing golden
  tests use this path); `"none"` selects baseline-only; comma-separated valid
  codes use the new order; all-invalid codes log and fall back to baseline-only.
  No unknown code may disable `/peek` or dot colors.
- **Presence / popover contract (REQ-ITERM2HUD-008):**
  - Attention-first line: for `approval`/`question`/`sign_in`, render the
    blocking label from `10` + waiting from `13` first; suppress field `14`
    while blocked to avoid two unlabeled clocks. If 10 is absent/empty, show
    state + wait; otherwise show baseline state + `14` (if selected) + selected
    fields in registry order. Field `14` shows working elapsed from `pax_started`,
    or idle/done/error age from `pax_state_since` (cap idle display at `24h+`);
    legacy path omits idle age. Format groups with parentheses, not inner `·`
    (e.g. `7 tools (1 failed)`, `2/5 done (1 blocked)`); delimiter between
    top-level fragments remains `·`.
  - Width variants: pure `compose_hud(..., now, attention_count, session_id)`
    builds full → medium → short → baseline variants, dropping from lowest
    priority tier first (tier 1: baseline/attention; tier 2: current tool,
    plan, tasks; tier 3: git, fleet/pool/MCP, host; tier 4: auxiliary counts);
    preserve attention fragment and baseline state in every variant.
  - Existing helper signature `hud_variants(state, model, branch, directory, title, plan, started)` stays callable with its seven positional args for
    legacy compatibility and existing tests. New rendering is a separate
    pure helper (`compose_hud`) with explicit keyword inputs; helper tests get
    golden strings for default/selected/attention/width variants.
  - Popover (`81`): click opens `component.async_open_popover` with HTML-escaped
    detail in hierarchy: attention detail → state/wait age → activity →
    plan/tasks → repo → health → host → metadata; dynamic size from row count,
    no `<a href>` or focus-stealing; keep `_popover_html(values, *, state=...)`
    signature compatible; show probe age if stale; unread sync follows the
    field-12 selection rule above.
  - `82` width-adaptive always-on; `84` leave tab title to Pax; `85` keeps
    existing state/tool OSC 21337 dot-color semantics (extended with `sign_in`);
    `80` knob: `iterm2.StringKnob(name="Fields", placeholder="10,11,20,40", default_value="", key="fields")`. The knob is
    iTerm2 component-global (not session-scoped); non-empty valid knob overrides
    plugin `pax_hud_fields` for all sessions using the component; empty follows
    plugin selection; invalid knob values log and follow plugin selection.
  - Update component `exemplar`/`detailed_description` to the new compact line
    and "click for detail"; avoid a fixed huge popover size.
- **Settings contract (REQ-ITERM2HUD-001):** extend the existing strict model,
  preserving `dot_color` and dropping any badge fields:

```python
class Iterm2Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    dot_color: bool = True
    attention: bool = True
    hud: bool = True
    hud_fields: list[str] = Field(default_factory=lambda: list(DEFAULT_FIELDS))
    fleet_probe: bool = True
    fleet_probe_seconds: int = Field(default=60, ge=15, le=300)
```

- `hud_fields` is normalized tolerantly on load (filter to registry codes,
  dedupe, preserve registry order; invalid persisted entries log a warning
  and never block plugin load/`/peek`/dot). Menu writes use a custom
  `FieldSource`/`ModelFieldSource` mapping that coerces `"true"/"false"` and
  numeric strings to bool/int for the strict model; tests cover round-trip.
- Settings menu via `Plugin.settings_menu()`: boolean rows for `hud`,
  `dot_color`, `attention`, `fleet_probe`; choice row for `fleet_probe_seconds`;
  one boolean row per selectable field code (`field.10` … `field.70`) and
  preset rows (`standard`, `minimal`, `attention`, `fleet`, `none`), with
  `allow_custom=False` on bool/choice rows and a `note` showing preset
  effects; `hud_fields` remains the single stored source of truth (custom
  source maps row keys onto it). Settings changes publish `pax_hud_fields` on
  next session start/reload; `on_session_end` clears all STATE_VARS.

## 5.1 Implementation Phases

### Pre-implementation gate (Phase 0) — API and environment lock

**Goal:** Convert every interface assumption into a recorded, verified fact
before code changes.

**Tasks:**

- Record module:line citations in `## 11. Progress Notes` of this plan for:
  `Plugin.settings_menu`, `Plugin.on_task_progress`, `TaskProgress`,
  `AskUserRequestedEvent`/`AskUserAnsweredEvent`,
  `DeferredToolRequestsEvent`/`DeferredToolResultsEvent`, `permission_requests`,
  `SIGNING_IN`, `TaskInfo`/`TaskCatalog.listing()`, `ToolReturnPart.outcome`/
  `retry`, `StatusBarComponent`/`StringKnob`/`async_set_unread_count`/
  `async_open_popover`, the helper `iterm2` API, and what value iTerm2 passes
  for an unset `user.pax_hud_fields` Reference; confirm event error
  classification seam with a fixture.
- Confirm in the Pax interpreter: `fastmcp`, `httpx`, `pydantic_ai_pax.plugins.sign_in`
  imports; confirm `scripts/publish_home_assets.py --check` exists and checks
  `fields.json` content; confirm `regenerate_plan_index.py --check`,
  `audit_requirements.py --plans ... --include-tests`, and
  `verify_plan_blocks.py <plan>` flags; record exact audit command flags.
- Establish unit-test isolation rules: tests force `_iterm`/console state, stub
  `_ensure_helper`/`_ping_helper`/`_spawn_helper` and probe clients; no test
  spawns real helper/network/iTerm2. Live checks are a separate opt-in script or
  documented manual checklist.
- Confirm `git check-ignore`/`git ls-files` status for the new test paths and
  the existing `req` marker; confirm `mahavishnu_pool_health` and worktree
  overlap notes.

**Exit criteria:** API lock notes committed to the plan/progress record; every
named import/CLI verified or replaced with a documented fallback; test isolation
conventions agreed; no unknown blocking factual assumption remains.

#### Integration Contract

- **Triggered from:** start of Phase 1 implementation and the review-crew
  approval gate.
- **Returns to / updates:** `## 4. Current Findings`/progress notes in this plan
  and test layout decisions.
- **Demonstrable by:** a checklist in the implementation PR/notes with exact
  command output/module:line citations and a passing no-op unit test import of
  the plugin/helper stubs.
- **Rollback signal:** a named API/import fails or behaves differently from the
  plan; stop Phase 1 and revise the plan before coding.
- **Observability added:** recorded verification citations in the implementation
  notes; no runtime telemetry.
- **Fulfils:** REQ-ITERM2HUD-009.

### Phase 1 — Registry, settings, rendering scaffold, and helper/view foundations

**Goal:** Make field selection real without breaking current profiles or legacy
helper behavior.

**Tasks:**

- Add `.pax/home-assets/pax/iterm2/fields.json` (§5 schema) and loaders in plugin
  and helper with fallback/version handling; ensure the existing manifest tree
  publishes it and `fields.json` matches source under `--check`.
- Extend `Iterm2Settings` (`dot_color` preserved; add `hud_fields`,
  `fleet_probe`, `fleet_probe_seconds`; no badge); implement tolerant
  normalization, custom settings-menu rows/presets, coercion tests; publish
  `pax_hud_fields` on session start/settings changes.
- Add pure helper seams: field resolution from knob + `pax_hud_fields` +
  registry; `compose_hud(...)` with legacy `hud_variants(...)` path; knob
  `StringKnob` registration; update component exemplar/description; extend
  test stub with `StringKnob`, recording `StatusBarComponent`, and fake async
  registration.
- Add helper lifecycle teardown in `main()`'s existing `finally`: close
  `_server`, cancel poller/unread task, reset `_connection`, remove socket,
  then reconnect; keep `_serve_connection` returning after starting server and
  poller (never close the socket at connect time). Wrap teardown in
  `suppress(Exception)` and reset `_server`/poller globals to `None` because the
  connection loop has already stopped; ping-after-registration and
  disconnect/reconnect tests assert no closed-loop/pending-task warnings.
- Verify no real helper spawn/network/iTerm2 in unit tests via injection seam
  hooks and a guard test that fails if tests call `subprocess.Popen`, real
  `httpx.AsyncClient`, or `iterm2.Connection`; add a single-instance helper lock
  test in a temp `PENNY_ITERM2_DIR`.

**Exit criteria:** existing helper golden tests still pass through legacy path;
new registry/settings/renderer tests pass for selected codes, presets, invalid
settings, unknown codes/version, knob precedence, and legacy/none semantics;
stub can exercise StatusBarRPC/knob registration; plugin loads with existing
`dot_color` profiles; tests run under the Phase 0-verified interpreter/config
and include the no-real-subprocess/httpx/iterm2.Connection guard and the
single-instance helper lock test in a temp `PENNY_ITERM2_DIR`.

#### Integration Contract

- **Triggered from:** `Iterm2.on_session_start`/`settings_menu`,
  `helper._serve_connection` component registration, `/plugins configure iterm2`, and iTerm2's *Configure Status Bar*.
- **Returns to / updates:** persisted `Iterm2Settings`; `user.pax_hud_fields`
  plus existing variables; status-bar RPC output; helper server lifecycle.
- **Demonstrable by:** `uv run pytest tests/unit/scripts_tests/test_pax_iterm2_helper.py tests/unit/scripts_tests/test_pax_iterm2_plugin.py -q --no-cov` and a helper
  socket ping test in a temp `PENNY_ITERM2_DIR`.
- **Rollback signal:** plugin load fails on old settings, existing golden tests
  fail without explicit legacy path, or helper status-bar registration throws.
- **Observability added:** helper log for registry load/fallback/version and
  knob filtering; plugin debug log for normalized settings.
- **Fulfils:** REQ-ITERM2HUD-001, REQ-ITERM2HUD-008, REQ-ITERM2HUD-009.

### Phase 2 — Attention state, timers, unread indicator, and dot semantics

**Goal:** Make the HUD answer “does this tab need me?” first and keep dot/chrome
coherent.

**Tasks:**

- Extend wait/attention capability: record approval tool names (via
  `permission_requests`), question text (sanitized/capped), sign-in wait via
  `handled_session().waiting_for == SIGNING_IN`; add `sign_in` to `_state()` and
  `STATE_DOT_COLORS`; maintain `pax_blocked`, `pax_blocked_count`,
  `pax_blocked_since`, `pax_unread`; reset on answers/turn end/session end;
  trigger Dock attention once per state transition or new blocker count.
- Extend helper background poller (single module-level task, cancelled in
  `main()`'s `finally`) to sync `pax_unread` via `async_set_unread_count(session_id, count)` under `suppress(Exception)`, only while field `12` is selected and only
  for sessions with `pax_*`; when `12` is deselected clear unread to 0 and stop
  sync; clear on resolution; reconcile on reconnect; no unread work in
  status-bar RPC.
- Implement attention-first render variants and popover blocker details using
  `pax_blocked_since` and existing `_fmt_elapsed` format; ensure blocked line
  itself names state (`approval: shell`); add frozen-clock tests; no per-second
  variable emissions from plugin.

**Exit criteria:** fake-host event tests for approval/question/sign-in, combined
pending, attention re-trigger, and sanitization; helper tests for waiting/idle
formatting, field `14` suppression while blocked, attention precedence, unread
set/clear and deselected-stop-sync, session-filter safety, poller cancellation
and `main()` `finally` teardown; legacy `pax idle` test remains valid.

#### Integration Contract

- **Triggered from:** Pax run events in `Iterm2.get_capabilities()` and helper
  poller/connection lifecycle.
- **Returns to / updates:** `user.pax_state`/`pax_state_since`/`pax_blocked*`/
  `pax_unread`/`pax_started`; iTerm2 unread count, OSC 21337 dot, Dock
  attention, HUD popover.
- **Demonstrable by:** event fixture tests asserting exact `SetUserVar` and
  `RequestAttention` sequences, helper fake-component unread tests, and a
  temp-dir helper socket smoke test with no real iTerm2 mutation.
- **Rollback signal:** stuck unread, attention missing while blocked, dot color
  regression, or helper traceback after disconnect/reconnect.
- **Observability added:** helper log on unread sync transitions; existing dot
  and Dock attention remain observable in iTerm2.
- **Fulfils:** REQ-ITERM2HUD-002, REQ-ITERM2HUD-008.

### Phase 3 — Cross-tab attention aggregation

**Goal:** Surface other Pax sessions needing input without focus stealing or
stale-session false positives.

**Tasks:**

- Add helper poller (2s interval; started in `_serve_connection`, cancelled in
  `main()`'s `finally`) that reads `user.pax_state`, `pax_pid`, and blocker
  timestamps across live sessions from `iterm2.async_get_app(connection)`; cache
  live blocked sessions only; ignore sessions whose `pax_pid` process is not
  alive via an injected liveness seam; exclude current session at render time
  using RPC `_session_id`; sessions with missing/unparsable timestamps or
  missing `pax_pid` count with `age unknown` (no arbitrary 3600s drop); sessions
  no longer in the app model disappear; clear cache on disconnect/reconnect.
- Render `1 pax needs input` / `N pax need input` fragments and popover list
  with session/tab names and wait ages, HTML-escaped; no focus stealing;
  cap/label gracefully for many sessions.
- Make poller cancellation explicit and tested with fake app/session objects;
  confirm reconnect creates/cancels tasks cleanly.

**Exit criteria:** fake-app tests for count, singular/plural, current-session
exclusion, dead-pid ignore, unknown age, disappearance, popover escaping, and
reconnect cancellation; helper log records poller start/stop; no status-bar RPC
latency growth.

#### Integration Contract

- **Triggered from:** helper connection lifecycle in `_serve_connection`;
  status-bar RPC and click handler.
- **Returns to / updates:** in-memory attention cache and popover session list;
  HUD fragment from `16`; no writes to other sessions.
- **Demonstrable by:** helper fake-app tests and an opt-in scratch-session live
  check (two sessions with a temporary `pax_state=question`), documented
  separately from pytest.
- **Rollback signal:** RPC latency rises, poller errors in helper log, or click
  changes focus.
- **Observability added:** helper log poller start/stop and debug count changes.
- **Fulfils:** REQ-ITERM2HUD-003.

### Phase 4 — Live tool tracking, plan shape, and delegated tasks

**Goal:** Show current activity and plan/task progress with bounded strings.

**Tasks:**

- Extend existing `_ToolTracker`/`_active_tools`: emit `pax_tool`,
  `pax_tool_started`, `pax_tool_count`, `pax_tool_errors`; handle nested,
  parallel, and orphan calls by `tool_call_id`; classify failures from verified
  `ToolReturnPart.outcome`/`retry` or retry-prompt event per Phase 0; reset on
  turn start/end; keep tool dot color behavior.
- Extend plan tracker: keep `pax_plan` as `done/total`, add `pax_plan_blocked`
  count and sanitized `pax_plan_next`; handle cancelled/all-cancelled/delete;
  helper renders `2/5 done (1 blocked)` and popover next/active step; tab title
  remains untouched.
- Track tasks via `host.tasks.listing()` + throttled `TaskProgress`; convert
  `TaskInfo.started_at` datetime to epoch; emit count/label/start vars; ignore
  text deltas; handle `host.tasks is None`, listing errors, background tasks;
  clear on task completion/turn end.
- Add helper fragments/popover and golden tests for formats; no inner `·`.

**Exit criteria:** unit fixtures cover nested/parallel/orphan tool calls,
success/failure/retry classification (or documented limited failure count),
plan statuses, `host.tasks=None`/error/datetime/background/throttle; helper
formatting/elapsed tests pass; no per-delta variable update storm.

#### Integration Contract

- **Triggered from:** plugin capability event dispatchers and
  `Plugin.on_task_progress` in `Iterm2`; helper StatusBarRPC.
- **Returns to / updates:** new tool/plan/task `pax_*` user variables; HUD
  fragments and popover detail.
- **Demonstrable by:** fake-host event sequence tests asserting emitted vars
  after nested calls, plan update, and task listing/throttle; helper golden
  string tests.
- **Rollback signal:** counts never reset at turn end, plan shape disagrees with
  `_PlanTracker`, or streaming latency appears; disable affected capability
  return path.
- **Observability added:** plugin debug state snapshot on turn end (counts
  only); popover shows detail.
- **Fulfils:** REQ-ITERM2HUD-004, REQ-ITERM2HUD-005.

### Phase 5 — Git state, host identity, and cached fleet/pool/MCP health

**Goal:** Add repository/host context and a cached ecosystem summary without
blocking turns or duplicating probes per frame.

**Tasks:**

- Implement git state (`pax_git`) from local commands (status porcelain/branch,
  markers for merges/rebase/cherry-pick, worktree-aware) in a tracked/coalesced
  task using `subprocess.run(..., timeout=...)` inside `asyncio.to_thread`
  (thread-side timeout); refresh on session start, turn start/end, conversation
  change; keep last value on error; sanitize.
- Add `pax_host` from env/user/hostname.
- Implement fleet probe service in plugin background task, gated on
  `fleet_probe`, `hud`, and selected `62/63/64`:
  - `62`: six `/health` endpoints with the same defaults/env overrides as
    `penny.py` `CORE_COMPONENTS` (Bodai-Kit health-only included); copy endpoint
    constants into an iterm2-local helper and add a drift test comparing them
    with `pax/plugins/penny.py`; no cross-plugin import.
  - `63`: Mahavishnu `mahavishnu_pool_health` via lazy FastMCP client
    (`MAHAVISHNU_MCP_URL` default `http://127.0.0.1:8680/mcp`) with timeout and
    import guard fallback.
  - `64`: bounded MCP initialize probes for the five HTTP core MCP endpoints
    (`mcp 5/5`; Bodai-Kit stdio is `n/a`), using cached concurrent probes.
  - All probes: `asyncio.gather(..., return_exceptions=True)`, 1.5s per-probe
    timeout, `fleet_probe_seconds` cache, last-good values with age in popover,
    cancellation in `on_session_end`; never await in turn handlers; tests mock
    the probe/client seam and assert no per-session probe when disabled.
- Render `fleet 5/6`, `pool 3 workers` / `pool degraded`, `mcp 5/5` fragments
  and popover per-service detail with HTML escaping; default fields do not
  include 62–64/70, so they appear only when selected/enabled.

**Exit criteria:** temp-repo git tests clean/dirty/ahead/behind/detached/merge/
worktree/non-repo/timeout/cancel; env host/SSH tests; mocked HTTP/MCP tests all-ok/partial/
timeout/last-good/import guard/cancellation/gating; drift test for endpoint
constants; helper popover escaping/age tests.

#### Integration Contract

- **Triggered from:** plugin session/turn lifecycle and tracked probe/git tasks;
  helper StatusBarRPC/popover.
- **Returns to / updates:** `pax_git`, `pax_host`, `pax_fleet`, `pax_pool`,
  `pax_mcp`, `pax_fleet_detail`; in-memory caches only.
- **Demonstrable by:** pytest fixtures with temp git repos and mocked HTTP/MCP
  clients plus an opt-in local health smoke check (no writes to services).
- **Rollback signal:** turn-start latency increases, probe task tracebacks, or
  stale fleet values without age; disable probe via `fleet_probe=false` or
  deselect 62–64.
- **Observability added:** plugin log on probe completion/counts/elapsed (no
  secrets); popover shows probe age.
- **Fulfils:** REQ-ITERM2HUD-006, REQ-ITERM2HUD-007.

### Phase 6 — Documentation, verification, and rollout

**Goal:** Make the field system discoverable, prove it in the real tool, and
leave the plan/index consistent.

**Tasks:**

- Update `.pax/home-assets/pax/README.md` for: selected/rejected/deferred code
  list and dispositions; `dot_color`/OSC 21337 semantics (no badge); field
  settings/presets/knob; status-bar setup; helper lifecycle/troubleshooting;
  fleet probe privacy/gating (note `user.pax_*` values are local but readable
  by any iTerm2 API client, including host/dir/git/question text); legacy
  compatibility; opt-in live check. Confirm the existing `pax-iterm2` tree
  covers `fields.json`, run publish `--check`, publish only after reconciling
  unrelated home-asset drift, and verify deployed `iterm2/fields.json` matches
  source.
- Run validation matrix; verify new tests are tracked; add requirement markers.
- After operator approval, promote plan status to active, update `PLAN_INDEX.md`
  and `EXECUTION_INDEX.md` (per README maintenance rules; do not index while
  draft), then record the opt-in live iTerm2 check in plan progress notes.

**Exit criteria:** validation commands pass; README matches deployed files;
`fields.json` publish identity verified; operator restarted Pax and confirmed
status bar/popover/knob/attention/`/peek`; plan/index state updated after
approval.

#### Integration Contract

- **Triggered from:** operator publish/restart and `/plugins configure iterm2`;
  home-asset manifest `pax-iterm2` tree plus `pax-plugins` drop-in.
- **Returns to / updates:** `~/.config/pydantic-ai-pax/plugins/iterm2.py`,
  `~/.config/pydantic-ai-pax/iterm2/{helper.py,fields.json,setup.sh}`; README,
  tests, plan progress notes; plan indexes on approval.
- **Demonstrable by:** full test/lint/audit commands and recorded operator
  live-check result.
- **Rollback signal:** helper fails after publish, plugin fails to load, or
  status-bar component disappears; restore previous commit files and rerun
  helper ping.
- **Observability added:** helper log confirmation and plan progress notes.
- **Fulfils:** REQ-ITERM2HUD-008, REQ-ITERM2HUD-009.

## 6. Required Code Changes

- [ ] `.pax/home-assets/pax/iterm2/fields.json` — new versioned field registry
  (codes, labels, groups, order, compact defaults, presets including none).
- [ ] `.pax/home-assets/pax/plugins/iterm2.py` — registry loader/fallback;
  preserve `dot_color`, add `hud_fields`, `fleet_probe`,
  `fleet_probe_seconds`; settings menu coercion/presets; wait/tool/plan/task
  state; new `STATE_VARS` and `pax_hud_fields`; sign_in state/dot color;
  git/host/fleet producers; tracked/coalesced/cancelled tasks; `# Implements`
  markers.
- [ ] `.pax/home-assets/pax/iterm2/helper.py` — registry/knob parsing; legacy
  `hud_variants` path + pure `compose_hud`; attention-first/width variants;
  new Reference args; 2s poller for cross-tab attention and unread sync;
  teardown in `main()`'s `finally` (server close/poller cancel/connection
  reset/socket removal); extended popover with escaping/age; updated
  component exemplar/description.
- [ ] `.pax/home-assets/pax/README.md` — field codes, settings/knobs, dot
  semantics, setup, troubleshooting, deferred/rejected list.
- [ ] `.pax/home-assets/manifest.json` — verify existing `pax-iterm2` tree
  covers `fields.json` (no new entry needed unless tree changes); record
  publish-check evidence in tests/notes.
- [ ] `tests/unit/scripts_tests/test_pax_iterm2_helper.py` — extend stub with
  `StringKnob`/recording component/async registration; preserve legacy
  golden tests; add pure renderer/field selection/attention/legacy/
  invalid/knob/sanitization/unread/poller/popover/stale/escaping tests;
  helper lifecycle ping/teardown/reconnect, single-instance lock in temp
  `PENNY_ITERM2_DIR`, and no-real-connection guard tests.
- [ ] `tests/unit/scripts_tests/test_pax_iterm2_plugin.py` — new fake-host/
  console tests for settings normalization/menu coercion, state/dot vars,
  wait/tool/plan/task fixtures, git (including worktree)/host, mocked fleet
  probes/gating/cancel, requirement markers, and no-real-subprocess/httpx
  isolation guard.
- [ ] `scripts/publish_home_assets.py` — existing; add/confirm `--check`
  validation and deployed byte-identity check for `fields.json` (no script
  edit expected unless check lacks tree coverage).
- [ ] No Pax site-packages, Mahavishnu app code, or new dependencies; `fastmcp`
  and `httpx` verified in Pax interpreter; helper venv keeps `iterm2`.

## 7. Validation Matrix

| Check | Expected outcome | Evidence |
|---|---|---|
| `uv run ruff check .pax/home-assets/pax/plugins/iterm2.py .pax/home-assets/pax/iterm2/helper.py tests/unit/scripts_tests/test_pax_iterm2_helper.py tests/unit/scripts_tests/test_pax_iterm2_plugin.py` | exits 0 | command output |
| `uv run ruff format --check .pax/home-assets/pax/plugins/iterm2.py .pax/home-assets/pax/iterm2/helper.py tests/unit/scripts_tests/test_pax_iterm2_helper.py tests/unit/scripts_tests/test_pax_iterm2_plugin.py` | clean | command output |
| `uv run pytest tests/unit/scripts_tests/test_pax_iterm2_helper.py tests/unit/scripts_tests/test_pax_iterm2_plugin.py -q --no-cov` | all pass, no real iTerm2/network/helper spawn | pytest summary |
| `git check-ignore -v tests/unit/scripts_tests/test_pax_iterm2_helper.py tests/unit/scripts_tests/test_pax_iterm2_plugin.py` then `git ls-files --error-unmatch ...` after staging | both tracked | command output |
| `uv run python scripts/audit_doc_frontmatter.py --repo-root .` | OK | command output |
| `uv run python scripts/audit_plan_citations.py --repo-root .` | no new citation violations | command output |
| `uv run python scripts/verify_plan_blocks.py docs/plans/2026-12-24-penny-pax-iterm2-hud-fields.md` | plan blocks valid | command output |
| `uv run python scripts/audit_requirements.py --plans docs/plans --include-tests` (script walks a directory; a plan file path yields `declared_count: 0`; scoped run used a temp dir containing this plan) | declared requirement IDs resolve/no phantom IDs; markers found | declared 9, orphans 0, ITERM2HUD phantoms 0 (repo-wide phantoms are pre-existing) |
| `uv run python scripts/publish_home_assets.py --check` | no unexplained drift; `iterm2/fields.json`, `helper.py`, `iterm2.py` match source | command output |
| Helper lifecycle unit test (in-process, stubbed `iterm2`, temp `PENNY_ITERM2_DIR`): server startup, socket `{"action":"ping"}` -> pong, `main()` `finally` teardown (server close, poller cancel, socket unlink), reconnect; no real iTerm2 connection | pong; socket removed; poller cancelled; no real iTerm2/network access | pytest summary/output |
| Opt-in live checklist (separate from pytest, explicit operator consent): restart Pax, configure status bar + knob, switch working/blocked/idle, inspect popover/unread/OSC 21337 dot, `/peek plan`, `/peek close`; any manual helper.py launch uses temp `PENNY_ITERM2_DIR`, backgrounding, bounded timeout, kill/cleanup | selected fields, attention line, dot, popover, pane behavior verified | operator notes |
| `crackerjack run -v -f` (repo merge gate per AGENTS.md; `-t` if tests included) | gate passes | command output |
| After operator approval only: `uv run python scripts/regenerate_plan_index.py --check` / `regenerate_execution_index.py --check` | indexes current after plan promotion | command output |

Live iTerm2 checks are explicitly opt-in (not part of default pytest) and use a
scratch session/temp `PENNY_ITERM2_DIR` where possible; no test mutates the
operator's active terminal without consent.

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Plan vs HEAD drift (dot_color/OSC 21337/no badge; settings strictness) | high if stale | Phase 0 API lock; Current Findings amended; `dot_color` preserved, `83` dropped; tests load legacy settings |
| Tool failure signal differs across `ToolReturnPart.outcome`/`retry` vs retry-prompt events | medium | Phase 0/4 spike with fixture events; if unverified, keep tool count and defer only error count, record limitation |
| Settings menu coercion breaks strict Pydantic model | medium | Custom `FieldSource` coercion of `"true"/"false"`/numeric strings; round-trip tests; tolerant `hud_fields` normalization on load |
| Existing helper golden tests break under new rendering | medium | Explicit legacy renderer when `pax_hud_fields` absent/None; keep 7-arg `hud_variants`; new `compose_hud` tests for new layout; document expected changes |
| Helper poller/server lifecycle leaks tasks on disconnect | medium | Teardown in `main()`'s existing `finally` cancels poller/unread task, closes server, resets `_connection`, removes socket before reconnect; teardown wrapped in `suppress(Exception)` and globals reset; ping-after-registration and disconnect/reconnect tests assert no closed-loop warnings; `_serve_connection` never closes the socket at connect time; single-instance lock test |
| Cross-tab stale/dropped sessions or age hiding | medium | Count live app sessions only; ignore sessions with dead `pax_pid` via injected liveness seam (treat `PermissionError` as alive; PID reuse is a documented limitation); missing timestamp/`pax_pid` shows `age unknown` and is counted; exclude current at render; no arbitrary 3600s drop; escape popover |
| Fleet/pool/MCP probes slow, duplicate per session, or unavailable | medium | Gate on `fleet_probe`+`hud`+selected 62/63/64; background coalesced tasks with 1.5s timeouts/60s cache/last-good; cancellation on session end; note per-session duplication and refresh setting; `fastmcp`/`httpx` verified, lazy import guard |
| MCP denominator wrong (Bodai-Kit stdio) | low after fix | Field 64 is `mcp 5/5`; Bodai-Kit health-only `n/a`; tests assert denominator |
| `fields.json` publish/version mismatch | medium | Manifest `pax-iterm2` tree already covers it; publish `--check` byte-identity test; unknown version fallback in both loaders; drift test |
| State/variable clearing leaves stale HUD/unread | medium | Add all vars to plugin `STATE_VARS` and helper `STATE_KEYS`; `_clear` resets; unread reconcile on reconnect; tests compare lists |
| iTerm2 status bar hidden or component not configured | medium | Keep tab dot/attention/`/peek` working without HUD; README steps; helper logs registration; opt-in live check |
| Test files ignored or test env missing Pax imports | medium | Phase 1 `git check-ignore`/`git ls-files` gate; unit tests stub iTerm2/pax imports only where needed; use Pax interpreter/uv config as documented; marker check |
| Concurrent sessions/home-asset drift during publish | medium | Work from tracked `.pax/home-assets`; run `publish_home_assets.py --check`; stage/commit focused paths; do not overwrite unrelated drift |
| Related worktree overlap (`fleet-health-services`, `pool-health-summary`, constellation layout) | low | Verified `mahavishnu_pool_health` exists on main and constellation plan is non-overlapping; this plan changes no Mahavishnu code; recheck before merge |
| Git ahead/behind command slow/huge repo | low | `subprocess.run(..., timeout=...)` inside `asyncio.to_thread` (thread-side timeout); refresh only on turn/session events; keep last value; never in RPC |

## 9. Decision Rule

V1 is “done enough” when all 15 selected V1 data codes are available with
tested rendering/popover behavior; default visible fields
`10,11,12,13,14,20,31,40` are compact and attention-first; `dot_color` profiles
load unchanged; legacy helper tests pass through the legacy path; the settings
menu and iTerm2 field knob control visibility; unread/cross-tab behavior works
without focus stealing; fleet/pool/MCP probes are cached/gated and degrade
gracefully; `mcp 5/5` and field-code dispositions are explicit; and all
validation checks pass. Deferred codes (`35,53,54,61,66`) and removed badge
(`83`) do not block V1.

## 10. Review Resolution Summary and Questions

### Review crew outcome (2026-12-24)

First round: all five reviewers returned **REVISE** (critical-audit-specialist,
architecture-council, tui-designer, test-coverage-review-specialist, random
python-pro). After the revisions below, the final round returned **READY** from
all five reviewers (critical-audit-specialist, architecture-council,
tui-designer, python-pro, test-coverage-review-specialist). The revision
addressed:

- HEAD settings/badge drift: `dot_color` preserved, OSC 21337 dot semantics
  documented, badge/`83` dropped, strict model and menu coercion addressed.
- MCP denominator corrected to `mcp 5/5` (Bodai-Kit stdio health-only).
- `fastmcp`/`httpx`, `publish_home_assets.py`, manifest tree, `Plugin.settings_menu`,
  `on_task_progress`, event imports, `SIGNING_IN`, `mahavishnu_pool_health`
  verified; Phase 0 API lock added.
- Full field-code disposition appended; defaults reduced; priority tiers and
  inner group formatting defined; attention/sign-in/blocker timing/truncation
  rules defined; cross-tab stale policy changed to `age unknown`; unread poller
  path unified; helper/poller/task lifecycles and gating defined.
- Legacy `hud_variants` path and existing test preservation defined; stub
  extensions, pure seams, no-real-helper/network test isolation, opt-in live
  checks, exact audit/publish/test/git commands, and test-tracking gate added.
- Code changes/manifest/publish validation and helper test stubs updated.
- Second round: helper teardown placed in `main()`'s existing `finally` with
  closed-loop-safe suppression; helper smoke moved to an in-process stubbed unit
  test and opt-in live checklist; field 12/14/32 semantics clarified; `pax_pid`
  liveness filtering added for crashed-session attention; worktree git,
  single-instance lock, and no-real-Popen/httpx/iterm2 guard tests added; hard
  tracked-test gate and `## 11. Progress Notes` added.

### Questions still for the crew

1. Is the `fields.json` shared registry the right boundary, or should the
   plugin/helper share a Python module (and if so, how should the drop-in plugin
   load it without sys.path hacks)?
2. Is the custom `FieldSource` coercion approach (strict model preserved) the
   right settings-menu implementation, or should `Iterm2Settings` relax
   `strict` for menu-edited fields?
3. For `12` (unread), is blocker-only V1 acceptable, with completed-while-
   unfocused deferred until an iTerm2 focus signal is verified?
4. Are the proposed probes (six `/health` endpoints, Mahavishnu
   `mahavishnu_pool_health` MCP, five HTTP MCP initialize endpoints) acceptable
   in cost/privacy, including the per-session probe duplication note?
5. Should `16` cross-tab attention exclude the current session at render time as
   proposed, and is `age unknown` for missing timestamps acceptable?
6. Confirm dropping `83` because HEAD `ba6195e3e` removed the badge feature, or
   re-open badge as a separate later plan.

## 11. Progress Notes

Implementation records Phase 0 API-lock citations, validation command output,
and the opt-in live iTerm2 check (including recorded operator consent and
cleanup) here.

### 2026-12-24 — implementation pass

- Phase 0 API lock confirmed (Pax interpreter unless noted):
  - `Plugin.settings_menu` and `Plugin.on_task_progress` exist on the plugin
    base; `TaskProgress` is exported by `pydantic_ai_pax.plugins`.
  - `AskUserRequestedEvent` / `AskUserAnsweredEvent` live in
    `pydantic_ai_harness.ask_user`; `DeferredToolRequestsEvent` /
    `DeferredToolResultsEvent` / `RunContext` in `pydantic_ai`;
    `permission_requests` in `pydantic_ai_harness.permissions`; `SIGNING_IN` in
    `pydantic_ai_pax.plugins.sign_in`.
  - `TaskInfo` / `TaskCatalog.listing()`, `ToolReturnPart.outcome`/`retry`,
    `StatusBarComponent` / `StringKnob` /
    `async_set_unread_count` / `async_open_popover` verified in the installed
    environments.
  - `fastmcp` and `httpx` import in the Pax plugin interpreter;
    `mahavishnu_pool_health` exists at `mahavishnu/mcp/tools/pool_tools.py`;
    `.pax/home-assets/manifest.json` has the `pax-iterm2` tree covering
    `fields.json`.
  - Helper venv `iterm2` package and source/venv copies verified via
    `scripts/publish_home_assets.py --check`: our four iterm2 files are
    identical; the only reported drift is the unrelated
    `pax/penny-pax-launch.py`.
- Implemented `fields.json`, `Iterm2Settings`/menu/presets, helper registry/
  rendering/poller/unread/popover, plugin wait/tool/plan/task/git/host/fleet
  producers, and updated README.
- Focused validation: `uv run ruff check` and `ruff format --check` pass for
  the changed plugin/helper/test files;
  `uv run pytest tests/unit/scripts_tests/test_pax_iterm2_plugin.py tests/unit/scripts_tests/test_pax_iterm2_helper.py -q --no-cov -n 0` →
  21 passed. Deployed copies updated in `~/.config/pydantic-ai-pax/{plugins, iterm2}`; helper restarted, registered the status bar component, and answered
  a socket ping.
- Opt-in live visual check (status bar layout/knob/popover/unread/pane) remains
  for the operator after restarting Pax; no consenting live desktop mutation
  was performed by tests.

### 2026-12-24 — remaining audit pass

- Added `# Implements: REQ-ITERM2HUD-NNN` markers in the plugin and helper, and
  `@pytest.mark.req([...])` coverage markers on the plugin/helper tests.
- Added helper coverage for full selected-field composition/width truncation,
  status-bar RPC current-session exclusion, poller attention/unread aggregation
  (live PID filtering), helper lifecycle ping + `main()` finally teardown,
  reconnect-after-failure cleanup, and the single-instance lock in a temp
  `PENNY_ITERM2_DIR`. Added plugin coverage for tool error counts/call-id
  matching, delegated-task summary, fleet probe gating, mocked fleet summary,
  and `_cancel_fleet`.
- Focused validation: `ruff check`/`format --check` pass; both test files pass
  (`29 passed`, `--no-cov -n 0`); `audit_doc_frontmatter.py --repo-root .` OK;
  `verify_plan_blocks.py` 0 findings; `audit_plan_citations.py` reports no
  entries for this plan (repo exit 1 is pre-existing citations in other plans);
  scoped `audit_requirements.py` reports declared 9 / orphans 0 / ITERM2HUD
  phantoms 0; test files and `fields.json` are tracked; plan and execution
  indexes are current; `publish_home_assets.py --check` shows our iterm2 files
  identical after deployment (only unrelated `pax/penny-pax-launch.py` drift).

### 2026-12-24 — opt-in live iTerm2 check (operator consent: Pax restarted)

- Helper process active, socket `ping` returned `{"ok": true, "message": "pong"}`,
  and helper log shows `status bar component registered` / listening.
- Read-only iTerm2 API inspection of this session (`67E60DC5-…`) showed the
  restarted plugin writing the new variables: `pax_state=working`,
  `pax_state_since`, `pax_pid`, `pax_unread=0`, `pax_tool=shell`,
  `pax_tool_count=10`, `pax_git=main↑116 REBASING`,
  `pax_host=les@les-pro`,
  `pax_hud_fields=10,11,12,13,14,20,31,40`, `pax_model`,
  `pax_branch`, `pax_started`.
- Live `/peek plan` payload (session `ITERM_SESSION_ID`, floating plan pane)
  opened pane `715C7A45-F631-43A2-98F6-7088CC32E737`; `/peek close` returned
  `Closed 1 peek pane(s).`; temporary plan file removed and helper still
  answered ping afterward.
- Visual/status-bar interactions not directly automatable without UI clicks
  (rendered HUD glyphs/colors, knob changes, click popover, unread badge,
  OSC 21337 dot) remain for operator visual confirmation; underlying variables,
  registration, helper lifecycle, and `/peek` round-trip are verified above.

### 2026-12-24 — merge gate and closeout

- `crackerjack run -v -f` passed 19/19 fast hooks (exit 0, 494.88s); the three
  unrelated working-tree edits owned by the parallel session were snapshotted
  before the run and verified byte-unchanged afterward.
- Atlas visual verification was attempted and then stopped at operator request;
  helper-side Automation permission prevented the iTerm2 Python API cookie and
  the captured status bar was inconclusive. Atlas jobs/apps and copied helper
  files were cleaned up; no repository changes came from that attempt.
- Plan closed as `complete`; remaining visual confirmation is operator-owned as
  noted above.
