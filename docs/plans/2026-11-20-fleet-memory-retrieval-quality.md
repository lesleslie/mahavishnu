---
status: partial
role: implementation
kind: plan
date: 2026-11-20
last_reviewed: 2026-12-29
topic: fleet-memory-retrieval
plan_kind: implementation
blocks_on: []
authorization: authorized
related_plans:
  - docs/adr/020-bodai-ecosystem-memory-architecture.md
  - docs/plans/2026-11-19-fleet-standardisation.md
  - docs/plans/2026-11-22-fleet-green-baseline-repair.md
  - docs/plans/2026-11-07-mcp-tool-disambiguation.md
  - docs/plans/2026-11-29-contract-requirement-linkage.md
  - docs/decisions/2026-11-22-fleet-plan-execution-deferral.md
  - docs/decisions/2026-12-11-pax-main-harness-adoption.md
  - docs/decisions/2026-11-28-pax-and-bodai-memory.md
  - docs/decisions/2026-12-19-pydantic-ai-pax-only-focus.md
  - akosha/docs/plans/2026-11-17-unified-pgvector-warm-tier.md
  - session-buddy/docs/plans/2026-11-06-conversation-transcript-ingestion.md
  - session-buddy/docs/plans/2026-11-06-fleet-embedding-width-768.md
requirements:
  - id: REQ-FLEETMEM-001
    title: "Fleet recall benchmark harness with a committed baseline"
    implementation_repo: mahavishnu
  - id: REQ-FLEETMEM-002
    title: "Rank fusion over lexical and vector channels in the semantic owner"
    implementation_repo: akosha
  - id: REQ-FLEETMEM-003
    title: "Per-category relevance half-life in ranking, not retention"
    implementation_repo: akosha, oneiric, mcp-common
  - id: REQ-FLEETMEM-004
    title: "MCP tool behaviour annotations across the fleet"
    implementation_repo: mcp-common
  - id: REQ-FLEETMEM-005
    title: "Pax harness capture coverage"
    implementation_repo: session-buddy
  - id: REQ-FLEETMEM-006
    title: "Reversible preview on memory projection writes"
    implementation_repo: akosha, session-buddy
---

# Fleet Memory Retrieval Quality — make the memory layer measurable, then make it good

**Date:** 2026-11-20 · **Status:** active · **Role:** implementation · **Owner:** mahavishnu core

> **2026-12-21 — activated; Phase 1 sequencing approved.** The operator
> activated this plan on 2026-12-21 and lifted the two plan-level gates for
> Phase 1 (the recall benchmark harness). Phase 1 may run in parallel with
> the fleet spine; Phase 2 remains gated on Plan M's unified pgvector warm
> tier, and Phases 3–5 retain their stated dependencies. The 2026-12-19
> Pax-only focus re-scopes Phase 5 and REQ-FLEETMEM-005 to Pax harness
> capture.

**Purpose:** the fleet spine (`2026-11-19-fleet-standardisation.md`) fixes
what the fleet *stores* — one embedding model at one width, a corpus that
actually reaches Akosha, a unified warm tier. It does not measure or improve
what the fleet *retrieves*. This plan is the next spine: it makes recall
measurable, fuses the two retrieval channels the fleet already has, ranks
with time-decay, and closes three coverage gaps that no existing plan owns.

**This plan does not replace a component.** It implements ADR 020 §6
(federated retrieval, not a universal façade) and §7 (observable as a
system) for the *retrieval* slice only. The six-repository fleet plus Bodai
Kit remains the architecture; nothing here proposes a seventh store or a
new one.

______________________________________________________________________

## 0. Relationship to existing work — collision audit

This section exists because the fleet already has a spine and two draft
per-repo plans in this space. Everything below was checked against the
repositories on 2026-11-20, not inferred.

| Existing artefact | Status | What it owns | How this plan differs |
|---|---|---|---|
| `docs/plans/2026-11-19-fleet-standardisation.md` | active | Embedding model/width/chain, corpus path repair, Session-Buddy → Akosha push repair, unified warm tier, health-feed truthfulness, Akosha retrieval fusion/rerank | **This plan runs in parallel with the spine's Phase 1** (the spine also sequences Akosha retrieval fusion/rerank, so Phase 2 must reconcile with that work). No embedding, no transport, no corpus-parser work appears here. The spine makes the vectors real; this plan makes them retrievable and proves it. |
| `akosha/docs/plans/2026-11-17-unified-pgvector-warm-tier.md` (Plan M) | draft | Akosha's share of the spine: unified pgvector warm tier, HNSW, tier migration | Plan M builds the **substrate** (one pgvector table, indexed, searchable). This plan builds the **consumers** on top of it — fusion, decay, and the benchmark that scores it. Phase 2 lands *inside* the tier Plan M creates. |
| `session-buddy/docs/plans/2026-11-06-conversation-transcript-ingestion.md` | draft | Conversation corpus ingestion; **already specifies Reciprocal Rank Fusion** for `search_conversations` (DuckDB FTS + vector → RRF), `embedding_status='pending'` + background filler, four delete scopes, retention sweeper, health surface | **Real overlap, deliberately not duplicated.** This plan does **not** re-specify Session-Buddy's RRF — that plan owns it. This plan supplies the *fleet benchmark* that scores it, and the Akosha-side fusion that the transcript plan does not cover. Phase 1's harness treats the Session-Buddy plan's RRF as an existing candidate implementation to be measured. |
| `session-buddy/docs/plans/2026-11-06-fleet-embedding-width-768.md` | draft (fleet width settled at 1024) | Embedding migration mechanics | Not touched. |
| `docs/adr/020-bodai-ecosystem-memory-architecture.md` | active, canonical | The ownership model: who owns which kind of truth, the promotion path, federated retrieval, correction/deletion | **This plan is subordinate to it.** It implements ADR 020 §6/§7 for retrieval. It changes no ownership assignment and introduces no cross-component write path that ADR 020 §2 (typed overlap) does not already permit. |

### 0.1 Existing capability and what is not yet built

- **Mahavishnu has a wired weighted two-channel search, not RRF.**
  `mahavishnu/core/search/hybrid_search.py` combines semantic and lexical
  scores with a weighted sum and is exposed as `mahavishnu_hybrid_search`
  (`mahavishnu/mcp/tools/search_tools.py:403`). It is a useful two-channel
  reference, but Akosha should implement RRF (`ts_rank_cd` + cosine, `k=60`)
  from Kit's published formula in Phase 2 rather than porting a weighted
  score.
- **Session-Buddy already has an exponential-decay primitive.**
  `session_buddy/memory/causal.py` decays causal-chain strength with a
  half-life of `3600·ln2 ≈ 5197 s` (≈ 86.6 min). What does not exist
  anywhere in the fleet is a **per-category relevance half-life** applied to
  general memory ranking — Phase 3 adds the policy, not the maths.

### 0.2 Fleet-wide absence checks (2026-11-20)

`rg` over the six repositories, excluding `tests/` and `.venv/`:

| Capability | mahavishnu | session-buddy | akosha | crackerjack | oneiric | mcp-common |
|---|---|---|---|---|---|---|
| Rank fusion (RRF) in code | weighted two-channel only (`core/search/hybrid_search.py`) | 0 | **0** | 0 | 0 | 0 |
| Per-category half-life | 0 | 0 (causal-only) | 0 | 0 | 0 | 0 |
| MCP behaviour annotations | **0** | 0 | 0 | 0 | 0 | 0 |
| Pax capture hooks | present (`.pax/hooks` → `bodai_hook_bridge`) | 0 | 0 | 0 | 0 | 0 |
| `dry_run` on the memory projection path | 0 | 0 | 0 | 0 | 0 | 0 |

The fleet's harness is Pax (`docs/decisions/2026-12-11-pax-main-harness-adoption.md`,
`docs/decisions/2026-12-19-pydantic-ai-pax-only-focus.md`). Session-Buddy's
hook set covers `SessionStart`, `SessionEnd`, `PreCompact`, `Stop` and
`PostToolUse` for **Claude Code only**. Pax's `.pax/hooks/hooks.json` wires
`session_start`, `session_end`, `user_prompt_submit` and `after_tool`, and
the hook scripts call `mahavishnu.bodai_hook_bridge.handle(..., harness="pax")`,
which publishes to `bodai.hooks.*`. The remaining gap is Session-Buddy's
transcript/store-reference capture and harness tagging for projection
payloads.

______________________________________________________________________

## 1. Outcome

**A published, reproducible recall number exists for the priority memory
surfaces in the fleet (Akosha cross-system and Session-Buddy conversations),
and it moves.** A harness runs a fixed public dataset against the
live MCP surfaces, commits per-question results, and reports R@5 and R@10 for
each. The baseline is committed on day one. A change that improves recall is
visible as a diff against that baseline; a change that regresses it fails the repo-local recall gate.

The user-observable change: "is our memory actually working?" acquires an
answer that anyone can reproduce with one command, instead of an assertion.

**Success signal:** `mahavishnu/benchmarks/recall/RESULTS.md` exists with a committed
baseline for at least the Akosha cross-system surface and the Session-Buddy
conversation surface, and the harness runs as a repo-local gate against a floor.

## 2. Goals

1. **Measure recall.** A harness, a dataset, a committed baseline, a repo-local floor.
2. **Fuse the retrieval channels** in the component that owns semantic
   intelligence (Akosha), implementing RRF from Kit's published formula.
3. **Rank with time.** A per-category relevance half-life so that a
   two-year-old decision does not outrank today's context.
4. **Make tool schemas self-describing** so an agent can pick a read-only
   tool without probing.
5. **Capture the harness we actually run.** A Pax session we do not capture
   is a session we cannot remember.
6. **Make memory writes previewable** so a destructive projection is
   reversible rather than merely logged.

## 3. Non-Goals

- **No new store.** No seventh component, no new database, no "unified
  memory database". ADR 020 rejects that outright.
- **No change to ownership assignments.** ADR 020's table is authoritative
  and untouched.
- **No embedding, transport, or corpus-parser work.** That is the spine's.
- **No per-component vector search rewrite.** Mahavishnu's weighted two-channel
  search stays as-is; this plan specifies Akosha's RRF over its warm-tier table.
- **No relevance decay that deletes.** Half-life affects *ranking only*.
  Retention and deletion remain the owner's decision under ADR 020 §8.
- **No adoption of MemPalace, Basic Memory, or MemoryPlugin.** A comparison
  on 2026-11-20 concluded the fleet should continue with Kit + Session-Buddy
  - Akosha (ADR 020's ownership model already encodes that). These systems
    contributed *patterns*, which are named in §5 — not code.
- **No benchmark numbers claimed without a committed run.** No published
  figure that a `git log` cannot reproduce.

______________________________________________________________________

## 4. Current findings

All claims here were verified against the repositories on 2026-11-20.

**F-1 — The fleet has no memory benchmark.** `rg -i "longmemeval|locomo|membench|recall@|r@5"`
matches **zero files** in session-buddy and akosha; neither repo has a
`benchmarks/` directory. The fleet's spine plan verifies that tools "return
real data" — it never verifies that the data returned is *relevant*. A
pipeline can be fully green and return the wrong rows.

**F-2 — Akosha has no rank fusion.** `rg -i "reciprocal.rank|\brrf\b"` in
`akosha/` → 0 hits; `rg -i "bm25"` → 0 hits. Akosha's pgvector stores compute
`distance_metric="cosine"` (`akosha/storage/pgvector_hot_store.py:87`,
`akosha/storage/pgvector_warm_store.py:67`) and filter on it — a pure
vector channel. The lexical channel exists only in mahavishnu.

**F-3 — Mahavishnu has a wired weighted two-channel search, not RRF.**
`mahavishnu/core/search/hybrid_search.py` combines semantic and lexical
scores as a weighted sum, exposed as `mahavishnu_hybrid_search`
(`mahavishnu/mcp/tools/search_tools.py:403`). Akosha still needs RRF
(`ts_rank_cd` + cosine, `k=60`) in Phase 2; the spine also sequences Akosha
retrieval fusion/rerank, so the two plans must coordinate rather than
duplicate.

**F-4 — Decay exists, but only for causal chains, and at one hour.**
`session_buddy/memory/causal.py:25` documents `time_decay = exp(-Δseconds / 3600)`, half-life ≈ 5197 s. There is no category-scoped
decay anywhere in the fleet — no `half_life` symbol outside that one module.

**F-5 — No MCP tool anywhere in the fleet declares its behaviour.**
`rg -i "readOnlyHint|destructiveHint|idempotentHint|openWorldHint|ToolAnnotations"`
→ **0 hits in all six repositories.** The fleet exposes 178 (mahavishnu),
227 (session-buddy) and 39 (akosha) tools with no machine-readable statement
of which are safe to call speculatively and which mutate. The exact live
count varies with the active profile; the fleet exposes tools across its
MCP roots with no machine-readable statement of which are safe to call
speculatively and which mutate, and its `discover_tools` meta-tool
compensates with an extra round trip.

**F-6 — Capture coverage is uneven.** Session-Buddy's hook set is
`SessionStart`/`SessionEnd`/`PreCompact`/`Stop`/`PostToolUse`, wired for
**Claude Code only**. Pax already has `.pax/hooks/hooks.json` and
`mahavishnu.bodai_hook_bridge` publishing `bodai.hooks.*`; the remaining gap
is Session-Buddy's transcript/store-reference capture and harness identity
in projection payloads (re-scoped to Pax by the 2026-12-19 focus decision).

**F-7 — Memory projection writes have no preview.** `dry_run` appears 35
times in mahavishnu and 33 in crackerjack, all in CLI and migration scripts.
`rg -i "dry_run"` in `akosha/akosha/mcp/tools/session_buddy_tools.py` and
`session_buddy/session_buddy/storage/akosha_sync.py` → **0 hits**. The write
paths that create cross-component memory have no dry-run, and near-duplicate
detection produces merges rather than reversible drafts.

**F-8 — The corpus the spine repairs is the corpus this plan scores.** The
spine repairs three severed paths (Redis `bodai:events` → `conversations`;
Session-Buddy → Akosha push; S3 → Akosha pull) and notes the corpus is
already flowing on `bodai.hooks.*` with `transcript_path` and `session_id`.
Phase 1's benchmark is the honest test of whether that repair worked.

**F-9 — The patterns to adopt are named, and their sources are external.**
Kit's published architecture gives the exact fusion formula — FTS
`ts_rank_cd` + vector cosine merged by RRF (k=60) — plus per-category
half-lives (sessions 5 d, decisions 90 d, preferences 365 d), cosine-0.92
hard dedup, cosine-0.55 edge promotion, and `dry_run=true` on destructive
operations. Basic Memory supplies the MCP behaviour-annotation model
(read-only / destructive / idempotent / open-world). MemPalace supplies the
benchmark discipline and the "closets are a ranking signal, never a gate"
rule — an index layer must never gate the primary store, or low-signal
indexes hide rows the primary store would have found.

______________________________________________________________________

## 4.5 Requirements

| ID | Title | Satisfied by | Repo |
|---|---|---|---|
| `REQ-FLEETMEM-001` | Fleet recall benchmark harness with a committed baseline | Phase 1 | mahavishnu |
| `REQ-FLEETMEM-002` | Rank fusion over lexical and vector channels in the semantic owner | Phase 2 | akosha |
| `REQ-FLEETMEM-003` | Per-category relevance half-life in ranking, not retention | Phase 3 | akosha, oneiric, mcp-common |
| `REQ-FLEETMEM-004` | MCP tool behaviour annotations across the fleet | Phase 4 | mcp-common |
| `REQ-FLEETMEM-005` | Pax harness capture coverage | Phase 5 | session-buddy |
| `REQ-FLEETMEM-006` | Reversible preview on memory projection writes | Phase 2 | akosha, session-buddy |

Declared in the frontmatter `requirements:` block, which is what
`scripts/audit_requirements.py` reads. Implementations mark themselves with
`# req: REQ-FLEETMEM-00N` (inline), `# Implements: REQ-FLEETMEM-00N`
(docstring) or `@pytest.mark.req(["REQ-FLEETMEM-00N"])` (test marker).

______________________________________________________________________

## 5. Implementation phases

### Phase 1: The recall benchmark harness

**Goal:** make recall measurable before changing anything that affects it.

**Why first:** retrofitting a benchmark after changing the retriever is how a
team ends up claiming a win it cannot prove. This phase needs no embeddings
and no corpus repair, so it may run in parallel with the spine; the operator
approved that sequencing on 2026-12-21. Phase 2 remains gated on Plan M's
unified pgvector warm tier.

**Tasks:**

- [x] Create `mahavishnu/benchmarks/recall/` with a dataset loader for
  LongMemEval (R@5, 500 questions) and LoCoMo (R@10), plus a MemBench
  slice if it runs within the time budget. — 2026-12-26: raw LongMemEval
  and LoCoMo loaders in `datasets.py`; MemBench slice not included
  (optional).
- [x] Write a runner that queries the **live MCP surfaces** — not internal
  functions — so the harness measures what an agent actually gets: *(2026-12-27: three scoreable surfaces measured through the live MCP surfaces.)*
  `mcp__akosha__akosha_search_all_systems`,
  `mcp__session-buddy__session_buddy_quick_search`,
  `mcp__akosha__akosha_search_code_patterns`, and the
  `mahavishnu_hybrid_search` reference surface.
- [x] Record, per question: the query, the returned ids, the rank of the
  expected id (or a not-found marker), and the surface that answered.
  Commit the per-question files, not only the aggregates. *(2026-12-27:
  committed under `results/`.)*
- [x] Write `mahavishnu/benchmarks/recall/RESULTS.md` with the baseline table
  (surface × dataset × R@k) and the exact reproduction command. *(2026-12-27:
  published — Akosha R@5/R@10 0.012/0.012; Session-Buddy 0.018/0.022;
  Mahavishnu 0.486/0.498.)*
- [x] Add a repo-local recall gate with a **floor** per surface (for example a pytest check wired into Crackerjack; this repo has no GitHub Actions). The floor is set at the measured baseline; it is not aspirational. *(2026-12-28: `tests/benchmarks/test_recall_floor.py` is the gate — it recomputes R@k from the committed per-question records and fails a missing, emptied, or below-floor surface. Crackerjack runs pytest over `tests/` only under `-t`, so `crackerjack run -t --full-tests` collects it; the merge gate `crackerjack run -v -f` runs fast hooks compiled into Crackerjack 0.97.3 with no repository-local hook slot, so it does not run the gate. The invocations are documented in `settings/crackerjack.yaml`, `RESULTS.md`, and the package docstring.)*
- [x] Capture the **pre-spine** baseline first if the corpus is still severed — that number is the control. If the spine has already landed, record that the pre-spine control is unavailable. After the spine lands, re-run and publish the delta. *(2026-12-28: the spine's embedding-chain, width and corpus work landed before the first baseline (2026-12-27); the pre-spine control is recorded as unavailable and the delta as not computable in `mahavishnu/benchmarks/recall/RESULTS.md` § "Spine control and delta". The post-spine baseline is the three-surface table.)*

**Exit criteria:** `RESULTS.md` exists with a committed baseline; the
harness runs end to end; a deliberately broken surface **fails** the floor.

#### Integration Contract

- **Triggered from:** `python -m mahavishnu.benchmarks.recall.run --dataset all --publish`
  (the repo-local recall gate, and manually). Entry
  point `mahavishnu/benchmarks/recall/run.py:main`.
- **Returns to / updates:** `mahavishnu/benchmarks/recall/results/<dataset>/<surface>/<run_id>.jsonl`
  and `mahavishnu/benchmarks/recall/RESULTS.md`. The baseline file is the
  only artefact that changes a gate; the per-question files are evidence.
- **Demonstrable by:** `python -m mahavishnu.benchmarks.recall.run --dataset longmemeval --surface akosha_search_all_systems --limit 50`
  prints a per-question table and a recall figure; and
  `pytest tests/benchmarks/test_recall_floor.py` fails when a
  surface's result set is emptied.
- **Rollback signal:** the repo-local recall gate fails on `recall_floor_violated`, or the
  runner exits non-zero on `dataset_fetch_failed` — a harness that cannot
  fetch its dataset must fail loudly, never skip.
- **Observability added:** structured log lines `recall.run.started`,
  `recall.run.completed` (with surface, dataset, R@k) and a metric
  `mahavishnu.recall.at_k{surface,dataset,k}`; a `recall_benchmark` health
  feed entry on mahavishnu's `/health` reporting the last run's timestamp
  and floor.
- **Fulfils**: `REQ-FLEETMEM-001`.

______________________________________________________________________

### Phase 2: Rank fusion in the semantic owner, and previewable projection writes

**Goal:** give Akosha the two-channel retrieval it lacks, and make its
writes reversible.

**Depends on:** `akosha/docs/plans/2026-11-17-unified-pgvector-warm-tier.md`
(Plan M) — the unified pgvector warm tier is the substrate this lands on.
FTS on the same table is a prerequisite for the lexical channel.

**Tasks — fusion:**

- [ ] Port mahavishnu's fusion shape into Akosha: a lexical channel
  (`ts_rank_cd`) and a vector channel (cosine) over the **same**
  pgvector table, merged by RRF.
- [ ] Use `ts_rank_cd`, not `ts_rank` — cover density is the better signal,
  and it is the form Kit publishes.
- [ ] Make RRF's `k` a named constant with a default of **60**, matching the
  published reference. Do not tune it silently; changing it changes the
  ranking and must show up in the Phase 1 benchmark delta.
- [ ] Apply the MemPalace rule as an invariant: **the lexical and vector
  channels are both always queried; neither gates the other.** A
  low-signal channel must never hide rows the other channel would
  return. Encode it as a test, not a comment.
- [ ] Expose the fusion mode on `akosha_search_all_systems` and
  `akosha_query_knowledge_graph` — as an explicit `mode` parameter
  (`vector` default / `lexical` / `hybrid`), not a default flip. A silent
  default change alters every caller's results.

**Tasks — previewable writes:**

- [x] Add `dry_run: bool = False` to `akosha_store_memory` and
  `akosha_batch_store_memories`. With `dry_run=true`, the tool performs
  the full validation and ranking work and returns the rows it *would*
  write, without writing them. — 2026-12-28: landed in `akosha` `648c892`;
  both tools accept `dry_run` and return a preview without writing, with
  the `memory_projection_preview` metric
  (`tests/unit/mcp/test_store_memory_dry_run.py`).
- [x] Add the same flag to Session-Buddy's push path
  (`session_buddy/storage/akosha_sync.py`) so the producer can rehearse
  a batch against the live receiver. — 2026-12-28: landed in `session-buddy`
  `964a5704`; `dry_run` previews the push without mutating
  (`tests/unit/test_akosha_sync_dry_run.py`).
- [ ] Make near-duplicate detection produce a **reversible draft** rather
  than a merge. A duplicate that is silently merged cannot be un-merged;
  a draft can be rejected. This mirrors Kit's cosine-0.92 hard-dedup /
  reversible-draft split and its `dry_run=true` on destructive
  operations. — Open: the reversible-draft design is unsettled;
  near-duplicate merges are unchanged.

**Exit criteria:** `akosha_search_all_systems` with `mode="hybrid"` returns
rows neither channel returns alone, verified by the Phase 1 harness; a
`dry_run=true` write returns a non-empty preview and the store's row count
is unchanged on both Akosha and Session-Buddy; a near-duplicate produces a
reversible draft; and a regression test pins the default `mode="vector"`.

#### Integration Contract

- **Triggered from:** MCP `tools/call` on `akosha_search_all_systems` with
  `mode="hybrid"`, and on `akosha_store_memory` with `dry_run=true`.
  Entry points `akosha/akosha/mcp/tools/akosha_tools.py` and
  `akosha/akosha/mcp/tools/session_buddy_tools.py`.
- **Returns to / updates:** the unified warm-tier table created by Plan M
  (its `search_vector` column and the vector rows the vector channel reads;
  confirm the exact table/column names at Phase 2 start). A `dry_run` write
  updates **nothing**.
- **Demonstrable by:** `pytest akosha/tests/test_hybrid_fusion.py -k "rrf_merge or no_channel_gates"` — the second test asserts that a query
  matching only the lexical channel still returns rows, and vice versa;
  `pytest akosha/tests/test_store_memory_dry_run.py` asserting the preview
  is non-empty and the row count is unchanged; and Session-Buddy's
  `dry_run`/reversible-draft tests pass against the push path.
- **Rollback signal:** `akosha.fusion.channel_errors{channel}` is
  incremented when one channel errors and the tool degrades to the other —
  the same silent-degradation class the spine calls out. If that counter
  is non-zero over a run window, fusion is broken and the mode should
  revert to `vector`.
- **Observability added:** counters `akosha.fusion.queries`,
  `akosha.fusion.channel_hits{channel=lexical|vector|both}`,
  `akosha.fusion.channel_errors{channel}`; a
  `memory_projection_preview` metric on `dry_run` calls; a `dry_run` result
  carrying `preview_rows` and `would_write_rows`.
- **Fulfils**: `REQ-FLEETMEM-002`, `REQ-FLEETMEM-006`.

______________________________________________________________________

### Phase 3: Per-category relevance half-life

**Goal:** make ranking respect how fast a memory kind goes stale.

**Scope note — this is ranking, not retention.** A half-life reduces a
record's *score* as it ages. It never deletes anything. ADR 020 §8 keeps
correction and deletion with the semantic owner, and a retention policy
stays a separate, explicit decision. Conflating the two would let a ranking
tweak silently destroy operator history.

**Tasks:**

- [x] Define the category → half-life table in one place, per ADR 020 §1
  (Oneiric owns shared configuration; Akosha and Kit consume it). Name and
  land the shared configuration path in Oneiric in this phase and record
  the path in the Phase 3 design commit (2026-12-28: landed in `oneiric`
  `67df839` at `oneiric/core/relevance_decay.py` (`HALF_LIFE_TABLE`,
  `HALF_LIFE_TABLE_VERSION`); consumers import the shared table rather
  than forking it):
  | Category | Half-life | Rationale |
  |---|---|---|
  | sessions | 5 days | a transcript's value decays within a week |
  | decisions | 90 days | a decision holds until it is superseded |
  | preferences | 365 days | a preference is durable until corrected |
- [x] Implement as a multiplicative score factor, `0.5 ** (age / half_life)`,
  applied **after** fusion and **before** any importance weighting.
  Document the ordering explicitly — the order changes results. — 2026-12-28:
  landed in `akosha` `5128f72` (`akosha/processing/relevance_decay.py`);
  applied to the post-fusion candidate list and sorted before rerank's
  top-k truncation, ahead of any importance weighting, with the ordering
  pinned by `tests/test_relevance_decay.py`.
- [ ] Apply it in Akosha for derived records, and in Kit for
  operator-continuity records. Kit's published values are the reference;
  the table is shared, not forked per component. — Partial 2026-12-28:
  the Akosha derived-record consumer landed in `akosha` `5128f72`; Kit's
  `recall` side is not yet updated (and its Kit-side dependency has not
  been recorded in the Kit repository).
- [x] Record the half-life **id** and the computed factor on every returned
  row, so a score is explainable after the fact. An unexplainable score
  is indistinguishable from a bug. — 2026-12-28: every row carries
  `decay_policy_id` and `decay_factor` (`akosha` `5128f72`,
  `akosha/mcp/tools/akosha_tools.py`).
- [ ] Add a `decay_policy` field to the memory-projection payload profile
  (`mcp_common/contracts.py`, `memory-projection/1.0.0`) so the policy
  travels with the record rather than being re-derived per consumer. If that
  profile is still unbuilt at Phase 3 start (see `2026-11-01-control-plane-consolidation`),
  carry this field into its first creation rather than editing an absent contract.
  — Open: the `memory-projection/1.0.0` profile still does not exist.

**Exit criteria:** the Phase 1 harness shows no regression on queries whose
answers are recent, and a measurable improvement on queries whose answers
are aged; every returned row carries its half-life id and factor; Akosha
and Kit each pass a decay test (or record the Kit-side dependency in its
own repo).

#### Integration Contract

- **Triggered from:** every retrieval path that returns scored rows —
  `akosha_search_all_systems`, `akosha_query_knowledge_graph`, and Kit's
  `recall`. Entry points are the retrieval functions themselves, so the
  factor is applied in one place.
- **Returns to / updates:** the scored result rows (`decay_factor`,
  `decay_policy_id`) and the shared half-life configuration consumed by
  Akosha and Kit.
- **Demonstrable by:** `pytest akosha/tests/test_relevance_decay.py -k "half_life_halves_score and order_is_decay_after_fusion"`, asserting that
  an item exactly one half-life old scores `0.5×` its fresh equivalent, and
  that the fusion-then-decay ordering is asserted rather than incidental.
- **Rollback signal:** `akosha.decay.applied{category}` counter diverges from
  the query count — the factor was skipped on some path. Divergence means
  ranking is inconsistent across paths, which is worse than no decay.
- **Observability added:** per-category counters
  `akosha.decay.applied{category}`; the `decay_factor` and
  `decay_policy_id` fields on every result row; a `recall_decay` health
  feed entry reporting the active policy table version.
- **Fulfils**: `REQ-FLEETMEM-003`.

______________________________________________________________________

### Phase 4: MCP tool behaviour annotations

**Goal:** let an agent pick a tool correctly without probing it.

**Why mcp-common owns this:** the fleet registers its MCP tools through a
shared FastMCP base. One change in the registration helper annotates every
tool in every component; six changes would drift.

**Tasks:**

- [x] Define the annotation set in mcp-common — modelled on Basic Memory's
  and the MCP specification's `ToolAnnotations`:
  `readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`.
  — 2026-12-28: landed in `mcp-common` `4b4124d`
  (`mcp_common/tools/annotations.py`, plus `ToolAnnotationsTransform`).
- [x] Populate them **declaratively**, at registration, from the tool's
  existing metadata — not from a hand-maintained per-tool table, which
  would rot exactly the way the fleet's dead `embedding_backend`
  selectors rotted (a selector that reads as live but selects nothing).
  — 2026-12-28: derived from the tool's name and metadata by the transform
  installed at construction (`mcp-common` `4b4124d`); server-side FastMCP
  imports updated in `oneiric` `e914cdc`, `akosha` `fcf855a`, `session-buddy`
  `cfc0f0c9`, and `crackerjack` `943fb889`.
- [x] Set sensible defaults for every tool: `readOnlyHint` default `false`,
  `destructiveHint` default `true`, `idempotentHint` default `false`,
  `openWorldHint` default `true`. **Fail toward caution**: an
  unannotated tool must be assumed to mutate. — 2026-12-28: defaults and
  their caution-first direction are implemented and tested
  (`mcp-common` `4b4124d`, `tests/test_tool_annotations.py`).
- [x] Add a checker that fails when a tool is served without annotations,
  so a new tool cannot ship unannotated. Wire it into
  `scripts/check_mcp_tool_surface.py` (extend `ToolRecord`, fixture capture
  and the fixture schema to carry `annotations`), which already audits the
  served surface against a snapshot. — 2026-12-29: landed on mahavishnu
  `main` as `50cf29b5c` (branch `feat/mcp-surface-annotations-2026-12-28`,
  commit `4c38df920` after rebase). An earlier merge subject `ed2252797`
  carried the readability/quality-scorer tree instead of this diff, so the
  branch was rebased and merged again.
- [x] Cross-check against the fleet's own dead-config record
  (`mahavishnu/docs/plans/2026-11-05-config-that-nobody-reads.md`,
  REQ-DEAD-001/002/003): an annotation nobody reads is worse than none.
  The checker must assert the annotations reach the served schema, not
  merely that they were set in Python. — 2026-12-29: landed in the same
  mahavishnu `50cf29b5c` merge; the checker reads `annotations` from the
  served `tools/list` payload rather than from the Python object.

**Exit criteria:** every tool on every fleet server's `tools/list` carries
the four annotations; the checker fails on a deliberately unregistered
annotation.

#### Integration Contract

- **Triggered from:** server startup — the registration helper applies the
  annotations while building the tool registry. Entry point:
  mcp-common's FastMCP registration wrapper used by all servers.
- **Returns to / updates:** the served `tools/list` schema for every MCP
  server in the fleet. Nothing else mutates.
- **Demonstrable by:** `python scripts/check_mcp_tool_surface.py --fixture tests/fixtures/mcp_surface/tools_list.json` reports
  zero unannotated tools across the fleet's servers, and
  `pytest mcp-common/tests/test_tool_annotations.py -k "defaults_fail_toward_caution"`
  asserts an unannotated default is `destructive=True`.
- **Rollback signal:** the checker reports unannotated tools — that means a
  registration path bypassed the helper. The fix is to route the path
  through the helper, never to relax the default.
- **Observability added:** a `tool_annotations` health feed entry per server
  reporting annotated-count / total-count; a `mcp_common.tool.annotation_missing`
  counter.
- **Fulfils**: `REQ-FLEETMEM-004`.

______________________________________________________________________

### Phase 5: Pax harness capture

**Goal:** finish capture coverage for the harness the fleet actually runs.

**Depends on:** the spine's corpus repair. Pax hooks already publish through
`mahavishnu.bodai_hook_bridge` (`harness="pax"`) to `bodai.hooks.*` via
`.pax/hooks/hooks.json`; the remaining gap is Session-Buddy's capture-side
transcript/store reference and harness tagging for projection payloads.

**Tasks:**

- [x] Reuse the existing `.pax/hooks/hooks.json` and `.pax/hooks/*.py` event
  path and `mahavishnu.bodai_hook_bridge.handle(..., harness="pax")`; do not
  add a second publisher. — 2026-12-28: `session-buddy` `bdeb4e14` publishes
  through the existing `BodaiEventsPublisher`; no second transport was added.
- [x] Add Session-Buddy's Pax capture hook set under `session_buddy/hooks/pax/`
  for `session_start`, `session_end`, compaction/turn events, resolving Pax's
  transcript or session-store location from the hook payload or configured
  store rather than a hardcoded path. — 2026-12-28: `session-buddy`
  `bdeb4e14` adds `session_buddy/hooks/pax/` and registers `session_start`,
  `session_end`, `pre_compact`, `user_prompt_submit` and `turn_end` in
  `.pax/hooks/hooks.json` (`tests/integration/test_capture_harness.py`).
- [x] If Pax keeps the transcript in its session database rather than a
  JSONL file, capture the session id and the store reference needed to read
  it; do not assume Claude Code JSONL. — 2026-12-28: `store.py` resolves the
  reference from the payload first and then the configured
  `pax_transcript_ingest_source_dir` / `pax_session_store_path`, never a
  hardcoded path (`session-buddy` `bdeb4e14`).
- [x] Publish through the same `bodai.hooks.*` channels the spine's decoder
  consumes, keeping the contract narrow: transcript/store reference,
  `session_id` and harness identity (`pax`); no parsing or content storage.
  — 2026-12-28: `contract.py` publishes a narrow envelope on
  `bodai.hooks.*` with no prompts or transcript rows (`session-buddy`
  `bdeb4e14`).
- [x] Record harness identity in the projection payload so recall can be
  filtered by origin. A Pax session and a Claude Code session are different
  evidence. — 2026-12-28: `session-buddy` `bdeb4e14` records `harness` in
  `conversations_v2` metadata and the Akosha projection payload; `akosha`
  `9ae0011` preserves the `harness` lineage field in stored memory
  metadata.

**Exit criteria:** a Pax session appears in the corpus with a non-null
`source_type` and a `pax` harness tag; the Phase 1 harness can answer a
query whose answer exists only in a Pax session. **Open (2026-12-29):** the
live verification (a real Pax session through the capture hooks into the
corpus, and a Phase 1 query answerable only from it) has not been run.

#### Integration Contract

- **Triggered from:** `.pax/hooks/hooks.json` events through
  `mahavishnu.bodai_hook_bridge.handle(..., harness="pax")`, plus the
  Session-Buddy capture hooks under `session_buddy/hooks/pax/`.
- **Returns to / updates:** the `bodai:events` Redis stream through
  `bodai.hooks.*`, and downstream `conversations_v2` via the spine's corpus
  path. This phase writes to the stream only.
- **Demonstrable by:** run one Pax session, then
  `pytest session-buddy/tests/integration/test_capture_harness.py -k "pax"`
  asserting the event arrives with the transcript or store reference,
  `session_id` and `harness` set.
- **Rollback signal:** `session_buddy.capture.events_published{channel}`
  flat across a session window — the hook registered but never fired. A
  hook that does not fire is invisible; the counter is the detector.
- **Observability added:** counters
  `session_buddy.capture.events_published{harness}`,
  `session_buddy.capture.publish_failures{harness}`; a `capture_coverage`
  health feed entry listing the harnesses with hooks wired and the last
  event time per harness.
- **Fulfils**: `REQ-FLEETMEM-005`.

______________________________________________________________________

## 6. Required code changes

**mahavishnu**

- `mahavishnu/benchmarks/recall/__init__.py` *(new)*
- `mahavishnu/benchmarks/recall/datasets.py` *(new)* — LongMemEval, LoCoMo, MemBench loaders
- `mahavishnu/benchmarks/recall/surfaces.py` *(new)* — MCP surface adapters
- `mahavishnu/benchmarks/recall/run.py` *(new)* — runner, per-question records, aggregates
- `mahavishnu/benchmarks/recall/RESULTS.md` *(new)* — committed baseline
- `tests/benchmarks/test_recall_floor.py` *(new)*
- `scripts/check_mcp_tool_surface.py` — extend to assert annotations

**akosha**

- `akosha/akosha/processing/fusion.py` *(new)* — RRF merge implementing the published RRF formula
- `akosha/akosha/processing/decay.py` *(new)* — half-life policy application
- `akosha/akosha/storage/pgvector_warm_store.py` — populate and query `search_vector` (lexical channel)
- `akosha/akosha/mcp/tools/akosha_tools.py` — `mode` parameter on the search tools
- `akosha/akosha/mcp/tools/session_buddy_tools.py` — `dry_run` on the store tools
- `akosha/tests/test_hybrid_fusion.py` *(new)*
- `akosha/tests/test_relevance_decay.py` *(new)*
- `akosha/tests/test_store_memory_dry_run.py` *(new)*

**session-buddy**

- `session_buddy/hooks/pax/` *(new)* — Pax capture hook set
- `.pax/hooks/hooks.json` — register the capture hooks
- `session_buddy/storage/akosha_sync.py` — `dry_run` on the push path
- `session-buddy/tests/integration/test_capture_harness.py` *(new)*

**oneiric**

- shared half-life configuration module (owner; exact path named in the Phase 3 design commit)

**mcp-common**

- `mcp_common/` registration helper — apply the four `ToolAnnotations` with caution-first defaults
- `mcp_common/contracts.py` — add `decay_policy` to the `memory-projection/1.0.0` payload profile
- `mcp-common/tests/test_tool_annotations.py` *(new)*

**kit**

- Kit's `recall` — apply the shared half-life table; carry `decay_policy_id` on results

## 7. Validation matrix

| Check | Expected | Evidence |
|---|---|---|
| `python -m mahavishnu.benchmarks.recall.run --dataset all --publish` | Baseline table for every surface, per-question files committed | `mahavishnu/benchmarks/recall/RESULTS.md` |
| `pytest tests/benchmarks/test_recall_floor.py` | Pass at baseline; **fail** when a surface's results are emptied | test output |
| `pytest akosha/tests/test_hybrid_fusion.py` | Fusion merges both channels; neither gates the other | test output |
| `pytest akosha/tests/test_relevance_decay.py` | One half-life old ⇒ `0.5×`; ordering fusion→decay asserted | test output |
| `pytest akosha/tests/test_store_memory_dry_run.py` | Preview non-empty; row count unchanged | test output |
| `python scripts/check_mcp_tool_surface.py --fixture tests/fixtures/mcp_surface/tools_list.json` | Zero unannotated tools across the fixture fleet | script output |
| `pytest mcp-common/tests/test_tool_annotations.py` | Unannotated default is `destructive=True` | test output |
| `pytest session-buddy/tests/integration/test_capture_harness.py` | A Pax session reaches `bodai.hooks.*` with `harness: pax` set | test output |
| `pytest session-buddy/tests/unit/test_akosha_sync_dry_run.py` | Session-Buddy `dry_run` previews without mutating | test output |
| `akosha_search_all_systems(mode="hybrid")` | Returns rows neither single channel returns | Phase 1 harness delta |
| Recall floor after the spine lands | Pre-spine control recorded as unavailable (no control was captured); post-spine baseline published | `RESULTS.md` § "Spine control and delta" |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| The benchmark's dataset fetch fails and the job silently skips | Medium | The runner exits non-zero on `dataset_fetch_failed`. A harness that cannot fetch must fail, never skip. |
| The floor is set above the measured baseline, making the repo-local gate permanently red | Medium | The floor is set *from* the measured baseline, in the same commit that publishes it. No aspirational floors. |
| Phase 2 lands before Plan M's unified pgvector tier exists | Medium | Phase 2 is gated in prose on Plan M; fusion needs one indexed table with both channels, so a split table cannot fuse. |
| Fusion silently degrades to one channel and nobody notices | Medium | `akosha.fusion.channel_errors` counter plus a Phase 1 harness check that hybrid results differ from single-channel results. |
| The `mode` parameter's default changes and alters every caller's results | Low | The default stays `vector`; the change is explicit and opt-in. The Phase 1 harness catches unintended shifts. |
| Half-life decay is read as a retention policy and something deletes records | Medium | The requirement is titled "in ranking, not retention"; decay writes no deletion. A test asserts no record is removed by a decay pass. |
| Decay penalises a still-relevant old decision | Medium | The decisions half-life is 90 days, not 5; the Phase 1 harness gates the floor so a regression is visible. |
| Annotations drift into a hand-maintained table and rot | Medium | Annotations are derived at registration from existing metadata, and the checker fails on any unannotated tool. |
| Unannotated tools are assumed safe by a client that defaults `readOnlyHint=false` correctly but `destructiveHint` optimistically | Low | Defaults fail toward caution: unannotated ⇒ mutating. |
| Pax hook registers but never fires | Medium | `capture.events_published{harness}` flat over a window is the detector. A registered-but-dead hook is otherwise invisible. |
| The harness measures the wrong thing — fast, irrelevant results | Medium | The harness measures R@k against a labelled dataset, not latency. Latency is a separate metric. |
| This plan competes with the spine for the same engineers | Medium | Phase 1 is deliberately parallel to the spine and needs no embeddings. Phase 2+ is downstream. |

## 9. Decision rule

**This plan is done when a recall number exists, is committed, and moves for
a reason.** Concretely:

1. `mahavishnu/benchmarks/recall/RESULTS.md` exists with a committed baseline for the
   Akosha cross-system surface and the Session-Buddy conversation surface,
   and `pytest tests/benchmarks/test_recall_floor.py` runs as a repo-local gate.
2. Akosha's `mode="hybrid"` returns rows neither channel returns alone, and
   the Phase 1 harness shows a non-negative delta against the baseline.
3. Every tool the fleet serves carries the four behaviour annotations, and
   the surface checker fails on an unannotated one.
4. A Pax session reaches the corpus with harness identity set.
5. The pre-spine control and the post-spine result are both published, so
   the spine's corpus repair has a measured effect on recall.

**Scope pressure — what to cut, in order:** the MemBench slice (Phase 1) →
the Session-Buddy capture hooks (Phase 5). **What must never be cut:** the
benchmark and its committed baseline (Phase 1), the four annotation fields
(Phase 4), and the caution-first annotation defaults (Phase 4).
A retriever whose quality cannot be measured is a retriever that cannot be
improved, and an annotation scheme that defaults to optimistic is a
correctness bug with extra steps.

______________________________________________________________________

## References

- `docs/adr/020-bodai-ecosystem-memory-architecture.md` — ownership model, promotion path, federated retrieval (§6), system observability (§7), correction and deletion (§8). **Authoritative.**
- `docs/plans/2026-11-19-fleet-standardisation.md` — the fleet spine this plan follows and coordinates with.
- `akosha/docs/plans/2026-11-17-unified-pgvector-warm-tier.md` — the substrate Phase 2 lands on.
- `session-buddy/docs/plans/2026-11-06-conversation-transcript-ingestion.md` — owns Session-Buddy's RRF; Phase 1 scores it.
- `session-buddy/docs/plans/2026-11-06-fleet-embedding-width-768.md` — embedding mechanics (width superseded).
- `docs/plans/2026-11-05-config-that-nobody-reads.md` — REQ-DEAD-001/002/003; the reason Phase 4 asserts reachability, not just presence.
- `mahavishnu/core/search/hybrid_search.py` — the weighted two-channel search reference.
- `session_buddy/memory/causal.py` — the existing decay primitive Phase 3 builds on.
- `docs/decisions/wire-up-contract.md` — the policy the Integration Contract blocks implement.
- `docs/plans/TEMPLATE.md` — the template this plan follows.

## Progress Notes

### 2026-12-26 — Phase 1: raw dataset loaders added; baseline blocked on corpus and surfaces

- The harness (`mahavishnu/benchmarks/recall/`, commits `405cc4725` and
  `b9ab209ec`) and its `recall_benchmark` `/health` feed have landed.
- Added raw-format loaders in `datasets.py`: LongMemEval (`question_id` /
  `question` / `answer_session_ids`) and LoCoMo (`sample_id` + `qa`,
  `evidence` `dia_id` ids; questions with an empty `evidence` list are
  skipped as unlabelled). `discover_datasets` and `find_dataset` now accept
  `.json`. The real downloaded files load to 500 LongMemEval questions and
  1982 LoCoMo questions.
- Both datasets are legitimately fetchable (verified 2026-12-26, not present
  locally): `xiaowu0162/longmemeval` on HuggingFace (`longmemeval_oracle`
  15.4 MB, 500 questions; `longmemeval_s` 278 MB; the card marks the old
  repo deprecated in favour of `longmemeval-cleaned`) and
  `snap-research/locomo` `data/locomo10.json` on GitHub (2.8 MB, 10
  conversations, 1986 qa, 4 without evidence).
- **Blocker — no baseline can be published yet.** A raw dataset's
  `expected_ids` are ids of its own corpus (LongMemEval haystack session
  ids, LoCoMo `dia_id` values). The live surfaces hold neither corpus and
  the harness has no ingest step, so a run scores 0.000 as a
  non-measurement, not a recall figure:
  - `akosha_search_all_systems` answers from the mahavishnu-websocket hot
    store only (`system_id="mahavishnu"`) and currently returns its
    placeholder row (`conversation_id: "none"`), which the parser filters to
    zero ids. A two-question LongMemEval probe on 2026-12-26 recorded
    `returned_ids: []` and R@5/R@10 = 0.000.
  - `mahavishnu_hybrid_search` is registered only in the `full` tool profile
    (`mahavishnu/mcp/tools/profiles.py`); the live server runs
    `MAHAVISHNU_TOOL_PROFILE=standard` and answers `Unknown tool`.
  - `session_buddy_search_conversations` returns markdown with no ids, so
    the surface stays `pending`. Scoreable Session-Buddy ids need a
    Session-Buddy response change (separate repo); the Session-Buddy
    baseline the success signal asks for is not reachable from this repo
    alone.
- Still open: a published baseline (`baseline.json` / `RESULTS.md`) measured
  against a populated surface, the floor gate's real floor, and a
  corpus-indexing path for a benchmark dataset (not specified by Phase 1;
  needs an operator decision).

### 2026-12-27 — hybrid-search surface moved to standard; baseline still blocked

- `mahavishnu_hybrid_search` is now registered in the `standard` tool profile
  (`mahavishnu` `94c5cbc9d`), so the live server no longer answers `Unknown tool` for that surface after restart.
- Session-Buddy search now returns structured conversation IDs (`9417f0e6`),
  and its recall surface is scoreable; Akosha exposes the OTel span-read tools
  at `standard` (`274b46f`) while keeping the mutating retention sweep at
  `full`.
- Added the benchmark corpus loader and exact-ID feeder
  (`mahavishnu/benchmarks/recall/corpus.py`, `feeder.py`, and
  `scripts/feed_recall_corpus.py`) plus Session-Buddy explicit-ID storage.

### 2026-12-27 — first measured baseline: LongMemEval oracle on Akosha

- Indexed all 940 LongMemEval-oracle corpus sessions into an isolated updated
  Akosha server under their exact expected ids and ran all 500 questions
  through the live MCP surface.
- Published `baseline.json` and `RESULTS.md`: `akosha_search_all_systems`
  R@5 = 0.012, R@10 = 0.012, 0 errors; per-question records are committed
  under `results/longmemeval_oracle/akosha_search_all_systems/`.
- **LoCoMo id collision found:** `dia_id` values repeat across LoCoMo samples
  (all 10 samples start at `D1:1`), so the current raw parser's expected ids
  are not globally unique. LongMemEval was used for the first baseline;
  LoCoMo needs sample-scoped ids before it can be scored truthfully.
- **Session-Buddy baseline added (2026-12-27):** loaded all 940 LongMemEval-oracle
  sessions into an isolated updated Session-Buddy under their exact ids (via
  the precomputed-embedding storage writer to avoid the serialized per-write
  embedding path) and ran all 500 questions through the live MCP surface:
  `session_buddy_search_conversations` R@5 = 0.018, R@10 = 0.022, 0 errors.
  Phase 1's decision-rule requirement for committed Akosha + Session-Buddy
  baselines is now met.
- **Mahavishnu hybrid-search baseline added (2026-12-27):** loaded all 940
  LongMemEval-oracle documents into an isolated PostgreSQL `search` schema
  (UUID document ids; canonical LongMemEval id in `metadata.corpus_id`) and
  ran all 500 questions through the live surface: `mahavishnu_hybrid_search`
  R@5 = 0.486, R@10 = 0.498, 0 errors. This surfaced and fixed two real
  bugs: asyncpg vector parameters needed pgvector text literals
  (`c8f022fd2`), and the harness surface call needed >5s timeout
  (`072a7d4ff`); the hybrid parser also now reads `metadata.corpus_id`
  (`663c3a639`) and FastMCP's `result` wrapper (`0aac1030a`). All three
  scoreable surfaces now have committed baselines.

### 2026-12-28 — audit reconciliation: Phase 1 landed; Phases 2–5 not started

- Phase 1's harness, loaders, per-question records and three published baselines are in the tree; the remaining Phase 1 items are the Crackerjack-wired floor gate and the pre-spine control note.
- Phases 2–5 have no landed code: no `akosha/processing/fusion.py`, no `session_buddy/hooks/pax/`, no `half_life` symbol, and no MCP tool annotations.
- Phase 2 remains gated on `akosha/docs/plans/2026-11-17-unified-pgvector-warm-tier.md` (draft).

### 2026-12-28 — Phase 1 closed: recall floor gate and spine control recorded

- **Recall floor gate wiring.** `tests/benchmarks/test_recall_floor.py` is the repo-local recall gate (floor per surface, recomputed from the committed per-question records; missing, empty, or below-floor results fail it). Crackerjack's test phase runs pytest over `tests/` only under `-t`, so `crackerjack run -t --full-tests` collects it; the merge gate `crackerjack run -v -f` runs fast hooks only. In Crackerjack 0.97.3 the hook lists are compiled into the installed package and the plugin-discovery code is never instantiated, so there is no repository-local hook slot to add the gate to `-v -f` without an upstream Crackerjack change. The gate's invocations are documented in `settings/crackerjack.yaml`, `mahavishnu/benchmarks/recall/RESULTS.md`, and `mahavishnu/benchmarks/recall/__init__.py`; new tests cover the emptied, below-floor, and missing-results fail paths.
- **Pre-spine control / post-spine delta.** The spine's embedding-chain, width and corpus work had already landed (embedding chain 2026-12-21; Oneiric 0.43.0 and the consumer pins 2026-12-27) before the first baseline was measured and published on 2026-12-27, so no pre-spine control exists. `RESULTS.md` records the control as unavailable and the delta as not computable, with the three-surface post-spine baseline as the reference point. The spine plan remains `partial` (live `warm.db` rebuild and server restart open).
- Phase 1's items are now all ticked; Phases 2–5 remain unstarted.

### 2026-12-29 — Phases 2–5 implementation landed; open items recorded

- **Phase 2 previewable writes landed.** `akosha` `648c892` adds `dry_run`
  to `akosha_store_memory` and `akosha_batch_store_memories` plus the
  `memory_projection_preview` metric; `session-buddy` `964a5704` adds the
  same flag to the `akosha_sync` push path. Fusion remains gated on Plan M
  (`akosha/docs/plans/2026-11-17-unified-pgvector-warm-tier.md`, status
  draft), and the near-duplicate reversible-draft design remains unsettled.
- **Phase 3 relevance decay landed for Akosha.** `oneiric` `67df839` lands
  the shared table at `oneiric/core/relevance_decay.py`; `akosha` `5128f72`
  applies `0.5 ** (age / half_life)` to post-fusion candidates before rerank
  and records `decay_policy_id` and `decay_factor` on every returned row.
  The Kit-side consumer and the `decay_policy` field on the
  `memory-projection/1.0.0` profile remain open (the profile does not
  exist yet).
- **Phase 4 annotations landed in mcp-common, not yet adopted.** `mcp-common`
  `4b4124d` adds the annotation derivation, caution-first defaults and
  `ToolAnnotationsTransform`; `86ded5d` adds the `tool_annotations`
  health/observability helpers; the server-side FastMCP import updates
  landed in `oneiric` `e914cdc`, `akosha` `fcf855a`, `session-buddy`
  `cfc0f0c9` and `crackerjack` `943fb889`. The five core servers' `/health`
  adoption is blocked on an mcp-common release carrying the transform
  (mcp-common main is still version `0.40.0`). The mahavishnu surface-checker
  wiring landed on `main` as `50cf29b5c` (re-merge after an earlier merge
  commit with the same subject carried the wrong tree).
- **Phase 5 Pax capture landed; live exit criterion open.** `session-buddy`
  `bdeb4e14` adds `session_buddy/hooks/pax/` and `.pax/hooks/hooks.json`
  for `session_start`, `session_end`, `pre_compact`, `user_prompt_submit`
  and `turn_end`, publishes the narrow envelope through the existing
  `BodaiEventsPublisher` on `bodai.hooks.*`, and records harness identity in
  conversations and the projection payload; `akosha` `9ae0011` keeps the
  `harness` lineage field in stored memory metadata. The exit criterion
  still needs a live Pax session reaching the corpus (non-null
  `source_type`, `pax` harness tag) and a Phase 1 query answerable only
  from that session; not yet run.
- **Still open:** Phase 2 fusion (gated on Plan M), Phase 2 reversible
  draft, Phase 3 Kit consumer and `decay_policy` field, Phase 4 health-feed
  adoption, Phase 5 live verification, and the operator-run live
  verification items in §7.
