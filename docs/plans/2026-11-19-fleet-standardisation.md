---
status: partial
role: implementation
kind: plan
date: 2026-11-19
last_reviewed: 2026-12-28
topic: fleet-standardisation
plan_kind: implementation
blocks_on: []
authorization: authorized
related_plans:
  - akosha/docs/plans/2026-11-17-unified-pgvector-warm-tier.md
  - session-buddy/docs/plans/2026-11-06-fleet-embedding-width-768.md
  - session-buddy/docs/plans/2026-11-06-conversation-transcript-ingestion.md
  - oneiric/docs/plans/2026-08-22-hybrid-embeddings-design.md
  - mahavishnu/docs/plans/2026-11-05-config-that-nobody-reads.md
  - mahavishnu/docs/plans/.archive/2026-10-14-decision-adapter-category.md
requirements:
  - id: REQ-FLEETSTD-001
    title: "Every MCP server emits an enriched tool-call span"
    implementation_repo: mcp-common
  - id: REQ-FLEETSTD-002
    title: "The fleet embedding width is one declaration, not several"
    implementation_repo: oneiric
  - id: REQ-FLEETSTD-003
    title: "The embedding and pgvector adapters instantiate through the registry"
    implementation_repo: oneiric
  - id: REQ-FLEETSTD-004
    title: "The provider chain reaches the standard provider, with no silent fallback"
    implementation_repo: oneiric
  - id: REQ-FLEETSTD-005
    title: "The producer emits the vocabulary the consumer filters on"
    implementation_repo: oneiric
  - id: REQ-FLEETSTD-006
    title: "Mahavishnu's embedding backend resolves to a real provider at the fleet width"
  - id: REQ-FLEETSTD-007
    title: "A width mismatch raises instead of falling through to the mock tier"
  - id: REQ-FLEETSTD-008
    title: "The embeddings settings file is read, not dead"
  - id: REQ-FLEETSTD-009
    title: "The warm tier is searchable at the fleet width"
    implementation_repo: akosha
  - id: REQ-FLEETSTD-010
    title: "The conversation corpus reaches the store that analyses it"
    implementation_repo: akosha
  - id: REQ-FLEETSTD-011
    title: "Session-Buddy declares the embedding width once"
    implementation_repo: session-buddy
  - id: REQ-FLEETSTD-012
    title: "Real conversation turns reach the store"
    implementation_repo: session-buddy
  - id: REQ-FLEETSTD-013
    title: "The semantic search path runs at the fleet width on real vectors"
    implementation_repo: crackerjack
  - id: REQ-FLEETSTD-014
    title: "The release floor moves oneiric, mcp-common, then each consumer"
---

# Fleet Standardisation — getting Akosha, Mahavishnu, Session-Buddy, Oneiric, Crackerjack and mcp-common working as intended

> **Status — 2026-12-28.** 91 of 128 checkboxes are ticked. Since the last
> review: Oneiric 0.43.0 released (2026-12-27) and all five consumer pins
> bumped (`oneiric>=0.43.0`); Mahavishnu's embeddings run at 1024 with
> `text-embedding-3-large` and the mock tier is removed from the resilient
> client; Akosha's live `warm.db` rebuild and the server restart remain
> open; the §5 verification gate has not been re-run since the 2026-12-27
> pins.

**Goal:** one embedding model at one width produced by one client under one
fleet contract; every health feed reporting real data; the conversation
corpus reaching the store that analyses it; and the warm tier searchable.

**This plan is the fleet spine.** It sequences work across six repositories
and points at the per-repo plans that hold the detail. It does not repeat
their task lists.

> **Deferred 2026-11-22 — lifted 2026-11-29. This plan is active.** The
> deferral was recorded in
> `docs/decisions/2026-11-22-fleet-plan-execution-deferral.md`: the fleet
> publishes a green patch baseline before the breaking embedding work
> begins, because independent test and documentation drift gets repaired
> first and plan-dependent width, model and chain documentation waits for
> the later minor release so it is not rewritten twice.
>
> **The deferral was lifted by operator decision on 2026-11-29, not by a
> green measurement.** The precondition is still not met — the measurements
> in `docs/plans/2026-11-22-fleet-green-baseline-repair.md` show
> mahavishnu with 17 failed tests and 2 errors, oneiric and akosha with 1
> each, and session-buddy with many — and the operator has decided the
> remaining failures are acceptable. So `blocks_on` is now empty: the
> dependency the deferral created is gone, and
> `docs/plans/2026-11-22-fleet-green-baseline-repair.md` continues
> independently rather than ahead of this plan.
>
> That decision supersedes the deferral's rule 4, which lifted the deferral
> only on a green baseline. The deferral record carries the lift and the
> measurement that is *not* green, so the chain stays honest about which
> condition was waived.
>
> This plan's `last_reviewed` was 2026-11-19, which is a day before ten
> substantive commits settled the fleet width at 1024, switched the model to
> `text-embedding-3-large` and added the rerank stage. The technical content
> below reflects those commits; only the review date and the silence about
> the deferral were wrong.

**It finishes an approved-but-abandoned design rather than starting a new
one.** Oneiric's `docs/plans/2026-08-22-hybrid-embeddings-design.md`
(`status: active`, *"Approved Design"*) already specified consolidating
every embedding implementation into oneiric behind a single probe chain. Its
Phases 1–4 were partly built; **Phase 5 — "Runtime verification: all
components restart, all tools work end-to-end" — was never done**, and that
is what this plan discovers and completes.

______________________________________________________________________

## 1. What "working as intended" means

Five outcomes, each independently checkable:

| # | Outcome | How it is checked |
|---|---|---|
| **O1** | One **index** model (`text-embedding-3-large`) at one width (1024), produced by one client (Oneiric's), under one contract — `(model, dimensions, space_version)` — with a **frozen index space** and a **separately configurable ranker** | Every component reports the same index model, width and space id on `/health`; the ranker's model and space id are reported separately |
| **O2** | No health feed is empty because its producer is dead, mis-wired, or filtered | `/health` `_aggregate.status == "ok"` and `data_feeds_ok == true`; each feed's `source` names a producer that is running |
| **O3** | The conversation corpus reaches the store that analyses it | `conversations` has rows, written by a named producer |
| **O4** | Semantic search, trends, anomalies, correlation, the knowledge graph and fitness analysis all return real data | Each tool returns rows, not "Insufficient data" and not a fallback placeholder |
| **O5** | Aging moves hot→warm→cold on a schedule, and the warm tier is searchable | `akosha_warm` has an HNSW index; `EXPLAIN` shows an index scan; the cold exporter has exported records |

### Settled decisions — do not reopen these

| Decision | Value | Why |
|---|---|---|
| Fleet width | **1024** — a **fixed fleet width, independent of the model** | Operator decision, 2026-11-20. The rule is that a **model must be admissible at the fleet width** (natively, or by Matryoshka truncation), *not* that the width follows the model. 1024 is the only width that satisfies every hard constraint at once. (a) It indexes as plain `vector` with HNSW in pgvector, whose ceiling is **2000 dimensions** — 3072 and 2048 both exceed it and would need a `halfvec` type plus a cast-expression index. (b) It is admitted by **every** candidate model in the field; 1536 is a legacy width that only OpenAI and the retired `embed-v4` still offer, and the whole Voyage family excludes it. (c) The quality difference among 1024 / 1536 / 3072 is far below what our corpus can measure. A fixed width keeps the storage contract stable, so a model change costs one re-embed rather than a re-embed *plus* a schema migration — and the migration is the expensive half, because DuckDB cannot widen a fixed-size ARRAY and `CREATE TABLE IF NOT EXISTS` never alters. See §1.1. |
| Llama.cpp `dimensions` | **not sent** | llama.cpp does not implement the `dimensions` parameter (issue #25210 open). Truncation must be client-side, and the fleet's client is OpenAI-compatible. |
| Local fallback legs | **llama-server, model2vec and the mock leave the semantic chain** | Hardware-limited today, and the mock is a startup failure, not a fallback. A different model is a different vector space, not a failover. The *capability* of an OpenAI-compatible leg stays in the contract, so a local server remains a configuration change rather than a project (§3.2). |
| The `dimensions` parameter itself | **sent whenever the target width is not the model's native width** | `text-embedding-3-large` is natively 3072, so reaching 1024 *requires* `dimensions: 1024` on every request. The rule is not "never send" (that would make 3-large unreachable) and not "always send" (on a native-width model it is a no-op that invites a reader to think truncation is in play). The client decides from a **declared capability on the leg**, never from the model's name — and the capability must include **how the width is requested**, because the field name is per-vendor (`dimensions` for OpenAI, `output_dimension` for Voyage and Cohere, `output_dimensionality` for Gemini) — see §3.2. |
| The model itself | **`text-embedding-3-large`**, a contract field with a re-embed path, not a constant | Operator decision, 2026-11-20. Chosen over `text-embedding-3-small` on retrieval quality (MTEB retrieval nDCG@10 **55.4** against **51.7**) at a price difference that is immaterial at fleet volume (10M tokens/month is $1.30 against $0.20). Provisional: §1.1 names `cohere embed-v4` at 1024 as the candidate the recall benchmark must score against it. |
| Index space vs ranker | **the index space is frozen; the ranker is separately configurable** | The corpus is re-embedded only when the *index* model changes. Ranking quality lives in a separate leg with its own model and space id, so the ranker can be upgraded — or replaced by a cross-encoder — without touching a single stored vector. See §1.2. |
| Records | **may be lost** | Operator decision, 2026-11-19. No legacy support, no backwards-compat shims. Rebuilds are cheap; the data is not worth a shim. |
| Provider failover | **same model, same space** | A failover to a different model is not a failover — it is a different vector space with the same width, and it is silently mixable. |

### 1.1 Why `text-embedding-3-large`, and when that changes

The model is the one decision here with a shelf life, so the reasoning is
recorded here rather than left implicit.

**What the fleet runs today.** Nothing is at 1024. Session-Buddy serves
**768** (`memory/embedding_dim.py:39` `DEFAULT_EMBEDDING_DIM = 768`;
`reflection/embeddings.py:81` `OPENAI_EMBEDDING_DIM = 768`) and asks
`text-embedding-3-small` for `{"dimensions": 768}` — a truncation of that
model's native 1536. Mahavishnu resolves to the 384-wide mock;
Crackerjack runs 384-wide SHA-256 hashes. 1024 is therefore a *target*,
not a current state, and reaching it is a re-embed of a small corpus
rather than a migration of a large one.

**The corpus, measured.** Session-Buddy's reflection store holds 156
conversations, all with embeddings. Akosha's `public.vectors_otel_traces`
holds 7 rows, all 384-dim. Session-Buddy's `conversations` table holds 0
rows. Small, but not empty — this plan's earlier "empty corpus" wording
overstated it.

**Why 3-large over 3-small.** On the one internally-consistent
comparison available (MTEB retrieval, nDCG@10), `text-embedding-3-large`
scores **55.4** against `text-embedding-3-small`'s **51.7**; on the
composite average, 64.6 against 62.3. Caveat: OpenAI's figures come from
its own 2024 evaluation and are not comparable to the MTEB v2 boards the
newer models report on — and **retrieval**, not the composite, is what a
memory fleet is judged on.

**Price does not settle it, and neither does the switching cost.** At
fleet volume the entire embedding bill is single-digit dollars a month —
10M tokens/month is $0.20 at 3-small and $1.30 at 3-large, so the 6.5x
difference is a rounding error. And the switching cost is near zero
*because* nothing is embedded at 1024 yet: `text-embedding-3-large` at
1024 is the same provider, the same base URL and
the same SDK as the model it replaces, with one extra request field.
*(The `x-bf-vk` auth this sentence used to name is retired with the
gateway; the direct-OpenAI leg authenticates with the provider key.)*

**Why 1024.** Three independent constraints, each of which the other
candidate widths fail.

1. **3072 is not indexable at all.** pgvector's *column* type cap is
   16,000 dimensions (`VECTOR_MAX_DIM`), but its **index** cap is
   **2000 dimensions** for the float32 `vector` type (4000 for
   `halfvec`, 64,000 for `bit`), and it has not moved since pgvector
   0.4.0 in January 2023. A `vector(3072)` column therefore ingests rows
   without complaint and then fails at `CREATE INDEX` with *"column
   cannot have more than 2000 dimensions for hnsw index"* — and it
   fails twice over, because an HNSW element tuple must fit inside one
   8 kB page: a `vector(3072)` tuple needs 12,360 bytes, so even if
   the dimension check were lifted it would fail with *"index tuple too
   large"*. Akosha's warm tier is the pgvector store, and the plan's
   outcome O5 requires an HNSW index on it. The only supported path is
   `halfvec(3072)` with a cast-expression index
   (`((embedding::halfvec(3072)) halfvec_cosine_ops)`) — a change to the
   distance function's precision, not just a number — and that path
   **costs exactly what `vector(1536)` costs** (6,152 bytes per vector,
   index included), so 3072 buys nothing over 1536 even once it is
   reachable. **2048 fails the same way.** 1024 and 1536 index as plain
   `vector`.
2. **1536 is a legacy width, and it excludes the field's leader.**
   Voyage's own documentation states that `voyage-4-large`, `voyage-4`,
   `voyage-4-lite`, `voyage-3-large`, `voyage-3.5`, `voyage-3.5-lite` and
   `voyage-code-3` support `output_dimension` ∈ **{2048, 1024 (default),
   512, 256}** — 1536 is not a Voyage width. Matryoshka truncates
   downward only, so a 1536-wide fleet standard permanently excludes the
   entire Voyage family (`voyage-4-large` is the retrieval leader: it
   beat Gemini Embedding 001 by 3.87%, `embed-v4` by 8.20% and
   `text-embedding-3-large` by 14.05% on Voyage's RTEB evaluation), plus
   `jina-v5`, `BGE-M3`, `mistral-embed`, `nomic-embed-text-v2-moe` and
   `embeddinggemma`. **1024 is admitted by every one of them** — it is
   Voyage's *default*, and it is a supported MRL breakpoint for
   `text-embedding-3-large`, `embed-v4`, `embed-5`, `gemini-embedding`,
   `Qwen3-Embedding` and `voyage-4-nano`. Counted across a 25-model
   survey of the field, **1024 is admissible for 21 of them and 1536 for
   12**; Cohere's own engineering guidance for its newest model points
   the same way — *"For most deployments, we recommend 1,024-dimensional
   int8 vectors as the ideal performance-efficiency point."*
3. **The quality difference is below what our corpus can measure.**
   `text-embedding-3-large` scores 64.0 at 1024 against 64.6 at 3072 on
   OpenAI's own MTEB evaluation, and the fleet holds **163 embedded
   documents** (156 conversations, 7 trace rows). A retrieval benchmark
   on 163 documents can resolve a large gap, not a 0.6-point one — so
   quality cannot decide this, and the decision must be made on
   structure instead. Nor can the published numbers settle it: the MTEB
   leaderboard averages each model over a *different* subset of tasks
   (`text-embedding-3-large` has 8 of the 10 English-v2 retrieval tasks,
   `gemini-embedding-001` has 4, and the Voyage 4 and Cohere v4/v5
   families have **zero** — they are scored on RTEB), so a cross-model
   average is not like-for-like.

**Why the width is fixed rather than native.** A fixed width means the
storage contract, the DDL, the indexes and the migration path are
model-independent, so a model change costs one re-embed. The native-width
alternative (3072 for `text-embedding-3-large`) makes every future model
change also a width change, and a width change is a schema rebuild in
all three stores rather than a re-embed alone. That is the expensive
half, because DuckDB cannot widen a fixed-size ARRAY and
`CREATE TABLE IF NOT EXISTS` never alters.

**The gateway is not a constraint, and that is now proven.** Live probe
against the local Bifrost (v2.5.1) using `text-embedding-3-small`, whose
native width is 1536 and which supports Matryoshka truncation: requesting
1536 / 1024 / 768 / 256 each returned exactly that width, and omitting
the field returned the native 1536. Any width a model can serve is
reachable through the gateway, so the width is decided by the storage
layer and by admissibility — not by the gateway.

> **Updated 2026-11-28.** The Bifrost gateway was retired on 2026-11-27, so
> this probe's transport no longer exists. The conclusion carries over
> unchanged — `dimensions` is a request-side field on OpenAI's own API, and
> `text-embedding-3-small` / `-large` serve every width the fleet might ask
> for natively — but the probe itself must be **re-run against
> `api.openai.com` directly** to re-evidence it. The provider's response is
> the same either way, because the gateway forwarded the field rather than
> clamping it. The gateway leg of the embedding chain
> (`session_buddy/reflection/embeddings.py:_try_openai_gateway`) is deleted
> with the gateway; the direct leg is the one that survives.

**What 1024 costs.** pgvector stores a float32 `vector` as
`4 × dimensions + 8` bytes — **4,104** bytes at 1024, **6,152** at 1536,
**12,300** at 3072 — so 1024 is a third less than 1536 and two thirds
less than 3072. The HNSW index is not a small overlay on top of that:
every index tuple embeds a copy of the vector (`memcpy(&etup->data, valuePtr, …)` in `hnswutils.c`), so the index adds roughly another full
column plus ~200 bytes per row of neighbour pointers. Table plus HNSW
index is therefore ≈8.5 GB per million vectors at 1024 against ≈12.6 GB
at 1536. (IVFFlat stores one centroid per list instead of a copy of
every vector and is ~430× smaller again — but O5 requires an HNSW index,
and `PgvectorSettings` has no IVFFlat knob either.) Nothing else changes:
the price is identical (OpenAI bills input tokens, and output dimensions
are free), and embedding latency is unchanged — the same forward pass,
only a smaller response payload.

**A caveat on the int8 warm store — width is not the lever that protects
it.** The intuition that quantisation error grows with √dimensions is
real for the *absolute* L2 error of a quantised vector, but it is not the
quantity that decides retrieval quality. Qdrant's published sweep
reports scalar-quantisation error as "less significant for
high-dimensional vectors" and finds one-bit binary quantisation *worse*
at 512 dimensions than at 3,072; Elastic's optimised-scalar-quantisation
write-up finds recall degrading where the score distribution is dense —
which is our case, because one codebase's corpus is homogeneous and its
scores sit close together. The rule that follows is not "narrow the
width" but **"if you quantise, re-rank at full precision"**. Width does
not protect the warm tier; re-ranking does.

**One bonus that only 1024 and 2048 get.** The Voyage 4 family shares a
single embedding space across all its models — *"All embeddings created
with the 4 series are compatible with each other"*. At 1024 that means
the index can be written by `voyage-4-large` and queried by
`voyage-4-lite` in the same space, at different cost and latency. That
is the frozen-index-space / swappable-ranker design (§1.2) working at
the *provider* level rather than only within one model.

**What is provisional.** The decision is *not* that 3-large is the best
model available — it is that it is the best model reachable without
adding a dependency. The candidate that scores higher is `cohere embed-v4` (MTEB retrieval 58.4, 128K context, built-in int8/binary
output), and it is **named in the benchmark's candidate set** (§5, and the
2026-11-20 memory-retrieval-quality plan's Phase 1). It is not the
standard today for three concrete reasons:

1. It is a **new provider leg** with a new credential, and Bifrost's
   Cohere route has to convert OpenAI's request shape into Cohere's
   (`texts`, `input_type`, `output_dimension`) — a dependency the fleet
   does not have today.

   *(Updated 2026-11-28: the Bifrost gateway was retired on 2026-11-27, so
   the gateway's request-shape conversion goes with it. The reason Cohere is
   not the standard today is unchanged — it is still a new provider leg with
   a new credential, and the shape conversion now has to be written rather
   than inherited — but the conversion is no longer something the fleet
   already had for free.)*

2. **Width control for Cohere is demonstrably unreliable.** Vercel's AI
   Gateway issue #16272 shows `cohere/embed-v4.0` intermittently
   returning 1536 when a narrower width was requested, while the OpenAI
   control behaves. The fleet cannot adopt a model whose width the
   gateway may silently change — that is exactly the corruption the
   `space_version` contract exists to prevent.

3. Its own numbers are **softly measured**: MTEB for `embed-v4` ranges
   from ~55 to ~66.3 across sources, against 62.3 / 64.6 for the two
   OpenAI models, which come from one vendor evaluation. A 3-point
   retrieval advantage that is not consistently reproduced is not a
   reason to add a dependency.

**The trigger.** The model is re-opened when the recall benchmark exists
and the baseline shows retrieval quality is the binding constraint. Until
then the standard is what §5 verifies. If the benchmark puts `embed-v4`
— or `voyage-3-large` at 1024 (retrieval 59.8), if its provider route can
be added — materially ahead, the model changes and the corpus is
re-embedded, which is cheap precisely because the contract carries the
space id.

### 1.2 The index space is frozen; the ranker is not

The corpus is re-embedded only when the **index** model changes. Ranking
quality lives in a **separate leg with its own model and space id**, so
the ranker can be upgraded — or replaced outright by a cross-encoder —
without touching a single stored vector.

This is the structural decision that makes the fleet's embeddings
future-proof, and it is why the rerank stage is in scope (§3.4, §3.5):

```
query ─► embed(index model) ─► vector search ─► fuse with FTS ─┐
                                                                 ├─► rerank ─► top-k
        candidate ─► embed(ranker model) ───────────────────────┘
```

That is the **bi-encoder** form: the ranker embeds each candidate in its
own space and re-scores. It is the general shape — a ranker in a
different space from the index — but it is **not** the practical
populator, because it costs one extra embedding call per candidate. At a
rerank depth of 20 that is 20 round trips per query, which is seconds,
not milliseconds.

The practical form is a **cross-encoder**, which scores the query and
each candidate *together* in one call and needs no second space at all:

```
query ─► embed(index model) ─► vector search ─► fuse with FTS ─► cross-encoder ─► top-k
```

So the stage's contract is "a ranker over the fused candidates, in its
own space or none", and its populator is a hosted cross-encoder — the
only kind that is both fast and a genuine upgrade over the bi-encoder
index. That is a second provider and a second credential, which is why
it is deferred rather than built (§1.2's closing note).

- The **index space** (`text-embedding-3-large`, 1024, `space_version`
  recorded with every row) is written once, and it is the expensive
  thing.
- The **ranker** is a configured leg with its own model, width and space
  id. Today it is the same model as the index; the point is that it
  *can* be different tomorrow.
- Because the ranker lives in a **different space** from the index, it
  is free to change model, provider or class (bi-encoder →
  cross-encoder) with **zero corpus migration**.

The contract therefore has two faces: `(model, dimensions, space_version)`
describes an embedding space, and a **pipeline** names an index space
plus a ranker. `/health` reports both. A ranker that shared the index's
space would gain nothing and would re-introduce the coupling this design
removes.

The populator for the rerank stage is **deferred**, and the reason is
worth stating rather than hiding: this machine is an Intel i5-1038NG7 at
2.0 GHz with integrated graphics and no CUDA, so a local cross-encoder
is not viable — a 0.6B-parameter bi-encoder on this CPU is seconds per
query, and a first re-embed of the corpus is tens of hours. A hosted
cross-encoder is fast and cheap, but it is a second provider and a
second credential. The **interface and the contract** ship in this plan;
the populator is a later decision with its own cost and latency review.

______________________________________________________________________

## 2. The three root causes

Everything that is not green traces to three causes. Fixing them in order is
the whole job.

### RC-1 — The chain cannot reach the fleet's standard provider, and the fallback hides the break

Oneiric's `EmbeddingService` probes four legs and no more
(`oneiric/adapters/observability/embeddings.py:110-112`):

```
llama_cpp → minimax → model2vec → mock
```

**There is no `openai` leg**, even though `oneiric/adapters/embedding/openai.py`
ships full `dimensions` support and is exercised only by Oneiric's own tests.
The `llama_cpp` leg sends **no auth header and no `dimensions`**
(`:391-403`), so pointing it at Bifrost returns `401 virtual_key_required`,
the probe returns `None`, and the service **silently** selects the mock.

*(Updated 2026-11-28: the Bifrost gateway was retired on 2026-11-27. The
`llama_cpp` leg points at the local llama-server, which needs no auth
header, so the `401` half of that sentence no longer applies — but the
**no `dimensions`** half does, and it is the live blocker: llama.cpp does
not implement the field (issue #25210 is open), so that leg cannot serve a
fleet width. The "silently selects the mock" behaviour is unchanged and is
the reason the mock has to become a startup failure rather than a
fallback.)*

**Two further blocks sit behind the missing leg**, and they are the reason
"just add an OpenAI leg" is not a one-line change:

- **The OpenAI adapter cannot authenticate to Bifrost.**
  `adapters/embedding/openai.py:98-106` passes no `default_headers`, so it
  sends `Authorization: Bearer <provider key>` — and Bifrost rejects a
  provider key with `401 virtual_key_required`. The SDK accepts
  `default_headers`, and Oneiric's own **LLM** adapter already does exactly
  this for Bifrost (`adapters/llm/config.py:61`,
  `adapters/llm/provider.py:113-140`).

  > **Updated 2026-11-28 — this blocker is dissolved.** The Bifrost gateway
  > was retired on 2026-11-27. The OpenAI embedding leg now talks to
  > `api.openai.com` directly, and `Authorization: Bearer <provider key>` is
  > exactly the credential that endpoint wants — so the missing
  > `default_headers` is no longer a defect but the correct behaviour. The
  > virtual-key header, and the whole `default_headers` mechanism it needed,
  > go with the gateway. One of the two blocks on "just add an OpenAI leg"
  > is gone; the registry-instantiation block below is not.

- **Neither adapter can be instantiated through the registry.**
  `oneiric/core/lifecycle.py:327-334` (v0.39.2) calls `factory()` with no
  arguments;
  `PgvectorAdapter.__init__` and `OpenAIEmbeddingAdapter.__init__` both
  require `settings` positionally. Live:
  `use("vector", provider="pgvector")` → `LifecycleError: Swap failed for adapter:vector (pgvector)`; `use("embedding", provider="openai")` → the
  same. The settings model is already on `AdapterMetadata` and
  `DomainBridge.get_settings()` already builds it — the wiring never
  reaches the constructor.

The mock's 384 dimensions exactly matched Akosha's stale `INT8[384]` warm
column. **The system was self-consistent while broken** — which is why the
original dimension defect stayed invisible until a real provider came up.

Three separate components each carry their own now-stale idea of the width:
Akosha's `BACKEND_DEFAULT_DIMS` (`mock 384, model2vec 256, llama_cpp 768, minimax 1024` — and `embo-01` is actually **1536**, so even that entry is
wrong), Mahavishnu's `EmbeddingConfig.provider`/`model`
(`FASTEMBED` / `BAAI/bge-small-en-v1.5`, both ignored by the chain), and
the substrate's five `embedding__*` knobs, which have **one** production
reader in the whole fleet.

### RC-2 — The producer never emits the vocabulary the consumer filters on

Akosha's OTLP receiver already promotes `task_class`, `selector`, `outcome`
and `duration_ms` into `spans_substrate`'s typed columns
(`akosha/observability/otlp_receiver.py:1934-1937`), and the feed filters on
`task_class = 'mcp_tool_call'` (`akosha/mcp/server.py:2142`). The vocabulary
was defined and the columns exist. **Two independent producers fail to speak
it, and both must be fixed:**

**Gate 1 — the shared middleware never sets the attributes.**
`mcp_common/server/telemetry.py:111-134` sets `rpc.system`, `rpc.method`,
`service.*`, `mcp.tool.name`, `mcp.component.name`, `mcp.message.type`,
`mcp.result.*`. It sets **`task_class`, `selector` and `outcome` never** —
`grep -rn "task_class" mcp_common/` returns nothing. Every MCP server in
the fleet therefore emits spans that the feed cannot match. Sampling 200
live spans across all five services: `task_class` and `selector` are `NULL`
for every one.

**Gate 2 — Mahavishnu's enricher is switched off.**
`mahavishnu/mcp/tool_call_enricher.py:96-100` writes all four attributes
correctly. But its only production caller,
`ToolCallEnrichmentMiddleware.on_message`
(`mahavishnu/mcp/tool_call_middleware.py:132`), is registered behind an
early return:

```python
observability = getattr(self.app.config, "observability", None)
if observability is None or not getattr(observability, "tool_enrichment_enabled", False):
    return                                    # mahavishnu/mcp/server_core.py:258-262
```

The live effective value is **`tool_enrichment_enabled = False`**. The
middleware is never registered, so the enricher never runs — and
`query_local_traces` on the live server *requires* `task_class` as a
mandatory argument, the field Mahavishnu never produces.

**A third, subtler blocker sits behind gate 2.**
`mahavishnu/core/observability.py:296-299` records that the global tracer
provider is installed by `mcp_common.server.launcher` *before* Mahavishnu
builds, so `trace.set_tracer_provider` is a **no-op** on the launchd path.
`trace.get_current_span()` would therefore land in mcp-common's provider,
not Mahavishnu's — so even with gate 2 open, the enricher could annotate
the wrong span. **This is an argument for fixing gate 1 in mcp-common
instead**: the middleware already holds its own span and can set attributes
on it directly, with no dependency on the global-provider race.

### RC-3 — The corpus path is severed in three places

| Path | State |
|---|---|
| Redis `bodai:events` → `conversations` | The subscriber decodes only `envelope=<JSON>` and `{topic, payload_json, headers_json}`; the live producer writes `{channel, headers, payload}`. It filters to `topic == "websocket_tool_invocation"` — **which appears zero times in 13,506 stream entries**. `_index_envelope` additionally requires `payload["version"] == "1.0.0"`, which the hook payloads do not have. The consumer group holds **405,790 consumers** and 660 pending entries, producing 3,021 `xreadgroup` timeouts. |
| Session-Buddy → Akosha HTTP push | The base URL is `config.cloud_endpoint` — the **Cloudflare R2 S3 endpoint** — with `http://localhost:8682/mcp` only as the fallback; the fallback then appends `/mcp/v1` → `http://localhost:8682/mcp/mcp/v1` → **404**. It calls `batch_store_memories`; Akosha exposes `akosha_batch_store_memories` (and nothing else in that family — `create_entity`/`create_relation` have no counterpart at all). It sends 768-dim vectors and stamps `system_id: "unknown-system"`. |
| Session-Buddy → S3/R2 → Akosha pull | `IngestionWorker` exists but **is never instantiated** (`akosha/main.py:118`). |

**The corpus is nonetheless already flowing.** A read-only channel histogram
over the first 2,000 entries of `bodai:events`:

| channel | count |
|---|---|
| `bodai.hooks.user-prompt-submit` | 1218 |
| `bodai.hooks.post-tool-use` | 483 |
| `bodai.hooks.session-start` | 274 |
| `bodai.hooks.session-end` | 20 |
| `mcp.tool.call` | 4 |
| `websocket_tool_invocation` | **0** |

These are pushed by **Mahavishnu's** hook bridge
(`mahavishnu/mahavishnu/bodai_hook_bridge.py:379`), and the payload carries
**`transcript_path` and `session_id`** — the exact fields the never-built
November transcript ingester was designed to consume
(`session-buddy/docs/specs/2026-11-05-conversation-transcript-ingestion-design.md`,
`role: canonical`; `grep -rn "ingest_turns"` → **zero hits** repo-wide).

**So the transport exists and the parser does not.** That makes the corpus
repair a decode-and-filter job, not a new-pipeline job.

______________________________________________________________________

## 3. The work, by repository

Ordered by dependency, not by repo. Each item is *what must change*; the
per-repo plans hold the task lists.

### 3.1 mcp-common — the highest leverage change in the fleet

Eight lines, and every MCP server in the fleet starts emitting enriched
spans.

#### Integration Contract

- **Triggered from**: the `mcp_common/server/telemetry.py` middleware, on
  every `tools/call` in every MCP server in the fleet.

- **Returns to / updates**: the OTel span that server exports — the
  `task_class`, `selector` and `outcome` attributes on it.

- **Demonstrable by**: `pytest mcp-common/tests/ -k telemetry -v`; and a
  captured `tools/call` span carries `task_class`, `selector` and
  `outcome`.

- **Rollback signal**: a `tools/call` span arrives without `task_class` —
  the attributes were set on the wrong span, or not at all.

- **Observability added**: the `mcp.tool_call` span gains `task_class`,
  `selector` and `outcome`, so a request's route is readable from the
  trace alone.

- **Fulfils**: `REQ-FLEETSTD-001`.

- [x] **`mcp_common/server/telemetry.py:125-126`** — in the `tools/call`
  branch, add `task_class = "mcp_tool_call"` and
  `selector = component_name`. Both values are already in hand: the
  method is `context.method`, the tool name is `component_name`.
  — **Landed** in mcp-common `ccb7bd7c`, then hardened by `cad33c28`
  and `e78b293`.

  **The invariant: a client-supplied name is emitted only after it has
  resolved to a tool the server actually serves.** Every other path --
  no name, a name that could never have been a tool's (the MCP
  specification's grammar, SEP-986, rejects a newline, a quote, a path
  separator and an over-long name), no server to ask, a server that
  cannot answer, a tool the server does not serve -- collapses to one
  fixed word. So the set of values the `selector` column can hold is the
  server's own tool list plus that word: a client cannot invent
  per-tool buckets in the receiver's breakdown that no tool produced.

- [x] **`_annotate_result` (`:136-152`)** — set `outcome` from the result:
  `"error"` when `mcp.result.error` is present, else `"success"`.
  — **Landed, but the rule had to be corrected twice.** The wording
  above reads `mcp.result.error`, which is set from `result.get("error")`
  — a key a FastMCP tool result does not have: it is a `ToolResult`
  object carrying `is_error`, or a dict carrying `isError`. As written
  the rule reports `"success"` for every call. And the case that
  matters most never reaches the result at all: a tool that **raises**
  travels out through the middleware's exception handler, so
  `_annotate_result` is never called and the span carries no outcome
  whatsoever.

  The outcome is now read from the MCP error flag in all three of its
  spellings (`is_error`, `isError`, `error`), and the raising path
  records the outcome itself. **The receiver's vocabulary is exactly
  `{success, error}`** — `akosha/storage/span_query.py:243` filters
  `outcome IN ('success', 'error')` — so an outcome-less row leaves the
  failure rate's denominator without saying so. That is why a
  cancellation counts as an error: `CancelledError` is a
  `BaseException`, so it reached neither `except Exception` nor the
  result, and it must still land inside the vocabulary the receiver
  scores.

  **A `status` string is NOT a failure signal.** The fleet returns
  `"healthy"` (35×), `"completed"` (26×), `"PASS"` (12×), `"running"`
  (8×) and `"skipped"` (4×) as ordinary successful values, so reading a
  status string as a verdict would record every health check as a
  failure. `status` is the server's payload vocabulary; the failure
  signal is the MCP error flag.

- [x] **Set the attributes on the middleware's own span**, not via
  `trace.get_current_span()`. The launcher installs the global tracer
  provider before any component builds, so `trace.set_tracer_provider`
  is a no-op on the launchd path
  (`mahavishnu/core/observability.py:296-299`) — a `get_current_span()`
  lookup can land in the wrong provider. The middleware already has
  its span.

- [x] The receiver already promotes all three attributes into typed
  columns, and `spans_substrate` already indexes
  `(selector, task_class, outcome, received_at_unix_nano DESC)`.
  — **Verified**, not assumed. The columns are `TEXT` with no
  constraint (`akosha/tests/_support/spans_ddl.py`), and the query
  filters `outcome IN ('success', 'error')`.

- [x] **mcp-common → release → every server picks it up.** This is the
  single change that makes `mcp_tool_call_feed` populate for
  mahavishnu, akosha, session-buddy and crackerjack at once.
  — **Done (verified 2026-12-19):** `mcp-common` `v0.37.3` — which
  contains the three commits (`ccb7bd7c`, `cad33c28`, `e78b293`) — is
  locked in this repo (`uv.lock:3656-3657`) and in akosha, session-buddy
  and crackerjack (`uv.lock`); the operator's local mahavishnu lock and
  venv carry `0.37.4`. The installed
  `mcp_common/server/telemetry.py:284-285,314` sets `task_class`, the
  resolved `selector` and `outcome`.

- [x] **Mahavishnu's `tool_enrichment_enabled` must NOT be turned on
  yet** (`mahavishnu/core/config.py:1583`) — this item's direction was
  wrong, and the reason is the enrichment layer itself.
  `ToolCallEnrichmentMiddleware` is a **second producer of the same
  three attributes**, and it runs *inside* the upstream middleware's
  span, so it **overwrites** what mcp-common just wrote:

  - it sets `selector` from the **raw** `context.message.name` — the
    client-supplied string, which the upstream now resolves against the
    server's registered tools. Turning the flag on would put
    client-chosen text back into the indexed column;
  - it writes an `outcome` vocabulary of
    `success|error|cancelled|timeout`, and the receiver's scored
    summary counts only `success` and `error` — so `cancelled` and
    `timeout` rows would leave the failure rate's denominator.

  The enricher is redundant for `task_class` now: the receiver accepts
  `task_class` **or** the dot-form `task.class`
  (`akosha/ingestion/otel_ingester.py:375`), and mcp-common writes the
  underscore form. The flag is off by default and no live setting turns
  it on, so the path is dormant. **It needs its own work — canonical
  name resolution and a two-value outcome — before the flag is turned
  on.**

- [x] **Mahavishnu's `/health` needs a `data_feeds_ok` field and a
  `source` string per feed.** Both are absent from the payload
  entirely, so "which feeds are live" has no machine-readable answer
  on that component.

- [x] **Populate `ingester_running` truthfully — it is the whole
  dead-vs-warming discriminator.** mcp-common's feed vocabulary
  already distinguishes `FAILED` + `[feed_never_populated,     ingester_not_running]` from `WARMING_UP` + `[warming_up_empty_feed]`
  on the strength of `ingester_running`
  (`mcp_common/health/feed.py:202-235`). But **Crackerjack hard-codes
  `True`** (`crackerjack/mcp/health.py:74`) and **Akosha uses
  out-of-contract keys** (`akosha/mcp/server.py:2105-2106`), so
  Akosha's `source_producer_running: false` produces **no**
  `ingester_not_running` code. Live, a dead producer reports as
  merely `warming_up` — which is exactly what Akosha's
  `mcp_tool_call_feed` (0 entities, 16,365 cycles) does today. A feed
  that has cycled 16,365 times and holds nothing is not warming up.

- [x] **Align the health envelope shape.** Crackerjack's `/health`
  envelope drops the four counters mcp-common's aggregator produces
  (`entities_count`, `last_updated_timestamp`, `cycles_total`,
  `errors_total`) — `crackerjack/mcp/health.py:108-129`. Oneiric keeps
  them; Crackerjack and Akosha must be checked against the same shape.

- [x] **Three `ReasonCode` members are dead** —
  `warming_up_never_cycled`, `no_producer_ever_cycled`,
  `producer_not_alive` (`mcp_common/health/feed.py:60-76`). Implement
  them or delete them; the vocabulary's value is that it is
  exhaustive.

**Verified 2026-12-26 — §3.1 closed:** the canonical tool-enrichment
middleware landed in `869e9ce59` (canonical served-name resolution and the
two-value `success|error` outcome; the flag remains off by default).
Mahavishnu `/health` carries `data_feeds_ok` and a per-feed `source`
(`health_aggregator.py`, `test_health_consistency.py`). Crackerjack's
`build_health_snapshot` reports `ingester_running` from the signer's real
availability, and Akosha uses the contract key `ingester_running`; both
envelopes keep the four aggregator counters. The dead `ReasonCode` members
are gone from mcp-common (`ba2b705`, `fix/health-reason-codes`).

### 3.2 Oneiric — the foundation

**Two blockers sat in front of everything else here**, and neither was
about embeddings. Both repairs are merged — but one of them is merged
only in oneiric's local `main` and in no release, so it is still a
blocker for an installed fleet.

#### Integration Contract

- **Triggered from**: `oneiric.core.lifecycle.Lifecycle.use(...)` — the
  registry swap, for the `vector` and `embedding` adapters.

- **Returns to / updates**: Oneiric's adapter registry and the
  `embedding__dim` / `warm__embedding_dim` bounds that gate the width.

- **Demonstrable by**: `use("vector", provider="pgvector")` and
  `use("embedding", provider="openai")` both return an adapter instead of
  raising `LifecycleError` — against a oneiric that carries the settings
  resolver, which today means oneiric's local `main` and not the released
  0.39.2 (see BLOCKER 1).

- **Rollback signal**: `LifecycleError: Swap failed for adapter:vector` —
  the settings argument was not threaded through the factory.

- **Observability added**: the adapter's own readiness state, so a
  provider that resolves but is not usable is distinguishable from one
  that never resolved.

- **Fulfils**: `REQ-FLEETSTD-003`, `REQ-FLEETSTD-004`,
  `REQ-FLEETSTD-005`.

- [x] **BLOCKER 1 — the embedding and pgvector adapters could not be
  instantiated through the registry.** — **the repair is merged
  2026-12-06, in oneiric's local `main` (`a86014a`, `7f980f3`).**
  `oneiric/core/lifecycle.py` called `factory()` with no arguments;
  `PgvectorAdapter.__init__` (`pgvector.py:85`) and
  `OpenAIEmbeddingAdapter.__init__` (`openai.py:61`) both require
  `settings` positionally, so `use("vector", provider="pgvector")` and
  `use("embedding", provider="openai")` both raised
  `LifecycleError: Swap failed for adapter:...`.

  The repair is a **per-domain settings resolver**, not a special case
  for two adapters. `LifecycleManager` holds one resolver per domain,
  and each domain bridge registers its own, so every activation that
  goes through a bridge threads that domain's configuration into the
  factory. The lifecycle then inspects the factory's own signature: a
  factory that declares a `settings` parameter receives it, and a
  factory that declares none is constructed with no arguments exactly
  as before. **The mechanism is additive**, which is what lets it apply
  to every adapter rather than to the two that were broken. A lifecycle
  with no resolver registered for the domain falls back to the old
  behaviour rather than guessing.

  **A settings model is imported by path, so it is allowlisted like a
  factory.** A remote manifest can declare `settings_model`, so
  `oneiric/core/security.py` grew the import guard the factory import
  already had, and `resolve_settings_model` returns `None` for a path
  outside the allowlist — the raw configuration mapping is used instead
  of a model, and no arbitrary module is imported.

  The invariant: **a provider's settings reach the factory that
  constructs it, and the handle reports the same settings object the
  factory received.** A guard test drives the two real adapters through
  the bridge with their health probes stubbed — no live OpenAI
  credential, no live Postgres — and adds a generic stub (the
  mechanism is not a special case), a zero-argument factory (it is
  additive), a declared `settings_model` (it is honoured), and a
  declared model outside the allowlist (it is refused).

- [x] **BLOCKER 1a — the release and the pin bump.** **Done (verified
  2026-12-19):** oneiric `v0.42.0` is published, locked, and installed
  (`uv.lock:4110-4112`); `pyproject.toml` requires `oneiric>=0.40.0`; and
  the installed `oneiric/core/lifecycle.py:165,184,391` carries
  `_settings_resolvers`. The earlier blocker premise (repair in no
  release; `v0.39.2` newest) is historical.

- [x] ~~**BLOCKER 2 — the OpenAI embedding adapter cannot authenticate to
  Bifrost.** `adapters/embedding/openai.py:98-106` passes no
  `default_headers`, so the adapter authenticates with
  `Authorization: Bearer <provider key>` — and Bifrost rejects a
  provider key with `401 virtual_key_required`. The SDK *accepts*
  `default_headers`, and Oneiric's own **LLM** adapter already does
  exactly this for Bifrost (`adapters/llm/config.py:61`,
  `adapters/llm/provider.py:113-140`). Copy that mechanism — do not
  invent a second one.~~ — **dissolved 2026-11-28, closed 2026-11-29**: the
  gateway is retired, the OpenAI embedding leg talks to `api.openai.com`
  directly, and `Authorization: Bearer <provider key>` is the credential
  that endpoint wants. The missing `default_headers` is correct behaviour,
  and the virtual-key header mechanism goes with the gateway. Do **not**
  copy the `default_headers` mechanism — there is no gateway to
  authenticate to.

**Then the chain itself.**

- [x] **Finish the August hybrid-embeddings design**, with the leg list
  corrected for the operator's decisions:
  \- **Remove the Ollama leg.** It is in the approved design
  (`:59`); Ollama has since been retired fleet-wide.
  \- **`llama_cpp_base_url` default `http://localhost:8080` → `:8081`**
  (`adapters/observability/embedding_settings.py:48`). Port 8080 is
  too common a default and the fleet moved to 8081.
  \- **Add the OpenAI legs, first:** ~~`openai_gateway` (Bifrost,
  `x-bf-vk`)~~ → `openai_direct` (`OPENAI_API_KEY`), reusing
  `adapters/embedding/openai.py` rather than writing a parallel
  HTTP client. *(2026-11-29: the gateway leg is removed with the gateway;
  the direct-OpenAI leg is the one that survives, and the catalogue —
  `oneiric/settings/providers.yaml`, created by Task 4 of the routing plan
  — is where its base URL and credential are declared. `settings/models.yaml`
  declares no `openai` provider today.)*
  \- **MiniMax `embo-01` is natively 1536, not 1024** — the August
  design's dimension note (`:239`) is stale, and so is Akosha's
  `BACKEND_DEFAULT_DIMS`. It stays as a *tier* (a different model is
  a different space), never as a provider failover.
  \- **Model2Vec (256) and the mock (384) leave the semantic chain.**
  The mock becomes a **startup failure** in any tier that holds
  semantic vectors.
  *(Verified 2026-12-26 — Oneiric `a708fa9`,
  `feat/oneiric-embedding-hard-failure`: the direct-OpenAI leg first, the
  leg-order seam, the `:8081` default and Ollama's absence landed earlier in
  `cf6f69b`/`8976338`/`be936c5`; `a708fa9` removes Model2Vec and the mock
  from the chain — `EmbeddingBackend` and `EmbeddingSettings` drop
  `model2vec`/`mock` and the five model2vec/mock fields, `_probe_order()`
  is `openai_direct → llama_cpp → minimax`, and `initialize()` raises
  `LifecycleError` instead of falling back to a mock. Tests:
  `test_initialize_raises_when_all_probes_fail`,
  `test_initialize_raises_hard_when_no_leg_reachable`,
  `test_embed_trace_propagates_encode_failure`,
  `test_no_mock_fallback_embedding_helper`.)*
- [x] **Add the legs at the chain's real seam.** The order is decided in
  one place — `EmbeddingService.initialize()`'s `probe_order` tuple
  (`adapters/observability/embeddings.py:109-113`). The OpenAI legs go
  in front of `llama_cpp` there, not inside the probe functions.
  *(Verified 2026-12-26 — Oneiric `cf6f69b`, `feat/oneiric-embedding-width`:
  `openai_direct` sits first, ahead of `llama_cpp`, in the single probe-order
  sequence `initialize()` walks (later factored into `_probe_order()` in
  `8976338`); `test_initialize_prefers_openai_direct_over_llama_cpp` covers
  it.)*
- [x] **Two conventions coexist, deliberately.** The OpenAI legs use a
  base URL that **includes `/v1`** (the SDK appends `/embeddings`);
  the existing `llama_cpp` leg uses a **bare root**. Do not "fix" the
  llama leg.
  *(Verified 2026-12-26 — Oneiric `cf6f69b`: `openai_base_url` defaults to
  `https://api.openai.com/v1` (the SDK appends `/embeddings`), while
  `llama_cpp_base_url` stays the bare root `http://localhost:8081` and the
  llama leg appends `/v1/models` and `/v1/embeddings`.)*
- [x] **Send `dimensions` on the OpenAI legs only, and decide that from a
  declared capability, not from the model's name.**
  `_probe_encode_via` (`:375`) and `_encode_llama_cpp` (`:397`) both
  send a fixed `{"model","input"}`. `_probe_encode_via` also sends
  **no headers at all**, so it cannot be reused as-is against an
  authenticated endpoint — it needs a `headers=` parameter.
  llama.cpp rejects unknown body fields, so the `dimensions` key must
  not be added there.
  `text-embedding-3-large` is natively 3072 and the fleet width is
  1024, so the OpenAI legs **must** send `dimensions: 1024`.
  **Where that decision is made today is the bug.**
  `adapters/embedding/openai.py:206-220` gates the field on
  `model.startswith("text-embedding-3")` — a hard-coded vendor naming
  convention inside the shared substrate. Swap the model to
  `cohere/embed-v4`, `voyage-3-large` or anything self-hosted and the
  field is dropped **silently**: the provider answers at its native
  width and a mis-sized vector reaches the store. Replace the name
  check with a **declared capability on the leg** (`native_width`,
  `supports_server_truncation`), so the client sends `dimensions`
  exactly when the target width differs from the declared native
  width, and a leg that cannot truncate is either refused or
  truncated client-side.
  *(Verified 2026-12-26 — Oneiric `cf6f69b`: `OpenAIEmbeddingSettings`
  declares `native_width`, `supports_server_truncation` and
  `width_parameter`; `_width_request_field()` no longer checks the model
  name, and a leg that cannot request the width raises `LifecycleError`.
  `_probe_encode_via()` gained `headers=` and still sends only
  `{"model","input"}`, so llama.cpp never receives `dimensions`. Tests:
  `test_openai_dimensions_driven_by_capability_not_model_name`,
  `test_probe_encode_via_sends_headers`.)*
- [x] **The width parameter is per-vendor, so the leg must declare how
  it sets the width — not merely what the width is.**
  OpenAI's field is `dimensions`. Voyage's is `output_dimension`;
  Cohere's is `output_dimension` too, and Cohere's
  `/compatibility/v1/embeddings` endpoint lists `dimensions` under
  **"Unsupported parameters"** — a call through it drops the field
  and returns the default width. Gemini's native field is
  `output_dimensionality`; Vertex AI has no documented
  OpenAI-compatible embeddings endpoint at all; Ark's *text*
  endpoint has no width parameter (only its multimodal one does);
  and Nomic's endpoint is not OpenAI-shaped at all.
  **The dangerous case is silent**: a gateway forwards `dimensions`
  verbatim to a *generic* OpenAI-type custom provider, so a Voyage
  model behind one returns its 1024-dim default with no error
  and no warning — and the vector lands in a 1024-wide store
  looking entirely correct. *(That gateway was Bifrost, retired
  2026-11-27; the behaviour it exhibited is why the leg needs an
  explicit `width_parameter` declaration rather than an inherited
  default — the direct-OpenAI leg has to make the same guarantee.)*
  Bifrost renamed the field per upstream
  only for its *built-in* providers.
  So the leg's declared capability needs a third field alongside
  `native_width` and `supports_server_truncation`: **how the width
  is requested** (`width_parameter`, and whether the endpoint can
  set it at all). A leg whose endpoint cannot set the width is
  eligible only when its declared `native_width` equals the fleet
  width — otherwise it must be refused, not silently accepted.
  Perplexity's `pplx-embed-v1-*` is a trap of its own: its
  `encoding_format` enum is `base64_int8` / `base64_binary` only,
  with no float, so it needs a decode plus an L2 normalisation — the
  provider states that casting the int8 values to float "does not
  restore a full-precision embedding".
  *(Verified 2026-12-26 — Oneiric `cf6f69b`: the per-vendor field is a
  declared `width_parameter` (default `"dimensions"`; `output_dimension`
  / `output_dimensionality` configurable), and `None` with
  `supports_server_truncation=False` is refused unless `native_width`
  already equals the target width —
  `test_openai_dimensions_omitted_when_target_width_equals_native`,
  `test_openai_leg_refuses_width_its_capability_cannot_request`.)*
- [x] **Make the OpenAI-compatible leg generic over
  `(base_url, model, dimensions, auth)`.** The chain has separate code
  paths per provider today — `openai_gateway`, `openai_direct`,
  `llama_embed`, `llama_server` — each with its own request builder.
  Direct OpenAI, Cohere's OpenAI-compatible endpoint, a local
  llama.cpp server, or any future vendor should be **one leg type with
  four configuration values**, not four functions. *(2026-11-29: the
  `openai_gateway` path is deleted with the retired gateway; the leg list
  above it names one fewer path than it did.)* This is the change
  that makes a future provider a configuration edit rather than a new
  adapter module, and it keeps the self-hosted option alive as a
  *possibility* even though this machine cannot run one (Intel i5 at
  2.0 GHz, no CUDA — see §1.2).
  *(Verified 2026-12-26 — Oneiric `9f1fd98`:
  `oneiric/adapters/embedding/openai_compatible.py` defines one
  `OpenAICompatibleLegConfig` over `(base_url, model, dimensions, auth)`
  with shared `validate_width_capability`/request builder and an
  `OpenAICompatibleHTTPLeg`; `llama_cpp` uses the bare-root HTTP leg and
  `openai_direct` the shared leg config;
  `tests/adapters/embedding/test_openai_compatible.py`.)*
- [x] **Make the fallback a hard failure.** `initialize()` never raises;
  it always lands on the 384-wide mock (`:130-136`).
  `OpenAIEmbeddingAdapter.init()` (`openai.py:84-86`) already raises
  `LifecycleError` — and already *calls* `embed_text("initialization     test")`, so it is a real reachability probe. That is the natural
  gate; wire it into the chain.
  *(Verified 2026-12-26 — Oneiric `a708fa9`/`b1ba5b6`,
  `feat/oneiric-embedding-hard-failure`: `initialize()` raises
  `LifecycleError` when no semantic leg answers and leaves the service
  `uninitialized`; the mock fallback, its settings fields and
  `_generate_fallback_embedding` are deleted, and `embed_trace` propagates
  an encode failure (`test_embed_trace_propagates_encode_failure`).
  `OTelStorageAdapter.init()` awaits `self._embedding_service.initialize()`
  (`b1ba5b6`), so adapter startup fails when no leg is reachable
  (`tests/adapters/observability/test_otel_unit.py`).)*
- [x] **Add `FLEET_EMBEDDING_MODEL` / `_DIM` / `_SPACE` constants and a
  construction-time cross-check** that a configured width equals
  `FLEET_EMBEDDING_DIM`.
  *(Verified 2026-12-26 — Oneiric `cf6f69b`:
  `oneiric/adapters/observability/embedding_contract.py` defines the three
  constants and `EmbeddingService` re-exports them; `EmbeddingSettings` and
  `EmbeddingService.__init__` both reject a width other than
  `FLEET_EMBEDDING_DIM` (`test_embedding_settings_defaults_and_width_cross_check`,
  `test_embedding_service_rejects_non_fleet_width`).)*
- [x] **Widen the four hard-coded 384s in the observability subsystem.**
  They would reject every 1024-wide vector the new leg produces:
  `observability/models.py:31` `Vector(384)`;
  `observability/queries.py:55` `shape != (384,)`;
  `observability/migrations.py:22` `embedding VECTOR(384)`;
  `observability/settings.py:36` `embedding_dimension` (default 384,
  `le=1024`).
  *(Verified 2026-12-26 — Oneiric `cf6f69b`: all four now use
  `FLEET_EMBEDDING_DIM` — `models.py` `Vector(FLEET_EMBEDDING_DIM)`,
  `queries.py` shape check, `migrations.py` `VECTOR({FLEET_EMBEDDING_DIM})`,
  `settings.py` `embedding_dimension` default with `le=4096`.)*
- [x] **Raise the `le=1024` validation bounds — and note that the fleet
  width lands exactly on the current ceiling.** Four fields in the
  fleet cap a width at 1024: `EmbeddingCreate.embedding_dim` and
  `EmbeddingCreate.embedding` (mahavishnu
  `core/repositories/embeddings.py:78-83`, `ge=128, le=1024` and
  `min_length=128, max_length=1024`),
  `OTelStorageSettings.embedding_dimension` (oneiric
  `adapters/observability/settings.py:35-37`, `ge=128, le=1024`), and
  `SemanticConfig.embedding_dimension` (crackerjack
  `models/semantic_models.py:168-173`, `ge=128, le=1024`).
  **1024 passes all four exactly at the bound; 1536 and 3072 are
  rejected at construction.** That is not a reason to pick 1024 on
  its own — it is a reason to know the cost of any other width: the
  oneiric bound is the sharp one, because
  `mahavishnu/core/config.py:1035` subclasses
  `OTelStorageSettings` (`class OTelStorageConfig(_OneiricOTelStorageSettings)`)
  and loads it from `settings/mahavishnu.yaml:119`, so **a width
  above 1024 fails Mahavishnu's entire settings load until Oneiric
  releases.** Raise them to `le=4096` so the bound stops being a
  hidden ceiling on the contract.
  *(Verified 2026-12-28: Oneiric 0.43.1's `OTelStorageSettings`
  (`embedding_dimension`, `ge=128, le=4096`) and Crackerjack 0.97.3's
  `SemanticConfig` (`embedding_dimension`, `ge=128, le=4096`) carry the
  raised bound. Mahavishnu's `EmbeddingCreate.embedding_dim` (`ge=128, le=4096`) and `EmbeddingCreate.embedding` (`min_length=128, max_length=4096`) now match, and `EmbeddingUpdate.embedding` was raised
  the same way; `validate_embedding_vector` (run as both models' `after`
  validator and by `search_similar`/hybrid search) still rejects any
  width other than `EMBEDDING_DIMENSION` (1024), so the schema bound is
  the fleet contract range and the stored `vector(1024)` column stays a
  runtime check.)*
- [x] **Make `SubstrateSettings` the source of truth for the width, and
  add the missing validator.** `embedding__dim` (`:211-219`) and
  `warm__embedding_dim` (`:106-115`) both default **384**. Their
  bounds (`ge=64, le=4096`) **already admit 1536** — the problem is
  the default and the absence of a consumer, not the bound. Add a
  `model_validator` asserting `embedding__dim == warm__embedding_dim`;
  the docstring at `:216-218` already promises it and nothing
  enforces it. (The three `le=1024` bounds at `:132`, `:141`, `:230`
  are **HNSW `ef_construction`, HNSW `ef_search` and `batch_size`** —
  not dimensions. Leave them alone.)
  *(Verified 2026-12-26 — Oneiric `cf6f69b`: both defaults are
  `FLEET_EMBEDDING_DIM` (1024) and the new `_embedding_dimensions_agree`
  validator rejects a mismatch; `tests/test_substrate_settings.py` covers
  it. The HNSW `ef_construction`, `ef_search` and `batch_size` bounds were
  left alone.)*
- [x] **Wire or delete the substrate's `embedding__*` knobs.** They are
  declared, they resolve, and **nothing reads them** — a fleet-wide
  grep returns only the definitions and one test file. This plan's
  sibling `mahavishnu/docs/plans/2026-11-05-config-that-nobody-reads.md`
  already states the requirement (**REQ-DEAD-001/002/003**); the
  embedding knobs are the largest instance of it in the fleet.
  *(Verified 2026-12-26 — Oneiric `8976338`,
  `feat/oneiric-embedding-config`: `EmbeddingSettings.from_substrate()`
  reads every `embedding__*` knob (backend, model, dim, normalize,
  batch_size, timeout_seconds, endpoint_url) and maps it onto the selected
  leg; `test_from_substrate_llama_cpp_drives_service_requests` drives
  `EmbeddingService` from a `SubstrateSettings` instance.)*
- [x] **Reconcile `embedding__backend`'s vocabulary.** Its `Literal` is
  `["openai","fastembed","llama_server"]` — which matches neither the
  chain's actual leg names (`llama_cpp`, `minimax`, `model2vec`,
  `mock`) nor has a leg for `"fastembed"`. It cannot select anything
  until the vocabulary agrees.
  *(Verified 2026-12-26 — Oneiric `8976338`: `EmbeddingBackend` in
  `embedding_contract.py` is the shared
  `Literal["openai_direct","llama_cpp","minimax","model2vec","mock"]`
  used by both `SubstrateSettings.embedding__backend` (default `llama_cpp`)
  and `EmbeddingSettings.backend`, matching the legs `EmbeddingService`
  can select; `a708fa9` later narrows that `Literal` to the three semantic
  legs, dropping `model2vec` and `mock`.)*
- [x] **`EmbeddingSettings` is a plain `pydantic.BaseModel`, not
  `BaseSettings`** — it reads **nothing** from the environment today.
  It needs a `from_env()` factory (or to become a `BaseSettings`).
  *(Verified 2026-12-26 — Oneiric `8976338`: `EmbeddingSettings` is now a
  `pydantic_settings.BaseSettings` with `ONEIRIC__EMBEDDINGS__*` env
  prefix plus a `from_env()` factory for the nested `__` spelling;
  `test_embedding_settings_reads_flat_env_vars`,
  `test_embedding_settings_from_env_accepts_nested_spelling`.)*
- [x] `PgvectorAdapter`: add `halfvec` and HNSW; read the substrate's
  `warm__hnsw_*` parameters (today it creates **ivfflat** with
  `lists=100` and `PgvectorSettings` has no HNSW knobs at all, while
  `warm__hnsw_m` / `_ef_construction` / `_ef_search` are declared and
  read by nothing — the substrate advertises an ANN configuration it
  cannot deliver); derive the index name from the index method (today
  the fork's `{t}_embedding_hnsw_idx` and Oneiric's `{t}_embedding_idx`
  never collide, so switching a table silently leaves **two** ANN
  indexes on one column); detect a build-parameter mismatch, because
  `CREATE INDEX IF NOT EXISTS` matches on name only.
  *(Verified 2026-12-26 — Oneiric `4a4645b`: `PgvectorSettings` adds
  `index_type`, `vector_type`, and `hnsw_*`; `from_substrate()` reads the
  warm HNSW parameters; HNSW DDL and `halfvec` casts/opclasses are emitted;
  index names derive from method/opclass/parameters and stale ANN indexes are
  dropped; `tests/adapters/vector/test_pgvector_adapter.py` passes 41 tests.)*
- [x] **Pin the vector provider.** Unpinned `use("vector")` resolves to
  **agentdb** (priority 600), not pgvector (450) — and
  `settings/oneiric.yaml` pins only `queue: "redis-streams"`. The
  fleet intends pgvector for the warm tier; say so in config.
  *(Verified 2026-12-26 — Oneiric `8976338`: `settings/oneiric.yaml` pins
  `adapters.selections.vector: "pgvector"` alongside `queue`, and
  `tests/adapters/vector/test_pgvector_provider_pin.py` verifies the pin is
  load-bearing.)*
- [x] **`DuckdbHotStore` is not an adapter.** It is a plain class with no
  `AdapterMetadata`, is not exported from `vector/__init__.py`, and is
  unreachable through `use("vector", provider="duckdb_hot_store")`.
  Register it or document that it is deliberately out of the registry.
  *(Verified 2026-12-26 — Oneiric `8976338`: documented as deliberately out
  of the registry in the `duckdb_hot_store.py` module docstring and
  `docs/substrate.md` (a HotStore class, not a registered adapter); it stays
  unregistered.)*
- [x] ~~**Add an embeddings route to the Bifrost gateway.**~~ — **closed
  2026-11-29; re-scoped to the direct-OpenAI leg.** The gateway is retired
  (decision rule 10 in
  `docs/decisions/2026-11-27-native-llm-routing-service.md`), so there is no
  gateway route to add and no gateway key allowlist to widen. **The
  surviving requirement is the direct-OpenAI leg**: the fleet's embedding
  model is `text-embedding-3-large`, and the leg that serves it must be
  declared in the provider catalogue. `settings/models.yaml` declares **no
  `openai` provider today** — its providers are `minimax`, `llama_server`
  and `runpod_public` — so the `openai` leg is new work, owned by Phase 1
  of `docs/plans/2026-11-28-native-llm-routing-service-implementation.md`
  (Task 4 creates `oneiric/settings/providers.yaml`, Task 7 ships it in the
  wheel). This plan must not name an endpoint of its own: the catalogue is
  the single authority for the provider's base URL and credential.
- [x] ~~**The gateway's `cache_mode` is `semantic`, and it is NOT part of the
  fleet's embedding contract.** Its plugin was configured
  `embedding_model: text-embedding-3-small`, `dimension: 1536`,
  `provider: openai`, `threshold: 0.95`, `ttl: 30m`. It was an
  **LLM-response** cache: it embeds requests and responses to decide
  whether a cached response matches, and those vectors are its own
  cache keys, not the fleet's semantic vectors. It could therefore keep
  using `text-embedding-3-small` at 1536 whatever width the fleet's
  semantic model uses, **and changing the fleet's model did not
  invalidate its cache** — there was nothing to flush and nothing to
  repoint. The only coupling was that the model the plugin names must
  stay allowed for that provider key, and this plan adds a model
  rather than removing one. Note the known upstream issue where this
  plugin cannot resolve a local/custom embedding provider inside its
  `PreLLMHook` even when the same provider/model succeeds through
  `/v1/embeddings`, and its 8192-token input limit below.~~ — **closed
  2026-11-29**: the plugin is deleted with the gateway and its semantic
  cache (decision rule 1). The finding is kept as the record of why the
  gateway's cache was never part of the fleet's embedding contract.
- [x] ~~**Watch the gateway's 8192-token input limit.** The semantic-cache
  plugin does not truncate: 514 of 869 consulted requests failed on
  that limit. And the model must be in the provider key's `models: [...]`
  allowlist, or every attempt fails locally with `no_key_supports_model`.
  The direct `/v1/embeddings` round trip is verified live at 1024; the
  *plugin* path is the one with the limit.~~ — **closed 2026-11-29**: the
  plugin goes with the gateway, so there is no limit to watch. The general
  rule it recorded survives: a provider that cannot serve the fleet's
  model must be caught before the request is sent.
- [x] **Release, then the operator bumps each consumer's pin.** *(Landed 2026-12-27: Oneiric 0.43.0/0.43.1; all five consumers bumped `oneiric>=0.43.0` — mahavishnu `f51129ca5`, akosha `0d4464e`, session-buddy `63a54c8c`, crackerjack `a8053b7b`, mcp-common `71d9b19`.)*

### 3.3 Mahavishnu

**Live state:** the embedding backend resolves to **`mock` at 384 dims**
(`backend_name=mock`, `dimension=384`, `is_available()=False`,
`get_available_providers() == []`). The mock is not a fallback that
sometimes engages — it is what the running server uses.

> **Re-measured 2026-12-28:** this state is superseded in the tree.
> `mahavishnu/core/resilient_embeddings.py` sets
> `STANDARD_EMBEDDING_DIMENSION = 1024`, `settings/embeddings.yaml` selects
> `text-embedding-3-large` at 1024 dimensions, and the resilient client's
> mock tier is removed. A residual mock fallback still exists in
> `mahavishnu/core/embeddings.py` `EmbeddingService.initialize()` — check
> it against §5's "mock unreachable" gate.

#### Integration Contract

- **Triggered from**: the Mahavishnu server's embedding client and the
  `settings/embeddings.yaml` load, on every embedding request.

- **Returns to / updates**: `mahavishnu/core/embeddings*.py`, the
  embeddings settings, and the migration literals that carry the width.

- **Demonstrable by**: `get_available_providers()` is non-empty and
  `backend_name` is not `mock`;
  `pytest tests/unit/test_core_embeddings_oneiric.py -v` passes.

- **Rollback signal**: `backend_name=mock` again, or
  `dimension != 1024` — the chain fell through to the mock tier, and the
  width change would be 100% mock embeddings with one warning per call.

- **Observability added**: the tier the chain resolved and the dimension
  it settled on, recorded per embedding request.

- **Fulfils**: `REQ-FLEETSTD-006`, `REQ-FLEETSTD-007`,
  `REQ-FLEETSTD-008`.

- [x] **Adopt the shared embedding client** and delete the local
  `EmbeddingService` subclass in favour of Oneiric's — the August
  design's Phase 4 ("Simplify mahavishnu"), never done. Mahavishnu
  currently subclasses Oneiric's service but builds
  `_OneiricEmbeddingSettings()` from library defaults, so it never
  sees the fleet's settings either.

- [x] **Delete the dead config.** `EmbeddingConfig.provider` and
  `.model` (`mahavishnu/core/embeddings_oneiric.py:48-57`) have no
  effect: `EmbeddingService(provider=...)` at `:232` is
  *accepted-and-ignored* (`:149-158` — *"retained for API
  compatibility but ignored"*). `openai_model` (`:64`),
  `openai_api_key` (`:60`) and `model` (`:54`) are written and read by
  nothing. The `backend == "openai"` branch at `embeddings.py:218-221`
  is unreachable. This is `REQ-DEAD-001` again, in the same file.

- [x] **Remove the FastEmbed traces the dead-config work does not
  reach.** FastEmbed survives in two places that are not the dead
  config:
  \- `mahavishnu/ingesters/otel_ingester.py` carries its **own**
  embedder, separate from the shared service: `EmbeddingBackend.FASTEMBED`
  (`:61`), `FastEmbedWrapper` (`:126`), a guarded
  `import fastembed` (`:23-39`), and `_map_to_fastembed_model`.
  The guard is *always false* — `fastembed` is not a dependency —
  so the leg is unreachable, not merely unused.
  \- `mahavishnu/ingestion_cli.py` carries four CLI help strings
  advertising `"fastembed|openai"` as a provider choice.
  \- `settings/embeddings.yaml` sets `provider: fastembed` in a
  file nothing reads, and `settings/mahavishnu.yaml:414` comments
  `# auto, fastembed, openai` on a key that is accepted and
  ignored. A reader who finds either will believe FastEmbed is a
  live choice.
  `EmbeddingProvider.FASTEMBED` goes with `EmbeddingConfig.provider`
  in the same edit as the subclass removal; the OTel leg, the CLI
  strings and the two settings go with it.

- [x] **The committed `embeddings:` YAML block is unreachable.**
  `settings/mahavishnu.yaml:413` nests it under `embeddings:`, but
  `EmbeddingConfig` has no such sub-model and pydantic's
  `extra="ignore"` drops the nested dict — it only reads **top-level**
  `provider`/`model`/`openai_model` keys, which the file does not have.
  The file that *does* carry a correct block, `settings/embeddings.yaml`,
  is **never read** (only schema-validated,
  `mahavishnu/core/unified_config.py:24`). Also fix `load()`
  replacing rather than merging (`:173`) and its CWD-relative paths
  (`:168-171`).

- [x] **Remove the mock tier from `ResilientEmbeddingClient`.**
  `mahavishnu/core/resilient_embeddings.py:26-27` documents Tier 4 as
  *"Mock Embedding (last resort) — Non-semantic but functional"* and
  implements it at `:236-246`. It is live, via
  `mahavishnu/pools/memory_aggregator.py:66`. This is the clearest
  single violation of the fleet rule.

- [x] **Fix the ecosystem dimension constant.**
  `mahavishnu/core/resilient_embeddings.py:53`
  `STANDARD_EMBEDDING_DIMENSION = 384` → 1024, and
  `_validate_dimension` (`:206-222`) must *reject* a mismatch rather
  than count it. As it stands, a width mismatch returns `False`, every
  tier falls through, and `generate_embedding` lands on the mock tier
  (`:227-252`) — so a width change becomes **100% mock embeddings
  with one `logger.warning` per call**, and no error anywhere.

- [x] **Carry the width in the embedding cache key.**
  `core/embedding_cache.py:190` declares `model_version: str = "1.0.0"`
  and the cache key is `f"{model_version}:{text_hash}"` (`:347`) —
  it carries **no width and no space id**. A width change without
  bumping `model_version` serves stale-width vectors out of the L1/L2
  cache. The key must include the space id, not a hand-bumped
  version string.

- [x] **Raise `EmbeddingCreate`'s width bounds.**
  `core/repositories/embeddings.py:78-83` caps `embedding_dim` at
  `le=1024` and `embedding` at `max_length=1024`, while the column it
  writes to is `vector(384)`
  (`migrations/versions/V202604021200__initial_consolidated_schema.sql:166`).
  The check accepts widths the schema rejects — and
  `core/search/hybrid_search.py:623-639` writes the same table with
  **raw SQL**, bypassing `EmbeddingCreate` entirely, so a wide
  embedding reaches `vector(384)` with no validation gate at all.
  Two write paths, two different gates, one table: both must go
  through the contract.

- [x] **Delete the committed `bifrost:` block.** *(2026-11-29: the "or make
  it live" half is decided — the block is deleted, not revived. `bifrost` is
  not a `MahavishnuSettings` field and the gateway is retired, so there is
  nothing to make live.)*
  `settings/mahavishnu.yaml:111-113` (`route_qwen_code`,
  `ssl_show_warn`) is inert — `bifrost` is **not** a
  `MahavishnuSettings` field, and oneiric's `BifrostLLMSettings`
  (`oneiric/adapters/llm/bifrost.py:218-275`) is a `BaseSettings` with
  an env prefix that reads **env vars only**, never YAML. Same for
  `settings/local.yaml:86`.

- [x] **Make the pgvector fork a true subclass of Oneiric's.** It is a
  standalone 715-line class with zero `oneiric` imports
  (`mahavishnu/adapters/pgvector_adapter.py:143`), despite its own
  docstring at `:3`. Oneiric's adapter has **no HNSW**, no GIN index
  and no `created_at`/`updated_at`; the fork has all three and none of
  Oneiric's safety controls (namespace ACL, JSONB decode, injectable
  pool factory). **Do not ship that asymmetry.** Either port HNSW +
  GIN + timestamps *upstream* and delete the fork, or add the three
  safety features to the fork. **Deleting the fork on the stated
  rationale — "Oneiric's class supports HNSW per the verified source"
  (`docs/specs/2026-10-14-decision-adapter-category-design.md:596-598`)
  — would silently drop HNSW indexing.**

- [x] **Fix `ef_search`.** *(Done 2026-12-20, mahavishnu `0d312685c`:)*
  `SET LOCAL hnsw.ef_search = $1` (`:238`) was rejected by PostgreSQL —
  `SET` is a utility statement and takes no bind parameters — and ran on
  a different pooled connection from the query (`:236` vs `:259`). Now
  `SELECT set_config('hnsw.ef_search', $1, true)` runs on the query's
  connection inside one explicit transaction. The configured value has
  **never** reached a query before this.

- [x] **Add a real-Postgres integration test for that path.** The
  `AsyncMock` harness structurally cannot catch a SQL syntax error —
  which is why the bug survived. *(Still open 2026-12-20: the repo has
  no real-Postgres integration-test pattern or skip convention; the
  mock tests now pin the SQL text, parameter, connection and call order.)*

- [x] **Fix the JSONB decode.** *(Done 2026-12-20, mahavishnu
  `0d312685c`:)* asyncpg returns JSONB as `str`;
  `register_vector` registers no jsonb codec. `otel_ingester.py:986`
  did `result["metadata"].get(...)` on a `str` and raised
  `AttributeError`, which the MCP tool's broad `except Exception`
  swallowed into an empty result list. The pgvector adapter now decodes
  str metadata in its read paths, and `_search_pgvector` decodes
  defensively.

- [x] **Make the MCP tool path honour `storage_type`.** *(Done
  2026-12-20, mahavishnu `0d312685c`:)*
  `mahavishnu/mcp/tools/otel_tools.py:166,381,421` constructed
  `OtelIngester(...)` without `storage_type` or `pgvector_dsn`, so the
  server always used DuckDB regardless of the XDG
  `otel_ingester.storage_type: postgresql`. All three sites now forward
  the config's `storage_type` and `pg_url`.

- [x] **Stop reporting a hardcoded backend.** *(Done 2026-12-20,
  mahavishnu `0d312685c`:)* `mahavishnu/mcp/tools/otel_tools.py:203` and
  the default at `:36` returned the literal `"duckdb_hotstore"`; the
  envelopes now derive the label from the configured storage type.
  *(Follow-up resolved 2026-12-20, mahavishnu `975284994`:
  `mahavishnu_otel_ingester_stats` now probes DuckDB only when the
  configured `storage_type` is duckdb; for postgresql it returns
  `status: "not_probed"`, `hot_store_path: None` and
  `storage_backend: "postgresql_pgvector"` without importing or opening
  `HotStore`.)*

- [x] **Fix the live `mahavishnu_hybrid_search` break.** *(Done
  2026-12-20, mahavishnu `50f8bce34`:)*
  `mahavishnu/core/database.py:74-83` defaults `ssl_mode="prefer"` and
  `_get_ssl_config()` (`:238-253`) returned `True` for `"prefer"`, which
  asyncpg 0.32 treats as required verified TLS; against a local
  non-TLS Postgres the tool errored with
  `[MHV-002] Unexpected database error: PostgreSQL server at "localhost:5432" rejected SSL upgrade`.
  `"prefer"` now returns asyncpg's `"prefer"` mode (try TLS, fall back to
  a plain connection); `"disable"`/`"require"` unchanged. Tests cover all
  three modes and the pool-connect kwarg.

- [x] **Re-embed the live pgvector table.** In the `mahavishnu` database,
  `public.vectors_otel_traces` holds **7 rows, all 384-dim**, with the
  fork's exact schema and its HNSW (`m=16, ef_construction=64`) and GIN
  indexes. The rows carry `task.class` values of
  `CODE_GENERATION`/`REASONING`/`SEARCH` — **never** `mcp_tool_call` —
  and are from a manual run, not a live feed. A 1024 move needs a new
  column or table plus a re-embed; the rows cannot be reused.
  *(Done 2026-12-21: all 7 rows re-embedded from `metadata.content` with
  `text-embedding-3-large` at 1024 dims and
  `public.vectors_otel_traces.embedding` migrated to `vector(1024)` with
  its HNSW and GIN metadata indexes verified; live
  `search.document_embeddings` also migrated via V202612210001 +
  V202612210002.)*

- [x] **Promote `transcript_path` and `prompt_id` to the top level of the
  hook payload.** *(Done 2026-12-20, mahavishnu `86da55807`:)*
  `CanonicalEnvelope` now carries `transcript_path` and `prompt_id` at
  the top level, populated by `_normalize` from the payload top level or
  nested `raw` (first non-None wins). `raw.prompt` and `raw.tool_response`
  remain unread (follow-up).

- [x] **Register the `hook_bridge_feed`.** *(Done 2026-12-20, mahavishnu
  `86da55807`:)* the repo has no named health-monitor registry, so the
  bridge follows the other feeds: `mahavishnu/mcp/hook_bridge_feed.py`
  module-singleton state installed in the MCP post-start lifespan and
  reported by `/health` as `checks.hook_bridge`; `_publish` records
  cycles/failures (running-loop publishes via a task done-callback). An
  injected `_health_monitor` still takes precedence. *(Known limitation:
  hook subprocesses do not see the server's feed state; cross-process
  persistence is a follow-up design decision.)*

- [x] **Delete the dead `HNSWIndexConfig`, `core/vector_search.py` and
  `scripts/setup_otel_storage.sh`.** *(Done 2026-12-20, mahavishnu
  `47c0ed87f`:)* removed `HNSWIndexConfig`, `OTelStorageConfig.hnsw` and
  its export/tests; deleted `core/vector_search.py` (+ its tests and
  orphan-baseline entry); deleted the 0-byte script and repointed the
  three observability docs and example to first-use schema creation.

- **Progress 2026-12-21:** the 11 embedding-chain bullets above landed on
  mahavishnu main across four reviewed slices: `fe71032f0` (shared client
  wired to fleet settings and width enforcement, dead embedding config,
  FastEmbed traces, YAML layering; bifrost block verified gone),
  `41186c41e` (mock tier removed, 1024 constant, width mismatch raises),
  `5d89c9c60` (embedding-space cache key, EmbeddingCreate bounds + new
  `vector(1024)` migration, hybrid_search width validation), `1aaafd7cb`
  (pgvector adapter is a true Oneiric subclass + real-Postgres ef_search
  test). Follow-ups landed 2026-12-21: `41d0d6eb3` (document_embeddings
  metadata column migration), `837310446` (FastEmbed stale docs),
  `991659881` (benchmark scripts on the no-mock 1024 contract),
  `3e18a4198` (observability docs/alerting rules/CACHE_POLICY space-id
  key), `3eacd69a2` (hook-bridge feed cross-process persistence).
  Issue-resolution fixes 2026-12-21: `6c765f51d` + `2ae2a0485` (Akosha MCP
  registered tool names, `CallToolResult` unwrapping, cancellation
  handling, and shared `mcp_result` helper across all Akosha call sites),
  `bd20172bc` (asyncpg JSONB codec on the shared `Database` pools),
  `a9ed2d227` (`CallToolResult` unwrap in embedding callers). Live DB:
  `search.document_embeddings` widened to `vector(1024)` with `metadata`
  column applied, and `public.vectors_otel_traces` 7 rows re-embedded and
  migrated to `vector(1024)`. Remaining follow-ups: Akosha still serves
  384-dim embeddings until its fleet-width work lands; the skipped live
  smoke test still uses old Akosha names/args.

### 3.4 Akosha

Plan M (`akosha/docs/plans/2026-11-17-unified-pgvector-warm-tier.md`) holds
the detail. The fleet-relevant additions:

#### Integration Contract

- **Triggered from**: Akosha's hot-store migration and the warm-tier
  service, on every warm-store write.

- **Returns to / updates**: `akosha/storage/warm_store.py` — the DDL that
  carries the width — and the `conversations` table it indexes.

- **Demonstrable by**: `pytest akosha/tests/ -k warm -v`; and the warm
  tier returns rows at the fleet width rather than rejecting the cast.

- **Rollback signal**: DuckDB's *"Cannot cast list with length N to
  INT8[M]"* reappears — the DDL still says `INT8[384]` while the vectors
  are 1024-wide, and the exception is swallowed, so the warm tier
  quietly stops migrating.

- **Observability added**: the warm-tier migration's row count and age,
  so a tier that stopped migrating is visible rather than silent.

- **Fulfils**: `REQ-FLEETSTD-009`, `REQ-FLEETSTD-010`.

- [ ] **Phase 0** — adopt Oneiric's client; delete `BACKEND_DEFAULT_DIMS`;
  rebuild `conversations` at 1024 (it holds 0 rows, so this is close to
  free; `hot.db` is 894 MB and needs `hot.db` **and** `hot.db.wal`
  backed up together).
  *(Code path done in `027f19d`/`c9b6b84`; live `warm.db` remains a 0-row `BIGINT[384]`. On 2026-12-26 Akosha was restarted via `mcp-ctl` and was healthy, but `warm.db` stayed `BIGINT[384]` (0 rows) because the running Akosha uses installed Oneiric 0.42.1, which fell back to mock (384) and lacks the fleet contract/direct-OpenAI leg. The live rebuild is now blocked on the Oneiric release + consumer pin, not merely a restart.)*

- [x] **Parameterize the one hard-coded width left in Akosha's executable
  path: `embedding INT8[384]`** at `storage/warm_store.py:77`.
  `WarmStore.__init__` (`:49`) takes **no dimension parameter at
  all**, so the DDL cannot be parameterized today — and DuckDB
  rejects the cast outright (verified: *"Cannot cast list with length
  1024 to array with length 384"*). This breaks every hot→warm
  migration, and the exception is **swallowed** at `storage/aging.py:253`
  (`except Exception` → `stats.errors += len(batch)`), so the aging
  tier quietly stops migrating and reports only an error count.
  `create_warm_store` (`storage/__init__.py:243`) must thread the
  resolved dimension through, mirroring `PgvectorWarmStore`.
  **This single line breaks the fleet** — it is the first thing to
  fix.
  *(Done 2026-12-21 in `027f19d`: `WarmStore` DDL parameterized, `create_warm_store` threads resolved dim, `initialize()` reconciles existing schema width — empty rebuild, non-empty loud error.)*

- [x] **Fix the ingestion worker's zero-vector fallback.**
  `ingestion/worker.py:564` writes `embedding=conv.get("embedding",     [0.0] * 384)` — a 384-wide fallback regardless of the schema. At the
  fleet width a payload with no `embedding` key produces a
  wrong-width zero vector → `ValueError` from `HotStore.insert` →
  caught at `:580` → **the conversation is silently dropped**.
  *(Done 2026-12-21 in `027f19d`: worker derives missing-embedding width from hot-store schema/fleet resolver instead of `[0.0] * 384`.)*

- [x] **Fix the byte-accounting constants.** `storage/aging.py:144` and
  `:246` add a flat `2500` bytes per record ("int8 embedding (384B)").
  At the fleet width that under-reports. Derive it from the width.
  *(Done 2026-12-21 in `c9b6b84`: derived `1548 + 3*width` per record — 4620 bytes at 1024.)*

- [x] **Widen `akosha_store_memory`'s dimension check.**
  `mcp/tools/session_buddy_tools.py:138-145` compares the incoming
  width against a hardcoded 384 and, on a mismatch, **logs a warning
  and proceeds** — it does not reject. Only a `None` embedding is
  rejected, and its error message ("must be a 384-dimensional vector")
  is itself stale. So this does **not** block Session-Buddy's push;
  it fires a misleading warning on every push at the fleet width.
  Fix it to check the fleet width against the *contract*, not a
  literal — and against the **live schema width**, not a second
  literal, or the check and the column disagree in both directions.
  It also discards ten lineage fields (`:26-42`), so the
  pushed rows carry no provenance — the same vocabulary problem the
  aging filter has.
  *(Done 2026-12-21 in `c9b6b84`: validates contract + live schema width and rejects mismatches; preserves ten lineage fields; stamps `task_class=session_memory`.)*

- [x] **Carry the space id on every stored vector.** The warm tier's
  `public.vectors_otel_traces` has no width column and no model
  column, and Crackerjack's `embeddings` table has neither. Without
  them, "which rows came from the old model?" is a guess rather than
  a query, and a model change becomes a blind rebuild. Add
  `embedding_model` and `embedding_dim` (or a single `space_version`)
  to every vector-bearing table, write them on every insert, and
  assert the pair on read. This is the difference between a re-embed
  being a `DELETE` and it being a `SELECT ... WHERE`.
  *(Verified 2026-12-26 — Crackerjack `1cb0b9ca` (`feat/cj-vector-space-id`):
  adds `embedding_model` and `embedding_dim` to the `embeddings` table,
  writes the pair on every insert, validates on read/search and raises
  `EmbeddingSpaceMismatchError`. Akosha `6622b58`
  (`feat/akosha-vector-space-id`): adds both columns to the DuckDB
  hot/warm `conversations` tables, stamps them on every insert, validates
  the pair on read/search, and records them in pgvector metadata; adopts
  Oneiric's `FLEET_EMBEDDING_*` constants (`cf6f69b`,
  `feat/oneiric-embedding-width`) when present. Tests:
  `tests/unit/storage/test_embedding_space_persistence.py` (Akosha),
  `tests/unit/services/test_vector_store.py` (Crackerjack).)*

- [x] **Add the rerank stage to the retrieval pipeline.**
  `retrieve (vector) → fuse with FTS (RRF) → rerank → top-k`. The
  rerank leg is a separately configured model with **its own** space
  id, deliberately *not* the index space (§1.2), so the ranker can be
  changed without re-embedding the corpus. Today the stage is a
  documented pass-through that reports its configuration; the
  populator is deferred (§1.2). `/health` reports the index space and
  the ranker's model and space id separately, and the search response
  carries `rerank: {model, applied, reordered}` so the stage is
  observable rather than invisible.
  *(Verified 2026-12-26 — Akosha `ccdd470`: stage boundary in
  `akosha/processing/rerank.py` (pass-through; populator deferred); search
  response carries `rerank: {model, applied, reordered}`; `/health`
  `checks.retrieval` reports index and ranker spaces separately; tests
  `tests/unit/processing/test_rerank.py`,
  `tests/unit/mcp/test_search_rerank.py`,
  `tests/unit/test_health_retrieval_space.py`.)*

- [x] **The Redis subscriber.** Per-process consumer name → XAUTOCLAIM the
  660 pending entries → delete the 405,790 stale consumers in pages →
  decode `{channel, headers, payload}` → drop the
  `payload["version"] == "1.0.0"` check → **widen the topic filter to
  the `bodai.hooks.*` channels** → read the PEL, not `>`. Log decode
  failures; a silent drop is how a retired producer survived unnoticed.
  *(Done 2026-12-21 in `d07ccb0`: `bodai.hooks.*` widening, version gate dropped, per-process consumer names, startup `XAUTOCLAIM` PEL drain + periodic sweep with 600s maintenance client and paged stale-consumer cleanup; `>` kept for new-message delivery.)*

- [x] **The false-negative health flag.** `subscriber_wiring.py:128` reads
  `.running` off the *orchestrator*, which has no such property — it
  exists only on the inner subscriber. So `_event_subscriber_running`
  is always False while the consumer is demonstrably alive.
  *(Done 2026-12-21 in `d07ccb0`: wiring reads the inner subscriber's running state.)*

- [x] **The analytics instance that is never initialised.**
  `group_registers.py:73` creates a **second** `TimeSeriesAnalytics()`
  that never gets `initialize()`d, while the real one
  (`server.py:931-934`) is only used at shutdown. **47,386 rows sit in
  `~/.akosha/state/metrics.db` and are never loaded**, so four
  advertised analytics tools return "Insufficient data". A one-line
  wiring fix turns four dead tools into working ones.
  *(Done 2026-12-21 in `4f8a793`: group registers reuse the lifespan-initialized `TimeSeriesAnalytics`; analytics tools see the loaded store.)*

- [x] **The metadata conventions.** `AgingService` filters
  `metadata->>'task_class' = 'mcp_tool_call'` — a *span* vocabulary —
  over a table holding both spans and memories. The Session-Buddy
  push path sets no `task_class` and discards ten lineage fields
  (`session_buddy_tools.py:26-42`). Settle the vocabulary **before**
  building the writer, or the writer produces rows no consumer can see.
  *(Done 2026-12-21 in `c9b6b84`: shared `mcp_tool_call`/`session_memory` constants, aging filter matches top-level or nested task_class over spans and memories, pushed rows carry lineage.)*

- [x] `suppress(Exception)` around the feed count (a raised query reads as
  zero); `local_traces_feed` counts `query_traces` only while claiming
  `spans_substrate` too; `metrics_substrate` has 1,000 rows and **no MCP
  tool reads it**; `fitness_analyzer` has no `declared_pairs`;
  `discover_tools` is mcp-common's, not Akosha's.
  *(Verified 2026-12-26 — Akosha `a12277c`, `feat/akosha-feed-truthfulness`:
  the first two landed in `4f8a793`; `a12277c` adds `MetricsQuery` and the
  bounded newest-first `akosha_search_metrics` MCP tool over
  `metrics_substrate`, the curated `spans_substrate.declared_pairs`
  inventory in `settings/akosha.yaml` using the real
  `mcp_tool_call:<tool>` emitter vocabulary, an empty-inventory
  distinction in `akosha_run_fitness_analysis`, `local_traces_feed`
  timestamps and last-error derived from the OTLP receiver instead of the
  code-graph poller, and a pinned mcp-common `discover_tools` input-schema
  contract. Tests: `tests/unit/storage/test_metrics_query.py`,
  `tests/unit/mcp/test_search_metrics_tool.py`,
  `tests/unit/mcp/test_fitness_wiring.py`,
  `tests/unit/test_health_feed_counts.py`,
  `tests/unit/test_wiring.py::test_w0_discover_tools_schema`.)*

- [ ] **Phase 2** — the unified pgvector warm tier.

**Progress 2026-12-21 (Batch 8):** landed on akosha main: `c9b6b84` (store-memory), `4f8a793` (analytics-feeds), `d07ccb0` (redis-subscriber), `027f19d` (warm-width), each independently reviewed. Still open: Phase 0 live warm.db rebuild/server restart, stored-vector space ids, rerank stage, metrics_substrate tool/declared_pairs decisions, Phase 2.

**Verified 2026-12-26:** stored-vector space ids landed on akosha main in `6622b58` and crackerjack main in `1cb0b9ca`, the rerank stage boundary in `ccdd470`, and feed truthfulness (`akosha_search_metrics`/`MetricsQuery`, `declared_pairs` inventory, trace-feed timestamps, fitness truthfulness, `discover_tools` schema pin) in `a12277c` (see the ticked boxes above). Still open: Phase 0 live warm.db rebuild (blocked on the Oneiric release + consumer pin), Phase 2.

### 3.5 Session-Buddy

Session-Buddy has the fleet's **best** embedding chain and its **worst**
failure modes. The chain resolves a real provider (the direct-OpenAI leg,
HTTP 200, live vector — the Bifrost leg it used to resolve was retired on
2026-11-27) and every failure is silent. It is also the component
closest to Les's original design intent — a central store that every
machine pushes conversations to — and the furthest from it in practice:
**156 rows, every one a synthetic marker, `source_type` NULL on all of
them, zero real conversation turns.**

**What works today**

| Thing | State |
|---|---|
| ~~`openai_gateway` leg (Bifrost)~~ | **retired 2026-11-29** — the leg is deleted with the gateway |
| `openai_direct` leg | live (eligible) |
| `llama_embed` leg | live (eligible) — but a *different vector space* |
| `llama_server` leg | **skipped** — declared 4096 ≠ 768, and nothing on :8081 |
| Width served | **768**, not 1024 |
| MCP tools registered | **227** (215 `session_buddy_*` + 12 bare) |
| Search surface | functionally live, **semantically empty** |

**The two-constant trap (M1 — blocks everything else).**

`session_buddy/memory/embedding_dim.py:39` holds
`DEFAULT_EMBEDDING_DIM = 768`, and `reflection/embeddings.py:55` binds
`EMBEDDING_DIM = DEFAULT_EMBEDDING_DIM` — an alias, so those two are
already in lockstep. The stray literal is
`reflection/embeddings.py:81`: **`OPENAI_EMBEDDING_DIM = 768`**, written
out by hand. The chain's legs declare their widths from that constant
(`_PROVIDER_LEGS`, `:379-384`), and `_eligible_legs` (`:392-405`) admits
a leg only when `leg.width == EMBEDDING_DIM`.

Live-probed consequence: raising only `DEFAULT_EMBEDDING_DIM` to 1024
moves `EMBEDDING_DIM` to 1024 while every leg still *declares* 768
(OpenAI), 768 (`llama_embed`) or 4096 (`llama_server`). **No leg is
eligible; the chain returns `None` for every request**
(`chain result (width=1024): None`) and every write degrades to a NULL
embedding. The November plan's fleet-width check (B6, `:744-748`) reads
only `memory/embedding_dim.py:39` — which is exactly the constant that
*looks* right and is not the one that breaks. **The two literals must
move in one change, and the check must read both.**

**The three silent gates.** Session-Buddy has three independent places
where an embedding can be lost, none of which raise:

1. **Eligibility** (`_eligible_legs`, `:392-405`) — filters by declared
   width, no network.
2. **Validation** (`_try_http_embedding_providers`, `:428-441`) —
   length-checks the response and rejects on mismatch.
3. **Coercion** (`coerce_embedding`, `memory/embedding_dim.py:44-77`) —
   drops the vector **at the write boundary**: the row is still stored,
   the instance still reports healthy.

There is **no startup gate**. `initialize_embedding_system()`
(`embeddings.py:581-590`) is a no-op stub, and every startup path in
`server_optimized.py` explicitly must *not* block startup (`:212`, `:218`,
`:229`, `:248`, `:296`, `:312`). The embedding gate must be the
deliberate exception to that pattern.

There is **no embedding health feed**. `get_embedding_system_info()`
(`embeddings.py:538-575`) computes exactly the right diagnostic —
active provider, eligible and skipped legs, provider URLs — and is
exported to **nothing**. `/health` carries two feeds (`skills_signer`,
`bodai_events`); the latter is stale-but-green (its publisher has been
idle since boot, and `health()` returns true on `entities_count > 0`).

#### Integration Contract

- **Triggered from**: the Session-Buddy server's reflection and embedding
  chain, and the checkpoint push on every session end.

- **Returns to / updates**: `session_buddy/reflection/embeddings.py`,
  `session_buddy/memory/embedding_dim.py`, and the conversation store the
  corpus reaches.

- **Demonstrable by**: `get_embedding_system_info()` reports a real
  provider and one width, with an empty `skipped_providers`; and the
  store holds real turns — `source_type` is not NULL on any row.

- **Rollback signal**: `skipped_providers` is non-empty — the OpenAI legs
  went ineligible because the width constant moved and the duplicate did
  not, so the chain silently has no provider.
  *(The explicit bullet keeps `llama_server` at 4096, so `skipped_providers` legitimately lists it; the real rollback signal is `openai_direct` absent from `eligible_providers`.)*

- **Observability added**: the resolved provider and dimension on the
  embedding span.

- **Fulfils**: `REQ-FLEETSTD-011`, `REQ-FLEETSTD-012`.

- [x] **Move 768 → 1024 in both constants, atomically**
  (`memory/embedding_dim.py:39` **and** `reflection/embeddings.py:81`).
  Leaving `llama_server` declared at its true 4096 and `llama_embed`
  at 768 is *correct* — they then become ineligible, which is the
  intended outcome, not a bug to fix.
  *(Done 2026-12-21 in `65b877f2`: `DEFAULT_EMBEDDING_DIM=1024`; `OPENAI_EMBEDDING_DIM` now bound to it, single source of truth.)*

- [x] **Point the request body at the fleet model and width.** Both OpenAI
  legs send `{"model", "input", "dimensions": OPENAI_EMBEDDING_DIM}`
  (`reflection/embeddings.py:323` and `:339`), and the model names
  come from `OPENAI_EMBEDDING_MODEL` (the `BIFROST_EMBEDDING_MODEL`
  variable went with the gateway on 2026-11-27),
  both defaulting to `text-embedding-3-small`. Change the default to
  **`text-embedding-3-large`** and keep `dimensions` — 3-large is
  natively 3072, so `dimensions: 1024` is now **required**, not
  optional (§1). The field is what makes the *same* width reachable
  from a model of a different native width, so it stays part of the
  request; what changes is that it is now load-bearing. Note the
  current bug it papers over: today that field asks
  `text-embedding-3-small` for a **768-wide truncation of a
  native-1536 model**, so the fleet has been running a lossy vector
  and calling it the model's width.
  *(Done 2026-12-21 in `65b877f2`: direct OpenAI default `text-embedding-3-large` with `dimensions=1024`; retired Bifrost gateway and `BIFROST_EMBEDDING_MODEL` removed.)*

- [x] **Add the hard startup gate.** A `verify_provider_reachable()` that
  probes the eligible legs and returns the serving leg + width; the
  lifespan calls it and **aborts startup** on failure. The failure
  message must name both ("no real embedding provider reachable;
  required width 1024"). Do not follow the surrounding
  swallow-everything pattern.
  *(Done 2026-12-21 in `4b3e35d1`: pre-yield `verify_provider_reachable()` in `session_lifecycle` aborts with `no real embedding provider reachable; required width 1024`. Live service remains stopped pending a working Session-Buddy OpenAI key — the `~/.config/secrets.env` key returns HTTP 429 while the Oneiric inline key works in-process.)*

- [x] **Add an embedding health feed** and expose `get_embedding_system_info()`
  via an MCP tool and in `/health` (mirroring the `skills_signer`
  pattern at `server_optimized.py:460-475`). The feed reports the
  **index space** and the **ranker's** model and space id separately
  (§1.2) — a single space id cannot express both.
  *(Done 2026-12-21 in `4b3e35d1`: lifespan-owned `embedding` feed in `/health` reports canonical fields plus separate `index_space`/`ranker`; `session_buddy_get_embedding_system_info` registered in all profiles (86/152/227 tools); pre-existing health idempotency test fixed.)*

- [x] **Stop storing embedding-less rows.** `coerce_embedding` and the
  write path (`adapters/reflection_adapter_oneiric.py:1284-1292`)
  must raise on a missing or wrong-width vector, not log a warning
  and store a degraded row.
  *(Done 2026-12-21 in `65b877f2`: `coerce_embedding` raises; adapter, legacy `ReflectionDatabase`/storage, persistence, KG and entity-extraction paths reject missing/wrong-width vectors; explicit `enable_embeddings=False` escape hatch documented; integration provider stub added.)*

- [x] **Rebuild the database at 1024.**
  `scripts/migrate_embedding_dim.py --to-dim 1024 --replace --re-embed`.
  **Without `--re-embed` the database comes back 100% NULL-embedded**
  (the script drops every vector, `:235-236`). Stop the server first
  — DuckDB is single-writer. 313 vectors in a 53 MB database, so the
  rebuild is cheap.
  *(Done live 2026-12-21: `reflection.duckdb` migrated 768 → 1024 — 1,293 rows migrated, 58 indexes verified, backup at `~/.local/share/session-buddy/reflection.duckdb.pre-migration.bak`; 466 rows re-embedded with zero NULL embeddings in `conversations_v2`/`reflections_v2`. Live FK-ordering bug found and fixed in `92cd37a0`.)*

- [x] **Migrate the BLOB-backed embeddings separately.** The script only
  sees `FLOAT[N]` (`:96-120`). `skill_invocation.embedding` and
  `centroid_embedding` are BLOBs; `EMBEDDING_BYTES` must go to 4096
  at 1024 (`storage/skills_embeddings.py:46-47`) and every existing
  blob must be re-embedded and re-packed, or `unpack_embedding`
  (`:98-99`) raises.
  *(Done 2026-12-21 in `4512b3df` + `92cd37a0`: migration script detects/clears/repacks DuckDB BLOB columns and migrates SQLite skills-store invocation/centroid blobs via `--skills-db` with provider probe/rollback/replace safeguards; live `~/.session-buddy/skills.db` has no tables; DuckDB centroid blobs are explicitly rejected rather than silently cleared.)*

- [x] **Remove the `llama_embed` leg from the fleet chain.** It is
  width-eligible at 768 alongside the two OpenAI legs, but it is a
  *different model in a different vector space* — the same width, a
  different meaning, silently mixable.
  *(Done 2026-12-21 in `65b877f2`: `llama_embed` and retired Bifrost `openai_gateway` embedding legs/helpers removed; `llama_server` remains at 4096 and skipped.)*

- [x] **Adopt the shared client, or pin SB's chain to the same constants
  and the same startup-failure rule.** Two embedding clients is the
  problem; SB's chain is currently the best of them, which is why it
  is worth keeping — but it must obey the same contract.
  *(Done 2026-12-21 in `65b877f2` + `4b3e35d1`: Session-Buddy's chain pinned to the fleet width/model/dimensions and startup-failure rule; no cross-repo shared client added.)*

- [x] **Fix the push client — five defects, not one.** The current push
  does not reach Akosha at all:
  1\. `storage/akosha_sync.py:191` uses `config.cloud_endpoint` — the
  **Cloudflare R2 S3 endpoint** — as the Akosha base URL.
  2\. `:1067` appends `/mcp/v1`; Akosha mounts `/mcp` only (404).
  3\. **The tool names do not exist.** The live Akosha server
  registers 39 tools, and only two are in the store family:
  `akosha_store_memory` and `akosha_batch_store_memories`.
  Session-Buddy calls `store_reflection` (`:540`),
  `create_entity` (`:700`), `create_relation` (`:732`) and
  `batch_store_memories` (`:981`) — none of them unprefixed, and
  **`create_entity` and `create_relation` have no counterpart on
  the Akosha side at all**, prefixed or not. The knowledge-graph
  write path Session-Buddy intends has no receiver; it has to be
  designed, not renamed.
  4\. `storage/akosha_config.py:222-224` reads `HOSTNAME`, which macOS
  does not export into a launchd process — the live `system_id` is
  **`"unknown-system"`**, not the hostname. `socket.gethostname()`
  is the fix (as `bodai_events_publisher.py:191` already does).
  5\. Akosha's dimension check compares against a hardcoded 384
  (`akosha/mcp/tools/session_buddy_tools.py:138-145`). It only
  **warns** — it does not reject — so it does not block the push,
  but it fires a misleading warning on every row. Fix it
  alongside Akosha's own width move; Session-Buddy should not
  paper over it.
  A **second** URL defect lives in `sync.py:521-527`
  (`POST {akosha_url}/store_memory` → 404); it must be an MCP
  `tools/call` to `/mcp` with the tool name `akosha_store_memory`.
  *(Done 2026-12-21 in `84affac0`: real MCP streamable-HTTP session client (`akosha_mcp.py`); both push paths use registered `akosha_store_memory`/`akosha_batch_store_memories`; `sync.py` store path posts MCP `tools/call` to `/mcp`; `system_id_resolved` hostname fixed; Akosha dimension check fixed. KG entity/relationship writes have no Akosha receiver and are explicitly reported unsupported with zero counts — receiver design remains.)*

- [x] **Interim path: use the MCP tool directly**
  (`akosha_batch_store_memories`) — it is already reachable and its
  payload matches the existing serializer. Land the HTTP-push repair
  as the automated path once Akosha's width moves to 1024.
  **Do not use Redis** — the Redis path publishes only `task.*`
  envelopes and a heartbeat, never conversation content.
  *(Done 2026-12-21 in `84affac0`: direct MCP `tools/call` path uses `akosha_batch_store_memories`/`akosha_store_memory`; no Redis; live read-only handshake verified and unavailable-server paths fail cleanly.)*

- [x] **Build the transcript ingester from the Pax session source.**
  The receiving schema is ready (`source_type` CHECK, the
  `claude_turn` category, `turn_parent_id`, and an adapter writer that
  takes `source_type`); the *producer* is missing. The legacy
  `bodai.hooks.*` Claude Code hook stream carried `transcript_path` and
  `session_id`, but under the Pax-only direction
  (`docs/decisions/2026-12-14-pax-only-worker-surfaces.md`) session capture
  needs Pax-side triggers before the Claude hooks are removed. Produce the
  corpus from Pax sessions/Pax hooks (and update the source-type/category
  vocabulary as needed), not from a new Claude-only ingester. Until one of
  these ships, `conversations_v2` stays 156 synthetic markers and every
  semantic search over it is meaningless.
  *(Ingester built 2026-12-21 in `2257f26e`: `session_buddy/ingesters/pax_transcript_ingester.py` reads Pax hook JSONL and writes `pax_session`/`claude_turn` turns with provenance and idempotency; schema vocabulary migration added. Still pending: live corpus ingest/backfill and automatic trigger wiring; live `conversations_v2` remains 194 pre-existing `source_type` NULL rows.)*
  *(Verified 2026-12-26: automatic trigger wiring landed in Session-Buddy `e8ac80f0` (`session_buddy/mcp/pax_transcript_lifespan.py`, settings fields in `SessionConfig`, lifespan start/stop in `server_optimized.py`). A live Session-Buddy restart/backfill on 2026-12-26 confirmed `conversations_v2`: 2,724 total conversations, 2,724 with embeddings (100% coverage), 2,540 recent in 7 days, with the WAL completing.)*

- [x] **Route the MCP `store_conversation` path through the
  provenance-capable writer** — the current path writes no
  `source_type`, so the manual tool would still write NULL provenance
  even after the ingester lands.
  *(Done 2026-12-21 in `eda40ecd`: manual MCP `store_conversation` and manual checkpoints persist `source_type="manual"`/`category="context"` through the provenance-capable writer; automatic checkpoints and `crackerjack_tools` writer still write NULL provenance pending vocabulary decision.)*

- [x] **Update `2026-11-06-fleet-embedding-width-768.md`** to 1024 and
  startup failure, and **retract its line 36** ("the `mock` fallback
  widens 384 → 768") — under startup failure the mock is not a write
  path. Its status is `draft`, 8-agent reviewed; it should be
  *updated*, not replaced. The companion spec
  (`2026-11-05-conversation-transcript-ingestion-design.md`) is also
  `draft` and must be marked superseded for its fleet section.
  *(Done 2026-12-21 in `4512b3df`: plan updated to 1024/startup failure with explicit mock-fallback retraction; companion transcript-ingestion spec's fleet section marked superseded.)*

- [x] **Re-pin the stale fixtures and claims**: the test constants and
  `FLOAT[384]` DDL in the test suite, the `embeddings.py` docstring
  (claims `FLOAT[1536]`, live is `FLOAT[768]`), and `CLAUDE.md`
  (claims `FLOAT[384]` + a local ONNX MiniLM that was removed).
  *(Done 2026-12-21 in `4512b3df` + `65b877f2`: test fixtures re-pinned to `DEFAULT_EMBEDDING_DIM`; `CLAUDE.md`/`embeddings.py`/`skills_embeddings.py` width and chain claims updated; UUID7 frozen migration fixture stays `FLOAT[384]` with explanatory comment.)*

**Progress 2026-12-21 (Batch 9):** landed on session-buddy main: `eda40ecd` (conversation-provenance), `2257f26e` (pax-transcript-ingester), `84affac0` (akosha-push), `65b877f2` (embedding-core), `4b3e35d1` (embedding-gate-health), `4512b3df` (docs-migration), `92cd37a0` (migration FK order), each independently reviewed. Live `reflection.duckdb` rebuilt at 1024 (1,293 rows, 466 re-embedded, backup verified). Still open: Session-Buddy restart pending working OpenAI key (`secrets.env` key 429; Oneiric inline key works in-process; plist has no key), live Pax transcript ingest/backfill and trigger wiring, automatic-checkpoint/crackerjack provenance vocabulary, Akosha KG graph-write receiver, Akosha `_MEMORY_LINEAGE_FIELDS` metadata subset, rerank stage, stored-vector space ids.

### 3.6 Crackerjack

**There is one semantic path, not two.** `crackerjack/fixers/semantic.py`
was **deleted on 2026-11-14** (`5bce2eaa`); `git ls-tree HEAD crackerjack/`
shows no `fixers` or `agents` directory at all. The November plan's B5
Steps 5/7/9/11 and its `tests/fixers/test_semantic.py` references are
stale against HEAD. The AI-fix subsystem is gone — what remains is the
**search** path, at 384, running on **hash** vectors.

The current state is worse than "wrong width":

| Thing | State |
|---|---|
| Embedding implementation | SHA-256 hash pseudo-vectors, 384 wide (`services/ai/embeddings.py:99-111`); the ONNX path is a stub (`self._session = None`) and `is_model_available()` is always `False` |
| Semantic index | **EMPTY** — 0 files, 0 chunks on disk; `search_semantic` returns `status: degraded` |
| `/health` | says **healthy** while the index is empty and the vectors are hashes |
| Vector store | SQLite **BLOB** (JSON) — **no width column, no width check** |
| `embedding_dimension` | default **384**; bound `le=1024` — live proof: `SemanticConfig(embedding_dimension=1536)` raises `ValidationError` |
| `embedding_backend` | `Literal["auto","onnxruntime","fallback"]` — **never read anywhere**; a `mode` key in `config_json` is silently ignored |
| Cross-service embedding reads | **none** — `akosha_search_code_patterns` is regex/PyCharm-index; Session-Buddy reads metrics and skills only |

#### Integration Contract

- **Triggered from**: the Crackerjack AI-fix search path, on every
  semantic query.

- **Returns to / updates**: `crackerjack/services/ai/embeddings.py` — the
  SHA-256 hash pseudo-vector replaced by a real embedding at the fleet
  width.

- **Demonstrable by**: `pytest crackerjack/tests/ -k embedding -v`; and
  two near-identical queries return vectors with a non-zero cosine, which
  hash vectors cannot do.

- **Rollback signal**: the embedding implementation is still the hash
  path, or `is_model_available()` is `False` — the search is returning
  noise that merely looks like a vector.

- **Observability added**: the embedding model and width on the search
  span.

- **Fulfils**: `REQ-FLEETSTD-013`.

- [x] **Replace the hash embedder with real embeddings** at the fleet
  width. A hash is not a semantic vector; every similarity against one
  is noise — and the index that would hold them is empty anyway.

- [x] **Raise the `embedding_dimension` bound**
  (`crackerjack/models/semantic_models.py:171`, `le=1024` → `le=4096`)
  and its default (`:169`, 384 → the fleet constant).

- [x] **Widen every 384 literal to the fleet constant**:
  `semantic_models.py:169`; `services/ai/embeddings.py:108, 111` (the
  hash pad/slice — both, not a magic number); `:290`
  (`get_model_info`); `services/vector_store.py:488` (the
  `index_size_mb` math); `mcp/tools/semantic_tools.py:566`
  (`_parse_semantic_config` default); `cli/semantic_handlers.py:39,     100, 189, 257` and the hard-coded display row `"384"` at `:211`.

- [x] **Create the leaf dimension constant**
  (`crackerjack/services/ai/dimensions.py` — does not exist). Both
  `semantic_models.py` and `services/ai/embeddings.py` must import it,
  and it must import nothing from `crackerjack.*` — otherwise the
  `semantic_models → embeddings → semantic_models` cycle makes
  `import crackerjack.models.semantic_models` fail.

- [x] **Add an OpenAI leg to the embedder**: direct OpenAI first
  (`OPENAI_API_KEY`, base URL resolved from the provider catalogue — not
  from `get_router().resolve(LLMProvider.OPENAI)`, which is the retired
  gateway's resolver), then local llama, then a local lexical embedder.
  *(2026-11-29: the Bifrost leg this task named first is gone with the
  gateway. The catalogue that resolves the leg's base URL and credential is
  `oneiric/settings/providers.yaml`, created by Task 4 and shipped by
  Task 7 of `docs/plans/2026-11-28-native-llm-routing-service-implementation.md`;
  `settings/models.yaml` declares no `openai` provider today.)*
  Send
  `{"model":"text-embedding-3-large","input",...,"dimensions":1024}`
  on the OpenAI legs — 3-large is natively 3072, so the `dimensions`
  field is **required** to reach the fleet width (§1) — and
  `{"model","input"}` on llama (llama.cpp rejects unknown body
  fields). The client is **sync** (`httpx2.Client`, per the
  repo's `import httpx2 as httpx` convention).

- [x] **Make `embedding_backend` mean something** — it should gate which
  legs are eligible: `"auto"` = the chain, `"openai"` = OpenAI legs
  only, `"local"` = local legs only. Today it selects nothing.

- [x] **Record the index width and rebuild on mismatch.** The `embeddings`
  table has no width column, so a stale 384-wide BLOB is read as if
  it were 1024. Add an `embedding_dim` column (or a `meta` table);
  compare on open and rebuild. The current failure mode is a loud
  numpy shape `ValueError` — the rebuild makes it deliberate.

- [x] **Fix the `file_types` filter** (`services/vector_store.py:396-416`)
  — the stored value is `Path.suffix` (dotted, `.py`) but callers
  pass `"py"`, and the SQL `WHERE file_type IN (?)` is exact-match, so
  the filter silently returns zero rows. Cheap, and strictly an
  improvement rather than a standard-alignment blocker.

- [x] **Add a semantic-index health feed.** `/health` reports `healthy`
  while the index is empty and the vectors are hashes, so the fleet
  cannot see the semantic subsystem fail. A `semantic_index` feed
  (`entities_count` = indexed chunks, `ingester_running` = whether a
  producer exists) closes this.

- [x] **Do not plan against the deleted fixer path.** The on-disk plan's
  B5 task list is stale; there is nothing to align.

**Verified 2026-12-26 — §3.6 closed:** landed in crackerjack
`014da332` (`feat(semantic): run search embeddings at fleet width on real vectors`): the hash embedder was replaced by real embeddings through the
OpenAI/llama/local chain, `embedding_backend` gates the eligible legs,
`services/ai/dimensions.py` is the leaf dimension constant, the width bound
and all 384 literals use it, the `embeddings` metadata records the width and
rebuilds on mismatch, the `file_types` filter normalizes dotted suffixes, and
`/health` carries the `semantic_index` feed. The deleted fixer path is not
planned against.

### 3.7 Operational — the operator's actions

#### Integration Contract

- **Triggered from**: the operator's release and pin sequence — oneiric
  first, then mcp-common, then each consumer.

- **Returns to / updates**: the pinned versions in each consumer repo, and
  the running processes that carry them.

- **Demonstrable by**: `mahavishnu --version` reports the pinned version;
  and a restarted server's process start time is after the commit that
  pinned it.

- **Rollback signal**: a server reports a version older than its repo's
  pin — it was not restarted, and the running code is not the code under
  test.

- **Observability added**: the reported version on `/health`.

- **Fulfils**: `REQ-FLEETSTD-014`, `REQ-FLEETSTD-002`.

- [x] **Oneiric release → pin bumps → publishes.** *(Landed 2026-12-27: Oneiric 0.43.0/0.43.1 released; consumer pins bumped to `oneiric>=0.43.0`.)* The floor moves in this
  order: oneiric → mcp-common → each consumer. The version bump is the
  operator's, per the standing rule.

- [ ] **Restart every server after the pins move.** The running Mahavishnu
  reports version **0.39.0** while its repo is at **0.43.0** (was 0.40.0
  at 2026-12-21; still requires a restart) — it has
  been up ~85 hours and predates the current tree. The same is likely
  elsewhere; compare process start time against commit time before
  trusting any live observation.

- [x] ~~**The gateway's virtual key is present and the gateway is live**
  (`x-bf-vk` auth, `BIFROST_VIRTUAL_KEY` in the environment and
  mirrored as `BODAI_BIFROST_VK`). No credential needs to be created
  or moved — but no credential should ever be written into a committed
  file or a plan.~~ — **closed 2026-11-29**: the gateway was shut down on
  2026-11-27 and is deleted outright, so there is no virtual key to
  verify and no gateway to be live. The general rule survives: no
  credential should ever be written into a committed file or a plan.

- [ ] **Do not run `/tmp/akosha-pgvector-activation.py`.** It is obsolete:
  it sets `shard_count: 16` for a per-shard design the unified tier
  deletes, and sets `AKOSHA__STORAGE__WARM__PG_URL` — which
  `akosha/mcp/server.py:1833` ignores, because the lifespan hard-codes
  `create_warm_store(backend="duckdb-ssd")`.

- [ ] **Do not run `/tmp/pgbouncer-add-crackerjack.py`.** The `crackerjack`
  route is already in `pgbouncer.ini`.

- [ ] **pgbouncer and Postgres are already in place**: `127.0.0.1:6432`,
  `auth_type=trust`, `pool_mode=transaction`,
  `default_pool_size=20`, `max_client_conn=1000`; PostgreSQL 18.6 with
  routes for `akosha_pgvector`, `mahavishnu`, `otel`, `postgres` and
  `crackerjack`. **No infrastructure work is needed for this plan.**

- [ ] Pushes are the operator's. Currently unpushed: oneiric 7,
  session-buddy 11, mahavishnu 5, mcp-common 2, crackerjack 0 — all
  docs, coverage and release-tooling work, none of it this plan.
  Akosha is on `fix/pgvector-warm-backend`, 7 commits ahead of
  `origin/main`: 4 warm-tier commits plus 3 unrelated (a coverage
  ratchet, a coverage-doc fix, and a plan-index wrapper).

- [ ] **Do not run `scripts/regenerate_plan_index.py` in this repo.** It
  rewrites `PLAN_INDEX.md` into a broken shape — it prepends an
  unrelated document's frontmatter to the index and drops the whole
  table. The fix already exists as `5464a2c` ("make the plan-index
  script a wrapper over the one renderer") on Akosha's
  `fix/pgvector-warm-backend` branch; it has not reached `main` here.
  Use `crackerjack.tools.plan_index_sync` until it does.

______________________________________________________________________

## 4. Sequencing

### 4.1 The five things to fix first

The width change touches more code than the literals suggest, and the
failure modes are uneven: some are loud, some are silent, and the silent
ones are worse. In dependency order:

1. **`akosha/storage/warm_store.py:77` — `embedding INT8[384]`.** The
   only hard-coded width in Akosha's executable path, and the one that
   breaks the fleet: DuckDB rejects the cast outright, and the exception
   is swallowed by the aging service, so the warm tier quietly stops
   migrating. `WarmStore.__init__` takes no dimension parameter today.
2. **The four `le=1024` validation bounds** (oneiric's
   `OTelStorageSettings.embedding_dimension`, mahavishnu's
   `EmbeddingCreate` pair, crackerjack's `SemanticConfig`). Nothing can
   be tested above 1024 until they are raised, and the oneiric one gates
   **Mahavishnu's entire settings load**.
3. **`session_buddy/reflection/embeddings.py:81` —
   `OPENAI_EMBEDDING_DIM`.** A hard-coded duplicate of
   `DEFAULT_EMBEDDING_DIM` that is not derived from it. Move the
   constant and the two OpenAI legs become *ineligible* — the chain
   silently has no provider, and the only signal is a
   `skipped_providers` entry in `get_embedding_system_info()`.
4. **`mahavishnu/core/resilient_embeddings.py:206-224` —
   `_validate_dimension`.** It must raise, not count. As written, a
   width mismatch falls through every tier to the mock, turning the
   change into 100% mock embeddings with one warning per call.
5. **The schema literals no constant can reach** — oneiric's
   `observability/models.py:31` and `migrations.py:22`, and
   `queries.py:55`'s `(384,)` shape gate; mahavishnu's
   `migrations/init.sql:126,285` and
   `V202604021200__initial_consolidated_schema.sql:166`. Each needs the
   literal changed **and** a real widening migration: `CREATE TABLE IF NOT EXISTS` never alters, and DuckDB cannot widen a fixed-size ARRAY
   in place — the vectors must be dropped and re-embedded, because they
   carry no meaning in the new space.

Then, so that the width is one fact rather than five guesses: **`FLEET_ EMBEDDING_DIM` does not exist anywhere in the fleet.** Oneiric already
has `embedding__dim` and `warm__embedding_dim` with the right bounds
(`le=4096`) and docstrings that *promise* enforcement that exists
nowhere — wire them or delete them. Session-Buddy's
`memory/embedding_dim.py` is the cleanest existing source-of-truth
implementation and should be the model. Every check must read the
**live schema width**, never a second literal: today ten such
check-vs-schema disagreements exist, and each one is a place where the
fleet accepts a width its own column will reject.

```
  mcp-common: emit task_class/selector/outcome   ─┐
                                                    ├─► mcp_tool_call_feed populates
  Akosha: fix the subscriber + decode the shape  ─┘

  Oneiric: registry wiring + the catalogue + the     ──► release
           OpenAI legs + 1024                        │
                                                    │
  Akosha: adopt it, rebuild conversations, widen  ┤
           store_memory's accepted width  ─────────┤
  Session-Buddy: both constants → 1024, rebuild,  ┤
           startup gate, health feed ──────────────┤
  Mahavishnu: subclass the adapter, fix ef_search ┤
  Crackerjack: real embeddings at 1024 ───────────┘
                                                    │
                                                    ▼
                              operator bumps pins, publishes
                                                    │
                                                    ▼
                        unified pgvector warm tier → enable aging
                                                    │
                                                    ▼
              Session-Buddy pushes conversations → Akosha (now 1024)
```

**The Oneiric release is the critical path, and two things must land in
it:** the registry wiring (without it the adapters are unreachable) and
the provider catalogue (without it the OpenAI legs have no base URL or
credential to resolve). *(2026-11-29: this sentence used to name the
Bifrost header as the second item. The gateway is retired, so there is no
virtual-key header to add and no gateway to authenticate to — the direct
OpenAI leg authenticates with the provider key.)* The
leg order and the width are third and fourth — they are what everyone
expects to be the hard part, and they are not.

**Three independent tracks.** The producer track (mcp-common + Akosha's
subscriber) needs nothing from the embedding work and can start today. The
embedding track needs the Oneiric release before the consumers can move.
The warm tier needs both.

**One ordering constraint inside the embedding track.** Akosha's
`conversations` table must be at the fleet width **before** Session-Buddy
pushes to it. Akosha's own dimension check is only a warning, so a push
at the wrong width is *accepted* — but a 1024-wide vector cannot bind
into a 384-wide DuckDB `FLOAT[N]` column at all. Widening the producer
without widening the receiver produces rows that cannot be written, or
that must be re-embedded later.

### 4.2 Overlaps with other open plans

This spine is promoted alongside 30 other open plans, so the shared files
are listed here rather than discovered later. A shared file is not a
conflict; the question is whether two plans prescribe different end-states
for the same thing.

| File | Shared with | Resolution |
|---|---|---|
| `mahavishnu/core/embeddings_oneiric.py` | `2026-11-05-config-that-nobody-reads.md` (REQ-DEAD-003), `2026-11-22-fleet-green-baseline-repair.md` | **Resolved here.** REQ-DEAD-003 leaves the file open — "delete the file and its mentions, *or* wire the loader" — and names the wiring condition as fixing the top-level-vs-nested shape mismatch at `embeddings_oneiric.py:96-99`. This plan wires it: it fixes that mismatch, and fixes `load()` replacing rather than merging (`:173`) and its CWD-relative paths (`:168-171`). REQ-DEAD-003's embeddings item is satisfied by this plan. The baseline repair only *reads* the file (`:262`). |
| `mahavishnu/core/config.py` | `2026-11-01-control-plane-consolidation.md` (Phase 2's `pydantic_ai_enabled`, Phase 3's `AdapterRegistryConfig` removal) | Different targets in the same file. This plan deletes `HNSWIndexConfig` (`core/config.py:1001-1044`) and the embeddings config; consolidation touches the eval field, the worker-registry schema and the adapter-registry block. No conflict. |
| `mahavishnu/core/observability.py` | `2026-11-02-worker-tool-output-compaction.md`, `2026-11-22-pytest-otel-integration.md`, `2026-11-07-archived-requirements-registry.md`, `2026-11-28-pydantic-ai-adoption-surface-completion.md` | This plan only *reads* `observability.py:296-299` — the global tracer it names as the reason the mcp-common attributes must go on the middleware's own span. No edit. |
| `mahavishnu/mcp/server_core.py` | `2026-11-01-control-plane-consolidation.md`, `2026-10-30-task-workflow-backlink.md`, `2026-11-07-mcp-tool-disambiguation.md`, `2026-11-21-fleet-session-start-status-banners.md` | This plan does not edit it. It names `server_core.py:258-262` as the *consumer* whose call the mcp-common telemetry change enriches. |
| `oneiric/adapters/llm/bifrost.py` | `2026-11-23-oneiric-adapter-naming-convention.md`, `2026-11-28-native-llm-routing-service-implementation.md` | Already resolved by both: the routing plan deletes the module (2026-11-29) and the naming-convention plan records that the `bifrost` entry is dropped rather than renamed. Nothing for this plan to do. |
| `mahavishnu/adapters/pgvector_adapter.py` | `2026-11-23-oneiric-adapter-naming-convention.md` | Different targets — a naming convention against a class name, against the adapter's registry entry here. No conflict. |

Two of the three *real* overlaps were open questions elsewhere; this plan
resolves them rather than leaving them open for a second plan to decide
differently. The one that was a genuine conflict of direction —
`settings/embeddings.yaml`, wired by this plan against a delete — is
recorded in `docs/plans/2026-11-05-config-that-nobody-reads.md`'s
REQ-DEAD-003 as an open choice, and the choice is *wire*.

______________________________________________________________________

## 5. Verification gate

The fleet is up to speed when all of these hold. **None of them is an HTTP
status code.**

- [ ] `/health` on every server: `_aggregate.status == "ok"`,
  `data_feeds_ok == true`.

- [ ] Every feed's `source` names a producer that is **running**, and the
  feed's `entities_count > 0`.

- [ ] Every component reports the same embedding model, width and space
  id; `embeddings.mode == "real"` on Akosha. The model is
  `text-embedding-3-large` and the width is **1024**.

- [ ] **The request body carries `dimensions: 1024`, and the response is
  1024-wide.** 3-large is natively 3072, so this asserts the
  truncation actually happened rather than trusting the request. A
  3072-wide response against a 1024-wide store is the silent
  corruption this gate exists to catch.

- [x] **`text-embedding-3-large` is on the OpenAI provider key's model
  allowlist.** Verified live: the gateway answers HTTP 403 — *"Model
  'text-embedding-3-large' is not allowed for virtual key
  'bodai-pi-pool'"*. The virtual key itself allows everything
  (`allow_all_keys=1`, `allowed_models=["*"]`); the gate is the
  provider key `openai-primary`'s `models_json`, which lists
  `text-embedding-3-small` and not `-large`. A model outside that
  allowlist fails locally, before the request ever reaches OpenAI.
  **Done on 2026-11-20**: `config_keys.id = 3` (`openai-primary`) now
  reads `["gpt-5.4","gpt-5.4-mini","gpt-5.6-luna","gpt-5.3-codex","text-embedding-3-small","text-embedding-3-large"]`,
  confirmed by reading it back, and the round trip below proves the
  model is now reachable. (`gpt-5.4-mini` was dropped from that
  allowlist on 2026-11-23 — its context window could not hold a
  Claude Code request.)

  **Current snapshot, 2026-11-25:** the live `openai-primary` allowlist now
  contains `gpt-6-luna` and `text-embedding-3-large`; the former GPT-5.6 Luna
  and `text-embedding-3-small` entries above remain a dated 2026-11-20 record.

- [x] **The gateway forwards `dimensions` — verified; keep it that way.**
  Live probe against the local Bifrost, using `text-embedding-3-small`,
  whose native width is 1536 and which supports Matryoshka truncation:
  requesting 1536 / 1024 / 768 / 256 each returned exactly that width,
  and omitting the field returned the native 1536. **Any width a model
  can serve natively or by truncation is therefore reachable through the
  gateway, and the fleet width is not constrained by the gateway.**
  Re-run in the gate: a gateway that dropped the field would answer at
  the native width, and a mis-sized vector would reach the store.
  **Re-run it with `text-embedding-3-large`**, not `-small`: the point
  of the probe is that the *fleet's* model honours the field.
  **Done on 2026-11-20**, against the v2.6.0 transport, with the
  fleet's own model at the fleet's width:

  | model | requested | returned width |
  |---|---|---|
  | `text-embedding-3-small` | 1024 | 1024 |
  | `text-embedding-3-large` | **1024** | **1024** |
  | `text-embedding-3-large` | 3072 | 3072 |
  | `text-embedding-3-large` | omitted | 3072 (native) |

  The third row is the control: it proves the field is forwarded
  rather than clamped, and the fourth proves the model's own native
  width is still 3072 — so the 1024 in the second row is a real
  truncation, not a different model.

  > **2026-11-29 — the re-run target changed.** The gateway was retired on
  > 2026-11-27, so "re-run in the gate" against the local Bifrost is no
  > longer possible. The probe must be re-run against the **direct OpenAI
  > leg**, whose base URL and credential come from the provider catalogue
  > (`oneiric/settings/providers.yaml`, created by Task 4 and shipped by
  > Task 7 of `docs/plans/2026-11-28-native-llm-routing-service-implementation.md`;
  > `settings/models.yaml` declares no `openai` provider today). The
  > conclusion being tested is unchanged — `dimensions` is a request-side
  > field on OpenAI's own API, and `text-embedding-3-large` serves every
  > width the fleet might ask for natively — but it needs re-evidencing
  > against the leg that survives.

- [ ] **Re-run the probe after any transport upgrade.** *(2026-11-29: the
  transport this task names was the gateway's; the gateway is retired and
  there is no transport upgrade to re-run against. The task survives only
  as "re-run the direct-OpenAI probe when the embedding client's
  request builder changes".)* The transport
  pin moves the gateway's binary, and the `compat` component is where
  a provider's width handling lives. This one passed on v2.6.0
  (`compat` v0.5.7 altered only Baseten decision models), but a
  future upgrade could change it silently — the probe is cheap and
  the failure mode is a mis-sized vector reaching the store.

- [ ] **Re-run the probe after any transport upgrade.** The transport
  pin moves the gateway's binary, and the `compat` component is where
  a provider's width handling lives. This one passed on v2.6.0
  (`compat` v0.5.7 altered only Baseten decision models), but a
  future upgrade could change it silently — the probe is cheap and
  the failure mode is a mis-sized vector reaching the store.

- [ ] The index space and the **ranker's** space id are reported
  separately, and the search response carries
  `rerank: {model, applied, reordered}` (§1.2).

- [ ] Every stored vector row carries its `embedding_model` and
  `embedding_dim` (or `space_version`), and a row written before the
  last model change is *queryable* by it.

- [ ] A live round trip through the **direct-OpenAI** embedding leg returns
  1024-wide unit-norm vectors, and the failover leg returns vectors in
  the **same** space. *(2026-11-29: this check was written as a Bifrost
  `/v1/embeddings` round trip plus a direct-OpenAI failover. The gateway
  is retired, so the round trip is now the direct-OpenAI leg itself and
  the failover is the next leg in the chain.)*

- [ ] A wrong-width vector is rejected; so is a right-width vector from
  the wrong model.

- [ ] **The recall benchmark scores the candidates, not just the
  incumbent.** The committed baseline is recorded for
  `text-embedding-3-large` at 1024 *and* for `cohere embed-v4` at
  1024 (§1.1), so the model decision rests on our corpus rather than
  on a leaderboard. This is the 2026-11-20 memory-retrieval-quality
  plan's Phase 1; the standardisation plan does not ship without it.

- [ ] **The benchmark also measures the *width* on our own corpus, at
  three widths of one model.** Take `text-embedding-3-large` at
  3072, 1536 and 1024 and measure nDCG@10 on our own labelled
  queries at each. Every vendor curve says the answer will be
  "1024 is fine" — OpenAI's own table puts 1024 within 0.5 points
  of 3072, and the measured loss across models is 0.3 to 1.05
  points, which is inside a leaderboard run's noise — but only our
  corpus can confirm it. This is the one measurement that could
  reopen the width, so it is the one measurement to run.

- [ ] **The candidate set includes the models that post-date the
  decision**: `cohere embed-v5.0-pro` / `-fast` (released 30 Sep
  2026, native 2048, admissible at 1024, Pro and Fast share one
  embedding space), and `perplexity pplx-embed-v1-4b` (native 2560,
  MRL to 128, int8/binary output only — its `encoding_format` enum
  has no float, so it needs a decode and an L2 normalisation).

- [ ] **`use("vector", provider="pgvector")` and
  `use("embedding", provider="openai")` both resolve and instantiate.**
  They currently raise `LifecycleError: Swap failed`. If they do not
  work, no component can reach the fleet's adapters.

- [ ] **`ingester_running` is truthful on every feed.** A feed that has
  cycled thousands of times and holds nothing must read `FAILED` with
  `ingester_not_running`, not `WARMING_UP` with
  `warming_up_empty_feed`.

- [ ] `conversations` has rows, written by a named producer.

- [ ] `akosha_search_all_systems` returns real rows and the response does
  **not** carry `mode: "fallback"`.

- [ ] `akosha_get_system_metrics` returns a non-zero `total_metrics`.

- [ ] `knowledge_graph_feed` reports entities **and** edges.

- [ ] `akosha_warm` has an HNSW index; `EXPLAIN` shows an index scan.

- [ ] `mcp_tool_call_feed.entities_count > 0` **and** the row count of the
  table aging reads is greater than zero. Both, not either.

- [ ] The mock is unreachable in any semantic tier — a startup failure.

- [ ] **Session-Buddy refuses to start** when no real provider is
  reachable, and the failure names the required width. Its `/health`
  reports the serving leg and the width, and
  `get_embedding_system_info()` is reachable from a tool.

- [ ] **Both** Session-Buddy width constants read 1024. A check that
  reads only `memory/embedding_dim.py` is not a check.

- [ ] No embedding-less rows: the count of rows with a NULL embedding is
  zero, and no write path logs a warning and stores a degraded row.

- [ ] `conversations_v2` rows carry a non-NULL `source_type`, written by a
  named producer — and `session_buddy_search_by_source` returns rows
  under at least one real category rather than only `[all sources]`.

______________________________________________________________________

## 6. Risks

| Risk | Severity | Mitigation |
|---|---|---|
| The Oneiric release slips | High | The producer track (mcp-common, Akosha's subscriber) does not depend on it. Two tracks, one gate. |
| The Oneiric release ships the legs but not the registry wiring | High | The adapters would still be unreachable — `use("vector", provider="pgvector")` raises `LifecycleError` today. Assert both in the release gate: the legs resolve **and** the adapter instantiates. |
| ~~The OpenAI adapter authenticates with a provider key~~ | ~~High~~ | **Closed 2026-11-29** — the risk was Bifrost's `401 virtual_key_required`, and the gateway is retired. The direct-OpenAI leg's provider key is the credential that endpoint wants; assert a live round trip through the *adapter*, not a raw `curl`. |
| ~~The Bifrost semantic-cache plugin's 8192-token limit bites~~ | ~~Medium~~ | **Closed 2026-11-29** — the plugin is deleted with the gateway and its semantic cache (decision rule 1). The general rule it recorded survives: long documents must be chunked before embedding. |
| `embedding_backend` keeps selecting nothing | Medium | Crackerjack's `embedding_backend` and Oneiric's `embedding__backend` are both declared and never read, and their vocabularies do not even match the chains they are meant to select. Wire them or delete them — do not leave a selector that reads as live. |
| A consumer's pin moves before the release | High | The floor moves one repo at a time: oneiric → mcp-common → consumers. The operator publishes in that order. |
| The corpus path is repaired but the vocabulary still mismatches | High | Settle `task_class` before building the writer (Akosha §3.4). |
| The 405,790-consumer cleanup strands pending entries | Medium | XAUTOCLAIM **before** DELCONSUMER. `XGROUP DESTROY` loses the pending entries and the group position outright. |
| A consumer rebuild loses data | Medium | Records may be lost by decision — but back up `hot.db` **and** `hot.db.wal` together, and stop the server first (DuckDB is single-writer). |
| The mock reappears in a semantic tier | High | Startup failure plus `/health` exposing the active leg and space id, asserted in the gate. |
| The Redis `bodai:hooks.*` payloads change shape | Medium | The decoder must log failures — a silent drop is how a retired producer survived unnoticed. |
| The `conversations` schema freezes at the wrong width | Medium | `CREATE TABLE IF NOT EXISTS` never alters, and DuckDB cannot widen a fixed-size ARRAY. Rebuild, don't edit. |
| Session-Buddy's **two** width constants diverge | High | `memory/embedding_dim.py:39` and `reflection/embeddings.py:81` are independent. Moving one makes every leg ineligible and the chain returns `None` — silent, and every write degrades to a NULL vector. Move both in one change; assert both. |
| Session-Buddy's BLOB embeddings are missed by the migration | Medium | `migrate_embedding_dim.py` only sees `FLOAT[N]`. `skill_invocation.embedding` and `centroid_embedding` are BLOBs and need their own re-embed and re-pack, or `unpack_embedding` raises. |

______________________________________________________________________

## 7. Explicitly not being done

- **Moving `spans_substrate` or `metrics_substrate` to Postgres.** They are
  columnar observability data with no embedding column. DuckDB is the right
  tool. What standardises is the **vector** store technology.
- **The cold store** (R2/S3) and the cold tier's record shape.
- **Cross-component shared vector tables.** The warm table is
  Akosha-scoped and default-deny.
- **Legacy record retention and backwards-compatibility shims.** Pre-1.0:
  replace, do not extend.
- **A per-shard pgvector layout.** One table; shard routing leaves the
  warm path entirely.
- **Redis as an L2 cache.** It is advertised in `CLAUDE.md` and
  `docs/architecture/ARCHITECTURE.md` and does not exist. Either build it or
  remove the claim — but not in this plan.
