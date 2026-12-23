---
status: complete
role: implementation
kind: plan
date: 2026-11-29
last_reviewed: 2026-12-23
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
    description: "A phase deliverable that fulfils no declared requirement is traceable to nothing, and a reader cannot tell which requirement a phase claims. The block names them in a `- **Fulfils**: REQ-...` bullet, and an audit fails a new gap."
    implementation_repo: mahavishnu
---

# Contract requirement linkage — every phase says what it delivers

## 1. Outcome

Every Integration Contract block in a live plan names the requirement
IDs it delivers, and the audit that says so is a gate rather than a
report.

**Success signal:** the baseline file
`docs/audit-inventory/contract-requirements-baseline.json` is gone,
**and** `python scripts/audit_contract_requirements.py` reports zero
findings *of any kind* — not merely zero linkage findings. The census
holds 128 findings across four kinds today; deleting the baseline while
any kind is still non-zero would leave a green gate over a red corpus.

## 2. Goals

1. Every phase's contract block carries the canonical linkage bullet —
   `- **Fulfils**: REQ-...` — naming the requirements it delivers.
2. A block in a plan that declares no requirements says so explicitly,
   with a rationale — `n/a` is a valid answer when it carries one.
3. A *new* block of any kind fails the build: an unlinked block, a
   linkage label that has drifted off the canonical form, a block
   missing one of the five fields, or a block in a plan with no
   requirements that has not said `n/a`.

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

Live plans (status `active`, `draft` or `partial`) carry **163**
Integration Contract blocks, all of which have all five required
fields:

| Bucket | Blocks | Plans | Meaning |
|---|---|---|---|
| contract blocks found | 163 | 29 | every Integration Contract block in a live plan |
| linked | 35 | 7 | a canonical `- **Fulfils**: REQ-...` line |
| label-drift | 20 | 5 | requirement IDs are present, but not on a canonical line |
| unlinked | 63 | 16 | the plan declares requirements; the block cites none of them |
| exempt | 45 | 4 | the plan declares no requirements at all |
| missing-field | 0 | 0 | no block is missing one of the five fields |
| **total findings** | **128** | **23** | |

`linked` counts only the canonical form — a `- **Fulfils**: REQ-...`
bullet. A block that names a requirement ID in prose, or under a
private label such as `**REQ:**`, is **label-drift**, not linked: the
IDs may well be right, but the linkage is not in the form a reader (or
the audit) looks for.

The findings fall into two **families** and four **kinds**. The
*linkage* family is `unlinked`, `exempt` and `label-drift` — the block
carries no canonical linkage line, for three different reasons. The
*structure* family is `missing-field` — the block is malformed, so a
linkage audit that inspected only well-formed blocks could not see it
at all. A block can carry both kinds, and then yields two findings.

The three linkage kinds are not the same finding. An *unlinked* block
is a real gap: the IDs are right there in the frontmatter and the
block does not cite them. A *label-drift* block cites them, but under
the wrong label — a mechanical rename, not a judgement call. An
*exempt* block is a plan that has not been decomposed into claims; it
should say `n/a` with a rationale rather than fall silent.

The 20 label-drift blocks break down as `**Fulfills:**` (one `l` too
many) ×8 in `2026-11-01-control-plane-consolidation.md`; `**REQ:**` ×8
in `2026-11-23-oneiric-adapter-naming-convention.md`; and a
requirement ID mentioned outside a linkage line ×4 across
`2026-10-12-mcp-common-test-backfill.md` (1),
`2026-11-22-cross-repo-requirement-stamping.md` (2) and
`2026-11-22-fleet-green-baseline-repair.md` (1).

The checked-in baseline holds **127** of the 128 findings. The one gap
is `2026-10-30-task-workflow-backlink.md` Phase 5 — a contract block
added after the baseline was written, carrying no linkage line yet —
so the gate reports it as its single new finding. Linking it takes
*unlinked* to 62 and the total to 127.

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

The block counts quoted in §6 and §8 are the 2026-11-29 scope
measurement; §11 records the 2026-12-23 live census and what is left.

## 6. Implementation Phases

### Phase 1: Make the gap visible

**Goal:** the unlinked blocks are a standing report, not an invisible
gap.

**Status:** shipped 2026-11-29.

**Tasks:**

1. Add `scripts/audit_contract_requirements.py`. It scans the live
   plans for Integration Contract blocks and reports four kinds of
   defect, in two families: the *linkage* family (`unlinked`,
   `exempt`, `label-drift`) and the *structure* family
   (`missing-field`). The baseline key is
   `(document, phase, ordinal, kind)` — the line number is
   deliberately excluded, so editing a plan does not invalidate its
   entries, and the kind is included so that repairing a block's
   structure does not silently retire its linkage debt.
2. Write the baseline
   (`docs/audit-inventory/contract-requirements-baseline.json`, 127
   entries) so the gate form is green for every recorded finding and
   fails on a *new* one. This is the same shape as
   `docs/audit-inventory/plan-citation-baseline.json`.
3. Add `docs/plans/TEMPLATE.md`'s sixth bullet, so a writer following
   the template can comply.

#### Integration Contract

- **Triggered from**: `python scripts/audit_contract_requirements.py --baseline docs/audit-inventory/contract-requirements-baseline.json`,
  the gate form; the bare form reports everything.
- **Returns to / updates**: a non-zero exit and a per-block report on
  stdout; the baseline file.
- **Demonstrable by**: `python scripts/audit_contract_requirements.py`
  reports the census — 128 findings on 2026-11-29 — and exits 1; the
  `--baseline` form exits 0 while every finding is recorded in the
  baseline, and exits 1 on a new one.
- **Rollback signal**: a *new* finding of any kind appears in the
  gate form's report — a phase was added without saying what it
  delivers, or in a form the audit cannot read.
- **Observability added**: the audit's own report is the observable; it
  names the document, the phase and the bucket for every finding.
- **Fulfils**: `REQ-CONTRACT-001`.

### Phase 2: Link the 63 unlinked blocks and repair the 20 label-drifted ones

**Goal:** every block in a plan that declares requirements names the
requirements it delivers, on the canonical line.

**Status (2026-12-23):** the bulk of this phase landed — 31 unlinked
blocks across nine plans and all 19 label-drifted blocks resolved; see
§11. The scope counts below are historical (2026-11-29); the live census
on 2026-12-23 before the pass was 35 unlinked, 19 label-drift, 23 exempt
and 0 missing-field.

**Scope decision — Phase 2 covers `label-drift` as well as
`unlinked`.** The two are the same defect in different clothes: a
block that has no linkage line, and a block whose linkage line is
spelled wrong. Excluding drift would leave the audit reporting 20
findings of a kind this plan has decided not to fix, and the plan's
own exit criterion — zero findings of any kind — would be unreachable
by construction.

The drift cases are cheap. Sixteen of the twenty are a rename of one
label: `**Fulfills:**` (one `l` too many) ×8 in
`2026-11-01-control-plane-consolidation.md`, and `**REQ:**` ×8 in
`2026-11-23-oneiric-adapter-naming-convention.md`. The other four
name a requirement ID in prose rather than on a linkage line; those
need the same read-the-phase judgement as an unlinked block, and they
are already inside this phase's scope.

**Phase 2 is therefore 83 blocks across 19 plans** — 63 unlinked
across 16 plans, plus 20 label-drifted across 5, with
`2026-11-01-control-plane-consolidation.md`,
`2026-11-23-oneiric-adapter-naming-convention.md` and
`2026-10-12-mcp-common-test-backfill.md` joining the 16.

*These counts are as of 2026-11-29, the day the phase was scoped. A
later measurement on the same day reported 109 findings, and the live
census on 2026-12-23 was 77 before this pass, so the numbers here
describe the work this phase was planned against, not the work that is
left. A plan whose scope was measured on one day has to say which day;
see §11 for the 2026-12-23 result and what remains.*

**Tasks:** work plan by plan, starting with the largest concentrations:
`2026-11-07-mcp-profile-groups-and-shared-llm-egress.md` (6),
`2026-10-30-task-workflow-backlink.md` (5),
`2026-11-05-config-that-nobody-reads.md` (5),
`2026-11-05-external-skill-pattern-port.md` (5),
`2026-11-20-fleet-memory-retrieval-quality.md` (5),
`2026-11-22-worker-capability-phase4-closure.md` (5).

For each phase: read what the phase delivers, name the requirement IDs
that claim it, and add the `- **Fulfils**: REQ-...` bullet. Where the
block already names the IDs under another label, rename the label
rather than adding a second line. Where a phase delivers no
requirement, say `n/a` and say why — that is a legitimate answer and
it is better than a silence.

### Phase 3: Retire the baseline

**Goal:** the gate has nothing to baseline.

**Status (2026-12-23):** complete. The exemption half landed for the
two plans still exempt — `2026-08-31-zsh-modernization.md` (14 blocks)
and `2026-10-12-ruff-cleanup-post-regrowth.md` (9 blocks); the other two
plans named below were already compliant. The four reserved unlinked
blocks (§11) were closed out later on 2026-12-23, and the baseline file
has been deleted (§11 close-out note). The counts below are the
2026-11-29 scope; by 2026-12-23, 23 blocks across two plans remained.

**Scope decision — Phase 3 covers all 45 exempt blocks.** The plan's
goal #2 already says what an exempt block should do: say `n/a` with a
rationale. Leaving them out would mean the exempt bucket never
resolves, and the exit criterion — zero findings of any kind — would
again be unreachable by construction.

The 45 blocks sit in four plans, none of which declares a requirement:
`2026-11-28-pydantic-ai-adoption-surface-completion.md` (20),
`2026-08-31-zsh-modernization.md` (14),
`2026-10-12-ruff-cleanup-post-regrowth.md` (9) and
`2026-11-22-pytest-otel-integration.md` (2).

`n/a` is a *recorded decision not to decompose*, not a claim that the
phase delivers nothing — the rationale is what says which. Declaring
requirements for these four plans is a different piece of work, and
§3 keeps it out of scope; the rationale line is where that judgement
belongs for now.

**Tasks:**

1. Make the 45 exempt blocks say `n/a` with a rationale.
2. Delete `docs/audit-inventory/contract-requirements-baseline.json`
   and the `--baseline` flag's default, so the bare form becomes the
   gate. Done 2026-12-23: the baseline file is deleted. There was no
   default baseline path in the script to remove — the earlier "flag's
   default" wording was imprecise; the generic `--baseline` /
   `--write-baseline` options remain (with no default path) for callers
   that want a baseline of their own, so the bare form is the gate.

## 7. Required Code Changes

- [x] `docs/plans/<plan>.md` — one canonical `- **Fulfils**: REQ-...`
  bullet per unlinked contract block, and a rename to that form per
  label-drifted one: 83 blocks across 19 plans (Phase 2, as of
  2026-11-29)
- [x] `docs/plans/<plan>.md` — one `- **Fulfils**: n/a` bullet with a
  rationale per exempt contract block: 45 blocks across 4 plans
  (Phase 3)
- [x] `docs/audit-inventory/contract-requirements-baseline.json` —
  delete the file (Phase 3); the generic `--baseline` /
  `--write-baseline` options remain with no default path

## 8. Validation Matrix

| Command | Expected | Evidence |
|---|---|---|
| `python scripts/audit_contract_requirements.py` | 0 findings and exit 0 on 2026-12-23 after the baseline deletion (0 unlinked, 0 exempt, 0 label-drift, 0 missing-field), down from 128 on 2026-11-29; the bare form is the gate | stdout |
| `python scripts/audit_contract_requirements.py --baseline <file>` | optional generic baseline option (no default path; not the repo gate): exit 0 while every finding is recorded; exit 1 on a new gap | exit code |
| `pytest tests/unit/test_audit_contract_requirements.py -q` | passes | test output |

## 9. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| A `**Fulfils**:` line names the wrong requirement | Medium | the mapping is a judgement; a wrong line asserts a traceability that does not hold, so each one is read against the phase's own text before it lands |
| A label rename loses the requirement ID it carried | Low | the rename keeps the IDs and changes only the label; the audit re-reads the block and re-classifies it, so a lost ID surfaces as a new `unlinked` finding |
| The baseline becomes permanent and the gate stops biting | Medium | the baseline file's deletion is Phase 3's exit criterion, and its shrinking is visible in the diff |
| A plan that declares no requirements reads as exempt forever | Low | the exempt bucket is reported separately, and Phase 3 makes it say so in the block |

## 10. Decision Rule

This plan is done when the audit reports zero findings **of any kind** —
`unlinked`, `exempt`, `label-drift` and `missing-field` alike — and the
baseline file is gone.

**If scope pressure forces a cut**, cut Phase 2's tail first: the
blocks in the plans with the fewest phases are the least load-bearing.
The audit and the baseline are the load-bearing half — without them the
remaining gaps go back to being invisible.

## 11. Progress Notes

### 2026-12-23 — Phase 2 and the exemption half of Phase 3 landed (77 → 4 findings)

**Live census before** (`python scripts/audit_contract_requirements.py`,
2026-12-23): 77 findings — unlinked 35 across 10 plans, label-drift 19
across 4 plans, exempt 23 across 2 plans, missing-field 0. The counts in
§4.2, §6 and §8 are the historical 2026-11-29 scope measurement.

**Done this pass:**

- **label-drift 19 → 0.** Renamed `**Fulfills:**` ×8 in
  `2026-11-01-control-plane-consolidation.md` and `**REQ:**` ×8 in
  `2026-11-23-oneiric-adapter-naming-convention.md` to canonical
  `- **Fulfils**:` bullets, keeping their IDs. The two prose mentions in
  `2026-11-22-cross-repo-requirement-stamping.md` became a canonical
  bullet (Phase 2) and an `n/a` rationale (Phase 1, whose requirement is
  deliberately withheld from the frontmatter); the prose mention in
  `2026-11-22-fleet-green-baseline-repair.md` (Phase 2) became a
  canonical bullet.
- **unlinked 35 → 4 (the reserved blocks).** Resolved 31 blocks across
  nine plans: 19 name declared requirement IDs; 12 say `n/a` with a
  rationale because the phase delivers no declared requirement (or its
  requirement is deliberately kept out of the frontmatter until its
  phase lands — heal-loop Phases 2-3 and worker-capability Phases
  2/4/5).
- **exempt 23 → 0.** Added a `- **Fulfils**: n/a — <rationale>` bullet
  to each contract block in the two plans that still declared no
  requirements: `2026-08-31-zsh-modernization.md` (14) and
  `2026-10-12-ruff-cleanup-post-regrowth.md` (9).

**After** (`python scripts/audit_contract_requirements.py`): 4 findings
at that point — 4 unlinked, 0 exempt, 0 label-drift, 0 missing-field,
all in `2026-11-21-merge-review-convergence.md` (Phases 1-4). Phases 2
and 3 were linked when Phase B4 landed (`9be988931`), leaving two
reserved blocks; the same-day close-out below resolved those.
`--baseline docs/audit-inventory/contract-requirements-baseline.json`
exited 0 with 4 baselined and 0 new.

### 2026-12-23 — reserved blocks closed out (2 → 0 findings)

**Done this pass:** the two remaining reserved blocks in
`2026-11-21-merge-review-convergence.md` are linked. Phase 1 cites
`REQ-MERGEREV-001` and `REQ-MERGEREV-006` — `REQ-MERGEREV-001` is now
declared in the plan's frontmatter with its `# req:` marker on
`_is_retryable` in `mahavishnu/core/merge_to_main.py`. Phase 4 says
`n/a`: it is blocked on no supported steering channel for the one-shot
worker, so its reserved requirement is deliberately kept out of the
frontmatter until its marker lands.

**After** (`python scripts/audit_contract_requirements.py`): 0 findings
— 0 unlinked, 0 exempt, 0 label-drift, 0 missing-field — and exit 0.
`--baseline docs/audit-inventory/contract-requirements-baseline.json`
exits 0 with 0 new.

**Remaining:** shrink and delete
`docs/audit-inventory/contract-requirements-baseline.json` (Phase 3 task
2). The baseline file remains for that separate retirement — it still
carries its now-stale entries, and deleting it is deliberately left out
of this close-out. Status stays `active`; the plan is not done.

### 2026-12-23 — baseline retired; plan complete

**Done this pass:** deleted
`docs/audit-inventory/contract-requirements-baseline.json` (the file
carried 125 stale entries; there was no default baseline path in the
script to remove). The generic `--baseline` / `--write-baseline`
options and their tests remain; the script's usage examples now use a
`<file>` placeholder. Generated plan and execution indexes were
regenerated from the plan's status and metadata change.

**Evidence:** `python scripts/audit_contract_requirements.py` reports 0
findings of any kind and exits 0; the baseline file no longer exists;
`pytest tests/unit/test_audit_contract_requirements.py -q` passes.
**Status:** `complete` (delivered).
