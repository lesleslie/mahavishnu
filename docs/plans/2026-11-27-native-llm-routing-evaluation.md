---
status: complete
role: implementation
kind: audit
date: 2026-11-27
last_reviewed: 2026-11-29
superseded_by:
blocks_on: []
topic: llm-routing
title: "Native LLM routing — evaluation of replacing the Bifrost gateway"
related:
  - docs/decisions/2026-11-27-native-llm-routing-service.md
  - docs/decisions/2026-10-14-decision-adapter-category.md
  - docs/plans/.archive/2026-10-14-decision-adapter-category.md
  - docs/decisions/2026-11-07-bifrost-complexity-router.md
  - docs/plans/2026-11-07-mcp-profile-groups-and-shared-llm-egress.md
---

# Native LLM routing — evaluation of replacing the Bifrost gateway

**Date:** 2026-11-27
**Status:** research record. No implementation is authorised by this document.
**Related decision:** `docs/decisions/2026-11-27-native-llm-routing-service.md`

> **Closed 2026-11-29.** The evaluation is finished. It produced
> `docs/decisions/2026-11-27-native-llm-routing-service.md` (settled
> 2026-11-27), whose rule 10 deletes the Bifrost gateway outright and whose
> rule 7 gives the provider catalogue a single home. The implementation
> follows in `docs/plans/2026-11-28-native-llm-routing-service-implementation.md`.
> This document is the analysis that fed that decision and is kept as the
> record of it; nothing here is live work. Its `status` is `complete`.

## 1. The question

Mahavishnu currently routes its LLM traffic through a locally-running Bifrost
gateway (`127.0.0.1:8471`). The gateway has accumulated operational friction and
configuration duplication that is not matched by the value it returns. This
document records the evaluation of replacing it with a routing implementation
native to the Bodai fleet.

The shape of the replacement is not a gateway re-implementation. Section 3
shows that the failover primitive already exists in Oneiric and is Bifrost-free.
What exists today in the Bifrost path is a URL resolver plus a set of policies
that need relocating, not a transport that needs rebuilding.

## 2. Why Bifrost is being reconsidered

### 2.1 The complexity router did not do what its policy claimed

`docs/decisions/2026-11-07-bifrost-complexity-router.md` records the measured
behaviour of Bifrost's complexity router over one closed hour:

- The classifier cost **89,406 input tokens** on the Claude Code path, plus
  **125,421** more from session-less direct clients. The record's own
  assessment: *"a classifier that costs about as many tokens as the output it
  moved."*
- The per-turn routing intent almost never fired: **230 of 236** SIMPLE-tier
  requests stayed on `MiniMax-M3`.
- What actually moved the model was the session binding, and it moved it the
  wrong way — **279 MEDIUM and COMPLEX requests were served the cheap model**
  against their tier's instruction.

`session-affinity` is a built-in routing engine in the pinned transport. It is
not a provider setting, not a plugin, and not a `governance_config` key — the
store exposes no switch for it. A native implementation does not inherit this
failure mode, because there is no equivalent of a session binding that
overrides the routing policy.

### 2.1a Correction: the mechanism is the rule set, not session affinity

**Revised 2026-11-27, after reading `config/bifrost/config.template.json`
directly.** The attribution above is wrong. The routing mechanism is a set of
**eight declarative CEL rules**, evaluated first-match-wins in ascending
priority, and `session-affinity` is not among them:

| Pri | Rule | Condition | Target |
|---|---|---|---|
| 3 | Simple Tasks → Concise Model | `x-bf-route == anthropic_native && complexity_tier == SIMPLE` | `minimax-anthropic/MiniMax-M3.1-Flash` |
| 5 | Anthropic-Native Claude Code Route | `x-bf-route == anthropic_native` | `minimax-anthropic` (provider only; keeps the caller's model) |
| 10 | Think Tasks | `x-bf-task == think` | `minimax-openai/MiniMax-M3` |
| 20 | Long Context Tasks | `x-bf-task == long_context` | `minimax-openai/MiniMax-M3` |
| 30 | Web Search Tasks | `x-bf-task == web_search` | `minimax-openai/MiniMax-M3.1-Flash` |
| 40 | Vision Tasks | `x-bf-task == image` | `minimax-openai/MiniMax-M3.1-Flash` |
| 50 | Background Tasks | `x-bf-task == background\|cheap\|high_throughput` | `minimax-openai/MiniMax-M3.1-Flash` |
| 60 | Classify / Extract Tasks | `x-bf-task == classify\|extract` | `minimax-openai/MiniMax-M3.1-Flash` |

Three things follow, and they change the design.

**Only one rule consults the tier.** Rule 3 is the only rule that reads
`complexity_tier`, and its own description says the complexity analyzer
"runs at all only because this rule references it". The other seven are
gated on caller-supplied headers. So the classifier is not a general router
that the tier steers — it is a single downgrade rule for one header path.

**The policy is downward-only, and it is stated, not inferred.** Rule 3
targets a cheaper model for SIMPLE and does nothing for MEDIUM or COMPLEX,
because "pinning a model on the higher tiers would override Claude Code's
per-slot selection and would move the haiku slot onto the heavy model".
Rule 5 pins the *provider* and leaves the *model* alone. The measured
misbehaviour is best explained by rules 30/40/50/60 firing on `x-bf-task`
headers — which bypass the tier entirely and target the cheap model — not by
a session binding outranking the policy.

**The rule set is portable, and that is the good news.** Eight declarative
rules with conditions, targets and fallbacks is a *better* foundation for a
native router than "session affinity": it can be read, tested, and ported
rule-for-rule. The native router should carry these rules forward as data,
not re-derive them.

One structural fact also falls out, and it connects two layers that looked
unrelated: `x-bf-task` is a **caller-declared task category**, and the
fleet's `settings/models.yaml` `task_routing` block is keyed by
Mahavishnu's 18 `TaskCategory` names. These are the same idea at two
layers — a caller saying what kind of work this is — and the native catalogue
should unify them.

The `session-affinity` engine remains a real property of the pinned
transport, and a native implementation still should not inherit it. But it is
not what caused the measured failure.

### 2.2 The semantic cache did not pay — and was never on the request path

The semantic cache's hit rate never topped **2%**. A fleet-wide inventory
corrected two further points of the original assumption:

- **It is a Bifrost-side plugin, not a Mahavishnu component.** The plugin is
  configured in `config/bifrost/config.template.json`
  (`plugins[0].name = "semantic_cache"`). Mahavishnu's involvement is three
  things: emitting the header contract from
  `mahavishnu/bifrost/cache_headers.py`; a Redis TTL sweep
  (`cache_eviction.py`, driven by launchd, off the request path); and live
  config-store reads (`live_config.py`) so the sweep finds the right namespace.
- **It is not Weaviate, and not on port 6380.** The template's `vector_store`
  block is `{"type": "redis", "addr": "localhost:6379"}`;
  `config/launchd/ai.bifrost.redis-stack.plist` set `REDIS_STACK_PORT=6379`
  (that plist was deleted on 2026-12-05 with the rest of the Bifrost-era
  Redis job);
  and `weaviate` appears nowhere in the repository. The 6380 address appears
  only in test fixtures, as a hypothetical address.

`BifrostLLMSettings.cache_mode` defaults to `"off"`, so the default emission
is `x-bf-cache-key: off-<random16hex>` plus `x-bf-cache-no-store: true`.
**No repo in the fleet sends `x-bf-cache-type`, `x-bf-cache-key` or
`x-bf-cache-no-store` on any live request path.** The only live `x-bf-vk`
sender in the entire fleet is `session_buddy/reflection/embeddings.py:317`,
and that request carries only the virtual key.

One implicit dependency survives. Session-buddy's embedding leg relies on the
*gateway-side* plugin configuration for `text-embedding-3-large` at 768
dimensions (`session_buddy/reflection/embeddings.py:100-103`) rather than on
the client-side header API. Removing Bifrost loses that cache with no
client-side substitute; the embedding chain falls through to
`api.openai.com` and pays full price for what was previously cached.

`mahavishnu/bifrost/cache_headers.py` (492 lines) and
`mahavishnu/bifrost/cache_eviction.py` (521 lines) exist to serve the cache
contract and are deletable with it.

### 2.3 The operational record

| Symptom | Record |
|---|---|
| Port 8471 intermittently refuses connections while launchd reports the LaunchAgent running | m#10656, m#10659 |
| launchd reporting "running" is insufficient evidence of health; readiness file and a real HTTP check are required | m#10634, m#6823 |
| Two competing launch paths for the gateway binary | m#2693 |
| The config store is authoritative; template edits do not update the running gateway | m#10655 |
| The environment variable password is not authoritative; the live credential is a bcrypt hash in the store | m#10646 |
| A config-store reset invalidated the working virtual key | m#685 |
| Subscription-backed clients bypass Bifrost entirely | m#5615 |

### 2.4 What was already leaning this way

- The ecosystem chose Bifrost over TensorZero in April 2026 (m#5541). **The
  alternative died.** TensorZero's GitHub repository was archived on
  12 June 2026 and is read-only; the company wound down voluntarily. Helicone's
  Rust gateway went into maintenance mode after Mintlify acquired Helicone on
  3 March 2026. Removing Bifrost does not re-open that field.
- A standing intent already exists to disable Bifrost in committed defaults and
  enable it only for the local setup (m#2673).

## 3. The substrate that already exists

The failover primitive a replacement would need is present in Oneiric and is
free of Bifrost dependency.

### 3.1 The two adapter families

`oneiric/adapters/llm/` contains two distinct families that must not be
conflated:

| Family | Members | Registered in the catalog? |
|---|---|---|
| `LLMBase` subclasses — full HTTP transport | `OpenAILLMAdapter` (`openai.py:37`), `AnthropicLLM` (`anthropic.py:42`) | Yes |
| Consumer-constructed classes | `FallbackChain` (`fallback.py:57`), `OpenAICompatibleProvider` (`provider.py:46`), `BifrostLLMRouter` (`bifrost.py:496`) | No |

`FallbackChain` and `OpenAICompatibleProvider` are deliberately excluded from
the resolution catalog. `LifecycleManager._instantiate_candidate` calls
`factory()` with no arguments, so `FallbackChain()` would be an empty chain
and `OpenAICompatibleProvider()` would have no configuration — the catalog
rejects both at activation (`oneiric/docs/plans/2026-10-11-move-llm-from-mcp-common-to-oneiric.md:78-96`,
measured 2026-11-14). They are consumer-constructed adapters. **A routing
service cannot be delivered as a resolvable adapter; it is built by the
consumer.**

### 3.2 What `FallbackChain` does

`oneiric/adapters/llm/fallback.py:57-261`.

- `from_settings(settings)` builds one `OpenAICompatibleProvider` per entry of
  `settings.get_enabled_providers()`.
- `execute(task)` returns `{"content", "provider", "model", "usage"}`.
- Three distinct fallback triggers: an open circuit breaker skips the provider
  outright; an exception retries up to `max_attempts_per_tier` with exponential
  backoff (`2**attempt` → 1s, 2s, 4s) then advances the chain; empty content
  raises and is retried as a failure.
- Per-attempt timeout via `asyncio.wait_for(provider.execute(task), timeout=provider.timeout_seconds)`.
- Per-provider `CircuitBreaker`: opens after 5 consecutive tier-call failures,
  resets after 60 s, half-open admits one probe. It counts once per tier-call
  after retries are exhausted, not per attempt.
- `asyncio.CancelledError` is re-raised immediately and never swallowed.
- Exhaustion raises `AllProvidersExhaustedError` with the last error message
  sanitised.

Neither `fallback.py` nor `provider.py` imports Bifrost. `provider.py` builds a
plain `openai.AsyncOpenAI` client against `config.base_url` and calls
`chat.completions.create`. Any OpenAI-compatible endpoint works: MiniMax,
llama-server, vLLM, Ollama, OpenRouter, or a gateway.

`mcp_common/llm/` was deleted on 2026-11-14 (merge `0ca1dd2`) and moved here.
All three live consumers import from Oneiric: `mahavishnu/workers/cloud_worker.py:18`,
`crackerjack/adapters/ai/unified.py:8`, `session_buddy/llm_providers.py:10`.

### 3.3 What `BifrostLLMRouter` actually is

A stateless, process-cached **URL resolver**: `resolve(provider) -> str | None`.
It performs no HTTP, is not an `LLMBase` subclass, and has no
`init`/`health`/`cleanup`, so it does not satisfy the `OneiricAdapter` Protocol
(`oneiric/adapters/protocol.py:46-117`) despite carrying `AdapterMetadata`.

Resolution order (`bifrost.py:544-564`):

1. `settings.enabled` false → `None`.
2. `self._PROVIDER_ROUTE[provider]` — a **KeyError** for any provider outside the
   two-entry map. The unmappable providers are `AZURE_OPENAI`, `GOOGLE_VERTEX`,
   `AWS_BEDROCK`, `LOCAL`, `ZAI`, `LLAMA_SERVER` (`llm_interface.py:15-23`).
3. `route not in settings.routes` → `None`.
4. Return `anthropic_base_url` for `ANTHROPIC`, else `base_url`.

Seven live call sites: `mahavishnu/workers/cloud_worker.py:111-117`;
`mahavishnu/terminal/manager.py:11`; `mahavishnu/cli/config_validator.py:12`;
`mahavishnu/engines/agno_adapter_impl.py:124-125, 309-310`;
`mahavishnu/core/health.py:42, 1338, 1363`;
`mahavishnu/workers/capabilities/_probes.py:225-226`;
`mahavishnu/bifrost/cache_headers.py:178-180`.

### 3.4 Bifrost's live role in the LLM path is three things

Stated in the source itself at `mahavishnu/workers/cloud_worker.py:1-7` and
`:233-236` ("Bifrost owns OpenAI failover for gateway-routed requests"):

1. It **is** the `base_url` when `BifrostLLMRouter` resolves one
   (`cloud_worker.py:90-117`).
2. It carries the gateway virtual key and cache headers
   (`cloud_worker.py:144-148`).
3. It owns upstream OpenAI failover for gateway-routed requests.

Everything else — provider order, per-task model selection, thinking depth,
retry and breaker semantics — is already Oneiric plus Mahavishnu.

### 3.5 What a naive replacement would silently drop

Reading `base_url` straight out of `ProviderConfig` is already the production
shape (`cloud_worker.py:161` writes the resolved gateway URL into
`providers["minimax"]["base_url"]`). But four things in `BifrostLLMRouter` are
not trivially replaceable and must be relocated deliberately:

| Property | Location | Why it matters |
|---|---|---|
| **Enable/routes gating policy** | `bifrost.py:557-561` | Decides whether the gateway is in the path at all. `ProviderConfig` has no equivalent concept. |
| **Stricter SSRF posture** | `bifrost.py:361-427` | Rejects any non-loopback host unless `BIFROST_ALLOW_REMOTE=1`, and still rejects IMDS/RFC1918 even with the opt-in. Oneiric's `validate_base_url` (`_security.py:138-201`) is a *different* rule set: it allows plain HTTP on loopback and blocks RFC1918, but does not require an explicit opt-in for non-loopback. |
| **`/v1` suffix normalisation** | `mahavishnu/core/model_routing.py:728-761` | Idempotent single-`/v1` enforcement. A doubled `/v1/v1` returns 405 on POST but 200 on GET (dashboard SPA fallback), which is how the original bug survived a probe. Lives in Mahavishnu, not Oneiric. |
| **Single-singleton config-drift guarantee** | `bifrost.py:575-590` | `get_router()` is process-cached and described as "the structural guarantee against config drift across call sites". Any replacement needs an equivalent. |

Also carried by the current shape and worth preserving deliberately: the
`ONEIRIC_BIFROST_*` env surface with `env_nested_delimiter="__"`
(`bifrost.py:232-237`); the `MAHAVISHNU_BIFROST__*` back-compat shim
(`bifrost.py:293-359`); the `model_dump` override excluding sensitive fields
so `/health.bifrost.config` never serialises a credential
(`bifrost.py:429-488`); and the opt-in operator-identity logging posture
(`bifrost.py:414-426`).

### 3.6 A second, richer settings surface exists

`LLMBaseSettings` / `LLMBase` (`llm_interface.py:107-418`) are a distinct
surface used by `OpenAILLMAdapter` and `AnthropicLLM`. That path **does**
honour `settings.max_retries` (`openai.py:114-146`), unlike the
`ProviderConfig` path. Two settings models, two retry semantics. They must not
be conflated in a redesign.

## 4. Where the configuration duplication actually lives

This is the part of the complaint that has an independent answer, whether or
not Bifrost survives.

### 4.1 The task-to-model mapping has three owners

| Concern | Owner today | Evidence |
|---|---|---|
| Prompt → task category | **Mahavishnu** | `TaskCategory` `model_routing.py:99-117`; `TASK_PATTERNS` `:121-218`; `classify_task` `:581-629` |
| Task → model table (content) | **Mahavishnu** | `DEFAULT_MINIMAX_ROUTING` `:238-255`; operator authority `settings/models.yaml:40-68` |
| Task → model lookup (mechanism) | **Oneiric** | `ProviderConfig.task_routing` `config.py:46`; `_resolve_model` `provider.py:164-172` |
| Provider chain order | **Oneiric** mechanism, **Mahavishnu** content | `LLMSettings.fallback_chain` `config.py:164, 235-260` |
| Provider base_url | **Mahavishnu** | `cloud_worker.py:159-210` |

Oneiric owns the *mechanism*. It does not own the *content*.

### 4.2 Oneiric's YAML loader is dead code in production

`LLMSettings.from_yaml` (`config.py:168-216`) exists, but **no fleet consumer
calls it**. All three consumers construct `LLMSettings` programmatically:
`mahavishnu/workers/cloud_worker.py:212-215`,
`crackerjack/adapters/ai/unified.py:84`,
`session_buddy/llm_providers.py:533`.

It is also **structurally incompatible** with the operator file today.
`ProviderConfig` is `extra="forbid"` (`config.py:85`), and
`settings/models.yaml`'s `runpod_public` block carries `endpoint_id_env` and
`base_url_template` — neither is a `ProviderConfig` field. Verified
empirically on 2026-11-27: `ProviderConfig(**runpod_public)` raises
`ValidationError` ("Extra inputs are not permitted").

**But the failure is latent, not active.** `get_enabled_providers()` iterates
`fallback_chain`, which is `["minimax"]`, so `runpod_public` is never
validated and the loader returns `['minimax']` cleanly — no exception. The
`ValidationError` fires the moment `runpod_public` enters `fallback_chain`.
(An earlier draft of this section said it "raises … which aborts the loop
after `minimax`". That was wrong: the loop never reaches that block.)

### 4.3 Four `ProviderConfig` fields are inert

Declared on the model, never read by any execution path in
`oneiric/adapters/llm/`:

| Field | Status |
|---|---|
| `models: dict[str, str]` (`config.py:41`) | Never read. The `.models.list()` calls at `provider.py:308` / `openai.py:101` are the OpenAI SDK's model-listing endpoint. |
| `fallback: dict[str, str]` (`config.py:47`) | **Never read.** The real chain order comes from `LLMSettings.fallback_chain`. |
| `max_retries: int` (`config.py:45`) | Never read by the provider. The SDK client is pinned to `max_retries=0` with the comment "retries handled by FallbackChain" (`provider.py:138, 148`). The real knob is `FallbackChain.max_attempts_per_tier`. |
| `priority: int` (`config.py:42`) | Never read. |

`timeout` (`config.py:43`) only seeds `timeout_seconds` when the latter is
still at its default 30 (`config.py:131-133`).

These are config fields that look load-bearing and are not. They are a direct
contributor to the "duplicitous and confusing" impression, and they are a
cleanup item that pays whether or not Bifrost survives.

### 4.4 Oneiric has a parallel, unused taxonomy

`oneiric/adapters/llm/types.py:8-33` defines a 20-member `TaskType` enum
including multimodal entries (`IMAGE_GENERATION`, `AUDIO_SPEECH`,
`VIDEO_GENERATION`) that Mahavishnu's `TaskCategory` does not have. It is
exported (`llm/__init__.py:143`) but has **no runtime use anywhere in the
fleet**. The runtime key is the raw lowercase `task_category.value` string
(`cloud_worker.py:395`).

`ProviderConfig.task_routing` is a plain `dict[str, str]` with **no case
normalisation** (`config.py:46`); `get_model_for_task` does a raw `.get()`
(`config.py:153-155`). It works today only because Mahavishnu normalises via
`routing_to_task_map` before handing the dict over (`model_routing.py:576-578`).
If Oneiric ever loads operator YAML directly, a `CODE_GENERATION:` key paired
with a `"code_generation"` task type silently misses and falls through to
`task.get("model")`.

### 4.5 The hardcoded base-URL surface — corrected

An initial grep produced a count of 162 occurrences of `127.0.0.1:8471` and
92 of `api.minimax.io/v1` in non-test `.py` files. **That count was wrong**:
the scan did not exclude docstrings, comments, test fixtures, plan documents
or lockfiles, and it inflated the apparent sprawl by roughly an order of
magnitude. A properly scoped re-scan gives:

| Scope | `127.0.0.1:8471` | `api.minimax.io/v1` |
|---|---|---|
| **non-test `.py`** | **12** | **5** |
| all `.py` including tests | 81 | 30 |
| all file types including docs | 202 | 39 |

**All 12 non-test `.py` occurrences of `127.0.0.1:8471` in Mahavishnu are
comments, docstrings or printed operator hints.** None is a request URL. The
sites are `pools/pi_pool.py:31,392`, `core/model_routing.py:736,739`,
`terminal/manager.py:86`, `cli/demo_cli.py:3172` (a printed `export` hint),
`bifrost/cache_headers.py:116`, `.claude/hooks/bifrost-anthropic-probe-guard.py:12,101`,
`examples/pydantic_ai_agent.py:198`, `examples/_bifrost_setup.py:10`, and
`scripts/bifrost_perf_compare.py:23`.

Of the 5 non-test `.py` occurrences of `api.minimax.io/v1`, exactly one is a
live constant: `MINIMAX_OPENAI_BASE_URL` at
`mahavishnu/workers/cloud_worker.py:42`, which is the *fallback* used when the
router is not routed (`cloud_worker.py:117`) and is overridable by
`MINIMAX_BASE_URL` (`:60-64`).

The reason no live call site hardcodes a provider URL is that
`scripts/audit_bifrost_callers.py` already exists as a cross-repo guard: it
fails if any LLM-client construction carries a non-allowlisted `base_url=`
literal. Its `LLM_CLIENT_KEYWORDS` cover exactly the Agno and Oneiric surfaces.

**So the base-URL sprawl is not the real problem.** The real duplication is
recorded in §4.6.

### 4.6 The duplication that is real

**Three copies of the provider table.** Each repo builds its own provider
dictionary rather than reading one shared catalogue:

| Repo | Site |
|---|---|
| mahavishnu | `workers/cloud_worker.py:159-210` |
| session-buddy | `llm_providers.py:531-568` |
| crackerjack | `adapters/ai/unified.py:24-86` |

**Four overlapping fallback and retry layers.**

| Layer | Site | Note |
|---|---|---|
| Oneiric `FallbackChain` | `oneiric/adapters/llm/fallback.py:118-195` | 3 attempts, `2**attempt` backoff, per-provider breaker (5 fails / 60 s), `max_retries=0` on the SDK so the chain owns retries |
| Session-buddy embedding router | `session_buddy/reflection/embeddings.py:379-384, 408-442` | A genuine second 4-leg router: bifrost → openai_direct → llama_embed → llama_server |
| Session-buddy entity-extraction cascade | `session_buddy/memory/entity_extractor.py:369-402` | **Functionally inert** — the `provider` argument is ignored by `LLMManager.generate` (`llm_providers.py:612`, "ignored — FallbackChain controls order"), so it retries the same chain N×3×2 times |
| Crackerjack retry | `crackerjack/adapters/ai/base.py:117-162` | Its own `max_retries` loop with backoff, **stacked on top of** `FallbackChain.execute`'s own 3× retry |

**`settings/models.yaml` is read for exactly two keys.** `task_routing` and
`reasoning_effort` (`core/model_routing.py:426-478, 490-522`). Notably:

- `fallback_chain` has **no code reader**. The real provider chain is
  hardcoded in Python at `workers/cloud_worker.py:178, 198, 210`.
- `enabled`, `base_url`, `priority`, `timeout`, `max_retries`, `api_key_env`,
  `default_provider` and `base_url_template` are **not read by any loader**.
  The file documents this itself: *"What `enabled: false` does on its own:
  NOTHING yet"* (`settings/models.yaml:118-124`).
- `mahavishnu/core/unified_config.py:23` only syntax-validates the file.

**Live hardcoded model ids that would break on a model swap.**

| Model id | Site | Note |
|---|---|---|
| `MiniMax-M2.7` | `session_buddy/llm_providers.py:547-550`; `crackerjack/adapters/ai/unified.py:29-31, 50` | **Listed as retired** in `settings/models.yaml` comments — MiniMax closed M2.7 to new users on 2026-10-19 and retires it on 2026-11-18. Worth verifying whether these two call sites are live against a retired model |
| `qwen3.5` | `session_buddy/llm_providers.py:559-562`; `crackerjack/adapters/ai/unified.py:40-42` | Local llama-server tier |
| `minimax/MiniMax-M3` | `session_buddy/worker.py:171` | A **Bifrost-shaped route spec** — it resolves only through Bifrost, and this path has **no provider fallback at all** |
| `text-embedding-3-large` | `session_buddy/reflection/embeddings.py:108, 114` | Bifrost leg and direct leg |
| `claude-sonnet-4-20250514` | `crackerjack/config/settings.py:313` | Direct Anthropic SDK call, no Bifrost |

**Dead configuration that still reads as live.**
`session_buddy/settings.py:136-151` defines `minimax_base_url`,
`minimax_default_model`, `zai_base_url`, `zai_default_model` and the
`glm-4.7` model id; `settings/session-buddy.yaml:16-22` mirrors them. **Zero
consumers.** `session_buddy/llm/providers/openai_provider.py`,
`anthropic_provider.py` and `gemini_provider.py` define complete direct-provider
clients that are never instantiated, and `memory/entity_extractor.py`'s
`LLMEntityExtractor` — the only place in the fleet that does client-side
Bifrost model rewriting — is likewise never instantiated.

## 5. The decision adapter: planned, not built

`oneiric/adapters/decision/` **does not exist**. `bootstrap.py` registers no
`decision` entry. No `DecisionBase`, `JevAdapter`, `Decision3Adapter`,
`BgeTeiRerankAdapter`, `PointwiseRequest`, `RankRequest`, or `Question` type
exists in Oneiric source. There is no `mahavishnu/decision/` package, no
`mahavishnu decision` CLI sub-command, and no `decision_*` MCP tool.

The plan's own checkboxes read **73 unchecked, 0 checked**
(`docs/plans/.archive/2026-10-14-decision-adapter-category.md`).

Two amendments constrain what can be built:

1. **The 2026-11-07 amendment** rescoped Task 1 from three adapters with
   direct `typesafe-sdk` transport to **one** adapter with **Bifrost
   transport**, and dropped Task 3's three `task_router` selectors because
   "Bifrost now classifies requests itself, inside the gateway, where the tier
   is available to CEL" (`docs/plans/.archive/2026-10-14-decision-adapter-category.md:14-71`).
   **Removing Bifrost invalidates this amendment.** A Bifrost-free decision
   adapter needs a direct transport — the thing the amendment argued against.
2. **The Phase-1 pilot** was redirected to a shadow-mode disagreement test
   against the approval gate (`request_approval`), not a routing selector:
   "A decision about whether to ask a human is not a routing decision, and the
   gateway cannot serve it" (`:56-61`).

The durable part the amendment preserves is the typed contract:
`PointwiseRequest`/`PointwiseResponse`, `RankRequest`/`RankResponse`, the
`Question` discriminated union (noul/choice/score), calibrated probability,
and the capability taxonomy.

## 6. Headroom — evaluated, and orthogonal

`headroomlabs-ai/headroom` — Apache 2.0, 24.9k stars, authored by a Netflix
engineer. It is a **content-compression layer**, not a router: it shrinks tool
outputs, JSON, code and RAG chunks before they reach the model, and offers
itself as a library, a proxy, an MCP server, or an agent wrapper.

**It does not compete with a routing service.** LiteLLM, Portkey and Kong all
integrate Headroom *alongside* a gateway rather than in place of one. LiteLLM
runs it as a sidecar invoked during `pre_call`; Portkey exposes it as a
bring-your-own-proxy guardrail.

Two properties bear on this evaluation:

- **Size floor.** Portkey's integration docs state that content below roughly
  300 tokens, JSON arrays under 5 items, and tool outputs under 500 tokens pass
  through unchanged. Short conversational turns see close to nothing. The
  claimed savings are 60-95% on JSON and ~20% on coding-agent contexts.
- **Cache-aware by design.** `CacheAligner` flags volatile content that would
  bust a provider's KV-cache prefix, and live-zone compression only touches
  new bytes so the frozen prefix stays byte-identical.

Because the semantic cache is not being carried forward, Headroom is the only
remaining candidate for the token-reduction goal. It is not in scope for the
routing work itself, and it is a separate decision.

## 7. Routing patterns worth borrowing

LiteLLM's router is the most mature reference implementation available, and
its central idea is the one the native design should adopt.

> A **model group** is every deployment that shares a `model_name`. Callers ask
> for a group, never for a deployment. Load balancing, retries and cooldowns
> happen *inside* one group, and fallbacks move a request *between* groups.

The router has three tools for failure, each at a different scope:

| Tool | Scope |
|---|---|
| Retry | Same model group again; the new pick can land on a different deployment |
| Fallback | A different model group |
| Cooldown | Takes one deployment out of every pick, for every request, for a few seconds |

Patterns worth adopting:

1. **Distinct fallback axes.** `fallbacks` (provider failure),
   `context_window_fallbacks` (prompt exceeds the window),
   `content_policy_fallbacks` (provider rejects the content). Oneiric currently
   has a single ordered chain and no window-awareness.
2. **Deployment cooldown** — `allowed_fails` (default 3) plus `cooldown_time`
   (default 5 s) removes a failing deployment from rotation. Oneiric's
   `CircuitBreaker` is per-provider and per-chain, which is coarser.
3. **Error-type-specific retry policy** — `RetryPolicy` with per-exception
   counts (`ContentPolicyViolationErrorRetries=3`, `AuthenticationErrorRetries=0`,
   `TimeoutErrorRetries=2`, …), plus a per-model-group override.
   `AllowedFailsPolicy` does the same for cooldown thresholds.
4. **Routing groups.** Each `model_name` may belong to at most one group; groups
   carry independent strategy and arguments; models in no group use an implicit
   `"default"` group. This is the mechanism for "the flash model uses
   weighted-pick, the flagship uses latency-based".
5. **`enable_pre_call_checks`** filters candidate deployments by declared
   context window and region *before* dispatch, instead of failing over after
   the provider rejects the request.
6. **Deployment ordering** via an explicit `order` parameter.
7. **Latency-based routing** with a TTL window over per-deployment latency and
   time-to-first-token samples.
8. **Session affinity** with an explicit TTL — and, importantly, the knowledge
   that LiteLLM's affinity is a *separate* mechanism from the routing rules,
   which is exactly the split that produced Bifrost's session-affinity bug.
   A native design should decide which one wins, and say so.

LiteLLM also added a Jev-style complexity router (`complexity_router_config`,
with `enable_context_window_escalation` from v1.101.0). So "smart model
selection by classification" is a **newer beta feature in both ecosystems**,
not a solved primitive. There is no mature, well-proven reference for the
decision-driven half of the problem.

## 8. Settings packaging and XDG layering

### 8.1 The packaging gap is real

`settings/` lives at each repo's project root. Neither Oneiric nor Mahavishnu
ships it:

- Oneiric's wheel config is `packages = ["oneiric"]` with
  `artifacts = ["oneiric/schemas/*.md"]` (`oneiric/pyproject.toml:154-160`).
  `settings/` is outside the package directory and is not an artifact.
- Verified empirically: the installed Oneiric in `.venv` has **no**
  `settings/` directory.
- Mahavishnu's wheel config is `packages = ["mahavishnu"]` with no settings
  artifact.

`oneiric/core/build_settings.py:62` computes
`package_root = Path(__file__).resolve().parent.parent.parent`. Under an
editable install that resolves to the repo checkout, so the gap is masked; under
a pip install it resolves to `site-packages/`, where `settings/oneiric.yaml`
does not exist. The module docstring already refers to "the package's
installed `settings/` tree" (`build_settings.py:19`), which is currently
aspirational.

### 8.2 The layer order

`oneiric/core/config.py:535-538`:

1. explicit `path=` argument
2. `{PROJECT_NAME}_CONFIG` environment variable
3. bare env vars (`{PREFIX}_{FIELD}`)
4. `~/.config/{project_name}/local.yaml` — XDG user-local
5. `~/.config/{project_name}/config.yaml` — XDG user
6. `<project_root>/settings/local.yaml` — project-local, gitignored
7. `<project_root>/settings/{project_name}.yaml` — project, committed
8. code defaults

### 8.3 Assessment of the three proposed changes

**Move the settings directory into the package root — agreed.** `oneiric/settings/`
shipped via `artifacts` uses the mechanism that already works for
`oneiric/schemas/*.md`. The same applies to the other core repos, which have
`settings/` directories: mahavishnu, session-buddy, akosha, crackerjack,
mcp-common.

**Ship defaults only; keep local overrides in XDG — agreed.** This is already
the XDG contract. The question is what remains in the shipped tree.

**Drop `settings/local.yaml` — agreed, and it becomes strictly redundant.**
Once the package ships the defaults, `settings/local.yaml` would be a *second*
override inside what is now read-only package data, at lower precedence than
the XDG `local.yaml` that already occupies that role. The one capability lost
is per-checkout overrides — a worktree could carry its own `settings/local.yaml`
today. XDG is per-user only. If per-checkout override is wanted back, it
belongs in the env-var layer, which is already present and already highest
priority among the ambient layers.

**Seed the XDG location from the package defaults on install — push back
gently.** Seeding is friendly, but it creates a stale copy: new default keys
never reach the seeded file, and a merge strategy is then required. The
load-time merge already handles XDG-over-defaults correctly with no copy at
all. If discoverability is the goal, a **first-run lazy seed** — write the file
only if it does not exist, at first settings load — is better than a packaging
post-install hook, which is the wrong place for a side effect that writes to
the user's machine. This is an open decision.

### 8.4 The `models.yaml` question

`settings/models.yaml` exists in **mahavishnu only**. No other repo in the
fleet has one. Oneiric's `settings/` contains `oneiric.yaml` (adapter
selection pins) and `lavinmq.yaml`. Neither is an LLM provider catalogue.

For the settings move to serve as the LLM configuration authority, the
provider catalogue needs a single home. `models.yaml` in the Oneiric package
is the natural candidate: Oneiric is the substrate every consumer already
depends on, and it already owns the `ProviderConfig` schema and the
`LLMSettings` loader.

Moving it there requires resolving §4.2 first — `LLMSettings.from_yaml` cannot
currently consume the operator file.

## 9. Deployment shape: what happens when Mahavishnu is not installed

This is the question that determines the architecture, and it has a clean
answer because of the dependency graph.

**Session-Buddy does not depend on Mahavishnu. It depends on Oneiric.**
`session_buddy/llm_providers.py` imports `FallbackChain` and `LLMSettings`
from `oneiric.adapters.llm` (line 10) and `get_router` from
`oneiric.adapters.llm.bifrost` (line 11). `LLMManager._build_chain()`
(line 518) builds the chain.

So session-buddy's standalone LLM provider logic **already is** Oneiric's
`FallbackChain` plus Oneiric's `BifrostLLMRouter`. It does not depend on
Mahavishnu for LLM routing, and it will not after the change — as long as the
replacement lands in Oneiric.

That yields the layering:

| Layer | Owner | Responsibility |
|---|---|---|
| Configuration authority | Oneiric | Provider catalogue, model routing tables, fallback order — one source of truth, read from the package-shipped defaults with XDG overrides |
| Routing library | Oneiric | Model selection, provider failover, cooldowns, window-awareness — callable in-process |
| Gateway entrypoint | Oneiric | A standalone process speaking OpenAI- and Anthropic-compatible endpoints, because external harnesses need a `base_url` to point at |
| Fleet operation | Mahavishnu | Runs and supervises the shared gateway instance, health, observability, policy, CLI and MCP surfaces |
| Consumers | All | Either call the shared gateway, run their own local instance of the same gateway binary, or call the routing library in-process |

The gateway must be its **own small process**, not embedded in Mahavishnu. Two
reasons: external harnesses need a `base_url` rather than an in-process
library, and the gateway must not share a failure domain with the orchestrator's
pool machinery, MCP server registration, and workflow engine.

## 10. The fleet-wide call-site inventory

Two read-only inventories completed on 2026-11-27, covering Mahavishnu and
Oneiric, and session-buddy, akosha and crackerjack.

### 10.1 Bifrost is off by default

`BifrostLLMSettings` defaults are `enabled: bool = False` and
`routes: set[RouteKind] = set()` (`oneiric/adapters/llm/bifrost.py:239, 258`).
Mahavishnu never calls Bifrost directly — every endpoint resolves through
`get_router().resolve()`, which returns `None` when the router is disabled or
the route is unconfigured. **Bifrost is opt-in, and the target of every call
site is conditional.** This is why the removability question is narrower than
the surface area suggests.

### 10.2 Load-bearing Bifrost features: exactly four

| # | Feature | Where it is actually used |
|---|---|---|
| 1 | `x-bf-vk` virtual key | **One live sender in the whole fleet**: `session_buddy/reflection/embeddings.py:317` |
| 2 | Provider-prefixed model-id translation | `minimax/MiniMax-M3` at `session_buddy/worker.py:171` resolves **only** through Bifrost — and that path has **no provider fallback at all** |
| 3 | Gateway-side semantic-cache configuration | Implicit, for `text-embedding-3-large` at 768 dimensions, in the session-buddy embedding leg only |
| 4 | `/anthropic` passthrough and `claude-*` → `MiniMax-*` aliasing | `mahavishnu/engines/agno_adapter_impl.py:98-142, 602-651`; `mahavishnu/terminal/manager.py:68-73`; `mahavishnu/core/config.py:174` (`GATEWAY_ANTHROPIC_MODEL_ID = "minimax-anthropic/MiniMax-M3"`) |

**Nothing in the fleet depends on the dashboard, the request log, budget
governance, or the complexity router.** No repo sends the cache headers on any
live path.

### 10.3 Live call sites per repo

| Repo | Live LLM inference call sites | Bifrost-dependent |
|---|---|---|
| mahavishnu | `workers/cloud_worker.py:406`; `engines/agno_adapter_impl.py:1837`; `engines/agno_teams/manager.py:284`; `engines/goal_team_factory.py:670`; `engines/agno_fallback_model.py:103, 135` | Bifrost-or-direct via the router |
| session-buddy | `worker.py:181-188` (Bifrost only, no fallback); `llm_providers.py:631` (Bifrost or direct); `reflection/embeddings.py:312-326` (Bifrost embeddings) | 3 |
| crackerjack | `adapters/ai/unified.py:107` (Bifrost or direct); `services/doc_update_service.py:274` (**direct Anthropic**, no Bifrost) | 1 |
| akosha | **none of its own** — delegates entirely to Oneiric's `EmbeddingService`, whose chain has no Bifrost leg | 0 |

Harness env injection, which is the request path for the CLI harnesses:
`terminal/manager.py:59-94` sets `ANTHROPIC_BASE_URL` from
`router._settings.anthropic_base_url` for `terminal-claude`, and
`OPENAI_BASE_URL` for `terminal-qwen`/`terminal-codex`. `pools/pi_pool.py:280-313`
forwards `OPENAI_BASE_URL`, `ANTHROPIC_BASE_URL`, `OPENAI_API_KEY`,
`ANTHROPIC_API_KEY` and `BODAI_BIFROST_VK` — the last renamed because the
pool's denylist strips `BIFROST_*` (`pi_pool.py:88, 149`).

### 10.4 What a native router must rebuild

1. **Virtual-key auth semantics.**
2. **The `cache_mode` header policy** — moot, since the cache is dropped.
3. **Anthropic-protocol-on-MiniMax and `claude-*` → `MiniMax-*` model-id
   aliasing.** This is the substantive work. Mahavishnu has **no** code today
   that performs provider-format translation or model-id aliasing.
4. **The `/anthropic` passthrough path** for the Claude Code CLI.
5. **The OpenAI failover tier** the gateway currently provides via CEL rules.

Items 3 and 4 are what make Claude Code work against MiniMax at all. They are
not incidental.

### 10.5 The other nine `mahavishnu/bifrost/*` modules are control plane

`toggles.py`, `lifecycle.py`, `gateway.py`, `verify.py`, `complexity_report.py`,
`cache_eviction.py`, `live_config.py`, `policy.py` and `paths.py` exist to
launch the gateway, toggle harness settings, verify it, report on it, sweep its
cache, and read its config store. **They are deletable wholesale with no
request-path capability lost.**

One cleanup note: `mahavishnu/llm_gateway/` is an empty leftover directory
containing only `__pycache__`; the package was deleted in commit `03146be0`.

## 11. Pydantic AI and Pax evaluated as prior art

Pydantic AI and the Pax TUI (released 2026-11-25) are the most credible
external prior art for this work, and a concurrent session is evaluating the
fleet-wide Pydantic AI adoption question in parallel. The evaluation below is
scoped to what bears on the routing service.

### 11.1 What Pydantic AI already has

**Model routing.** `FallbackModel('anthropic:medium', 'openai:medium')` is an
ordered-fallback primitive equivalent to Oneiric's `FallbackChain`.
`model_settings` supports `first_event_timeout`, which bounds the wait for the
first streamed output event and then falls back to the next provider — a
sharper primitive than Oneiric's uniform per-attempt timeout.

**The decision-adapter pattern, already built.** `SelectModel` is a first-class
capability. A selector receives `ModelSelectionContext` — the messages the
selected model will be sent — and returns a Model or a model-id string. It is
evaluated before each step, so a conversation can be re-routed as it evolves.
**The official documentation example uses `'typesafe:jev-latest'` as the router
agent**, with `output_type=Tier` classifying into fast versus capable, then
selecting `openai:small` or `openai:medium`.

That is precisely the `decision` adapter category this fleet planned and has
not built: `oneiric/adapters/decision/` does not exist, `bootstrap.py`
registers no `decision` entry, and the plan's checkboxes read 73 unchecked and
0 checked. **Pydantic AI has the design, the implementation, the documentation
and Jev as a first-class provider.**

**Event streaming.** `agent.run_stream_events()` is the canonical agent event
stream. `AGUIAdapter` provides `build_run_input()`, `run_stream()`,
`run_stream_native()`, `transform_stream()`, `encode_stream()` and
`streaming_response()`. AG-UI and the Vercel AI Data Stream Protocol are both
supported natively. The import path is **`pydantic_ai.ui.ag_ui`** — not
`pydantic_ai.ag_ui`, which does not exist — and it needs the `ag-ui` extra
(`pydantic-ai-slim[ag-ui]`), which is not installed today.

**The gateway.** The Logfire AI Gateway assigns each provider a priority, a
weight and an active flag: different priorities express failover, equal
priorities with different weights express load balancing, and a weight of 0
makes a provider fallback-only within its group. It documents a Claude Code
recipe (`ANTHROPIC_BASE_URL` plus `ANTHROPIC_AUTH_TOKEN`) and a Codex
`openai-responses` route. Unlike gateways that wrap providers in a universal
schema, it passes requests through in their **native format**.

**Pax.** A coding agent TUI where `Coder()` is a *capability* rather than a
harness, so the same `Agent` object runs in the terminal and in a service.
`--agent` brings your own agent. Everything is a plugin, including the coding
agent itself. The default model `openai-codex:gpt-6-astra` runs on a **ChatGPT
subscription** — subscription-backed providers are first-class, not API-key-only.
A `[typesafe]` extra enables Jev. On Harness-Bench SWE81 it had the highest
average score of the four harnesses that ran all eight models, at under half
the cost of Codex on GPT-6.2 Sol and about the same as Claude Code on Claude
Opus 5.5.

### 11.2 What Pydantic AI does not have, for this fleet

**A self-hostable gateway.** `gateway.pydantic.dev` was deprecated when the
gateway was consolidated into Logfire on 2026-03-23, and **self-hosting is an
Enterprise-plan feature**. The SDK is MIT and OpenTelemetry-based; the gateway
product is commercial. This fleet is localhost and internal-first, so the
*framework* is a fit and the *hosted gateway* is not. Pydantic AI's model
routing is also in-process, so it does not by itself give external harnesses a
`base_url` to point at.

**Fleet orchestration events.** The AG-UI event stream is an *agent-run-event*
surface. It does not address Mahavishnu's WebSocket channel (8690) or Oneiric's
EventBridge. These are different concerns and should not be conflated.

**Model-id aliasing across providers.** Because the Logfire gateway passes
requests through in native format, it is unclear whether it would alias
`claude-*` ids onto MiniMax ids — the thing Bifrost does and the one
substantive piece of provider-format translation this fleet needs (§10.4).

### 11.3 The division this points to

Pydantic AI can replace a hand-built decision-model classifier-and-router
**outright**. `SelectModel` with `typesafe:jev-latest` is that pattern,
already documented and maintained upstream. Building a Oneiric `decision/`
category with a hand-rolled `typesafe-sdk` transport would be re-implementing
a shipped, supported upstream feature.

What Pydantic AI does not replace is the **gateway process** — the small
standalone binary that external harnesses point at. That has to be ours,
self-hosted, and it is where the four rebuild items in §10.4 land.

The natural split:

| Concern | Owner |
|---|---|
| Model selection and classification | **Pydantic AI** — `SelectModel` with `typesafe:jev-latest`, or a direct `typesafe-sdk` call if the gateway needs a decision outside an agent loop |
| Provider failover, cooldowns, window-awareness | **Pydantic AI** — `ModelFallback` for the chain, Oneiric for the catalogue it reads (§11.4) |
| Gateway process, virtual keys, aliasing, `/anthropic` passthrough | **Oneiric**, operated by Mahavishnu (§9) |

Two consequences for the decision-adapter plan. First, the 2026-11-07
amendment moved Jev onto **Bifrost transport** precisely because Bifrost was
assumed to stay; with Bifrost going, the plan's *original* design — a direct
`typesafe-sdk` transport — is the one that fits again. Second, Mahavishnu
already ships a 1,095-line `mahavishnu/adapters/ai/pydantic_ai_adapter.py`
with its own `FallbackStrategy` enum and a `ModelConfig` that maps to model
strings like `openai:MiniMax-M3`. That adapter overlaps materially with
anything a routing library would do, and the duplication should be collapsed
deliberately rather than accumulated.

### 11.4 The verified API facts

Everything in this section was read from the installed package in
Mahavishnu's environment, not from documentation. It is here because it is
what made Option D cheap, and because it contains the one constraint that
shapes the whole design.

**Installed state.** `pydantic-ai-slim` **2.68.0** is present in
Mahavishnu's virtual environment. The umbrella `pydantic-ai` package,
`pydantic-ai-harness` and `pydantic-ai-pax` are **not installed**. The
`typesafe` extra exists (`Provides-Extra` lists `typesafe` alongside `ag-ui`,
`retries`, `mcp`, `spec`, `evals` and the provider extras) but the Jev
provider is not present without it: importing `pydantic_ai.providers.typesafe`
raises `ImportError` in the current environment.

**`SelectModel` is core, not Harness-only.** It lives in
`pydantic_ai.capabilities.select_model`, which exports `SelectModel`,
`ModelSelector` and `ModelSelectionContext`. The capability's own docstring:

> Select a model before each logical model request step. The selector receives
> a `ModelSelectionContext` containing the run dependencies, message history,
> accumulated usage, output retry state, and lower-precedence model. It may be
> synchronous or asynchronous and return either a model instance or model ID.

The relevant type aliases:

```python
ModelSelection: TypeAlias = 'Model | KnownModelName | str'
ModelSelector: TypeAlias = (
    'Callable[[ModelSelectionContext[AgentDepsT]],'
    ' ModelSelection | Awaitable[ModelSelection]]'
)
```

**`ModelFallback` composes with it** rather than replacing it:

> The chain is the model selected for the step followed by this capability's
> models, so it composes with an agent-level model and with `SelectModel`
> rather than replacing them.

Its fields include `_chain`, `_attempted_models` and `_attempted_ids`; a model
already attempted in a step is skipped, so naming the primary in the fallback
list is harmless. This is the composition Option D needs: `SelectModel` picks
the model, `ModelFallback` carries the provider chain behind it.

**`pydantic_ai.capabilities` exports 70 capability names across 46 modules.**
The ones that bear
directly on fleet subsystems: `ModelFallback`, `SelectModel`, `ModelIdResolver`,
`ToolSearch`, `Caching`, `HistoryProcessor`, `ProcessHistory`, `Hooks`,
`WrapModelRequestHandler`, `WrapRunHandler`, `WrapToolExecuteHandler`,
`WrapToolValidateHandler`, `WrapOutputValidateHandler`, `WrapNodeRunHandler`,
`MCP`, `LocalWorkspace`, `Instrumentation`, `WebSearch`, `WebFetch`,
`FileUnderstanding`, `XSearch`, `Thinking`, `OutputContext`, `ValidatedToolArgs`,
`UseThreadExecutor`, `BatchModelRequests`, `HandleDeferredToolCalls`.

Two of these are worth stating precisely because they are easy to
mis-remember:

- **`ToolSearch`** is the answer to the 178-tool surface. Tools marked
  `defer_loading=True` are hidden from the model until discovered; when the
  provider supports native tool search (Anthropic BM25/regex, OpenAI
  Responses) discovery is handled by the provider, otherwise a local
  `search_tools` function does it. On providers with a native client-executed
  surface the discovery message is delivered **append-only, so the prompt
  cache is preserved** across discovery turns.
- **`Caching`** is *provider-native prompt caching* — the unified `cache`
  setting in `ModelSettings`, portable across providers, with
  `anthropic_cache` and `bedrock_cache_instructions` taking precedence when
  both are set. It is **not** a semantic cache and is not in conflict with
  dropping the Bifrost semantic cache. It is the right primitive for the
  compaction plan's "preserve the cached request prefix" goal.

**The constraint: Pydantic AI has no server mode.** It is a library. The
pydantic-ai-harness issue tracker records it as `Pydantic AI | No | Library only, no server mode`, alongside an open feature request for an
OpenAI-compatible `/v1/chat/completions` server mode with SSE streaming,
conversation persistence and tool-call translation.

Every HTTP surface is therefore ours to build. This is the fact that
reshapes the design: Bifrost currently hands the fleet two wire formats —
`/v1` (OpenAI) and `/anthropic` (Claude Code) — and Pydantic AI cannot
supply either as a server. The design keeps the proxy dumb (rewrite the
model id, forward the bytes) and puts Pydantic AI where it adds capability,
the decision. See
`docs/specs/2026-11-27-native-llm-routing-service-design.md`.

A related primitive, useful for the router: the model request hooks let a
capability swap `request_context.model` for a given request, or skip the
model call entirely by raising `SkipModelRequest`. That is the per-request
model-swap seam, for the case where the router decides outside an agent loop.

## 12. Options

Four shapes, in increasing order of what the fleet must operate.

### Option A — Oneiric routing library, no gateway

Oneiric owns the config authority and the routing library. Consumers call it
in-process. Bifrost is retired.

- **For:** smallest operational surface. No new process to run, supervise, or
  keep healthy. No gateway in the critical path of a coding session.
- **Against:** external harnesses (Claude Code, Codex, …) cannot point at an
  in-process library. Their model selection stays hardcoded per harness, which
  is the duplication the exercise is meant to remove. Provider failover on
  credit exhaustion does not apply to them.

### Option B — Oneiric routing library + Oneiric-owned gateway process

Oneiric owns the config authority, the routing library, and a standalone
gateway binary (`oneiric gateway`) speaking OpenAI- and Anthropic-compatible
endpoints. Mahavishnu operates the shared fleet instance and adds the control
plane. Session-Buddy standalone runs its own instance of the same binary, or
calls the library in-process.

- **For:** one implementation, one configuration authority, and every harness
  gets the same model selection. Harness-agnostic by construction. Provider
  failover and modality routing become available to every caller, including
  Claude Code.
- **Against:** the gateway is a new single point of failure on the critical
  path of every coding session, and the operational record of the gateway it
  replaces is the reason for the exercise.

### Option C — Option B, with Mahavishnu as the sole gateway host

As Option B, but the shared instance is Mahavishnu-managed and no consumer may
run its own instance.

- **For:** one process, one operator surface.
- **Against:** a consumer that does not run Mahavishnu has no gateway at all,
  which is the session-buddy-standalone case in §9. This option answers the
  question by removing the capability, not by relocating it.

### Option D — Option B, with Pydantic AI supplying the model-selection layer

As Option B, but the gateway's classifier-and-router is Pydantic AI's
`SelectModel` capability with `typesafe:jev-latest`, rather than a
hand-built Oneiric `decision/` category. The gateway process, the provider
failover layer and the configuration authority stay ours.

- **For:** the decision-adapter category — 73 unchecked steps, no
  implementation — is replaced by a shipped, documented upstream capability
  with Jev as a first-class provider. One fewer subsystem to own. Mahavishnu's
  existing `pydantic_ai_adapter.py` overlaps with the routing layer anyway
  (§11.3), so this collapses duplication rather than adding to it.
- **Against:** a Pydantic AI version dependency becomes load-bearing for
  routing behaviour, and the gateway's use of `SelectModel` — an *agent-step*
  primitive — is a shape the gateway does not naturally have. A direct
  `typesafe-sdk` call to Jev may be the simpler fit for a proxy, which means
  Option D may in practice reduce to Option B with a different classifier
  client.

**The shape the evidence supports is Option B**, with the gateway as a small
standalone process that shares Oneiric's configuration authority and routing
library, and Mahavishnu as one operator of it rather than its only host.

**Resolved 2026-11-27: Option D.** The classifier-and-router layer is
Pydantic AI's `SelectModel` with `typesafe:jev-latest` — see §11.4 for the
verified API facts, which include the one that made the choice cheap
(`SelectModel` is in core `pydantic_ai.capabilities`, and the fleet already
has the package installed). The deployment shape is Option B; Option C was
rejected because a consumer that does not run Mahavishnu would then have no
gateway at all. The design is
`docs/specs/2026-11-27-native-llm-routing-service-design.md`.

## 13. Related documents

- `docs/decisions/2026-11-27-native-llm-routing-service.md` — the decisions
  taken on 2026-11-27 that this evaluation records the evidence for.
- `docs/decisions/2026-10-14-decision-adapter-category.md` — the `decision`
  adapter category contract.
- `docs/plans/.archive/2026-10-14-decision-adapter-category.md` — the implementation
  plan, whose 2026-11-07 amendment assumes Bifrost remains.
- `docs/decisions/2026-11-07-bifrost-complexity-router.md` — the measured
  complexity-router behaviour.
- `docs/plans/2026-11-07-mcp-profile-groups-and-shared-llm-egress.md` — the
  current authority for cross-repo LLM provider defaults and Bifrost routing;
  REQ-MCP-008 there assumes the semantic cache is carried forward.
- Bodai memory `m#11537` — the Pydantic AI and Pax evaluation as a research
  record, shareable with the concurrent fleet-wide Pydantic AI session.

### Coordination

A concurrent session is evaluating Pydantic AI adoption across the fleet
(embeddings, harness and IPython code mode, memory, ACP, the Pax CLI, engines
against Mahavishnu's `OrchestratorAdapter`). The two evaluations overlap on
the routing surface. Questions put to that session:

1. Which Bodai surfaces can Pydantic AI genuinely **replace** rather than
   wrap? Mahavishnu already ships a 1,095-line
   `mahavishnu/adapters/ai/pydantic_ai_adapter.py` with its own
   `FallbackStrategy` enum.
2. For event-stream processing: agent run events (AG-UI fits) or fleet
   orchestration events (the WebSocket channel and Oneiric's EventBridge do
   not)?
3. Does Pax change the harness-agnostic stance, or is it orthogonal? Pax is
   model- and agent-agnostic via `--agent` and supports subscription login
   natively, but does not replace Claude Code or Codex as harnesses — only as
   an interface.

The answers bear on §11.3 and on the choice between Option B and Option D.

**Answers received 2026-11-27** (recorded in [m#11539], the peer session's
assessment):

- Mahavishnu **already ships a full Pydantic-AI adapter**
  (`mahavishnu/adapters/ai/pydantic_ai_adapter.py`), registered as an engine
  and dispatchable in the DAG runner. The `pydantic_ai_enabled` flag (default
  `False`) gates **only the demo CLI**, not the adapter or the emitter. Test
  coverage is 30.68%.
- **Embeddings are the worst fragmentation in the fleet**: five independent
  provider implementations and five incompatible dimension regimes (384 / 768
  / 1024 / 256 / probed at runtime). Crackerjack's implementation is a SHA-256
  hash fallback with ONNX explicitly unimplemented. The embeddings config file
  is dead — no code reads its values — and the `EMBEDDING` task category is
  routed to LLMs, which is a category error.
- **Six hand-rolled circuit breakers, two retry policies and two dead-letter
  queue stacks** are the second hotspot.
- **Three unrelated notions of "quality"**: Mahavishnu's eval engine,
  Crackerjack's quality services, and a `100 - 10 × errors` score. The
  `92/100` figure in `CLAUDE.md` has no computing code path.
- Harness is a 50-plus capability package (code mode, compaction, memory,
  sub-agents, agent skills, durable execution, workspace and sandbox API,
  guardrails, tool search). Pax is its terminal coding agent and replaces the
  `clai` chat CLI; code mode is on by default. Monty, the sandbox Code Mode
  executes in, is the same hosted sandbox the Logfire MCP `run_sandboxed_code`
  tool uses — that is the bridge between the two directions.
- **Not absorbable:** Oneiric's layered config and structlog, and mcp-common's
  health feed and auth. Pydantic AI would sit *above* Oneiric, not replace it.

The answer to question 3, on the harness-agnostic stance, follows from Pax's
`--agent` contract: an agent is a Python object in your codebase, so the same
object runs in a terminal for development and in a service for production.
That adds a second axis of agnosticism — agent- and model-agnostic — without
reversing harness-agnosticism. The two are compatible, not competing.

The answer to question 2, on event-stream processing, is that the two are
different problems and the word "events" was blurring them. Pydantic AI's
AG-UI stream is an *agent-run-event* surface. Mahavishnu's WebSocket channel
(8690) and Oneiric's EventBridge are *fleet-orchestration* surfaces. The
former is a candidate for replacement; the latter are not Pydantic AI's
business.
