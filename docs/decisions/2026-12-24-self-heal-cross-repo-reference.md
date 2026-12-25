---
status: active
role: canonical
kind: decision
date: 2026-12-24
last_reviewed: 2026-12-24
topic: self-heal-cross-repo-reference
title: "Mahavishnu's self-heal package is the reference implementation; crackerjack's duplicate is superseded"
related:
  - docs/plans/2026-11-22-heal-loop-consolidation.md
  - docs/decisions/2026-12-24-heal-loop-self-heal-wiring.md
  - docs/decisions/2026-12-24-heal-record-durable-store.md
---

# Mahavishnu's self-heal package is the reference implementation; crackerjack's duplicate is superseded

## Context

Phase 4 of the heal-loop consolidation plan asks for one self-heal
contract across the fleet rather than two implementations that happen to
share a name. Two packages implement the three-layer protocol:

- `mahavishnu/core/self_heal/` — package with `l1_retry.py`, `l2_noop.py`,
  `l3_rule_store.py` and `record_store.py`. It is imported in production by
  `mahavishnu/core/resilience.py`, where the heal loop runs workflow and
  DLQ heals through L1 retry, the L2 pass-through and L3 rule extraction,
  and writes durable heal records. Its package-root `__all__` has eleven
  names: `l1_retry`, `L1RetryExhaustedError`, `L2Noop`, `extract_rule`,
  `apply_rule`, `record_rule`, `RuleStore`, `RuleRecord`, `HealRecord`,
  `HealRecordStore`, `make_heal_record_id`.
- `crackerjack/core/self_heal/` in the sibling repository — a package
  directory, not a single module (the path is
  `crackerjack/crackerjack/core/self_heal/` in that checkout). It has
  `__init__.py`, `l1_retry.py`, `l2_noop.py` and `l3_rule_store.py`, no
  durable record store, and no production importer in crackerjack; only
  its own `__init__.py` and `tests/core/test_self_heal.py` reference it.
  Its API is not interchangeable with Mahavishnu's: it exports
  `L1Exhausted`, `L1Retry`, `retry_with_backoff` (aliased as `l1_retry`,
  with `base_delay` rather than `base_backoff`, no `retry_if` or
  `deadline`), a `L2Noop` dataclass plus an async `l2_noop` function
  taking `operation`/`l1_context`/`claude_turn`, and keyword-only L3
  helpers with different signatures. Both packages carry the L2 marker
  `noop_recovery`; the marker is the only shared constant.
- Crackerjack's own shipped plan
  `crackerjack/docs/plans/2026-11-14-remove-dead-module-cluster.md` in the
  crackerjack repository classifies `core/self_heal/` as category A pure dead
  code and includes `self_heal` plus its three modules in Phase 4's
  `crackerjack.core` deletion cluster. The local crackerjack checkout
  still tracks the package and its test, so that deletion is open in the
  sibling repo.

## Decision

- **Mahavishnu's `mahavishnu/core/self_heal/` is the reference.** Its
  contract is the package-root `__all__` above, the L2 marker
  `noop_recovery`, L1 bounded retries with exponential backoff and an
  optional retry predicate/deadline, L3 rule extraction that scrubs
  credentials and caps message length, and the durable heal-record store.
  `tests/unit/test_self_heal.py::TestPublicContract` pins the public
  surface so a rename cannot silently change the contract.
- **Crackerjack's `crackerjack/core/self_heal/` is superseded.** Do not
  treat it as interchangeable with Mahavishnu's package, do not port its
  API into Mahavishnu, and do not import either package across the
  repository boundary. Its scheduled deletion is a crackerjack change and
  publish, tracked by crackerjack's own dead-module plan; it is outside
  this repository's branch.
- **This plan's in-repo Phase 4 work is complete.** The comparison and
  reference decision are recorded here; the only remaining action is the
  sibling-repo deletion, which no Mahavishnu change can perform.

## Consequences

- Mahavishnu's self-heal package is the single documented reference, wired
  into the production heal loop and covered by its own tests plus the
  heal-loop wiring tests.
- Until crackerjack deletes its copy, the two packages still differ in
  names and signatures. A reader who needs the protocol must use
  Mahavishnu's contract and must not assume crackerjack's names exist in
  Mahavishnu: `L1Exhausted`, `L1Retry` and `retry_with_backoff` are absent,
  and `l2_noop` there is a callable helper whereas Mahavishnu's `l2_noop`
  attribute is the submodule, not a helper function.
- Closing the Phase 4 exit criterion fully requires that crackerjack
  change; that repository's own shipped plan already authorises it, and
  this decision records the supersession rather than leaving the duplicate
  ambiguous.
