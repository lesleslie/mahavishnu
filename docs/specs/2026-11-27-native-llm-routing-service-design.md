---
status: complete
role: superseded
kind: spec
date: 2026-11-27
last_reviewed: 2026-12-19
superseded_by: docs/plans/2026-11-28-native-llm-routing-service-implementation.md
blocks_on: []
topic: llm-routing
title: "Native LLM routing service and Pydantic AI migration — design"
related:
  - docs/analysis/2026-11-27-native-llm-routing-evaluation.md
  - docs/decisions/2026-11-27-native-llm-routing-service.md
  - docs/decisions/2026-10-14-decision-adapter-category.md
  - docs/plans/.archive/2026-10-14-decision-adapter-category.md
  - docs/decisions/2026-11-07-bifrost-complexity-router.md
---

# Native LLM routing service and Pydantic AI migration

## Intent

Bifrost is deleted. The Bodai ecosystem's LLM traffic is routed by native code
built on Pydantic AI, with Jev doing the complexity classification and a single
configuration authority replacing the three provider tables, the two settings
trees, and the gateway's own SQLite config store.

The second half of the intent is larger than the gateway. Mahavishnu already
ships a Pydantic AI adapter, and a concurrent session's fleet-wide assessment
([m#11539]) found the same framework could absorb hand-built subsystems that
have nothing to do with Bifrost: six circuit breakers, two retry policies, two
dead-letter-queue stacks, five independent embedding providers across five
incompatible dimension regimes, and three unrelated notions of "quality". Every
one of those is maintenance we would otherwise own, test, and maintain
indefinitely.

This document is the design for both. It is not an implementation plan; the
plan follows approval of this document.

> **Approved 2026-11-28.** The operator approved this design and asked for the
> implementation plan, which is
> `docs/plans/2026-11-28-native-llm-routing-service-implementation.md`.
>
> **The deletion staging below has already moved.** The gateway *process* was
> stopped on 2026-11-27 — Claude Code and Qwen Code were repointed at
> `https://api.minimax.io/anthropic` directly, with their model slots
> restored — so what §"Deletion staging" calls Stage 2 has partly happened
> ahead of schedule, and Stage 1 (deleting the control-plane code) is now
> the outstanding half. The reason is measured rather than administrative:
> over the gateway's last 24 hours, 322 of 6,391 requests failed — **5.0%** —
> and every failing request ran roughly ten times longer than a successful
> one, because the gateway's stream idle timeout turned a slow upstream into
> a hard error. That failure class is the anti-goal above, measured.
>
> The consequence for the design is one addition: **the native gateway's
> contract must not contain an idle window that turns a slow upstream into a
> failed request.** It is written into the implementation plan as an
> acceptance criterion of the Anthropic-surface task, not as an optional
> extra.

## Why now

Four things changed together:

1. **The Bifrost complexity router was measured and found not to do what its
   policy claimed** — 279 of MEDIUM+COMPLEX requests were served by the cheap
   model against tier instruction, because `session-affinity` silently outranked
   the routing rules. The capability is worth keeping; the implementation was
   the problem.
2. **The semantic cache never earned its keep** — hit rate never topped 2%, and
   it was a Bifrost-side plugin that no repo sent headers for on any live path.
3. **Pydantic AI shipped `SelectModel`** — a first-class model-selection
   capability whose documented example routes on `typesafe:jev-latest`. This is
   the decision-adapter category the fleet planned on 2026-10-14 and never built
   (73 unchecked steps, no `oneiric/adapters/decision/` directory). It is now
   upstream, documented, and installable with no new dependency:
   `pydantic-ai-slim` 2.68.0 is already in Mahavishnu's environment and
   `SelectModel` lives in core `pydantic_ai.capabilities.select_model`.
4. **Pax shipped** (2026-11-25) — a terminal coding agent where the agent is a
   Python object you own. `--agent my_agents:reviewer` loads an agent from your
   codebase with its own model, tools and instructions, while Pax supplies the
   terminal. The same `Agent` object then ships to production unchanged.

## Goals

- Delete Bifrost and every module that exists only to manage it.
- Route every harness — internal services and external CLIs alike — through one
  configuration authority, so changing a model is one edit.
- Classify request complexity with Jev, and route on the classification, with
  no mechanism that can silently outrank the policy.
- Fail over between providers automatically when credits run out, for every
  caller including Claude Code and Codex.
- Replace hand-built subsystems with Pydantic AI equivalents wherever an
  equivalent exists, and delete the hand-built version.
- Run a single agent object in a terminal for development and in a service for
  production.

## Non-goals

- **Not a general-purpose LLM gateway.** No multi-tenant billing, no provider
  marketplace, no public API. The Logfire AI Gateway has the right shape but is
  Enterprise-self-host-only, and this fleet is localhost and internal-first.
- **Not a semantic cache.** Dropped by decision rule 1 of
  `docs/decisions/2026-11-27-native-llm-routing-service.md`.
- **Not a replacement for Oneiric's configuration layer.** Oneiric's layered
  config and structlog stay; Pydantic AI sits above Oneiric, not instead of it.
- **Not a replacement for mcp-common's health feed or auth.** They stay.
- **Not a headroom integration.** Content compression is a separate decision.

## Anti-goals

These would make the work a failure even if the gateway worked.

- **A gateway that is a new single point of failure on the coding path.** The
  operational record of the gateway being replaced is the reason for the
  exercise. For the **library path** this is satisfiable: internal services
  call the router in process and never touch the gateway process, so a
  gateway outage cannot reach them. For the **harness path** it is not
  satisfiable as stated — a harness has exactly one `ANTHROPIC_BASE_URL`, and
  if that points at the gateway, a gateway outage takes the session with it.
  A single base URL cannot have two upstreams. The harness path therefore
  gets *fast recovery* — launchd keepalive, a health-gated probe, and a
  one-line rollback of the harness settings to a direct provider — rather
  than true fail-open. **This narrowing of the anti-goal needs the operator's
  explicit agreement**, because it is the difference between a design that
  promises something it cannot deliver and one that promises what it can.
- **A routing decision that can be outranked by anything.** The specific failure
  being escaped is a mechanism that overrides policy silently. No session
  binding, no sticky cache, no "last known good" shortcut may outrank the
  classifier's output.
- **A migration that grows the dependency surface.** Every new dependency must
  remove more code than it adds.
- **A half-deleted Bifrost.** Two routing paths running side by side, both
  live, with no stated end state, is worse than either.

## Constraints

These bound the design and are not negotiable within it.

- **Pydantic AI has no server mode.** It is a library. The pydantic-ai-harness
  issue tracker records it as `Pydantic AI | No | Library only, no server mode`,
  with an open feature request for OpenAI-compatible `/v1/chat/completions`
  serving. Every HTTP surface in this design is ours to build.
- **The HTTP surface is not optional.** Claude Code and Codex are external
  clients that cannot call a Python library. They need `ANTHROPIC_BASE_URL` and
  `ANTHROPIC_AUTH_TOKEN` pointed somewhere that speaks their wire format.
- **`pydantic-ai-harness` and `pydantic-ai-pax` are not installed.** They are
  additions, and the Harness package pulls its own dependency weight. The
  classifier must not require them.
- **`typesafe` is an extra, not a default.** `pydantic-ai-slim[typesafe]` is
  required for the Jev provider; the base install does not carry it.
- **The gateway must not break tool calling in Claude Code.** A mapping bug in
  Anthropic content blocks breaks the harness, not a unit test.
- **No version bumps without explicit approval**, and no backwards-compatibility
  windows pre-1.0.

## Approaches considered

### The classifier-and-router: Option D, chosen

Four options were carried in
`docs/analysis/2026-11-27-native-llm-routing-evaluation.md` §12. Option D was
chosen: Pydantic AI's `SelectModel` capability with `typesafe:jev-latest`,
rather than a hand-built Oneiric `decision/` category.

The reasoning that settled it: the hand-built alternative would have been 73
unchecked steps of typed request/response contracts, a transport decision, a
credential path, and a registry entry — for a capability that now ships
upstream, documented, with the exact provider as a first-class extra. The
decision-adapter category is not being reimplemented; it is being *replaced*.

`SelectModel` and `ModelFallback` compose rather than conflict. From the
`ModelFallback` docstring: *"The chain is the model selected for the step
followed by this capability's models, so it composes with an agent-level model
and with `SelectModel` rather than replacing them."* The classifier picks the
model; `ModelFallback` carries the provider chain behind it. No hand-written
chain state is needed.

The one real objection to Option D is that `SelectModel` is an *agent-step*
primitive, while a proxy is not an agent. This design resolves that by
separating the two request paths (below), which is the next decision.

### The deployment shape: Option B, chosen

Oneiric owns three things: the configuration authority, the routing library,
and a standalone `oneiric gateway` binary speaking OpenAI- and
Anthropic-compatible endpoints. Mahavishnu operates the shared fleet instance
and adds the control plane around it; it is not the only host.

Option A (library only) was rejected because external harnesses cannot point at
an in-process library, which leaves exactly the duplication this exercise
exists to remove. Option C (Mahavishnu as sole host) was rejected because a
consumer that does not run Mahavishnu — the session-buddy-standalone case —
would have no gateway at all, answering the question by removing the
capability rather than relocating it.

### The request-path split: proxy for HTTP, library for internal

This is the decision the "no server mode" constraint forces, and it is the
most consequential call in the design.

**Internal services** (Mahavishnu, Session-Buddy, Crackerjack) call the router
**in process**. No HTTP hop, no port, no extra failure surface. The router
returns a model; a Pydantic AI `Agent` serves the request, gaining structured
output validation, tool handling, retry, and `ModelFallback` failover.

**External harnesses** (Claude Code, Qwen Code, Codex) reach the gateway over
HTTP. The gateway is a **transparent protocol-preserving proxy**: it receives
`/v1/chat/completions` or `/v1/messages`, resolves the model id against the
catalogue, selects the upstream provider, and forwards the request, streaming
the response back byte-for-byte.

The alternative — serving Anthropic-format requests through a Pydantic AI agent
— requires round-tripping Anthropic content blocks (`tool_use`/`tool_result`
ids, `stop_reason`, usage accounting) into Pydantic AI's part model and back.
That is a materially larger and riskier surface than a proxy, and it is
unnecessary: Bifrost's complexity-router failure was a *policy* failure, never
a translation failure. The translation was never the hard part, and it should
not become the hard part now.

A consequence: the HTTP path's failover is provider-level (the proxy tries the
next provider when the upstream fails before the first byte), while the library
path's failover is `ModelFallback`. Two failover mechanisms, one routing
decision. This is a real cost of the split and is accepted deliberately: the
HTTP path's failover surface is a few dozen lines of proxy code, and unifying
it would mean reimplementing Pydantic AI's agent loop for the harness path.

### What was rejected for the HTTP surface

- **Adopting an existing Anthropic↔OpenAI proxy** (`anthropic-proxy`, Go):
  adds a second process and a dependency we do not own, in exchange for
  replacing code we would own. That is a net increase in maintenance.
- **Using the hosted Logfire AI Gateway**: self-hosting is Enterprise-only.
- **Writing a general multi-provider gateway framework**: out of scope; this is
  a router with a decision, not a platform.

## The design

### Shape

```
                    ┌─────────────────────────────────────┐
                    │  Oneiric (config authority + router) │
                    │                                     │
 Claude Code ──┐   │   routing/                          │
 Codex ────────┼──▶│     ├─ provider catalogue (YAML)     │
                │   │     ├─ alias map (claude-* → MiniMax) │
                │   │     ├─ classifier  (SelectModel+Jev)  │
                │   │     └─ policy      (ModelFallback)    │
 PAX ──────────┤   │                                     │
                │   └─────────────────────────────────────┘
                │            ▲              ▲
 Mahavishnu ───┼────────────┘              │  in-process, no HTTP hop
 Session-Buddy ┤                           │
 Crackerjack ──┘                     gateway process
                                    (thin proxy, OpenAI+Anthropic)
```

One router, two transports. The library path calls it directly; the gateway
process is a shell around the same library.

### The router

The routing service is modelled as a Pydantic AI `Agent` whose job is to
*choose a model*, not to answer a question. `SelectModel` supplies the
per-step selection seam; the selector consults the classifier and maps the
returned tier onto a concrete model from the provider catalogue.

**What `SelectModel` is, and what it is not.** It is an
`AbstractCapability` holding one `selector: ModelSelector`, evaluated before
each logical model request step. `ModelSelector` is
`Callable[[ModelSelectionContext], ModelSelection | Awaitable[ModelSelection]]`,
and `ModelSelectionContext` carries `model`, `run_step`, `prompt`,
`messages`, `usage`, `retry` and `max_retries` — **the prompt you would
classify, but no category, and no category→model table**. It supplies the
*seam*, not the taxonomy and not the mapping. Both of those are ours to
carry. Two consequences worth holding onto:

- `SelectModel` is **not** exported at `pydantic_ai` top level — it is
  `pydantic_ai.capabilities.SelectModel`.
- `ModelSelectionContext` has **no `tools` field**. Tool availability is not
  exposed to a selector; a capability-based selector must read
  `ctx.model.profile` itself.

**The classifier is Pydantic AI's `DecisionModel` with `typesafe:jev-latest`,
with the regex classifier as fallback.** (Decision rule 12.)

Mahavishnu's existing classifier is 98 regexes over the prompt plus a
23-line `classify_task` — no model call, no latency, no cost. That stays,
as the fallback path: when Jev is unavailable or errors, the regex
classifier answers and the request is served without a second upstream call.
The operator's reasoning is that a decision made through the Decisions
protocol and Jev is more accurate than regexes alone, and that the fleet
should prefer a capability the framework already has over a hand-built
equivalent.

`DecisionModel` (`pydantic_ai/models/decision.py`) is "models that answer
typed questions about evidence rather than write text", usable as "a judge,
classifier, or router". Each field of the `output_type` is one question, and
its type picks the kind — a `bool` is a yes/no, a `Literal` or `Enum` of
strings is a pick-one, whole numbers from 0 with a description per level are
a rubric — so the tier taxonomy is a `Literal["SIMPLE", "MEDIUM", "COMPLEX"]`
output type answered as a distribution with a confidence.

Two limits shape the wiring, and neither is a blocker:

- **It does not select a model.** There is no decision→model bridge; the
  only crossover is `DecisionHandOff`, which is *decision-first,
  LLM-fallback* — the opposite of "classify, then pick the better model". It
  composes with `SelectModel` only through code we write, and that code is
  the small selector described above.
- **It costs one wire request per decision**, on the critical path. Budget
  it; do not pretend it is free. The fallback path is what keeps a Jev
  outage from being a session outage.

**Where the classifier earns its cost — the first worked consumer.** A
fleet-wide scan of session-buddy's LLM surface found that it is **~7 call
sites, of which three are production-live** — and that the reflection,
conscious-analysis, learning, distillation and deduplication paths contain
**no LLM at all**. They are deliberately LLM-free heuristics with test pins.
A decision model there would add the cost the design was built to avoid.

The one place it earns its cost is the **entity/memory extraction path**,
`session_buddy/memory/entity_extractor.py`. A single LLM call there emits
one free-form JSON blob containing **five closed taxonomies buried in
prose** — `category` (5), `suggested_tier` (3), `entity_type` (5),
`relationship_type` (5), `importance_score` (0–1). Every one of them is
typed as a plain `str` or an unconstrained float, so the model is *told* the
vocabulary in the prompt and *nothing checks it*; the taxonomy already
exists twice in the codebase as an enum, and the DuckDB column
`conversations_v2.category` is unconstrained `TEXT`.

That maps exactly onto the Decisions protocol: `category` and
`suggested_tier` are `ChoiceQuestion`s, `importance_score` is a
`ScoreQuestion`. **One extraction call becomes one decision call**, and the
fields can narrow from `str` to `Literal` — a correctness win independent of
the model.

There is a second, sharper reason. The live path sends **no**
`response_format` and parses with `ProcessedMemory.model_validate_json(...)`,
and Pydantic **rejects** a ```` ```json ````-fenced payload. A model that
fences its JSON raises `ValidationError`, which is caught and **silently
falls back to the pattern extractor** — the extraction "succeeds", degraded,
with `llm_provider="pattern"` recorded. That is exactly the failure class
typed output eliminates.

**Three cautions from the same scan, one of which corrects the argument
above.**

- **The model id must be fixed before anything is attributed to the
  classifier.** The extraction path's primary chain routes to
  **`MiniMax-M2.7`** (`llm_providers.py:547-550`), which the fleet has
  already retired from, while `worker.py:171` uses `MiniMax-M3`. If that
  chain is failing, the silent fallback to `PatternBasedExtractor` is
  explained by the model id — and **a decision model built on the same chain
  would fail the same way.** Pin the model first.
- **Query rewriting is dead, not live.** The scan's first pass labelled
  `query_rewriter.py:520` production-live; a second sweep found the whole
  path unwired — `register_rewriting_tools` does not exist, the rewriting
  module functions are never registered as MCP tools, and the documented
  `PRE_SEARCH_QUERY` hook has no caller. So the 11-way `AmbiguityType`
  taxonomy is a valid `ChoiceQuestion` target with **no traffic to serve
  today**: revive the path first, then decide.
- **The multi-label fields (`entity_type`, `relationship_type`) are
  per-entity**, so an 8-entity conversation is 8 wire requests unless the
  adapter batches. They are worth doing only batched. And intent detection
  (30 tools) is already embedding-plus-regex — a decision model there would
  be a **regression**.

Two vocabulary problems the same scan surfaced, which are worth fixing
whether or not a decision model lands: **`MemoryCategory` and `MemoryTier`
are effectively dead enums** — live code uses raw strings while the enums
sit unimported — and **the DB comments and the extraction prompt disagree
in two places** (`memory_entities.entity_type` lists 4, the prompt lists 5;
`memory_relationships.relationship_type` lists 4, the prompt lists 5). If
the extraction output is typed, one vocabulary per field has to win and the
comment, the prompt and the enum must agree.

The scan also surfaced four live bugs in session-buddy's LLM surface, all
independent of this work and all worth their own follow-ups: **four of the
five `llm_tools.py` MCP tools fail on every call** (two `KeyError` on a
`metadata` key the producers never emit, one `KeyError` on a `config` key,
and one `AttributeError` because `LLMManager` has no `configure_provider`
method — all swallowed by a blanket `except Exception`); the
`session_buddy/llm/providers/*` classes are **dead code**; the extraction
path's provider cascade is a **no-op** (the `provider` argument is ignored)
and records the wrong provider; and the model-id drift between
`llm_providers.py` (`MiniMax-M2.7`) and `worker.py` (`MiniMax-M3`).

**The policy is downward-only, and that is not a simplification — it is the
policy.** Bifrost's own CEL rules state it, and the reasoning is worth
carrying over verbatim because it is the reason the measured behaviour looked
wrong when it was read without the rules in hand:

- **SIMPLE** is the only tier with a model target: `MiniMax-M3.1-Flash`.
- **MEDIUM and COMPLEX keep the caller's model.** Pinning a model on the
  higher tiers "would override Claude Code's per-slot selection and would
  move the haiku slot onto the heavy model".

So the classifier can only *downgrade*. It can never upgrade a request, and
it can never override an explicit model choice. That is the invariant the
anti-goal is really about, and it is stronger than "no mechanism may outrank
the classifier" — the classifier itself does not outrank the caller.

**Provider selection and model selection are separate decisions.** Bifrost
makes them separately, and the design keeps them separate:

- *Model* selection — which model id serves the request. Owned by the
  caller, downgraded by the tier rule.
- *Provider* selection — which upstream serves it. Owned by the surface the
  request arrived on, because the two upstreams have incompatible response
  semantics (see below).

Composing them into one "pick a model" decision is what made the old router
look like it had one opinion instead of two.

```
SelectModel(selector=jev_tier_selector)
ModelFallback(
    'minimax-anthropic:MiniMax-M4',
    'minimax-anthropic:MiniMax-M3.1-Flash',
    'openai:gpt-6-luna',
)
```

Composition order is the contract: `SelectModel` chooses the tier, and
`ModelFallback` supplies the provider chain *behind* that choice. A model
already attempted in a step is skipped, so a fallback list may safely name the
primary.

**The fallback chain may not cross surfaces.** Bifrost's chain is
`minimax-anthropic/MiniMax-M4` → `minimax-anthropic/MiniMax-M3.1-Flash` →
`openai/gpt-6-luna`, and the rule's own text says the chain "must not reach
for 'minimax-openai': the Anthropic ingress bridges every request to the
'responses' request type, which the chat-completions-only 'minimax-openai'
provider cannot serve." A native chain that crossed surfaces would produce a
response in the wrong protocol — the kind of failure that shows up as a
malformed answer in a coding session, not as an error.

The last resort is `openai:gpt-6-luna`. Bifrost's configuration records the
measurement behind that choice: over the seven days to 2026-11-23,
`gpt-5.4-mini` returned `context_length_exceeded` on 173 calls and cost 2.2×
more per call than `gpt-5.6-luna`.

Note that `llama_server` is **not** in this chain. It was disabled on
2026-11-22, so the local llama-server fallback is not currently available.
An earlier draft of this document used `llama_server:qwen3.5` as its example
chain; that named a tier this deployment does not have.

### The routing rules are data, and they get carried forward as data

Bifrost's routing policy is **eight declarative CEL rules**, evaluated
first-match-wins in ascending priority. The native router carries them
forward rule-for-rule, because a rule set that can be read, tested and
diffed is worth more than one that has to be re-derived:

| Pri | Rule | Condition | Target |
|---|---|---|---|
| 3 | Simple Tasks → Concise Model | route header is `anthropic_native` **and** tier is SIMPLE | `minimax-anthropic/MiniMax-M3.1-Flash` |
| 5 | Anthropic-Native Claude Code Route | route header is `anthropic_native` | `minimax-anthropic` — provider only, keeps the caller's model |
| 10 | Think Tasks | task is `think` | `minimax-openai/MiniMax-M4` |
| 20 | Long Context Tasks | task is `long_context` | `minimax-openai/MiniMax-M4` |
| 30 | Web Search Tasks | task is `web_search` | `minimax-openai/MiniMax-M3.1-Flash` |
| 40 | Vision Tasks | task is `image` | `minimax-openai/MiniMax-M3.1-Flash` |
| 50 | Background Tasks | task is `background`, `cheap` or `high_throughput` | `minimax-openai/MiniMax-M3.1-Flash` |
| 60 | Classify / Extract Tasks | task is `classify` or `extract` | `minimax-openai/MiniMax-M3.1-Flash` |

Two structural facts fall out of the table, and both shape the design:

- **Only rule 3 consults the tier.** The classifier is not a general router
  the tier steers — it is a single downgrade rule on one header path. That is
  a much smaller surface than "the complexity router", and it is why the
  measured behaviour was confusing: the other seven rules are gated on
  caller-declared headers and can bypass the tier entirely.
- **`x-bf-task` is a caller-declared task category**, and the fleet's
  `settings/models.yaml` `task_routing` block is keyed by Mahavishnu's 18
  `TaskCategory` names. These are the same idea at two layers — a caller
  saying what kind of work this is — and the native catalogue should unify
  them rather than carry both.

In the native design the two headers become one mechanism: a **task category**
on the request, resolved through the catalogue. `x-bf-task: classify` and
`TaskCategory.CLASSIFICATION` become the same field, and the rules read it
the same way.

### The provider catalogue

`settings/models.yaml` moves to Oneiric's package root and becomes the single
provider table (decision rules 4 and 7). Three facts shape the work, and one
of them reframes it.

**The catalogue that has to be unified is not the YAML file.** The live
provider tables today are two *in-code* ones:

- `session_buddy/llm_providers.py:533-568` — live, reached from
  `session_buddy/memory/entity_extractor.py:327` and the
  `configure_llm_provider` / `chat_with_llm` MCP tools.
- `crackerjack/adapters/ai/unified.py:21-46` — live, reached from
  `crackerjack/adapters/ai/registry.py:69-71`.

`settings/models.yaml` is the *authored* table, and its live readers are two
functions in one module (`_operator_routing_for` and
`_operator_reasoning_effort_for` in `mahavishnu/core/model_routing.py`).
`MAHAVISHNU_MODELS_PATH` is read in exactly one place. So the single home has
to absorb **two live in-code tables plus one partly-live YAML file** — not one
file. Both in-code tables name `MiniMax-M2.7`, which the fleet has already
decided to retire from; `settings/models.yaml` names `MiniMax-M3` and
`MiniMax-M3.1-Flash`.

**The YAML loader is dead code, so a loader is needed.** Oneiric's
`LLMSettings.from_yaml` has **no production caller in any of the five
repos** — only test call sites in `oneiric/tests/adapters/llm/test_llm.py`.
All three real consumers construct `LLMSettings` in code. `from_yaml` is the
right *shape* to revive rather than to discard, once `ProviderConfig` can
consume the operator file.

**That incompatibility is latent, not active.** `ProviderConfig` is
`extra="forbid"` and the operator file's `runpod_public` block carries
`endpoint_id_env` and `base_url_template`, which raise `ValidationError` on
construction. But `get_enabled_providers()` iterates `fallback_chain` — which
is `["minimax"]` — so `runpod_public` is never validated and the loader
returns `['minimax']` cleanly. The failure fires the moment `runpod_public`
enters `fallback_chain`. Fix it deliberately rather than discovering it in
production.

**One more measurement that changes the sizing.** The task-category→model
table looks like the heart of the migration, but in production it produces
**a log line and a concurrency-limit key — not a model choice**.
`mahavishnu/mcp/tools/pool_tools.py` classifies the task, uses the category
as the concurrency-gate key, and calls `resolve_model_id` *only* to emit a
`logger.info`. The dispatch itself takes no model parameter — it goes to a
terminal worker, not an LLM API. The module that would turn a category into a
live model call (`CloudWorker._build_fallback_chain`) has **no production
instantiation** in the current tree; `WORKER_REGISTRY` has no `"cloud"` entry.
So the 121-line prompt→category classifier and the 216-line category→model
table are the *cheapest* thing in the migration to port — and the least
load-bearing.

Per decision rule 4, the shipped tree carries defaults only; local overrides
live at `~/.config/{project}/local.yaml`. Per decision rule 5,
`settings/local.yaml` is dropped. The `task_routing` key space needs
settling: the YAML carries 18 distinct keys — the 16 `TaskCategory` members
plus two meta-keys (`FALLBACK`, `FALLBACK_HIGHSPEED`) — and
`ProviderConfig.task_routing` has **no case normalisation**, so a
`CODE_GENERATION:` key paired with a lowercase task type silently misses and
falls through to the default. Making the catalogue live for three consumers
makes that bug live too.

### Model-id handling

> **Updated 2026-12-06 — the deep model is MiniMax-M4.** MiniMax shipped M4 on
> 2026-12-03 (2.74T total / 66B active MoE, 1M context, 262k max output,
> multimodal input, tool calling, always-on reasoning with a live
> `reasoning_effort` dial). It is the fleet's opus equivalent, so the slot map
> is now **opus → `MiniMax-M4`, sonnet → `MiniMax-M3`, haiku →
> `MiniMax-M3.1-Flash`** — M3 becomes the mid tier and M3.1-Flash stays the
> fast tier. Every `MiniMax-M3` in the design targets below (the
> `ModelFallback` chain, the rule table) is updated to `MiniMax-M4`; the
> *observations* of current code keep the ids those code sites still carry,
> because those sites are this plan's work, not its premise.
>
> Two facts the catalogue has to carry. M4 emits real Anthropic `thinking`
> blocks on the Anthropic-native surface, where M3 emits text only. And M4
> **honours** `reasoning_effort` where M3 accepts and ignores it — M4's
> omitted-field default is `max`, the most expensive tier, so the catalogue
> needs a pinned effort for M4 rather than an implicit one.

The aliasing is **mostly not the gateway's job**, and a design that assumed
otherwise would build the wrong thing.

`mahavishnu/bifrost/models.py` rewrites the *harness's own settings*: Claude
Code's three model slots are set to `ANTHROPIC_DEFAULT_OPUS_MODEL`/
`SONNET_MODEL` → `MiniMax-M3` and `HAIKU_MODEL` → `MiniMax-M3.1-Flash`. The
comment there is explicit — *"The gateway serves the MiniMax ids unchanged, so
the standing default works in front of the gateway and needs no rewrite there."*
Claude Code therefore sends `MiniMax-M3`, not `claude-sonnet-5-5`.

So the gateway's job is narrower than it looks:

- **Pass through** the ids it receives, in the normal case.
- **Resolve** an id that arrives unresolved — a `claude-*` id from a client
  that was not slot-rewritten, or an id the catalogue knows under another
  name. This is the alias map, and it belongs in the provider catalogue so
  the library path and the HTTP path resolve it identically.

The alias map is a **single catalogue-level table** in the native design. In
the Bifrost template it is duplicated verbatim inside both provider entries —
the same ten entries in `minimax-anthropic` and again in `minimax-openai` —
which is one more copy of the truth to keep in step:

```
claude-fable-5-1    → MiniMax-M3
claude-haiku-4-5    → MiniMax-M3.1-Flash
claude-haiku-5-5    → MiniMax-M3.1-Flash
claude-mythos-5-1   → MiniMax-M3
claude-opus-4-6     → MiniMax-M3
claude-opus-5-5     → MiniMax-M3
claude-opus-5.5     → MiniMax-M3
claude-sonnet-4-6   → MiniMax-M3.1-Flash
claude-sonnet-4.6   → MiniMax-M3.1-Flash
claude-sonnet-5-5   → MiniMax-M3
```

The slot rewrite itself is a *harness configuration* concern and stays where
it is. The replacement for `mahavishnu/bifrost/models.py` is a harness
descriptor module that writes the same slots, pointed at the native gateway
instead of Bifrost.

### The gateway surface contract

Two prefixes, matching Bifrost's layout so that `ANTHROPIC_BASE_URL` and
`OPENAI_BASE_URL` change by one line each:

| Surface | Base URL | Client | Upstream |
|---|---|---|---|
| Anthropic-native | `http://127.0.0.1:<port>/anthropic` | Claude Code (`ANTHROPIC_BASE_URL`), Qwen Code | MiniMax's own `/anthropic/v1/messages` |
| OpenAI-compatible | `http://127.0.0.1:<port>/v1` | Qwen Code (`OPENAI_BASE_URL`), the fleet | MiniMax's `/v1/chat/completions` |

**The surface is wider than two endpoints.** Bifrost's provider configuration
declares the exact request types each upstream accepts, and the native gateway
must serve all of them or the harness breaks at cutover:

| Upstream | Request type | Path |
|---|---|---|
| `minimax-anthropic` | `responses` | `/anthropic/v1/messages` |
| `minimax-anthropic` | `responses_stream` | `/anthropic/v1/messages` |
| `minimax-anthropic` | `count_tokens` | `/anthropic/v1/messages/count_tokens` |
| `minimax-openai` | `chat_completion` | `/v1/chat/completions` |
| `minimax-openai` | `chat_completion_stream` | `/v1/chat/completions` |

`count_tokens` is the one most likely to be forgotten: Claude Code calls it,
and a gateway that 404s it fails the session in a way that looks like a
provider problem rather than a routing problem.

**There is also a protocol conversion in play.** Bifrost's
`client.compat.convert_chat_to_responses` is `true`, alongside
`force_reasoning_only_models_to_responses`, `convert_text_to_chat`,
`should_convert_params` and `should_drop_params`. The Anthropic ingress
bridges every request onto the `responses` request type, which is why the
`minimax-openai` provider cannot serve it. Whether the native gateway needs
the same bridge depends on what each client actually sends, and that is
settled by observation rather than by assumption — see the verification
requirement below.

**The two surfaces are not interchangeable**, and this is the detail a naive
replacement gets wrong. The Bifrost config defines two providers that *both*
claim `MiniMax-M3`:

- `minimax-anthropic` (base type `anthropic`) → MiniMax's Anthropic-native
  endpoint, which returns **genuine Anthropic responses with signed thinking
  blocks**.
- `minimax-openai` (base type `openai`) → MiniMax's OpenAI-compatible
  endpoint, which returns reasoning **inline in the assistant text**, because
  only Bifrost's native `minimax` provider sends `reasoning_split`.

Bare model-name resolution cannot choose between them. Bifrost resolves it
with a request header, `x-bf-route: anthropic_native`, written into
`ANTHROPIC_CUSTOM_HEADERS` by the harness toggle. The native gateway needs an
equivalent — a provider-selection rule in the catalogue, or a header of our
own. Which of the two is the right shape is a builder's call, but the
*requirement* is not optional: a client on the Anthropic surface must reach
the Anthropic-native upstream, or Claude Code loses signed thinking blocks.

**Credentials.** The virtual key travels as `x-bf-vk` for Claude Code (via
`ANTHROPIC_CUSTOM_HEADERS`) and as the `model` field for Qwen Code. The
replacement keeps the *mechanism* — a gateway-local bearer token that the
harness writes into its settings — and drops the name.

### The gateway is itself a Pydantic AI provider

The gateway is not only something Pydantic AI talks *to*. It is something
Pydantic AI can talk to *as a provider*, and that is what makes the
harness-agnostic goal reachable rather than aspirational.

`OpenAICompatibleProvider` takes a name, a `base_url` and an `api_key`:

```python
provider = OpenAICompatibleProvider(
    'bodai-gateway', base_url='http://127.0.0.1:<port>/v1', api_key='...'
)
agent = Agent(OpenAIChatModel('minimax/MiniMax-M3', provider=provider))
```

Three consequences:

1. **The fleet's own Pydantic AI code can point at the gateway** with the
   same provider call, so an internal service can route through the shared
   gateway when it wants the shared catalogue and failover, and go direct when
   it does not.
2. **Pax can drive the gateway**, which makes Pax a first-class harness in
   this fleet rather than a guest. `pax -m bodai-gateway:minimax/MiniMax-M3`
   reaches the same routing decision Claude Code does. That is the concrete
   form of "harness-agnostic model selection" — the model string is the same
   string, whichever harness carries it.
3. **The provider-prefixed model id is a Pydantic AI convention, not a Bifrost
   quirk.** The upstream docstring's own example uses `qwen/qwen3-coder`, and
   Bifrost's provider-prefixed ids (`minimax/MiniMax-M3`, at
   `session_buddy/worker.py:171`) were the same idea. So the "provider-prefixed
   model-id translation" rebuild item in §10.4 of the evaluation is resolved
   by adopting Pydantic AI's `<provider>:<model>` syntax rather than by
   rebuilding a translator.

The `name` argument is not cosmetic — it identifies the service in message
history and telemetry, and stateful data (response ids, file ids) only returns
to a provider of the same name. The gateway gets one stable name.

### Verifying the gateway

The gateway's correctness criterion is not "the unit tests pass" — it is
"Claude Code still works." A mapping bug in Anthropic content blocks breaks
the harness, not a test, and there is **no recorded-traffic fixture corpus
in the repo** to catch it.

So verification is a deliverable with two parts, and it needs to be funded as
one:

- **A captured corpus.** Real Claude Code request/response pairs — including
  `tool_use` / `tool_result` blocks and the SSE event framing — captured
  against the Bifrost gateway while it is still running, and replayed
  against the native gateway. The comparison is byte-and-semantics equality
  on the response, not "a 200 came back".
- **A live end-to-end run.** An actual Claude Code session against the native
  gateway, exercising a tool call, because the corpus only proves the paths
  that were captured.

Capturing the corpus is a prerequisite for cutover, not a follow-up. It can
only be captured while Bifrost is still serving, which is an argument for
doing it before Stage 2, not after.

### The semantic cache, settled by measurement

The decision to drop the semantic cache (rule 1) is now backed by numbers
recorded in `mahavishnu/bifrost/models.py`, not by the hit rate alone:

- Claude Code carried 11,077 of 11,103 requests (99.8% of gateway traffic),
  and the response cache served **43** of them — worth **$2.60 per month**
  against a **$4,832** monthly bill.
- Every *consulted* request paid an embedding round trip of ~950 ms, and
  **59% of those failed outright**, because a Claude Code turn routinely
  carries more text than the embedding model's 8192-token input ceiling.
- It was also a **correctness hazard**: the cache bucket is one static string
  shared by every Claude Code session on the host, and identity scoping
  partitions by virtual key and user — and Claude Code sends no user id, so
  all sessions land in one scope. **Two cross-session cache hits were
  measured in 24 hours**, one session served another's response.

A cache that costs 950 ms on 59%-failing lookups, returns $2.60 against
$4,832, and occasionally serves one session's response to another is not a
cache. It is a latency tax with a correctness bug.

**The provider's own prompt cache is a different mechanism and is untouched by
this** — it caches the request's token prefix upstream, and on this path it
already serves **91-92% of input tokens** (96-99% per request in steady
state). That is what Pydantic AI's `Caching` capability preserves; it is not
what is being dropped.

### Deletion staging

"Delete Bifrost outright" is executed in two stages, and the distinction
matters.

**Stage 1 — now.** Delete everything that exists only to *manage* Bifrost:
`mahavishnu/bifrost/cache_headers.py`, `cache_eviction.py`, the cache surface
of `gateway.py`, `toggles.py` and `live_config.py`, `policy.py`,
`complexity_report.py`, `lifecycle.py`, `verify.py`, the CLI consolidation
surface, `config/bifrost/`, and the Bifrost config template. None of this is
on the request path.

**The Redis Stack server is NOT Bifrost's to delete.** The
`ai.bifrost.redis-stack` launchd job runs `redis-stack-server` on **6379**,
and 6379 is shared fleet infrastructure: 30 live references in Mahavishnu, 11
in Akosha, 4 in Oneiric, plus mcp-common's and Bodai's storage mappings. It
backs Oneiric's cache adapter, the redis-streams queue, Akosha's event stream,
and Mahavishnu's `bodai_hook_bridge`. **Stage 1 retires the Bifrost launchd
job and the Bifrost key namespace only.** Removing the server would surface
as queue failures and event-stream gaps in components that have nothing to do
with the gateway.

> **Superseded 2026-12-05.** The reasoning above held while the Stack build
> was the only Redis on the box: the *server* had to stay even though the
> *job name* could go. Two things have since changed. `redis-stack-server`
> is uninstalled, so the server is now plain Redis 8.12.1 (core only, no
> Stack modules) running as the Homebrew service `sh.brew.redis`; and the
> `ai.bifrost.redis-stack` job and its supporting files are deleted. The
> shared-infrastructure conclusion is unchanged and still binding — 6379 is
> the fleet's Redis and nothing here authorises touching it. What Stage 1
> authorises is the job's *name* and the Bifrost key namespace, and that is
> what was retired.

(An earlier draft of this document said "the Redis Stack instance on 6380".
That was wrong in both the port and the ownership: 6380 appears nowhere in
the fleet, and the instance on 6379 is shared.)

**Stage 2 — at cutover.** Remove the Bifrost process itself, once the native
gateway serves the same surfaces.

**Deleting the gateway process before the replacement exists would break
Claude Code**, and Claude Code is the operator's own working session. The
staging above is my reading of "delete outright" as "no compatibility window
and no second routing path", with the process removal sequenced behind the
replacement. If the intent was literally to remove the process first and accept
a broken harness until the replacement lands, that is a one-line change to
this section and a different conversation about who is broken while.

### The plan index is re-pointed at the generator, not the index

The Authority Matrix in `docs/plans/PLAN_INDEX.md` has a row reading:

```
| Cross-repo LLM provider defaults and Bifrost routing | `docs/plans/2026-11-07-mcp-profile-groups-and-shared-llm-egress.md` |
```

That row's authority moves to this decision record. **The edit belongs in
`scripts/regenerate_plan_index.py`, not in `PLAN_INDEX.md`** — the index is
generated, so a hand-edit is regenerated away.

There is a live hazard here. The generator emits the hand-curated Authority
Matrix only when `_is_mahavishnu_layout()` is true, which it determines by
the presence of `BODAI_REPO_REGISTRY.md` at the repo root. That file is
currently **deleted in the working tree** by another session's work, so a
regeneration in this state falls back to a generic auto-generated matrix and
**silently drops every hand-curated row** — including the Bifrost one. The
rows reappear when the registry file returns.

So the ordering is: re-point the row in the generator, and do not treat a
regenerated index as authoritative while the layout gate is false. The
generator's fallback behaviour is itself worth a fix, because a regenerated
index that quietly loses its curated rows is a trap for whoever runs it next.

### The Bifrost-referencing documents, and what happens to each

A sweep of the five document stores found **49 non-archived files** carrying a
Bifrost, LLM-gateway or `:8471` reference. `docs/adr/` has **zero** — ADR 018
"MCP Gateway Pattern" is the MCP gateway, not the LLM gateway.

The disposition falls into five shapes:

| Shape | Count | Examples | Action |
|---|---|---|---|
| **The document *is* about Bifrost** | 14 | `2026-10-17-bifrost-oneiric-gateway-adapter`, `2026-11-08-bifrost-cache-layers`, `2026-11-20-bifrost-config-store-lock-contention`, `2026-11-01-bifrost-cache-eviction-and-threshold`, `2026-10-29-bifrost-bodai-cache-wiring` | `role: historical`, `superseded_by:` this decision record — **except** the two that still hold open work (see below) |
| **Bifrost is load-bearing inside a broader document** | 25 | `2026-11-07-mcp-profile-groups-and-shared-llm-egress` (its Bifrost half dies, phases 1–4 live), `2026-11-25-gpt-6-luna-model-id-update-design` (approved — holds the OpenAI fallback policy the native service must own), `2026-11-22-fleet-green-baseline-repair` (test pins are Bifrost-conditioned), `2026-11-01-control-plane-consolidation` (its envelope names the Bifrost egress decision) | Keep `active`, re-point the Bifrost half |
| **The substantive rebuild work lives here** | 2 | `2026-10-29-bifrost-minimax-anthropic-route` (Anthropic-protocol-on-MiniMax and the alias map), `2026-10-21-bifrost-cli-consolidation` (`status: complete`, `role: superseded`, `last_reviewed: 2026-11-28` — but with REQ-BIFROST-031 outstanding: the `mahavishnu bifrost smoke` command it planned was never built, so its pre-flight criterion is unmet) | **Re-home the requirements into this design before marking historical.** A plan with an unmet requirement is not history. |
| **Incidental mentions** | 10 | OTel-producer census rows naming `bifrost-http`, running-service lists, illustrative examples | Text refresh only |
| **Outside the five stores** | — | `CLAUDE.md` (the ecosystem port table lists Bifrost `:8471`), `README.md`, `CHANGELOG.md` | Update with the rest of Stage 1. `config/bifrost/README.md` was **deleted** in Stage 1 (commit `60b7ba010`) — its `redis-stack-ctl` section was dead — so there was nothing left to update |

Two carve-outs are worth naming because they would be easy to retire by
mistake:

- **`2026-11-08-bifrost-cache-layers`** holds *two* things. The gateway
  semantic-cache half dies with the cache (rule 1). The **provider
  prompt-cache** half — the 91-92% of input tokens served from upstream —
  is provider-generic and survives. It needs one clause splitting the two
  before it becomes historical.
- **`2026-11-05-terminal-codex-worker-and-bifrost-routing`** also holds two
  things. The terminal-codex worker decision survives; *"codex joins the
  Bifrost gateway"* is superseded by rule 3.

**Two documents must not be retired yet.** `2026-11-25-gpt-6-luna-model-id-update-design`
is `approved` and holds the live policy that Bifrost owns the OpenAI
`gpt-6-luna` outage and quota fallback — the native routing service must own
that fallback *before* the spec can land. And `2026-10-21-bifrost-cli-consolidation`
was re-reviewed on 2026-11-28 and closed as `status: complete` / `role: superseded`,
so it is not `partial` — but its own §"Outstanding — REQ-BIFROST-031" records
that the merged `mahavishnu bifrost smoke` command was never built, so its CLI
surface is still unfinished live work.

### What the migration absorbs beyond the gateway

This is where the maintenance relief comes from, and it is deliberately wider
than the routing service. The mapping is from Pydantic AI's core capability
surface — 70 capability names ship in `pydantic_ai.capabilities` — against the
fleet's hand-built subsystems.

| Fleet subsystem | Pydantic AI replacement | Verdict |
|---|---|---|
| Sequential provider-fallback loop inside the Pydantic AI adapter (`_execute_with_fallback`, ~76 logic lines) | `ModelFallback` | Replace — the highest-confidence win in the fleet, and it lives *inside* the Pydantic AI adapter |
| Agno's homegrown `FallbackModel` (`engines/agno_fallback_model.py`, 128 logic lines) | `ModelFallback` / `FallbackModel` | Replace — a literal reimplementation of Pydantic AI's class against Agno's base |
| 178-tool MCP surface, all tools in context | `ToolSearch` + `defer_loading=True` | Replace — native on Anthropic BM25/regex and OpenAI Responses, local `search_tools` elsewhere, and append-only delivery preserves the cached prefix |
| Prompt-prefix cache preservation (compaction plan) | `Caching` capability, unified `cache` setting | Replace — this is provider-native prompt caching, *not* the dropped semantic cache |
| Tool-output compaction / history processing | `HistoryProcessor`, `ProcessHistory` | Replace — *not* `ClearToolResults` / `ToolOutputLimits`, which are not core capabilities |
| Hand-rolled middleware around model calls | `Hooks`, `WrapModelRequestHandler`, `WrapRunHandler`, `WrapToolExecuteHandler`, `WrapToolValidateHandler`, `WrapOutputValidateHandler`, `WrapNodeRunHandler` | Replace |
| Hand-rolled MCP client plumbing | `MCP` capability | Evaluate |
| Local workspace / terminal plumbing | `LocalWorkspace` | Evaluate |
| Observability plumbing | `Instrumentation` (Logfire) | Evaluate — Logfire is already in the fleet |
| Web search / fetch / file understanding | `WebSearch`, `WebFetch`, `FileUnderstanding`, `XSearch` | Evaluate |
| Structured output validation | `OutputContext`, `ValidatedToolArgs`, `RawOutput` | Already used by the existing adapter |
| Hand-rolled JSON-fence extraction in Crackerjack (~45 logic lines) | `output_type=<BaseModel>` | Replace — a textbook case; `Field(ge=0.0, le=1.0)` replaces the confidence clamp |
| Goal parsing in `goal_team_factory.py` (~47 logic lines) | `Agent(output_type=ParsedGoal)` | Replace — `ParsedGoal` is already a Pydantic `BaseModel` |
| Terminal coding harness (Pax as primary harness) | `pydantic-ai-harness` `Coder()`, `pax --agent` | **Evaluate with care** — see below |
| Agno engine adapters | Pydantic AI agent + `AgentNode` + `DynamicCapability` / `CombinedCapability` | Evaluate — largest migration, latest stage |
| **Embeddings: 5 providers, 5 dimension regimes** | *none* | **Not a Pydantic AI problem.** This is a dimension-source problem. Fix in Oneiric as a single source of truth, tracked separately. |
| **Oneiric's `CircuitBreaker`** | *none* | **Compose, do not delete.** See below. |
| **Circuit breakers / DLQ outside the LLM path** (`core/resilience.py`, 919 logic lines) | *none* | **Not a Pydantic AI problem.** Leave them. |
| **LlamaIndex adapter (1,129 logic lines)** | *none* | **Not an LLM-framework wrapper.** It is chunking, embedding, OpenSearch and postprocessing; the LLM surface is one synthesis call. Pydantic AI has no retrieval. Exclude. |
| **Prefect adapter (1,650 logic lines)** | *none* | **Not an LLM framework.** There is no LLM call anywhere in it — it is a durable orchestrator. Exclude; the successor would be Hatchet or plain `asyncio`. |
| **The in-house Textual TUI (1,853 logic lines)** | *none* | **Not an agent surface.** It is read-only diagnostics: 12 tabs, a fuzzy palette over Bodai verbs, a pool monitor. No model call, no agent loop, no tool invocation, no file editing. Pax's `Coder()` replaces ~0 lines of it. |
| **Oneiric layered config, structlog** | *none* | Stays. Pydantic AI sits above Oneiric. |
| **mcp-common health feed, auth** | *none* | Stays. |

**`CircuitBreaker` composes with `ModelFallback`; it does not yield to it.**
They are different primitives. `ModelFallback` is *try-the-next-one-on-error*:
it holds no state between runs and will re-attempt a provider that is known to
be failing. Oneiric's `CircuitBreaker` is *don't-call-this-one-for-now*: an
explicit state machine (closed → open after 5 failures → half-open one probe
after 60 s) whose state survives between calls, so a known-bad provider is
not called at all. Pydantic AI has no equivalent. The breaker must be
extracted into a shared module and composed with the fallback capability, not
deleted in favour of it.

**On Pax and the TUI.** The in-house TUI is a read-only diagnostics surface;
Pax is an agent surface. They are not competitors, and adopting Pax does not
retire the TUI. What Pax *would* replace is closer to the Agno agent driven
from a terminal through `mahavishnu/terminal/` — a harness-driven agent, not
a TUI-embedded one. Note also that
`docs/decisions/2026-08-25-bodai-tui-contract.md` restricts a new Textual
TUI to two fleet-observability scopes; a Pax-style agent TUI falls outside
both, so adopting one would require amending that decision.

The "not a Pydantic AI problem" rows matter as much as the ones that are. An
honest migration assessment has to say where the framework does not help, or
the work becomes framework-shaped rather than problem-shaped.

### Sequence

Ordered by risk and by what unblocks the next step.

1. **The provider catalogue moves to Oneiric** and the loader is fixed. This is
   the prerequisite for everything else and stands alone even if the gateway
   never changes.
2. **Stage 1 deletion** — remove the Bifrost control plane.
3. **The router** — Oneiric routing library, Jev classifier via `SelectModel`,
   `ModelFallback` policy, alias resolution.
4. **The library path** — Mahavishnu, Session-Buddy, Crackerjack call the
   router in process. This is where the fleet gets the benefit without any new
   process.
5. **The gateway process** — thin proxy, OpenAI and Anthropic surfaces.
   Cutover from Bifrost; then Stage 2 deletion.
6. **The wider migration** — `ToolSearch` against the MCP surface, `Caching`
   and `HistoryProcessor` against the compaction plan, then the engine-adapter
   question (Agno, LlamaIndex) and Pax as the primary harness.

Steps 3 and 4 deliver the value; step 5 is what makes the harness-agnostic
goal reachable; step 6 is the maintenance relief.

## Decisions Les has taken

- The semantic cache is not carried forward.
- The complexity router is carried forward, using Jev.
- The native routing service is the default gateway for all harnesses,
  including subscription-backed clients.
- Configuration authority moves to the package; local overrides in XDG;
  `settings/local.yaml` dropped.
- Headroom is evaluated separately and is not part of this scope.
- Option D: Pydantic AI's `SelectModel` with `typesafe:jev-latest` supplies the
  model-selection layer.
- Bifrost and its supporting code are deleted; effort concentrates on
  Pydantic AI / Pax / Mahavishnu features.

## What is left for the builder

- The exact shape of the router's public API in Oneiric, and whether it lives
  under `oneiric/adapters/llm/` or a new `oneiric/routing/` package.
- Whether `SelectModel` is used literally (a `SelectModel` capability on a
  routing agent) or as a behavioural reference while the proxy path calls the
  Jev classifier directly. The design supports both; the proxy path probably
  wants the latter, because a proxy has no agent step to hang a capability on.
  This is the one place where Option D's shape does not quite fit and needs a
  decision at implementation time.
- Whether provider selection on the Anthropic surface is a catalogue rule or a
  request header, replacing Bifrost's `x-bf-route: anthropic_native`. The
  requirement is fixed; the mechanism is not.
- The `ProviderConfig` field changes needed to load the operator catalogue.
- **The catalogue's schema.** The current `task_routing` is keyed by
  Mahavishnu's 18 `TaskCategory` names, while the classifier emits the Jev
  tiers (SIMPLE / MEDIUM / COMPLEX). Whether these are one table with two key
  spaces, two tables, or a rewrite is a schema decision. It matters because
  `ProviderConfig.task_routing` has **no case normalisation**, and a
  `CODE_GENERATION:` key paired with a lowercase task type silently misses
  and falls through to the default. Making the catalogue live for three
  consumers makes that bug live too.
- **Which providers belong in the shared catalogue.** `runpod_public` carries
  `endpoint_id_env` and `base_url_template` — a Mahavishnu worker concern in
  a file that becomes Oneiric's shared package. Does it stay (forcing
  `ProviderConfig` to model template URLs), move to Mahavishnu's local layer,
  or go?
- The exact failover semantics for the HTTP path (failover before first byte
  only, or including mid-stream?).
- Whether the gateway binds a new port or takes Bifrost's 8471.
- The replacement for `mahavishnu/bifrost/models.py` — the harness descriptor
  module that writes `ANTHROPIC_BASE_URL`, `OPENAI_BASE_URL`,
  `ANTHROPIC_CUSTOM_HEADERS` and the three model slots, pointed at the native
  gateway.
- The order of the wider migration steps in §"What the migration absorbs".

## Decisions taken by the operator (2026-11-27)

1. **The classifier is Pydantic AI's `DecisionModel` with `typesafe:jev-latest`,
   primary.** The 98-regex classifier becomes the **fallback**, used when Jev
   is unavailable or errors. The operator's reasoning: a decision made
   through the Decisions protocol and Jev is more accurate than regexes
   alone.

   The shape is a direct fit. `DecisionModel` sends **one** request per
   decision (`decide()`), and each field of the `output_type` is one
   question whose *type* picks the kind: a `bool` is a yes/no, a `Literal` or
   `Enum` of strings is a pick-one, whole numbers from 0 with a description
   per level are a rubric. So the tier taxonomy is a `Literal["SIMPLE", "MEDIUM", "COMPLEX"]` output type, and the answer comes back as a
   distribution with a confidence. `DecisionModelSettings` carries the
   thresholds.

   This also settles the never-built `decision/` category question: Pydantic
   AI's three question kinds — noul, choice, score — are exactly that
   category's planned `Question` discriminated union. The category is not
   being reimplemented in Oneiric; it is being *replaced*.

   **One cost note, for budgeting rather than for re-deciding.** A decision
   costs one wire request on the critical path. Bifrost's classifier had the
   same shape (one request, a one-message window) and measured 89,406 input
   tokens across 762 requests in a closed hour. The DecisionModel's system
   prompt carries the taxonomy, so it will not be cheaper than that. It is
   a different order of magnitude from the "18 wire requests per logical
   call" figure in the Pydantic docs, which belongs to code mode and
   structured-output retry multiplication, not to the decision model.

2. **`settings/local.yaml` is dropped in favour of its XDG counterpart.**
   Two `local.yaml` files are too confusing to keep, and the XDG copy
   already sits at higher precedence.

   This is a **merge, not a deletion**, and the merge is small and bounded.
   Today's two files:

   | File | Unique top-level keys | Overlapping keys |
   |---|---|---|
   | `settings/local.yaml` (project) | `learning`, `goal_teams`, `server_name`, `integrations`, `bifrost`, `llamaindex_embed_batch_size`, `llamaindex_embed_max_retries` | `terminal`, `adapters` |
   | `~/.config/mahavishnu/local.yaml` (XDG) | `opensearch`, `agno`, `log_level`, `otel_ingester`, `qc`, `mcp_state`, `observability` | `terminal`, `adapters` |

   Because the XDG copy already shadows the project copy on `terminal` and
   `adapters`, the effective configuration today already comes mostly from
   XDG. Dropping the project file therefore loses nothing on those two
   blocks. Six unique keys need to move (`bifrost` dies with the gateway),
   and the rest stay where they are.

3. **The harness is a composed agent, loaded through `pax --agent`.** Stock
   Pax pointed at the gateway keeps the single-base-URL chokepoint; a
   composed agent does not, because we construct the provider and can wrap
   it in `FallbackModel(gateway_model, direct_model)`.

   The catch, and the reason the composition is deliberate rather than
   incidental: `--agent` loads **none** of Pax's plugins — no code mode, no
   MCP, no `Coder`, no `RepoContext`, no compaction, no sandbox, no skills.
   So the composed agent must carry `Coder()` and the capabilities we want
   itself. **Stock Pax remains the path that exercises the full harness**,
   so a pilot tests stock first and treats `--agent` as the second stage.

   **And the fleet's own harness estate does not port for free.** A
   source-verified compatibility audit against the Pax implementation records:
   **46 of 48** folded agent descriptions are unsupported, there is no
   `tool_resolver`, `allowed-tools` is **ignored**, and there is no
   SkillsSigner check. `/resume` is import-and-copy — lossy translation, not
   a shared live session. Default permission mode is **`full`**, with the
   default `LocalWorkspace` at host access rather than isolation. And
   `--worktree` is repo-local (`<repo>/.worktrees/NAME`), **not** the fleet's
   canonical XDG worktree root, and may remove a clean worktree on exit.

   So the composition work is larger than "point an agent at a provider".
   It includes a compatibility layer for the 48 agent definitions, the 58
   skills, the MCP server set and the permission rules — and the permission
   default needs to be set explicitly before any pilot that executes tools.
   The peer plan's §4.7.1 has the full inventory of what ports and what
   does not.

4. **The harness workers get their model from our catalogue.**
   `mahavishnu/workers/cloud_worker.py` is the intended home of
   "classify → pick a model → dispatch", but it is dormant: `WORKER_REGISTRY`
   has 43 entries and no `"cloud"` key. The live path is the `terminal-*`
   worker family, where **the harness picks the model** and the gateway only
   proxies what arrives. Making the native routing service the thing that
   picks the model for those workers is what makes `task_routing`
   load-bearing again and makes decision rule 3 true in practice.

   `terminal-clai` becomes **`terminal-pax`**, and `terminal-ipython` is
   **subsumed** — it is already dead. The sweep that answered this found
   three things worth recording here:

   - **`terminal-clai` never reached the fleet's routing.** Its command is
     `clai --no-stream` with **no `-m`**, so `clai` used its own default
     (`openai:gpt-6.1-sol`) and talked to OpenAI directly. The Bifrost env
     injection covers only `terminal-claude`, `terminal-qwen` and
     `terminal-codex` — `terminal-clai` got no base URL at all, and
     `settings/models.yaml` `task_routing` never reached it. It also has no
     production caller.
   - **`terminal-ipython` is a bare IPython REPL** — no agent, no tools, no
     model, no consumer for `worker:ipython`, and nothing spawns it. Pax's
     `IPythonCodeMode` capability (`pydantic_ai_harness.ipython_code_mode`)
     is the thing that actually does what a reader might have hoped it was:
     a `run_code` tool over a persistent IPython kernel with the agent's own
     tools injected as functions and state carried across calls. It is **not
     a sandbox** — full user permissions — which is why it belongs on the
     agent side, not as a standalone REPL worker.
   - **There is currently no working model-selection plumbing to any
     `terminal-*` worker.** `mahavishnu_launch_worker(model=...)` accepts a
     model and echoes it back in the response but **never passes it to
     `spawn()`**; `DurableWorkerManager.spawn()` has no model parameter at
     all. The parameter is decorative. **Pax is the first `terminal-*` worker
     whose CLI accepts an explicit provider-qualified model id**, which
     makes it the natural first place to attach the routing catalogue — and
     it makes `pax -p` *require* `-m`, since headless Pax has no default
     model.

   Two hazards in the replacement, both found by the sweep and both cheap to
   get wrong:

   - **`/bin/pax` is the BSD archive utility**, present on every macOS box,
     and `scripts/launch_mcp.py` *appends* `~/.local/bin` to PATH rather than
     prepending it. So `shutil.which("pax")` — the tool gate — resolves to
     the archiver, and a `terminal-pax` entry gated on `requires_tool="pax"`
     would report **READY on a machine with no Pax installed at all**. The
     gate must be `requires_tool="pydantic-ai-pax"`.
   - **Pax has no `--permission-mode` flag.** Its vocabulary is
     `{full, auto, read-only}` and version 0.81.0 defaults to `auto`.
     Check the effective `run.permissions` in the worker's launch context.
     Neither approval modes nor a Git worktree are process isolation.

   The cutover is **add, verify, then retire**, not an in-place rename.
   Add `terminal-pax` alongside `terminal-clai` so explicit callers are not
   redirected silently. After the isolated pool smoke passes and remaining
   callers are migrated, retire `terminal-clai` and `terminal-ipython` per
   [Task 17](../plans/2026-11-28-native-llm-routing-service-implementation.md#task-17-terminal-pax-receives-a-model-retire-terminal-clai-and-terminal-ipython).
   This smoke test does not reopen the superseded Phase C paired pilot.
   Keep `terminal-claude`, `terminal-qwen`, `terminal-codex` and
   `terminal-deepagents` available as explicit choices.

   `pax -p` is, fortunately, **exactly the one-shot shape the worker
   contract wants**: it prints only the answer, exits 0 on success and 1 on
   failure, which matches the `__MAHAVISHNU_DONE__ rc=N` contract with no
   change to `ShellWorker`. And `--worktree` must not be used — it is
   `<repo>/.worktrees/NAME`, not the fleet's XDG root, and may remove a clean
   worktree on exit.

5. **The plan boundary is the routing service**, with the wider Pydantic AI
   migration carried as explicit follow-on plans. The concurrent session's
   plan already covers that surface with its own phases A–E and its own
   verdict-per-surface rule.

6. **Bifrost is shut down now and the fleet runs without it.** The command
   is `mahavishnu bifrost stop`, which does the right thing in the right
   order — `repoint_harnesses("direct")` restores the harness endpoints
   *before* `bootout()`, `kill_listener()` and the ready-file removal, so
   the harnesses never point at a dead port.

   This is also the fail-open question answered in practice: the harnesses
   return to straight MiniMax, which is the state `m#1944` recorded as the
   original intent — *"keep claude code going straight to minimax but all llm
   and worker calls from/through the bodai components should use the bifrost
   gateway — at least for now"*.

## Open questions for the operator

Each is asked with a recommendation, so it can be answered with a correction
rather than a blank.

1. **Where do `pydantic-ai-slim[typesafe]` and the HTTP framework live?**
   The concurrent fleet-adoption session's plan
   (`docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md`) reaches the same
   conclusion from the other direction, in §4.13: the *file-backed routing
   table* is one of four things the fleet has that Pydantic AI does not, and
   it calls it "the single strongest reason the fleet keeps its own routing
   content" — Pydantic's `ModelRouter` is configured in Python and does not
   publish an `AgentSpec` entry, so core `SelectModel` is code, not config.
   That plan also concludes that the gateway "would be an
   `OpenAICompatibleProvider(base_url=...)`; the *routing* stays in oneiric",
   and it flags that Oneiric has no `pydantic-ai` dependency today, so
   Option B needs one — a real, unpriced cost.

   *Recommendation:* **split content from implementation, as above.** Oneiric
   owns the **catalogue** — provider table, alias map, tier→model table,
   rules — as pure data plus small pure-Python resolution, and takes **no**
   new dependency. The Pydantic AI implementation — the `DecisionModel`
   classifier, `ModelFallback`, the `SelectModel` seam — and the HTTP server
   live in a small package that depends on Oneiric. Oneiric stays the
   foundation it is, and the classifier's dependency does not become
   mandatory for every Oneiric consumer, which matters because
   session-buddy, crackerjack, akosha and mcp-common all depend on Oneiric
   and none of them has `pydantic-ai` installed.

   The open sub-question this raises: **does session-buddy need the Jev
   classifier, or only the catalogue?** If only the catalogue, session-buddy
   can keep its own `FallbackChain` and gain nothing new. If it needs the
   classifier, it needs the implementation package too.

2. **What authenticates callers to the gateway?** Bifrost enforced auth on
   inference with a virtual key whose live credential is a bcrypt hash in the
   SQLite config store — one of the things being deleted. The fleet's own
   harness config already carries a bearer token in plaintext.
   *Decision (operator, 2026-11-27):* a static token in
   **`~/.config/secrets.env`**, bound to loopback, replacing `x-bf-vk` with a
   name change. That file is already the fleet's credential home — mode 0600,
   holding `MINIMAX_API_KEY`, `TYPESAFE_API_KEY`, `OPENAI_API_KEY` and
   `BIFROST_VIRTUAL_KEY`. The token's name changes; the file does not. Not
   mcp-common's auth, which was designed for MCP servers rather than
   inference.

3. **What is the rollback?** — *resolved by decision 6.* Bifrost is being
   shut down now, so the native gateway has no predecessor to roll back to.
   The safety property comes from the shape instead: the harnesses return to
   straight MiniMax, which is a working configuration, and the native gateway
   is built and proven **beside** it rather than replacing it in place. The
   residual question is what the native gateway's own rollback is once it
   does take over — and the answer is the same one: a one-line change of the
   harness's base URL back to MiniMax, which is exactly what
   `mahavishnu bifrost cc-url direct` demonstrates today.

4. **What happens to session-buddy's embedding leg?** — *resolved by the
   Bifrost shutdown; the dimension question is tracked by the embedding
   migration plan.* `session_buddy/reflection/embeddings.py:317` was the only
   live `x-bf-vk` sender in the fleet and the only consumer of the
   gateway-side semantic cache configuration for `text-embedding-3-large` at
   768 dimensions. With Bifrost down it loses the gateway's embedding
   configuration and needs a direct path with an explicit dimension
   contract. Which dimension that is belongs to the embedding-dimension
   migration, not to the routing service.

5. **What does "Mahavishnu operates the shared fleet instance" require as a
   deliverable?**
   *Recommendation:* launchd supervision, a `/health` endpoint, and a CLI.
   No MCP tools at first — the repo's own `mcp-backend-wiring-discipline.md`
   requires a working data feed and an integration e2e test per registered
   tool, and that is a large surface to carry for a gateway whose primary
   consumer is a CLI. The operational record the design is reacting to —
   launchd reporting "running" while the port refuses connections — makes
   `/health` non-optional.

## Related documents

- `docs/analysis/2026-11-27-native-llm-routing-evaluation.md` — the research
  record behind this design.
- `docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md` — the **sibling
  plan**: the Pydantic AI adoption surfaces the routing plan does not cover
  (code mode against the 178-tool surface, compaction, the Pax harness
  decision, durable execution, the engine question). Both plans share one
  Decision Rule: every adoption surface gets a recorded verdict — replace,
  wrap, or reject.
- `docs/decisions/2026-11-27-native-llm-routing-service.md` — the scope
  decisions this design implements.
- `docs/decisions/2026-10-14-decision-adapter-category.md` — the typed contract
  for the `decision` category that Option D supersedes.
- `docs/plans/.archive/2026-10-14-decision-adapter-category.md` — the plan whose
  transport assumption Option D replaces.
- `docs/decisions/2026-11-07-bifrost-complexity-router.md` — the measurement
  that motivates keeping the capability and dropping the implementation.
