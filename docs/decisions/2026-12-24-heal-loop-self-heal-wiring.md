---
status: active
role: canonical
kind: decision
date: 2026-12-24
last_reviewed: 2026-12-24
topic: heal-loop-self-heal-wiring
title: "The three-layer self-heal protocol is wired into the heal loop, with a single-attempt inner resilience call"
related:
  - docs/plans/2026-11-22-heal-loop-consolidation.md
  - docs/decisions/2026-12-23-durable-dlq-workflow-state.md
---

# The three-layer self-heal protocol is wired into the heal loop, with a single-attempt inner resilience call

## Context

`mahavishnu/core/self_heal/` implements the three-layer protocol (L1
`l1_retry`, L2 `L2Noop`, L3 `extract_rule`/`RuleStore`) and has its own
tests, but no production module imported it. Phase 2 of the heal-loop
consolidation plan required either wiring it into the heal loop or
deleting it, with a written decision before code and the semantic
conflict between `execute_with_resilience` and `l1_retry` resolved first.

Two read-only reviews agreed that wiring is the right choice: the
protocol is built, tested, and matches the plan's goal of giving the
heal loop an inner retry loop. Removing it would discard the protocol
and its tests and leave the heal loop's only retry policy inside
`execute_with_resilience`.

## Decision

- **Wire the protocol into the heal loop.** In
  `mahavishnu/core/resilience.py`, `_heal_claimed_workflow` runs its
  heal attempt through `l1_retry` (`max_attempts=3`, 2 s exponential
  backoff), `L2Noop.run` wraps the single attempt as the pass-through L2
  slot, and an exhausted attempt records an L3 rule with
  `extract_rule("heal_workflow", cause, context=...)` into
  `ErrorRecoveryManager.self_heal_rules` via `record_rule`. Only errors
  classified TRANSIENT or NETWORK consume the L1 retries: the retry
  predicate reuses the manager's existing classification, so
  PERMANENT/PERMISSION/VALIDATION/RESOURCE failures stop after one
  attempt (as they did before), and the pass deadline stops further
  retries when the next backoff would overrun it.
  `_retry_dead_letter_task` runs one execution per `retry_task` call
  through the same L1/L2 wrapper and records an L3 rule under
  `heal_dead_letter`; the dead-letter queue owns the retry count and
  backoff, so `max_retries` is not multiplied. Heal failure is recorded
  once per failed heal (not once per L1 attempt), handled errors escaping
  the body still record one failure without aborting the batch, and the
  heal returns failure so workflow claims are released and the DLQ retry
  counts one failed attempt.
- **Resolve the semantic conflict with a single-attempt inner call.**
  `execute_with_resilience` returns `{"success": ...}` and retries
  internally; `l1_retry` retries only raised exceptions. Add a validated
  `max_attempts: int | None = None` override to
  `execute_with_resilience`: when passed `1` by the heal loop, the call
  executes the operation once and, on failure, returns the failure dict
  without invoking recovery retries or fallbacks. Default `None`
  preserves the existing recovery behavior. `l1_retry` is therefore the
  sole retry loop for a heal attempt. A raising boundary converts a
  failed result dict (`success` is false) into the typed
  `WorkflowExecutionError` from `mahavishnu/core/errors.py`, so L1 sees
  a raised error and retries it. Never report success on timeout or
  exhaustion.
- **L2 marker verification.** Before deciding, the marker check was run:
  `rg -n 'noop_recovery|L2Noop|core\.self_heal' mahavishnu/ tests/ docs/`
  found `L2Noop.MARKER == "noop_recovery"` only in
  `mahavishnu/core/self_heal/l2_noop.py`, its package docstring, its own
  test, and the plan/audit prose. There are **no production callers** of
  `L2Noop.MARKER` or `L2Noop`; the marker is kept unchanged and is now
  emitted by the heal loop's additive observability instead of being a
  compatibility constraint for a deletion.
- **Observability is additive.** `ErrorRecoveryManager` tracks
  `heal_attempts` and `self_heal_rules`; the heal pass result gains a
  `self_heal` object with per-pass `attempts`, `rules_recorded`, and
  `l2_marker` (`noop_recovery`), and the heal summary log includes the
  counts. The MCP envelope, tool description, version, and surface
  fixture do not change because no MCP-facing shape or description
  changed.

## Consequences

- A transient/network heal failure now gets three total attempts with
  2 s + 4 s exponential backoff before it is recorded as failed; other
  error classifications stop after one attempt. The pass deadline stops
  further retries when the next backoff would overrun it, and the inner
  `execute_with_resilience` call no longer retries on its own. Callers
  that do not pass `max_attempts` keep the existing behavior.
- Rules are in-memory for v0 (the `self_heal_audit_log` table remains
  blocked); durable heal records are a separate locked JSON store, per
  `2026-12-24-heal-record-durable-store.md`.
- Rollback signal: the heal attempt count rises for a workflow that
  previously took one attempt, visible in the pass result's
  `self_heal.attempts` and the manager's `heal_attempts` counter.
