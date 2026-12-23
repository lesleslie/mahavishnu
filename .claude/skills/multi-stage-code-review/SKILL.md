---
name: multi-stage-code-review
title: Multi-Stage Code Review
owner: Developer Enablement Guild
last_reviewed: '2026-12-23'
risk: low
status: active
id: 01a1e928ac6a70c8800a16d56c734757
category: workflow
description: Use this workflow for deep review of security, performance, tests, and documentation.
---

______________________________________________________________________

## Two-axis review (Standards + Spec)

Review a change on two independent axes, in separate fresh-context passes
that do not see each other's findings. Report the results side by side under
`## Standards` and `## Spec`; do not merge or re-rank the axes into one list.

Pin the comparison point before reading the diff:

```
git diff <fixed>...HEAD
```

where `<fixed>` is the commit or merge-base the change is measured from and
`HEAD` is the commit under review.

- **Standards axis** — does the diff respect this repository's conventions and
  quality floor? Check the project instructions, the quality limits in
  `crackerjack-compliant-code`, and the naming, testing, error-handling and
  documentation rules the touched code must follow.
- **Spec axis** — does the diff deliver what the originating specification or
  plan promised, with no unrequested scope? Name the spec the change
  implements and check each requirement against the diff and its tests. Skip
  the Spec axis when no spec exists for the change, and say so in the report.

## Multi-Stage Code Review Workflow

Use this workflow for deep review of security, performance, tests, and documentation.

## Focus areas

- Security
- Performance
- Test coverage
- Documentation

## Workflow

1. Run the two-axis review above, producing separate `## Standards` and `## Spec` sections (skip the Spec axis when no spec exists).
2. Run a security review, applying the `security-finding-gate` skill so every finding carries its evidence and the phase reports true/false-positive counts.
3. Check performance and resource concerns.
4. Verify tests cover the changed behavior.
5. Review public docs and API clarity.
6. Aggregate findings into a single prioritized report.

## Output

- Combined review summary
- Separate `## Standards` and `## Spec` sections from the two-axis review (or a note that the Spec axis was skipped)
- Severity-ranked findings
- True/false-positive counts from the security phase
- Recommended next steps
