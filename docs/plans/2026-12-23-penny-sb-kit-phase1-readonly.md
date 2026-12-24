---
status: draft
role: implementation
kind: plan
date: 2026-12-23
last_reviewed: 2026-12-23
superseded_by:
blocks_on: []
topic: continuity-contract
authorization: operator_required
title: "Penny / Session-Buddy / Bodai-Kit Phase 1: read-only surface and skills"
related:
  - docs/specs/2026-12-23-penny-sb-kit-continuity-contract-design.md
  - docs/decisions/2026-12-23-continuity-ownership-map.md
  - docs/adr/020-bodai-ecosystem-memory-architecture.md
  - docs/plans/2026-11-20-fleet-memory-retrieval-quality.md
  - docs/plans/2026-12-11-pax-main-harness-and-review-economics.md
  - docs/specs/2026-10-30-task-workflow-backlink-design.md
requirements:
  - id: REQ-CONT-001
    title: "Read-only continuity client helpers with bounded timeouts and no write methods"
  - id: REQ-CONT-002
    title: "Native Bodai-Kit read commands (/recall, /stand, /noticed)"
  - id: REQ-CONT-003
    title: "Native Session-Buddy read commands (/errors, /file, /convo, /impact)"
  - id: REQ-CONT-004
    title: "Welcome continuity brief with owner labels and unavailable fallbacks"
  - id: REQ-CONT-005
    title: "Read-only combined work view across Kit loops and Session-Buddy tasks/reminders"
  - id: REQ-CONT-006
    title: "Four read-only multi-MCP skills tracked in home assets"
  - id: REQ-CONT-007
    title: "Tests for read-only guarantees, timeouts, scope, and skill structure"
---

# Penny / Session-Buddy / Bodai-Kit Phase 1: read-only surface and skills

**Date:** 2026-12-23
**Status:** Draft for review (Phase 1 implemented on branch `feat/penny-sb-kit-continuity`, pending merge review)
**Scope:** Mahavishnu home assets (Penny/Pax plugin and skills). No Session-Buddy
or Bodai-Kit repo edits are required for Phase 1.
**Purpose:** Implement the read-only half of the continuity contract quickly,
against the live Session-Buddy and Bodai-Kit services, before the Phase 2
lifecycle/capture work.

## 1. Outcome

A Penny/Pax session can read operator continuity from Bodai-Kit and session
evidence/tasks/code-graph context from Session-Buddy without either service
becoming a second source of truth and without any writes to either store.

How we will know:

- A welcome brief shows one owner-labelled Kit line and one owner-labelled
  Session-Buddy line, omitted when its service is unavailable; personal scope
  is never requested implicitly.
- `/recall`, `/stand`, `/noticed`, `/errors`, `/file`, `/convo`, `/impact`, and
  `/continuity` return labelled, bounded read-only results and honest
  unavailable messages.
- Four skills orchestrate existing Kit and Session-Buddy MCP tools together:
  `recall-everywhere`, `resume-work`, `delegate-brief`, `fix-from-history`.
- Tests prove every new HTTP call path is read-only, timeouts and auth failures
  degrade cleanly, and scope defaults to work/project.

## 2. Goals

1. Implement a shared read-only client layer for Kit REST and Session-Buddy MCP
   with bounded timeouts, credential discovery from env/`pax.env`, and no write
   verbs.
2. Add native read commands that render owner-labelled results through Penny's
   existing command pattern.
3. Add a compact continuity brief to the existing welcome panel using the
   existing concurrent-task/live-update pattern.
4. Provide a read-only combined work view that labels Kit loops/commitments/
   reminders versus Session-Buddy tasks without copying or mutating any record.
5. Add four read-only multi-MCP skills in `.pax/home-assets/skills/`.
6. Keep the plugin safe on non-terminal / non-Penny-launch runs and avoid
   touching the installed home assets during tests.

## 3. Non-Goals

- No writes to Kit or Session-Buddy (`POST`/`PUT`/`PATCH`/`DELETE`), including
  presence registration, capture, task creation/completion, memory writes,
  capture pause, or notification read markers. Those belong to Phase 2/3.
- No new persistent store, daemon, scheduler, or event subscriber.
- No unified recall service; federated recall remains a skill.
- No automatic Session-Buddy→Kit reflection mirroring or memory promotion
  (retrieval ranking and promotion ladder remain owned by
  `docs/plans/2026-11-20-fleet-memory-retrieval-quality.md`).
- No re-planning of the Pax `bodai` MCP mount (Phase A3 of
  `docs/plans/2026-12-11-pax-main-harness-and-review-economics.md`).
- No continuity-side task/loop/reminder action bridges and no bidirectional
  sync; the shipped task→workflow back-link contract stands unchanged.
- No Kit model/credential broker, no composite policy gate.
- No edits to the installed launcher drift or full home-asset publish (only the
  specific changed assets should be published after reconciling).
- No new Session-Buddy or Bodai-Kit server endpoints.

## 4. Current Findings

- `.pax/home-assets/pax/plugins/penny.py` owns the welcome panel, startup
  snapshot, `/fleet`, and footer segments. `_fleet_status()` already uses a
  FastMCP `Client` against Mahavishnu; `_component_health()` probes Kit
  `/health` and Session-Buddy `/mcp`.
- `.pax/home-assets/pax/plugins/kit_inbox.py` reads `KIT_API_URL` and
  `KIT_API_KEY` from the process environment or
  `~/Library/Application Support/Kit Personal/hooks/pax.env`, and sends
  `Authorization: Bearer <key>` plus `X-Kit-Session` to Kit.
- Kit's OpenAPI surface is live at `http://127.0.0.1:8111/openapi.json` with
  807 operations; relevant read routes are `/presence/stand`, `/kit/left-off`,
  `/open-loops/`, `/commitments`, `/care-threads/active`, `/notifications/feed`,
  `/noticed`, `/memories/search`, `/memories/context`, and `/capture/pause`.
- Session-Buddy's MCP server is live at `http://localhost:8678/mcp`; the
  read-only tools this plan uses include `session_buddy_session_welcome`,
  `session_buddy_status`, `session_buddy_get_context_insights`,
  `session_buddy_list_due_reminders`, `session_buddy_tasks_list`,
  `session_buddy_search_errors`, `session_buddy_search_by_file`,
  `session_buddy_search_conversations`, `session_buddy_quick_search`, and
  `session_buddy_search_code_graph`.
- Existing tests load plugin modules isolated via
  `tests/unit/scripts_tests/test_pax_penny_pax_assets.py` and stub Pax
  modules; new helpers must remain importable under those stubs.
- Tracked home assets drift from installed copies for `run_summary.py` and
  `penny-pax-launch.py`; do not run a broad publish without reconciling. The
  tracked `penny.py` currently matches the installed copy.

## 5. Implementation Phases

### Phase 1: Read-only continuity surface and skills

**Goal:** Deliver all read-only commands, welcome brief, combined view, and
skills; no state mutation in Kit or Session-Buddy.

**Tasks:**

1. Add shared read-only helpers in `penny.py`:
   - Kit config discovery (`KIT_API_URL`, `KIT_API_KEY`, `KIT_API_KEY_FILE` or
     `pax.env` fallback) and an async `GET` helper with a 3 s timeout,
     `Authorization: Bearer`, no retries, and no write verbs;
   - Session-Buddy MCP read helper using `fastmcp.Client` with a 3 s timeout
     and text/structured result normalization;
   - owner-labelling and truncation helpers that never include personal scope
     unless explicitly requested.
2. Add commands: `/recall <query>`, `/stand`, `/noticed` (Kit);
   `/errors <query>`, `/file <path>`, `/convo <query>`, `/impact <symbol>`
   (Session-Buddy); `/continuity` (read-only combined work view). Each handles
   missing args, unreachable service, 401/403, and malformed responses without
   raising.
3. Extend the welcome panel with a `Continuity` block fed by one concurrent
   read task for Kit `/kit/left-off` (or `/presence/stand`) and Session-Buddy
   `session_buddy_session_welcome`/`list_due_reminders`, respecting
   `STARTUP_BUDGET`; omit unavailable lines and never request personal scope.
   Gate as the existing welcome is gated (Penny launch + TTY); the brief must
   not block or break the splash/sweep/stars sequence.
4. Add the four skills under `.pax/home-assets/skills/` with `SKILL.md`
   frontmatter and explicit read-only MCP tool sequences.
5. Add tests in `tests/unit/scripts_tests/test_pax_penny_pax_assets.py`
   covering helpers, command handlers, unavailable/timeout/auth behaviours,
   scope defaults, and a guard that the new client only issues `GET` to Kit
   and only calls read-only Session-Buddy tools.
6. Verify live against `:8111` and `:8678` using direct shell/HTTP probes (or a
   short script) and run the targeted test file plus doc/frontmatter audits.

#### Integration Contract

- **Triggered from**: Pax `Penny` plugin `get_commands()` handlers
  (`/recall`, `/stand`, `/noticed`, `/errors`, `/file`, `/convo`, `/impact`,
  `/continuity`) and `Penny.on_session_start()` welcome rendering in
  `.pax/home-assets/pax/plugins/penny.py`.
- **Returns to / updates**: Console output and transient in-memory welcome
  state only; no persistent writes to Kit or Session-Buddy in Phase 1.
- **Demonstrable by**:
  `uv run pytest tests/unit/scripts_tests/test_pax_penny_pax_assets.py -q` and
  live probes of `http://127.0.0.1:8111/health` and
  `http://localhost:8678/mcp`.
- **Rollback signal**: plugin load/import failure, any test failure in
  `test_pax_penny_pax_assets.py`, or any Kit/Session-Buddy HTTP 5xx/timeout
  burst after publishing the plugin; revert the plugin commit and republish
  the previous tracked copy.
- **Observability added**: structured debug log lines on continuity read
  failures (`logger.debug` in `penny.py`) and honest unavailable text in
  command/welcome output; no new OTel pipeline in Phase 1.
- **Fulfils**: REQ-CONT-001, REQ-CONT-002, REQ-CONT-003, REQ-CONT-004,
  REQ-CONT-005, REQ-CONT-006, REQ-CONT-007.

## 6. Required Code Changes

- [x] `.pax/home-assets/pax/plugins/penny.py` — read-only clients, commands,
  welcome brief, combined view.
- [x] `.pax/home-assets/skills/recall-everywhere/SKILL.md`
- [x] `.pax/home-assets/skills/resume-work/SKILL.md`
- [x] `.pax/home-assets/skills/delegate-brief/SKILL.md`
- [x] `.pax/home-assets/skills/fix-from-history/SKILL.md`
- [x] `tests/unit/scripts_tests/test_pax_penny_pax_assets.py` — continuity
  tests and read-only guard.
- [x] `docs/decisions/README.md` — index the ownership decision.
- [x] `.pax/home-assets/pax/README.md` — document the read-only surface.
- [ ] `docs/specs/...continuity-contract-design.md`,
  `docs/decisions/...continuity-ownership-map.md`, and this plan.

## 7. Validation Matrix

| Tool/command | Expected outcome | Evidence location |
|---|---|---|
| `uv run pytest tests/unit/scripts_tests/test_pax_penny_pax_assets.py -q` | All existing and new Penny tests pass | terminal output |
| `uv run pytest tests/unit/scripts_tests/test_pax_penny_pax_assets.py -q -k continuity` | Continuity tests pass | terminal output |
| `python scripts/audit_doc_frontmatter.py` | Zero frontmatter findings | terminal output |
| `python scripts/audit_requirements.py` | No orphans/phantoms for `REQ-CONT-*` | terminal output |
| `curl -s http://127.0.0.1:8111/health` | Kit healthy | terminal output |
| `curl -s -m 3 http://localhost:8678/mcp` (initialize) | Session-Buddy reachable | terminal output |
| `sh -n ~/.local/bin/penny-pax` | launcher syntax clean (unchanged) | terminal output |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Home-asset publish overwrites newer installed launcher | Medium | Do not run broad publish; reconcile or copy only `penny.py`/skills after diff check |
| Session-Buddy tools return prose, not JSON | High | Render as text; never parse into authority records; tests use string results |
| Welcome brief slows startup or invalidates live layout | Medium | Use existing concurrent task + `STARTUP_BUDGET`; omit on timeout; tests keep plain rendering path |
| Kit returns personal-scope data by default | Medium | Explicitly pass `scope=work`/project on all reads; filter display; never request `all` without operator request |
| New plugin code breaks non-TTY/headless runs | Medium | Gate on `PENNY_LAUNCH == "1"` and TTY as existing code does; import lazily where needed |

## 9. Decision Rule

If live testing shows a command or brief cannot be made reliable with a 3 s
budget, ship the remaining read-only surface and drop that one command from
Phase 1 rather than adding retries or blocking waits. Phase 2 (lifecycle and
capture) does not start from this plan; it gets its own plan after this phase's
validation and review.

## 10. Implementation status (2026-12-23)

Implemented on branch `feat/penny-sb-kit-continuity` in worktree
`~/.local/state/mahavishnu/worktrees/mahavishnu/penny-sb-kit-continuity`
(rebased onto current `main`, 2026-12-23):

- `.pax/home-assets/pax/plugins/penny.py`: read-only Kit/Session-Buddy clients,
  `/recall`, `/stand`, `/noticed`, `/errors`, `/file`, `/convo`, `/impact`,
  `/continuity`, and the concurrent welcome continuity brief; all paths are
  read-only and degrade to honest unavailable output.
- `.pax/home-assets/skills/{recall-everywhere,resume-work,delegate-brief,fix-from-history}/SKILL.md`.
- `tests/unit/scripts_tests/test_pax_penny_pax_assets.py`: nine new continuity
  tests (`29 passed`), plus read-only path guard; ruff clean on both files.
- Docs: `docs/decisions/2026-12-23-continuity-ownership-map.md`,
  `docs/specs/2026-12-23-penny-sb-kit-continuity-contract-design.md`,
  `docs/decisions/README.md`, `.pax/home-assets/pax/README.md`.

Live check (2026-12-23): Kit `:8111` reads worked through the plugin —
`/recall 'penny'`, `/stand`, `/noticed`, and `/continuity` returned labelled
work-scope data and the welcome brief produced a Kit line. Session-Buddy
`:8678` was initially unresponsive during the check (`/health` timed out), then
recovered to `200` while individual calls remained uneven: `search_errors`
returned, while `search_conversations` and `tasks_list` timed out. The plugin
exercised both branches — `Session-Buddy · error history` with real output, and
honest timeout/unavailable lines for the slower tools; the brief showed the
partial Session-Buddy reminder line alongside the Kit line. The
changed plugin and four skill files were copied to home individually (backup
`~/.config/pydantic-ai-pax/plugins/penny.py.bak-2026-12-23-continuity`) instead
of a full home-asset publish, to preserve the newer installed launcher drift;
Pax must be restarted to load the plugin. Phase 2 (Session-Buddy lifecycle
hooks, unified capture, presence) remains a separate plan.
