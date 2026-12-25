---
status: active
role: implementation
kind: plan
date: 2026-12-20
last_reviewed: 2026-12-21
superseded_by:
blocks_on: []
authorization: authorized
topic: constellation-tui
title: "Pax Constellation Layout Implementation"
related:
  - docs/specs/2026-12-20-pax-constellation-layout-design.md
  - docs/decisions/2026-08-25-bodai-tui-contract.md
  - docs/decisions/2026-12-11-pax-main-harness-adoption.md
  - docs/decisions/2026-12-19-pydantic-ai-pax-only-focus.md
---

# Pax Constellation Layout Implementation

> **Approved 2026-12-21 after the multi-reviewer pass.** Every prerequisite
> and validation command below is the reconciled version described in the
> design spec's §11.

## 1. Outcome

The operator gets the old Constellation reading model on Pax's actual
surfaces: a compact fleet/activity footer fragment, an aligned `/fleet`
detail panel, an `/activity` recent-event panel, and `/tasks` rows that show
the task facts the old subagent rows carried. No Claude Code hook, statusline
script, or OSC 777 emitter is restored.

**How we will know:**

- The Pax footer renders `fleet N/M` and a most-recent activity fragment from
  an in-process cache, without blocking the footer.
- `/fleet` shows the configured components in canonical order with
  Bodai-Kit last and aligned status columns.
- `/activity` shows recent non-hook Bodai events and reports unavailable
  states honestly.
- `/tasks` rows show agent/id/elapsed/token-count/activity using Pax task
  data.

## 2. Goals

1. Port the old three-surface information architecture onto Pax's existing
   footer, slash-command, `/tasks`, and notification surfaces.
2. Keep all footer reads synchronous and cheap; do all MCP work in an
   in-process session refresh task.
3. Reuse Mahavishnu's canonical ecosystem status and Bodai activity tools,
   with the small prerequisite fixes needed for honest results.
4. Render the fleet in the canonical order with Bodai-Kit last.
5. Preserve the plugin and launcher safety patterns already used by Penny:
   guarded new attribute access, no daemon, no persistent footer state, and
   manual publishing through `scripts/publish_home_assets.py`.

## 3. Non-Goals

- Claude Code `statusLine`, `subagentStatusLine`, OSC 777, `.claude/hooks/`,
  or changes to `~/.claude/scripts/session_progress_real.py`.
- A new Textual app, full-screen dashboard, web side panel, or second TUI.
- A new Redis subscriber, long-running daemon, or new event transport.
- Replacing Pax's status-row layout, colors, or history behavior.
- Porting the Claude-specific five-hour/weekly quota bars in this pass.
- Inventing workflow stage names for Pax tasks.
- Adding custom external-event notifications.

## 4. Current Findings

- The old Constellation design and plan are archived and untracked at
  `docs/specs/.archive/2026-07-15-constellation-tui-design.md` and
  `docs/plans/.archive/2026-07-15-constellation-tui.md`. They were written
  for Claude Code and name files/surfaces that are retired or absent
  (`mahavishnu/constellation/`, `.claude/hooks/mahavishnu-activity-stream.py`,
  `session_progress_real.py` integration). They are source material only.
- The current Pax-native plugin is `.pax/home-assets/pax/plugins/penny.py`.
  It already draws the startup snapshot and implements `/fleet` by calling
  `mahavishnu_ecosystem_status(sections=["services"])`. `Penny` currently
  has no explicit `scope` (Pax defaults it to `session`); `/fleet` is gated
  on `PENNY_LAUNCH == "1"` and the welcome work is gated on launcher + TTY.
- The current fleet order is Mahavishnu, Session-Buddy, Akosha, Crackerjack,
  Oneiric, Bodai-Kit. Bodai-Kit is `required: true` and health-only in the
  startup snapshot (`n/a / health`) because its MCP runs over stdio.
- Pax `0.83.1.dev19+3bd97c5e34` exposes:
  - `get_status_segments()` for muted footer fragments, repainted about ten
    times a second while working; fragments must be synchronous and cheap.
    Plain fragments are joined with `" | "`; there is no width argument.
    Pax calls `get_status_segments()` once at plugin load and repaints by
    calling the returned zero-argument callables.
  - `get_commands()` for slash commands; command text is escaped, while
    Penny's `/fleet` pattern prints a Rich panel to `host.console`. In
    non-terminal consoles (for example `penny --web`) that printed output is
    not returned as `CommandEnd.output`; commands must return plain text
    there.
  - `host.tasks.listing()` / `TaskInfo` for `/tasks`; `TaskInfo.usage` is
    available, and task rows are already patched by Penny's launcher
    (`_patch_tasks`, `_patch_task_view`). `_panel_row` receives a
    `DelegationTask`; `_row_lines` receives a `Row` with `.info` (`TaskInfo`)
    and renders into a fixed 34-column sidebar (hidden below 72 terminal
    columns).
  - Built-in `notifications` and `terminal_status` plugins that cover
    Pax-local turn/permission/state moments; external Bodai notifications are
    not covered.
- `mahavishnu_ecosystem_status` currently collects all sections before
  filtering the response, and `_collect_services` returns results in
  probe-completion order rather than configured order. A cut-off services
  section can return a partial map; `errors` is already selectable, and the
  response needs `configured_services` so clients do not keep a second
  component order.
- `mahavishnu_get_bodai_status` reads the newest `count` envelopes with no
  topic filter and caps each source at 20; hook and heartbeat events dominate
  the stream (1995 of the first 2000 envelopes in the fleet-standardisation
  measurement are hooks; the live stream also carries many
  `session_buddy.publisher.heartbeat` events). The single reverse read has no
  cursor/paging seam (`read_bodai_events_since(newest=True)` does one
  `XREVRANGE`). Flat-field decoding synthesizes `headers.timestamp` at read
  time, so displayed event times can be false. With
  `auth=os.environ.get("MAHAVISHNU_OPERATOR_CREDENTIAL")` the tool returns
  the expected `sources` list (as FastMCP `Root` dataclasses or mappings) in
  verified identity mode; the committed `claimed` mode needs `user_id`. A
  denied call can raise FastMCP's structured-output `RuntimeError` as well as
  yielding `data=None`, and callers must normalize both shapes.
- The tracked home assets currently drift from the installed copies
  (`run_summary.py` and `penny-pax-launch.py`), with home-only launcher features
  not in git; publishing before reconciling would overwrite them.

## 5. Implementation Phases

### Phase 0 — Mahavishnu prerequisite fixes and home-asset reconciliation

**Goal:** Make the two MCP reads reliable and truthful enough for the Pax
layout, and reconcile tracked home assets before any edit or publish.

**Tasks:**

1. In `mahavishnu/core/ecosystem_status.py`, return the services map in the
   configured `names` order from `_collect_services`, preserving the partial
   map on a timeout but in deterministic order. Return the resolved
   configured order as `configured_services: list[str]` alongside `services`.
   Add a unit test pinning the order to `DEFAULT_FLEET_SERVICES` and a test
   with a non-default fleet configuration.
2. Add a focused services/errors collection path for
   `mahavishnu_ecosystem_status(sections=["services", "errors"])` that avoids
   collecting unrelated sections and preserves the report envelope's
   `status` and recommendations semantics. `errors` is already copied when
   requested; keep it available and add a regression test. Add a test that a
   slow unrelated section cannot starve a services-only request, and include
   `tests/unit/test_mcp_ecosystem_tools.py` and
   `tests/unit/test_ecosystem_status.py` in the validation set.
3. In `mahavishnu/core/events/canonical.py` and
   `mahavishnu/core/events/bodai_subscriber.py`, stop fabricating decode-time
   timestamps for flat-field events. Use the authored producer timestamp
   when present, otherwise the Redis stream message-id millisecond prefix as
   an estimated event time; normalize to UTC-aware and reject unusable or
   mixed-naive timestamps rather than crashing sorting. Add tests for an old
   flat-field event, mixed offsets, and an unknown timestamp.
4. Add a paged reverse-reader API in
   `mahavishnu/core/events/bodai_subscriber.py` with an exclusive `before_id`
   cursor (XREVRANGE max is inclusive), page size 500, maximum 40 pages /
   20,000 raw envelopes / 4-second monotonic deadline, one reused Redis
   client per call, topic-prefix exclusion before decoding, and suppression/
   aggregation of per-envelope conversion logging during a scan. Return
   entries in oldest-first arrival order.
5. In `mahavishnu/mcp/tools/bodai_activity_tools.py`, add optional
   `exclude_topic_prefixes` to `collect_bodai_activity` and the MCP tool,
   applied while reading and before grouping/the per-source cap. Use the
   paged reader from task 4; `count` means matching events requested. Add
   `scanned: NotRequired[int]` and `truncated: NotRequired[bool]` to
   `BodaiActivityDict`, with `truncated` true only when a bound stopped the
   scan before the stream was exhausted. Update the docstring, no-`Any`
   schema tests, and add tests for hook-heavy, all-hook, heartbeat-heavy,
   truncated, and multi-page cases. Add `tests/unit/test_bodai_subscriber.py`
   and the subscriber file to Required Code Changes.
6. Confirm and document the activity client shapes: `sources` is a list,
   `services` is a mapping; normalize FastMCP `Root`/`Root_2` dataclasses
   with `dataclasses.asdict` or recursively, not `.model_dump()`; a denied
   call may raise `RuntimeError` during structured-output validation; a
   success has `status=None`/`error_code=None`, so denial checks require
   truthy values. Add a client-level test covering a successful call, a
   denied call (`RuntimeError`), and the `Root` normalizer.
7. Record and verify the activity auth prerequisite: the server must run in
   verified identity mode (`MAHAVISHNU_IDENTITY__MODE=verified`) with a
   credential/principal holding `READ_EVENT_BUS` (preferably a dedicated
   read-only principal, not admin). In `claimed` mode a credential alone is
   `AUTH_REQUIRED`. Add an end-to-end `fastmcp.Client` test with
   `AuthContextMiddleware` for the exact Penny call, and ensure the plugin
   reports a configuration error when the prerequisite is absent.
8. Reconcile the home-asset drift before Phase 3/4: run
   `uv run python scripts/publish_home_assets.py --check`, review the diffs
   (`pax-plugins: run_summary.py`, `pax/penny-pax-launch.py`), port the home-only
   launcher/run_summary behavior into tracked `.pax/home-assets/pax/` (or
   record an explicit disposal), and require zero drift before editing the
   launcher or publishing. Record the reconciled files in the rollback note.
9. Bump the changed MCP tool versions in
   `mahavishnu/mcp/tool_versions.py`: `mahavishnu_get_bodai_status` to at
   least `1.1.0` for the additive parameter/fields, and
   `mahavishnu_ecosystem_status` for its order/configured-services/section
   behavior change (proposed `1.2.0`), with the surface/version checks
   updated.

**Exit criteria:** The services report preserves configured order, carries
`configured_services`, and supports a focused section-scoped read; the
activity read uses truthful event times, excludes topics before the
count/cap, exposes typed `scanned`/`truncated`, and pages through the
EventBridge reader; the verified-mode/auth path has a client test; home-asset
drift is reconciled; both changes have focused tests.

#### Integration Contract

- **Triggered from**: `mahavishnu_ecosystem_status` and
  `mahavishnu_get_bodai_status` MCP calls from Penny.
- **Returns to / updates**: deterministic service maps + `configured_services`,
  section-scoped reports, truthful-time filtered activity lists with
  `scanned`/`truncated`; no new state.
- **Demonstrable by**: `uv run pytest` for the listed Mahavishnu status,
  subscriber, and activity tests plus a direct MCP call showing a non-hook
  event survives a hook-heavy window and carries a truthful event time.
- **Rollback signal**: existing status/activity tests pass and the new tests
  fail if the order/filter/time behavior regresses. Revert the Mahavishnu
  commits, regenerate the MCP surface fixture, and restart/redeploy the MCP
  server; the additive fields keep older clients compatible.
- **Observability added**: none beyond existing structured logs; per-envelope
  conversion logging is suppressed during scans.
- **Fulfils**: n/a — this plan declares no requirements in its frontmatter; this phase delivers spec §§4.5, 11.

### Phase 1 — Shared fleet/activity snapshot and footer fragments

**Goal:** `Penny` owns a session-local snapshot and exposes two cheap footer
fragments through Pax's `get_status_segments()`.

**Tasks:**

1. In `.pax/home-assets/pax/plugins/penny.py`, declare session scope on
   `Penny` and add a small in-process snapshot object with:
   - `services: dict[str, tuple[str, bool]]` (status, reachable),
     `configured_services: tuple[str, ...]`, `service_errors: list[object]`,
     `services_complete: bool`, `fleet_at: float | None`;
   - `last_event: dict[str, object] | None`, `event_at: float | None`,
     `bus_reachable: bool | None`, `activity_truncated: bool | None`,
     `activity_scanned: int | None`;
   - `last_error: str | None`, per-slice freshness/error state, and a
     per-slice start-time/generation counter so an older read cannot overwrite
     a newer live read;
   - an in-flight guard so refreshes do not stack.
     Define `services_complete` as a successful read with `service_errors == []`,
     `configured_services` present and every expected service present, and
     every entry parseable with a valid status and reachability; do not infer
     it from key presence alone.
2. Add pure formatting helpers for:
   - fleet aggregate text with status normalization and reachability
     precedence (`healthy`/`warming_up`/`failed` aliases; `disabled`->off;
     non-disabled unreachable->down; `ok`, `degraded`/`warming_up`, `unhealthy`,
     `unknown`), counting only healthy+reachable entries; output forms
     `fleet 6/6`, `fleet 5/6 !Oneiric`, `fleet 5/6 !FirstName+N`,
     `fleet 5/6 off`, `fleet ?`, capped at `FLEET_FRAGMENT_MAX = 22` cells
     with `+N` preserved when abbreviating a name;
   - selecting/normalising the newest usable activity event by normalized
     event time (producer timestamp, else stream-id estimate; UTC-aware only)
     and rendering `last HH:MM source topic`, sanitized and capped at
     `LAST_FRAGMENT_MAX = 24` cells using `cell_len`.
3. Add the shared typed MCP readers in this phase using `fastmcp.Client`
   with `auth=os.environ.get("MAHAVISHNU_OPERATOR_CREDENTIAL")` when set:
   - fleet: `mahavishnu_ecosystem_status`,
     `sections=["services", "errors"]`, `timeout_per_section_ms=6000`, under
     a 10-second client budget so a server report with `errors` and
     `configured_services` can return before the client cancels;
   - activity: `mahavishnu_get_bodai_status`, `count=100`,
     `exclude_topic_prefixes=["bodai.hooks.", "session_buddy.publisher.heartbeat"]`,
     under a 7-second budget.
     Run them concurrently; each updates only its slice. The fleet reader
     expects a mapping for `services`; the activity reader expects a **list**
     for `sources`; normalize `Root`/`Root_2` dataclasses with
     `dataclasses.asdict` or recursively. For both reads treat `is_error`,
     `data is None`, missing/wrong-typed required fields, truthy
     `status`/`error_code` denial fields, and a raised FastMCP
     structured-output `RuntimeError`/`ToolError` as errors, not empty
     success. Catch the existing client failure set plus
     `httpx2.HTTPError`/`HTTPStatusError` and record it per slice. Never
     store or log the credential.
4. Start the refresh task in `Penny.on_session_start` alongside the startup
   snapshot and before the welcome animation, only when the interactive
   predicate holds. Store the task handle on `self`, make start/reload
   idempotent, and in `on_session_end` cancel and await it with
   `CancelledError` suppressed. Catch and record errors as redacted
   slice/source + exception type messages; emit a warning through the plugin
   host (`self.host.warn` or the available plugin warning API) at most once
   per distinct error, never with the credential. Never leave an unhandled
   task exception.
5. Define one interactive predicate for the refresh task and footer segments
   (`PENNY_LAUNCH == "1"`, `sys.stdin.isatty()`, `host.console.is_terminal`),
   and gate the refresh task/segments on it. Commands remain
   `PENNY_LAUNCH`-gated as `/fleet` is today. Return two safe segment
   callables from `get_status_segments()` (Pax calls it once at load and
   repaints by calling the callables): fleet aggregate and last activity
   (`''` when absent). Each callable catches its own errors and returns its
   fallback; segments perform no I/O.
6. Add tests split into:
   - repo-venv pytest tests (with `importlib.util.spec_from_file_location`
     and minimal `pydantic_ai_pax` stubs, never a silent skip) for the pure
     helpers, snapshot, refresh lifecycle/cancellation/no-stacking/generation
     race, gating, time normalization, sanitization, status mapping,
     `Root`/denial handling, and order drift including missing/extra/non-default
     service configurations;
   - the Pax-interpreter compile/import/segment smoke check documented in
     `.pax/home-assets/pax/README.md` (not a pytest lane — its interpreter has
     no pytest).
     Cases: all-ok, `warming_up`, one degraded, multiple non-ok, disabled,
     empty map, partial map/errors, stale, hook+heartbeat filtering,
     newest-across-sources, mixed naive/aware/unknown timestamps, truncation
     at 22/24 cells, denial/`RuntimeError`/`data=None`, `Root` normalization,
     token formatting, sanitization with ESC/OSC/CR/LF/wide characters, and a
     120-column footer visibility reference check.

**Exit criteria:** The plugin compiles and imports under Pax; two fragments
are returned only in an eligible session; a seeded snapshot produces the
documented text; stale/partial snapshots produce `fleet ?` and no event text;
the returned callables never raise; refresh lifecycle and race tests pass.

#### Integration Contract

- **Triggered from**: Pax calls `Penny.get_status_segments()` once at plugin
  load; footer repaints call the returned zero-argument segment callables.
  `Penny.on_session_start` starts the refresh task and `on_session_end`
  cancels and awaits it.
- **Returns to / updates**: footer text and the in-process Penny snapshot
  only. No disk or database write.
- **Demonstrable by**: the new repo-venv unit test file and the
  Pax-interpreter compile/import/segment smoke check.
- **Rollback signal**: repeated refresh failures leave `fleet ?` and redacted
  error state; removing the plugin/launcher change removes the fragments.
- **Observability added**: refresh failures are recorded with the failing
  source (redacted) and warned through the plugin host; no new metric or
  external endpoint.
- **Fulfils**: n/a — this plan declares no requirements in its frontmatter; this phase delivers spec §§4.1, 4.3, 4.5, 6.1, 7, 8 and 11.

### Phase 2 — `/fleet` and `/activity` panels

**Goal:** The detailed views match the old Constellation information
hierarchy and report failure honestly.

**Tasks:**

1. Use the Phase 1 typed fleet/activity readers; do not implement a second
   MCP read layer in the panel phase. Keep status, reachability,
   completeness, `configured_services`, and errors available to the panels.
2. In `_show_fleet()`:
   - build the order from the server's `configured_services` (never a
     hard-coded list as authority); fill configured-but-missing rows as
     `unk`/`down`, keep any extra server entries before Bodai-Kit, and force
     Bodai-Kit last; if `configured_services` is absent, fall back to the
     returned map order and mark the snapshot incomplete;
   - align labels and statuses to fixed columns based on configured labels
     and the status vocabulary;
   - map status/reachability with the normalization and precedence in the
     spec (`disabled`->off, non-disabled unreachable->down, `healthy`->
     ok, `failed`->unhealthy, `warming_up`->warn, etc.);
   - print an incomplete-snapshot note when the report carries errors;
   - never print `ok` for an unread/unreachable service;
   - when `host.console.is_terminal` is false (web), return a plain-text
     rendering instead of printing a Rich panel.
3. Register `/activity` in `Penny.get_commands()` with `live=True` and the
   same `PENNY_LAUNCH` gate as `/fleet`.
4. Implement `_show_activity()` with the states from the spec: events,
   successful empty (`scanned == 0`), no recent non-hook events
   (`scanned > 0`, with truncated-scan note), bus unreachable, and
   auth/configuration/schema/client failure. Flatten `sources` lists, sort
   newest first by normalized event time with source/message-id tie-break,
   skip hook/heartbeat/unusable events, show at most eight rows, use only
   the allowlisted payload keys with secret-key redaction, and bound values
   by terminal cell width after sanitizing all bus-derived strings.
   When `host.console.is_terminal` is false, return plain text instead of a
   Rich panel.
5. Update `.pax/home-assets/pax/README.md` with the new commands, fragment
   behavior, the launcher/TTY gate, non-terminal plain-text behavior, and
   the corrected smoke-check instructions.
6. Add command-handler tests with fake success, empty, all-hook/non-hook
   empty, truncated, unreachable, denied/schema-invalid/`RuntimeError`, and
   non-terminal console results; tie them to the validation matrix.

**Exit criteria:** `/fleet` renders aligned rows in canonical order with
Bodai-Kit last and handles partial/missing/extra services; `/activity`
distinguishes events, empty, non-hook empty, truncated, bus down, and
auth/configuration/schema failure; both commands produce output in
non-terminal sessions.

#### Integration Contract

- **Triggered from**: operator typing `/fleet` or `/activity` in a Penny
  session; the command handlers call the bounded MCP helpers.
- **Returns to / updates**: Rich panels printed to a terminal `host.console`,
  or plain-text command return values in non-terminal sessions; plus the
  in-process snapshot on a successful live read.
- **Demonstrable by**: command-handler tests with fake success, empty,
  unreachable, non-terminal, and denied/schema-invalid results; then the real
  commands in a Penny session.
- **Rollback signal**: command returns a clear unavailable message and
  records the failing source; no stale success is printed.
- **Observability added**: failure/error messages are visible in command
  output; no new metric.
- **Fulfils**: n/a — this plan declares no requirements in its frontmatter; this phase delivers spec §§4.2, 4.5, 6.2, 6.3, 7 and 11.

### Phase 3 — `/tasks` Constellation row layout

**Goal:** Pax's existing `/tasks` view carries the old subagent row's
information without inventing fields or overflowing its 34-column sidebar.

**Tasks:**

1. Add a pure token-format helper for positive `RunUsage.total_tokens`:
   `< 1000` -> `{N} tok`, `< 1_000_000` -> `{X.Y}k tok`, otherwise
   `{X.Y}m tok`; omit zero/unknown.
2. Add a per-task cached token-total path so live panel/task-view paints do
   not rescan a running task's message history on every call. Populate from
   `TaskInfo.usage` / the task catalog's usage read
   (`self.info(record).usage` or `self._usage(record)`), and clear/update it
   with the task generation.
3. Extend `_patch_tasks`'s `_panel_row` in
   `.pax/home-assets/pax/penny-pax-launch.py` to read the cached/task-catalog
   usage and append the compact token count after the mode and before the
   state, preserving the existing glyph, name, id, elapsed, mode, and
   activity order.
4. Extend `_patch_task_view`'s `_row_lines` to render the 34-column sidebar:
   keep the existing head line (`{agent} {id[:8]}` without brackets and
   `format_duration` age), append `· {tokens}` to the second line after
   state/mode, measure with `cell_len`, and omit the token suffix before
   overflowing the sidebar. Do not treat terminal width 80/100/120 as the
   sidebar width; test widths below 72 (sidebar hidden), 72, 100, and 120.
5. Use guarded `getattr` access for new usage reads. Do not describe the
   existing `_patch_task_view` as fully guard-protected; it currently
   replaces its targets unconditionally.
6. Leave background-tool rows, selected-row markers, the descendants suffix,
   and the existing activity/task-family colour mapping unchanged. Add
   synthetic tests in `tests/unit/scripts_tests/test_pax_penny_constellation.py`
   (or the documented repo-venv stub path) for running, settled, zero-usage,
   legacy/unknown usage, wide-character names, and the four sidebar widths.

**Exit criteria:** `/tasks` and the task panel show a compact token count
when Pax reports usage, omit it when zero/unknown, and retain existing
controls and background rows without overflowing the 34-column sidebar or
the right-aligned duration.

#### Integration Contract

- **Triggered from**: Pax drawing `/tasks` and the task panel
  (`runtime.tasks.Tasks`, `ui.menus.task_view`).
- **Returns to / updates**: rendered row strings; no new state.
- **Demonstrable by**: synthetic row-format tests and a Penny `/tasks` smoke
  check during a delegated task.
- **Rollback signal**: the new usage reads omit the token suffix when the
  attribute is missing, and the launcher continues to import.
- **Observability added**: none beyond the rendered row itself.
- **Fulfils**: n/a — this plan declares no requirements in its frontmatter; this phase delivers spec §§4.3, 6.4 and 11.

### Phase 4 — Publish, docs, indexes, and operator verification

**Goal:** The tracked home assets, generated indexes, docs, and live operator
surfaces agree.

**Tasks:**

1. Verify the home-asset drift reconciliation from Phase 0 is clean
   (`publish_home_assets.py --check` reports no owned drift), then publish
   the tracked plugin and launcher with
   `uv run python scripts/publish_home_assets.py --publish`. Do not publish
   over unreconciled home-only features.
2. Regenerate and check the repository indexes and the MCP surface fixture:
   - `uv run python scripts/regenerate_plan_index.py`
   - `uv run python scripts/regenerate_execution_index.py`
   - `uv run python scripts/audit_plan_index.py`
   - `uv run python scripts/audit_doc_frontmatter.py`
   - `uv run python scripts/check_mcp_tool_surface.py --capture tests/fixtures/mcp_surface/tools_list.json`
     (requires all fleet servers in `SERVER_URLS` reachable)
     then check offline with
     `uv run python scripts/check_mcp_tool_surface.py --fixture tests/fixtures/mcp_surface/tools_list.json`.
     The generated indexes and surface fixture are committed, not hand-edited.
3. Run the targeted tests, the repo quality gates (`uv run ruff check mahavishnu tests`, `uv run ty check mahavishnu`, `crackerjack run -v -t`
   or the equivalent coverage-floor gate), and the Pax-interpreter
   compile/import/segment smoke check; run a Penny session smoke check for
   the footer, `/fleet`, `/activity`, `/tasks`, and a non-terminal/web
   command call.
4. Confirm that no custom notification code was added and that Pax's
   built-in `notifications` / `terminal_status` remain the lifecycle
   surfaces; external Bodai notifications remain deferred.

**Exit criteria:** `publish_home_assets.py --check` reports no owned drift
after publish; the compile/import smoke check passes; the generated indexes
are current and audits pass; the quality gates pass; the operator can see
the new footer fragments and command panels in a fresh Penny process.

#### Integration Contract

- **Triggered from**: operator publishing home assets and starting a fresh
  Penny process.
- **Returns to / updates**: `~/.config/pydantic-ai-pax/plugins/penny.py`,
  `~/.local/bin/penny-pax-launch.py`, and the operator-visible surfaces.
- **Demonstrable by**: `uv run python scripts/publish_home_assets.py --check`
  and the Pax-interpreter compile/import smoke command.
- **Rollback signal**: tracked asset revert plus `--publish` restores the
  previous home copies; no persistent state exists to clean up. If Phase 0
  landed, revert its Mahavishnu commits too, regenerate the surface fixture,
  and restart the MCP server; the additive fields keep older clients
  compatible.
- **Observability added**: none.
- **Fulfils**: n/a — this plan declares no requirements in its frontmatter; this phase delivers spec §§7, 8, 9, 10 and 11.

## 6. Required Code Changes

- Modify `.pax/home-assets/pax/plugins/penny.py` — snapshot refresh, footer
  fragments, aligned `/fleet`, `/activity` command and panels.
- Modify `.pax/home-assets/pax/penny-pax-launch.py` — token count, cached usage,
  and row refinements for `/tasks` and task panel; reconcile the installed
  drift first.
- Modify `.pax/home-assets/pax/README.md` — new commands, footer fragments,
  corrected smoke check, and operational notes.
- Reconcile `.pax/home-assets/pax/` with installed `run_summary.py` and
  `penny-pax-launch.py` home-only changes before editing/publishing.
- Modify `mahavishnu/core/ecosystem_status.py`,
  `mahavishnu/mcp/tools/ecosystem_tools.py` (or the focused service path) —
  canonical services order, `configured_services`, and section-scoped
  collection.
- Modify `mahavishnu/core/events/canonical.py` and
  `mahavishnu/core/events/bodai_subscriber.py` — truthful event time, paged
  reverse reader, pre-decode topic exclusion, and scan log suppression.
- Modify `mahavishnu/mcp/tools/bodai_activity_tools.py` — `exclude_topic_prefixes`,
  bounded scan via subscriber reader, typed `scanned`/`truncated`, docs.
- Modify `mahavishnu/mcp/tool_versions.py` — bump the changed tool versions.
- Regenerate `tests/fixtures/mcp_surface/tools_list.json` for the changed
  tool signatures.
- Add tests:
  - `tests/unit/scripts_tests/test_pax_penny_constellation.py` (or a
    documented repo-venv stub path) for helpers/snapshot/commands/token
    formatting/sanitization/lifecycle/width cases;
  - `tests/unit/test_bodai_subscriber.py` for reverse paging, event-time
    precedence, and scan bounds;
  - Mahavishnu tests for `tests/unit/test_mcp_ecosystem_tools.py`,
    `tests/unit/test_ecosystem_status.py`,
    `tests/unit/test_ecosystem_status_services.py`,
    `tests/unit/test_pool_bootstrap_fleet_banner.py`, and the existing
    activity `no_any`/auth-gate suites;
  - client-level tests for FastMCP `Root` normalization, denied
    `RuntimeError`, and verified-mode auth.
- Regenerate `docs/plans/PLAN_INDEX.md` and `docs/plans/EXECUTION_INDEX.md`.
- No changes to Pax's installed package, or to the archived Constellation
  files.

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence |
|---|---|---|
| `uv run pytest tests/unit/test_ecosystem_status_services.py tests/unit/test_ecosystem_status.py tests/unit/test_mcp_ecosystem_tools.py tests/unit/test_pool_bootstrap_fleet_banner.py -q --no-cov` | Existing fleet order/Bodai-Kit/section tests pass | command output |
| `uv run pytest tests/unit/test_bodai_subscriber.py tests/unit/mcp/tools/test_bodai_activity_tools.py tests/unit/mcp/tools/test_bodai_activity_tools_no_any.py tests/unit/mcp/tools/test_bodai_activity_tools_auth_gate.py tests/unit/test_mcp_tool_surface.py` plus new multi-page/reverse/event-time tests | Paging, topic filter, truthful timestamps, schema/no-`Any`, auth, ordering, and section tests pass | command output |
| `uv run pytest tests/unit/scripts_tests/test_pax_penny_constellation.py` (documented repo-venv stub path) | Fleet formatting, gating, staleness, hook/heartbeat filtering, event ordering, sanitization, lifecycle/race, root/denial normalization, and token formatting pass | pytest output |
| Pax-interpreter smoke: run the heredoc in `.pax/home-assets/pax/README.md` §Editing and testing, plus assert the plugin's `CORE_COMPONENTS` keys end with `bodai-kit` | Installed/tracked plugin and launcher compile and import; six-component order ends with Bodai-Kit | command output |
| `uv run python scripts/publish_home_assets.py --check` | No owned drift after reconciliation and publish | command output |
| Footer width capture at 80/100/120/160 cols | At 120 cols with default fields the fleet fragment (including warning form) is visible; no control-character leakage; `fleet ?`/fragments behave as specified | captured output |
| `uv run python scripts/regenerate_plan_index.py --check` and `scripts/regenerate_execution_index.py --check` | Indexes are current | command output |
| `uv run python scripts/check_mcp_tool_surface.py --fixture tests/fixtures/mcp_surface/tools_list.json` and `tests/unit/test_mcp_tool_surface.py` | Captured tool surface matches the changed tool signatures (capture itself requires all fleet servers reachable) | command output |
| `uv run ruff check mahavishnu tests`, `uv run ty check mahavishnu`, `crackerjack run -v -t` (or the coverage-floor gate) | Quality gates green | command output |
| `uv run python scripts/audit_plan_index.py` and `scripts/audit_doc_frontmatter.py` | Both exit 0 | command output |
| Penny session: footer, `/fleet`, `/activity`, `/tasks`, plus a non-terminal/web command call | Fragments appear; panels render in terminal and return plain text in web; unavailable states are explicit | operator screenshot/transcript |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Hook/heartbeat flood makes activity empty or noisy | High if server filter is omitted | Phase 0 server-side `exclude_topic_prefixes` (`bodai.hooks.`, `session_buddy.publisher.heartbeat`) plus bounded reverse reader in `bodai_subscriber.py` before grouping/cap; test hook-heavy, all-hook, heartbeat, and truncated streams. |
| Flat-field `decode-time` timestamps make `last`/order false | High if left unfixed | Phase 0 event-time precedence (authored timestamp -> stream-id estimate, UTC-aware), reject unusable times, tests for old flat events/mixed offsets. |
| Scan decodes/logs too much on the server event loop | Medium/High | Exclusive cursor, 500-per-page/40-page/20,000/4s bounds, pre-decode topic exclusion, one client, suppressed conversion logging, performance tests. |
| `mahavishnu_get_bodai_status` auth/schema failure | Medium | Require verified identity mode with a credential/principal holding `READ_EVENT_BUS` (prefer dedicated read-only); handle `RuntimeError` denial, `data=None`, `Root` dataclasses, and `httpx2.HTTPError`; configuration-error state; no credential in logs. |
| Unrelated sections slow `/fleet` or starve the client budget | Medium | Phase 0 focused services/errors fast path, explicit error propagation, `timeout_per_section_ms=6000` under 10s client budget; slow-section test. |
| Partial services map reads as healthy | Medium | Request `errors`, use `configured_services`, define `services_complete` from errors + expected names + parseable entries/reachability, render `fleet ?` and missing `/fleet` rows. |
| Status aliases such as `warming_up` are mishandled | Medium | Normalize `healthy`/`warming_up`/`failed`; explicit mapping and reachability precedence in both footer and `/fleet`; tests. |
| Footer segment causes session overhead or hides at common widths | Medium | One in-process task, 30s interval, concurrent bounded reads, cancelled at session end; reduced 22+24-cell budgets with cell width and +N preservation, verified at 120 cols; every segment catches errors. |
| Home-asset publish overwrites home-only features | High if drift unresolved | Phase 0 reconcile `publish_home_assets.py --check` drift (`run_summary.py`, `penny-pax-launch.py`) into tracked assets before Phase 3/4; require clean check before publish; record rollback. |
| Pax upgrade moves `/tasks` internals | Medium | Extend existing guarded patches where present; use `getattr` for new reads; smoke check after upgrade; 34-column sidebar model verified against installed Pax. |
| Token suffix overflows `/tasks` sidebar | High if gap not adjusted | Put tokens on the second line, measure with `cell_len`, omit suffix before overflow, cache usage per generation; test widths below 72/72/100/120. |
| Web/non-terminal command returns no output | Medium | Gate footer/refresh on interactive predicate; return plain-text renderings from command handlers when `host.console.is_terminal` is false; test non-terminal result. |
| Fleet order drifts from Mahavishnu config | Medium | Phase 0 returns `configured_services` in configured order; runtime tests include missing/extra/non-default config; no hard-coded second authority. |
| Terminal-control or wide characters in bus strings | Medium | Sanitize all bus-derived strings with `terminal_text(..., keep='')`/equivalent, collapse CR/LF, cap by cell width, allowlist-only payload keys with secret redaction; tests. |
| Refresh lifecycle/race leaks a task or regresses state | Medium | Store task handle, cancel and await on session end, per-slice generation checks, no stacking, lifecycle/race tests. |

## 9. Decision Rule

This plan is done when the footer fragments, aligned `/fleet`, `/activity`,
and `/tasks` token layout are working in a fresh Penny session and the
validation matrix is green. If scope pressure forces a cut, Phase 0 and the
Phase 1 footer/snapshot work are the minimum viable prerequisites; `/tasks`
token layout (Phase 3) can follow independently because `/tasks` already
functions without token counts.

## 10. Resolved review items (2026-12-21)

- Footer `StatusLink` to a local health surface: deferred until such a surface
  exists; none is in scope here.
- External Bodai notification policy: deliberately deferred (§9 of spec).
- Activity tool denied-call response schema: still a separate Mahavishnu
  follow-up; this design handles the current client behavior defensively.
- `/activity --all` flag: deferred; default filtering is the design for now.
- Multi-reviewer pass: reconciled into spec §11 and this plan's prerequisites
  and validation commands.
