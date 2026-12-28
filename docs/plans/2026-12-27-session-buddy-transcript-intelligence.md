---
status: active
role: implementation
kind: plan
date: 2026-12-27
last_reviewed: 2026-12-28
superseded_by:
blocks_on:
  - session-buddy/docs/plans/2026-11-06-conversation-transcript-ingestion.md
authorization: authorized
topic: session-transcript-intelligence
title: "Session-Buddy transcript-derived intelligence: blame, fix/how, handoff packets, and staleness (deja-vu-inspired)"
related:
  - session-buddy/docs/plans/2026-11-06-conversation-transcript-ingestion.md
  - session-buddy/docs/specs/2026-11-05-conversation-transcript-ingestion-design.md
  - docs/decisions/2026-12-24-continuity-scope-closure.md
  - docs/decisions/2026-12-23-continuity-ownership-map.md
review:
  - 2026-12-27: final two-agent review (implementation-readiness + adversarial technical/security) — findings propagated into phases/validation
  - 2026-12-27: second-round multi-agent review (sqlite-specialist, security-auditor, backend-developer, observability-incident-lead, mcp-integration-expert lenses + random data-retention-specialist generalist) — findings reconciled
  - 2026-12-27: independent structure/contract review — findings reconciled
  - 2026-12-27: independent technical/security review — findings reconciled
requirements:
  - id: REQ-SBTRANSCRIPT-001
    title: "Claude Code, Codex, and Pax transcripts yield bounded, redacted structured events in Session-Buddy's existing DuckDB session store with idempotent backfill and incremental ingestion"
    implementation_repo: session-buddy
  - id: REQ-SBTRANSCRIPT-002
    title: "Session-Buddy exposes file/line/commit attribution (blame) and changed-files review tools grounded in recorded edit spans and git history"
    implementation_repo: session-buddy
  - id: REQ-SBTRANSCRIPT-003
    title: "Session-Buddy exposes observed command and error-remediation history (how/fix/orient) derived from exit-coded commands and error fingerprints"
    implementation_repo: session-buddy
  - id: REQ-SBTRANSCRIPT-004
    title: "A bounded cross-agent handoff/wip/context packet and staleness warnings are available without creating a second session or memory store"
    implementation_repo: session-buddy
  - id: REQ-SBTRANSCRIPT-005
    title: "Redaction, retention, visibility, and no-duplication-with-Bodai-Kit invariants are tested and documented"
    implementation_repo: session-buddy
---

# Session-Buddy transcript-derived intelligence: blame, fix/how, handoff packets, and staleness (deja-vu-inspired)

**Sequencing:** starts on top of the Session-Buddy transcript ingestion
plan/spec (`related` above; the Claude Code ingestion implementation plan
is still `draft`). This plan is the follow-up that borrows deja-vu's
capabilities; it deliberately creates **no second store** and leaves
Bodai-Kit as the durable semantic-memory/wake owner.

## 1. Outcome

Once Session-Buddy ingests transcripts into `conversations_v2`, it also
records bounded, redacted structured events (file edits, commands with
exit codes, tool calls) in the same existing DuckDB session store and
exposes tools built on them:

- file/line/commit attribution (`blame`) and changed-files review;
- observed command history (`how`) and prior successful remediation
  (`fix`) plus project orientation/recurring errors;
- a bounded cross-agent handoff/wip/context packet and modified-file
  staleness warnings.

Success signal: synthetic Claude Code/Codex/Pax transcripts can be
ingested idempotently and queried end-to-end for blame/fix/how/handoff
against a temporary project; no new database is created; secrets are
redacted before storage; Bodai-Kit and Session-Buddy ownership tests/docs
remain consistent.

## 2. Goals

1. Extend the existing transcript ingesters with a structured-event
   analyzer and a DuckDB schema extension in `session_buddy/memory/schema_v2.py`
   (no new store/daemon), with backfill and incremental ingestion.
2. Add attribution tools: blame for a file/line/commit and review of
   files in a working-tree/commit range.
3. Add operational-intelligence tools: `fix` (prior successful commands
   after an error), `how` (observed command patterns), `orient`
   (recent commands/files/errors).
4. Add bounded handoff/wip/context digests and staleness warnings on
   session/result reads, respecting visibility and project scope.
5. Pin redaction/retention/ownership behavior with tests and docs.

## 3. Non-Goals

- No adoption of deja-vu's binary, its `~/.cache/deja` inverted index,
  its MCP recall server, team-memory Git repo, or SSH cross-machine sync;
  Session-Buddy is the fleet session store and Bodai-Kit owns durable
  memory/wake/handoff.
- No new standalone database or Redis keys; reuse Session-Buddy's
  existing DuckDB reflection store and existing adapters.
- No automatic restoration of sessions deleted by their agent harness
  beyond existing retention rules (ADR 020 deletion semantics); deletion
  propagation to structured events is mandatory, restoration is not.
- No hidden prompt/code exfiltration: no raw prompt/completion/tool-result
  bodies in structured event columns beyond bounded, redacted fields.
- No native agent resume/process launching; this plan adds no resume tool
  and spawns no harnesses.

## 4. Current Findings

- Session-Buddy has `session_buddy/ingesters/pax_transcript_ingester.py`
  (parses Pax JSONL turns into `conversations_v2`, stores
  `source_type='pax_session'`, `category='claude_turn'`, provenance,
  `turn_parent_id`), wired by `session_buddy/mcp/pax_transcript_lifespan.py`
  when `session.pax_transcript_ingest_enabled` is true. The Claude Code
  transcript ingestion plan/spec is the draft plan/spec listed in
  `related` (status `draft`, 2026-11-06).
- `session_buddy/memory/schema_v2.py` defines `conversations_v2` (id,
  content, project, metadata, source_type, turn_parent_id,
  causal_parent_id, …) and `reflections_v2`; schema columns are added via
  `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` blocks.
- Session-Buddy MCP tools live in `session_buddy/mcp/tools/`:
  `conversation/conversation_tools.py` registers store/search tools;
  `memory/search_tools.py` registers `quick_search`, `search_by_file`,
  `search_by_concept`, `search_by_source`; tools are registered via
  FastMCP decorators and `register_*` functions. Conversation/memory
  tools currently scope by `project` only; the task-system
  `derive_caller_identity`/`enforce_visibility_filter` helpers are task-
  module-specific, not available to conversation tools.
- Existing task/session tools already cover checkpoints/`pre_compact_sync`,
  session start/end, and `session_buddy_tasks_*`; there is no
  file/line/commit→session attribution, command/error history, staleness
  warning, or structured cross-agent handoff packet. The task system and
  `CausalChainTracker` already have `session_buddy_record_fix_success`
  (`session_buddy/mcp/tools/session/hooks_tools.py:141`) for explicitly
  recorded fixes; the new read-only `fix` tool must not create a second
  remediation store.
- `session_buddy/memory/schema_v2.py:291-297` documents that DuckDB does
  not support `ON DELETE CASCADE`: deletion callers (e.g.
  `delete_conversation` in `session_buddy/stores/reflection_oneiric.py`
  and the retention paths) must delete dependent rows in the same
  transaction. Redaction lives in
  `session_buddy/ingesters/redaction.py` (`redact()`/
  `redact_metadata()`, `MAX_REDACTION_BYTES = 65536`, idempotent,
  truncating).
- Existing transcript tests live at
  `tests/unit/test_pax_transcript_ingester.py` and
  `tests/unit/mcp/test_pax_transcript_lifespan.py` (there is no
  `tests/unit/ingesters/` package).
- Live tool surface test: `tests/integration/test_live_tool_surface.py`.
- deja-vu's list of borrowed capabilities: retroactive transcript backfill,
  `blame`/`review`, `fix`/`how`/`orient`, `handoff`/`ctx`/`wip` (resume
  is not borrowed), staleness warnings, redaction/secret reporting. Its memory/notes/team
  sync overlap with Bodai-Kit and Session-Buddy memory and are **not**
  borrowed.

## 4.5 Requirements

Mirror of frontmatter: `REQ-SBTRANSCRIPT-001` (structured ingestion),
`002` (blame/review), `003` (fix/how/orient), `004` (handoff/wip/context

- staleness), `005` (redaction/retention/ownership tests/docs). All are
  implemented in `session-buddy`.

## 4.6 Second-round review corrections (binding)

- **Redaction:** extend `session_buddy/ingesters/redaction.py` `_SECRET_PATTERNS` for full `Authorization:` values, `(?i)\bbearer\s+\S+`, `(?i)\b[A-Z0-9_]*(KEY|TOKEN|SECRET|PASSWORD|PASSWD)=\S+`, `sk-...`, `x-api-key:`; unit-test the plan's exact command-line examples; add this task to Phase 1. Store hashed redacted error fingerprints, never raw hashes.
- **Deletion/retention (replace transaction wording):** actual store paths are `delete_reflection` (served), `delete_conversation` (test-only, per-statement autocommit cascade, no transaction), and `reset_database` (child drop list). DuckDB's cached shared connection has no transaction lock; do NOT introduce `BEGIN/COMMIT` on it. Delete `transcript_events` in the same idempotent per-statement cascade step (before parent), add `transcript_events` to `reset_database` child drops, cover `delete_reflection`, add explicit `transcript_retention_days` retention with a real deleter (existing `session_retention_days`/`RetentionPolicyManager` are unused/classification-only), and test physical removal through the served delete tool. Declare DuckDB physical-erasure boundary (DELETE leaves bytes in file/free pages/WAL until `CHECKPOINT`/WAL purge; run checkpoint/purge after bulk deletes or document residual; report backup status per ADR 020).
- **Backfill concurrency:** DuckDB has a single writer; a separate CLI backfill collides with the running MCP server. Run backfill inside the MCP server process (tool/background task via existing adapter/connection) or require server-stopped/locked CLI; test shared file-backed DB.
- **Authz/scoping honesty:** conversation tools have no identity helper and `conversations_v2.namespace` is always `"default"`; `project` is caller-supplied. State the local same-user trust model and treat project/namespace as filters, not authz; OR derive project/namespace server-side from `derive_caller_identity` before claiming isolation. Resolve `project` for blame/review only through a known-roots registry (`ecosystem.yaml`/observed projects), reject absolute/`..`, realpath+`O_NOFOLLOW` containment, test `project="/"`.
- **Git/untrusted text:** run git with argv plus `-c core.fsmonitor=false -c diff.external= --no-ext-diff --no-textconv --no-optional-locks`, regex-validate commits/ranges, reject leading `-`, `--` before paths; `fix` returns only allowlisted read-only/test/build commands and labels all transcript-derived command/handoff text as untrusted data (no auto-execution).
- **Registration/surface:** name `session_buddy/mcp/tools/profiles.py` `REGISTRATION_MAP` + chosen tier, `tools/__init__.py` re-exports, `discovery_tools.py` descriptions; update `scripts/capture_profile_fixtures.py` fixtures (`tests/fixtures/{minimal,standard,full}/tool_names.json`), `EXPECTED_FULL_TOOL_COUNT` (227→), README/AGENTS counts, `tests/integration/test_live_tool_surface.py` `TASK_SYSTEM_TOOLS`, and recapture Mahavishnu `tests/fixtures/mcp_surface/tools_list.json` via `scripts/check_mcp_tool_surface.py --capture`. Use full `session_buddy_*` tool names.
- **Schema/ops:** `conversations_v2.source_type` CHECK lacks `codex` — keep Codex turns in `transcript_events.harness` only or add `ensure_source_type_vocabulary(...,"codex")`; schema DDL in `_SCHEMA_V2_TEMPLATE` must contain no `;` inside comments/strings; add `ON CONFLICT DO NOTHING` unique insertion with deterministic `event_uuid`; advance cursor only after commit and define truncated-tail residue; add `transcript_events` retention/size bound and CHECKPOINT note; add a `transcript_events` HealthFeedState in `_build_health_snapshot`/`get_health` (entities_count, last_updated, cycles_total, errors_total); define `session.transcript_events_ingest_enabled` beside `pax_transcript_ingest_enabled` and test disabling stops writes; `handoff_packet` composes existing checkpoint/pre_compact_sync and stays additive; keep existing `session_buddy_record_fix_success` distinct (new `fix` is read-only).

## 5. Implementation Phases

### Phase 1: Structured transcript events and backfill

**Goal:** analyzers extract bounded, redacted structured events into
DuckDB for Claude Code, Codex, and Pax, idempotently and incrementally.

**Tasks (in `~/Projects/session-buddy`):**

- Final-review propagation: extend `redaction.py` `_SECRET_PATTERNS` with exact command-line secret tests; run backfill in the MCP server process (DuckDB single writer); deletion cascade covers `delete_reflection`, `delete_conversation`, `reset_database` child drops with no shared-connection transaction; add `transcript_retention_days` real deleter + DuckDB CHECKPOINT/WAL purge/erasure-boundary documentation; source_type CHECK lacks `codex` (keep codex in transcript_events.harness or migrate CHECK); `ON CONFLICT DO NOTHING` + deterministic event_uuid; semicolon-free DDL; add `transcript_events` HealthFeedState in `_build_health_snapshot`/`get_health`; define `session.transcript_events_ingest_enabled`; hash redacted error fingerprints; test with file-backed shared DB.
- Add a structured-event analyzer layer (e.g.
  `session_buddy/ingesters/structured_events.py`) with harness adapters:
  reuse `pax_transcript_ingester.py` for Pax; add Claude Code/Codex JSONL
  adapters following the draft transcript-ingestion plan's analyzers and
  the existing idempotency/provenance rules (byte-offset/file signature,
  cursor reset when a transcript is truncated/rewritten).
- Add DuckDB schema in `session_buddy/memory/schema_v2.py`: new table
  via `CREATE TABLE IF NOT EXISTS transcript_events` (with `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` only for later column patches), primary
  key/`UNIQUE (session_id, harness, event_uuid)` (deterministic
  `event_uuid` for records lacking one), columns for `event_type`
  (`edit|command|tool|agent_start|session_end`), `project`,
  `namespace` (copied from `conversations_v2` for scope filtering),
  `harness`, `conversation_id`/reflection link, `turn_uuid`, timestamps,
  `file_path`, `line_start`, `line_end`, command text, exit code, error
  fingerprint/excerpt (bounded), and redaction ledger flag; plus indexes
  for `(project, namespace, file_path, created_at)` and
  `(project, namespace, command)`.
- Privacy/bounds: call the existing `redact()`/`redact_metadata()` on
  every bounded text field before write (and again at read as defense in
  depth); never store full tool result bodies or prompts; bound command
  text and error excerpt (e.g. ≤ 512 chars); store normalized error
  fingerprint/hash; secrets inside command lines (`export KEY=...`,
  `curl -H "Authorization: Bearer ..."`) must be redacted.
- **Deletion/retention propagation:** DuckDB has no `ON DELETE CASCADE`
  (`schema_v2.py:291-297`). Enumerate every `conversations_v2` delete/
  retention path (e.g. `delete_conversation` in
  `session_buddy/stores/reflection_oneiric.py` and retention delete
  helpers) and delete matching `transcript_events` rows in the same idempotent per-statement cascade step (`delete_reflection`, `delete_conversation`, `reset_database`; never `BEGIN/COMMIT` on the shared connection); test that deleting a session physically removes its
  events (not merely hides them).
- Backfill + incremental ingestion: reuse the Pax lifespan loop pattern
  to scan existing Claude Code/Codex/Pax stores; track `(mtime_ns, size)`
  per file; expose ingestion stats via an internal tool/CLI (e.g.
  `session_buddy_transcript_ingest_stats` or extend existing stats) with
  counted/redacted/skipped counts; make repeated runs idempotent.
- Tests at `tests/unit/test_structured_events.py` with synthetic JSONL
  fixtures (no real secrets): idempotent re-ingest, malformed lines
  skipped, edits/commands extracted, secrets (including command-line
  secrets) redacted, deletion/retention removes events, cursor reset on
  truncation, backfill cursor correct.

**Exit criteria:** synthetic fixtures produce expected `transcript_events`
rows in a shared file-backed DuckDB; re-running writes nothing new; no raw
prompt/tool-result secrets stored; existing conversation/Pax ingestion
tests remain green.

#### Integration Contract

- **Triggered from:** Session-Buddy lifespan/ingest loop (extension of
  `session_buddy/mcp/pax_transcript_lifespan.py` / the transcript-ingestion
  hook loop) and an explicit backfill entry point (CLI/MCP tool) for
  Claude Code/Codex/Pax.
- **Returns to / updates:** existing Session-Buddy DuckDB (`conversations_v2`
  rows remain; new `transcript_events` rows in the same store) via the
  existing reflection adapter; no new database or files outside the
  existing state/data directory.
- **Demonstrable by:** `uv run pytest tests/unit/test_structured_events.py -q`
  (new test module) with fixture ingestion/idempotency/redaction assertions.
- **Rollback signal:** ingestion stats log with unexpected error/redaction
  counts or duplicate event counts; a malformed fixture fails visibly;
  disable the analyzer flag to stop writing new `transcript_events` rows
  while leaving `conversations_v2` untouched.
- **Observability added:** ingestion stats (events inserted/skipped/
  redacted per harness, backfill cursor) exposed through the stats tool
  and structured logs; no secret values in logs.
- **Fulfils:** `REQ-SBTRANSCRIPT-001`
- **Code markers:** `# req: REQ-SBTRANSCRIPT-001` on the analyzer and
  schema migration helpers/tests.

### Phase 2: Attribution tools (`blame` / `review`)

**Goal:** answer "which session touched this file/line/commit?" and
"what prior sessions touched the files in this diff?".

**Tasks:**

- Final-review propagation: document local same-user trust model; project/namespace are filters not authz unless derived server-side via `derive_caller_identity`; resolve project through known-roots registry (`ecosystem.yaml`/observed projects), reject absolute/`..`, realpath+`O_NOFOLLOW`, test `project="/"`; run git with `-c core.fsmonitor=false -c diff.external= --no-ext-diff --no-textconv --no-optional-locks`, validate commits/ranges, reject leading `-`, `--` before paths.
- Add a new module `session_buddy/mcp/tools/memory/transcript_tools.py`
  with `register_transcript_tools(mcp_server)` wired into the existing
  tool-registration entry point (same pattern as conversation/memory
  tools), and register:
  - `session_buddy_blame(path, line=None, commit=None, project=None, limit=20)`: resolve file paths relative to project; join
    `transcript_events` edit spans with git history (`git log`/blame for
    the repo when available) to return sessions/turns and confidence
    basis (`git-commit` vs `edit-span`), bounded snippets, project +
    namespace scope; never return full file contents.
  - `session_buddy_review(rev_range=None, paths=None, project=None, limit=20)`: list working-tree/changed files (or explicit paths) and
    prior sessions/curated notes that touched them; read-only.
- Authz/scoping: conversation/memory tools have no identity/visibility
  helpers today — define the boundary as **project + namespace** scoping
  (`transcript_events.namespace` copied from `conversations_v2`), and
  return only rows matching the caller's project/namespace; missing/
  out-of-scope paths return the same not-found-style envelope used by
  conversation tools. Add cross-project and cross-namespace isolation
  tests.
- Git/path safety: invoke git with argv (never `shell=True`), validate
  `commit`/`rev_range` against hex/range regexes, reject leading-`-`
  option injection, pass `--` before path arguments, resolve paths strictly
  under the project root (reject absolute paths, `..`, and symlink
  escapes) before reading snippets; add injection/traversal tests.
- Handle repos absent/unavailable gracefully (`git` errors → edit-span
  attribution with an explicit `basis` note).
- Tests at `tests/unit/mcp/test_transcript_tools.py`: temporary git repo
  - synthetic events; line attribution via commit and edit span; `review`
    on a working diff; project/namespace isolation; injection/traversal
    rejection; missing file/git fallback.

**Exit criteria:** blame/review return expected sessions for fixtures;
no raw file content leakage; tool registration visible; tests pass.

#### Integration Contract

- **Triggered from:** MCP tools `session_buddy_blame` and
  `session_buddy_review` registered in Session-Buddy
  (`session_buddy/mcp/tools/...`).
- **Returns to / updates:** read-only query results from
  `transcript_events` + git history; no writes.
- **Demonstrable by:** `uv run pytest tests/unit/mcp/test_transcript_tools.py -q`
  (new test module) with git-fixture blame/review tests.
- **Rollback signal:** wrong-session attribution or leakage across
  projects in tests; if git attribution fails, results must stay
  edit-span-only and clearly labelled rather than fail silently.
- **Observability added:** tool invocation logs via standard MCP tool
  logging; error envelopes for unsupported git states.
- **Fulfils:** `REQ-SBTRANSCRIPT-002`
- **Code markers:** `# req: REQ-SBTRANSCRIPT-002` on blame/review and
  tests.

### Phase 3: Command and error-remediation intelligence (`fix` / `how` / `orient`)

**Goal:** surface observed commands, prior fixes for the same failure,
and recent project activity.

**Tasks:**

- Final-review propagation: `fix` returns only allow-listed read-only/test/build commands and labels transcript-derived text as untrusted data; never auto-executes; tests for destructive bypasses.
- Add tools (in `transcript_tools.py`, registered with the above):
  - `session_buddy_fix(error_text, project=None, limit=5)`: normalize
    input + stored error fingerprints/excerpts; return prior commands
    that succeeded (exit code 0) after the same error fingerprint, in
    order of recency; never return destructive commands (filter by an
    allow-list of read-only/test/build commands only (labelled untrusted data, never auto-executed)) and label confidence.
    **Overlap decision:** this tool is **read-only over
    `transcript_events`** and creates no second remediation store; the
    existing `session_buddy_record_fix_success`/`CausalChainTracker` path
    remains for explicitly recorded fixes and coexists (the two may be
    unified in a later plan).
  - `session_buddy_how(tool_or_command, project=None, limit=20)`: return
    observed command invocations/flags from `transcript_events` for the
    project; distinguish commands run by agents from tests/checks.
  - `session_buddy_orient(project=None, since="7d")`: bounded digest of
    recent commands, touched files, recurring error fingerprints, and
    active sessions; no prompt content.
- Enforce project + namespace scope and bounded output sizes; call
  `redact()` on command text at read time if a pattern slipped through
  (defense in depth).
- Tests at `tests/unit/mcp/test_transcript_tools.py`: error fingerprint
  normalization, successful-only remediation, destructive-command
  filtering (e.g. `rm -rf`, `git reset --hard`), `how` flag extraction,
  `orient` project scoping/empty-state, no writes/events published.

**Exit criteria:** fixtures produce deterministic fix/how/orient results;
destructive commands never surface as fixes; tests pass.

#### Integration Contract

- **Triggered from:** MCP tools `session_buddy_fix`,
  `session_buddy_how`, `session_buddy_orient` registered in Session-Buddy.
- **Returns to / updates:** read-only results from `transcript_events`
  in the existing DuckDB store; no writes.
- **Demonstrable by:** `uv run pytest tests/unit/mcp/test_transcript_tools.py -q -k "fix or how or orient"`.
- **Rollback signal:** destructive command returned by `fix`, or errors
  leaking unredacted in output; disable/remove the offending tool
  registration without affecting conversation ingestion.
- **Observability added:** MCP tool logging + error envelopes; no new
  metrics required.
- **Fulfils:** `REQ-SBTRANSCRIPT-003`
- **Code markers:** `# req: REQ-SBTRANSCRIPT-003` on fix/how/orient and
  tests.

### Phase 4: Handoff/wip/context packets and staleness warnings

**Goal:** bounded cross-agent carry-over and file-change warnings, using
existing session data/tasks without duplicating Bodai-Kit.

**Tasks:**

- Final-review propagation: register in `profiles.py` `REGISTRATION_MAP`/tier, update `tools/__init__` re-exports + `discovery_tools.py`, refresh `scripts/capture_profile_fixtures.py` fixtures, `EXPECTED_FULL_TOOL_COUNT` + README/AGENTS counts, `TASK_SYSTEM_TOOLS` in `tests/integration/test_live_tool_surface.py`, recapture Mahavishnu `tests/fixtures/mcp_surface/tools_list.json`; full `session_buddy_*` names; handoff composes checkpoint/pre_compact_sync; additive staleness tests for existing consumers.
- Add `session_buddy_handoff_packet(session_id=None, project=None, task_id=None, to_harness=None)` returning a structured packet (goal,
  standing constraints, touched files, passed checks/failed commands,
  open tasks from Session-Buddy tasks if provided) plus a bounded Markdown
  digest (≤ 4 KB) suitable for injection into another agent; read-only,
  project + namespace scoped. It composes existing session data and
  `session_buddy_checkpoint`/`session_buddy_pre_compact_sync` outputs
  rather than replacing them.
- Add `session_buddy_wip(project=None)` — what the most recent session(s)
  in a project were doing, based on `transcript_events` and task status;
  registered in the same transcript tools module.
- Add staleness warnings: when `session_buddy_search_conversations` /
  `blame` / `review` return sessions referencing files that changed after
  the session timestamp (fs mtime or git status), include an additive
  `stale_since`/warning field; do not auto-modify stored rows or change
  existing payload keys (test existing consumers).
- Keep Bodai-Kit handoff/wake as the personal-memory handoff; this packet
  is session/task state for agents and must not write into Bodai-Kit or
  create a parallel memory store. Include tests asserting no Kit/network
  calls and no writes.
- Tests: update `tests/integration/test_live_tool_surface.py` for the new
  tool names; synthetic session + task fixture produces packet/digest with
  expected fields and ≤ 4 KB; staleness flag appears after touching a
  referenced file; project/namespace isolation; existing
  `session_buddy_search_conversations` payload consumers still pass.

**Exit criteria:** handoff/wip return deterministic, bounded output from
existing data; staleness warning tests pass; no write outside
Session-Buddy's store.

#### Integration Contract

- **Triggered from:** MCP tools `session_buddy_handoff_packet` and
  `session_buddy_wip`, and the extended result path of
  `session_buddy_search_conversations` / attribution tools.
- **Returns to / updates:** read-only responses built from
  `conversations_v2`, `transcript_events`, and Session-Buddy task state;
  staleness computed at read time (no mutation).
- **Demonstrable by:** `uv run pytest tests/unit/mcp/test_transcript_tools.py -q -k "handoff or wip or stale"`.
- **Rollback signal:** packet exceeding bound, writes to external stores,
  or staleness false positives blocking reads — revert the tool/path
  independently of ingestion/attribution.
- **Observability added:** MCP tool logs with packet size; no new store
  metrics.
- **Fulfils:** `REQ-SBTRANSCRIPT-004`
- **Code markers:** `# req: REQ-SBTRANSCRIPT-004` on handoff/wip/staleness
  code and tests.

### Phase 5: Redaction, retention, ownership tests and documentation

**Goal:** make the safety and ownership contract explicit and tested.

**Tasks:**

- Add tests asserting: secrets in synthetic transcripts are redacted in
  `transcript_events` and tool outputs; retention/deletion applied through
  existing Session-Buddy deletion paths removes/hides related events;
  visibility filtering applies to every new tool; no Bodai-Kit API call
  and no new database file is created (assert adapter paths).
- Document the tool set and ownership in Session-Buddy docs (and link from
  the related Session-Buddy transcript plan): what is derived, what is
  redacted, what is never stored, and why deja-vu's store was not adopted.
- Add a short "verification" section to the plan/PR with commands run and
  outputs; run ruff/type checks and Session-Buddy's test suite.
- Update any MCP tool surface docs/snapshots in Session-Buddy that list
  tools.

**Exit criteria:** redaction/retention/ownership tests pass; docs explain
the boundary with Bodai-Kit; no new store appears in the diff.

#### Integration Contract

- **Triggered from:** Session-Buddy pytest suite, docs, and tool
  registration tests; quality gate.
- **Returns to / updates:** tests/docs in Session-Buddy; no runtime
  behavior beyond the new tools.
- **Demonstrable by:** full Session-Buddy test suite run for the touched
  test modules; assertions no new DB/local store path is written.
- **Rollback signal:** redaction/retention test failures or any new
  database file assertion failing — block merge.
- **Observability added:** documented verification commands and ingestion
  stats.
- **Fulfils:** `REQ-SBTRANSCRIPT-005`
- **Code markers:** `# req: REQ-SBTRANSCRIPT-005` on redaction/ownership
  tests.

## 6. Required Code Changes

In `~/Projects/session-buddy`:

- [ ] `session_buddy/ingesters/structured_events.py` (new analyzers/
  backfill) and extension to `pax_transcript_ingester.py` for structured
  events.
- [ ] `session_buddy/memory/schema_v2.py` — `transcript_events` table (`CREATE TABLE IF NOT EXISTS`) + columns/indexes (ALTER ADD COLUMN only for later column patches; DDL semicolon-free).
- [ ] `session_buddy/ingesters/redaction.py` — extend `_SECRET_PATTERNS` (Bearer, full Authorization, KEY/TOKEN/SECRET/PASSWORD=, sk-, x-api-key) + unit tests.
- [ ] `session_buddy/mcp/tools/profiles.py`, `tools/__init__.py`, `discovery_tools.py` — register transcript tools + descriptions; update profile fixtures/counts.
- [ ] `session_buddy/stores/reflection_oneiric.py` (or adapter helper) —
  insert/query helpers for transcript events if not in ingester.
- [ ] `session_buddy/mcp/tools/memory/transcript_tools.py` —
  `register_transcript_tools` wired into server registration;
  blame/review/fix/how/orient/handoff_packet/wip tools; search result
  staleness extension.
- [ ] `session_buddy/mcp/pax_transcript_lifespan.py` — structured-event
  ingest loop/backfill wiring.
- [ ] `session_buddy/stores/reflection_oneiric.py` and retention/delete
  callers — delete dependent `transcript_events` in the same idempotent per-statement cascade step (no shared-connection transaction).
- [ ] `tests/unit/test_structured_events.py`,
  `tests/unit/mcp/test_transcript_tools.py`,
  `tests/integration/test_live_tool_surface.py`, retention/redaction tests.
- [ ] Session-Buddy tool docs/surface snapshots.

In `~/Projects/mahavishnu`:

- [ ] Recapture `tests/fixtures/mcp_surface/tools_list.json` via `scripts/check_mcp_tool_surface.py --capture` after Session-Buddy tool additions.
- [ ] Plan/status evidence updates only otherwise.

## 7. Validation Matrix

| Tool / command (Session-Buddy) | Expected outcome | Evidence |
|---|---|---|
| `uv run pytest tests/unit/test_structured_events.py -q` | ingestion/backfill/idempotency/redaction/delete-propagation tests pass | output |
| `uv run pytest tests/unit/mcp/test_transcript_tools.py -q` | blame/review/fix/how/orient/handoff/wip/staleness/isolation tests pass | output |
| `uv run pytest tests/unit/test_pax_transcript_ingester.py tests/unit/mcp/test_pax_transcript_lifespan.py -q` | existing ingestion unchanged | output |
| `uv run pytest tests/integration/test_live_tool_surface.py -q` | live surface includes new tools, existing tools intact | output |
| redaction/ownership tests | no secrets stored/leaked; no new DB/store written | test names |
| `uv run ruff check session_buddy/ingesters session_buddy/mcp/tools tests/unit` | clean | output |
| Tool list/registration check | new tools registered, existing tools intact | test/log |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Capturing prompts/tool results leaks secrets or code | Medium | Store only bounded structured metadata; call `redact()`/`redact_metadata()` per field before write; tests with synthetic secrets including command-line secrets; never store full tool result bodies/prompts; read-time defense-in-depth redaction. |
| Deletion leaves events behind (DuckDB has no cascade) | High | Enumerate delete/retention callers and delete `transcript_events` in the same idempotent per-statement cascade step; test physical removal on session deletion. |
| Blame/review git arguments allow option injection or traversal | Medium | argv-only git, regex-validated commits/ranges, reject leading `-`, `--` before paths, strict project-root path resolution; injection/traversal tests. |
| Conversation tools lack task identity/visibility helpers | Medium | Scope new tables/tools by project + `namespace` copied from `conversations_v2`; isolation tests; do not borrow task-only authz assumptions. |
| Duplicate/split ownership with Bodai-Kit memory | Medium | Explicit non-goal/ownership tests; handoff packet is session/task state only; no Kit calls or writes; docs state Kit remains memory/wake owner. |
| Schema migration on DuckDB session store breaks existing data | Medium | Use existing `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`/table-creation pattern; additive new table; test fresh and migrated DB; no destructive rewrites. |
| Ingestion duplicate events/backfill cursors | Medium | Idempotency key `(session_id, harness, event_uuid)`, `(mtime_ns,size)` tracking, tests re-running ingestion. |
| Blame attribution wrong due to missing commit/edit spans | Medium | Return explicit `basis` (`git-commit`/`edit-span`/`heuristic`), bounded confidence; tests for git and fallback; never claim exact without evidence. |
| Staleness warnings noisy | Low | Compare file mtime/git state to session timestamp; read-time only; tests; can be disabled/ignored by callers. |

## 9. Decision Rule

Done when structured ingestion + blame/review + fix/how/orient + bounded
handoff/wip/staleness tools work on synthetic fixtures with redaction,
deletion-propagation, and ownership tests, and no new store exists. If
scope must be cut, defer `wip` first, then `handoff_packet`; never cut
redaction, deletion propagation, project/namespace scoping, git/path
safety, or no-new-store guarantees.
