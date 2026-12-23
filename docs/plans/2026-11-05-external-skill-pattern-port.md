---
status: partial
role: implementation
kind: plan
date: 2026-11-05
last_reviewed: 2026-12-21
superseded_by:
blocks_on: []
topic: convergence-control-plane
title: "Port — External Agent-Skill Patterns into Repo-Native Gates"
requirements:
  - id: REQ-DRIFT-001
    title: "Doc-drift script reports unresolved file references in design docs"
  - id: REQ-DRIFT-002
    title: "Doc-drift script reports unresolved symbol references in design docs"
  - id: REQ-DRIFT-003
    title: "Doc-drift severity is derived from document lifecycle status"
  - id: REQ-DRIFT-004
    title: "Doc-drift script emits JSON and markdown output"
  - id: REQ-DRIFT-005
    title: "Doc-drift gate is exercised by the CI gate integration test"
  - id: REQ-DRIFT-006
    title: "Docs needing semantic review are listed as an explicit worklist"
  - id: REQ-FIND-001
    title: "Security finding dismissal requires recorded evidence"
  - id: REQ-FIND-002
    title: "Security finding output reports true-positive and false-positive counts"
  - id: REQ-FIND-003
    title: "Security finding gate is referenced by a project agent and a workflow"
---

# Port — External Agent-Skill Patterns into Repo-Native Gates

**Date:** 2026-11-05
**Last reviewed:** 2026-11-05
**Owner:** maintainer
**Scope:** `.claude/agents/`, `.claude/skills/`, `scripts/`, `docs/`, `tests/`
**Purpose:** Absorb the durable patterns from four external agent-skill
collections into this repo's own gates — as code and policy we control —
rather than installing packs we did not write.

______________________________________________________________________

## 1. Outcome

Two repo-native gates exist, are exercised by CI, and are referenced by the
agents and workflows that need them:

1. **Doc-drift gate** — a deterministic script that compares design
   documents (`docs/specs/`, `docs/plans/`) against the implementation and
   reports references that no longer resolve, with severity derived from the
   document's lifecycle status.
2. **Security finding gate** — a skill that forces every security finding
   through a documented verification path and forbids pattern-similarity
   dismissal.

Success signal: `python scripts/audit_doc_drift.py --json` exits non-zero on
a seeded drift fixture and exits 0 on the live tree; the gate appears in
`tests/integration/test_ci_gates.py`; the finding gate is referenced by at
least one project agent and one workflow.

The deterministic gates are eligible for the ecosystem acceptance packet
once their live-tree and seeded-drift evidence is attached. The broader
review heuristics in Phases 3–5 remain a separately deferred follow-up; they
are not prerequisites for the control-plane or CLI-demo acceptance tracks.

## 2. Goals

1. Detect **documented-but-not-implemented** drift mechanically, closing the
   gap named by the `docs-audit-documented-not-wired` failure mode.
2. Make **false-positive dismissal** in security review require recorded
   evidence, closing the gap named by
   `resolve-symbol-binding-not-shape` and
   `feedback-mcp-test-must-assert-aggregator-verdict`.
3. Keep every absorbed pattern **attributable** to its upstream source in a
   single decision record.
4. Preserve the repo's own conventions: `docs/plans/TEMPLATE.md` integration
   contracts, `scripts/audit_requirements.py` traceability, and
   `scripts/audit_orphans.py` orphan detection.

## 3. Non-Goals

1. **No wholesale plugin installs.** The four upstream collections were
   assessed in a prior review; 21 of 25 Addy Osmani skills, ~80 of ~95 Trail
   of Bits skills, 8 of 8 Matt Pocock `in-progress` skills, and Hallmark
   itself were judged redundant with existing coverage.
2. **No upstream text copying from CC-BY-SA-4.0 sources.** Trail of Bits is
   share-alike; where their method is absorbed, this repo writes its own
   wording and cites the source in `docs/decisions/`.
3. **No change to `superpowers` behaviour.** `using-superpowers` remains the
   single global skill-selection authority; no second meta-skill is added.
4. **No LLM-based semantic drift judgement in Phase 1.** The script reports
   what it can prove and lists the rest as a review worklist.
5. **No new CI provider.** The repo has no `.github/workflows`; gates run
   through the existing pytest integration surface, not a new pipeline.

## 4. Current Findings

- `scripts/audit_orphans.py` detects *code* with no callers
  (`scripts/audit_orphans.py:1-12`). Nothing detects *documents* whose
  claims have no implementation.
- `scripts/audit_requirements.py` validates `REQ-NNN` traceability between
  plan frontmatter and code markers (`# req:`, `# Implements:`,
  `@pytest.mark.req([...])`).
- `tests/integration/test_ci_gates.py:1-95` is the established entry point
  for audit gates: each gate is invoked as a `subprocess` against the live
  tree and asserted to produce a known exit-code envelope.
- `.claude/agents/security-auditor.md` exists only under
  `~/.claude/.archive/agents-removed/mahavishnu-project-archive-20261106/`
  (there is no `.archive/` directory under `.claude/agents/` in this repo)
  and its body is a stub pointing at a
  `../../AGENTS.md#security--compliance#auditing` anchor that does not
  exist in the current 97-line `AGENTS.md` (its only matching heading is
  `## Security & Configuration Tips` at line 66).
- The live project security agents are `.claude/agents/api-security-specialist.md`
  and the user-level `authentication-specialist`. Neither requires evidence
  before a finding is dismissed.
- `docs/specs/` holds 16 design documents; `docs/plans/` holds the plan
  store. Both use the `document-frontmatter-v1` schema with a `status` key
  in `{draft, active, partial, shipped, complete}`.

### Upstream sources absorbed from

| Source | Repo | License | Absorbed for |
|---|---|---|---|
| Google | `google/elephant-goldfish-model` | Apache-2.0 | drift categories; fresh-reader bar |
| Trail of Bits | `trailofbits/skills` | CC-BY-SA-4.0 | finding-verification method (rewritten locally) |
| Matt Pocock | `mattpocock/skills` | MIT | two-axis review (Phase 3) |
| Addy Osmani | `addyosmani/agent-skills` | MIT | constraints/change-size/deprecation (Phase 5) |
| Nutlope | `nutlope/hallmark` | MIT | fabricated-metric rule (Phase 4) |

## 4.5 Requirements

The requirement IDs this plan introduces are declared in the **frontmatter**
`requirements:` block, not in the body — `scripts/audit_requirements.py` reads
declarations from frontmatter only.

Traceability is enforced: a declared ID must appear in code via
`# req: REQ-NNN` (inline comment), `# Implements: REQ-NNN` (docstring), or
`@pytest.mark.req(["REQ-NNN"])` (test marker), or the audit reports it as an
orphan. Every Phase's Integration Contract block links back to the
requirement IDs it fulfils.

| Requirement | Phase | Satisfied by |
|---|---|---|
| REQ-DRIFT-001 | 1 | `scripts/audit_doc_drift.py` path resolution |
| REQ-DRIFT-002 | 1 | `scripts/audit_doc_drift.py` symbol resolution |
| REQ-DRIFT-003 | 1 | `scripts/audit_doc_drift.py` status ladder |
| REQ-DRIFT-004 | 1 | `scripts/audit_doc_drift.py` JSON/markdown output |
| REQ-DRIFT-005 | 1 | `tests/integration/test_ci_gates.py` |
| REQ-DRIFT-006 | 1 | `scripts/audit_doc_drift.py` semantic worklist |
| REQ-FIND-001 | 2 | `.claude/skills/security-finding-gate/SKILL.md` |
| REQ-FIND-002 | 2 | `.claude/skills/security-finding-gate/SKILL.md` |
| REQ-FIND-003 | 2 | agent + workflow references |

## 5. Implementation Phases

### Phase 1: Deterministic doc-drift detector

**Goal:** a script that resolves the code references inside design documents
and reports the ones that no longer exist.

**Tasks:**

1. `scripts/audit_doc_drift.py` — extract backticked references from
   markdown (excluding fenced code blocks), classify them as path,
   path+symbol, or dotted-module, and resolve each against the tree.
2. Severity mapping from the document's frontmatter `status`:
   `draft` → expected (not drift); `active` / `partial` → warn;
   `shipped` / `complete` → error.
3. `--json` and `--out` output modes; non-zero exit on error-severity drift.
4. Normative-claim extraction (`must` / `shall` / `will` / `should`) whose
   symbols resolve, emitted as the semantic-review worklist.
5. Unit tests over a temp fixture tree.

**Exit criteria:** script passes its unit tests; live tree exits 0.

#### Integration Contract — `scripts/audit_doc_drift.py`

- **Triggered from**: `tests/integration/test_ci_gates.py::TestCIGates::test_audit_doc_drift_gate` (subprocess, live tree), and manually via `python scripts/audit_doc_drift.py --json`.
- **Returns to / updates**: writes `reports/doc_drift.md` when `--out` is passed; otherwise stdout only. No persistent state.
- **Demonstrable by**: `python scripts/audit_doc_drift.py --json` exits 0 on the live tree and exits 1 with `missing_path` entries on the seeded fixture in `tests/unit/test_audit_doc_drift.py`.
- **Rollback signal**: non-zero exit from `test_audit_doc_drift_gate` in the pytest run.
- **Observability added**: structured JSON report with `documents_scanned`, `references_checked`, `errors`, `warnings`, `semantic_review` counters — emitted on every run.
- **Fulfils**: `REQ-DRIFT-001`, `REQ-DRIFT-002`, `REQ-DRIFT-003`, `REQ-DRIFT-004`, `REQ-DRIFT-005`, `REQ-DRIFT-006`.

### Phase 2: Security finding gate

**Goal:** a project skill that makes false-positive dismissal in security
review an evidence-bearing act.

**Tasks:**

1. `.claude/skills/security-finding-gate/SKILL.md` — claim articulation,
   verification-path selection, mandatory evidence set, TP/FP count output.
2. Reference the skill from `.claude/agents/api-security-specialist.md`.
3. Reference the skill from the review workflow that owns security passes.
4. Unit test asserting the skill exists, is well-formed, and is referenced.

**Exit criteria:** skill is discoverable in the skill catalog, the
references resolve, and the test passes.

#### Integration Contract — `.claude/skills/security-finding-gate/SKILL.md`

- **Triggered from**: `.claude/agents/api-security-specialist.md` (§ How I work) and the review workflow's security phase; independently loadable by any agent whose task matches the skill description.
- **Returns to / updates**: the reviewer's written finding list — no persistent state.
- **Demonstrable by**: `pytest tests/unit/test_security_finding_gate.py` asserts the skill file, its frontmatter, and both inbound references exist.
- **Rollback signal**: the security-phase reviewer omitting TP/FP counts — detected by the same test asserting the skill body contains the count requirement.
- **Observability added**: none (read-only review guidance); the count requirement makes the reviewer's output self-reporting.
- **Fulfils**: `REQ-FIND-001`, `REQ-FIND-002`, `REQ-FIND-003`.

### Phase 3: Two-axis code review

**Goal:** review a diff against repository standards *and* against the
originating specification, as two parallel fresh-context reviewers, reported
side by side without merging or re-ranking.

**Tasks:** add the two-axis method to the code-review surface; pin a
comparison point via `git diff <fixed>...HEAD`; skip the Spec axis when no
spec exists.

**Exit criteria:** a review produces separate `## Standards` and `## Spec`
sections.

#### Integration Contract

- **Triggered from:** the code-review skill/agent invoked on a diff.
- **Returns to / updates:** the reviewer's report.
- **Demonstrable by:** a test asserting the review surface names both axes.
- **Rollback signal:** reviewer output missing an axis.
- **Observability added:** none.
- **Fulfils**: n/a — the plan declares only the doc-drift and security-finding-gate requirements, both delivered by Phases 1-2; this phase's two-axis review pattern maps to no declared requirement, and the phase is unimplemented in this repo.

### Phase 4: Fresh-reader bar and design rules

**Goal:** make design documents independently buildable, and stop
fabricated content in generated UI.

**Tasks:** add the fresh-reader acceptance bar to the plan and spec
templates; add the fabricated-metric rule and a pre-emit critique gate to
`frontend-design`.

**Exit criteria:** the templates contain the bar; the design skill contains
the rule.

#### Integration Contract

- **Triggered from:** `docs/plans/TEMPLATE.md` and `docs/specs/` template use; `frontend-design` skill load.
- **Returns to / updates:** the templates and the skill body.
- **Demonstrable by:** a test asserting both strings are present.
- **Rollback signal:** template regression test failure.
- **Observability added:** none.
- **Fulfils**: n/a — the plan declares only the doc-drift and security-finding-gate requirements, both delivered by Phases 1-2; this phase's fresh-reader bar and design rules map to no declared requirement, and the phase is unimplemented in this repo.

### Phase 5: Remaining absorbed patterns

**Goal:** fold the remaining absorbed heuristics into existing surfaces —
`CONSTRAINTS.md` artefact and cheap-first check ordering, ~100-line change
size, the complexity-ceiling heuristic, mandatory-vs-advisory deprecation
tiers, variant analysis, and fail-open-vs-fail-secure defaults.

**Tasks:** extend `quality-strategist`, `crackerjack-compliant-code`, the
code-review surface, `docs/decisions/`, `security-auditor` /
`api-security-specialist`, and `authentication-specialist`.

**Exit criteria:** each pattern present in its target surface with a
one-line test.

#### Integration Contract

- **Triggered from:** the respective agent/skill loads.
- **Returns to / updates:** those agent and skill bodies.
- **Demonstrable by:** one test per pattern asserting its presence.
- **Rollback signal:** test failure.
- **Observability added:** none.
- **Fulfils**: n/a — the plan declares only the doc-drift and security-finding-gate requirements, both delivered by Phases 1-2; this phase's absorbed heuristics map to no declared requirement, and the phase is unimplemented in this repo.

## 6. Required Code Changes

- [x] `scripts/audit_doc_drift.py` (new)
- [x] `tests/unit/test_audit_doc_drift.py` (new)
- [x] `tests/integration/test_ci_gates.py` (extend)
- [x] `.claude/skills/security-finding-gate/SKILL.md` (new)
- [x] `.claude/agents/api-security-specialist.md` (edit)
- [x] `tests/unit/test_security_finding_gate.py` (new)
- [x] `docs/decisions/2026-11-05-external-skill-pattern-port.md` (new)
- [x] `docs/feature-tracking/2026-11-05-external-skill-pattern-port.md` (new)
- [x] `docs/plans/PLAN_INDEX.md` (regenerated)

**Verified 2026-11-22.** All nine deliverables exist. All nine requirement IDs
(`REQ-DRIFT-001`..`006`, `REQ-FIND-001`..`003`) are stamped in code. The
doc-drift gate is exercised by `tests/integration/test_ci_gates.py::test_audit_doc_drift_gate`,
which runs the script against the checked-in baseline
(`docs/audit-inventory/doc-drift-baseline.json`) and asserts exit 0, so
pre-existing drift does not fail the build while new drift does. The two
new unit suites pass (`tests/unit/test_audit_doc_drift.py` and
`tests/unit/test_security_finding_gate.py`, 34 tests); the integration gate
suite passes as a whole (5 tests).

This plan's checklist was stale throughout: it read 0 of 9 checked while every
deliverable had shipped. The checklist now reflects the tree.

**Phase state, verified 2026-11-22.** Phases 1 and 2 are implemented, wired
and earning their keep. **Phases 3, 4 and 5 are not implemented**, and Phases
4 and 5 are partly un-doable in this repo as written:

- Phase 3 (two-axis code review) — no `## Standards` / `## Spec` review
  surface exists under `.claude/skills/`, `.claude/agents/` or
  `.claude/commands/`.
- Phase 4 (fresh-reader bar) — no fresh-reader bar exists in
  `docs/plans/TEMPLATE.md` or `docs/specs/`, and its named target
  `frontend-design` lives only in a marketplace plugin, not in this repo.
- Phase 5 (remaining absorbed patterns) — no `CONSTRAINTS.md` exists;
  `quality-strategist` is not a repo-local agent and `security-auditor` is
  archived under `~/.claude/.archive/agents-removed/`, not under
  `.claude/agents/`.

That tension matters because the plan's own stated purpose is to absorb
patterns "as code and policy **we control** — rather than installing packs we
did not write" (§ Purpose). Phases 4 and 5 target exactly the surfaces the
plan says it does not want. Re-scope them to repo-owned surfaces before
attempting them; the status stays `partial` until then.

**Two corrections to this plan's own text.** §7's validation row
"`python scripts/audit_doc_drift.py --json` → exit 0, zero error-severity
drift" is stale: without `--baseline` the live tree exits 1 with 93 errors.
The baselined form is the one that exits 0. And §4's "`.claude/agents/ .security-auditor.md` exists only under `.claude/agents/.archive/`" is wrong —
there is no `.archive/` directory under `.claude/agents/` in this repo.

**One portability caveat, observed not claimed.**
`tests/integration/test_ci_gates.py::test_audit_doc_drift_gate` fails when
run from a git worktree (36 errors, because `audit_doc_drift.py` resolves
paths relative to `Path.cwd()`) and passes in the main checkout. The gate is
checkout-dependent.

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `python scripts/audit_doc_drift.py --json` | exit 1 with error-severity drift on the live tree (the baselined form, `--baseline docs/audit-inventory/doc-drift-baseline.json --json`, is the one that exits 0) | stdout JSON |
| `pytest tests/unit/test_audit_doc_drift.py` | pass | pytest output |
| `pytest tests/integration/test_ci_gates.py` | pass | pytest output |
| `pytest tests/unit/test_security_finding_gate.py` | pass | pytest output |
| `python scripts/audit_requirements.py --json` | new REQ ids resolve, no orphans/phantoms | stdout JSON |
| `python scripts/audit_orphans.py` | no new orphans | stdout |
| `python scripts/audit_doc_frontmatter.py` | new docs valid | stdout |
| `crackerjack run -v -f` | merge gate green | crackerjack output |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Drift script false-positives on legitimate forward references | high | lifecycle-aware severity; `draft` docs treated as expected; fenced code excluded; placeholders skipped |
| Drift script flags prose words that look like paths | medium | strict candidate regex; require a known code extension or a `/` separator |
| New skill competes with `superpowers` for selection | low | no meta-skill added; the gate skill is scoped to security findings only |
| Absorbing share-alike text into an MIT repo | medium | ToB method is rewritten locally, not copied; decision record cites the source |
| Scope creep beyond the two gates | medium | Phases 3-5 explicitly deferred; only Phase 1-2 land in this pass |

## 9. Decision Rule

This plan reaches `complete` when every phase satisfies its Integration
Contract end-to-end, `scripts/audit_requirements.py` reports no orphan or
phantom requirement ids, `scripts/audit_orphans.py` reports no new orphans,
and `docs/decisions/2026-11-05-external-skill-pattern-port.md` records the
provenance of every absorbed pattern.

**Current state: `partial`.** Phases 1 and 2 are implemented, wired and
independently adoptable — the drift gate passes against the live tree and
the finding gate is reachable from an agent and a workflow. Phases 3 to 5
are documented but not implemented; they are separate improvements rather
than prerequisites, so each may be cut without invalidating what has
already shipped.

Phases 1 and 2 additionally satisfy these conditions, which is why they
were adoptable before the rest of the plan was done:

- `scripts/audit_requirements.py --json` → 0 orphans, 0 phantoms.
- `scripts/audit_orphans.py` → no new orphans.
- `scripts/audit_doc_drift.py --baseline docs/audit-inventory/doc-drift-baseline.json --json`
  → exit 0.
- `tests/unit/test_audit_doc_drift.py`, `tests/unit/test_security_finding_gate.py`,
  `tests/integration/test_ci_gates.py` → pass.

## References

- `docs/decisions/wire-up-contract.md` — the policy this plan implements.
- `docs/plans/TEMPLATE.md` — plan template with the required Integration
  Contract block.
- `docs/feature-tracking/TEMPLATE.md` — `{built, wired, adopted}` tracker.
- `docs/schemas/document-frontmatter-v1.md` — frontmatter contract.
- `scripts/audit_orphans.py`, `scripts/audit_requirements.py` — sibling gates.
- `tests/integration/test_ci_gates.py` — the gate entry point.
- Upstream: `google/elephant-goldfish-model` (Apache-2.0),
  `trailofbits/skills` (CC-BY-SA-4.0), `mattpocock/skills` (MIT),
  `addyosmani/agent-skills` (MIT), `nutlope/hallmark` (MIT).
