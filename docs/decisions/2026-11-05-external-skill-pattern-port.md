---
status: active
role: canonical
date: 2026-11-05
last_reviewed: 2026-12-23
topic: convergence-control-plane
---

# Decision: Absorb External Agent-Skill Patterns; Do Not Install the Packs

## Context

Four widely-adopted Claude Code skill collections were assessed against this
repository's existing catalogue (424 plugin skills, 39 user skills, 8 project
skills, 166 plugin agents, 62 user agents, 48 project agents):

| Collection | Repo | Size | Licence | Stars |
|---|---|---|---|---|
| Matt Pocock's Skills | `mattpocock/skills` | 39 skills | MIT | 315,299 |
| Trail of Bits Skills | `trailofbits/skills` | ~95 skills / 40 plugins | CC-BY-SA-4.0 | 8,029 |
| Elephant-Goldfish Model | `google/elephant-goldfish-model` | 7 skills | Apache-2.0 | 12,463 |
| Hallmark | `nutlope/hallmark` | 1 skill | MIT | 48,800 |
| Agent Skills | `addyosmani/agent-skills` | 25 skills | MIT | 113,524 |

The question was whether installing any of them would add capability to the
Bodai ecosystem or merely duplicate what this repository already enforces.

## Decision rule

The findings were **not** installed wholesale. Their durable patterns were
absorbed into repository-native gates — code and policy this repository owns,
that survive an upstream release and can be enforced.

Two rules decided each candidate:

1. **Absorb a pattern when this repo lacks the capability** it provides.
2. **Refuse a pattern when this repo already enforces it**, especially when
   this repo's version is stronger because it is specific to this codebase.

A pattern that is "the same idea, better executed here" is duplication, not
value. A pattern that closes a *known* gap — one this repo's own memory
records as a recurring failure — is value.

## Why not install

- **Meta-skill conflict.** `addyosmani/agent-skills` ships `using-agent-skills`,
  which asserts "These behaviors apply at all times, across all skills. They
  are non-negotiable" and "Check for an applicable skill before starting
  work." `superpowers:using-superpowers` already holds that role and is the
  single global skill-selection authority here. Two competing global routers
  make selection nondeterministic.
- **Plugin subagents land at the lowest priority.** Plugin `agents/` is
  priority 5, below project (3) and user (4) scope. Their `code-reviewer`,
  `security-auditor`, `test-engineer` and `web-performance-auditor` personas
  would mostly be shadowed by agents this repo already defines.
- **Catalogue dilution.** Adding 25 descriptions to a catalogue of ~471
  skills degrades routing precision for every existing skill.
- **Genericity is the opposite of what this repo needs.** Where a pattern
  conflicts with a local convention, the local convention is right:
  `mattpocock/skills` `setup-pre-commit` contradicts this repo's documented
  decision that there is no pre-commit hook, and
  `setup-matt-pocock-skills` would scaffold `CONTEXT.md` and ADR directories
  that collide with the existing `docs/decisions/` and `docs/adr/` stores.

## Licence asymmetry

`trailofbits/skills` is **CC-BY-SA-4.0**; the other four are MIT or
Apache-2.0. Share-alike is a real constraint on a repository whose own code
is permissively licensed: copying upstream wording would attach the same
licence to the copy.

**Rule adopted:** for CC-BY-SA-4.0 sources, absorb the *idea*, never the
*text*. The wording in `.claude/skills/security-finding-gate/SKILL.md` is
original to this repository; the upstream skill is cited in the file's
Provenance section.

## Patterns absorbed, and where they landed

| Pattern | Source | Lands in | Status |
|---|---|---|---|
| Doc/implementation drift detection with drift categories | `google/elephant-goldfish-model` (`egm-drift-report`) | `scripts/audit_doc_drift.py` | shipped |
| Fresh-reader acceptance bar for design documents | `google/elephant-goldfish-model` | `docs/plans/TEMPLATE.md`, `docs/specs/TEMPLATE.md` | shipped 2026-12-23 |
| Evidence required to dismiss a security finding | `trailofbits/skills` (`fp-check`) | `.agents/skills/security-finding-gate/SKILL.md` (+ `.claude/` mirror) | shipped |
| True/false-positive counts in security output | `trailofbits/skills` (`fp-check`) | `.agents/skills/security-finding-gate/SKILL.md` (+ `.claude/` mirror) | shipped |
| Two-axis review (Standards + Spec) in parallel fresh-context passes | `mattpocock/skills` (`code-review`) | `.agents/skills/multi-stage-code-review/SKILL.md` (+ `.claude/` mirror) | shipped 2026-12-23 |
| `CONSTRAINTS.md` artefact and cheap-first check ordering | `addyosmani/agent-skills` (`constraint-driven-development`) | `.agents/agents/quality-strategist.md` (+ `.claude/` mirror) | shipped 2026-12-23 |
| Change-size heuristic and complexity ceiling | `addyosmani/agent-skills` (`code-review-and-quality`, `code-simplification`) | `.agents/skills/crackerjack-compliant-code/SKILL.md` (+ `.claude/` mirror) | shipped 2026-12-23 |
| Mandatory vs advisory deprecation tiers | `addyosmani/agent-skills` (`deprecation-and-migration`) | `.agents/skills/crackerjack-compliant-code/SKILL.md` (+ `.claude/` mirror) | shipped 2026-12-23 |
| No fabricated metrics in generated output | `nutlope/hallmark` | `.pax/home-assets/skills/frontend-design/SKILL.md` | shipped 2026-12-23 (repo-tracked home asset; not published) |
| Variant analysis across a codebase | `trailofbits/skills` (`variant-analysis`) | `.agents/agents/security-auditor.md`, `.agents/agents/api-security-specialist.md` (+ `.claude/` mirrors) | shipped 2026-12-23 |
| Fail-open vs fail-secure default detection | `trailofbits/skills` (`insecure-defaults`) | `.agents/agents/security-auditor.md`, `.agents/agents/authentication-specialist.md` (+ `.claude/` mirrors) | shipped 2026-12-23 |

"Shipped" for the Phase 3-5 rows means the pattern is present on the
repo-owned instruction surfaces (`.agents/` is the Pax source of truth,
`.claude/` carries the mirrored copy) and pinned by
`tests/unit/test_external_skill_patterns.py`. Publishing
`.pax/home-assets` to the operator's home directory is a separate,
operator-visible step and was not performed by this change.

## Consequences

- The doc-drift gate is a **ratchet**, not a wall. Pre-existing drift is
  recorded in `docs/audit-inventory/doc-drift-baseline.json` (79 entries at
  the time of writing) and does not fail the build; new drift does.
- The drift detector is **deterministic** where it can be, and hands the
  rest to a human. Behavioural drift ("Logic Shortcuts", "Architectural
  Divergence") is emitted as a semantic-review worklist rather than guessed
  at, because a guessed verdict is worse than no verdict.
- The security finding gate changes what a reviewer is *allowed to assert*,
  not what tooling is permitted to do. It is instruction, deliberately
  scoped to finding triage, with no mutating surface.
- The Phase 3-5 patterns are instruction on repo-owned surfaces, not
  installed upstream packs: `.agents/` is the Pax source of truth, `.claude/`
  mirrors it for the Claude surface, and `.pax/home-assets/` is a repo-tracked
  home asset whose publication to the operator's home remains a separate step.
- The doc-drift baseline gate does not currently exit 0 on main: it exits 1
  with 5 pre-existing errors (2026-12-23 review), and a fresh worktree reports
  more because gitignored files (`settings/local.yaml`, `docs/plans/.archive/`)
  exist only in the main checkout. This predates the Phase 3-5 closeout and is
  unchanged by it.

## Rejected outright

- `mattpocock/skills` `setup-pre-commit` — contradicts the no-pre-commit
  decision.
- `mattpocock/skills` `setup-matt-pocock-skills` — collides with the
  established `docs/decisions/` and `docs/adr/` stores.
- `trailofbits/skills` `agentic-actions-auditor` — this repository has no
  GitHub Actions workflows in any core repo, so there is nothing to audit.
- `trailofbits/skills` blockchain scanners, C/Rust fuzzers, DWARF and
  Burp Suite tooling — irrelevant to a Python control-plane fleet.
- Wholesale installs of all five collections.

## References

- `docs/plans/2026-11-05-external-skill-pattern-port.md` — the plan this
  decision implements.
- `docs/feature-tracking/2026-11-05-external-skill-pattern-port.md` —
  feature lifecycle state.
- `docs/decisions/wire-up-contract.md` — the wiring policy.
