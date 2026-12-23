---
status: active
role: canonical
kind: template
date: 2026-07-16
last_reviewed: 2026-12-23
superseded_by:
# Optional execution-readiness declarations (omit when not declared):
# execution_hold: true
# authorization: operator_required
topic: routing-composition
title: "Plan Template — Integration-Contract Required"
---

# Plan Template — Integration-Contract Required

> **Why this template exists**: features are being built but not wired into
> apps and workflows. This template makes wiring a first-class plan section.
> A plan is not "done" until every deliverable has an Integration Contract
> block, even if that block says "no wiring required (rationale: …)".
> _See `docs/schemas/document-frontmatter-v1.md` for the schema definition._

## 1. Outcome

\<prompt: what user-observable change will exist when this plan ships?>
\<prompt: how will we know it succeeded — concrete metric, signal, or artifact?>

## 2. Goals

<numbered list of outcome-bearing goals>
## 3. Non-Goals
\<numbered list of explicitly-out-of-scope items — preempts feature creep>
## 4. Current Findings
\<prompt: what did we discover? citations to files, issues, metrics>

## 4.5 Requirements

Declare every requirement ID this plan introduces. The `audit_requirements.py`
script validates traceability — declared IDs must appear in code via
`# req: REQ-NNN` (inline comment), `# Implements: REQ-NNN` (docstring), or
`@pytest.mark.req(["REQ-NNN"])` (test marker). Every Phase's Integration Contract
block MUST link back to the requirement IDs it fulfils.

> **Where the declaration goes**: the **frontmatter** `requirements:` key is
> authoritative — `audit_requirements.py` reads the frontmatter and nothing
> else. A YAML block in this section is a mirror for human readers only; a
> declaration that lives *only* here is invisible to the audit and shows up as a
> **phantom** (referenced in code, never declared). See
> `docs/plans/2026-11-06-bifrost-readiness-budget-cold-start.md` for the
> corrected shape.
>
> Paste this into the plan's **frontmatter**, alongside `status`, `role`,
> `date`, `last_reviewed`, and `topic`:
>
> ```yaml
> requirements:
>   - id: REQ-YOURPLAN-001
>     title: "Short noun-phrase"
>   - id: REQ-YOURPLAN-002
>     title: "..."
> ```
>
> **Use a namespaced ID.** `REQ-<PLAN>-<NNN>`, where `<PLAN>` is a short
> uppercase tag for this plan (`REQ-YOURPLAN-001`). A bare `REQ-001` is
> ambiguous across the repo — five different plans declared one, with five
> different meanings — so the audit reports bare IDs as a migration worklist
> rather than failing on them. New work must use a namespace.
>
> **Implemented in a sibling repo?** Add `implementation_repo`:
>
> ```yaml
> requirements:
>   - id: REQ-YOURPLAN-003
>     title: "Implemented in session-buddy"
>     implementation_repo: session-buddy
> ```
>
> The audit then looks for the marker in that repo (a sibling of the repo
> root, or wherever `--external-repo NAME=PATH` points). It confirms the
> requirement when it finds one and reports it as *unverified* when it does
> not — a missing marker in the sibling is not a missing implementation.
>
> **Retiring a plan?** `docs/plans/.archive/` is git-ignored, so the audit
> does not read it — a requirement declared only there is invisible on a
> fresh clone. If its implementation is still live, carry it forward into
> `docs/plans/2026-11-07-archived-requirements-registry.md`.
>
> **Do not put YAML comments in a plan's frontmatter.** The plan-index
> generator derives a document's title from the first `# ` line in the *whole
> file* (`scripts/regenerate_plan_index.py:_title_from_text`), so a comment
> written as `# text` inside the frontmatter is read as an H1 and silently
> replaces the title.

## 5. Implementation Phases

### Phase N: <name>

**Goal:**
**Tasks:**
**Exit criteria:**

#### Integration Contract ← REQUIRED for every deliverable in this phase

- **Triggered from**: \<prompt: what user action, schedule, or upstream
  event calls this? include exact entry-point symbol/path>
- **Returns to / updates**: \<prompt: what state, store, or downstream
  artifact does this mutate? include destination path>
- **Demonstrable by**: \<prompt: one concrete check (CLI command, HTTP
  request, log line, screenshot, test name) that proves the wiring
  works end-to-end>
- **Rollback signal**: \<prompt: what log line, metric, or alert tells
  us to revert? include threshold if applicable>
- **Observability added**: \<prompt: which OTel/metric/log signal was
  added so this wiring is visible in production>
- **Fulfils**: \<the requirement IDs this deliverable delivers — the
  same IDs the plan's frontmatter declares. Every phase's block MUST
  carry this line; it is what ties a deliverable to the requirement
  that claims it>

## 6. Required Code Changes

<checkbox list of file paths grouped by package>
## 7. Validation Matrix
\<table: tool/command | expected outcome | evidence location>
## 8. Risks
\<table: risk | likelihood | mitigation>
## 9. Decision Rule
\<prompt: the rule that decides when this plan is "done enough" — used
when scope pressure forces a cut>
---

## Section-by-section guidance

The prompts above are placeholders. The notes below explain why each
section is non-negotiable and what a strong answer looks like.

### Fresh-reader acceptance bar

A plan or spec must be independently buildable by a fresh reader who has none
of the author's session context. Before calling it ready:

- Define every term, file path, symbol, and constraint the reader needs, or
  link the document that owns it instead of assuming it is remembered.
- State the acceptance check as a command, test, or observable outcome a
  fresh reader can run without asking the author.
- Name what is out of scope so the reader does not have to infer the
  boundary from what is left unsaid.

### Integration Contract — Triggered from

*Forces a concrete entry point; without it, "wired" becomes ambiguous.*

A strong answer names the exact symbol, command path, MCP tool name, HTTP
route, or scheduler invocation that reaches the new code. Vague answers
("the user can call this") are treated as unwired.

### Integration Contract — Returns to / updates

*Prevents dead-write paths where code computes but never persists.*

A strong answer names the destination state, file, store, database row,
WebSocket channel, or downstream artifact. If the answer is "logs only"
or "no persistent effect," the deliverable is suspect — either it is a
diagnostic (label it as such) or it is missing a state destination.

### Integration Contract — Demonstrable by

*One checkable proof; if you cannot name it, the wiring does not exist.*

A strong answer is a single CLI command, HTTP request, log line, or
test name. Anything longer than one line is a sign that the deliverable
needs to be split.

### Integration Contract — Rollback signal

*Every integration must have a kill-switch or regression detector.*

A strong answer is a log line, metric threshold, or alert that an
on-call engineer can act on. "We can revert via git" is acceptable only
for trivial scope; anything user-facing needs an automated signal.

### Integration Contract — Observability added

*Ties wiring into the existing OTel/Metrics surface from
`mahavishnu/ingesters/otel_ingester.py` and `mahavishnu/cli/metrics_cli.py`.*

A strong answer names the specific OTel span, metric name, or structured
log line, and the destination (e.g. `mahavishnu.workflow.duration`, span
`adapter.execute`, log key `workflow.completed`). Observability added
during design is cheaper than observability bolted on after the fact.

______________________________________________________________________

## Conventions

- Mirror the dated-plan header (`Date / Status / Owner / Scope / Purpose`)
  used by `2026-05-10-minimax27-provider-migration.md` and
  `2026-04-25-type-adapter-migration-plan.md` so plan metadata parses
  consistently across files.
- Phases are numbered `Phase 1`, `Phase 2`, … and must each carry their
  own Integration Contract for every deliverable. If a phase has no
  deliverable that needs wiring, state that explicitly with a rationale
  (for example, "documentation-only phase").
- Status labels align with the taxonomy in `PLAN_INDEX.md`: lifecycle is
  one of `draft`, `active`, `partial`, `shipped`, `complete`; role is
  one of `canonical`, `implementation`, `umbrella`, `historical`,
  `superseded`. A new plan starts as `draft, planning` until accepted.
- New in schema v1.1 (2026-09-13): an optional `kind` field distinguishes
  plans from scaffolding docs. Values: `plan` (default), `template`,
  `reference`, `audit`, `decision`. Templates, READMEs, and audit reports
  set their kind accordingly. Plans omit the field (default `plan`).
- Add the new plan to `docs/plans/PLAN_INDEX.md` once promoted out of
  `draft`.

## References

- `docs/decisions/wire-up-contract.md` — the policy this template
  implements.
- `docs/feature-tracking/TEMPLATE.md` — feature-state template that
  tracks each wiring's lifecycle (`built` → `wired` → `adopted`).
- `scripts/audit_orphans.py` — orphan-detection gate that runs before a
  feature is declared complete.
- `.claude/skills/feature-delivery-lifecycle/SKILL.md` —
  workflow with the Wiring phase between Design and Validate.
- `CLAUDE.md` § Process Discipline — user-facing summary of the policy.
