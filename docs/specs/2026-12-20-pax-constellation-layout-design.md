---
status: active
role: canonical
kind: spec
date: 2026-12-20
last_reviewed: 2026-12-21
superseded_by:
blocks_on: []
topic: constellation-tui
title: "Pax Constellation Layout"
related:
  - docs/plans/2026-12-20-pax-constellation-layout.md
  - docs/decisions/2026-08-25-bodai-tui-contract.md
  - docs/decisions/2026-12-11-pax-main-harness-adoption.md
  - docs/decisions/2026-12-19-pydantic-ai-pax-only-focus.md
review:
  - 2026-12-21: multi-reviewer pass (generalist, TUI, factual audit, implementation) — blockers and majors reconciled in this revision; see §11
---

# Pax Constellation Layout

**Status:** active (2026-12-21). This is a fresh Pax-native design, not a
revival of the archived Claude Code plan. It ports the old Constellation
layout to the surfaces Pax actually exposes. It was approved after the
multi-reviewer pass; §11 records the reconciliation.

## 1. Intent and why

The archived Constellation design gave the operator three complementary views
of the Bodai ecosystem:

1. an always-on, compact ecosystem and activity strip;
2. per-task rows for active workers/subagents;
3. transient lifecycle notices.

The old design was written for Claude Code: `statusLine`,
`subagentStatusLine`, OSC 777, `.claude/hooks/`, and a per-user
`session_progress_real.py`. Those surfaces are no longer the operating
surface. Pax is the main harness, and `.pax/home-assets/` is the tracked
source of truth for the operator's Penny plugin and launcher.

The information architecture is still worth keeping. This spec moves it to
Pax's real surfaces without resurrecting the old plan's files or daemon.
Bodai-Kit is part of the fleet order and is last:
Mahavishnu, Session-Buddy, Akosha, Crackerjack, Oneiric, Bodai-Kit.

## 2. Goals

1. Preserve the old Constellation reading model in Pax: one compact
   at-a-glance fleet/activity read, a detailed `/fleet` panel, an
   `/activity` tail, and a `/tasks` row grammar.
2. Use only surfaces Pax actually exposes: plugin footer fragments
   (`get_status_segments`), Penny slash commands, Pax's `/tasks` view with
   Penny's existing launcher patches, and Pax's built-in notifications and
   terminal-status plugins.
3. Keep the footer surface cheap and truthful: synchronous, no blocking
   I/O, explicit stale/unknown states, and no invented statuses.
4. Reuse existing data: `mahavishnu_ecosystem_status`, the existing
   `mahavishnu_get_bodai_status` activity read, the component `/health`
   endpoints, and `TaskInfo.usage` from Pax's task catalog.
5. Keep Bodai-Kit last in every fleet list and preserve its health-only
   startup representation (`n/a / health`).

## 3. Non-goals

- **No Claude Code surfaces.** No `statusLine`, `subagentStatusLine`, OSC
  777 emitter, `.claude/hooks/` bridge, or `session_progress_real.py`
  modification.
- **No second TUI or full-screen dashboard.** This is an extension of Pax's
  existing footer, commands, and `/tasks` view, not a new application.
- **No new daemon or long-running event subscriber.** Any refresh happens
  in-process in the Penny plugin and is cancelled with the session.
- **No new metrics backend, HTTP route, or event transport.** Reuse the
  Mahavishnu MCP tools and the existing Oneiric EventBridge through them.
- **No reimplementation of Pax's status row.** Plugin fragments are additive
  and live in Pax's muted `plugins` group; Pax owns the row's colors, layout,
  and hiding rules.
- **No forced revival of the Claude-specific quota bars.** Pax already owns
  the context and cost fields in its footer. The old five-line band is not a
  Pax surface.
- **No fabricated workflow stages.** The old `scout/plan/patch/verify/land`
  vocabulary is not present on Pax `TaskInfo`; task rows use the real agent
  name and activity instead.
- **No custom external-event notifications.** Pax's built-ins cover
  Pax-local turn/permission/state notices; Bodai lifecycle notifications are
  explicitly deferred.

### Anti-goals

- A footer that says `fleet 6/6` from a stale cache, a partial report, or an
  unreadable health endpoint.
- A background task that turns a healthy session into a polling problem.
- A duplicate per-task statusline that competes with Pax's own focused
  sub-agent display and `/tasks` panel.
- A status segment that blocks the footer because it performs HTTP or MCP
  work inside `get_status_segments` or a returned segment callable.
- A component added to a second hard-coded order that is not checked against
  the canonical Mahavishnu fleet config.
- Any bus-derived or payload string rendered without terminal-control
  sanitization.

## 4. Verified Pax surfaces and constraints

Verified against the installed Pax `0.83.1.dev19+3bd97c5e34` on Python
3.15.3 on 2026-12-20, plus the live Mahavishnu MCP server at
`127.0.0.1:8680` and the repository code named below. The 2026-12-21
multi-reviewer pass re-verified these claims; §11 records the reconciled
defects.

### 4.1 Footer status row — `get_status_segments()`

Pax's footer already owns the context, output-token, cost, activity, model,
and workspace fields. A plugin contributes short fragments through
`Plugin.get_status_segments()`. Pax calls `get_status_segments()` **once at
plugin load** and stores the returned zero-argument callables; each footer
repaint calls those returned callables. A fragment returns a short `str` or
a `StatusLink`. All plugin fragments form the configurable `plugins` group
in `display.footer_fields`; in the default field order `plugins` follows
`activity` and precedes `updates`, `live`, and `queued`.

Verified constraints from `pydantic_ai_pax/ui/rendering/status.py`:

- The row is repainted about ten times a second while Pax works and once a
  second while idle. A returned segment callable must be cheap,
  synchronous, and free of blocking I/O.
- Plain plugin fragments are joined by Pax with `" | "` (`_plugin_fragments`).
  `StatusSegment` receives no width argument, so a segment cannot adapt to
  terminal width by itself.
- Fragments are muted; they do not get per-segment colors.
- The `plugins` group is hidden by the footer's fit rules when the terminal
  is narrow; `FIT_STEPS` hides `plugins` before permissions/model and after
  hiding other optional fields. A segment must therefore be useful even when
  it disappears, and must use a small fixed budget measured in terminal
  cells (`cell_len`), not Python `len`.
- A segment callable that raises is rendered as `!ExceptionName` by Pax.
  Every returned segment callable must catch its own errors and return its
  safe fallback (`fleet ?`, or `''` for the activity fragment).
- `StatusLink` supports one HTTP(S) URL per fragment. Multiple fragments could
  each be links, but six per-component links in the footer would be clutter;
  the per-component link row is deliberately not reproduced.

The intended Pax shape is two fragments in the `plugins` group, shown by
Pax's own separator and truncated to the budgets in §6.1:

```text
fleet 6/6 | last 07:42 crackerjack…
```

or, when something is not healthy:

```text
fleet 5/6 !Oneiric | last 07:42 crackerjack…
```

Pax's built-in focus on the running sub-agent remains the always-on
per-task surface; the footer does not duplicate the old multi-row
`subagentStatusLine`.

### 4.2 Commands and panels

`get_commands()` registers slash commands. Pax displays command return
values as plain text and escapes control characters. Penny's existing
`/fleet` command prints a Rich panel directly to `host.console` and returns
`''`; that is the established pattern in `penny.py`, not a new one, **but
only for terminal consoles**. The web channel publishes a command's
`CommandEnd.output`; printing only to a non-terminal console returns `''`
and the web page receives nothing. When `host.console.is_terminal` is false,
`/fleet` and `/activity` must return a plain-text rendering instead of
printing a Rich panel.

- `/fleet` is the detail view for the fleet summary fragment.
- `/activity` is the detail view for the event-tail fragment.
- Command handlers may be async and may read MCP with a bounded timeout.
- Both commands should use `live=True`, matching `/fleet`'s current pattern,
  so the editor remains live and a slow handler can be cancelled.
- `/activity` follows the same `PENNY_LAUNCH == "1"` command gate as
  `/fleet`; the footer and refresh task use the narrower interactive gate in
  §6.1.

### 4.3 `/tasks` and task data

Pax's `/tasks` view is the real task surface. `host.tasks.listing()` returns
`TaskInfo` entries with at least: `id`, `agent`, `model`, `status`,
`activity`, `outcome`, `started_at`, `finished_at`, `background`,
`backgroundable`, `resumable`, and `usage`.

The two Penny patchers see different objects:

- `_patch_tasks._panel_row` receives a `DelegationTask` record (`record`)
  with `agent_name`, `id`, `status`, `background`, `outcome`, etc. It does
  not receive a `TaskInfo` directly; to read usage it must use the task
  catalog's usage path (for example `self.info(record).usage` or
  `self._usage(record)`), not assume `record.usage` on a running task.
- `_patch_task_view._row_lines` receives a `Row` whose `.info` is a
  `TaskInfo`, so `row.info.usage` is available there. It renders into a
  fixed **34-column sidebar** (`_SIDEBAR = 34`); the sidebar is dropped
  entirely below `_MIN_WIDTH = 72`. It does not receive the terminal width.
- `TaskInfo.usage` / `Tasks.info(record)` is available, but for a running
  task `_usage(record)` scans the record's message history. Repeatedly
  calling it from `_panel_row` on every live-panel paint is O(history) per
  paint. The launcher must cache the compact token total per task
  generation (or update it from the task refresh/progress path) rather than
  rescanning history on every paint.
- `RunUsage.total_tokens` is the compact total. Omit the token segment when
  usage is zero or unknown. Define one formatting helper; thresholds and
  examples are in §6.4.
- `render_task()` and `on_task_progress()` cover delegated agent tasks, not
  background shell jobs. This design does not claim otherwise.
- The existing `_patch_tasks` assignments are guarded by `callable(...)`
  checks. `_patch_task_view` unconditionally replaces its target functions;
  new usage reads must still use guarded attribute access (`getattr`) and
  must not claim the whole task-view patch is guard-protected.
- The old separate `subagentStatusLine` is replaced by the `/tasks` view and
  Pax's built-in focused sub-agent display in the footer.

### 4.4 Notifications and terminal status

Pax ships built-in `notifications` and `terminal_status` plugins:

- `notifications` sends desktop notifications for Pax-local turn
  completion/failure, permission holds, and `ask_user`.
- `terminal_status` reports state, title, and progress through terminal OSC
  channels.

The old OSC 777 toasts are not ported as a custom emitter. Pax's built-ins
cover Pax-local lifecycle moments only; external Bodai workflow/worker
events remain in the activity tail and `/activity`. A future external-event
notification policy is explicitly deferred.

### 4.5 Data sources and prerequisite fixes

#### Fleet services

`mahavishnu_ecosystem_status` with `sections=["services", "errors"]` is the
intended canonical fleet source. It currently has these properties the layout
must account for:

1. `_collect_services` fills its result map as concurrent probes finish, so
   the returned map is probe-completion order, not the configured order
   (`mahavishnu/core/ecosystem_status.py`).
2. `generate_report()` collects all sections concurrently before the MCP
   tool filters `sections`. A slow unrelated section can consume the
   section budget. A focused services/errors fast path is needed; do not
   change `generate_report()` globally in a way that alters the envelope
   `status` or recommendations for existing non-services callers.
3. `errors` is already a selectable section and is copied when requested
   (`mahavishnu/mcp/tools/ecosystem_tools.py`); the remaining work is
   section-scoped collection/ordering plus requesting `errors` from Penny.
4. A cut-off services section can return a partial map; `errors` explains
   the omission. The services response must also carry the resolved
   configured service order (`configured_services: list[str]`) so clients do
   not maintain a second hard-coded component list.

**Prerequisites for this design:**

- Make `_collect_services` return its entries in the configured `names`
  order, preserving a partial map on a timeout but in deterministic order,
  and add `configured_services` to the services response.
- Add a focused services/errors collection path (or a dependency closure
  that preserves the report envelope's `status` and recommendations) so
  `mahavishnu_ecosystem_status(sections=["services", "errors"])` does not
  perform unrelated section work. Keep `errors` available when requested.
- Penny requests `["services", "errors"]`, reads `configured_services` for
  expected order/count, and treats an incomplete map or non-empty `errors`
  as incomplete, never as `N/N`.
- Use the canonical order Mahavishnu, Session-Buddy, Akosha, Crackerjack,
  Oneiric, Bodai-Kit. Bodai-Kit is `required: true` and last. Its `/health`
  returns `status: "ok"`; its startup row is health-only (`n/a / health`)
  because its MCP runs over stdio.

#### Recent activity

`mahavishnu_get_bodai_status` reads the Oneiric EventBridge stream and groups
events by source. Verified facts and required fixes:

- **Event-time contract.** Flat-field decoding currently calls
  `create_oneiric_envelope()` without a timestamp, so `headers.timestamp` is
  synthesized at decode time (`datetime.now(UTC)`), not the producer's event
  time. The read path must never fabricate "now" as event time. The activity
  display uses explicit event-time precedence:
  1. an authored timestamp supplied by the producer (for example the flat
     `headers.timestamp` or payload `timestamp`/`started_at`/`completed_at`
     when present);
  2. otherwise the Redis stream message-id millisecond prefix (the broker's
     append time) as an estimated event time.
     Normalize every parsed timestamp to UTC-aware; reject unusable/mixed-naive
     timestamps rather than crashing sorting; record the estimate source when
     the display retains an estimated time. Both the `last` fragment and
     `/activity` sort by this normalized event time.
- **Bounded reverse scan belongs in the EventBridge reader.** The only
  reverse helper today is `read_bodai_events_since(newest=True)`, a single
  `XREVRANGE max="+" min="-" count=count` with no cursor. Add a paged
  reverse-reader API in `mahavishnu/core/events/bodai_subscriber.py` with an
  exclusive `before_id` cursor (XREVRANGE max is inclusive), page size 500,
  a maximum of 40 pages / 20,000 raw envelopes / a 4-second monotonic
  deadline, one reused Redis client per call, topic-prefix exclusion before
  decoding, and suppression/aggregation of per-envelope conversion logging
  during a scan. Return entries in oldest-first arrival order.
- **Tool extension.** Add optional `exclude_topic_prefixes` to
  `collect_bodai_activity` and `mahavishnu_get_bodai_status`, applied while
  reading and before grouping/the per-source cap. `count` remains the number
  of matching events requested. `scanned` (int) and `truncated` (bool) are
  returned as optional fields in `BodaiActivityDict`; `truncated` is true
  only when a bound stopped the scan before the stream was exhausted, and
  `scanned` is the number of raw envelopes inspected. Penny passes
  `["bodai.hooks.", "session_buddy.publisher.heartbeat"]` so hook and
  heartbeat noise do not occupy the activity tail.
- The tool's `sources` field is a **list** of `{source, events}` mappings,
  not a mapping. FastMCP 4.2.5 returns a generated dataclass (`Root` with
  nested `Root_2`) for this TypedDict; normalize with
  `dataclasses.is_dataclass`/`asdict` or recursively, not `.model_dump()`.
- **Auth contract.** The tool requires `Permission.READ_EVENT_BUS`. In the
  committed `identity.mode: claimed` configuration a bearer credential
  alone is insufficient (`AUTH_REQUIRED` without `user_id`). The activity
  surface requires the server to run in `verified` identity mode
  (`MAHAVISHNU_IDENTITY__MODE=verified`) with the operator credential (or,
  preferably, a dedicated read-only principal) bound to `READ_EVENT_BUS`.
  Penny reads the credential with `os.environ.get(...)` and never writes,
  logs, or includes it in error text. A missing credential or wrong server
  mode is a configuration-error state, not an empty result.
- **Client failure shapes.** A denied call can raise `RuntimeError` from
  FastMCP's structured-output validation (the denial mapping omits required
  `sources`), as well as surfacing `is_error` or `data=None` on other client
  paths. A successful call returns `Root`/mapping fields with
  `status=None`/`error_code=None`, so denial detection must require truthy
  `status`/`error_code` values, not attribute presence. The client catch set
  includes FastMCP/MCP errors, `RuntimeError`, `TimeoutError`, `OSError`,
  `ValueError`, `AttributeError`, and `httpx2.HTTPError`/`HTTPStatusError`.
- Sources are sorted alphabetically and each source's events are
  oldest-first. "Newest" requires flattening all sources and sorting by the
  normalized event time (tie-break by source name and message id).
- The old post-tool-use hook writes only a message-id cursor; it is not a
  suitable source for the visible tail by itself.

## 5. Surface mapping

| Old Constellation surface | Pax surface | Ported | Changed or dropped |
|---|---|---|---|
| `statusLine`: three meter bars + ecosystem summary + event tail | Footer `plugins` group via `get_status_segments()` | Compact `fleet` summary and `last` activity fragments | No five-line stack; Pax keeps context/cost; fragments are muted, single-line, and hide on narrow terminals |
| Clickable per-component ecosystem glyphs | Footer fragments + `/fleet` panel | `fleet` aggregate and component names in `/fleet` | Per-component footer links are intentionally omitted as clutter; `/fleet` carries the detail |
| `subagentStatusLine`: per-task rows with worker id, stage, activity, tokens, elapsed | Pax `/tasks` view and existing Penny launcher patches | Row grammar: status glyph, agent/id, elapsed, token count, mode; second line activity | No separate second statusline; use Pax's real agent names, not the old five workflow stages; `/tasks` sidebar is 34 columns |
| `OSC 777` lifecycle toasts | Pax `notifications` + `terminal_status` | Existing Pax-local turn/permission/state notices | No custom OSC 777 emitter; external ecosystem notifications are deferred |
| `mahavishnu-activity-stream` style event tail | `/activity` command + status-row `last` fragment via `mahavishnu_get_bodai_status` | Most recent non-hook event and a recent-activity panel | No Redis subscriber process in Penny; server-side topic exclusion + bounded scan avoids hook/heartbeat flooding; errors are visible, not silent |

## 6. Layout specification

### 6.1 Footer fragments

The footer renders the `plugins` group after `activity` in Pax's default field
order (before `updates`, `live`, and `queued`). The two fragments are ordered
fleet first, then last activity. Each uses a fixed cell budget because Pax
gives segments no width argument:

- `FLEET_FRAGMENT_MAX = 22` cells.
- `LAST_FRAGMENT_MAX = 24` cells.
- Pax joins the two with `" | "`; the whole group remains subject to Pax's
  existing fit/hide rules. Use `cell_len` for every budget check and
  truncation; preserve `+N` failure counts when abbreviating a name.
- At 120 columns with default fields, the `fleet` fragment (including a
  warning fragment such as `fleet 5/6 !Oneiric`) must be visible; at
  narrower widths Pax may hide the whole `plugins` group.

Fragments and the refresh task are registered only for a Penny launcher
interactive session: `PENNY_LAUNCH == "1"`, `sys.stdin.isatty()`, and
`host.console.is_terminal`. The existing `/fleet` command is launcher-only
(`PENNY_LAUNCH == "1"`) and does not require a TTY; `/activity` follows that
same command gate, while the footer/refresh requires launcher + TTY. Plain
`pax`, headless, and web sessions get no segments and therefore no permanent
`fleet ?`. `get_status_segments()` is called once at plugin load and must
return two safe zero-argument callables; each callable catches its own
errors and returns its safe fallback rather than raising.

#### `fleet` fragment

Inputs: the cached canonical services map, `configured_services` (the
expected ordered list), `errors`/completeness state, and the monotonic
timestamp.

Normalize raw statuses before display/comparison: `healthy -> ok`,
`failed -> unhealthy`, `warming_up -> degraded`. Display precedence:
`disabled -> off`; a non-disabled entry with `reachable == False -> down`;
otherwise `ok`, `degraded`/`warming_up -> warn`, `unhealthy -> fail`,
`unknown -> unk` (unrecognized -> `unk`). `N` counts only entries whose
normalized status is `ok` **and** `reachable` is true.

`services_complete` is defined as: the read succeeded (no transport, auth, or
schema failure), `errors == []`, `configured_services` is present and every
expected service is present in `services`, and every entry has a parseable
status and reachability value. Key presence alone is not enough; partial
maps/cut-off probes and the `errors` section must be treated as incomplete.

Formatting:

- Let `M` be the configured service count from `configured_services` and `N`
  the number that are healthy under the rule above. If the read is complete
  and `M > 0`:
  - all `ok`: `fleet N/M`;
  - one non-ok, non-disabled service: `fleet N/M !Name`;
  - more than one: `fleet N/M !FirstName+N` (bounded);
  - only disabled services are non-ok: `fleet N/M off`;
  - cap the result at `FLEET_FRAGMENT_MAX` cells; when shortening a name,
    preserve the `+N` count.
- No cache, an empty configured map, an incomplete/partial map, or a cache
  older than 90 seconds: `fleet ?`.
- `disabled` services are not counted as healthy and are not named as
  failures.
- A segment never performs I/O; it only reads the in-process cache.
- The fragment is plain text. It does not attempt colored glyphs.
- `fleet N/N` is a health-read claim, not an MCP-readiness claim; Bodai-Kit
  is health-only in the startup snapshot and can read `ok` there.

#### `last` fragment

Inputs: the latest usable event from the cached authenticated
`mahavishnu_get_bodai_status` read (with
`exclude_topic_prefixes=["bodai.hooks.", "session_buddy.publisher.heartbeat"]`).

Formatting:

- Skip `bodai.hooks.*`, `session_buddy.publisher.heartbeat`, and events with
  an unusable/normalized-to-invalid timestamp, source, or topic.
- Use the normalized event-time precedence from §4.5 (never decode-time now),
  convert to local time, and render `last HH:MM source topic`. Keep the
  source and topic human-readable; do not use only the final topic segment
  (it is ambiguous for topics such as `mcp.tool.call`). Sanitize bus-derived
  strings through Pax's `terminal_text(value, keep='')`/control-character
  escaping before rendering.
- Truncate to `LAST_FRAGMENT_MAX` with an ellipsis by terminal cell width.
- No usable event, no cache, or stale data: return `''`; the fleet fragment
  still renders.
- The fragment never performs I/O and never raises.

### 6.2 `/fleet` panel

`/fleet` remains the detailed fleet surface:

```text
Bodai ecosystem · fleet health
Mahavishnu       ok
Session-Buddy    ok
Akosha           ok
Crackerjack      ok
Oneiric          warn
Bodai-Kit        ok
```

- Use the server's `configured_services` list as the canonical expected order
  and count (never a second hard-coded list as authority). Iterate that order,
  filling any configured-but-missing row as `unk` (or `down` when the error
  identifies a transport failure). Preserve any extra server-returned
  service outside the configured list before Bodai-Kit; force Bodai-Kit last.
  If `configured_services` is absent (older server), fall back to the returned
  services key order and mark the snapshot incomplete rather than guessing.
- Align the label column to the longest component name and the status column
  to the longest label.
- Define one explicit mapping from MCP status and reachability to display
  labels, with normalization and precedence:
  - normalize aliases: `healthy -> ok`, `failed -> unhealthy`,
    `warming_up -> degraded`;
  - `disabled` -> `off` (regardless of reachability);
  - non-disabled with `reachable == False` -> `down`;
  - otherwise: `ok` -> `ok`, `degraded`/`warming_up` -> `warn`,
    `unhealthy` -> `fail`, `unknown`/unrecognized -> `unk`.
- Missing or unreachable services never print `ok`.
- If the report carries `errors`, print a short incomplete-snapshot note
  instead of pretending the map is complete.
- Use the same bounded MCP read as the status cache, and refresh the cache
  after a successful read.
- When `host.console.is_terminal` is false (for example `penny --web`),
  return the same rows as plain text instead of printing a Rich panel and
  returning `''`.

### 6.3 `/activity` panel

`/activity` is the detail view for the event tail:

```text
Bodai ecosystem · recent activity
07:42  crackerjack   workflow.completed    status=ok
07:39  mahavishnu    stage.completed       stage=verify
07:36  akosha        aggregation_finished  suite=quality
```

- Read `mahavishnu_get_bodai_status(count=100, exclude_topic_prefixes=["bodai.hooks.", "session_buddy.publisher.heartbeat"])`
  with `auth=os.environ.get("MAHAVISHNU_OPERATOR_CREDENTIAL")` when present,
  using a bounded timeout. Never persist/log the credential.
- Distinguish the following states:
  1. events present;
  2. successful empty read with `scanned == 0` (`bus_reachable is True`, no
     events): `Activity: no recent events.`;
  3. successful scan with `scanned > 0` and no matching non-hook/heartbeat
     events: `Activity: no recent non-hook events.`; if `truncated` is true,
     say the scanned window was truncated rather than implying the whole bus
     is empty;
  4. event bus unavailable (`bus_reachable is False`);
  5. auth/configuration failure (missing credential, server not in verified
     mode, denial/schema/client exception: `RuntimeError`, `data is None`,
     missing `sources`, truthy `status`/`error_code`).
- Show newest first, up to eight rows, after flattening all sources and
  sorting by normalized event time. Tie-break by source name and message id.
- Skip events with unparsable/`unknown` timestamps. Display local `HH:MM`
  from the normalized event time.
- Each row shows time, source, topic, and a compact payload summary. Use
  only the small allowlist of scalar keys (`status`, `workflow_id`, `stage`,
  `passed`, `failed`, `suite`, `tool_name`); there is no arbitrary scalar
  fallback. Redact any key matching credential/secret/token/password/api_key
  patterns before rendering. Cap each value at 32 cells.
- Sanitize every bus-derived string (source, topic, key, value) with Pax's
  `terminal_text(value, keep='')` or equivalent to strip/escape ESC, OSC,
  CR/LF, and other control characters before constructing Rich `Text`/panels.
  Truncation uses `cell_len`, not Python `len`.
- If there are no events: `Activity: no recent events.` (with the
  non-hook/truncated distinctions above).
- If the bus is unreachable: `Activity: event bus unavailable.`
- If auth/schema/client validation fails: a clear unavailable/configuration
  message; do not show an empty success state as if there were no events.
- A filter that removes all events is a successful empty state only when
  the underlying read was successful and `bus_reachable is True`.
- When `host.console.is_terminal` is false, return the same lines as plain
  text instead of printing a Rich panel and returning `''`.

### 6.4 `/tasks` row layout

Keep Pax's `/tasks` two-line row, and add the old Constellation row's missing
facts where Pax already has them. The real current shapes are:

```text
# panel row (one line)
{marker} {name} [{id[:8]}] {elapsed} · {mode} · {state}{suffix}

# /tasks view (two lines, rendered into a 34-column sidebar)
{marker}{indent} {glyph} {agent} {id[:8]}{gap}{age}
{indent}    {state}{mode}
```

The port adds a compact token suffix and makes the proposed layout explicit:

```text
  ❯ ● general-purpose a1b2c3d4        41s
      running · 12.4k tok
```

- Panel row: include `· {tokens}` when positive, after the mode and before
  the state, preserving the existing glyph/name/id/elapsed reading order.
- `/tasks` sidebar: the head line stays as today (`{agent} {id[:8]}` with
  no brackets and `format_duration` values such as `41s`/`1m 2s`). Put the
  token suffix on the second line after state/mode: `{state}{mode} · {tokens}`.
  Measure with cell width (`cell_len`/`get_character_cell_size`); if the
  second line would exceed the 34-column sidebar, omit the token suffix, not
  the head line. The sidebar is hidden below 72 terminal columns; test widths
  below 72, 72, 100, and 120 (the sidebar width stays 34 in all visible
  cases).
- Token formatting contract: positive `RunUsage.total_tokens` only;
  `< 1000` -> `{N} tok`, `< 1_000_000` -> `{X.Y}k tok` (for example `12.4k tok`),
  otherwise `{X.Y}m tok`; one decimal place; omit zero/unknown. Define the
  helper once and reuse it for both rows.
- Agent names are Pax agent names. Do not relabel them as constellation
  stages; a task has no such field.
- Token counts come from a cached per-task value computed from
  `TaskInfo.usage` / the task catalog's usage read (`self.info(record).usage`
  or `self._usage(record)` in `_panel_row`, `row.info.usage` in `_row_lines`);
  do not rescan a running task's message history on every footer/panel paint.
- Preserve the existing background-tool row and selected-row marker.
- Keep the existing Penny color mapping for activity and task families.
- Leave the footer's focused sub-agent display alone; it remains Pax's
  always-on per-task read.

### 6.5 Notifications

No new notification emitter is added in this design. Pax's built-in
`notifications` and `terminal_status` cover Pax-local turn, permission, and
state notifications. External Bodai workflow/worker events remain available
through the footer fragment and `/activity`; a future notification policy for
ecosystem events is explicitly deferred.

## 7. Data flow, caching, and freshness

1. `Penny` declares session scope (Pax's default) and starts one in-process
   refresh task in `on_session_start` alongside the startup snapshot, before
   the welcome animation so it overlaps the animation rather than leaving the
   footer empty for several seconds. Store the task handle on `self`; a
   second start/reload is idempotent, and `on_session_end` cancels and awaits
   it, suppressing `CancelledError`. The task is started only when the
   interactive launcher+TTY predicate holds.
2. The refresh task runs two bounded reads concurrently:
   - `mahavishnu_ecosystem_status(sections=["services", "errors"], timeout_per_section_ms=6000)`
     under a 10-second client budget, so the server can return a report with
     `errors`/`configured_services` before the client cancels; and
   - `mahavishnu_get_bodai_status(count=100, exclude_topic_prefixes=["bodai.hooks.", "session_buddy.publisher.heartbeat"])`
     under a 7-second budget for the activity tail, with the verified-mode
     operator credential if configured.
3. Each read updates only its own snapshot slice and records its timestamp,
   error, and completeness/bus-reachability state. Add a per-slice
   start-time/generation so an older in-flight refresh cannot overwrite a
   newer live read from `/fleet` or `/activity`. A failed activity read never
   clears a good fleet snapshot and vice versa.
4. `get_status_segments()` is called once at plugin load; it returns two
   zero-argument callables that read only the in-process snapshot and never
   perform I/O. It is registered only when the Penny launcher and interactive
   TTY conditions hold, and each callable catches its own errors.
5. `/fleet` and `/activity` perform a bounded live read on demand and update
   the snapshot on success (generation-checked).
6. The cache lifetime is 90 seconds. The refresh interval is 30 seconds.
   No refresh stacks while the previous one is still running; one task runs
   per eligible Penny session and is cancelled at session end. Failures are
   recorded and surfaced; the next interval retries without extra retries or
   backoff loops.
7. No state is written to disk for the footer; the snapshot is session-local.
   Refresh errors are recorded as a redacted message (slice/source and
   exception type, never the credential) and a warning is emitted through
   the plugin host at most once per distinct error.

## 8. Error handling and rollback

| Failure | Behavior |
|---|---|
| Mahavishnu MCP unreachable | Fleet fragment becomes `fleet ?` after the stale window; `/fleet` reports snapshot unavailable; no crash. |
| Services report partial / cut off | Treat as incomplete: footer `fleet ?`; `/fleet` uses `configured_services` to fill missing rows as `unk`/`down` and prints the error note. |
| `warming_up` / `healthy` / `failed` status aliases | Normalized as in §6.2; `warming_up` renders `warn`, never an unhandled state. |
| Activity tool auth absent, wrong identity mode, or returns denial (`RuntimeError`/`data is None`/truthy status) | Last fragment is omitted; `/activity` reports unavailable/configuration; fleet remains usable. |
| Activity tool schema/parse failure | Catch client errors including `httpx2.HTTPError` and treat activity as unavailable; never fabricate an empty event list. |
| Redis/EventBridge unreachable (`bus_reachable is False`) | `/activity` reports bus unavailable; fleet unaffected. |
| A component is `degraded`/`unhealthy`/`warming_up`/`unknown`/`disabled` | Footer names the first non-healthy non-disabled component or shows `off`/`fleet ?`; `/fleet` shows the mapped status. |
| Footer segment callable raises | It catches and returns its safe fallback (`fleet ?` or `''`); Pax never renders a `!ExceptionName` for this plugin. |
| Footer refresh task raises | The loop catches and records the redacted error per read; the affected slice becomes stale/unknown; no unhandled task exception. |
| Terminal/control characters in bus data | Sanitized with `terminal_text(..., keep='')`/equivalent and cell-width capped before any display. |
| Pax upgrade moves a patched internal | New reads use guarded `getattr`/`callable` access; existing unguarded task-view targets are smoke-tested; footer fragments and `/fleet` remain independent. |

**Rollback.**

- **Plugin/launcher changes:** revert the tracked `.pax/home-assets/pax/`
  files and republish; no persistent state exists to clean up.
- **Phase 0 Mahavishnu server changes:** revert the Mahavishnu commits
  (`ecosystem_status.py`, `ecosystem_tools.py`, `bodai_subscriber.py`,
  `canonical.py`, `bodai_activity_tools.py`, `tool_versions.py`), regenerate
  the MCP surface fixture, and restart/redeploy the MCP server. The new
  `exclude_topic_prefixes`/`configured_services` fields are additive, so an
  older client is unaffected; the plugin must tolerate an older server
  (treat missing fields as incomplete) during a partial rollback.
- Before Phase 1/3 edits, reconcile any home-asset drift so a later publish
  cannot overwrite home-only features; record the reconciled files in the
  rollback note.

## 9. Deferred

- Porting the Claude-specific 5-hour/weekly quota bars. Pax has context and
  cost fields, but no equivalent stable meter band; this needs its own data
  source decision.
- External-event desktop notifications or a notification policy for Bodai
  workflow events.
- Per-task stage names from an actual workflow stage field, if Pax later
  exposes one.
- A web side panel or full-screen dashboard for the fleet; this design uses
  the supported footer and slash-command surfaces.
- Fixing the activity tool's denied-call response schema for unauthenticated
  clients; this design handles the denial defensively instead.
- `/activity --all` for hook events; default filtering is the design for now.

## 10. References

- Archived source design and plan (kept as history, not implementation
  authority): `docs/specs/.archive/2026-07-15-constellation-tui-design.md`,
  `docs/plans/.archive/2026-07-15-constellation-tui.md`.
- Current Penny plugin and launcher: `.pax/home-assets/pax/plugins/penny.py`,
  `.pax/home-assets/pax/penny-pax-launch.py`, `.pax/home-assets/pax/README.md`.
- Current fleet order and health: `settings/mahavishnu.yaml`,
  `mahavishnu/core/config.py`, `mahavishnu/core/ecosystem_status.py`,
  `mahavishnu/core/fleet_banner.py`.
- Current activity tool and EventBridge reader:
  `mahavishnu/mcp/tools/bodai_activity_tools.py`,
  `mahavishnu/core/events/bodai_subscriber.py`,
  `mahavishnu/core/events/canonical.py`.
- Pax plugin API documentation: installed
  `pydantic_ai_pax/_docs/writing-plugins.md` and `_docs/reference.md`.
- Decisions: `docs/decisions/2026-08-25-bodai-tui-contract.md`,
  `docs/decisions/2026-12-11-pax-main-harness-adoption.md`,
  `docs/decisions/2026-12-19-pydantic-ai-pax-only-focus.md`.

## 11. Review reconciliation (2026-12-21)

A four-reader pass (generalist, TUI lens, factual audit, implementation lens)
was run against the installed Pax package, the live Mahavishnu server, and
the repository before activation. The reconciled changes in this revision:

- Truthful event time: no decode-time `now`; explicit producer timestamp ->
  stream-id estimate -> normalize UTC-aware; `last`/`/activity` sort and
  display that time only.
- Activity scanning moves into `mahavishnu/core/events/bodai_subscriber.py`:
  exclusive reverse cursor, page/deadline bounds, pre-decode topic exclusion,
  log suppression, and typed `scanned`/`truncated` fields; heartbeats are
  excluded by Penny.
- Bus-derived strings are sanitized for terminal control characters and
  cell-width truncated; payload summaries use the allowlist only, with
  secret-key redaction.
- The auth contract records the verified-identity-mode and least-privilege
  credential prerequisite, truthy denial detection, FastMCP `RuntimeError`
  denial shape, `Root` dataclass normalization, and HTTP-error catching.
- `/fleet`/`/activity` return plain text in non-terminal (web) sessions;
  `get_status_segments()` is called once at load; segment callables catch
  their own errors.
- Status mapping includes `warming_up`, normalized aliases, and reachability
  precedence; `configured_services` is the server-supplied order/count;
  snapshot carries `errors`.
- Footer budgets are reduced to 22 + 24 cells with cell-width truncation
  that preserves `+N`, validated for visibility at 120 columns; `/tasks`
  targets Pax's fixed 34-column sidebar with tokens on the second line and
  cached usage reads.
- Refresh lifecycle is specified: stored handle, cancel-and-await on session
  end, per-slice generations, no stacking, redacted error reporting.
- Home-asset drift must be reconciled before publishing; validation commands
  use the real `check_mcp_tool_surface.py --fixture` form, include the
  affected Mahavishnu suites and repo quality gates, and use the runnable
  README/Pax-interpreter smoke path for the plugin/launcher.
