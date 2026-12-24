---
status: active
role: canonical
kind: decision
date: 2026-12-24
last_reviewed: 2026-12-24
topic: heal-record-durable-store
title: "Heal records live in a locked JSON store under STATE_DIR, not the blocked self_heal_audit_log table"
related:
  - docs/plans/2026-11-22-heal-loop-consolidation.md
  - docs/decisions/2026-12-24-heal-loop-self-heal-wiring.md
  - docs/decisions/2026-12-23-durable-dlq-workflow-state.md
---

# Heal records live in a locked JSON store under STATE_DIR, not the blocked self_heal_audit_log table

## Context

Phase 3 of the heal-loop consolidation plan requires a heal performed by one
process to be visible to another afterwards. The plan's first option was a
migration for `self_heal_audit_log`, but that table is still `sql_blocked`:
it does not exist and no migration creates it. The plan's fallback is to
record into a store that does exist.

The DLQ and workflow-state files already use one locked read-modify-write
discipline in `mahavishnu.core.locked_state_store`, and the heal loop itself
is already the single healing implementation reached by the CLI, MCP tool,
sweeper and alert handler.

## Decision

- **Keep `self_heal_audit_log` blocked and add no SQL migration.** Durable
  heal records use a dedicated local JSON store at
  `${STATE_DIR}/self_heal/heal_records.json`
  (`get_state_path("self_heal", "heal_records.json")`), through
  `HealRecordStore` in `mahavishnu/core/self_heal/record_store.py`. The L3
  `RuleStore` remains in-memory and is distinct from durable heal records.
- **Record shape.** The versioned wrapper is
  `{"schema_version": 1, "records": {<record_id>: <record>}}`. A
  `HealRecord` Pydantic model (`extra="forbid"`, `frozen=True`) carries
  `record_id`, `task_id`, `task_kind` (`workflow` | `dlq_task`), `action`
  (`heal_workflow` | `heal_dead_letter`), `outcome` (`healed` | `failed` |
  `exhausted`), a UTC `timestamp` (normalized on validation), optional
  `attempts >= 0`, optional `dlq_task_id`, scrubbed `error`, and `adapter`.
  Raw task payloads are never persisted.
- **Redaction.** Errors pass through the public
  `scrub_message` helper in `l3_rule_store.py` (the same credential patterns
  and 1024-character cap used by L3 rules), including on model validation,
  so a token passed directly to the model cannot reach disk. Sensitive task
  keys never enter a record because only whitelisted fields are copied.
- **Locking, corruption and failure semantics.** Appends are a
  read-modify-write merge under the sidecar `flock` via
  `mutate_records_locked` and `atomic_write_text`, so concurrent CLI, MCP
  and sweeper writers cannot lose each other's records. A corrupt state file
  is quarantined as `<file>.corrupt-<ns>-<pid>` on the next read or write;
  the call tolerates it as having no records and the next write starts a
  fresh file. Invalid individual records are skipped and counted rather than
  crashing a heal. A record write failure increments `write_failures`,
  stores `last_write_error`, logs, and is surfaced in the heal pass's
  `errors`; it never aborts or reverses the heal. Repeated completions
  refresh the timestamp/fields of the deterministic `record_id` (derived
  from task kind, task id, action, outcome and DLQ id) rather than adding a
  duplicate row, so `last_healed_at` advances on repeat heals. The store
  keeps at most 10,000 most-recent records (`DEFAULT_MAX_HEAL_RECORDS`,
  configurable per store) and prunes the oldest on append, bounding the
  read-modify-write cost.
- **Wiring.** `bootstrap.initialize_runtime_services` builds
  `app.heal_record_store` before `ResiliencePatterns` and
  `ErrorRecoveryManager`, so both managers share the same store. A manager
  constructed without one falls back to an in-memory `HealRecordStore()`,
  keeping unit tests isolated from the real XDG state directory. A workflow
  heal is recorded only after its workflow-state write succeeds; a DLQ heal
  is recorded only after the DLQ state write succeeds (not after a restore
  or a failed write); failures and exhaustion are recorded on their
  respective paths. The pass result gains an additive top-level
  `heal_records` object with `count`, `last_healed_at` and `write_failures`,
  included in `log_heal_summary`; the exact-pinned `self_heal` object and
  the MCP tool shape are unchanged.
- **Backup.** `mahavishnu backup create` archives the store as
  `heal_records/heal_records.json`, and restore replaces the live file
  atomically under the same lock. A missing file is warned about rather
  than silently omitted.

## Consequences

- A heal performed in one process is visible to a later process through
  `HealRecordStore(path).list_records()` and through the pass result's
  `heal_records` summary; the rollback signal is a stalled `count` while
  heals still succeed.
- The record history is a local owner-only file; it is not yet a queryable
  SQL table. It is bounded to the 10,000 most-recent rows by
  `DEFAULT_MAX_HEAL_RECORDS`, with one refreshed row per
  task/action/outcome signature. Moving it to `self_heal_audit_log` stays
  open until that table is unblocked.
- `REQ-HEAL-004` is stamped on the store and its tests, and Phase 3's
  integration contract fulfils it.
