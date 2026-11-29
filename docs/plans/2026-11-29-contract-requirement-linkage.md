---
status: draft
role: implementation
kind: plan
date: 2026-11-29
last_reviewed: 2026-11-29
superseded_by:
blocks_on: []
topic: contract-requirement-linkage
title: "Contract requirement linkage — every phase says what it delivers"
related_plans:
  - docs/plans/2026-11-07-mcp-tool-disambiguation.md
  - docs/plans/2026-11-22-cross-repo-requirement-stamping.md
requirements:
  - id: REQ-CONTRACT-001
    title: "Every Integration Contract block in a live plan names the requirement ids it delivers"
    description: "A phase deliverable that fulfils no declared requirement is traceable to nothing, and a reader cannot tell which requirement a phase claims. The block names them in a `**Fulfils**:` bullet, and an audit fails a new gap."
    implementation_repo: mahavishnu
---

# Contract requirement linkage — every phase says what it delivers

## 1. Outcome

Every Integration Contract block in a live plan names the requirement
IDs it delivers, and the audit that says so is a gate rather than a
report.

**Success signal:** `python scripts/audit_contract_requirements.py
--baseline docs/audit-inventory/contract-requirements-baseline.json`
reports zero findings, and the baseline file is gone because there is
nothing left to baseline.

## 2. Goals

1. Every phase's contract block carries a `**Fulfils**:` bullet naming
   the requirements it delivers.
2. A block in a plan that declares no requirements says so explicitly,
   with a rationale — `n/a` is a valid answer when it carries one.
3. A *new* unlinked block fails the build.

## 3. Non-Goals

- Declaring requirements for plans that have none. A plan with no
  requirements is not a defect; it is a plan that has not been
  decomposed into claims yet.
- Requiring a *unique* requirement per block. A phase can deliver
  several, and most do.
- Re-deriving the requirement ↔ phase mapping mechanically. The
  mapping is a judgement about what a phase delivers, and a wrong
  `**Fulfils**:` line is worse than none: it asserts a traceability
  that does not hold.

## 4. Current Findings

### 4.1 The template mandates the linkage and does not show where it goes

`docs/plans/TEMPLATE.md` says "Every Phase's Integration Contract
block MUST link back to the requirement IDs it fulfils" — and then
shows a five-bullet block with no line for it. A writer following the
template could not comply. The sixth bullet is the fix.

### 4.2 Measured on 2026-11-29

Live plans (status `active`, `draft` or `partial`) carry **118**
Integration Contract blocks that have all five required fields:

| Bucket | Count | Meaning |
|---|---|---|
| linked | 43 | the block names at least one requirement ID |
| unlinked | 58 | the plan declares requirements; the block cites none of them |
| exempt | 11 | the plan declares no requirements at all |

The two buckets that matter are not the same finding. An *unlinked*
block is a real gap: the IDs are right there in the frontmatter and
the block does not cite them. An *exempt* block is a plan that has not
been decomposed into claims; it should say `n/a` with a rationale
rather than fall silent.

The original sweep reported "113 of 148" — a different scope (every
contract block repo-wide, not only five-field blocks in live plans).
The numbers above are the narrower, more useful measurement.

### 4.3 The gap is concentrated, and one plan accounted for a sixth of it

`2026-11-07-mcp-tool-disambiguation.md` had six unlinked blocks in
eight phases. The plan already used the convention in its last two
phases, so the fix was to extend it — the mapping was already written
out in the plan's own body and its §6 requirement table.

## 5. Requirements

`REQ-CONTRACT-001` — every Integration Contract block in a live plan
names the requirement IDs it delivers.

## 6. Implementation Phases

### Phase 1: Make the gap visible

**Goal:** the unlinked blocks are a standing report, not an invisible
gap.

**Status:** shipped 2026-11-29.

**Tasks:**

1. Add `scripts/audit_contract_requirements.py`. It scans the live
   plans for Integration Contract blocks carrying all five fields and
   reports the ones that name no requirement ID, split into the two
   buckets. The baseline key is `(document, phase, ordinal)` — the
   line number is deliberately excluded, so editing a plan does not
   invalidate its entries.
2. Write the baseline
   (`docs/audit-inventory/contract-requirements-baseline.json`, 69
   entries) so the gate form is green today and fails on a *new*
   gap. This is the same shape as
   `docs/audit-inventory/plan-citation-baseline.json`.
3. Add `docs/plans/TEMPLATE.md`'s sixth bullet, so a writer following
   the template can comply.

#### Integration Contract

- **Triggered from**: `python scripts/audit_contract_requirements.py
  --baseline docs/audit-inventory/contract-requirements-baseline.json`,
  the gate form; the bare form reports everything.
- **Returns to / updates**: a non-zero exit and a per-block report on
  stdout; the baseline file.
- **Demonstrable by**: `python scripts/audit_contract_requirements.py`
  reports 69 findings and exits 1; the `--baseline` form exits 0
  against the checked-in baseline.
- **Rollback signal**: a *new* unlinked block appears in the gate
  form's report — a phase was added without saying what it delivers.
- **Observability added**: the audit's own report is the observable; it
  names the document, the phase and the bucket for every finding.
- **Fulfils**: `REQ-CONTRACT-001`.

### Phase 2: Link the 58 unlinked blocks

**Goal:** every block in a plan that declares requirements names the
requirements it delivers.

**Tasks:** work plan by plan, starting with the largest concentrations:
`2026-11-07-mcp-profile-groups-and-shared-llm-egress.md` (6),
`2026-11-05-config-that-nobody-reads.md` (5),
`2026-11-05-external-skill-pattern-port.md` (5),
`2026-11-20-fleet-memory-retrieval-quality.md` (5),
`2026-11-22-worker-capability-phase4-closure.md` (5).

For each phase: read what the phase delivers, name the requirement IDs
that claim it, and add the `**Fulfils**:` bullet. Where a phase
delivers no requirement, say `n/a` and say why — that is a legitimate
answer and it is better than a silence.

### Phase 3: Retire the baseline

**Goal:** the gate has nothing to baseline.

**Tasks:**

1. Make the 11 exempt blocks say `n/a` with a rationale.
2. Delete `docs/audit-inventory/contract-requirements-baseline.json`
   and the `--baseline` flag's default, so the bare form becomes the
   gate.

## 7. Required Code Changes

- [ ] `docs/plans/<plan>.md` — one `**Fulfils**:` bullet per unlinked
  contract block, 58 blocks across 16 plans
- [ ] `docs/audit-inventory/contract-requirements-baseline.json` —
  shrink to empty, then delete (Phase 3)

## 8. Validation Matrix

| Command | Expected | Evidence |
|---|---|---|
| `python scripts/audit_contract_requirements.py` | 69 findings today; 0 when the work lands | stdout |
| `python scripts/audit_contract_requirements.py --baseline <file>` | exit 0 today; exit 1 on a new gap | exit code |
| `pytest tests/unit/test_audit_contract_requirements.py -q` | passes | test output |

## 9. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| A `**Fulfils**:` line names the wrong requirement | Medium | the mapping is a judgement; a wrong line asserts a traceability that does not hold, so each one is read against the phase's own text before it lands |
| The baseline becomes permanent and the gate stops biting | Medium | the baseline file's deletion is Phase 3's exit criterion, and its shrinking is visible in the diff |
| A plan that declares no requirements reads as exempt forever | Low | the exempt bucket is reported separately, and Phase 3 makes it say so in the block |

## 10. Decision Rule

This plan is done when the audit reports zero findings and the baseline
file is gone.

**If scope pressure forces a cut**, cut Phase 2's tail first: the
blocks in the plans with the fewest phases are the least load-bearing.
The audit and the baseline are the load-bearing half — without them the
remaining gaps go back to being invisible.
