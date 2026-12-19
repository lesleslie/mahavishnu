---
name: plan-review
description: >-
  Use when reviewing an implementation plan for gaps before work starts, or
  auditing an existing plan for drift against the code it describes. Triggers:
  "review this plan", "is this plan ready", "audit this plan", "does this plan
  still hold", "check the integration contract", or any request to sanity-check
  a file under docs/plans/. Applies the repo's own wire-up contract, runs its
  plan audit scripts, and returns a READY / REVISE / BLOCK verdict with
  file:line evidence.
---

# Plan Review

## Overview

**A plan is a contract about code that has since moved. Verify the contract
against the tree before believing the plan.**

The fleet already owns the contract (`docs/decisions/wire-up-contract.md`), the
template (`docs/plans/TEMPLATE.md`), the workflow checklist, and the audit
scripts. What it lacks is the step that *applies* them to one plan and returns
a verdict. This skill is that step.

Two questions, always both:

1. **Is the plan internally complete?** Does every deliverable carry the
   contract fields, and do the repo's own audit scripts pass?
2. **Is the plan still true of the tree?** Do the symbols, paths, counts,
   error types and defaults it names still match the code?

A plan can pass (1) and fail (2). That second failure is the expensive one and
the one no linter catches: the prose says `KeyError` where the code raises
`ValueError`; it says seven enum members where the enum has eight; it
documents an env var the code never reads.

## When to Use

- A plan under `docs/plans/` needs a go/no-go before implementation.
- A shipped or in-flight plan needs a drift audit against the current tree.
- A sweep over many plans needs one comparable verdict per plan.

**Do NOT use when:** the document is a spec rather than an implementation plan
(`docs/specs/`), or the question is about one function's behaviour rather than
the plan's fitness.

## Step 0 — Detect the repo context

Do not assume. Read the plan's own repo.

| Look for | Meaning if present |
|---|---|
| `docs/decisions/wire-up-contract.md` | The binding contract. Read it; its rules win. |
| `docs/plans/TEMPLATE.md` | The required shape, including what a strong field answer looks like. |
| `docs/schemas/document-frontmatter-v1.md` | Authoritative frontmatter keys. |
| `scripts/audit_*.py` | Mechanical checks you RUN, never reimplement. |
| `docs/plans/PLAN_INDEX.md` | Whether the plan has an index row. |

Only `mahavishnu` carries the wire-up contract today; `crackerjack` carries the
template; the other fleet repos carry neither. **When the contract is absent,
say so in the report and apply the five-field contract anyway** — it is the
fleet-wide convention recorded in `CLAUDE.md`, and its absence is itself a
finding worth recording, not a reason to skip the check.

## Step 1 — Read the status before the plan

The frontmatter `status` changes what the review is asking.

| `status` | The question becomes |
|---|---|
| `draft` | Is this ready to implement as written? |
| `active` | Is this still executable, and does it still describe the tree? |
| `complete` / `shipped` | Is this document still a truthful record? Do not propose re-implementation. |

A `complete` plan is not a plan to implement. Reviewing it as one produces
findings about the wrong question. Read `status`, `date` and `last_reviewed`
before the body.

## Step 2 — Run the mechanical checks

The repo's audit scripts already answer the mechanical questions. Run them; do
not reimplement them.

They fall into two cost classes, and the difference decides whether a sweep is
affordable. Two of them scan the whole tree and take minutes; the rest take
seconds.

```bash
# cheap — always run these
timeout 60 python3 scripts/audit_plan_index.py       # plan index row in sync
timeout 60 python3 scripts/audit_doc_frontmatter.py  # frontmatter schema

# whole-tree — run only when the review budget allows
timeout 60 python3 scripts/audit_requirements.py    # REQ ids declared vs implemented
timeout 60 python3 scripts/audit_orphans.py          # zero-caller symbols (built-but-not-wired)
```

**Give every script a timeout.** The wire-up contract's own budget for an
audit script is 60 seconds; a script that exceeds it is recorded as *not run*,
never as a pass:

> Not checked: `audit_requirements.py` — exceeded the 60s budget (whole-tree
> scan). REQ traceability is unverified for this plan.

Run only the scripts that exist in this repo, and name the ones you ran in the
report. `audit_orphans.py` is the one the wire-up contract names explicitly
before a feature may be called complete.

A script that exits non-zero is a finding with a `file:line`, not a summary
line. Paste the finding.

## Step 3 — Contract completeness, per deliverable

For each phase deliverable, all five fields. The pattern that matters is
**not** "is the field non-empty" but **"does the answer name something
concrete, or explain why it needs nothing?"**

| Field | A strong answer | A weak answer |
|---|---|---|
| **Triggered from** | The exact entry point: command path, MCP tool name, route, scheduler | "The user can call this" |
| **Returns to / updates** | The destination state, store, or downstream artifact | "logs only" (unless it is a diagnostic) |
| **Demonstrable by** | One CLI command, HTTP request, log line, or test name | A paragraph of steps |
| **Rollback signal** | A log line, metric threshold, or alert an on-call engineer can act on | "we can revert via git" (trivial scope only) |
| **Observability added** | A named OTel span, metric, or structured log line, and where it lands | "we added logging" |

`n/a` is a **valid** answer when it carries a rationale. A test-only
deliverable may answer *"Rollback signal: n/a — a failing test is the signal."*
That is strong. *"Rollback signal: n/a"* alone is not — it is an unfilled
field.

## Step 4 — Drift: the plan against the tree

This is the highest-value pass and the expensive one. Bound it.

**Read only what the plan names.** Do not explore the codebase. For each claim
the plan makes about the code — a symbol, a path, a count, an error type, a
default, an env var, a config key — check it against the current tree.

Check in this order of value:

1. **Named symbols and paths** — does `file.py::func()` exist? Is the
   signature the plan's code calls?
2. **Error types and raised exceptions** — the plan says `ValueError`, the
   code raises `KeyError`? Is one a subclass of the other? A test written from
   the plan's words fails if not.
3. **Counts and enumerations** — "parametrised over all 7 providers" when the
   enum has 8? The new member is silently omitted, and it is the unmapped one
   that raises.
4. **Defaults and inversion** — is the shipped default the plan's default, or
   the opposite? An opt-in described as opt-out, or a default the plan records
   as `0` where the code ships `1`.
5. **Env var and config key spelling** — single vs double underscore, the
   prefix, the delimiter. A documented variable the code never reads is a
   silently ignored operator setting.
6. **URLs and endpoints** — does the base URL carry the path suffix the server
   actually serves? A missing `/v1` 404s on every call.

**Cap:** check at most ten named claims. If the plan names more, check the ten
that would change what an implementer does, and name the ones you left. The
cap exists so a review stays affordable across a fleet-wide sweep.

Going past the cap is fine when the extra checks are cheap single-line greps
batched into a command you were running anyway. Going past it silently is not
fine: say in the report how many claims you checked beyond the cap and why
they earned the extra cost.

**Prefer the plan's own validation matrix.** If the plan has a §7-style
validation table, run its rows verbatim in a scrubbed environment. Two checks
on every row:

- Does it run at all, against the current API? A row calling a method that no
  longer exists proves nothing.
- Does it **discriminate**? A row whose expected output is identical in the
  passing and the failing case has no discriminating power — it passes
  vacuously.

## Step 5 — Production readiness and developer experience

Two checklists, applied to the plan's own content. Both target an MCP server or
a CLI in this fleet, not a web UI.

### Production readiness

- **Environment parity** — does the plan assume a path, port or credential that
  only exists on a developer machine? Are defaults documented?
- **Error recovery** — if the operation fails midway, is the state consistent?
  Are retries bounded? Is there a timeout on every network call?
- **Data integrity** — are writes atomic (temp then rename)? Is concurrent
  access handled? Can the new code read what the old code wrote?
- **Lifecycle** — are spawned processes cleaned up? When a dependency dies, is
  the result restart, degrade, or hang?
- **Rollback** — does the old code still work against the new data and schema?
  Are migrations backward compatible?
- **Observability** — is the failure distinguishable from a user error in the
  logs? Is there a span or metric that shows the wiring is live?

### Developer experience

- **Error messages** — does each say what happened, why, and what to do next?
  Is the context present (which file, which step)?
- **Defaults** — does it work with zero configuration? Are the defaults what
  most users would choose?
- **Discoverability** — is the capability findable from `--help` or the tool
  description, without reading the plan?
- **Output shape** — is the output machine-parseable, or does it mix human
  prose with data?
- **Feedback timing** — is progress proportional to the wait?
- **Composition** — does it pipe, and does it have a dry-run for destructive
  operations?

## The report

Fixed slots, in this order. The verdict is **first**, always — a reader should
know the answer before reading the findings.

```
## Verdict — READY | REVISE | BLOCK
<one line: the answer, and the single biggest reason>

## Summary
| # | Severity | Finding | Location |
|---|----------|---------|----------|

## Blockers
<must be fixed before implementation starts>

## Contract gaps
<the five fields, per deliverable; quote the weak answer>

## Drift findings
<plan prose vs the current tree>

## Production-readiness gaps
## Developer-experience gaps

## What I verified
- Commands run: ...
- Files read: ...
- Not checked: <what, and why>
```

**Verdict vocabulary:**

- **READY** — contract fields present and specific, mechanical checks pass, no
  drift that would change behaviour.
- **REVISE** — implementable, but with named gaps: a weak field, a missing
  index row, an undocumented default.
- **BLOCK** — cannot be implemented as written. A claim contradicts the tree, a
  required field is absent with no rationale, or the entry point does not exist.

**Report the discrepancy; do not adjudicate it.** When the plan says
`KeyError` and the code raises `ValueError`, the finding is "plan says X, tree
does Y", with both locations. Which one is wrong is the operator's decision. A
`complete` plan whose prose contradicts the tree is a **BLOCK on the record**,
not on the code.

**Never report a gap you did not check.** Anything you could not verify goes
under *What I verified → Not checked*, with the reason. An unverified guess in
the findings list is worse than an acknowledged gap, because it reads as
evidence.

## Quick reference

| Question | Where to look |
|---|---|
| Does this plan have the required shape? | `docs/plans/TEMPLATE.md` in this repo |
| What makes the contract binding? | `docs/decisions/wire-up-contract.md` in this repo |
| Which REQ ids are orphaned? | `scripts/audit_requirements.py` |
| Is the plan indexed? | `scripts/audit_plan_index.py` |
| Is this feature wired? | `scripts/audit_orphans.py` |
| Is the frontmatter valid? | `scripts/audit_doc_frontmatter.py` |
| Which plan blocks this one? | `blocks_on` in the frontmatter |

## Common mistakes

- **Reviewing a `complete` plan as if it were to be implemented.** Check the
  status first; the question changes.
- **Reimplementing the audit scripts.** Run them and paste the findings.
- **Running a whole-tree audit script without a timeout.** `audit_requirements.py`
  and `audit_orphans.py` scan the entire repo and take minutes. A review that
  hangs on them is worse than one that records them as not-run.
- **Checking every named claim.** Cap it; say what you left out.
- **Reporting "could not verify" as a finding.** It belongs under *What I
  verified*.
- **A verdict that needs a paragraph to interpret.** One line, one reason.
- **Treating `n/a` as an unfilled field.** With a rationale it is a strong
  answer.

## Example

A real drift finding from `mahavishnu/docs/plans/2026-10-17-bifrost-oneiric-gateway-adapter.md`,
where the plan's operator-facing env var does not match the shipped adapter:

```
## Verdict — BLOCK
The plan documents an env var the shipped code never reads, so an operator who follows it leaves the gateway silently off.

## Summary
| # | Severity | Finding | Location |
|---|----------|---------|----------|
| 1 | BLOCKER | Plan documents ONEIRIC_BIFROST__ENABLED; the adapter reads ONEIRIC_BIFROST_ENABLED | plan:218 vs oneiric/adapters/llm/bifrost.py:307-318 |

## Blockers
1. The shipped deprecation message points operators at the broken form.
   bifrost.py:313-318 tells a legacy-prefix user to "use ONEIRIC_BIFROST__*",
   which resolves to enabled=False. Measured: legacy form -> enabled=True,
   advertised form -> enabled=False. One line to fix, and it is the migration
   path for every operator on the legacy prefix.

## What I verified
- Commands run: the plan's §7 Phase 3 row, verbatim, in a scrubbed environment
- Files read: oneiric/adapters/llm/bifrost.py, mahavishnu/docs/llm-routing.md
- Not checked: the remaining 14 named claims — over the ten-claim cap, and
  this finding alone determines the verdict
```

Note what the report does *not* contain: no congratulation on the plan's
structure, no restatement of its goals, no advice the author did not ask for.
The verdict, the evidence, and the boundary of what was checked — that is the
whole output.
