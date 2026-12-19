---
status: active
role: canonical
kind: decision
date: 2026-12-18
last_reviewed: 2026-12-18
superseded_by:
blocks_on: []
topic: execution-index
title: "Execution authorization is verified metadata, separate from confidence"
---

# Execution authorization is verified metadata, separate from confidence

## Context

The execution index's `confidence` answers whether a plan's dependency
conditions are satisfied and the recommendation is actionable. It does not
encode whether the operator has authorized starting it. Plans carried that
information only in prose or in a note outside the corpus, so a `1.000` row
could still be held and a reader had to open the plan to find out. The fleet
readiness review also found the same question split across lifecycle
`status`, operator holds, and confidence, with no explicit carrier for
authorization.

## Decision

Plan frontmatter may declare two optional, verified readiness fields:

- `execution_hold: true` — the plan must not be scheduled even when its
  dependency conditions are satisfied.
- `authorization: authorized | operator_required | held` — the operator's
  authorization state for starting the plan.

Both are parsed from frontmatter into `PlanRecord` and `PlanFacts`, surfaced
in `PLAN_INDEX.md` and `EXECUTION_INDEX.md` as an `Authorization` column,
and validated by `scripts/audit_doc_frontmatter.py`. The resolution rule is
deterministic: `execution_hold: true` wins and reads `held`; otherwise a
recognised declaration is carried; absent or unrecognised values read
`unspecified` and are never treated as authorized. A hold does not reduce
dependency confidence. Confidence remains the dependency-only signal it was.

The tracked execution index asserts dependency readiness and authorization
only. Lifecycle `status` is not implementation readiness, and repository
availability and operational/deployment readiness are not asserted because
the index reads no machine state.

## Consequences

- A held plan is visible in both indexes without prose scraping.
- Readers must check the `Authorization` column before scheduling; a
  `1.000` confidence is still advisory and not a grant.
- Existing plans without the fields remain valid and read as not declared.
- The field vocabulary is owned by `docs/schemas/document-frontmatter-v1.md`;
  any future readiness dimension is added there and validated, not inferred
  from prose.
