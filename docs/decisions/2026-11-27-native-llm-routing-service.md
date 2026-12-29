---
status: active
role: canonical
kind: decision
date: 2026-11-27
last_reviewed: 2026-11-28
superseded_by:
blocks_on: []
topic: llm-routing
title: "Native LLM routing service — scope decisions"
related:
  - docs/analysis/2026-11-27-native-llm-routing-evaluation.md
  - docs/decisions/2026-10-14-decision-adapter-category.md
  - docs/decisions/2026-11-07-bifrost-complexity-router.md
  - docs/decisions/2026-10-03-plans-specs-canonical-paths.md
---

# 2026-11-27-native-llm-routing-service.md

## Context

Mahavishnu routes its LLM traffic through a locally-running Bifrost gateway.
The gateway carries operational friction, duplicated configuration, and a
complexity router whose measured behaviour did not match its stated policy. The
evidence is recorded in
`docs/analysis/2026-11-27-native-llm-routing-evaluation.md`.

The April 2026 decision that selected Bifrost over TensorZero (m#5541) no
longer discriminates: TensorZero was archived on 12 June 2026 and Helicone's
Rust gateway went into maintenance mode on 3 March 2026. Removing Bifrost does
not re-open the field of candidates.

This record captures the scope decisions taken on 2026-11-27. It does not yet
record the deployment shape, which remains open — see §6.

## Decision rule

01. **The semantic cache is not carried forward natively.** Its hit rate never
    topped 2%. `mahavishnu/bifrost/cache_headers.py` and
    `mahavishnu/bifrost/cache_eviction.py` are retired with it.

    Two corrections to the framing this record inherited, established by a
    fleet-wide inventory on 2026-11-27:

    - The cache is a **Bifrost-side plugin**, not a Mahavishnu component, and
      no repo in the fleet sends the cache headers on any live request path.
      `cache_mode` defaults to `"off"`.
    - It is **Redis on 6379, not Weaviate on 6380**. The template's
      `vector_store` block is `{"type": "redis", "addr": "localhost:6379"}`;
      `weaviate` appears nowhere in the repository.

    One implicit dependency survives and needs its own handling:
    session-buddy's embedding leg relies on the gateway-side plugin
    configuration for `text-embedding-3-large` at 1024 dimensions (the fleet
    width set on 2026-11-20, `docs/plans/2026-11-19-fleet-standardisation.md`
    O1; the 768 this record first cited was the gateway-side plugin's width),
    so removing Bifrost sends that leg to `api.openai.com` at full price.

    This also retires REQ-MCP-008 in
    `docs/plans/2026-11-07-mcp-profile-groups-and-shared-llm-egress.md` ("MCP
    servers share Bifrost semantic cache for internal LLM egress"), which
    assumed the cache was carried forward.

02. **The complexity router becomes part of the native routing service, using
    Jev to determine complexity.** This preserves the capability Bifrost
    provided while dropping the specific implementation that failed: Bifrost's
    `session-affinity` engine overrode the routing policy in ways its own
    decision record documents, and a native implementation has no equivalent of
    a session binding that silently outranks the routing rules.

    The decision adapter's transport assumption changes with this, and the
    category's fate is settled by rule 9 below: the `decision` category is
    **superseded**, not revisited. The 2026-11-07 amendment to
    `docs/plans/.archive/2026-10-14-decision-adapter-category.md` had rescoped Task 1 to
    a single adapter reaching Jev **through Bifrost** (`/v1/decisions`); that
    amendment is moot because Pydantic AI now supplies the model-selection
    layer directly (rule 9).

03. **The native routing service is the default gateway for all harnesses**,
    including Claude Code and other subscription-backed clients. The reasons are:

    - **Automatic provider failover.** When the primary provider's credits are
      exhausted, the request moves to another provider without the harness
      knowing. This is the primary use case.
    - **Modality routing.** Images and other specialised payloads can be routed
      to models specialised for them.
    - **Harness-agnostic model selection.** One configuration decides what
      Claude Code, Codex and the fleet's own services all use. This is the
      duplication the exercise exists to remove; a gateway that serves only
      Bodai's internal traffic does not address it.

    A consequence is that the gateway sits in the critical path of every coding
    session. It must therefore be a small standalone process with a
    narrow failure surface, not embedded in Mahavishnu's pool machinery and MCP
    server registration.

04. **The configuration authority moves to the package, with local overrides in
    XDG.** The `settings/` directory moves from each repo's project root into
    the package, shipped via the wheel's `artifacts` mechanism — the same
    mechanism that already carries `oneiric/schemas/*.md`. The shipped tree
    carries defaults only. Local overrides live at
    `~/.config/{project}/local.yaml`.

    This closes a real gap: neither Oneiric nor Mahavishnu currently ships its
    `settings/` directory in the wheel. The installed Oneiric in `.venv` has no
    `settings/` tree, and `oneiric/core/build_settings.py:62` resolves
    `package_root` to the repo checkout under an editable install, masking the
    gap.

05. **`settings/local.yaml` is dropped** from the shipped tree. Once the
    package carries the defaults, a second override layer inside
    read-only package data is strictly redundant with the XDG `local.yaml`,
    which sits at higher precedence. The capability it uniquely provided —
    per-checkout overrides, which a worktree could carry — moves to the
    environment-variable layer, which is already present and already outranks
    both.

    **Reaffirmed by the operator on 2026-11-27**: two `local.yaml` files are
    too confusing to keep. The XDG copy is the only one.

    The drop is a **merge, not a deletion**, and the merge is bounded. The
    project copy's unique keys — `learning`, `goal_teams`, `server_name`,
    `integrations`, `bifrost`, `llamaindex_embed_batch_size`,
    `llamaindex_embed_max_retries` — must be moved into the XDG copy or into
    the shipped defaults; `bifrost` dies with the gateway. The two files
    overlap on `terminal` and `adapters`, and because the XDG copy already
    shadows the project copy there, **nothing is lost by dropping the
    project copy on those two blocks**.

06. **The deployment shape is Oneiric-owned routing library plus a Oneiric-owned
    standalone gateway process**, with Mahavishnu operating the shared fleet
    instance rather than being its only host. This is Option B of §12 of the
    evaluation, settled on 2026-11-27. The reason is recorded here because it
    determines the answer to a question that was asked: **session-buddy does
    not depend on Mahavishnu — it depends on Oneiric.** Its
    `LLMManager._build_chain()` already builds Oneiric's `FallbackChain` and
    imports Oneiric's `BifrostLLMRouter`. A replacement that lands in Oneiric
    is therefore inherited by session-buddy standalone with no new dependency
    and no Mahavishnu in the path.

    Option A (library only) was rejected because external harnesses cannot
    point at an in-process library, which leaves the duplication this exercise
    exists to remove. Option C (Mahavishnu as sole host) was rejected because a
    consumer that does not run Mahavishnu would have no gateway at all,
    answering the question by removing the capability rather than relocating
    it.

07. **An LLM provider catalogue needs a single home.** `settings/models.yaml`
    currently exists in Mahavishnu only. For the settings move to serve as the
    configuration authority, the catalogue needs a canonical location. Oneiric
    is the candidate: every consumer already depends on it, and it already owns
    the `ProviderConfig` schema and the `LLMSettings` loader.

    This cannot land before the loader is fixed: `LLMSettings.from_yaml` has no
    production caller, and it cannot consume the operator file today because
    `ProviderConfig` is `extra="forbid"` while the `runpod_public` block
    carries `endpoint_id_env` and `base_url_template`.

08. **Headroom is evaluated separately and is not part of the routing scope.**
    It is a content-compression layer, not a router, and every other project
    integrates it alongside a gateway rather than in place of one. It is the
    only remaining candidate for a token-reduction goal now that the semantic
    cache is dropped, but it is a distinct decision from the routing service.

09. **Pydantic AI's `SelectModel` capability, with `typesafe:jev-latest`,
    supplies the model-selection *seam*.** This is Option D of §12 of the
    evaluation, settled on 2026-11-27.

    `SelectModel` supplies the seam, not the taxonomy and not the mapping: it
    holds one `ModelSelector` callable, evaluated before each logical model
    request step, and `ModelSelectionContext` carries `prompt`, `messages`,
    `usage` and `retry` — but no category and no category→model table. Both
    of those are ours. The classifier is settled separately, in rule 12.

    The `decision` category is **superseded, not implemented**. The category
    was planned on 2026-10-14 and never built: `oneiric/adapters/decision/`
    does not exist, `bootstrap.py` registers no `decision` entry, and the
    plan's checkboxes read 73 unchecked and 0 checked. What now ships upstream
    is the same capability with the same provider: `SelectModel` lives in core
    `pydantic_ai.capabilities.select_model` and exposes `SelectModel`,
    `ModelSelector` and `ModelSelectionContext`. The fleet's installed
    `pydantic-ai-slim` is 2.83.0 (the lock resolves 2.83.0,
    `uv.lock:4806-4807`; corrected 2026-12-28 from the 2.68.0 this record
    first cited), so **the classifier needs no new dependency**; the Jev
    provider does require the `typesafe` extra, which the base install does
    not carry.

    `SelectModel` and `ModelFallback` compose rather than conflict — the
    `ModelFallback` docstring states that its chain "is the model selected for
    the step followed by this capability's models, so it composes with an
    agent-level model and with `SelectModel` rather than replacing them". The
    classifier picks the model; `ModelFallback` carries the provider chain
    behind it. No hand-written chain state is needed, and no mechanism can
    outrank the policy.

    `docs/decisions/2026-10-14-decision-adapter-category.md` remains the
    authority for the typed contract. Its transport assumption, and the
    2026-11-07 amendment to the plan that made it Bifrost-based, are both
    superseded by this rule.

10. **Bifrost and its supporting code are deleted outright**, with no
    compatibility window and no second routing path running alongside.

    The deletion is staged, and the staging is a deliberate reading of
    "outright" rather than a softening of it. Stage 1 removes everything that
    exists only to *manage* Bifrost — the cache modules, the control-plane
    modules (`policy.py`, `complexity_report.py`, `lifecycle.py`,
    `verify.py`), the CLI consolidation surface, `config/bifrost/`, the Redis
    Stack instance on 6380, and the config template. None of it is on the
    request path. Stage 2 removes the Bifrost process itself, at the moment
    the native gateway serves the same surfaces.

    Removing the process before the replacement exists would break Claude
    Code, which is the operator's own working session.

11. **The Pydantic AI migration is wider than the gateway.** The intent is to
    unload as much maintenance burden as the framework can carry, wherever an
    equivalent exists. A concurrent session's fleet-wide assessment
    ([m#11539]) identified hand-built subsystems with Pydantic AI
    counterparts: six circuit breakers plus two retry policies and two
    dead-letter-queue stacks, five independent embedding providers across five
    incompatible dimension regimes, and three unrelated notions of "quality".

    The scope is bounded by two findings from the same assessment, recorded
    here so the migration does not become framework-shaped rather than
    problem-shaped: **embeddings are not a Pydantic AI problem** (they are a
    dimension-source problem, fixed in Oneiric), and **circuit breakers and
    dead-letter queues outside the LLM path are not a Pydantic AI problem**.
    Oneiric's layered configuration and structlog, and mcp-common's health
    feed and auth, are explicitly out of scope — Pydantic AI sits *above*
    Oneiric, not instead of it.

12. **The classifier is Pydantic AI's `DecisionModel` with
    `typesafe:jev-latest`, primary.** Mahavishnu's existing 98-regex
    classifier becomes the **fallback**, used when Jev is unavailable or
    errors.

    The operator's reasoning, recorded because it is the reason and not just
    the outcome: a decision made through the Decisions protocol and Jev is
    more accurate than regexes alone. The general principle behind it is
    fleet-wide — **prefer a capability the framework already has over a
    hand-built equivalent**, so the maintenance burden leaves our tree.

    The fit is close. `DecisionModel` sends **one** request per decision,
    and each field of the `output_type` is one question whose *type* picks
    the kind: a `bool` is a yes/no, a `Literal` or `Enum` of strings is a
    pick-one, whole numbers from 0 with a description per level are a
    rubric. The tier taxonomy is therefore a
    `Literal["SIMPLE", "MEDIUM", "COMPLEX"]` output type, answered as a
    distribution with a confidence.

    This also settles the never-built `decision` category. Pydantic AI's three
    question kinds — noul, choice, score — are exactly that category's
    planned `Question` discriminated union. The category is not being
    reimplemented in Oneiric; it is being **replaced**.

    Cost note, for budgeting rather than for re-deciding: one wire request
    per decision, on the critical path. Bifrost's classifier had the same
    shape and measured 89,406 input tokens across 762 requests in a closed
    hour — "about as many tokens as the output it moved". The DecisionModel's
    system prompt carries the taxonomy, so it will not be cheaper than that.
    It is a different order of magnitude from the "18 wire requests per
    logical call" figure in the Pydantic docs, which belongs to code mode and
    structured-output retry multiplication, not to the decision model.

    **`terminal-pax` exception (re-confirmed 2026-12-27).** Under Plan #9
    Task 14a, `terminal-pax` keeps the deterministic `TaskCategory` resolver
    and does not call Jev. Two independent read-only reviews —
    MiniMax-M3-Pro and `minimax:DeepSeek-Flash`, both served through the
    MiniMax platform because Anthropic and OpenAI credits were exhausted —
    re-checked the three reasons against current code and both returned
    **STILL VALID**: every `terminal-pax` path resolves once and spawns a
    subprocess with no in-process `SelectModel` step; the resolver keys on
    `TaskCategory` and runs only when no caller model exists; and Jev is
    hosted with no operator egress approval or labelled `terminal-pax` prompt
    set. The known unmatched-prompt weakness is fixed by resolving
    `top_score == 0` through the catalogue's `FALLBACK` route. Re-entry
    criteria remain those in Plan #9 Task 14a.

13. **The fail-open anti-goal is narrowed to the library path, and the
    narrowing is explicit.** Internal services call the router in process and
    never touch the gateway process, so a gateway outage cannot reach them.
    External harnesses cannot have the same property: a client has exactly
    one base URL, and if that points at the gateway, a gateway outage takes
    the session with it. A single base URL cannot have two upstreams.

    For harnesses the property becomes **fast recovery** — launchd keepalive,
    a health-gated probe, and a one-line rollback of the harness settings to
    a direct provider. The exception is a harness we construct ourselves,
    where the provider is our code's choice and `FallbackModel` can carry a
    direct model as the fallback — a framework primitive rather than
    hand-built logic.

    This narrowing is recorded because it is the difference between a design
    that promises something it cannot deliver and one that promises what it
    can.

## Consequences

- `mahavishnu/bifrost/` loses `cache_headers.py`, `cache_eviction.py`, and the
  cache-related surface of `gateway.py`, `toggles.py` and `live_config.py`.
  The remaining Bifrost-specific management modules — `policy.py`,
  `complexity_report.py`, `lifecycle.py`, `verify.py` — need an individual
  keep/rewrite/drop decision.
- The Redis Stack instance on `127.0.0.1:6379` is **not** retired — it is
  shared fleet infrastructure (Oneiric's cache adapter, the redis-streams
  queue, Akosha's event stream, Mahavishnu's `bodai_hook_bridge`,
  mcp-common and Bodai's storage). Only the Bifrost launchd job and the
  Bifrost key namespace go. An earlier draft of this record said `6380`;
  that was wrong — 6380 appears nowhere in the fleet.
- The 2026-11-07 amendment to the decision-adapter plan is superseded by
  this record on the transport question.
- REQ-MCP-008 and the "shared LLM egress" half of
  `docs/plans/2026-11-07-mcp-profile-groups-and-shared-llm-egress.md` are
  affected. That plan's Authority Matrix entry in `docs/plans/PLAN_INDEX.md`
  ("Cross-repo LLM provider defaults and Bifrost routing") must be
  re-pointed.
- `docs/decisions/2026-10-14-decision-adapter-category.md` remains the
  authority for the `decision` category's typed contract. Its transport
  assumption is the part this record changes.
- The configuration cleanup in §4.3 and §4.4 of the evaluation — four inert
  `ProviderConfig` fields, the parallel unused `TaskType` enum, and the
  missing case normalisation on `task_routing` — pays whether or not Bifrost
  survives and should be tracked separately from the gateway work.

## Status

Active. The scope above is settled. The fleet-wide call-site inventories
completed on 2026-11-27 and are recorded in §10 of the evaluation, which
narrows the Bifrost dependency to exactly four features (§10.2) and
identifies provider-format translation and `claude-*` → `MiniMax-*` model-id
aliasing as the substantive rebuild items (§10.4).

Settled on 2026-11-27:

- **The deployment shape** — Oneiric-owned routing library plus a
  Oneiric-owned standalone gateway process; Mahavishnu operates the shared
  instance rather than being its only host (§6).
- **The classifier-and-router layer** — Pydantic AI's `SelectModel` with
  `typesafe:jev-latest` as the router, in core `pydantic_ai.capabilities`
  and already installed (§9).
- **The deletion** — Bifrost and its supporting code, staged (§10).

One thing remains open:

- **The cutover ordering**, which needs the per-repo sequence that follows
  from §10.3.

A concurrent session evaluated Pydantic AI adoption across the fleet in
parallel; its assessment is [m#11539] and its half is folded into §11 above.
The design document is
`docs/specs/2026-11-27-native-llm-routing-service-design.md`.

No implementation is authorised by this record. The implementation plan
follows approval of the design document.
