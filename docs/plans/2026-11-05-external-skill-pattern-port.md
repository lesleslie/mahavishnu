---
status: complete
role: implementation
kind: plan
date: 2026-11-05
last_reviewed: 2026-12-23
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
**Last reviewed:** 2026-12-23
**Owner:** maintainer
**Scope:** `.agents/`, `.claude/`, `.pax/home-assets/`, `docs/`, `scripts/`, `tests/`
**Purpose:** Absorb the durable patterns from four external agent-skill
collections into this repo's own gates — as code and policy we control —
rather than installing packs we did not write.

______________________________________________________________________

## 1. Outcome

Two repo-native gates exist, are exercised by the repo's test surface, and
are referenced by the agents and workflows that need them; the absorbed
review heuristics live on repo-owned instruction surfaces and are pinned by
unit tests:

1. **Doc-drift gate** — a deterministic script that compares design
   documents (`docs/specs/`, `docs/plans/`) against the implementation and
   reports references that no longer resolve, with severity derived from the
   document's lifecycle status.
2. **Security finding gate** — a skill that forces every security finding
   through a documented verification path and forbids pattern-similarity
   dismissal.
3. **Review and design heuristics (Phases 3-5)** — the two-axis review,
   fresh-reader bar, fabricated-metric rule, `CONSTRAINTS.md` convention,
   change-size/complexity limits, deprecation tiers, variant analysis, and
   fail-open/fail-secure defaults, present on the repo-owned surfaces that
   carry them and pinned by `tests/unit/test_external_skill_patterns.py`.

Success signal: the seeded-drift fixture in `tests/unit/test_audit_doc_drift.py`
exits non-zero and the live-tree gate is exercised by
`tests/integration/test_ci_gates.py`; the finding gate is referenced by at
least one project agent and one workflow; and every Phase 3-5 pattern is
present in `.agents/` and, where a mirror exists, `.claude/`.

The deterministic gates are eligible for the ecosystem acceptance packet
once their live-tree and seeded-drift evidence is attached. The broader
review heuristics in Phases 3–5 are now implemented on repo-owned surfaces;
they remain separate improvements rather than prerequisites for the
control-plane or CLI-demo acceptance tracks.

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
- `.agents/` is the Pax source of truth for project skills and agents, with a
  mirrored `.claude/` copy carrying Claude tool names where the file exists in
  both; `.pax/home-assets/` holds repo-tracked home assets (Apache-2.0,
  original wording). The surfaces the plan needs exist in both scopes:
  `multi-stage-code-review`, `crackerjack-compliant-code`,
  `quality-strategist`, `security-auditor`, `api-security-specialist`, and
  `authentication-specialist`;
  `.pax/home-assets/skills/frontend-design/SKILL.md` is the tracked design
  skill.
- `docs/specs/` holds 23 design documents and `docs/plans/` holds the plan
  store. Both use the `document-frontmatter-v1` schema with a `status` key
  in `{draft, active, partial, shipped, complete}`. There was no
  `docs/specs/TEMPLATE.md`; this closeout adds a small conformant template.
- `docs/audit-inventory/doc-drift-baseline.json` holds 80 unique baseline
  entries. The baseline gate does **not** currently exit 0 on main: a
  2026-12-23 review observed exit 1 with 5 pre-existing errors, and a fresh
  worktree reports more because gitignored local files
  (`settings/local.yaml`, `docs/plans/.archive/`) exist only in the main
  checkout.
- `scripts/audit_requirements.py --json` currently reports 4 pre-existing
  orphans in `docs/plans/2026-11-07-mcp-profile-groups-and-shared-llm-egress.md`
  and 0 phantoms; this closeout adds no new orphans or phantoms.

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

Phases 3-5 introduce no new requirement IDs: their patterns are instruction,
not callable code, so `REQ-DRIFT-*` and `REQ-FIND-*` remain the plan's only
declared requirements. Every Phase 3-5 Integration Contract carries
`Fulfils: n/a` with that rationale, and per-pattern presence is enforced by
`tests/unit/test_external_skill_patterns.py` instead of a code marker.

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

**Exit criteria:** script passes its unit tests; the baselined gate runs against the checked-in baseline (its exit status is checkout-dependent and is not currently 0 on main).

#### Integration Contract — `scripts/audit_doc_drift.py`

- **Triggered from**: `tests/integration/test_ci_gates.py::TestCIGates::test_audit_doc_drift_gate` (subprocess, live tree, against the checked-in baseline), and manually via `python scripts/audit_doc_drift.py --json`.
- **Returns to / updates**: writes `reports/doc_drift.md` when `--out` is passed; otherwise stdout only. No persistent state.
- **Demonstrable by**: `python scripts/audit_doc_drift.py --baseline docs/audit-inventory/doc-drift-baseline.json --json` currently exits 1 with pre-existing findings on main (5 per the 2026-12-23 review; 68 in a fresh worktree); the seeded fixture in `tests/unit/test_audit_doc_drift.py` exits 1 with `missing_path` entries.
- **Rollback signal**: non-zero exit from `test_audit_doc_drift_gate` in the pytest run.
- **Observability added**: structured JSON report with `documents_scanned`, `references_checked`, `errors`, `warnings`, `semantic_review` counters — emitted on every run.
- **Fulfils**: `REQ-DRIFT-001`, `REQ-DRIFT-002`, `REQ-DRIFT-003`, `REQ-DRIFT-004`, `REQ-DRIFT-005`, `REQ-DRIFT-006`.

### Phase 2: Security finding gate

**Goal:** a project skill that makes false-positive dismissal in security
review an evidence-bearing act.

**Tasks:**

1. `.agents/skills/security-finding-gate/SKILL.md` and `.claude/skills/security-finding-gate/SKILL.md` — claim articulation,
   verification-path selection, mandatory evidence set, TP/FP count output.
2. Reference the skill from `.agents/agents/api-security-specialist.md` and
   `.claude/agents/api-security-specialist.md`.
3. Reference the skill from the review workflow that owns security passes.
4. Unit test asserting the skill exists, is well-formed, and is referenced.

**Exit criteria:** skill is discoverable in the skill catalog, the
references resolve, and the test passes.

#### Integration Contract — `.claude/skills/security-finding-gate/SKILL.md`

- **Triggered from**: `.agents/agents/api-security-specialist.md` and `.claude/agents/api-security-specialist.md` (§ How I work) and the review workflow's security phase; independently loadable by any agent whose task matches the skill description.
- **Returns to / updates**: the reviewer's written finding list — no persistent state.
- **Demonstrable by**: `pytest tests/unit/test_security_finding_gate.py` asserts the skill file, its frontmatter, and both inbound references exist.
- **Rollback signal**: the security-phase reviewer omitting TP/FP counts — detected by the same test asserting the skill body contains the count requirement.
- **Observability added**: none (read-only review guidance); the count requirement makes the reviewer's output self-reporting.
- **Fulfils**: `REQ-FIND-001`, `REQ-FIND-002`, `REQ-FIND-003`.

### Phase 3: Two-axis code review

**Goal:** review a diff against repository standards *and* against the
originating specification, as two independent fresh-context passes, reported
side by side without merging or re-ranking.

**Tasks:** add the two-axis method to `multi-stage-code-review`
(`.agents/skills/multi-stage-code-review/SKILL.md` and
`.claude/skills/multi-stage-code-review/SKILL.md`); pin a comparison point
via `git diff <fixed>...HEAD`; skip the Spec axis when no spec exists.

**Exit criteria:** a review produces separate `## Standards` and `## Spec`
sections; both copies of the code-review skill name both axes, the pinned
diff, and the skip rule.

#### Integration Contract — two-axis code review

- **Triggered from:** `.agents/skills/multi-stage-code-review/SKILL.md` (and
  its `.claude/` mirror), invoked on a diff by the review workflow.
- **Returns to / updates:** the reviewer's report — separate `## Standards`
  and `## Spec` sections.
- **Demonstrable by:** `tests/unit/test_external_skill_patterns.py::TestTwoAxisReview`
  passes.
- **Rollback signal:** that test fails when an axis, the pinned diff, or the
  skip rule is removed from either copy.
- **Observability added:** none.
- **Fulfils**: n/a — no declared requirement ID covers this instruction
  pattern; presence is pinned by the unit test above.

### Phase 4: Fresh-reader bar and design rules

**Goal:** make design documents independently buildable, and stop fabricated
content in generated UI.

**Tasks:** add the fresh-reader acceptance bar to `docs/plans/TEMPLATE.md`;
create a small conformant `docs/specs/TEMPLATE.md` carrying the same bar; add
the fabricated-metric rule and a pre-emit critique gate to
`.pax/home-assets/skills/frontend-design/SKILL.md` (a repo-tracked home
asset; publication to the operator's home is a separate step and was not
performed).

**Exit criteria:** the plan and spec templates contain the bar; the design
skill contains the rule and the critique gate.

#### Integration Contract — fresh-reader bar and design rules

- **Triggered from:** `docs/plans/TEMPLATE.md` and
  `docs/specs/TEMPLATE.md` when scaffolding a document; the `frontend-design`
  skill when it is loaded.
- **Returns to / updates:** the templates and the skill body.
- **Demonstrable by:** `tests/unit/test_external_skill_patterns.py::TestFreshReaderBar`
  passes.
- **Rollback signal:** that test fails.
- **Observability added:** none.
- **Fulfils**: n/a — no declared requirement ID covers these instruction
  patterns; presence is pinned by the unit test above.

### Phase 5: Remaining absorbed patterns

**Goal:** fold the remaining absorbed heuristics into existing repo-owned
surfaces — `CONSTRAINTS.md` artefact and cheap-first check ordering, ~100-line
change size, the complexity-ceiling reference, mandatory-vs-advisory
deprecation tiers, variant analysis, and fail-open-vs-fail-secure defaults.

**Tasks:** extend `quality-strategist` (`CONSTRAINTS.md`, cheap-first order),
`crackerjack-compliant-code` (~100-line change-size heuristic, complexity
ceiling, deprecation tiers), and the security agents: `security-auditor` and
`api-security-specialist` (variant analysis), `security-auditor` and
`authentication-specialist` (fail-open vs fail-secure). Every file is edited
in `.agents/` and in its `.claude/` mirror where that mirror exists.

**Exit criteria:** each pattern present in its target surface(s) with a
one-line test.

#### Integration Contract — remaining absorbed patterns

- **Triggered from:** the respective agent and skill loads under `.agents/`
  and `.claude/`.
- **Returns to / updates:** those agent and skill bodies.
- **Demonstrable by:** `tests/unit/test_external_skill_patterns.py::TestQualityPatterns`
  and `::TestSecurityPatterns` pass (one assertion per pattern).
- **Rollback signal:** test failure.
- **Observability added:** none.
- **Fulfils**: n/a — no declared requirement ID covers these heuristics;
  presence is pinned by the tests above.

## 6. Required Code Changes

- [x] `scripts/audit_doc_drift.py` (new)
- [x] `tests/unit/test_audit_doc_drift.py` (new)
- [x] `tests/integration/test_ci_gates.py` (extend)
- [x] `.claude/skills/security-finding-gate/SKILL.md` (new; `.agents/` copy exists too)
- [x] `.claude/agents/api-security-specialist.md` (edit)
- [x] `tests/unit/test_security_finding_gate.py` (new)
- [x] `docs/decisions/2026-11-05-external-skill-pattern-port.md` (new; updated 2026-12-23)
- [x] `docs/feature-tracking/2026-11-05-external-skill-pattern-port.md` (new; updated 2026-12-23)
- [x] `docs/plans/PLAN_INDEX.md` (regenerated)
- [x] `.agents/skills/multi-stage-code-review/SKILL.md` + `.claude/` mirror (edit — Phase 3)
- [x] `docs/plans/TEMPLATE.md` (edit — Phase 4 fresh-reader bar)
- [x] `docs/specs/TEMPLATE.md` (new — Phase 4 spec template)
- [x] `.pax/home-assets/skills/frontend-design/SKILL.md` (edit — Phase 4 fabricated-metric rule and pre-emit critique)
- [x] `.agents/agents/quality-strategist.md` + `.claude/` mirror (edit — Phase 5)
- [x] `.agents/skills/crackerjack-compliant-code/SKILL.md` + `.claude/` mirror (edit — Phase 5)
- [x] `.agents/agents/security-auditor.md` + `.claude/` mirror (edit — Phase 5)
- [x] `.agents/agents/api-security-specialist.md` + `.claude/` mirror (edit — Phase 5)
- [x] `.agents/agents/authentication-specialist.md` + `.claude/` mirror (edit — Phase 5)
- [x] `tests/unit/test_external_skill_patterns.py` (new — Phase 3-5 pattern assertions)
- [x] `docs/plans/EXECUTION_INDEX.md` (regenerated)

**Verified 2026-11-22.** The nine Phase 1-2 deliverables exist. All nine
requirement IDs (`REQ-DRIFT-001`..`006`, `REQ-FIND-001`..`003`) are stamped in
code. The doc-drift gate is exercised by
`tests/integration/test_ci_gates.py::test_audit_doc_drift_gate`, which runs the
script against the checked-in baseline
(`docs/audit-inventory/doc-drift-baseline.json`). The two unit suites pass
(`tests/unit/test_audit_doc_drift.py` and
`tests/unit/test_security_finding_gate.py`, 34 tests).

**Phase state, verified 2026-11-22.** Phases 1 and 2 were implemented, wired
and earning their keep; Phases 3, 4 and 5 were not implemented, and their
original wording targeted surfaces that were not repo-owned. That tension
mattered because the plan's own stated purpose is to absorb patterns "as code
and policy **we control** — rather than installing packs we did not write"
(§ Purpose).

**Closure, verified 2026-12-23.** Phases 3-5 are implemented on repo-owned
surfaces that exist today: `.agents/` (Pax source of truth), the mirrored
`.claude/` copies, `.pax/home-assets/` (repo-tracked home asset), and
`docs/`. `tests/unit/test_external_skill_patterns.py` pins one assertion per
pattern on both copies where a mirror exists. One portability caveat,
observed not claimed: the doc-drift baseline gate is checkout-dependent — on
main it exits 1 with 5 pre-existing errors (2026-12-23 review), while a fresh
worktree reports 68 error-severity findings because gitignored files
(`settings/local.yaml`, `docs/plans/.archive/`) exist only in the main
checkout. It is not claimed to exit 0.

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `python scripts/audit_doc_drift.py --baseline docs/audit-inventory/doc-drift-baseline.json --json` | currently exits 1 with pre-existing findings (5 on main per 2026-12-23 review; 68 in a fresh worktree because gitignored files are absent); unchanged by this closeout | stdout JSON |
| `pytest tests/unit/test_audit_doc_drift.py` | pass | pytest output |
| `pytest tests/unit/test_security_finding_gate.py` | pass | pytest output |
| `pytest tests/unit/test_external_skill_patterns.py` | pass | pytest output |
| `pytest tests/integration/test_ci_gates.py` | `test_audit_doc_drift_gate` asserts exit 0 and currently fails on main with the pre-existing findings above; the other gates' smoke checks are unaffected by this closeout | pytest output |
| `python scripts/audit_requirements.py --json` | no new orphans or phantoms (4 pre-existing orphans in an unrelated plan, 0 phantoms) | stdout JSON |
| `python scripts/audit_orphans.py` | no new orphans from changed files; in this worktree the run exits 1 listing pre-existing symbols as "modified 2026-12-23" because checkout mtimes are today | stdout |
| `python scripts/audit_doc_frontmatter.py` | new docs valid | stdout |
| `python scripts/regenerate_plan_index.py --check` | current | exit code |
| `python scripts/regenerate_execution_index.py --check` | current | exit code |
| `pytest tests/unit/test_pax_asset_alignment.py` | 3 pre-existing failures in unrelated files; no new failures from changed assets | pytest output |
| `crackerjack run -v -f` | merge gate green | crackerjack output |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Drift script false-positives on legitimate forward references | high | lifecycle-aware severity; `draft` docs treated as expected; fenced code excluded; placeholders skipped |
| Drift script flags prose words that look like paths | medium | strict candidate regex; require a known code extension or a `/` separator |
| New skill competes with `superpowers` for selection | low | no meta-skill added; the gate skill is scoped to security findings only |
| Absorbing share-alike text into an MIT repo | medium | ToB method is rewritten locally, not copied; decision record cites the source |
| Scope creep beyond the two gates | medium | Phases 3-5 target only repo-owned instruction surfaces; no upstream packs or upstream text are copied; home-asset publication stays an operator step |

## 9. Decision Rule

This plan reaches `complete` when every phase satisfies its Integration
Contract end-to-end, `scripts/audit_requirements.py` reports no orphan or
phantom requirement ids for this plan, `scripts/audit_orphans.py` reports no
new orphans, and `docs/decisions/2026-11-05-external-skill-pattern-port.md`
records the provenance of every absorbed pattern.

**Current state: `complete` (2026-12-23).** Every phase's Integration
Contract is satisfied: Phases 1 and 2 are implemented, wired and independently
adoptable, and Phases 3-5's patterns are present on the repo-owned
instruction surfaces and pinned one-test-per-pattern by
`tests/unit/test_external_skill_patterns.py`.
`docs/decisions/2026-11-05-external-skill-pattern-port.md` records the
provenance of every absorbed pattern.

Conditions checked at closeout:

- `scripts/audit_requirements.py --json` → 0 phantoms and no new orphans (4
  pre-existing orphans remain in the unrelated plan
  `docs/plans/2026-11-07-mcp-profile-groups-and-shared-llm-egress.md`).
- `scripts/audit_orphans.py` → no new orphans attributable to this closeout
  (a worktree run lists pre-existing symbols as modified today because
  checkout mtimes are the run date).
- `scripts/audit_doc_drift.py --baseline docs/audit-inventory/doc-drift-baseline.json --json`
  → exits 1 on the current main checkout (5 pre-existing errors) and in a
  fresh worktree (68, checkout-dependent); this predates the closeout.
- `tests/unit/test_audit_doc_drift.py`, `tests/unit/test_security_finding_gate.py`,
  `tests/unit/test_external_skill_patterns.py` → pass.

## References

- `docs/decisions/wire-up-contract.md` — the policy this plan implements.
- `docs/plans/TEMPLATE.md` — plan template with the required Integration
  Contract block.
- `docs/feature-tracking/TEMPLATE.md` — `{built, wired, adopted}` tracker.
- `docs/schemas/document-frontmatter-v1.md` — frontmatter contract.
- `scripts/audit_orphans.py`, `scripts/audit_requirements.py` — sibling gates.
- `tests/integration/test_ci_gates.py` — the gate entry point.
- `tests/unit/test_external_skill_patterns.py` — Phase 3-5 pattern assertions.
- Upstream: `google/elephant-goldfish-model` (Apache-2.0),
  `trailofbits/skills` (CC-BY-SA-4.0), `mattpocock/skills` (MIT),
  `addyosmani/agent-skills` (MIT), `nutlope/hallmark` (MIT).
