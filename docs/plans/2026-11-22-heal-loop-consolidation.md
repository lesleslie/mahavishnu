---
status: active
role: implementation
kind: plan
date: 2026-11-22
last_reviewed: 2026-11-22
superseded_by:
blocks_on: []
topic: routing-composition
requirements:
  - id: REQ-HEAL-001
    title: "Every heal entry point reaches the same healing implementation"
  - id: REQ-HEAL-002
    title: "The heal CLI reports the tasks it found and the tasks it healed"
  - id: REQ-HEAL-003
    title: "The three-layer self-heal protocol is wired into the heal loop or removed"
  - id: REQ-HEAL-004
    title: "The heal loop records what it healed, in a durable store"
title: "Heal loop consolidation — one healing implementation, three entry points"
---

# Heal loop consolidation

## 1. Outcome

There is one healing implementation, and every entry point reaches it.
The three-layer protocol that was built for it is either wired in or
removed. The heal loop records what it healed.

## 2. Goals

1. Make the CLI, the MCP tool and the protocol one system rather than
   three.
2. Stop the CLI reporting "DLQ is empty" when the queue is not empty.
3. Give the self-heal package either a caller or an honest end.

## 3. Non-Goals

- Redesigning the healing policy — what counts as healable, how many
  attempts, when to escalate. This plan fixes the plumbing, not the
  judgement.
- The git-level heal layer the June 2026 plan promised. It has no
  consumer and no live symptom; see §4.4.
- The `self_heal_audit_log` table. Phase 4 makes the record durable; if
  the table stays blocked, the record moves to the store that exists.

## 4. Current Findings

### 4.1 Three entry points, three implementations

| Entry point | Reads from | Heals | State |
|---|---|---|---|
| `mahavishnu_heal_workflows` (MCP tool, `mcp/server_core.py:1288`) | FAILED workflows from `workflow_state_manager` | via `app.error_recovery_manager.monitor_and_heal_workflows()` | **wired** |
| `mahavishnu workflows heal` (CLI, `_main_cli.py:204` → `:394`) | PENDING tasks from a **fresh local** `DeadLetterQueue()` | — | **always empty** |
| `mahavishnu/core/self_heal/` (the protocol package) | — | — | **unwired** |

### 4.2 The CLI cannot see the queue it is meant to drain

`mahavishnu/_main_cli.py:394-405`:

```python
async def _async_heal_workflows() -> dict:
    """Trigger workflow healing from the dead letter queue."""
    from .core.dead_letter_queue import DeadLetterQueue
    from .core.status import DeadLetterStatus

    # Heal path only ever calls list_tasks; the fail-closed flag is inert here
    # because this DLQ instance never enqueues. Use a fresh local queue.
    dlq = DeadLetterQueue()

    failed_tasks = await dlq.list_tasks(status=DeadLetterStatus.PENDING)
    if not failed_tasks:
        return {"status": "no_failed_workflows", "message": "DLQ is empty"}
```

The real queue is `app.dlq` (`mahavishnu/core/dlq_integration.py:402`), and
it is fed by the event transport
(`mahavishnu/core/events/transport.py` enqueues on a failed event) and by
`dlq_integration.py` itself. The CLI constructs a **separate, empty**
instance that only ever calls `list_tasks` — so the command always reports
"DLQ is empty" and always heals nothing, while the running server's queue
accumulates pending dead-letter tasks.

The comment documents the cause precisely. What it does not do is close the
gap. **An operator running `mahavishnu workflows heal` is told there is
nothing to heal.** The MCP tool, which reaches the same queue through the
app, would tell them otherwise.

### 4.3 The protocol package has no caller

`mahavishnu/core/self_heal/` exports eight public names —
`l1_retry`, `L1RetryExhaustedError`, `L2Noop`, `extract_rule`,
`apply_rule`, `record_rule`, `RuleStore`, `RuleRecord` — and its own
docstring describes the intended shape:

> Three-layer self-heal protocol (Spec #4, Phase 2).
> L1 (transient retry), L2 (no-op), L3 (rule extraction) …
> MCP wiring follows when the `self_heal_audit_log` table is unblocked.
> Substrate status: `sql_blocked`. v0 is in-memory only.

**Nothing in the fleet imports it.** The only importer is
`tests/unit/test_self_heal.py`. The package was last touched on
2026-10-15, so the orphan audit's 30-day window has moved past it and the
gate structurally cannot see it — a fully built, fully tested, entirely
unwired package.

The `self_heal_audit_log` table was never created: no migration mentions
it. So L3's rule store is in-memory and its records go nowhere.

### 4.4 What the archived plan wanted

`docs/plans/.archive/2026-06-22-three-layer-self-heal.md` (2026-06-22)
promised a different shape — `mahavishnu/core/heal/` with `protocol.py`,
`l1.py`, `l2.py`, `l3.py`, `metrics.py`, plus `mahavishnu/core/git_heal.py`
with `push_with_heal`, `rebase_with_heal`, `merge_with_heal`, plus
`mahavishnu/cli/heal_coverage_cli.py`. Its architecture note read:

> Generic protocol in `mahavishnu/core/heal/` … Git-specific
> implementations in `mahavishnu/core/git_heal.py` using the protocol.
> Existing `heal_workflows` (per-workflow) is the outer loop; this is the
> inner loop.

**That intent is still unmet, and the shape is what actually shipped.**
The three layers exist, under different filenames
(`l1_retry.py`, `l2_noop.py`, `l3_rule_store.py`). The outer loop exists and
is wired (`resilience.py:963`, reachable from the MCP tool and from a
sweeper at `resilience.py:1157`). **The inner loop was never connected to
the outer one.**

The git layer was never built at all — `core/heal/`, `core/git_heal.py`
and `cli/heal_coverage_cli.py` do not exist, and `rebase_with_heal` /
`merge_with_heal` appear nowhere. The merge pipeline's own retry logic
(`merge_to_main.py:430`) retries *review verdicts*, not git failures, so
there is no consumer for a git-heal wrapper.

**Verdict on the archived plan:** superseded by the implementation that
actually shipped, which took a different shape and delivered the outer
half. The inner half — the protocol wired into the outer loop — is still
owed, and that is this plan.

### 4.5 A duplicate implementation in a sibling repo

`crackerjack/core/self_heal.py` exists alongside mahavishnu's, with its
own test (`crackerjack/tests/core/test_self_heal.py`). Two
implementations of the same idea, in two repos, with no shared contract.

## 4.5 Requirements

- **REQ-HEAL-001** — Every heal entry point reaches the same healing
  implementation.
- **REQ-HEAL-002** — The heal CLI reports the tasks it found and the
  tasks it healed.
- **REQ-HEAL-003** — The three-layer self-heal protocol is wired into
  the heal loop or removed.
- **REQ-HEAL-004** — The heal loop records what it healed, in a durable
  store.

## 5. Implementation Phases

### Phase 1: One healing implementation

**Goal:** the CLI, the MCP tool and the protocol call the same function.

**Tasks:**

1. Choose the single implementation. `resilience.py`'s
   `monitor_and_heal_workflows` is the one with a caller and the one the
   MCP tool already reaches; it becomes *the* healing entry point.
2. Give it a source of truth for "what needs healing" that both surfaces
   can reach — the failed workflows it reads today, plus the dead-letter
   tasks the CLI meant to read. The two are different populations
   (a workflow that failed vs a task whose event could not be
   delivered), so the healing implementation takes both, rather than one
   replacing the other.
3. Fix the CLI to call it. The CLI is a separate process from the running
   server, so it cannot read the server's in-memory `app.dlq`; it reaches
   the same queue through the store the queue is persisted to, or through
   the MCP server's tool. Pick one and record it in the CLI's docstring.
4. Make the CLI report what it found and what it healed, rather than a
   fixed "no_failed_workflows" string.
5. Stamp `REQ-HEAL-001` and `REQ-HEAL-002`.

**Exit criteria:** with pending dead-letter tasks present, `mahavishnu
workflows heal` reports them and heals them; the MCP tool reports the
same population.

#### Integration Contract — `mahavishnu workflows heal`

- **Triggered from**: the operator running `mahavishnu workflows heal`
  (`_main_cli.py:204`), which calls `_async_heal_workflows()`.
- **Returns to / updates**: the dead-letter queue's task states — healed
  tasks leave `PENDING` — and the CLI's own output, which names the
  tasks it healed.
- **Demonstrable by**: `pytest tests/integration/test_worktree_workflow.py -q`
  is not the right test here — this one is
  `pytest tests/unit/test_dead_letter_queue.py -k heal -q`, plus a CLI
  test that seeds a pending task and asserts the command reports it.
- **Rollback signal**: the CLI reports `healed: 0` while the queue still
  holds pending tasks — the exact condition Phase 1 removes, and visible
  as a non-zero pending count in the command's own output.
- **Observability added**: the count of tasks found and healed, in the
  command's output, and in the healing implementation's log.

### Phase 2: Wire the protocol in, or take it out

**Goal:** the three-layer protocol either runs inside the heal loop, or
it is gone from the tree.

**Tasks:**

1. Decide, and write the decision down before writing the code:
   - **Wire it.** L1 (`l1_retry`) wraps the heal attempt with bounded
     attempts and exponential backoff; L2 (`L2Noop`) marks a heal that
     deliberately did nothing; L3 (`extract_rule` / `RuleStore`) turns a
     failed heal into a rule. The heal loop calls L1 around each attempt
     and L3 on each failure.
   - **Or remove it.** Delete `mahavishnu/core/self_heal/` and
     `tests/unit/test_self_heal.py`, and note the removal in the
     changelog.
2. If wiring it: the outer loop gains the inner loop, which is exactly
   what the June 2026 plan's architecture note described and what never
   happened.
3. If removing it: the L2Noop marker string that "downstream callers
   depend on" has no downstream callers — verify that before deleting,
   and record the verification.
4. Stamp `REQ-HEAL-003`.

**Exit criteria:** `rg` finds no production module exporting a
self-heal symbol that nothing imports; and the heal loop either retries
through L1 or the package is gone.

#### Integration Contract — the self-heal protocol in the heal loop

- **Triggered from**: the healing implementation's attempt loop, from
  Phase 1.
- **Returns to / updates**: the heal attempt's outcome — retried,
  succeeded, or recorded as a rule — and the rule store's contents.
- **Demonstrable by**: `pytest tests/unit/test_self_heal.py -q` plus a
  test that a failing heal is retried with backoff, observable in the
  attempt count.
- **Rollback signal**: the heal loop's attempt count climbs on a heal
  that previously took one attempt — visible in the heal log's attempt
  count.
- **Observability added**: attempts per heal, and rules extracted, in the
  heal implementation's counters.

### Phase 3: Make the record durable

**Goal:** a heal that happened is recorded somewhere that survives the
process.

**Tasks:**

1. The `self_heal_audit_log` table does not exist and no migration
   creates it. Either write the migration, or record into the store that
   does exist — the DLQ's own persistence, or the event stream the
   transport already writes to.
2. A healed task leaves a durable trace: which task, which heal, when,
   and what the outcome was.
3. Stamp `REQ-HEAL-004`.

**Exit criteria:** a heal performed in one process is visible to a
different process afterwards.

#### Integration Contract — the heal record

- **Triggered from**: the healing implementation, on each completed heal.
- **Returns to / updates**: the durable store — the heal record, with
  task id, timestamp and outcome.
- **Demonstrable by**: a test that performs a heal in one fixture and
  reads the record back from the store.
- **Rollback signal**: the heal record's write count stops climbing while
  heals still happen — visible in the store's own counters.
- **Observability added**: the heal record count and last-heal timestamp,
  exposed on the heal surface.

### Phase 4: Settle the cross-repo duplicate

**Goal:** the fleet has one self-heal contract, not two implementations
that happen to agree.

**Tasks:**

1. Compare `mahavishnu/core/self_heal/` with
   `crackerjack/core/self_heal.py` and decide which is the reference.
2. If one supersedes the other, record the supersession and delete the
   loser — including in the sibling repo, which means a
   `crackerjack` change and a publish.
3. If they genuinely serve different contexts, write the contract both
   satisfy, so the next reader does not assume they are interchangeable.

**Exit criteria:** one reference implementation, and the other repo either
defers to it or holds a documented distinct contract.

#### Integration Contract — the shared self-heal contract

- **Triggered from**: either repo's heal implementation, at import time.
- **Returns to / updates**: the shared contract's module, and the two
  repos' adapters to it.
- **Demonstrable by**: each repo's own test suite passes against the
  shared contract.
- **Rollback signal**: one repo's heal tests fail after the contract
  change — visible in that repo's suite.
- **Observability added**: none new. The contract is an interface, not a
  signal.

## 6. Required Code Changes

- [ ] `mahavishnu/_main_cli.py` — the CLI reaches the real queue
- [ ] `mahavishnu/core/resilience.py` — the one healing implementation
- [ ] `mahavishnu/core/self_heal/` — wired in, or removed
- [ ] `tests/unit/test_self_heal.py` — follows Phase 2's decision
- [ ] `crackerjack/crackerjack/core/self_heal.py` — Phase 4's outcome

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `mahavishnu workflows heal` | names the pending tasks and the healed count | command output |
| `pytest tests/unit/test_self_heal.py -q` | pass | pytest output |
| `pytest tests/unit/test_dead_letter_queue.py -q` | pass | pytest output |
| `rg -l 'core\.self_heal' --type py mahavishnu/` | only the package itself and its test — or a production caller | stdout |
| `python scripts/audit_orphans.py --baseline docs/audit-inventory/orphan-baseline.json` | exit 0 | stdout |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| The CLI cannot reach the server's in-memory queue at all | high | This is the bug, not a risk of the fix. Phase 1 must pick the persisted path or the MCP path and record which |
| Removing the self-heal package discards a protocol someone intended to use | medium | Phase 2 requires the decision to be written down first, and a `rg` verification that nothing depends on it — including the L2Noop marker |
| Consolidating with crackerjack requires a publish in that repo | medium | Phase 4 is last and independently shippable; the reference decision can be made without the cross-repo change |
| The `self_heal_audit_log` table stays blocked | medium | Phase 3 has a fallback — the store that exists — so the record is durable either way |

## 9. Decision Rule

Phase 1 ships first and alone: it fixes a command that currently always
says there is nothing to heal. Phases 2 and 3 are separable; Phase 2
requires a written decision before any code. Phase 4 is the last and the
only one that touches a sibling repo.

If Phase 2 is cut, the package stays unwired and the orphan gate cannot
see it — so the *decision* in Phase 2 is the deliverable, and it must
land even if the code does not.

## References

- `docs/plans/.archive/2026-06-22-three-layer-self-heal.md`
- `mahavishnu/core/self_heal/`
- `mahavishnu/core/resilience.py:963`
- `mahavishnu/_main_cli.py:204,394`
- `mahavishnu/core/dlq_integration.py:402`
