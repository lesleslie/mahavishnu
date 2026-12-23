---
status: active
role: canonical
kind: decision
date: 2026-12-23
last_reviewed: 2026-12-23
topic: durable-heal-state
title: "Durable DLQ and workflow-state stores use locked merges, leased claims, and an ordered heal commit"
related:
  - docs/plans/2026-11-22-heal-loop-consolidation.md
  - docs/decisions/mcp-backend-wiring-discipline.md
---

# Durable DLQ and workflow-state stores use locked merges, leased claims, and an ordered heal commit

## Context

The heal-loop consolidation made `mahavishnu workflow heal`, the MCP
`mahavishnu_heal_workflows` tool and the background sweeper share one
persisted state path, so a CLI process and the server operate on the same
dead-letter queue and workflow records. Two processes writing whole
snapshots erased each other's entries, a healer killed mid-retry left its
`RETRYING` claim on disk forever, and a crash between committing the DLQ
completion and marking the workflow completed left the workflow `FAILED`
with no blocking DLQ task. The repair needed a written contract for the
store, its locks and its claims.

## Decision

- **Two shared state files, one store discipline.** Unhealed tasks live
  in `${STATE_DIR}/dlq/tasks.json` and workflow records in
  `${STATE_DIR}/workflow_state/workflows.json` (both computed with
  `mahavishnu.core.paths.get_state_path`). Both modules persist through
  `mahavishnu.core.locked_state_store`, which opens a sidecar
  `<file>.lock` with `O_NOFOLLOW` and holds `fcntl.flock(LOCK_EX)` while
  it reads the on-disk document, merges only this process's unpersisted
  upserts and removals, and writes atomically via
  `atomic_write_text`. A failed write keeps the pending mutations so the
  next persist retries them; the in-memory signature is cleared after
  every write so the next read reloads records another process added.
  Reads reload the file when its stat signature changes, overlaying
  unpersisted local changes.
- **Claims are leases.** A DLQ retry claims a task by writing it as
  `RETRYING` with `claimed_at` under the state lock. A second healer
  refuses a live claim (`in_flight`), and the claim is taken over once
  `claimed_at` is older than `claim_stale_after_seconds` (default 3600
  seconds, matching the workflow heal claim's `heal_claimed_at` window).
  A legacy `RETRYING` record with no readable `claimed_at` is treated as
  stale. Both the manual `retry_task` path and the retry processor take
  over stale claims; interrupted or unexpected failures release the
  claim back to `PENDING`.
- **Operator escape paths.** `workflow dlq-requeue <task-id>` (backed by
  `DeadLetterQueue.requeue_task`) moves an `EXHAUSTED` task back to
  `PENDING`, resetting the retry counter by default (or raising the cap
  just enough for one more attempt) and setting `next_retry_at` to now.
  A live `RETRYING` claim is refused unless `--force` is passed;
  `DeadLetterQueue.release_claim` is the narrower claim-release escape.
- **Heal commit order and idempotency marker.** On a successful DLQ
  retry the workflow record is marked `COMPLETED` (with
  `healed_from_failure`, `retry_count`, `heal_claimed_at=None`, and
  `healed_from_dlq_task_id`) **before** the DLQ removal is persisted. If
  that workflow write fails, the DLQ task is restored to `PENDING` and
  reported in `errors`, so the workflow is never left `FAILED` with no
  blocking DLQ task. The restore counts the attempt against `retry_count`
  and reapplies the task's backoff policy, so a persistently unwritable
  workflow-state store exhausts the task at `max_retries` instead of
  re-executing the workflow once per pass. The marker makes re-marking
  idempotent: a heal pass that finds the workflow already completed for
  that DLQ task confirms the state is persisted and completes the DLQ entry
  without re-executing the workflow or double-counting `retry_count`.
- **Honest listing and reporting.** `DeadLetterQueue.list_tasks`
  defaults to no limit so depth counts and `blocking_dlq_ids` are not
  silently capped; CLI summaries report workflows deferred to the DLQ
  and skipped DLQ task counts (including `exhausted`) rather than
  printing a bare `Found 0 tasks`.

## Consequences

- The two stores remain separate files, so the cross-store heal is
  at-least-once rather than transactional: a crash after the workflow
  completion write but before the DLQ persist leaves the DLQ entry on
  disk, and the idempotency marker lets the next pass finish it without
  re-running the workflow.
- A `RETRYING` task whose healer died remains blocked for at most the
  lease window (one hour by default), after which another healer takes
  it over; an operator who does not want to wait can run
  `workflow dlq-requeue --force`.
- The sidecar `.lock` files are persistent and not removed on unlock;
  removing a lock file another process holds open would break mutual
  exclusion. Backups include `dlq/tasks.json` but not the lock files.
- Both stores use POSIX `fcntl` advisory locks, consistent with the
  existing `json_state_store` and hook-bridge feed stores.
