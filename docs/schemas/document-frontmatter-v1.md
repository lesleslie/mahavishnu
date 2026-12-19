# Document Frontmatter Schema v1

**Date:** 2026-07-16
**Status:** accepted
**Source plan:** 2026-07-16-plan-lifecycle-unification.md

## Goal

This schema unifies the eight ad-hoc status conventions currently scattered across Mahavishnu's six documentation stores — `docs/decisions/`, `docs/followups/`, `docs/adr/`, `docs/specs/`, `docs/plans/`, and `docs/plans/` — into a single YAML frontmatter contract. After migration, agents greping for `status:` reach one source of truth, `PLAN_INDEX.md` is regenerated mechanically, and `superseded_by` / `blocks_on` are machine-readable rather than buried in prose. The contract covers 178 in-scope files and is intentionally small: eight keys plus a two-enum vocabulary.

## Vocabulary — Lifecycle

Five values, applied to the `status` field. A file carries exactly one lifecycle value.

- **`draft`** — In preparation; not yet approved for implementation or adoption.
- **`active`** — Approved and in current use; either being executed or being applied as policy.
- **`partial`** — Approved and partially implemented; remaining work is documented but not closed.
- **`shipped`** — Delivered and verified in production; closed, no follow-up expected.
- **`complete`** — Delivered; verification or follow-up may still be open. Distinguished from `shipped` by the absence of post-delivery verification.

## Vocabulary — Role

Five values, applied to the `role` field. A file carries exactly one role. Role describes the *kind* of document, not its stage.

- **`canonical`** — Authoritative reference; the file is the source of truth for its topic.
- **`implementation`** — A plan, spec, or followup that drives concrete work.
- **`umbrella`** — Aggregates multiple child plans or decisions under a single banner.
- **`historical`** — Records decisions or outcomes after they have been acted upon; preserved for traceability, not for current action.
- **`superseded`** — Replaced by a newer document; retained for the chain. Always paired with a populated `superseded_by` field.

## Vocabulary — Kind

Seven values, applied to the optional `kind` field. `kind` is **orthogonal to `status` and `role`**: it describes *what kind of document this is*, while `status` describes its lifecycle stage and `role` describes its disposition. When `kind` is omitted, the document is treated as `plan` (the default). The field exists so scaffolding documents (templates, READMEs, audit reports) can be distinguished from real plans without abusing `status:` or `role:` values.

- **`plan`** (default) — A plan to be implemented; the document describes work to be done.
- **`spec`** — A design specification that drives implementation. Distinguished from `plan` because the work it describes is a design, not a schedule of tasks.
- **`followup`** — A dated follow-up note in `docs/followups/`: a bug or task paired with its investigation and (when closed) its resolution.
- **`template`** — A template document used to scaffold new files (e.g., `TEMPLATE.md` files in the plan stores). Permanent fixtures; never a work item.
- **`reference`** — A reference document for reading, not for execution (e.g., `README.md` index pages, design specs whose purpose is to inform).
- **`audit`** — An audit, analysis, or retrospective report. Describes work that has already happened; the document itself is not a work item.
- **`decision`** — A durable decision record separate from ADRs (kept here for forward compatibility; ADRs continue to live in `docs/adr/`).

Future additions (e.g., `rfc`, `post-mortem`) are added by editing this vocabulary file.

## Full Schema

Applied to `docs/adr/`, `docs/plans/`, `docs/specs/`, `docs/plans/`, and `docs/followups/`.

```yaml
status: active
role: canonical
date: 2026-07-16
last_reviewed: 2026-07-16
superseded_by: null
blocks_on: []
topic: mcp-design
decision_date: 2026-07-16
id: 014-honcho-peer-model-routing-precedence
```

| Key | Required | Format | Notes |
|---|---|---|---|
| `status` | yes | one of the five lifecycle values | |
| `role` | yes | one of the five role values | |
| `kind` | optional | one of the seven kind values | Orthogonal to `status` and `role`. When omitted, defaults to `plan`. Used to distinguish templates, reference docs, audits, and other non-plan files from real plans. |
| `date` | yes | ISO-8601 `YYYY-MM-DD` | The document's authoring or last substantive update date. |
| `last_reviewed` | yes | ISO-8601 `YYYY-MM-DD` | When the frontmatter was last verified accurate. |
| `superseded_by` | when `role: superseded` | repo-relative path or `ext:<id>` | Resolves to an existing file at validation time. |
| `blocks_on` | optional | array of paths or `ext:<id>` | Each entry resolves to a file or external identifier. |
| `execution_hold` | optional | boolean | Verified execution-readiness declaration. `true` means the plan must not be scheduled even if its dependencies are satisfied. Absent means no hold, not authorization. |
| `authorization` | optional | `authorized`, `operator_required`, or `held` | Verified execution-readiness declaration, separate from lifecycle `status` and dependency confidence. Absent or unrecognised means unspecified, never authorized. `execution_hold: true` overrides it. |
| `topic` | yes | slug string | See the oneiric.schemas packaged `topic-vocabulary-v1.md`. |
| `decision_date` | ADR-only | ISO-8601 `YYYY-MM-DD` | The date the decision was ratified. |
| `id` | optional | stable identifier string | Reserved for cross-repo referencing; not required for in-repo files. |

`execution_hold` and `authorization` are optional readiness metadata, not
part of the lifecycle or role vocabularies. They let the plan and execution
indexes report availability to start without inferring it from prose or
folding it into dependency confidence. A plan with neither key is
*unspecified*; consumers must not read absence as permission to start.
`scripts/audit_doc_frontmatter.py` validates the boolean and the three-value
authorization vocabulary; the full schema still requires only the keys marked
above.

## Lite Schema

Applied to `docs/decisions/` only. Decisions are not chained — a decision is either current or it is not. The lite schema is the full schema minus `superseded_by` and `blocks_on`.

```yaml
status: active
role: canonical
date: 2026-07-16
last_reviewed: 2026-07-16
topic: decision-index
```

Eight keys total: `status`, `role`, `date`, `last_reviewed`, `topic`, plus `decision_date` and `id` where applicable (the `id` row from the full schema remains optional in lite context). The two chaining fields are dropped because `docs/decisions/` files do not point at successors and are not gated on external prerequisites.

## Legacy Mapping

The migration replaces the following strings with the values shown. Each row is the *exact* legacy string observed in the corpus; the mapping is unambiguous except where noted.

| Legacy string (as observed) | Normalized `status` | Normalized `role` | Notes |
|---|---|---|---|
| Accepted | `active` | unchanged | Default for accepted ADRs. |
| Accepted (rev N) | `active` | unchanged | Revision numbers discarded. |
| approved / Approved | `active` | unchanged | Case-insensitive. |
| approved for implementation | `active` | `implementation` | Force role when context is implementation. |
| Proposed | `draft` | unchanged | |
| Proposed standard | `draft` | unchanged | |
| Draft / Drafted / Draft for review | `draft` | unchanged | |
| Ready for Implementation | `draft` | `implementation` | |
| brainstormed | `draft` | unchanged | |
| DEFERRED | `draft` | unchanged | Populate `blocks_on` with the named dependency. |
| In progress / active | `active` | unchanged | |
| Complete / completed | `complete` or `shipped` | unchanged | Read the body to determine whether verification is closed. |
| All phases complete | `complete` or `shipped` | unchanged | Same rule as Complete. |
| Delivered | `complete` or `shipped` | unchanged | Same rule as Complete. |
| Shipped / SHIPPED | `shipped` | unchanged | |
| Resolved | `complete` | `historical` | Default role is historical for closed followups. |
| Superseded / SUPERSEDED | `complete` | `superseded` | Populate `superseded_by` with the successor path. |
| (no frontmatter) | `draft` | `implementation` | Default for files with no status marker and no plan context. |
| (no frontmatter, umbrella context) | `active` | `umbrella` | For plans that aggregate other plans. |

The 12-row minimum is satisfied by the rows above. Cases where body semantics disambiguate (Complete vs. Shipped, Resolved with non-historical role) require manual review by the migrating agent.

## The `docs/feature-tracking/` store — a second lifecycle vocabulary

`docs/feature-tracking/` entries do **not** use the five lifecycle values
above. They carry a four-value vocabulary of their own, tracking whether a
feature is *built* and whether it is *reachable*:

| Value | Meaning |
|---|---|
| `built` | The code exists and is registered, but nothing reaches it from an entry point. |
| `wired` | The code exists and is reachable from a real entry point. |
| `adopted` | The code exists, is reachable, and is in use in production. |
| `deferred` | Deliberately not built yet, with the reason recorded. Also the value for a surface that was deliberately removed or replaced: the code is absent on purpose, the reason is recorded, and the five-value vocabulary above has no cell for "it was replaced". |

This is a genuine second vocabulary, not a legacy spelling — `built` and
`wired` are *not* the same axis as `partial` and `complete`, because they
answer "can I get to it?" rather than "is it finished?". The mapping is
loose and deliberately so:

| Feature-tracking | Closest lifecycle value | Note |
|---|---|---|
| `built` | `partial` | The work exists; the wiring does not. |
| `wired` | `complete` | Reachable and exercised. |
| `adopted` | `shipped` | Reachable and in production use. |
| `deferred` | `draft` + a populated `blocks_on` | Blocked on a named dependency. |

**Why this matters for the index.** The PLAN_INDEX generator renders the
Lifecycle × Role distribution from the five-value vocabulary, so these
documents are counted in the "By Kind" and store tables but do **not**
appear in that distribution. That is not a gap in the count — it is a
different axis. The matrix has one column per lifecycle value
(`draft | active | partial | shipped | complete`), and a
feature-tracking entry has no cell in it by construction; it is counted
in the store's own table instead.

**Census (measured 2026-11-29).** The store holds **23 entries** plus
`TEMPLATE.md`. Every entry carries a `status:` key, and every entry now
carries a value from this vocabulary: **3 `built`, 14 `wired`, 3
`adopted`, 3 `deferred`**. Six entries used to carry a plan-lifecycle
value instead — 5 × `complete` and 1 × `partial` — and were corrected
on 2026-11-29 by mapping each onto the value its own body asserts.
Before that correction the store stood at 17 legal / 6 illegal, with
none missing frontmatter.

Two rules follow, and both are enforced by review rather than by script
today:

1. **A feature-tracking entry and its plan describe different slices, and
   must not be read as contradicting each other.** An entry marked `wired`
   for Phases 1–2 of a plan that is `partial` overall is correct, not
   contradictory — which is why the entry carries an explicit `scope:` key
   naming the phases it covers. Where an entry covers the whole item, it
   carries a `plan:` pointer to the plan that owns the rest of it.
2. **An entry with no `status:` key is invisible to the index** and to any
   filter over it. Add the key.

## Topic Vocabulary

Topics are slug strings applied to the `topic` field. The controlled list lives in the packaged `oneiric.schemas/topic-vocabulary-v1.md`, and the validator merges that seed list with the repo-local `docs/schemas/topic-vocabulary-v1.md` additions file when present. The initial seed list contains ten well-established topics: `mcp-design`, `storage-consolidation`, `adapter-architecture`, `terminal`, `routing-composition`, `learning-pipeline`, `observability`, `auth`, `convergence-control-plane`, `worktree-management`.

The validator runs in **hybrid mode**: known topics pass without warning; unknown topics pass with a `--strict` warning so the maintainer can decide whether to expand the vocabulary or normalize the value. Editing the vocabulary file is a normal doc change requiring no plan amendment.

## Regeneration

`docs/plans/PLAN_INDEX.md` is **mechanically regenerated** from the frontmatter defined by this schema. Run:

```bash
uv run python scripts/regenerate_plan_index.py          # write to docs/plans/PLAN_INDEX.md
uv run python scripts/regenerate_plan_index.py --dry-run # print to stdout, do not write
uv run python scripts/regenerate_plan_index.py --out path/to/other.md
uv run python scripts/regenerate_plan_index.py --json-summary # emit per-store counts on stderr
```

Discovery rules (mirrors the validator's exclusion list):

- Default stores: `docs/adr/`, `docs/plans/`, `docs/specs/`, `docs/plans/`, `docs/decisions/`, `docs/followups/`.
- Always excluded: `docs/plans/PLAN_INDEX.md` (self-skip), `docs/plans/drafts/`, any `*.archive*` or `*.backup*` subdirectory or suffix.
- Output is rendered with a fixed frontmatter block, the Status Legend, an Authority Matrix, a Review Entry Points block, one registry table per store (sorted by `date` DESC), and a Lifecycle × Role distribution table at the bottom.
- Files without valid frontmatter are silently skipped — they are the validator's job, not the indexer's.

Because the index is regenerated, the file is **not hand-edited**; do not edit by hand. If the index needs to change, change this schema (or the regenerator script) and re-run it. The output file's `Last regenerated:` line records the date of the last successful regeneration.

## Approved Adjustments

Two open questions were resolved before migration began. Both are binding for Phases P0–P6.

- **Adjustment A — Hybrid `topic` vocabulary.** Synonym-drift risk surfaced by adversarial review (e.g. `tui` vs `terminal-ui` vs `tui-design`) led to a curated seed list plus warning-mode acceptance for unknown topics. The vocabulary file is `docs/schemas/topic-vocabulary-v1.md`; editing it is a normal doc change.
- **Adjustment B — Two-pass per-store migration.** P3 specs point at P2 plans via `superseded_by`, so single-pass validation would either fail on forward-pointing links or silently pass them. Pass 1 writes frontmatter only (link validation skipped). Pass 2 is a single post-P5 link-validation sweep across the entire corpus. P6 is blocked until that sweep clears with zero broken links.

## Cross-References

- The oneiric.schemas packaged `topic-vocabulary-v1.md` — controlled topic list (seed + amendment rule).
- `docs/plans/2026-07-16-plan-lifecycle-unification.md` — the source plan defining the migration phases and integration contract.
- [`docs/plans/PLAN_INDEX.md`](../plans/PLAN_INDEX.md) — the index regenerated from frontmatter in Phase P6.
- [`docs/decisions/README.md`](../../docs/decisions/README.md) — the decision index; Status column re-derived from per-decision frontmatter in Phase P5.

## Change History

- **2026-07-16** — v1. Initial schema covering the 178 in-scope files across six stores; full and lite variants; legacy mapping table.
- **2026-09-13** — v1.1. Added optional `kind` field (orthogonal to `status` and `role`) with five-value vocabulary: `plan | template | reference | audit | decision`. Defaults to `plan` when omitted (backward compatible). Resolves the overloading of `status: active` for scaffolding documents (TEMPLATE.md, README.md, audit reports).
- **2026-11-05** — v1.2. Widened the `kind` vocabulary to seven values by adding `spec` (a design specification that drives implementation) and `followup` (a dated follow-up note in `docs/followups/`). Both were already used consistently by the corpus — 6 files carried `kind: spec` and 7 carried `kind: followup` — so the per-kind section of `PLAN_INDEX.md` was filing them under an "unknown kinds" bucket instead of a named one. `scripts/regenerate_plan_index.py:KIND_VALUES` carries the same list. No document's `status` or `role` changed.

## Crackerjack Surface

The validator is wrapped by Crackerjack so the same checks run during
`crackerjack run` (in the `documentation_cleanup` phase), via the CLI
(`crackerjack docs validate [--strict] [--store] [--validate-links] [--json]`),
and via the MCP tool `mcp__crackerjack__crackerjack_doc_frontmatter_validate`.

The wrapper invokes the validator as a subprocess (one-directional
dependency: Crackerjack → Mahavishnu). The validator remains the single
source of truth in this repo; Crackerjack imports it via
`mahavishnu.scripts.validate_document_frontmatter`.

See the design doc
`docs/specs/2026-07-16-frontmatter-validator-wiring-design.md`
for full integration details.
