---
status: complete
role: canonical
kind: spec
date: 2026-11-23
last_reviewed: 2026-12-07
superseded_by:
topic: execution-index
title: "Execution Index — Advisory ranking for active and partial plans"
---

# Execution Index — Advisory ranking for active and partial plans

> **Revised 2026-11-23 after two independent reviews.** The original draft
> put the ranking layer in "the Oneiric decision adapter". Both reviews found
> the same thing: that surface does not exist, and the name is already
> reserved for something else. The layer split below is now three-way, the
> fact layer extends the read model that already exists, and every fact
> declares its provenance. The verdicts and what changed are recorded in
> §"Review record".

## Intent

Create an advisory index that ingests the repository's open plans, groups
related work, and produces a ranked execution recommendation for a workflow
creator. The index is not the scheduler. It is a structured, explainable
decision input that helps a later creator decide:

- what to do next
- what can be bundled together
- which execution surface should own the work
- when the recommendation is too uncertain to act on

## Why this exists

Mahavishnu already owns most of the machinery this needs, and two reviews
found it:

- `mahavishnu/plan_index/` is **already** the plan fact store — `PlanRecord`,
  `PlanIndexStore`, `PlanVitalsDict`, an hourly rebuild, and five MCP tools
  (`mahavishnu_plan_list`, `_show`, `_search`, `_vitals`, `_rebuild_status`).
- `mahavishnu/core/task_ordering.py` is a **complete, tested ranking engine**
  with weighted factors, dependency- and blocker-aware strategies, and
  `reasoning` on every recommendation. It is driven at module level by
  `mahavishnu/plan_execution_index/ranking.py:39` — the layer this spec
  describes — and that wiring is guarded by
  `tests/unit/plan_execution_index/test_ranking.py:184-202`.
- `mahavishnu/core/conductor.py` already does `resolve()` → `select_candidates()`
  → `plan()` → `emit_flow()`, and `Candidate` already carries `score` and
  `reason`.

So this is not a new subsystem. It is an **extension of a read model that
exists**, with a **ranking engine that exists and is driven by the
execution-index layer**, and an **execution path that exists**. What is
missing is the policy that connects them, and the explainability that makes it
trustworthy.

## Goals

1. **Rank open plans for execution.** An ordered recommendation, not a flat list.
2. **Bundle related work.** Detect plans that should be executed together
   because they share files, repos, blockers, or validation surfaces.
3. **Recommend an execution surface.** From Mahavishnu's **live** registries —
   pools, engines, skills, agents, MCP tools — never an invented enum.
4. **Explain every recommendation.** One line a human can say out loud.
5. **Stay advisory.** v1 guides a workflow creator; it does not mutate plans or
   start work.

## Non-goals

- Not a replacement for `PLAN_INDEX.md`.
- Not a planner that creates or edits work items.
- Not an auto-dispatcher.
- Not a second source of truth for plan status or for the fleet's registries.
- Not a replacement for `docs/archive-index.md`; archive discovery and live
  scheduling are different questions.

## Anti-goals

- Do not infer progress from prose alone when a machine-readable field exists.
- Do not collapse uncertainty into one opaque scalar.
- Do not silently route work that is blocked or ambiguous.
- Do not build a fourth ranking path where three already exist.
- Do not assert delivery or approval that the corpus does not record.

## Constraints

- **Advisory only in v1.**
- **Explainable.** Every rank and bundle carries a rationale.
- **Deterministic where possible; model-assisted only where useful.**
- **Read-only.** The advisory index reads `PlanIndexStore`; it never writes it.
- **Cross-repo aware**, and honest about the three gaps that make that hard
  today (§"Cross-repo gaps").
- **Schema-consistent.** The canonical frontmatter contract is deliberately
  small — eight keys plus a two-enum vocabulary. Prefer *deriving* a fact over
  adding a key. If a key is added, add it to both copies of the schema
  (`mahavishnu/docs/schemas/` and `oneiric/oneiric/schemas/`) in the same change.

## Architecture — three owners, not three layers

The original draft's error was treating "the decision layer" as one thing with
one owner. It is two things with two owners, and the boundary matters.

### L1 — Plan facts (Mahavishnu, `mahavishnu/plan_index/`)

Extend, do not rebuild. `PlanRecord` already carries `plan_id, path, title, status, role, topic, date, last_reviewed, superseded_by, blocks_on, sha, repo, lifecycle_state, updated_at_ms`, and now also carries the optional readiness declarations `execution_hold` and `authorization`.

Additions:

| Field | Source | Provenance |
|---|---|---|
| `requirements[].implementation_repo` | frontmatter `requirements:` (49 uses, 42 with the field) | verified |
| `related_plans` | frontmatter (13 uses) | verified |
| `blocked_by` | **derived** as the reverse edge of `blocks_on` | verified |
| `shared_repos` | derived from `implementation_repo` + `repo` | verified |
| `execution_hold` | frontmatter `execution_hold: true` | verified |
| `authorization` | frontmatter `authorization: authorized \| operator_required \| held` | verified |
| `named_files`, `named_symbols` | plan body + tree scan | **advisory** |

The readiness metadata is deliberately separate from lifecycle `status`
and from dependency confidence. An absent declaration is `unspecified`,
never `authorized`, and `execution_hold: true` resolves to `held` even when
`authorization` says otherwise. The plan index's store table and the
execution index's ranked table each carry an `Authorization` column, so a
reader sees a hold without it being deducted from confidence.

**`plan_id` stays repo-scoped.** The existing derivation is
`sha256(normalized_repo + ":" + path)[:32]` (`plan_index/rebuild.py:44-58`).
A path-slug id would collide across repos and erase the repo boundary the
design depends on.

`blocked_by` **does not exist as a key today** — only `blocks_on` does, and
its entries are paths or `ext:<id>`, not plan ids. The reverse edge and the id
normalisation are derived work.

### L2a — Deterministic policy (Mahavishnu, beside `core/conductor.py`)

**Extend `core/task_ordering.py`. Do not build a new ranker.**

It already models the policy vocabulary this design needs:

- `OrderingStrategy` (`task_ordering.py:25-32`) — `deadline_first`,
  `priority_first`, `dependency_aware`, `blocker_aware`, `balanced`
- `TaskOrderingConfig` (`:58-84`) — weighted factors (deadline 0.25, priority
  0.25, dependency 0.20, blocker 0.15, duration 0.15)
- `TaskOrderRecommendation` (`:87-98`) — `recommended_position`, `score`,
  `reasoning`, `blocked_by`, `blocking`, `should_start_now`, `urgency`

`reasoning` is the explainability requirement. `blocked_by`/`blocking` is the
blocker gate. Its gap is that it models `Task`, not plan records.

The repo's own discipline flagged the unwired state at design time:
`CLAUDE.md` requires `scripts/audit_orphans.py` before a feature is called
done, and a symbol with zero callers means "either wire it or remove it". This
design **wires it**, and it has shipped:
`mahavishnu/plan_execution_index/ranking.py:39` drives the ranker in
production code, guarded by
`tests/unit/plan_execution_index/test_ranking.py:184-202`.
Two other rankers exist — `mahavishnu/jot/drain.py:1066-1250` (its semantic
path is documented broken: the embeddings adapter returns an un-awaited
coroutine, so semantic scoring always yields 0.0) and Crackerjack's
`crackerjack_get_next_action` stage picker — which is why "extend the
canonical ranker" is a rule here and not a preference.

**Staleness is real work, not an inherited capability.** The `tripwire` state
machine in `plan_index/store.py:325-334` is a documented placeholder: it
returns `"ok"` in every normal case and never emits `no_recent_reads` or
`review_cadence_lagging`. The only genuine signal today is `_oldest_active_ms`
(`store.py:336-353`). `rebuild_status()`'s `stale` flag (`:390-393`) is
*index* staleness, not plan staleness.

### L2b — Model arbitration, tie-breaks only (Oneiric, `decision/` adapter)

**This adapter does not exist yet.** Oneiric's `adapters/` tree has no
`decision/` package, and no resolver domain named `decision`. What *is*
reserved is a slot for a model-backed **pointwise scorer / reranker**, with a
contract of `PointwiseRequest`/`PointwiseResponse`, `RankRequest`/
`RankResponse`, a `Question` union (noul / choice / score), calibrated
probability, and a capability taxonomy
(`docs/plans/.archive/2026-10-14-decision-adapter-category.md`).

That is a **scoring provider**, not a policy engine. Using it to own plan
ranking would break the reserved contract or squat the category before it is
built.

So the corrected rule: **Mahavishnu owns the policy; Oneiric owns the
arbitration mechanism; Mahavishnu owns execution.**

When L2a's rules do not decide, L2b may arbitrate — through the reserved
`decision` contract, over Bifrost. It is **optional and off by default** until
the category lands **and** clears the gate that plan already established:
7-day shadow mode, >2σ drift, and precision measured against the hand-coded
baseline. Its own amendment warns against "a second classifier in the routing
path — a second opinion on the same question"; this design must not become
exactly that.

If the model is unavailable, L2a still produces a ranked output. There is no
step in the flow where a missing model means no output.

Oneiric's own CLAUDE.md states its role plainly: "resolver + lifecycle +
remote loading as infrastructure, **not as an application framework**." Plan
ranking is application domain logic.

### L3 — Execution (Mahavishnu)

Already exists. `conductor.plan()` → `emit_flow()`,
`core/unified_orchestrator.py:58`, pool routing, the 178-tool MCP map.
`execution_surface` values come from `mahavishnu/pools/_registry.py`,
`mahavishnu/engines/`, `mahavishnu/core/skill_registry.py`, the agent and
specialist registries, and the MCP tool map — read live, never snapshotted into
an invented enum.

Oneiric cannot recommend a fleet execution surface without a backwards
dependency: `oneiric/pyproject.toml` has no mahavishnu dependency, and
mahavishnu depends on Oneiric in roughly thirty places.

## Fact provenance — the change that makes "deterministic" mean something

Two classes of fact must not be treated alike:

| Class | Meaning | May drive hard gates? | May create a bundle? |
|---|---|---|---|
| **verified** | parsed from frontmatter, or computed from the tree | yes | yes |
| **advisory** | scraped from plan prose | no — may only lower confidence or raise a "needs evidence" flag | no |

This matters because a file path scraped from a plan body may be aspirational,
moved, or deleted. A wrong bundle merges two plans' work into one execution
unit. `shared_files` is therefore never a hard trigger on its own.

The anti-goal "do not infer progress from prose alone when a machine-readable
field exists" was aimed at progress only. Provenance extends it to **every**
fact, so "deterministic where possible" has a defined meaning: a deterministic
rule over an *unverified* input is not deterministic.

## Corpus inclusion — an explicit table, not a status filter

"Active and partial plans" is not a defined set, and it is wrong in both
directions.

**Too narrow.** The fleet's largest open plans are `draft`
(`2026-11-19-fleet-standardisation.md`, `2026-11-20-fleet-memory-retrieval-quality.md`).
A status filter on active+partial would not see them.

**Too broad.** `active` means "approved and in current use; being executed **or
applied as policy**" — 94 documents qualify, including canonical decisions
and reference documents. The discriminator is `role`, and `kind`.

So inclusion is a function of `status × role × kind`, stated as a table in the
implementation, not a filter expression. It must also handle:

- the **feature-tracking vocabulary** (`wired`, `built`, `adopted`,
  `deferred`) that 17 documents use, which the schema flags as a different axis
- the literal unfilled template placeholder `status: <built|wired|adopted>`
- **281 of 868** markdown files under `docs/` that carry no frontmatter at all
  and are therefore invisible to any index

The deferral recorded in `docs/decisions/2026-11-22-fleet-plan-execution-deferral.md`
is the worked example: the spine used to declare no `blocks_on:` entry, so the
dependency was invisible to the machine-readable layer. It declares one now
(`docs/plans/2026-11-19-fleet-standardisation.md:9-10`), and the deferral
itself still lives only in prose in a canonical decision document that a
status-only filter would mis-file as an executable plan.

## Blocker states

`blocks_on` is thin substrate: 11 documents, 13 entries, and one target that
does not exist (`docs/decisions/tool-description-rubric.md` →
`docs/plans/2026-09-26-tool-surface-quality.md`, deleted). The schema also
permits `ext:<id>` entries, which are unresolvable by construction.

A missing target has three possible causes with **opposite** correct handling,
so the classification must be explicit. A target that *exists* is a fourth
case, and the one that carries the meaning:

| Target state | Meaning | Handling |
|---|---|---|
| **resolved** | exists and is shipped | blocker satisfied |
| **pending** | exists and is not shipped | **this blocks** — the dependent waits |
| **missing** | a document under one of the corpus's stores that the corpus does not hold | superseded → must not permanently demote the dependent |
| **broken** | a typo or dangling reference | escalate as a defect |
| **external** | names a document outside the plan corpus — a decision record, an ADR — or is an `ext:<id>` | not work; blocks nothing, and never read as missing or broken |

Without this policy the design silently picks one by accident. The `pending`
state is the one that carries the design's thesis: a dependency that exists
but has not shipped is the ordinary case, and it must **block**. A design
without it can only say "satisfied" or "gone", and every open dependency
would have to be filed under one of those — which is exactly the silent
misreading the policy exists to prevent.

**The state is a property of the TARGET, not of the disk.** A target under
one of the corpus's stores names a document the index was in a position to
read, so its absence means something: `missing`. A target that names a
plan or spec document of the referring repository and that exists NOWHERE
in it — neither at its path nor as an archived copy — is `broken`, which is
the narrower of the two, because the dangling test asks about plan and spec
documents only. A target under none of the corpus's stores names a document
the index never claimed to cover, and that is `external`: it is not work, so
it blocks nothing. Calling it `missing` would publish a claim about the disk
that the index does not make — that nothing is there, when a decision record
may be sitting right there — and the tracked index would carry that false
signal.

This section originally read "tri-state" and listed four states, with no
state for a target that exists and is still open. The plan
(`docs/plans/.archive/2026-11-23-execution-index.md`) implements the
five states above, and the two documents travel together.

**Amended 2026-12-07.** The `external` row used to read "`ext:<id>`" alone,
and `missing` read "the referenced document is gone" — which made every
target outside the corpus's stores `missing`, including the decision records
and ADRs that plans legitimately wait on. The corpus walks the plan, spec
and feature-tracking stores, so the mapping could not tell "there is a
document there and it is not a plan" from "there is nothing there". The
table above now gives `external` that population, and `missing` its
population: a document under one of the corpus's stores that the corpus does
not hold. The implementation is
`mahavishnu/plan_execution_index/dependencies.py`; the states it resolves
are the ones this table names.

## Output shape

### Plan recommendation

```yaml
plan_id: 7f3c…            # repo-scoped sha256, NOT a path slug
repo: mahavishnu
path: docs/plans/2026-11-28-fleet-python-3.15-rollout.md
status: active
recommended_order: 1
bundle_id: py315-fleet-upgrade
execution_surface: pool    # from the live registry, not an invented enum
score: 0.875               # computed from rules — served, never rendered
confidence: 0.86           # computed from rules — served, never rendered
confidence_basis: rule      # rule | model | mixed
priority_class: high       # critical | high | medium | low — the band
pending_blockers: 1        # pending blockers the plan waits on
reason: "Blocked only by REQ-FLEETPY315-002, which is satisfied; shares the
          wheel-availability dependency with one sibling plan."
signals:
  verified: [blocks_on, requirements, repo]
  advisory: [named_files]
do_not_auto_route: true    # advisory-only in v1, so this is a hint, not a gate
```

**Which of these the document publishes.** The rendered
`docs/plans/EXECUTION_INDEX.md` publishes `priority_class` (as **Class**) and
`pending_blockers` (as **Blockers**) and **neither `score` nor
`confidence`**. Both numbers are functions of rules, not measurements, and a
column of them in a table reads as a ranking of importance whatever a legend
says about them — the 2026-11-29 audit recorded exactly that (46 ranked rows,
five distinct Score values, Confidence `1.000` on 45 of them) and closed it as
a disclosure rather than a defect.

The **served envelope keeps both**. `mahavishnu_plan_execution` returns
`score` and `confidence` alongside the two new fields: an envelope field is a
contract, and dropping one breaks every consumer that already reads it. This
is a field addition, never a rename or a removal.

### Bundle

```yaml
bundle_id: py315-fleet-upgrade
purpose: "Align the Python 3.15 migration with the requirement-stamping cleanup"
plans: [2026-11-28-fleet-python-3.15-rollout, 2026-11-22-cross-repo-requirement-stamping]
shared_reasons:            # each names its provenance
  - {reason: "same sibling repositories", provenance: verified}
  - {reason: "same validation target", provenance: verified}
recommended_surface: pool
confidence: 0.79           # computed from rules — served on the envelope, never rendered
```

## Bundling rules

Bundle when the work shares a **verified** signal:

- the same files
- the same repository boundary
- the same validation target
- the same release or rollout dependency
- the same blocker chain
- the same execution surface

Do not bundle merely because two plans are both open. A bundle is a
coordination saving, not a cosmetic grouping.

## Execution-surface guidance

| Surface | Use when |
|---|---|
| **Vishnu pool / worker** | actual execution: multi-file, cross-repo, test-heavy, retry-sensitive, observability-sensitive |
| **Durable engine** | long-lived orchestration rather than a bounded task |
| **Skill / agent** | analysis and decomposition, not execution: plan splitting, dependency analysis, ranking explanation, bundle proposal, review prep |
| **MCP tool** | live facts rather than judgement: current repo state, audit results, index data, verification, health |

## Operational flow

1. Read open plans (per the inclusion table).
2. Normalise plan facts, each tagged verified or advisory.
3. Derive dependencies, blocker states, and shared verified signals.
4. Build candidate bundles from verified signals only.
5. Apply deterministic gates (L2a).
6. Optionally arbitrate residual ties (L2b), off by default.
7. Emit the advisory index.
8. The workflow creator consumes it.

## Failure and stability policy

- **Model unavailable** → L2a's output stands. No step yields nothing.
- **Idempotence** → the deterministic part is a pure function of the corpus.
  Only tie-breaks are model-arbitrated, so an unchanged corpus with no ties is
  byte-stable. A tie-broken result carries `confidence_basis: model` so a
  consumer can tell.
- **Confidence semantics** → `confidence` is the probability that the
  dependency conditions for the recommendation are satisfied, not a quality
  score of the plan. It is accompanied by `confidence_basis` and by the signals
  that produced it. It does **not** encode operator authorization, an explicit
  hold, release timing, or implementation readiness; a `1.000` row can still
  be held by the operator, and a reader must check the plan before starting.
  It is served on the payload and is **not rendered** — see "Which of these the
  document publishes" above.
- **Readiness dimensions** → the execution index keeps five questions
  separate instead of compressing them into one number: dependency readiness
  (`Blockers` and `Reason`; `confidence` is served, not rendered), implementation readiness (`Status`, which is
  lifecycle stage, not a readiness verdict), operator authorization
  (`Authorization`, from verified `execution_hold` / `authorization`
  frontmatter), repository availability, and operational/deployment
  readiness. The last two are not asserted by the tracked index because it
  reads no machine state. A hold is reported in the `Authorization` column
  and never lowers dependency confidence; an unspecified declaration is not
  a grant.
- **Untrusted content** → plan prose is steerable content. The boundary is
  drawn at L2 ingress: only verified facts may drive gates or bundles, and
  advisory facts are labelled as such in the output. `do_not_auto_route` is a
  hint in an advisory-only v1; the real control is that nothing routes.
- **MCP exposure** → if this is ever exposed as a tool, the repo's binding
  discipline applies: `/health` aggregates per-feed state and returns 503 when
  degraded; the feed signals `feed.entities_count`,
  `feed.last_updated_timestamp`, `feed.errors_total`, `cycles_total`; and
  every registered tool needs an integration test asserting non-empty results.
  `plan_index` already exposes exactly those counters — copy that pattern.

## Cross-repo gaps

No cross-repo plan registry exists. `plan_index` is strictly single-repo
(`mahavishnu/mcp/lifecycle.py:216` resolves the root from `Path.cwd()`), and
the store's key namespace (`plan_index/{plan_id}`, `…/status/…`,
`…/topic/…`) has no repo dimension. Three bounded pieces of work:

1. **Discovery** — loop over `settings/ecosystem.yaml` repos, feeding
   `discover_records()` per repo, reusing `audit_requirements.py`'s sibling
   resolution.
2. **Key partitioning and filtering** — add the repo dimension, and filter by
   repo in the read methods and MCP tools.
3. **Production wiring** — pass the ecosystem manifest instead of `Path.cwd()`.

Also to reconcile: Crackerjack and Oneiric each run their own single-root
index generators. Oneiric's `oneiric/plan_index/render.py` is a "verbatim
port" of mahavishnu's script and its CLI is invoked by nobody. There is one
live renderer (`crackerjack.tools.plan_index_sync`) and two copies. That is the
same "one renderer, one output" lesson `mcp-common/scripts/regenerate_plan_index.py`
already records, and it is worth resolving separately.

**Akosha is not part of this contract.** It indexes code and OTel traces; it
has no plan-lifecycle capability. It is a reasonable *source* for deriving
symbol overlap, not a decision surface. **mcp-common** owns none of it.

## Approaches considered

### 1. Flat registry

A table of open plans with metadata, no ranking.

*Trade-off:* cheap to build, but leaves the creator to infer order and bundling.
Lists work; does not help schedule it.

### 2. Rules-only scorer

Deterministic scoring over blockers, dependencies, age, and shared files.

*Trade-off:* transparent and easy to test, but brittle when policy must break
ties or balance ambiguous cases.

### 3. Hybrid — deterministic policy in-repo, model arbitration optional

Extend the existing read model, extend the existing ranker, and make
model arbitration an optional, gated tie-break.

*Trade-off:* two moving parts instead of one, but it uses machinery that
already exists, keeps the index honest, and gives the workflow creator a
recommendation it can act on without hiding policy.

**Chosen.** It matches where the fleet actually is, and it is the only option
that does not build a fourth ranking path.

## What is left to the builder

- write the inclusion table as an explicit `status × role × kind` function
- extend `PlanRecord` additively; keep the repo-scoped id
- extend `task_ordering.py` from `Task` to plan records
- implement the blocker tri-state, including a loud broken-link check
- decide the `confidence` definition and write it down
- decide the first consumer: a CLI, a workflow, or both
- define the first validation set for "good ordering" and "good bundles"

## Follow-up hooks these reviews surfaced

- **One line, high value — DONE.** `blocks_on:` was added to
  `docs/plans/2026-11-19-fleet-standardisation.md` pointing at
  `docs/plans/2026-11-22-fleet-green-baseline-repair.md`, so the deferral
  recorded in prose is visible to the machine-readable layer. It is at
  lines 9–10 of that file. (The plan's Task 10 therefore **verifies** the
  declaration rather than adding it — adding it a second time would put a
  duplicate YAML key in the frontmatter.)
- **Extend the schema** with the corpus inclusion table and a `provenance`
  convention for derived facts — in both copies of the schema.
- **Test:** assert the inclusion table covers every `status × role × kind`
  combination present in the corpus (including the unfilled
  `<built|wired|adopted>` placeholder, which should fail until fixed); assert
  a plan whose `blocks_on` target does not exist is tri-stated rather than
  treated as unblocked; assert only verified facts may appear in a bundle.
- **Tooling:** extend `scripts/verify_plan_blocks.py` into a fleet-wide
  `blocks_on` link checker that fails loudly on broken targets.
- **ADR** for the advisory ranking read model, and a note on the
  decision-adapter plan recording that a second model-assisted decision surface
  was proposed and the gate controls it must carry.

## Review record

Two independent reviews ran against the first draft of this document.

**Architecture council — CONDITIONAL APPROVE, revise before implementation.**
Held up: the facts → decision → consumer decomposition; the non-goals and
anti-goals; advisory-only as a first move; the ordering of deterministic gates
before model arbitration. Required changes: the Oneiric placement, the
duplicate fact layer, missing provenance typing, an under-specified blocker
gate, an incorrect corpus filter, and unspecified failure modes.

**Oneiric-fit review — does-not-fit as written.** Required: a three-way split
rather than a two-way one; the fact layer in `mahavishnu/plan_index/`; the
policy layer beside `core/conductor.py`; the `decision` category used only for
tie-breaks and only once it exists; execution-surface values from Mahavishnu's
live registries; and acknowledging that the "workflow creator" is not yet a
defined component.

Both reviews independently found that the Oneiric `decision/` category does
not exist and that its reserved contract is a scoring provider rather than a
policy engine. Both also found `mahavishnu/plan_index/` to be the existing
fact layer. The second review additionally surfaced the unwired
`core/task_ordering.py` ranker, which this revision adopts as the canonical
ranking core.
