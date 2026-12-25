---
status: active
role: canonical
kind: decision
date: 2026-12-23
last_reviewed: 2026-12-24
topic: continuity-ownership
title: "Continuity ownership map: Penny/Pax, Session-Buddy, and Bodai-Kit"
related:
  - docs/adr/020-bodai-ecosystem-memory-architecture.md
  - docs/specs/2026-12-23-penny-sb-kit-continuity-contract-design.md
  - docs/specs/2026-10-30-task-workflow-backlink-design.md
  - docs/decisions/2026-11-27-native-llm-routing-service.md
  - docs/decisions/2026-12-11-oneiric-pax-bridge.md
  - docs/decisions/2026-12-06-pydantic-ai-posture.md
  - docs/plans/2026-11-20-fleet-memory-retrieval-quality.md
  - docs/plans/2026-12-11-pax-main-harness-and-review-economics.md
---

# Continuity ownership map: Penny/Pax, Session-Buddy, and Bodai-Kit

## Context

ADR 020 fixed the semantic ownership of the ecosystem's memory stores: Bodai Kit
owns operator continuity, Session-Buddy owns session evidence, Mahavishnu owns
control-plane state, Akosha owns analytical/derived intelligence, and
Crackerjack owns quality learning.

A later integration pass proposed Penny/Pax↔Bodai-Kit, Session-Buddy↔Penny,
Session-Buddy↔Bodai-Kit, and three-way integrations. Several proposals sat
below 0.65 not because they were technically hard, but because they would
create a second writer for a record type whose owner was unstated. The task
bridges, reminders, automatic reflection mirror, model broker, and combined
governance gate were the clearest cases.

This record completes the ownership map for those surfaces without creating a
new canonical store. It is the decision companion to
`docs/specs/2026-12-23-penny-sb-kit-continuity-contract-design.md` and is
subordinate to ADR 020 §1; where this map is silent, ADR 020 controls. It does
not re-plan retrieval quality or the promotion ladder (owned by
`docs/plans/2026-11-20-fleet-memory-retrieval-quality.md`) or the Pax `bodai`
MCP mount (Phase A3 of
`docs/plans/2026-12-11-pax-main-harness-and-review-economics.md`).

## Decision

### 01. ADR 020 stands; ownership is per record type, not per service

| Record type | System of record | Allowed writers | Projections / readers | Must not become |
|---|---|---|---|---|
| Operator continuity: durable decisions, preferences, relationships, handoffs, reviewed lessons, behavioural context | **Bodai-Kit** | Kit tools and REST (`/memories`, `/memories/wip`, promotion/review, correction/tombstone) | Penny welcome/status (`/presence/stand`, `/kit/left-off`, open loops), Pax recall commands and skills | A raw session archive or automatic dump |
| Session evidence: raw conversation turns, transcripts, distilled reflections, project-scoped history, provenance | **Session-Buddy** | SB conversation capture/import, `session_buddy_store_reflection`, `session_buddy_store_conversation*` | Kit candidate promotion, Penny history commands and skills | Operator continuity authority or task execution state |
| Bodai task records: task content, owner, status, tags, task-to-workflow link | **Session-Buddy Bodai Task System** | `session_buddy_tasks_create`, `_update`, `_complete`; `workflow_id` only through `tasks_link_workflow` | Penny read-only task projection, Mahavishnu handoff | Kit, Pax, or a second task store |
| Workflow / dispatch execution state: workflow id, results, pool/worker state | **Mahavishnu** | Orchestrator and workflow tools | SB task `workflow_id` link, Penny `/fleet` | A long-term semantic memory |
| Personal open loops and commitments, including their due dates | **Bodai-Kit** | Kit `/open-loops/`, `/commitments`, Kit remind/loop tools | Penny read-only panel and commands | Session-Buddy tasks or Pax runtime tasks |
| Session-scheduled reminders (natural-language scheduler) | **Session-Buddy** | `session_buddy_create_reminder`, `_parse_natural_time`, `_list_due_reminders` | Penny read-only reminder count/commands | Bodai-Kit open loops (Kit due-dated loops are not SB reminders) |
| Code graph: symbols, edges, queries | **Session-Buddy** (single code-graph authority; Mahavishnu indexes/emits, Akosha derives) | SB code-graph ingest (`store_code_graph_from_mahavishnu`), SB code/code-graph tools | Penny `/impact` command, future Kit memory enrichment | A Kit or Pax code graph |
| Capture pause and notification read state | **Bodai-Kit** for global pause and read markers; **Pax** for its own session-local suppression | Kit `/capture/pause`, Kit notifications; Pax session flag | Penny displays both states read-only | A Pax toggle that silently changes Kit's global pause |
| Model routing and harness credentials | **Native LLM routing service** for routing; **Pax** login/keyring and settings for harness credentials; **Kit model-matrix** for Kit's own model config | Each owner only | Penny model list/status if needed | Kit becoming Pax's credential broker without a separate security decision |
| Policy layers: operator hard rules, memory-write lint, harness permissions | **Kit** for operator hard rules; **Session-Buddy** for `lint_memory`; **Pax** for permissions/sandbox | Each owner only | A future composite gate may consult them; none may claim cross-layer enforcement | One layer silently overruling another |

Kit's own `/tasks/` endpoints are Kit-owned work items; they are not the Bodai
Task System and are not mirrored into Session-Buddy. Likewise, Session-Buddy's
tasks are not copied into Kit loops. Kit's due-dated open loops and
Session-Buddy's scheduler reminders are distinct record types: the existing
"tasks and reminders" surface named in
`docs/decisions/2026-12-06-pydantic-ai-posture.md` stays with Session-Buddy's
scheduler; Kit's operator-facing loops stay with Kit. If a record needs to
reference a record in another system, the reference is typed and stored on the
referencing record (for example `source_kind` + `source_ref`, or a workflow
link), never a copy.

### 02. Cross-system references use typed links, not replicas

A cross-system link names the owner and the owner's opaque identifier. A
projection may display the linked record read-only and label its owner and
freshness, but it must not mutate the other owner's record. Bidirectional sync
is not authorized by this decision; it would need its own conflict-resolution
and ownership decision.

### 03. Memory promotion stays reviewed

The ADR 020 lifecycle remains the only path from evidence to operator
continuity:

`captured → derived → candidate → reviewed → promoted`, terminal `rejected` and
`superseded`.

Session-Buddy may keep a reflection. Kit may promote a reviewed candidate.
Automatic Session-Buddy→Kit mirroring is rejected: it turns evidence into
continuity without review and creates two writers for the same claim.
Corrections and tombstones are emitted by the semantic owner under ADR 020.
Dedupe detection (Kit's match/recall and Session-Buddy's fingerprint tools) is
advisory; it flags candidates and contradictions for review and never merges
silently.

### 04. Code graph ownership is Session-Buddy's

The archived code-indexing design already assigned canonical code-graph
storage and query authority to Session-Buddy, with Mahavishnu indexing and
emitting and Akosha deriving from Session-Buddy's reflection DB. This decision
keeps that split. Penny/Pax may add read-only code-graph queries; Kit does not
store a second code graph.

### 05. Model credentials are not bridged now

The native LLM routing service is the default gateway for harness model calls
(`docs/decisions/2026-11-27-native-llm-routing-service.md`). Pax's own provider
login/keyring remains Pax's. Kit's model-matrix stays Kit's internal model and
credential configuration. Turning Kit into a Pax model/credential broker is
deferred and requires its own security decision; read-only model-list display
does not.

### 06. Capture controls and read-state ownership are split by scope

Kit owns its own operator-control state: its capture pause endpoint and its
notification read markers are local Kit state, not ecosystem control-plane
state (which remains Mahavishnu's per ADR 020 §1), and no component routes
another owner's writes through them. Pax owns session-local suppression (for
example a private-session flag decided by the operator). Penny may display
either state and may offer an explicit action that calls Kit's pause endpoint
only after operator confirmation; it must not silently flip the global switch
or invent a local read cursor for Kit notifications.

### 07. Policy composition is deferred

The three policy layers remain independently owned. A narrow memory-write guard
that calls Session-Buddy `lint_memory` before a Kit write may be considered
separately once the contract spec is accepted; a combined "governance gate"
that implies ecosystem-wide enforcement is not authorized by this decision.

### 08. Implementation consequence

With ownership stated, the read-only/assistive subset is authorized for
implementation planning and review:

- unified read-only work view (Kit loops/commitments/reminders + SB tasks),
  labelled by owner;
- `verify-claim` and `audit-memory-dupes` as read-only skills;
- code-graph `/impact` read command (Session-Buddy);
- capture-pause indicator and Kit read-state `/noticed` command;
- read-only `close-the-loop` suggestions (no writes).

Subsequent decisions refine the remaining list:

- continuity-side action bridges — the first explicit slice (Kit open-loop
  actions, Session-Buddy task create/complete, and Session-Buddy reminder
  create/cancel) is governed by
  `docs/decisions/2026-12-24-continuity-action-bridges.md`; the shipped
  `docs/specs/2026-10-30-task-workflow-backlink-design.md` contract for the
  task→workflow link stands unchanged;
- automatic reflection mirroring into Kit remains rejected (reviewed promotion
  remains the path; retrieval quality is owned by the fleet-memory plan);
- Kit model integration is read-only model list/status only; Kit as Pax
  model/credential broker remains deferred — see
  `docs/decisions/2026-12-24-continuity-scope-closure.md`;
- unified recall is the read-only `/recall-all` command, not a new service —
  see `docs/decisions/2026-12-24-continuity-scope-closure.md`;
- composite policy gate remains not authorized; the narrow explicit
  reflection-aware lint preflights for `/candidate` and `/loop add` are
  governed by `docs/decisions/2026-12-24-continuity-policy-guard.md` and remain
  single owner-layer checks.

Bidirectional sync is closed and removed from further implementation (see
`docs/decisions/2026-12-24-continuity-scope-closure.md`).

## Consequences

- Penny/Pax can present one coherent continuity view without becoming a third
  memory authority or a second task store.
- Read-only projections become cheap and reviewable because every row names
  its owner and each system can be queried independently.
- Write bridges remain deliberately absent; adding one later will require a
  new decision and an idempotency/conflict contract.
- Integrations that duplicated a record (task mirror, automatic memory dump)
  are explicitly rejected, so later proposals can be measured against this
  map rather than re-litigated.
