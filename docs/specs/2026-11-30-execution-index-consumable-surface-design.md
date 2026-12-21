---
status: complete
role: canonical
kind: spec
date: 2026-11-30
last_reviewed: 2026-12-06
superseded_by:
blocks_on: []
topic: execution-index
title: "Execution Index — consumable surface, callable surface, and corpus scope"
related:
  - docs/plans/.archive/2026-11-23-execution-index.md
  - docs/specs/2026-11-23-execution-index-design.md
  - docs/audit-inventory/2026-11-29-execution-index-audit.md
  - docs/decisions/2026-11-29-execution-index-gate-enforcement.md
---

# Execution Index — consumable surface, callable surface, and corpus scope

## Intent and the why

The execution index shipped on 2026-11-23 (12 tasks, 13/13 requirements) and
was remediated after a five-reviewer audit on 2026-11-29. It ranks the open
plan corpus, groups plans into bundles, and is enforced on the merge path by
`check_execution_index_current()`. The subsystem works.

Three things are still missing, and they are what this design closes:

1. **No row names a surface.** Every row ends in "no live pool entry
   matches this plan's topic", and every Confidence is capped at 0.500. The
   index tells you *what to do next* but cannot say *what kind of thing
   doing it needs*.
2. **The ranked result is not callable.** `mahavishnu plan` has
   `list`/`show`/`vitals`/`search`/`purge`, all backed by `plan_index` — the
   fact store. Nothing in `mahavishnu/` imports `plan_execution_index` except
   the merge gate. The "workflow creator" the original design names has to
   read a markdown file.
3. **The corpus is narrower than the sibling index's.** `PLAN_INDEX.md`
   carries a `### Feature Tracking` section alongside `### Plans & Specifications`; `EXECUTION_INDEX.md` covers only the latter two. Two
   indexes over the same repository disagree about what is live.

The why behind all three: an advisory index earns its keep when something
*acts* on it. Today the artifact is well-made and inert. This design makes
it consumable — by an agent that will do the work, and by you at a terminal.

## Goals, non-goals, anti-goals

**Goals.**

- The ranking states a *requirement* the reader can act on, for every row,
  with no confidence penalty for anything the index cannot know.
- A caller can obtain the ranked result as data — from an agent session or
  from a terminal — through one implementation.
- The tracked document becomes a pure function of the corpus and the rules,
  with no live registry in its render path.
- The execution index ranks the same live stores the plan index's registry
  lists.
- Every row remains traceable to the document it came from and to the rule
  that placed it.

**Non-goals.**

- Dispatching. Nothing here starts a pool, a workflow, or a task.
- A new frontmatter key. This design adds no field to any document schema.
- Replacing `plan_index`, `TaskOrderer`, or the plan index's own corpus.
- Fleet-wide multi-repo ranking beyond what `--all-repos` already does.

**Anti-goals.**

- A column that names a live registry entry by lexical match. That is what
  was removed on 2026-11-29 and it should stay removed.
- A `Confidence` that is a constant. The audit's finding #3 stays fixed.
- A corpus widening that ranks documents the schema says are not work items.
- A permanently-empty column. An unused column is the "documented but not
  wired" pattern this repo has a decision record against.

## Constraints

- **The index stays advisory.** The original design recorded that it "remains
  advisory and does not auto-dispatch or replace plan files as the source of
  truth". A callable surface does not change that: it hands a *recommendation*
  to whoever acts, and the acting is a separate, explicit step.
- **The tracked document must stay a pure function of the corpus.** The
  audit's findings #9 and #14 fixed machine-dependence; the merge gate
  compares bytes. Removing the live registries from the render path is the
  remaining half of that fix.
- **The gate must not be bypassable.** `check_execution_index_current()` runs
  the *trusted* generator against the candidate tree and is not skipped by
  `--no-crackerjack`. A callable surface that disagrees with the tracked
  document would break that guarantee.
- **Fail loudly on the corpus, disclose the rest.** A malformed document
  exits 2 naming the file; a document out of scope is counted with a reason.
- **One source of truth per fact.** The scope table owns the status and role
  vocabularies; the corpus feed reports what it read; the renderer renders.
  The ranking reads the *mapped* lifecycle value the scope table produced,
  never a raw foreign vocabulary.

## Approaches considered

### Decision 1 — who decides where a plan runs

| Approach | What it trades off | Outcome |
|---|---|---|
| **A. The caller decides** | The index states a requirement; the actor picks the entry. Loses the "which pool" answer; gains a column that is always populated and a Confidence that means something. | **Chosen** |
| B. The plan decides | New `surface:` frontmatter key. Requires a schema addition, a migration of every open plan, and a permanent obligation on every future plan — plus a failure mode for a name that goes stale. | Rejected |
| C. Both, plan overrides caller | A's semantics plus B's key. The most capable and the most work: schema, migration, validation, and a second failure mode. | Rejected for now |

The decisive evidence: the topic vocabulary (231 distinct values:
`convergence-control-plane`, `routing-composition`, `observability`,
`mcp-design`, …) and the surface catalogue (43 skill names, 6 pool types,
180 MCP tool names) are **orthogonal**. A substring match between them cannot
succeed, and tuning cannot fix it. Deriving from plan bodies was measured
and rejected: `pi` appears in 94 of 94 documents, `mahavishnu` in 90, `jot`
in 15 — the repository's own name swamps the signal, and the token-boundary
rule that fixed the "eval inside trieval" bug does not help, because "pi"
matches at position 0 of "pipeline".

**Consequence of choosing A.** If the index no longer names a registry
entry, the catalogue that would have supplied one has no consumer. The
catalogue therefore leaves the render path entirely — see Part 1.

### Decision 2 — how far the callable surface goes

| Approach | What it trades off | Outcome |
|---|---|---|
| **A. Advisory MCP tool + CLI, one implementation** | Two surfaces to maintain a shared core; the MCP tool is what an agent can consume, the CLI is what you can read. | **Chosen** |
| B. Advisory, MCP tool only | One surface. But then the ranked result is only reachable by asking an agent or opening the markdown — the gap this design exists to close, half-open. | Rejected |
| C. Dispatching | The tool hands a plan to a pool or workflow. Turns an advisory index into a control plane with real blast radius; needs a consent boundary and its own decision record. | Rejected |

### Decision 3 — corpus scope

| Approach | What it trades off | Outcome |
|---|---|---|
| **A. Add the feature-tracking store; keep the kind table as the schema defines it** | Four more rows, and a new branch in the requirement rule for rows that come from a feature record rather than a plan. | **Chosen** |
| B. Add `kind: audit` as well | Adds **zero** rows today (both audit documents are `status: complete` and excluded by status first), and contradicts the schema: `kind: audit` is defined as "an audit, analysis, or retrospective report. Describes work that has already happened; the document itself is not a work item." | Rejected |
| C. Keep the corpus narrow | Zero work. But `PLAN_INDEX.md` lists the feature-tracking store as live, so the two indexes disagree about what is live work. | Rejected |

**Correction to the estimate given in conversation.** The corpus widening was
described as "+2 `kind: audit` documents, +6 feature-tracking, 33 → 41".
Measured against the tree: `kind: audit` adds **0** rows, and feature-tracking
adds **4**, not 6 — `dispatch-to-pool` carries `role: superseded` and
`cloud-worker-decision` carries `role: decision`, so both are out of scope
before status is considered.

## The design

### Part 1 — the index states a requirement; the caller decides

The Surface column stops trying to name a registry entry and starts naming
the **shape of the work**. A second column, **Needs**, states the capability
the reader must supply.

```
Surface        cross-repo orchestration
Needs          5-repo coordination + pool routing
Class          high
Blockers       1
```

> **Superseded in part.** This design's Confidence column no longer reaches
> the rendered document. Phase B6 of
> `docs/plans/2026-12-11-pax-main-harness-and-review-economics.md` removed
> the **Score** and **Confidence** columns and publishes **Class** and
> **Blockers** in their place; the confidence rule below still holds and
> still feeds the served envelope, which keeps `score` and `confidence` and
> gains `priority_class` and `pending_blockers` alongside them.

**The requirement rule.** The decision table already exists in
`recommend_surface()`; it changes what it returns rather than how it decides.
The feature branch is evaluated **first** — a feature record has no
`requirements:` and no `topic:`, so a top-to-bottom implementation would land
it on the "analysis" branch.

| Order | Condition | Surface | Needs |
|---|---|---|---|
| 1 | from the feature-tracking store | feature completion | see the feature table below |
| 2 | `role == "umbrella"` | umbrella workflow | durable workflow spanning the child plans |
| 3 | no `requirements:` | analysis | analysis or decomposition before implementation |
| 4 | requirements span 2+ repos | cross-repo orchestration | N-repo coordination + pool routing |
| 5 | otherwise | single-repo implementation | local worker + repo checkout |

**The feature rows.** A feature record's status is on a foreign axis, so the
rule reads the *mapped* lifecycle value the scope table produced.

| Feature-tracking status | Mapped lifecycle | Surface | Needs |
|---|---|---|---|
| `built` | partial | feature completion | complete the wiring and reach adoption |
| `deferred` | draft | feature completion | reconsider the deferral, then implement |

The `deferred` wording is deliberate. A feature record's `deferred` means
deferred **by choice**, not blocked: `2026-07-11-ultracode-tier2-parking-lot`
says so in its own text — *"None — these are deliberately deferred, not
blocked"* — and carries reconsideration triggers instead of a dependency.
A Needs string that said "resolve the named dependency" would state
something false about two of the four new rows.

**Discriminator: the store, not the raw status.** The rule must know that a
row came from the feature-tracking store. `PlanFacts` carries no provenance
field today, so this design adds one: `facts.store`, derived from the
document's path. Discriminating on the *raw* status instead
(`built`/`wired`/`adopted`/`deferred`) would conflate "which store" with
"which vocabulary", and a plan could legitimately carry `status: built`
without being a feature record.

**Priority follows the mapped status.** `derive_priority()` compares
`facts.status == "partial"`, and `facts_from_record()` deliberately keeps the
**raw** status. Left alone, all four feature rows would score LOW — a
`built` feature is `partial` on the lifecycle axis and belongs in the HIGH
band ("finish what was started"). The ranking must read the mapped value.
This is the constraint "one source of truth per fact, and it owns its
vocabulary" applied to the ranker: the scope table owns the vocabulary, so
the ranker reads what the scope table produced.

**Confidence.** Confidence answers "is this recommendation actionable?" —
the ranking and the requirement, not the surface. It is `1.0` halved once
per pending blocker. The surface-naming factor is gone, because the
requirement is always stated. A plan blocked by two pending plans serves
`0.250`; an unblocked plan serves `1.000`. Both are served on the envelope,
not published in the rendered document, which carries no confidence at all.
The audit's finding #3 (a constant `1.00`) stays fixed, and today's uniform
`0.500` disappears because it was an artefact of the unnameable surface, not
of the ranking.

**The surface catalogue leaves the render path.** `build_surface_catalog()`
and its three readers (`_read_pools`, `_read_skills`, `_read_tools`) are
deleted, along with `SurfaceCatalog`, `SurfaceRecommendation.detail` and
`.confident`, the `surface_unconfident` signal, and the "surface not named"
note in the Confidence cell. Nothing can reach a rendered cell or the JSON
payload from a catalogue read once the index no longer names an entry, and a
computed-but-unused public symbol is exactly what `scripts/audit_orphans.py`
exists to flag.

Deleting it is also the fix the code itself asks for. `merge_to_main.py`
protects the generator's inputs and says why:

> *"Two content inputs are deliberately not in the set, because they are data
> rather than rules: the pool registry and the skills catalogue. […] That is
> the machine-dependence the 2026-11-29 audit records as finding #9, and it
> is a reason to fix that finding, not to widen this set."*

`mcp/tool_versions.py` is in that protected set **only** because the
catalogue reads `TOOL_VERSIONS`. Removing the catalogue removes that
dependency, which has two consequences:

- the tracked document stops depending on the live pool registry or the
  skills directory, so it is a pure function of the corpus and the rules;
- `mcp/tool_versions.py` leaves `GENERATOR_INPUT_FILES`, so the gate no
  longer refuses to referee a branch that registers a new MCP tool — which
  is what Part 2 needs (see "The landing" below).

**No `Runs on` column.** The earlier draft of this design reserved one for a
future declared surface. With the catalogue gone nothing could populate it,
and a permanently-empty column is the "documented but not wired" pattern.
The column is not added. If a future design introduces a declared surface,
it introduces the column with it.

**What changes in the code.**

- `surfaces.py` — the module shrinks to the requirement rule. `ExecutionSurface`
  gains the shape vocabulary (`cross-repo orchestration`,
  `single-repo implementation`, `analysis`, `umbrella workflow`,
  `feature completion`).
- `facts.py` — `PlanFacts` gains `store`.
- `ranking.py` — `derive_priority()` reads the mapped lifecycle value;
  Confidence becomes `0.5 ** pending_blockers`.
- `render.py` — the table becomes Surface / Needs / Score / Confidence /
  Reason / Signals, and the legend is rewritten to say what each column is.
  The legend is load-bearing: the current one is what makes a rule-based
  Score readable, and the new one must do the same for the requirement.
  **Superseded by Phase B6**: the rendered table is now Surface / Needs /
  Bundle / Class / Blockers / Reason / Signals. Score and Confidence are
  served on the envelope and published in no table, and the legend says so
  rather than explaining a number that is not a measurement.

**The Reason column** keeps its current job — it names the plans a row waits
on — and its contract stays "one line a human can repeat".

### Part 2 — a callable surface

**One implementation, two callers.** The core is a function that builds the
index and returns it as structured data; the generator renders it to
markdown, the MCP tool returns it as JSON, and the CLI prints it.

```
mahavishnu/plan_execution_index/
    api.py          build_execution_index() -> ExecutionIndexResult
```

`ExecutionIndexResult` carries: `corpus` (the corpus state, below),
`summary` (counts by exclusion reason), `ranked` (the rows: order, path,
title, status, surface, needs, score, confidence, priority_class,
pending_blockers, reason, signals, bundle), and `bundles`. The generator
becomes a caller of `build_execution_index()` rather than the thing that knows
how to build it, so the tracked document and the callable result cannot
drift. **Phase B6 added `priority_class` and `pending_blockers` to the row;
`score` and `confidence` stay, because the envelope is a contract and
dropping a field breaks every consumer that reads it.** The rendered document
publishes the two new fields and neither of the two numbers.

**MCP tool.**

```
mcp__mahavishnu__mahavishnu_plan_execution(
    limit: int = 10,
    bundle: str | None = None,
    needs: str | None = None,
    status: str | None = None,
    user_id: str | None = None,
) -> {corpus: {...}, summary: {...}, ranked: [...], bundles: [...]}
```

- Registered in `mahavishnu/mcp/tools/plan_tools.py` alongside the existing
  five, because it answers the same question family and shares the
  `READ_PLAN_INDEX` permission (`Permission.READ_PLAN_INDEX` already
  exists — no new permission is needed).
- Gated by `require_mcp_auth` with
  `required_permission=Permission.READ_PLAN_INDEX`, exactly as the sibling
  tools are. `require_mcp_auth` forwards **all** kwargs to the wrapped
  function, so the tool must accept a trailing `user_id: str | None = None`
  or an authenticated call raises `TypeError`.
- **The corpus is the tracked corpus.** The tool walks with
  `tracked_only=True`, threaded as an explicit parameter — `discover_records`
  defaults to the filesystem because the *sibling* plan index deliberately
  matches the filesystem, and defaulting this call differently would make
  the tool's ranking include untracked drafts the tracked document does not.
- **The corpus root is injected**, the way the sibling plan tools get their
  `store_provider` injected. `resolve_project_root()` with no argument
  resolves from `Path.cwd()`, which is not the checkout whenever the server's
  cwd differs; an injected root makes the tool testable without `chdir` or
  environment fiddling.
- **Advisory.** The tool dispatches nothing. It returns what to do next,
  what blocks it, what it needs, and which bundle it belongs to.

**Corpus state.** There are three distinguishable states and the payload
must not conflate them:

| State | `corpus.available` | `corpus.reason` |
|---|---|---|
| the root does not resolve | false | "repository root not found" |
| the root resolves but git cannot answer | false | "git could not list the tracked corpus" |
| the corpus is genuinely empty | true | "" |

The middle state is the trap: `discover_records` logs an error and returns
an empty corpus when git cannot answer, which is indistinguishable from
"there are no open plans" unless the reason travels with it. An empty
ranking and "no corpus" are different answers and must not look alike.

**Consistency requirement.** The MCP tool and the CLI must return the same
ranking as the tracked document for the same corpus. Two tests, because they
are different guarantees:

1. **Document equality** — call `build_execution_index()` and
   `render_markdown()` directly and compare the rendered bytes with the
   tracked file, **with the two date fields normalised**. The tracked
   document embeds the generation date, so a tool that re-derives at call
   time renders *today's* date; a literal byte comparison passes on the
   generation day and fails the next. The repo already has the answer:
   `--check` compares `_normalize_dates(...)`, and the existing generator
   test compares normalised forms.
2. **Tool equality** — assert the tool's rows equal `build_execution_index()`'s
   rows for the same filters. The tool's default `limit` is 10, so it can
   never render the whole document; the full-document guarantee belongs to
   test 1 and the tool gets a row-equality test.

**CLI.**

```
mahavishnu plan execution [--limit N] [--bundle ID] [--needs TEXT]
                           [--status STATUS] [--json|--markdown]
```

Thin wrapper over the same `build_execution_index()`. Default output is
markdown (the same text as the tracked document, restricted to the filtered
rows); `--json` is the machine-readable form the MCP tool returns.

`mahavishnu plan execution --help` is the discoverability surface for you;
the MCP tool is the discoverability surface for the fleet.

### Part 3 — corpus scope

**The store set becomes three.** `docs/plans/`, `docs/specs/`, and
`docs/feature-tracking/`.

`CORPUS_DIRECTORIES` in `scope.py` already *declares* the corpus and today
is only used for disclosure — the walk itself is hard-coded in
`plan_index/cron_core.py` as `("plans", "specs")` and in `_CORPUS_PATHSPECS`.
This design makes the declaration load-bearing: the execution index's
generator passes its corpus directories to the walker, and the same tuple
drives the disclosure line and the tracked-path filter. The scope statement
can no longer describe a corpus the walk does not read — which is the class
of drift the audit found ("the reader cannot distinguish 'all the open work'
from 'a filtered subset'").

`discover_records()` gains a `corpus_dirs` parameter, defaulting to the
current `("plans", "specs")`, so the plan index's corpus is unchanged and
its `audit_plan_index.py` check still means what it means. The parameter is
threaded, not the constant widened: `_CORPUS_PATHSPECS` is shared with the
plan index's Phase B upsert (`scripts/regenerate_plan_index.py`) and with
`audit_plan_index.py`'s path-consistency check.

**Three spellings of the corpus tuple exist today** and each needs its own
form — the walk uses bare names under `docs/` (`("plans", "specs")`), the git
pathspec uses repo-relative paths (`("docs/plans", "docs/specs")`), and the
disclosure uses trailing-slash paths (`("docs/plans/", "docs/specs/")`).
Git accepts `docs/plans` and `docs/plans/` alike; only the walk-versus-
pathspec mismatch needs deciding. The design keeps them distinct and
explicit rather than pretending one spelling serves all three.

`scope_summary_lines` reads the module constant directly, so it needs a
parameter too, and `tests/unit/plan_index/test_cron_core.py` — which asserts
`CORPUS_DIRECTORIES == set(_CORPUS_PATHSPECS)` — must be rewritten when the
constant becomes a three-tuple while the pathspec stays at two.

**The kind table stays as the schema defines it.** `IN_SCOPE_KINDS` remains
`{plan, spec}`. `kind: audit` is not added: the schema defines an audit as
a document that "describes work that has already happened; the document
itself is not a work item", and the execution index ranks work items. Both
audit documents in the corpus are `status: complete` and already excluded.
The live implementation plan the audit flagged — the pydantic-ai adoption
plan — was retyped `kind: plan` on 2026-11-30 and is already ranked. The
defect was a mis-typed plan, not a missing kind.

**One corpus fix is required first, and it is two keys, not one.**
`docs/feature-tracking/TEMPLATE.md` carries `status: <built|wired|adopted>`
— the unfilled placeholder. Under the widened corpus that is
`NEEDS_EVIDENCE`, and `scope_or_raise()` raises, so the generator exits 2
and the whole index fails to build.

Adding `kind: template` alone does **not** fix it. `scope_outcome()` checks
in a fixed order — **status → role → kind** — and the placeholder status is
unresolvable, so the document returns `NEEDS_EVIDENCE` at the *first* check
and never reaches the kind check. The plan store's own `TEMPLATE.md` gets
excluded by kind only because its status is `active`, which resolves. The
feature-tracking template needs **both**: a resolvable status and
`kind: template`. Then it is excluded by kind, like its sibling.

**The measured result.** With that fix, and with this design document itself
in the corpus:

| | Before | After |
|---|---|---|
| Corpus documents | 94 | 119 |
| Ranked | 33 | 38 |
| Excluded | 61 | 81 |
| — closed status | 55 | 72 |
| — role out of scope | 1 | 3 |
| — kind out of scope | 5 | 6 |
| Needs evidence | 0 | 0 |

`summarize_scope` counts `excluded` as the three exclusion reasons and
reports `needs_evidence` separately, so the two never overlap: 38 + 81 + 0 =
119\.

The 4 new rows: `2026-07-11-ultracode-tier2-parking-lot` (deferred),
`2026-08-10-m-webhook-durable` (built), `2026-09-10-tier2-math-deferred`
(deferred), `scapy-mcp-enrichment` (built).

**A known consequence.** A feature row and the plan that implements it can
both appear in the ranking — for example, `m-webhook-durable` and the
task-workflow-backlink plan. The index does not merge them: they are
different documents with different owners. The bundle mechanism does not
help here either — the three bundle ids and their membership are **unchanged**
by the corpus widening, so the four feature rows land in **no bundle**. If a
future review finds that duplication noisy, the fix is a cross-store
`blocks_on` edge, not a merge in the renderer.

## The landing

The merge gate refuses to referee a branch that changes the generator's
inputs. The comparison is byte-wise between the trusted tree's copy and the
candidate tree's copy of each input — *"would the two generators render the
same document?"* — so a branch carrying a generator change is refused with
the remedy named in
`docs/decisions/2026-11-29-execution-index-gate-enforcement.md` §1b:
**"land the generator change on the target branch first, then rebase."**

Parts 1, 2 and 3 change files in that protected set, so this delivery has
what the decision record calls *"one extra landing step"*:

1. **The implementation** lands on a branch carrying the code, the widened
   corpus and the regenerated index. The pipeline refuses to merge it, by
   design: the trusted generator and the candidate's generator are not the
   same program, and the comparison would be between two different
   questions.
2. **The operator lands the generator change on `main`**, by a path that does
   not run the pipeline's stage 3. `main` is self-consistent afterwards,
   because the branch carries the index regenerated under the new rules.

There is no separate "artifact-only" stage: the branch's index is already
regenerated under the new rules, so landing the branch keeps `main`
consistent. Subsequent branches merge normally, because the trusted tree's
generator now equals the candidate's.

Part 2 does not add its own landing step. Registering the new MCP tool
edits `mahavishnu/mcp/tool_versions.py`, which is in the protected set
**only** because the surface catalogue reads `TOOL_VERSIONS`. Removing the
catalogue takes that file out of the set, so the tool registration lands
with the code.

**This is the one step that needs the operator.** The pipeline cannot
referee a change to its own referee; that is what the extra landing step
is for.

A second, smaller effect of removing the catalogue: the generator's import
graph loses `mahavishnu.pools` (pulled in by `surfaces.py` for the pool
registry). The decision record measured the merge check at roughly ten to
fifteen seconds and attributed about seven of them to that chain; with the
catalogue gone, `python scripts/regenerate_execution_index.py --check`
measures **1.8 s** on this machine, and the check no longer pulls `fastmcp`
in either.

## Integration contract

| Field | Value |
|---|---|
| **Triggered from** | The merge pipeline (`check_execution_index_current`), an agent calling `mahavishnu_plan_execution`, or `mahavishnu plan execution`. |
| **Returns to / updates** | The tracked document `docs/plans/EXECUTION_INDEX.md` (regenerated); the tool's JSON result; the CLI's stdout. |
| **Demonstrable by** | `python scripts/regenerate_execution_index.py --check` exits 0; `mahavishnu plan execution --limit 3` prints three ranked rows, each with a Surface and a Needs; `mahavishnu_plan_execution(limit=3)` returns the same three rows as JSON; the document rendered from `build_execution_index()` is byte-identical to the tracked file after date normalisation. |
| **Rollback signal** | The merge gate reports the index is stale and cannot regenerate; a payload row's `confidence` returns to a constant; a feature row ranks with a Needs that describes analysis for work that is already built. |
| **Observability added** | The generator's exclusion summary already prints the reason counts; the widened corpus adds the feature-tracking counts to it. The MCP tool returns the same summary plus the corpus state in its payload, so a caller can see what was excluded and why without reading the document. |

## Verification

1. `python scripts/regenerate_execution_index.py --check` → exit 0.
2. `python scripts/regenerate_plan_index.py --check` → exit 0 (the plan
   index's corpus is unchanged).
3. `python scripts/audit_plan_index.py` → paths consistent.
4. `pytest tests/unit/plan_execution_index/ tests/unit/plan_index/ tests/integration/test_ci_gates.py` → green.
5. `pytest tests/integration/test_mahavishnu_plan_execution_e2e.py` → green
   (required by `scripts/audit_mcp_tool_e2e.py`, which treats a registered
   tool with no e2e test as a new gap).
6. `python scripts/check_mcp_tool_surface.py` → no drift. The new tool name
   must be in `mahavishnu/mcp/tool_versions.py` **and** in
   `tests/fixtures/mcp_surface/tools_list.json`; the checker reports drift in
   both directions.
7. **The corpus invariant, not a hard-coded count**: `included + excluded + needs_evidence == total`, and every ranked row has a non-empty Surface
   and a non-empty Needs, and no row's payload `confidence` is below 1.000
   without a pending blocker. A fixed number would be wrong the moment another
   plan lands — including this design document, which is already one. The
   rendered document carries no Score or Confidence column at all (Phase B6);
   its only number per row is the pending-blocker count.

## Rollback

Three separable pieces:

- **Part 1** (semantics and the catalogue's removal) is a renderer, ranking
  and facts change. Roll back by reverting `render.py`, `ranking.py`,
  `facts.py` and `surfaces.py`; the corpus is unaffected. Note that
  restoring the catalogue also restores `tool_versions.py` to
  `GENERATOR_INPUT_FILES`.
- **Part 2** (callable surface) is additive. Removing `api.py` and the tool
  registration returns the system to its current shape; the tracked document
  is unaffected.
- **Part 3** (corpus) is a scope change. Reverting `CORPUS_DIRECTORIES` and
  the `corpus_dirs` parameter returns the corpus to its current scope. The
  two-key template fix is harmless either way and should stay.

## Implementation traps

Each of these is cheap to get wrong and expensive to find late.

- **Async.** The tool is `async def`, but the corpus walk forks git three
  ways (`git ls-files`, `git rev-parse`, `git remote get-url`) and reads
  files synchronously. The repo rule is that all I/O in the orchestration
  layer is async — use `loop.run_in_executor`.
- **`user_id`.** `require_mcp_auth` forwards all kwargs to the wrapped
  function; without the trailing `user_id` parameter an authenticated call
  raises `TypeError`.
- **`render_markdown`'s signature.** It takes `ExecutionIndex` +
  `ScopeSummary` today. The result must expose the index and the summary so
  the existing signature keeps working, or the signature changes
  deliberately — not accidentally, and not in a way that breaks the
  generator.
- **Do not widen `_CORPUS_PATHSPECS` in place.** It is shared with the plan
  index's Phase B upsert and with `audit_plan_index.py`.
- **`scope_summary_lines`** reads the module constant; it needs a parameter.
- **The auth-gate test's `TOOL_NAMES`** tuple should gain the new tool, or
  the gate keeps covering only the old five — its own docstring says "all
  five tools".
- **`scripts/audit_orphans.py`** is a baselined gate on recently-added
  symbols with no callers; `api.py` needs a caller (the generator, the tool
  and the CLI are three).

## What is left to the builder

- The exact wording of the Surface and Needs vocabulary is a builder's call
  within the constraint that every value is a phrase a reader can repeat and
  every Needs names a capability.
- Whether `api.py` returns dataclasses or plain dicts, given the repo's
  "no Any" rule and the existing `PlanRecordDict` TypedDict convention.
- The MCP tool's registration file: alongside the existing five in
  `plan_tools.py`, or a new `plan_execution_tools.py`. Follow whichever
  keeps `server_core.py`'s registration list coherent.
- The CLI's default output format and whether `--markdown` should be the
  default or `--json`.
