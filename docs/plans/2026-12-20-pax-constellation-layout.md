---
status: draft
role: implementation
kind: plan
date: 2026-12-20
last_reviewed: 2026-12-20
superseded_by:
blocks_on: []
topic: constellation-tui
title: "Pax Constellation Layout Implementation"
related:
  - docs/specs/2026-12-20-pax-constellation-layout-design.md
  - docs/decisions/2026-08-25-bodai-tui-contract.md
  - docs/decisions/2026-12-11-pax-main-harness-adoption.md
  - docs/decisions/2026-12-19-pydantic-ai-pax-only-focus.md
---

# Pax Constellation Layout Implementation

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
  has no explicit `scope`; `/fleet` is gated on `PENNY_LAUNCH == "1"` and
  the welcome work is gated on launcher + TTY.
- The current fleet order is Mahavishnu, Session-Buddy, Akosha, Crackerjack,
  Oneiric, Bodai-Kit. Bodai-Kit is `required: true` and health-only in the
  startup snapshot (`n/a / health`) because its MCP runs over stdio.
- Pax `0.83.1.dev19+3bd97c5e34` exposes:
  - `get_status_segments()` for muted footer fragments, repainted about ten
    times a second while working; fragments must be synchronous and cheap.
    Plain fragments are joined with `" | "`; there is no width argument.
  - `get_commands()` for slash commands; command text is escaped, while
    Penny's `/fleet` pattern prints a Rich panel to `host.console`.
  - `host.tasks.listing()` / `TaskInfo` for `/tasks`; `TaskInfo.usage` is
    available, and task rows are already patched by Penny's launcher
    (`_patch_tasks`, `_patch_task_view`). `_panel_row` receives a
    `DelegationTask`; `_row_lines` receives a `Row` with `.info` (`TaskInfo`).
  - Built-in `notifications` and `terminal_status` plugins that cover
    Pax-local turn/permission/state moments; external Bodai notifications are
    not covered.
- `mahavishnu_ecosystem_status` currently collects all sections before
  filtering the response, and `_collect_services` returns results in
  probe-completion order rather than configured order. A cut-off services
  section can return a partial map.
- `mahavishnu_get_bodai_status` reads the newest `count` envelopes with no
  topic filter and caps each source at 20; hook events dominate the stream
  (1995 of the first 2000 envelopes in the fleet-standardisation measurement
  are hooks). Client-side filtering after `count=20` cannot recover non-hook
  events. With `auth=os.environ["MAHAVISHNU_OPERATOR_CREDENTIAL"]` the tool
  returns the expected `sources` shape (as FastMCP `Root` objects or
  mappings). A denied call can yield `data=None` without raising, so callers
  must check all failure shapes.

## 5. Implementation Phases

### Phase 0 — Mahavishnu prerequisite fixes

**Goal:** Make the two MCP reads reliable enough for the Pax layout.

**Tasks:**

1. In `mahavishnu/core/ecosystem_status.py`, return the services map in the
   configured `names` order from `_collect_services`, preserving the partial
   map on a timeout but in deterministic order. Add a unit test pinning the
   order to `DEFAULT_FLEET_SERVICES`.
2. Make `mahavishnu_ecosystem_status` avoid collecting unrelated sections
   when `sections` names a subset (for example an optional `sections`
   argument on `EcosystemStatusService.generate_report`, or a focused
   services collector), and include requested `errors` in the response.
   Add a test that a slow unrelated section cannot starve a services-only
   request.
3. In `mahavishnu/mcp/tools/bodai_activity_tools.py`, add an optional
   `exclude_topic_prefixes` parameter to `collect_bodai_activity` and the
   MCP tool, applied while reading and before grouping/the per-source cap.
   Add a bounded backward scan (proposed: 20 pages / 20,000 raw envelopes /
   4 seconds) so `count=100` means matching events requested, not just the
   newest raw envelopes. Return `scanned` and `truncated` metadata. Penny
   passes `["bodai.hooks."]`. Update the tool docstring and unit tests,
   including a hook-heavy window and an all-hook window.
4. Confirm the activity tool's success, empty-bus, unreachable-bus, denied,
   and schema-failure shapes so Penny can handle them explicitly.
5. Bump the changed MCP tool versions in `mahavishnu/mcp/tool_versions.py`:
   `mahavishnu_get_bodai_status` to at least `1.1.0` for the additive
   parameter, and `mahavishnu_ecosystem_status` for its order/section
   behavior change (proposed `1.2.0`), with the surface/version checks
   updated.

**Exit criteria:** The services report preserves configured order and
supports a section-scoped read; the activity tool excludes hook topics before
the count/cap; both changes have focused tests.

#### Integration Contract

- **Triggered from**: `mahavishnu_ecosystem_status` and
  `mahavishnu_get_bodai_status` MCP calls from Penny.
- **Returns to / updates**: deterministic service maps, section-scoped
  reports, and filtered activity lists; no new state.
- **Demonstrable by**: `uv run pytest` for the two Mahavishnu tool/status
  test modules and a direct MCP call showing a non-hook event survives a
  hook-heavy window.
- **Rollback signal**: existing status/activity tests pass and the new tests
  fail if the order/filter behavior regresses.
- **Observability added**: none beyond existing structured logs.
- **Fulfils**: spec §4.5 prerequisites.

### Phase 1 — Shared fleet/activity snapshot and footer fragments

**Goal:** `Penny` owns a session-local snapshot and exposes two cheap footer
fragments through Pax's `get_status_segments()`.

**Tasks:**

1. In `.pax/home-assets/pax/plugins/penny.py`, declare session scope on
   `Penny` (matching the launcher's per-session model) and add a small
   in-process snapshot object with:
   - `services: dict[str, tuple[str, bool]]` (status, reachable),
     `expected_services: tuple[str, ...]`, `services_complete: bool`,
     `fleet_at: float | None`;
   - `last_event: dict[str, object] | None`, `event_at: float | None`,
     `bus_reachable: bool | None`, `activity_truncated: bool | None`;
   - `last_error: str | None` and per-slice freshness/error state;
   - an in-flight guard so refreshes do not stack.
     Define `services_complete` as a successful read with `errors == []`, every
     expected service present, and every entry parseable; do not infer it from
     key presence alone.
2. Add pure formatting helpers for:
   - fleet aggregate text (`fleet 6/6`, `fleet 5/6 !Oneiric`,
     `fleet 5/6 off`, `fleet ?`), with `FLEET_FRAGMENT_MAX = 24`;
   - selecting/normalising the newest non-hook activity event and rendering
     `last HH:MM source topic` with `LAST_FRAGMENT_MAX = 44`.
3. Add the shared typed MCP readers in this phase using `fastmcp.Client`
   with `auth=os.environ.get("MAHAVISHNU_OPERATOR_CREDENTIAL")` when set:
   - fleet: `mahavishnu_ecosystem_status`,
     `sections=["services", "errors"]`, `timeout_per_section_ms=6000`, under
     a 10-second client budget so a server report with `errors` can return
     before the client cancels;
   - activity: `mahavishnu_get_bodai_status`, `count=100`,
     `exclude_topic_prefixes=["bodai.hooks."]`, under a 7-second budget.
     Run them concurrently; each updates only its slice. Normalise dicts and
     FastMCP `Root` models. For both reads treat `is_error`, `data is None`, a
     missing/non-dict `services` or `sources`, and denial fields
     (`status`/`error_code`) as errors, not empty success. Catch the existing
     client failure set (`FastMCPError`, `MCPError`, `OSError`, `RuntimeError`,
     `TimeoutError`, `ValueError`, `AttributeError`) and record it per slice.
4. Start the refresh task in `Penny.on_session_start` alongside the startup
   snapshot and before the welcome animation, so it overlaps the sweep/stars.
   Cancel it in `on_session_end`. Catch and record refresh errors; never
   leave an unhandled task exception.
5. Define one interactive predicate for the refresh task and footer segments
   (`PENNY_LAUNCH == "1"`, `sys.stdin.isatty()`, `host.console.is_terminal`),
   and gate `Penny.get_status_segments()` on it. Commands remain
   `PENNY_LAUNCH`-gated as `/fleet` is today. Return two segment callables:
   fleet aggregate and last activity (`''` when absent). Segments perform no
   I/O.
6. Add mandatory tests for the helpers, typed readers, and snapshot behavior.
   Use `importlib.util.spec_from_file_location` on the tracked plugin with
   minimal stubs for unavailable `pydantic_ai_pax` modules, or run the test
   file under the Pax interpreter; do not silently skip in the repo venv.
   Cases: all-ok, one degraded, multiple non-ok, disabled, empty map, partial
   map/errors, stale, hook filtering, newest-across-sources, missing/invalid
   timestamps, truncation, denial/`data=None`, token formatting, and an
   order-drift test asserting `CORE_COMPONENTS` keys match
   `DEFAULT_FLEET_SERVICES` and `fleet_banner.COMPONENT_ORDER` (with
   Bodai-Kit last).

**Exit criteria:** The plugin compiles and imports under Pax; two fragments
are returned only in an eligible session; a seeded snapshot produces the
documented text; stale/partial snapshots produce `fleet ?` and no event text.

#### Integration Contract

- **Triggered from**: Pax footer repaint calls
  `Penny.get_status_segments()`; `Penny.on_session_start` starts the refresh
  task and `Penny.on_session_end` cancels it.
- **Returns to / updates**: footer text and the in-process Penny snapshot
  only. No disk or database write.
- **Demonstrable by**: the new unit test file and the Pax-interpreter
  compile/import/segment smoke check.
- **Rollback signal**: repeated refresh failures leave `fleet ?` and logged
  errors; removing the plugin/launcher change removes the fragments.
- **Observability added**: refresh failures are logged with the failing
  source; no new metric or external endpoint.
- **Fulfils**: spec §§4.1, 4.5, 6.1, 7 and 8.

### Phase 2 — `/fleet` and `/activity` panels

**Goal:** The detailed views match the old Constellation information
hierarchy and report failure honestly.

**Tasks:**

1. Use the Phase 1 typed fleet/activity readers; do not implement a second
   MCP read layer in the panel phase. Keep status, reachability, completeness,
   and errors available to the panels.
2. In `_show_fleet()`:
   - align labels and statuses to fixed columns based on configured labels
     and the status vocabulary;
   - iterate all configured components, filling missing rows as `unk`/`down`;
   - map status/reachability to `ok`/`warn`/`fail`/`off`/`unk`/`down`;
   - print an incomplete-snapshot note when the report carries errors;
   - keep Bodai-Kit last and never print `ok` for an unread result.
3. Register `/activity` in `Penny.get_commands()` with `live=True` and the
   same `PENNY_LAUNCH` gate as `/fleet`.
4. Implement `_show_activity()` with the states from the spec: events,
   successful empty (including the truncated-scan note), bus unreachable, and
   auth/schema/client failure. Flatten sources, sort newest first by parsed
   timestamp, skip hook/unusable events, show at most eight rows, and bound
   payload values.
5. Update `.pax/home-assets/pax/README.md` with the new commands, fragment
   behavior, and the launcher/TTY gate.

**Exit criteria:** `/fleet` renders aligned rows in canonical order with
Bodai-Kit last and handles partial/missing services; `/activity` distinguishes
events, empty, bus down, and auth/schema failure.

#### Integration Contract

- **Triggered from**: operator typing `/fleet` or `/activity` in a Penny
  session; the command handlers call the bounded MCP helpers.
- **Returns to / updates**: Rich panels printed to `host.console`, plus the
  in-process snapshot on a successful live read.
- **Demonstrable by**: command-handler tests with fake success, empty,
  unreachable, and denied/schema-invalid results; then the real commands in
  a Penny session.
- **Rollback signal**: command returns a clear unavailable message and logs
  the failing source; no stale success is printed.
- **Observability added**: failure/error messages are visible in command
  output; no new metric.
- **Fulfils**: spec §§4.2, 4.5, 6.2, 6.3 and 7.

### Phase 3 — `/tasks` Constellation row layout

**Goal:** Pax's existing `/tasks` view carries the old subagent row's
information without inventing fields.

**Tasks:**

1. Add a pure token-format helper (`12.4k tok`) for positive
   `RunUsage.total_tokens`, returning `''` for zero/unknown.
2. Extend `_patch_tasks`'s `_panel_row` in
   `.pax/home-assets/pax/penny-launch.py` to read usage via
   `self.info(record).usage` or `self._usage(record)` (not
   `record.usage` alone), and append the compact token count before the
   state/after the mode while preserving the existing glyph, name, id,
   elapsed, mode, and activity order.
3. Extend `_patch_task_view`'s `_row_lines` to read `row.info.usage`, append
   the token suffix to the head line, and subtract its visible length from
   the right-alignment `gap`. Omit the suffix before clipping the name on
   narrow rows.
4. Use guarded `getattr` access for the new usage reads. Do not describe the
   existing `_patch_task_view` as fully guard-protected; it currently
   replaces its targets unconditionally.
5. Leave background-tool rows, selected-row markers, and the existing
   activity/task-family colour mapping unchanged. Add synthetic tests in
   `tests/unit/scripts_tests/test_pax_penny_constellation.py` (or the
   documented Pax-interpreter path) for running, settled, zero-usage,
   legacy/unknown usage, and width 80/100/120.

**Exit criteria:** `/tasks` and the task panel show a compact token count
when Pax reports usage, omit it when zero/unknown, and retain existing
controls and background rows without overflowing the right-aligned duration.

#### Integration Contract

- **Triggered from**: Pax drawing `/tasks` and the task panel
  (`runtime.tasks.Tasks`, `ui.menus.task_view`).
- **Returns to / updates**: rendered row strings; no new state.
- **Demonstrable by**: synthetic row-format tests and a Penny `/tasks` smoke
  check during a delegated task.
- **Rollback signal**: the new usage reads omit the token suffix when the
  attribute is missing, and the launcher continues to import.
- **Observability added**: none beyond the rendered row itself.
- **Fulfils**: spec §§4.3 and 6.4.

### Phase 4 — Publish, docs, indexes, and operator verification

**Goal:** The tracked home assets, generated indexes, docs, and live operator
surfaces agree.

**Tasks:**

1. Publish the tracked plugin and launcher with
   `uv run python scripts/publish_home_assets.py --publish`.
2. Regenerate and check the repository indexes and the MCP surface fixture:
   - `uv run python scripts/regenerate_plan_index.py`
   - `uv run python scripts/regenerate_execution_index.py`
   - `uv run python scripts/audit_plan_index.py`
   - `uv run python scripts/audit_doc_frontmatter.py`
   - `uv run python scripts/check_mcp_tool_surface.py --capture tests/fixtures/mcp_surface/tools_list.json`
     The generated indexes and surface fixture are committed, not hand-edited.
3. Run the targeted tests and the Pax-interpreter compile/import smoke
   check; run a Penny session smoke check for the footer, `/fleet`,
   `/activity`, and `/tasks`.
4. Confirm that no custom notification code was added and that Pax's
   built-in `notifications` / `terminal_status` remain the lifecycle
   surfaces; external Bodai notifications remain deferred.

**Exit criteria:** `publish_home_assets.py --check` reports no owned drift;
the compile/import smoke check passes; the generated indexes are current;
the operator can see the new footer fragments and command panels in a fresh
Penny process.

#### Integration Contract

- **Triggered from**: operator publishing home assets and starting a fresh
  Penny process.
- **Returns to / updates**: `~/.config/pydantic-ai-pax/plugins/penny.py`,
  `~/.local/bin/penny-launch.py`, and the operator-visible surfaces.
- **Demonstrable by**: `uv run python scripts/publish_home_assets.py --check`
  and the Pax-interpreter compile/import command.
- **Rollback signal**: tracked asset revert plus `--publish` restores the
  previous home copies; no persistent state exists to clean up.
- **Observability added**: none.
- **Fulfils**: spec §§7, 8, 9 and 10.

## 6. Required Code Changes

- Modify `.pax/home-assets/pax/plugins/penny.py` — snapshot refresh, footer
  fragments, aligned `/fleet`, `/activity` command and panels.
- Modify `.pax/home-assets/pax/penny-launch.py` — token count and row
  refinements for `/tasks` and task panel.
- Modify `.pax/home-assets/pax/README.md` — new commands, footer fragments,
  and operational notes.
- Modify `mahavishnu/core/ecosystem_status.py`,
  `mahavishnu/mcp/tools/ecosystem_tools.py` (or the focused service path) —
  canonical services order and section-scoped collection.
- Modify `mahavishnu/mcp/tools/bodai_activity_tools.py` — server-side topic
  exclusion and bounded reverse scan before grouping/cap.
- Modify `mahavishnu/mcp/tool_versions.py` — bump the changed tool versions.
- Regenerate `tests/fixtures/mcp_surface/tools_list.json` for the changed
  tool signatures.
- Add tests:
  - `tests/unit/scripts_tests/test_pax_penny_constellation.py` (or a
    documented Pax-interpreter test path) for helpers/snapshot/commands and
    task token formatting;
  - Mahavishnu tests for services ordering/section scoping, activity topic
    exclusion/scan bounds, and the existing activity no-`Any`/auth-gate
    suites.
- Regenerate `docs/plans/PLAN_INDEX.md` and `docs/plans/EXECUTION_INDEX.md`.
- No changes to Pax's installed package, or to the archived Constellation
  files.

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence |
|---|---|---|
| `uv run pytest tests/unit/test_ecosystem_status_services.py tests/unit/test_pool_bootstrap_fleet_banner.py -q --no-cov` | Existing fleet order/Bodai-Kit tests pass | command output |
| `uv run pytest tests/unit/mcp/tools/test_bodai_activity_tools.py tests/unit/mcp/tools/test_bodai_activity_tools_no_any.py tests/unit/mcp/tools/test_bodai_activity_tools_auth_gate.py tests/unit/test_mcp_tool_surface.py` plus new order/section tests | Activity filter/scan, auth, no-`Any`, surface, ordering, and section-scoping tests pass | command output |
| `uv run pytest tests/unit/scripts_tests/test_pax_penny_constellation.py` (or documented Pax-interpreter path) | Fleet formatting, gating, staleness, hook filtering, event ordering, token formatting pass | pytest output |
| `python=$(head -1 ~/.local/bin/pydantic-ai-pax \| sed 's/^#!//'); "$python" -` import/compile smoke | Installed plugin and launcher compile and import; six-component order ends with Bodai-Kit | command output |
| Footer width capture at 80/100/120/160 cols | Fragments fit or the whole `plugins` group hides; no control-character leakage | captured output |
| `uv run python scripts/publish_home_assets.py --check` | No owned drift after publish | command output |
| `uv run python scripts/regenerate_plan_index.py --check` and `scripts/regenerate_execution_index.py --check` | Indexes are current | command output |
| `uv run python scripts/check_mcp_tool_surface.py --check` and `tests/unit/test_mcp_tool_surface.py` | Captured tool surface matches the changed tool signatures | command output |
| `uv run python scripts/audit_plan_index.py` and `scripts/audit_doc_frontmatter.py` | Both exit 0 | command output |
| Penny session: footer, `/fleet`, `/activity`, `/tasks` | Fragments appear; panels render; unavailable states are explicit | operator screenshot/transcript |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Hook flood makes activity empty | High if server filter is omitted | Phase 0 server-side `exclude_topic_prefixes` plus bounded reverse scan before grouping/cap; test with hook-heavy and all-hook streams. |
| `mahavishnu_get_bodai_status` auth/schema failure | Medium | Pass operator credential; handle all denial/`data=None`/parse-error shapes as unavailable; fleet unaffected. |
| Unrelated sections slow `/fleet` or starve the client budget | Medium | Phase 0 section-scoped collection and explicit error propagation; call with `timeout_per_section_ms=6000` under a 10s client budget; add a slow-section test. |
| Partial services map reads as healthy | Medium | Request `errors`, define `services_complete` from errors + expected names + parseable entries, render `fleet ?` and missing `/fleet` rows. |
| Footer segment causes session overhead | Low | One in-process task, 30s interval, concurrent 7s-bounded reads, cancelled on session end; no daemon. |
| Pax upgrade moves `/tasks` internals | Medium | Extend existing guarded patches where present; use `getattr` for new reads; smoke check after upgrade. |
| Token suffix overflows `/tasks` head row | High if gap not adjusted | Subtract suffix length from `gap`; omit suffix before clipping; test narrow widths. |
| Fleet order drifts from Mahavishnu config | Medium | Phase 0 fixes service-map order; add config-order test and a plugin/order drift check; do not append Kit after unknown services. |
| Stale/partial footer data reads as healthy | Medium | 90s stale threshold and completeness flag; `fleet ?` for either. |

## 9. Decision Rule

This plan is done when the footer fragments, aligned `/fleet`, `/activity`,
and `/tasks` token layout are working in a fresh Penny session and the
validation matrix is green. If scope pressure forces a cut, Phase 0 and the
Phase 1 footer/snapshot work are the minimum viable prerequisites; `/tasks`
token layout (Phase 3) can follow independently because `/tasks` already
functions without token counts.

## 10. Open Items for Review

- Whether the footer should also link `fleet` to a local health surface via
  `StatusLink` once one exists (none is in scope here).
- Whether external Bodai events should eventually get a notification policy;
  deliberately deferred.
- Whether the activity tool's denied-call response shape should be fixed in
  a separate Mahavishnu follow-up so unauthenticated clients receive a
  schema-valid denial.
- Whether `/activity` should gain an `--all` flag for hook events; default
  filtering is the design for now.
