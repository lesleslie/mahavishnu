---
status: complete
role: canonical
topic: scapy-mcp-enrichment-wiring
date: 2026-12-24
last_reviewed: 2026-12-26
owner: mahavishnu-orchestrator
scope: mahavishnu — the gate that names what the scapy-mcp enrichment wiring still lacks
requirements:
  - id: REQ-SCAPYENRICH-001
    title: "The scapy-mcp enrichment wiring is auditable across the three repositories it spans"
authorization: authorized
---

# Scapy-mcp enrichment wiring — the gate that names what is missing

**Date**: 2026-12-24

> **Status: complete (2026-12-26).** Phases 1–3 are done. On 2026-12-26
> `python scripts/audit_scapy_enrichment.py --strict` exits 0 (`state: wired`, 17 present / 0 missing), Flowscape `main` at `fe3c655` carries
> the client provider and CLI wiring, and the product repository's
> `docs/feature-tracking/scapy-mcp-enrichment.md` is `status: wired`.

## 1. Outcome

A reader can ask one command whether the scapy-mcp enrichment feature is
wired, and get an answer that names the surface that is missing rather
than a paragraph of prose that has drifted.

```bash
python scripts/audit_scapy_enrichment.py --strict
```

The command exits 0 only when every surface the wiring depends on is in
place in the repository that owns it. Before the 2026-12-26 wiring landed
it exited 1 and named seven absent surfaces; it now exits 0.

## 2. Goals

1. Replace the feature record's prose answer ("is it wired yet?") with
   a mechanical one that cannot go stale the way prose does.
2. Name the surfaces the wiring depends on, each against the clause
   that requires it, so the gap list reads as a to-do list rather than
   a complaint.
3. Give the state transition from `built` to `wired` an exit code
   instead of a judgement.

## 3. Non-Goals

1. **Implementing the Flowscape client provider.** The provider that
   calls scapy-mcp's `dissect_bytes` is Flowscape's code, in
   Flowscape's repository. This plan does not write it.
2. **The proto revision.** `GraphEdge` and `HeuristicEvent` are
   Flowscape proto messages. They are not on the critical path for
   proving the hook is wired — the enrichment currently rides on the
   Python-side edge model alone.
3. **The GDPR controller/processor reframe and the Article 35 DPIA.**
   Those are v1.x-public-release prerequisites, not pre-1.0 internal
   work. The product repository's `docs/legal/GDPR_POSTURE.md` exists and
   takes a position.
4. **A behaviour test for the enrichment round-trip.** That belongs in
   Flowscape's own integration suite, against the code under test.

## 4. Current Findings

The feature is `built`, not `wired`. The specifications are complete
through ADR 0016 rev 4 (`docs/decisions/0008-scapy-mcp-integration.md` in
the product repository), the consumer-side policy amendment landed in
`docs/decisions/mcp-backend-wiring-discipline.md` §7, and the posture
document exists. What is missing is the code that reaches scapy-mcp.

Four independent reviews (two read-only subagents, dispatched 2026-12-24)
established the following, and the audit encodes each as a surface:

- **No provider calls scapy-mcp.** `flowscape/graph_enrichment.py` ships
  `EnrichmentProvider` (an ABC), `GraphEdgeEnrichment` (with
  `extra="forbid"`), a name-driven `get_provider`, and the no-op
  default — and no implementation of the ABC that talks to the server.
  Flowscape has no `mcp` or `fastmcp` dependency at all.
- **The feed signals and the doctor envelope are not on `main`.** They
  are specified in ADR 0016 and implemented on the unmerged Flowscape
  branch `feature/scapy-enrichment-feed-metrics` (commit `108bfaa`).
  Flowscape `main` has no `doctor` command of any kind.
- **The wire-format guard and the proto messages are absent.** The
  guard is specified (ADR 0016 §"Proto contracts") but not implemented;
  `proto/flowscape.proto` defines neither `GraphEdge` nor
  `HeuristicEvent`.
- **The record had drifted.** It named
  `EnrichmentRegistry.default().enrich_edge(edge)` — a `default()`
  classmethod that was removed on purpose, and a per-edge call site
  that became a per-tick batch — and claimed the end-to-end check
  "cannot be named until v2 fixes ship", which the v2 and v3 revisions
  made false.

The scapy-mcp server side is complete: `dissect_bytes` is served, and
the server's own plan shipped.

## 4.5 Requirements

- **REQ-SCAPYENRICH-001** — the enrichment wiring is auditable across
  the three repositories it spans. Evidence:
  `scripts/audit_scapy_enrichment.py::main`, with the requirement marker
  at `scripts/audit_scapy_enrichment.py:49`.

## 5. Implementation Phases

### Phase 1: The cross-repository wiring audit

**Goal:** one command that answers "is the enrichment wired yet?".

**Tasks:** encode every surface as a named check against the
repository that owns it; resolve sibling repositories from the main
checkout rather than the worktree; report the wire-up contract's three
states; baseline the known gaps so a new one fails the run.

**Exit criteria:** the script runs against the real tree, reports
`built`, names the missing surfaces, and exits 0 against its baseline
while `--strict` exits 1.

#### Integration Contract

- **Triggered from**: `python scripts/audit_scapy_enrichment.py`, from
  the mahavishnu checkout or any of its worktrees.
- **Returns to / updates**: nothing is mutated. The script reads the
  three repositories and writes only its report, and only when
  `--write-baseline` is given.
- **Demonstrable by**: `python scripts/audit_scapy_enrichment.py --strict`
  exits 1 today and names the seven absent surfaces; the same command
  exits 0 once Flowscape lands them.
- **Rollback signal**: the baseline records the known gaps in
  `docs/audit-inventory/scapy-enrichment-baseline.json`; a *new* gap
  fails the run. A surface that silently disappears is caught by
  `tests/integration/test_audit_scapy_enrichment.py`, which asserts
  every baseline key is still a surface the script knows.
- **Observability added**: the report's own summary line —
  `state:`, `present:`, `missing:`, `skipped:` — and the `--json`
  form, which names each surface with its status and location.
- **Fulfils**: REQ-SCAPYENRICH-001

### Phase 2: The canonical record states the wiring truthfully

**Goal:** the product repository's `docs/feature-tracking/scapy-mcp-enrichment.md` names the real
trigger path, the real blocker, and a check that can be run.

**Tasks:** correct the trigger path to the per-tick batch call; replace
the "cannot be named" paragraph with the command; name the seven
absent surfaces; point the next action at Flowscape rather than at a
mahavishnu-side phase that was already done; drop the citations to
plan files that were untracked from git in `c9d7e1300` and do not
resolve on a fresh clone.

**Exit criteria:** the record names `scripts/audit_scapy_enrichment.py`
as its end-to-end check, and the audit's `feature-tracking-record`
surface reports present.

#### Integration Contract

- **Triggered from**: the audit's `feature-tracking-record` surface,
  which asserts that the record names this audit as its check.
- **Returns to / updates**: the product repository's
  `docs/feature-tracking/scapy-mcp-enrichment.md` — the record the execution
  index ranks.
- **Demonstrable by**: `python scripts/audit_scapy_enrichment.py --json`
  reports `feature-tracking-record` with status `present`.
- **Rollback signal**: the audit reports the surface as
  `missing_marker` and the run fails, so a record that stops naming
  the check is caught rather than read.
- **Observability added**: the same `--json` payload, which carries the
  surface's status and the location of the match.
- **Fulfils**: REQ-SCAPYENRICH-001

### Phase 3: Flowscape lands the client provider and the feed

**Goal:** the surfaces this plan audits become present.

**Tasks:** implement `ScapyMcpEnrichmentProvider` in Flowscape, calling
`dissect_bytes` over an MCP client and implementing `enrich_batch` over
the whole edge batch; merge `feature/scapy-enrichment-feed-metrics`
(`108bfaa`) so the four feed signals and `flowscape doctor --enrichment`
are on `main`; add the §7.5 integration test against an in-memory
FastMCP mock scapy-mcp server.

**Exit criteria:** `python scripts/audit_scapy_enrichment.py --strict`
exits 0.

> **Owner: Flowscape.** This phase is recorded here so the dependency is
> visible, not because this repository implements it.

#### Integration Contract

- **Triggered from**: `EnrichmentSettings.default_provider` selecting a

> registered provider name in Flowscape's publish tick.

- **Returns to / updates**: the edge model's enrichment slot, and the

> feed signals the doctor command reports.

- **Demonstrable by**: `python scripts/audit_scapy_enrichment.py --strict`
  exiting 0, and Flowscape's own integration test asserting the
  enrichment round-trip and the incrementing feed signals.
- **Rollback signal**: ADR 0016 §"Rollback Signal" — the three

> data-driven triggers, including
> `timeout_total / cycles_total > 0.5` over five minutes.

- **Observability added**: the four wiring-discipline feed signals, plus
  `timeout_total`, on the enrichment feed.
- **Fulfils**: REQ-SCAPYENRICH-001

## 6. Required Code Changes

- [x] `scripts/audit_scapy_enrichment.py` (new) — the cross-repository
  wiring audit.
- [x] `tests/unit/scripts_tests/test_audit_scapy_enrichment.py` (new) —
  the audit's own behaviour, against a synthetic tree.
- [x] `tests/integration/test_audit_scapy_enrichment.py` (new) — the
  audit against the real tree, and the baseline's integrity.
- [x] `docs/audit-inventory/scapy-enrichment-baseline.json` (new) — the
  known gaps.
- [x] the product repository's `docs/feature-tracking/scapy-mcp-enrichment.md`
  (revised) — the record, corrected.
- [x] the product repository's `docs/decisions/0008-scapy-mcp-integration.md`
  (rev 5) — the stale
  "still open" entries corrected, and the check named.

## 7. Validation Matrix

| tool / command | expected outcome | evidence location |
|---|---|---|
| `python scripts/audit_scapy_enrichment.py --strict` | exits 1, names 7 absent surfaces | this plan's §4 |
| `python scripts/audit_scapy_enrichment.py --baseline docs/audit-inventory/scapy-enrichment-baseline.json` | exits 0, state `built` | `docs/audit-inventory/scapy-enrichment-baseline.json` |
| `pytest tests/unit/scripts_tests/test_audit_scapy_enrichment.py` | 32 passed | the unit suite |
| `pytest tests/integration/test_audit_scapy_enrichment.py` | 5 passed | the integration suite |
| `python scripts/audit_requirements.py` | no phantom for `REQ-SCAPYENRICH-001` | this plan's §4.5 |
| `python scripts/audit_doc_frontmatter.py --repo-root .` | conformant | the schema gate |
| `python scripts/regenerate_execution_index.py --check` | current | the generated-index gate |

## 8. Risks

| risk | likelihood | mitigation |
|---|---|---|
| The audit's markers drift from the code they describe (a Flowscape rename) | medium | each marker is a shape rather than a full symbol name, and the surface list lives in one table a reviewer can read in one sitting |
| The audit goes green while the feature is still broken | medium | it is a *wiring* audit and says so; the behavioural half stays in Flowscape's suite |
| The baseline quietly absorbs a regression | low | the baseline keys on the surface id and only suppresses findings it names; a renamed surface retires its entry, which the integration test catches |
| The sibling repositories are not cloned where the audit runs | high on CI | an absent clone is reported as `unknown` and skipped, never failed — the audit refuses to claim a state it has not observed |

## 9. Decision Rule

The feature moves from `built` to `wired` when
`python scripts/audit_scapy_enrichment.py --strict` exits 0. Not when a
reviewer reads the code and agrees, and not when a prose record says
so — the exit code is the evidence, and the record is updated to match
it.

## Related

- ADR: `docs/decisions/0008-scapy-mcp-integration.md` (in the product
  repository)
- Review findings: `docs/decisions/0009-multi-agent-review.md` (in the product
  repository)
- Record: `docs/feature-tracking/scapy-mcp-enrichment.md` (in the product
  repository)
- Policy: `docs/decisions/mcp-backend-wiring-discipline.md` §7
- Policy: `docs/decisions/wire-up-contract.md` §4
