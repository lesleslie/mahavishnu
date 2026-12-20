---
status: draft
role: canonical
kind: spec
date: 2026-12-20
last_reviewed: 2026-12-20
superseded_by:
blocks_on: []
topic: constellation-tui
title: "Pax Constellation Layout"
related:
  - docs/plans/2026-12-20-pax-constellation-layout.md
  - docs/decisions/2026-08-25-bodai-tui-contract.md
  - docs/decisions/2026-12-11-pax-main-harness-adoption.md
  - docs/decisions/2026-12-19-pydantic-ai-pax-only-focus.md
---

# Pax Constellation Layout

**Status:** draft. This is a fresh Pax-native design, not a revival of the
archived Claude Code plan. It ports the old Constellation layout to the
surfaces Pax actually exposes. It is not approved for implementation until
the multi-reviewer pass is reconciled.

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
  work inside `get_status_segments`.
- A component added to a second hard-coded order that is not checked against
  the canonical Mahavishnu fleet config.

## 4. Verified Pax surfaces and constraints

Verified against the installed Pax `0.83.1.dev19+3bd97c5e34` on Python
3.15.3 on 2026-12-20, plus the live Mahavishnu MCP server at
`127.0.0.1:8680` and the repository code named below.

### 4.1 Footer status row — `get_status_segments()`

Pax's footer already owns the context, output-token, cost, activity, model,
and workspace fields. A plugin contributes short fragments through
`Plugin.get_status_segments()`. Each fragment is a zero-argument function
returning a short `str` or a `StatusLink`. All plugin fragments form the
configurable `plugins` group in `display.footer_fields`.

Verified constraints from `pydantic_ai_pax/ui/rendering/status.py`:

- The row is repainted about ten times a second while Pax works and once a
  second while idle. A segment must be cheap, synchronous, and free of
  blocking I/O.
- Plain plugin fragments are joined by Pax with `" | "` (`_plugin_fragments`).
  `StatusSegment` receives no width argument, so a segment cannot adapt to
  terminal width by itself.
- Fragments are muted; they do not get per-segment colors.
- The `plugins` group is hidden by the footer's fit rules when the terminal
  is narrow. A segment must therefore be useful even when it disappears, and
  must use a small fixed budget rather than an assumed width.
- `StatusLink` supports one HTTP(S) URL per fragment. Multiple fragments could
  each be links, but six per-component links in the footer would be clutter;
  the per-component link row is deliberately not reproduced.

The intended Pax shape is two fragments in the `plugins` group, shown by
Pax's own separator:

```text
fleet 6/6 | last 07:42 crackerjack workflow.completed
```

or, when something is not healthy:

```text
fleet 5/6 !Oneiric | last 07:42 crackerjack workflow.completed
```

Pax's built-in focus on the running sub-agent remains the always-on
per-task surface; the footer does not duplicate the old multi-row
`subagentStatusLine`.

### 4.2 Commands and panels

`get_commands()` registers slash commands. Pax displays command return
values as plain text and escapes control characters. Penny's existing
`/fleet` command prints a Rich panel directly to `host.console` and returns
`''`; that is the established pattern in `penny.py`, not a new one.

- `/fleet` is the detail view for the fleet summary fragment.
- `/activity` is the detail view for the event-tail fragment.
- Command handlers may be async and may read MCP with a bounded timeout.
- Both commands should use `live=True`, matching `/fleet`'s current pattern,
  so the editor remains live and a slow handler can be cancelled.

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
  `TaskInfo`, so `row.info.usage` is available there.
- `RunUsage.total_tokens` is the compact total. Omit the token segment when
  usage is zero or unknown.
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

`mahavishnu_ecosystem_status` with `sections=["services"]` is the intended
canonical fleet source. It currently has three properties the layout must
account for:

1. `_collect_services` fills its result map as concurrent probes finish, so
   the returned map is probe-completion order, not the configured order
   (`mahavishnu/core/ecosystem_status.py`).
2. The MCP tool filters `sections` only after `generate_report()` has
   collected every section; a slow unrelated section can consume the
   section budget.
3. A cut-off services section can return a partial map, and selecting only
   `services` hides the `errors` entry that would explain the omission.

**Prerequisites for this design:**

- Make `_collect_services` return its entries in the configured `names`
  order, and cover that with a test.
- Make `mahavishnu_ecosystem_status` collect only the requested sections (or
  otherwise avoid unrelated-section work on a services-only read), and
  return requested `errors` alongside `services`.
- Penny requests both `services` and `errors` and treats an incomplete map
  as incomplete, never as `N/N`.

The canonical order is Mahavishnu, Session-Buddy, Akosha, Crackerjack,
Oneiric, Bodai-Kit. Bodai-Kit is `required: true` and last. Its `/health`
returns `status: "ok"`; its startup row is health-only (`n/a / health`)
because its MCP runs over stdio.

#### Recent activity

`mahavishnu_get_bodai_status` reads the newest envelopes from the Oneiric
EventBridge and groups them by source. Verified facts:

- It reads the newest `count` envelopes, groups by source, and caps each
  source at `MAX_EVENTS_PER_SOURCE = 20`; it has no topic filter today. The
  `bodai.hooks.*` hooks dominate the stream (the current fleet-standardisation
  measurement found 1995 of the first 2000 envelopes are hooks), so
  client-side filtering after `count=20` cannot recover real events. A
  server-side topic-prefix exclusion is a prerequisite, applied while reading
  and before grouping/the per-source cap.
- Proposed tool extension: an optional `exclude_topic_prefixes` argument
  (Penny passes `["bodai.hooks."]`) with a bounded backward scan. `count`
  remains the number of matching events requested; the tool pages backwards
  until it has collected `count` matches or reaches a scan bound (proposed:
  20 pages / 20,000 raw envelopes / 4 seconds). The response reports
  `scanned` and `truncated` so a hook-heavy or all-hook window is visible as
  something other than a plain empty result.
- Without authentication, the tool returns a denial envelope that does not
  satisfy the declared return schema. The installed FastMCP client may
  surface this as `data=None` rather than raising; callers must check
  `is_error`, `data is None`, the denial fields (`status`/`error_code`), and
  `bus_reachable` before treating a result as a successful empty read.
- With `auth=os.environ["MAHAVISHNU_OPERATOR_CREDENTIAL"]`, the tool returns
  sources/events as FastMCP `Root` objects (and plain mappings are possible);
  the parser must normalise both.
- Sources are sorted alphabetically and each source's events are oldest-first.
  "Newest" requires flattening all sources and sorting by parsed timestamp.
- Hook/flat-field producers may carry a read-time timestamp rather than the
  original event timestamp; the display uses the header timestamp and notes
  that caveat.
- The old post-tool-use hook writes only a message-id cursor; it is not a
  suitable source for the visible tail by itself.

## 5. Surface mapping

| Old Constellation surface | Pax surface | Ported | Changed or dropped |
|---|---|---|---|
| `statusLine`: three meter bars + ecosystem summary + event tail | Footer `plugins` group via `get_status_segments()` | Compact `fleet` summary and `last` activity fragments | No five-line stack; Pax keeps context/cost; fragments are muted, single-line, and hide on narrow terminals |
| Clickable per-component ecosystem glyphs | Footer fragments + `/fleet` panel | `fleet` aggregate and component names in `/fleet` | Per-component footer links are intentionally omitted as clutter; `/fleet` carries the detail |
| `subagentStatusLine`: per-task rows with worker id, stage, activity, tokens, elapsed | Pax `/tasks` view and existing Penny launcher patches | Row grammar: status glyph, agent/id, elapsed, token count, mode; second line activity | No separate second statusline; use Pax's real agent names, not the old five workflow stages |
| `OSC 777` lifecycle toasts | Pax `notifications` + `terminal_status` | Existing Pax-local turn/permission/state notices | No custom OSC 777 emitter; external ecosystem notifications are deferred |
| `mahavishnu-activity-stream` style event tail | `/activity` command + status-row `last` fragment via `mahavishnu_get_bodai_status` | Most recent non-hook event and a recent-activity panel | No Redis subscriber process in Penny; server-side topic exclusion avoids hook flooding; errors are visible, not silent |

## 6. Layout specification

### 6.1 Footer fragments

The footer renders the `plugins` group after the built-in activity fields.
The two fragments are ordered fleet first, then last activity. Each uses a
fixed budget because Pax gives segments no width argument:

- `FLEET_FRAGMENT_MAX = 24` characters.
- `LAST_FRAGMENT_MAX = 44` characters.
- Pax joins the two with `" | "`; the whole group remains subject to Pax's
  existing fit/hide rules.

Fragments and the refresh task are registered only for a Penny launcher
interactive session: `PENNY_LAUNCH == "1"`, `sys.stdin.isatty()`, and
`host.console.is_terminal`. The existing `/fleet` command is launcher-only
(`PENNY_LAUNCH == "1"`) and does not require a TTY; `/activity` follows that
same command gate, while the footer/refresh requires launcher + TTY. Plain
`pax`, headless, and web sessions get no segments and therefore no permanent
`fleet ?`.

#### `fleet` fragment

Inputs: the cached canonical services map, the expected/configured service
list, its completeness flag, and its monotonic timestamp.

`services_complete` is defined as: the read succeeded (no transport, auth, or
schema failure), the report carries `errors == []`, every expected service is
present, and every entry has a parseable status and reachability value. Key
presence alone is not enough: Mahavishnu seals cut-off services into the map,
and the `errors` section is what distinguishes a partial report.

Formatting:

- Let `M` be the configured service count and `N` the number whose status is
  `ok`. If the read is complete and `M > 0`:
  - all `ok`: `fleet N/N`;
  - one non-ok, non-disabled service: `fleet N/M !Name`;
  - more than one: `fleet N/M !FirstName+N` (bounded);
  - only disabled services are non-ok: `fleet N/M off`;
  - cap the result at 24 characters (component names are short; truncate
    with an ellipsis if a future name would overflow).
- No cache, an empty configured map, an incomplete/partial map, or a cache
  older than 90 seconds: `fleet ?`.
- `disabled` services are not counted as healthy and are not named as
  failures.
- A segment never performs I/O; it only reads the in-process cache.
- The fragment is plain text. It does not attempt colored glyphs.
- `fleet N/N` is a health-read claim, not an MCP-readiness claim; Bodai-Kit
  is health-only in the startup snapshot and can read `ok` there.

#### `last` fragment

Inputs: the latest event from the cached authenticated
`mahavishnu_get_bodai_status` read (with `exclude_topic_prefixes=["bodai.hooks."]`).

Formatting:

- Skip `bodai.hooks.*` events and events with an unusable timestamp, source,
  or topic.
- Parse the header timestamp with `datetime.fromisoformat`, convert to local
  time, and render `last HH:MM source topic`. Keep the source and topic
  human-readable; do not use only the final topic segment (it is ambiguous
  for topics such as `mcp.tool.call`).
- Truncate to `LAST_FRAGMENT_MAX` with an ellipsis.
- No usable event, no cache, or stale data: return `''`; the fleet fragment
  still renders.
- The fragment never performs I/O.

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

- Render the configured order returned by the canonical services read, with
  Bodai-Kit last. Do not re-sort from a separate list in this panel.
- Align the label column to the longest component name and the status column
  to the longest label.
- Define one explicit mapping from MCP status and reachability to display
  labels:
  - `ok` -> `ok`;
  - `degraded` -> `warn`;
  - `unhealthy` -> `fail`;
  - `disabled` -> `off`;
  - `unknown` with `reachable == False` -> `down`;
  - `unknown` otherwise -> `unk`.
- If a configured component is missing from a partial map, include its row
  as `unk` (or `down` when the error identifies a transport failure) rather
  than omitting it.
- Missing or unreachable services never print `ok`.
- If the report carries `errors`, print a short incomplete-snapshot note
  instead of pretending the map is complete.
- Use the same bounded MCP read as the status cache, and refresh the cache
  after a successful read.

### 6.3 `/activity` panel

`/activity` is the detail view for the event tail:

```text
Bodai ecosystem · recent activity
07:42  crackerjack   workflow.completed    status=ok
07:39  mahavishnu    stage.completed       stage=verify
07:36  akosha        aggregation_finished  suite=quality
```

- Read `mahavishnu_get_bodai_status(count=100, exclude_topic_prefixes=["bodai.hooks."])`
  with the operator credential when present, using a bounded timeout.
- Distinguish the following states:
  1. events present;
  2. successful empty read (`bus_reachable is True`, no events); if the
     tool reports `truncated` and no non-hook events were found in the
     scanned window, say that rather than implying the whole bus is empty;
  3. event bus unavailable (`bus_reachable is False`);
  4. auth/schema/client failure (`is_error`, `data is None`, missing
     `sources`, or denial fields).
- Show newest first, up to eight rows, after flattening all sources and
  sorting by parsed timestamp. Tie-break by source name and message id.
- Skip events with unparseable/`unknown` timestamps. Display local `HH:MM`.
- Each row shows time, source, topic, and a compact payload summary. Use a
  small allowlist of scalar keys first (`status`, `workflow_id`, `stage`,
  `passed`, `failed`, `suite`, `tool_name`), then fall back to the first two
  sorted scalar keys; cap each value at 32 characters.
- If there are no events: `Activity: no recent events.`
- If the bus is unreachable: `Activity: event bus unavailable.`
- If auth/schema/client validation fails: a clear unavailable/configuration
  message; do not show an empty success state as if there were no events.
- A filter that removes all events is a successful empty state only when
  the underlying read was successful and `bus_reachable is True`.

### 6.4 `/tasks` row layout

Keep Pax's `/tasks` two-line row, and add the old Constellation row's missing
facts where Pax already has them. The real current shapes are:

```text
# panel row (one line)
{marker} {name} [{id[:8]}] {elapsed} · {mode} · {state}{suffix}

# /tasks view (two lines)
{marker}{indent} {glyph} {agent} {id[:8]}{gap}{age}
{indent}    {state}{mode}
```

The port adds a compact token suffix and makes the proposed layout explicit:

```text
  ❯ ● general-purpose [a1b2c3d4] 00:41 · 12.4k tok
      running: tool: grep
```

- Panel row: include `· {tokens}` when positive, before the state or after
  the mode so the existing glyph/name/id/elapsed reading order is preserved.
- `/tasks` view: compute the right-alignment `gap` after subtracting the
  token suffix length so the head remains exactly the available width; if
  the row is too narrow, omit the token suffix before clipping the name.
- Agent names are Pax agent names. Do not relabel them as constellation
  stages; a task has no such field.
- Token counts come from `TaskInfo.usage` / the task catalog's usage read:
  `usage.total_tokens` when positive, omitted when zero or unknown. The
  launcher patch must read `self.info(record).usage` or
  `self._usage(record)` in `_panel_row`, and `row.info.usage` in
  `_row_lines`.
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

1. `Penny` declares session scope and starts one in-process refresh task in
   `on_session_start` alongside the startup snapshot, before the welcome
   animation so it overlaps the animation rather than leaving the footer
   empty for several seconds. It is cancelled in `on_session_end`.
2. The refresh task runs two bounded reads concurrently:
   - `mahavishnu_ecosystem_status(sections=["services", "errors"], timeout_per_section_ms=6000)`
     under a 10-second client budget, so the server can return a report with
     `errors` before the client cancels; and
   - `mahavishnu_get_bodai_status(count=100, exclude_topic_prefixes=["bodai.hooks."])`
     under a 7-second client budget for the activity tail.
3. Each read updates only its own snapshot slice and records its timestamp,
   error, and completeness/bus-reachability state. A failed activity read
   never clears a good fleet snapshot and vice versa.
4. `get_status_segments()` reads only the in-process snapshot. It is
   registered only when the Penny launcher and interactive TTY conditions
   hold.
5. `/fleet` and `/activity` perform a bounded live read on demand and update
   the snapshot on success.
6. The cache lifetime is 90 seconds. The refresh interval is 30 seconds.
   No refresh stacks while the previous one is still running.
7. No state is written to disk for the footer; the snapshot is session-local.

## 8. Error handling and rollback

| Failure | Behavior |
|---|---|
| Mahavishnu MCP unreachable | Fleet fragment becomes `fleet ?` after the stale window; `/fleet` reports snapshot unavailable; no crash. |
| Services report partial / cut off | Treat as incomplete: footer `fleet ?`; `/fleet` fills missing configured rows as `unk`/`down` and prints the error note. |
| Activity tool auth absent or returns denial (`data is None`) | Last fragment is omitted; `/activity` reports unavailable/configuration; fleet remains usable. |
| Activity tool schema/parse failure | Catch the client error and treat activity as unavailable; never fabricate an empty event list. |
| Redis/EventBridge unreachable (`bus_reachable is False`) | `/activity` reports bus unavailable; fleet unaffected. |
| A component is `degraded`/`unhealthy`/`unknown`/`disabled` | Footer names the first non-healthy non-disabled component or shows `off`; `/fleet` shows the mapped status. |
| Footer refresh task raises | It catches and records the error per read; the affected slice becomes stale/unknown; no unhandled task exception. |
| Pax upgrade moves a patched internal | New reads use guarded `getattr`/`callable` access; existing unguarded task-view targets are smoke-tested; footer fragments and `/fleet` remain independent. |

Rollback is simply disabling or reverting the Penny plugin/launcher change.
No persistent state, database row, or external endpoint is created.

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

## 10. References

- Archived source design and plan (kept as history, not implementation
  authority): `docs/specs/.archive/2026-07-15-constellation-tui-design.md`,
  `docs/plans/.archive/2026-07-15-constellation-tui.md`.
- Current Penny plugin and launcher: `.pax/home-assets/pax/plugins/penny.py`,
  `.pax/home-assets/pax/penny-launch.py`, `.pax/home-assets/pax/README.md`.
- Current fleet order and health: `settings/mahavishnu.yaml`,
  `mahavishnu/core/config.py`, `mahavishnu/core/ecosystem_status.py`,
  `mahavishnu/core/fleet_banner.py`.
- Current activity tool: `mahavishnu/mcp/tools/bodai_activity_tools.py`.
- Pax plugin API documentation: installed
  `pydantic_ai_pax/_docs/writing-plugins.md` and `_docs/reference.md`.
- Decisions: `docs/decisions/2026-08-25-bodai-tui-contract.md`,
  `docs/decisions/2026-12-11-pax-main-harness-adoption.md`,
  `docs/decisions/2026-12-19-pydantic-ai-pax-only-focus.md`.
