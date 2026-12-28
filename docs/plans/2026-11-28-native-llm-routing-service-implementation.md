---
status: complete
role: implementation
kind: plan
date: 2026-11-28
last_reviewed: 2026-12-28
superseded_by:
blocks_on: []
authorization: authorized
topic: llm-routing
title: "Native LLM routing service — implementation plan"
related:
  - docs/specs/2026-11-27-native-llm-routing-service-design.md
  - docs/analysis/2026-11-27-native-llm-routing-evaluation.md
  - docs/decisions/2026-11-27-native-llm-routing-service.md
  - docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md
  - docs/plans/2026-11-19-fleet-standardisation.md
  - docs/plans/2026-11-01-control-plane-consolidation.md
  - docs/plans/2026-11-02-worker-tool-output-compaction.md

requirements:
  - id: REQ-ROUTING-001
    title: "The routing-decision corpus is extracted from the retired gateway's log store"
  - id: REQ-ROUTING-002
    title: "The wire-format request/response corpus is captured and replayable"
  - id: REQ-ROUTING-003
    title: "No fleet service resolves a route to the retired gateway"
  - id: REQ-ROUTING-004
    title: "The provider catalogue loads the operator file without a validation error"
  - id: REQ-ROUTING-005
    title: "A task-routing key matches regardless of case"
  - id: REQ-ROUTING-006
    title: "An unresolved model id resolves through the catalogue's alias map"
  - id: REQ-ROUTING-007
    title: "The catalogue ships in the wheel with an XDG override layer"
  - id: REQ-ROUTING-008
    title: "The semantic-cache modules are deleted"
  - id: REQ-ROUTING-009
    title: "The gateway control plane, CLI surface and config template are deleted"
  - id: REQ-ROUTING-010
    title: "The retired gateway's launch agents are unloaded and their plists removed"
  - id: REQ-ROUTING-011
    title: "The Redis instance is renamed to a fleet-owned job and runs plain Redis"
  - id: REQ-ROUTING-012
    title: "The catalogue resolver answers from Oneiric with no new mandatory dependency"
  - id: REQ-ROUTING-013
    title: "Request complexity is classified by a decision model, with the keyword table as fallback"
  - id: REQ-ROUTING-014
    title: "The tier policy can only downgrade, never override the caller's model"
  - id: REQ-ROUTING-015
    title: "The provider chain composes the framework's fallback with the fleet's circuit breaker"
  - id: REQ-ROUTING-016
    title: "A harness's base URL and model slots are written by one module"
  - id: REQ-ROUTING-017
    title: "A terminal worker receives the model the catalogue resolved"
  - id: REQ-ROUTING-018
    title: "Internal services call the router in process, with no HTTP hop"
  - id: REQ-ROUTING-019
    title: "The gateway serves the Anthropic surface, including count_tokens"
  - id: REQ-ROUTING-020
    title: "The gateway serves the OpenAI-compatible surface"
  - id: REQ-ROUTING-021
    title: "The gateway authenticates callers with a static token"
  - id: REQ-ROUTING-022
    title: "The gateway reports health and is supervised by launchd"
  - id: REQ-ROUTING-023
    title: "The captured corpus replays against the native gateway with equal semantics"
  - id: REQ-ROUTING-024
    title: "The retired gateway's process and launch agent are gone"
  - id: REQ-ROUTING-025
    title: "No production module hard-codes a model id or a provider base URL; the catalogue and the settings YAML are the only sources"
  - id: REQ-ROUTING-026
    title: "Every key in settings/models.yaml has a reader; a key that changes nothing is deleted"
  - id: REQ-ROUTING-027
    title: "terminal-pax resolves its model offline and deterministically, and an unmatched prompt does not fall to the concise model, unless a multi-agent review at implementation time retires the exception"
---

> **Concurrent edits to `mahavishnu/workers/registry.py`.** This plan
> modifies that file at the `terminal-pax`, `terminal-clai` and `terminal-ipython` entries in `WORKER_REGISTRY`.
> Two other live plans modify it too:
> [`2026-11-01-control-plane-consolidation`](2026-11-01-control-plane-consolidation.md) (Phase 3 task 4 — the `command_argv` shape fix at `:1061` and the removal of the `env_vars` field), and
> [`2026-11-02-worker-tool-output-compaction`](2026-11-02-worker-tool-output-compaction.md) (the worker command template at `:222-227`, adding `--settings "$MAHAVISHNU_SETTINGS"`).
> The regions do not overlap today, but the file is shared: an
> implementer landing one of these should read the other two first,
> and the other two should know this plan exists.

# Native LLM routing service — implementation plan

> **Status — 2026-12-28: complete (code); operator cutover pending.** All
> 125 task checkboxes are ticked and the routing/gateway code is in the
> Oneiric and Mahavishnu trees. The one remaining item is the persistent
> gateway/launchd/token/harness cutover, an operator action tracked by the
> draft decision `docs/decisions/2026-12-27-native-gateway-launchd-proposal.md`.
> Note the chain changed on 2026-12-27: Oneiric's `routing/chain.py` now
> uses `DeepSeek-Flash` where Task 15's status still names `MiniMax-M3`.

> **For agentic workers:** REQUIRED SUB-SKILL: Use
> superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use
> checkbox (`- [ ]`) syntax for tracking.

**Goal:** The Bodai fleet's LLM traffic is routed by native code built on
Pydantic AI, with Jev classifying request complexity and a single
configuration authority replacing the three provider tables, the two settings
trees, and the retired gateway's own SQLite config store.

**Architecture:** One router, two transports. Internal services call the
router **in process** — no HTTP hop, no port, no new failure surface.
External harnesses reach a **thin transparent proxy** that resolves the model
id against the catalogue, selects the upstream provider, and forwards the
bytes. The proxy stays dumb on purpose: serving Anthropic-format requests
through a Pydantic AI agent means round-tripping `tool_use`/`tool_result`
ids, `stop_reason` and usage, where a subtle mapping bug breaks the harness
rather than a test.

**Tech Stack:** Pydantic AI `~=2.79` (`pydantic-ai-slim`, plus the
`typesafe` extra), Oneiric (check the installed routing contract), Typer,
`httpx2`, FastAPI/uvicorn (both
already transitive through `mcp-common` → `fastmcp`), Python 3.14.

**Spec:** `docs/specs/2026-11-27-native-llm-routing-service-design.md` — this
plan implements it and argues from it; executors read both.

> **2026-12-21 — Pax scope refresh.** The forward harness is Pax:
> `terminal-pax` receives the resolved model (Task 17) and Pax's gateway/model
> configuration is written by the descriptor (Task 16/23). Claude Code
> settings and other-harness references in dated findings are historical or
> transitional protocol-regression coverage only; no new Qwen/Codex/other
> harness configuration writer is added.

## Global Constraints

- **Pydantic AI has no server mode.** It is a library. Every HTTP surface in
  this plan is ours to build.
- **Use Mahavishnu's declared `pydantic-ai-slim` floor and current lock.**
  Verify sibling repos against their own manifests and locks; the original
  audit's installed versions are not fleet-wide requirements.
- **`pydantic-ai-slim[typesafe]` is required** for the Jev provider — the
  base install does not carry `typesafe-sdk`, and importing
  `pydantic_ai.models.typesafe` raises `ImportError` without it.
- **`SelectModel` is `pydantic_ai.capabilities.SelectModel`** — not exported
  at `pydantic_ai` top level. `ModelSelectionContext` carries `prompt`,
  `messages`, `usage` and `retry`, and **no `tools` field**.
- **The concrete decision model is `TypeSafeModel`** (`pydantic_ai.models.typesafe`),
  constructed as `TypeSafeModel("jev-latest", provider="typesafe")` or
  inferred from the string id `"typesafe:jev-latest"`. `DecisionModel` is an
  abstract base whose `decide()` raises `NotImplementedError`.
- **The gateway must not break tool calling in Claude Code.** A mapping bug
  in Anthropic content blocks breaks the harness, not a unit test.
- **Oneiric takes no new mandatory dependency.** The catalogue is pure data
  plus pure-Python resolution; the Pydantic AI implementation lives behind an
  optional `routing` extra.
- **The provider chain may not cross surfaces.** The Anthropic ingress
  bridges onto the `responses` request type, which the chat-completions-only
  upstream cannot serve.
- **No version bumps without explicit approval**, and no
  backwards-compatibility windows pre-1.0. A Oneiric release plus a consumer
  pin bump is the operator's call, not this plan's.
- **Never push to origin without Les's explicit go-ahead.**
- Quality gate: `crackerjack run -v` (never `-p`). Line length 88, ruff
  `max-args` 10, `max-branches` 15, `max-returns` 6, coverage floor 88%.
- `from __future__ import annotations` as the first non-comment line of every
  source file; no `print()` in library code; no `assert` in production code;
  Python 3.14 target; test binary is `<repo>/.venv/bin/pytest`.
- Git author `lesleslie <les@wedgwoodwebworks.com>`, no `Co-Authored-By:`
  trailer.

## Review Focus

Five input classes the spec implies that no task's tests would otherwise
exercise. Each line names the input and the behaviour a reasonable person
would expect; the test that pins it is added to the task that owns the code.

1. **An Anthropic request carrying `tool_use` / `tool_result` blocks.**
   The gateway must return a response whose tool-call ids, `stop_reason` and
   usage match the request, because the harness — not a test — is what breaks
   on a mapping error. → Task 22.
2. **A request to `count_tokens`.** Claude Code calls it; a 404 fails the
   session in a way that looks like a provider problem rather than a routing
   problem. → Task 21.
3. **A model id the catalogue has never heard of.** It must pass through
   unchanged rather than 404, because a harness may legitimately ask for a
   model the fleet does not host. → Task 6.
4. **`ONEIRIC_BIFROST_ENABLED` absent while the retired gateway is gone.**
   `resolve()` must return `None` and every call site must fall back to a
   direct provider — because `resolve()` keys off the settings flag and not
   off liveness, a stale `true` resolves to a dead port. → Task 3.
5. **A task-routing key spelled in a different case than the task type.**
   `CODE_GENERATION` paired with a lowercase task must still match, or the
   request silently falls through to the default model. → Task 5.

______________________________________________________________________

## 1. Outcome

The fleet's LLM traffic has one configuration authority and one routing
decision, and the retired gateway leaves no trace in the request path.

Success is measurable on four surfaces:

- **One edit changes a model fleet-wide.** `settings/models.yaml` moves into
  the Oneiric package as the shipped catalogue; the two live in-code provider
  tables are deleted, and no caller outside the router reads a provider table.
  **2026-11-29 — this bullet deferred to a later statement of the same
  fact, which disagreed with it.** Task 18's Interfaces block (§ "Also
  produces", below) said the operator-facing truth "stays in
  `settings/models.yaml`", which cannot be true once Phase 1 has moved the
  catalogue into the Oneiric package. That later statement is now the
  governing one: the operator-facing truth lives in the **shipped
  catalogue** — `oneiric/settings/providers.yaml`, which is
  `settings/models.yaml` moved into the Oneiric package (Task 4 creates it,
  Task 7 ships it in the wheel) — and in `settings/mahavishnu.yaml` for the
  provider chain order.
- **A harness's model changes in one place.** The harness descriptor module
  writes the base URL and the three model slots; the catalogue resolves the
  tier-to-model mapping behind it.
- **The classifier is Jev, with a fallback.** A request classified `SIMPLE`
  is served by the concise model; `MEDIUM` and `COMPLEX` keep the caller's
  model. When Jev is unavailable the keyword table answers and the request
  is served without a second upstream call.
- **The retired gateway is gone.** No `mahavishnu/bifrost/` module, no
  `bifrost` CLI surface, no `config/bifrost/`, no `ai.bifrost.*` launch
  agent, no `ONEIRIC_BIFROST_*` key in any service's environment, and no
  port 8471 listener.

## 2. Goals

1. Delete the retired gateway and every module that exists only to manage it.
2. Route internal services and Pax worker launches through one configuration
   authority; transitional Claude Code remains protocol-regression coverage
   only until `terminal-claude` leaves the registry.
3. Classify request complexity with Jev and route on the classification, with
   no mechanism that can silently outrank the policy.
4. Fail over between providers automatically when credits run out.
5. Replace hand-built subsystems with Pydantic AI equivalents wherever an
   equivalent exists, and delete the hand-built version.
6. Keep the Redis instance the fleet actually depends on, under a
   fleet-owned name, on a build the fleet actually uses.

## 3. Non-Goals

- **Not a general-purpose LLM gateway.** No multi-tenant billing, no provider
  marketplace, no public API.
- **Not a semantic cache.** Dropped by decision rule 1; the provider's own
  prompt cache is a different mechanism and is untouched.
- **Not a replacement for Oneiric's configuration layer.** Pydantic AI sits
  *above* Oneiric, not instead of it.
- **Not a replacement for mcp-common's health feed or auth.**
- **Not a headroom integration.** Content compression is a separate decision.
- **Not an embeddings decision.** The fleet embedding width belongs to
  `docs/plans/2026-11-19-fleet-standardisation.md`; this plan owns the
  *declaration* seam only, and never the number.
- **Not the wider Pydantic AI adoption surface.** Pax is adopted as the main
  harness and forward work targets Pydantic AI and Pax only
  (`docs/decisions/2026-12-19-pydantic-ai-pax-only-focus.md`); code mode,
  compaction and the engine-adapter question are carried by
  `docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md`.

## 4. Current Findings

### 4.1 The gateway is stopped; the code teardown has not started

> **Refreshed 2026-12-19.** The gateway is no longer running. Nothing
> listens on `127.0.0.1:8471`, `launchctl list` shows no `ai.bifrost.*` job,
> and `~/Library/LaunchAgents/` holds no Bifrost plist. Redis runs as the
> Homebrew service `sh.brew.redis`. Both corpora were captured first
> (Tasks 1 and 2). What remains is code and configuration in the tree, listed
> in the table below; Tasks 3, 8, 9, 10 and 23 remove it. The paragraphs
> after the table record the 2026-11-29 measurement that set this order.

| Residue (2026-12-19) | Where | State |
|---|---|---|
| the gateway process | `bifrost-http-0` | **stopped**; nothing listens on 8471 |
| `ai.bifrost.gateway`, `ai.bifrost.cache-sweep` | launchd | **gone**; no job loaded, no plist on disk |
| `ai.bifrost.redis-stack` | launchd | **retired 2026-12-05** (Task 11); Redis is `sh.brew.redis` |
| `mahavishnu/bifrost/` | 12 modules | present; imported by `agno_adapter_impl.py`, `cloud_worker.py`, `workers/capabilities/_probes.py` and `cli/bifrost_cli.py` (`pi_pool.py` no longer imports it, `533b347e8`) |
| `mahavishnu/cli/bifrost_cli.py` | the CLI surface | present, registered at `_main_cli.py:1639` |
| `config/bifrost/` | README + config template | present, **still the only copy of the 198-keyword classifier fallback** |
| `oneiric/adapters/llm/bifrost.py` | the sibling repo's LLM adapter | present, registered at `oneiric/adapters/bootstrap.py:57` |
| `mahavishnu/core/health.py` | `_probe_bifrost_state`, `HealthResponse.bifrost` | present |
| `settings/mahavishnu.yaml:118` | `bifrost:` block | present |
| 25 test files | `tests/unit/`, `tests/integration/` | present |
| `~/.claude/hooks/bifrost-anthropic-probe-guard.py` | operator hook | present (Task 10) |
| `~/.config/bifrost/logs.db`, `~/Library/Caches/bifrost/` | operator data | present; the log store is Task 1's source, keep until the corpus is no longer needed |
| `ONEIRIC_BIFROST_*` | Mahavishnu plist, `mcp-ctl.sh` | removed; `mcp-ctl.sh` drops them via `_RETIRED_ENV_KEYS` (line 121) |

**Historical: the 2026-11-29 measurement.** Measured on 2026-11-29 against the live tree: the gateway process was **still
serving**. `bifrost-http-0` (PID 77793, from
`~/Library/Caches/bifrost/v2.6.0/bin/`, app-dir `~/.config/bifrost`) is
LISTENING on `127.0.0.1:8471`, and `ai.bifrost.gateway` is **loaded** in
launchd (PID 68811).

What did change on 2026-11-27/28 is the *client* side. Claude Code and Qwen
Code were repointed at `https://api.minimax.io/anthropic` directly with their
model slots restored (`~/.claude/settings.json:343-346`), and
`ONEIRIC_BIFROST_*` was dropped from the Mahavishnu plist. The clients no
longer use the gateway; the gateway is still up. Nothing in the fleet
listens to it, so the traffic it is serving is not fleet traffic — which is
why the corpus capture in Task 2 still needs it alive, and why stopping it
is a deliberate step rather than a cleanup of an already-dead thing.

| Residue (2026-11-29, superseded by the table above) | Where | State |
|---|---|---|
| the gateway process | `bifrost-http-0`, PID 77793 | **running**, LISTENING on 8471 |
| `ai.bifrost.gateway` | launchd | **loaded** (PID 68811) |
| `ai.bifrost.cache-sweep` | launchd | registered, not running |
| `ai.bifrost.redis-stack` | launchd | **retired 2026-12-05** — Redis is now the Homebrew service `sh.brew.redis` |
| 3 plists | `~/Library/LaunchAgents/` | present |
| `mahavishnu/bifrost/` | 12 modules | present, **imported by 5 production modules** |
| `mahavishnu/cli/bifrost_cli.py` | the CLI surface | present, registered at `_main_cli.py:1613` |
| `config/bifrost/` | README + config template | present, **holds the 198-keyword classifier fallback** |
| `oneiric/adapters/llm/bifrost.py` | the sibling repo's LLM adapter | present, registered at `oneiric/adapters/bootstrap.py:57` |
| `mahavishnu/core/health.py` | `_probe_bifrost_state`, `HealthResponse.bifrost` | present, live |
| `settings/mahavishnu.yaml:111` | live `bifrost:` block | present |
| 22 test files | `tests/unit/`, `tests/integration/` | present |
| `ONEIRIC_BIFROST_*` in the Mahavishnu plist | `com.mcp.mahavishnu.plist` | removed 2026-11-28 |
| `ONEIRIC_BIFROST_*` in `mcp-ctl.sh` | `~/.claude/scripts/mcp-launchd/mcp-ctl.sh` | present, **already dropped** by `_RETIRED_ENV_KEYS` (line 121) |

Three rows change what this plan has to do, and each is expanded in the task
that owns it:

- **`mahavishnu/bifrost/` is not inert residue.** `pi_pool.py`,
  `agno_adapter_impl.py`, `cloud_worker.py` and
  `workers/capabilities/_probes.py` import from it directly, and
  `_main_cli.py` imports the CLI surface that wraps it. Deleting the package
  without rewriting those imports breaks five modules at import time.
- **`oneiric/adapters/llm/bifrost.py` is a sibling repo's registered
  adapter**, not a file in this repo. It exports `BifrostLLMRouter`,
  `BifrostLLMSettings`, `RouteKind` and `get_router`, and
  `mahavishnu/core/health.py` depends on `BifrostLLMSettings` for the
  `/health.bifrost.*` fields. Task 3's scope in this plan does not reach it.
- **`config/bifrost/config.template.json` is the only place the fleet's
  complexity-classifier fallback is written down** — `classifier: decision`
  plus 198 keywords across the three tiers. Task 9 deletes that file, so the
  keywords have to be carried into the new module first or the fallback
  disappears with it.

The absence of `ONEIRIC_BIFROST_*` remains the correct state for the
services: `BifrostLLMSettings.enabled` defaults to `False`, so `resolve()`
returns `None` and the Oneiric adapter is never selected.

### 4.2 The measured failure class the gateway caused

Over the last 24 hours on the `minimax-anthropic` upstream, the retired
gateway produced:

| Outcome | n | average latency | max |
|---|---|---|---|
| success | 5,228 | **15.9 s** | 564 s |
| error | 105 | **166 s** | 893 s |
| cancelled | 108 | **174 s** | 846 s |

322 failures out of 6,391 — **5.0%** — and every failing request ran roughly
**ten times longer** than a successful one. The error text was
`Error reading stream: stream idle timeout: no data received within configured window`, on `MiniMax-M3` at 08:17, 08:20, 08:25 and 08:30.

The gateway converted a slow upstream into a hard error, and the harness
reported it as "API Error: Server error mid-response." This is the spec's
*"a gateway that is a new single point of failure on the coding path"*
anti-goal, measured. **The native gateway's contract must not contain an
idle window that turns a slow upstream into a failed request** — that is
Task 19's acceptance criterion, not an optional extra.

### 4.3 The corpus is half in the log store and half not

The retired gateway's log store (`~/.config/bifrost/logs.db`, 173,545 rows)
carries the **routing decision** for every request: `routing_rule_id`,
`routing_rule_name`, `complexity_tier`, `complexity_mechanism`,
`complexity_score`, `attempt_trail`, `routing_engines_used`,
`number_of_retries`, `fallback_index`, `server_side_fallback_model`,
`tool_calls`, `status` and `stop_reason`.

Seven-day rule-firing counts, which are the empirical routing table the
native router has to reproduce:

| Rule | Tier | Count |
|---|---|---|
| `route-anthropic-native` (Anthropic-Native Claude Code Route) | COMPLEX | 40,552 |
| `route-anthropic-native` | MEDIUM | 4,575 |
| `route-anthropic-native` | — | 1,680 |
| `route-complexity-simple` (Simple Tasks → Concise Model) | SIMPLE | 3,176 |
| (no rule id) | — | 5,229 |
| (no rule id) | SIMPLE | 396 |

It does **not** carry the bodies: `content_hidden=1` on 55,544 of 55,580
recent rows, and `raw_request` / `raw_response` /
`passthrough_request_body` are empty throughout. The wire-format half of
the corpus has to be captured live.

### 4.4 Redis: the build is unnecessary, the server is not

The instance on 6379 is Redis Stack 7.4.7 with `ReJSON`, `RedisCompat`,
`search`, `redisgears_2`, `timeseries` and `bf` loaded — and:

- **All 207 keys are of type `stream`.**
- **Zero** `FT.*` / `JSON.*` / `TS.*` calls exist in any of the six fleet
  repos.
- The only RediSearch indexes are `BifrostSemanticCacheLarge`,
  `BifrostLocalCachePlugin` and `BifrostSemanticCachePlugin` — all three
  belong to the dropped semantic cache.

So the modules are loaded and unused, and the only thing that used them is
being deleted. Plain Redis serves everything the fleet does. The **server**
stays — it backs the streams queue, Oneiric's cache adapter, Akosha's
event stream and Mahavishnu's `bodai_hook_bridge`.

### 4.5 Two defects this plan carries as fixes

- **`mahavishnu/workers/__init__.py:47` makes an optional dependency
  mandatory.** It eagerly imports `shepherd_backend`, which imports
  `_shell_task`, which does `from shepherd import GitRepo` at module scope.
  `shepherd-ai` is an optional PEP 735 group, so the entire `mahavishnu`
  CLI — every subcommand, including the gateway's own — fails to import
  without it. The eager import in `_shell_task.py` is *deliberate* (the
  docstring says Shepherd resolves the annotation through
  `typing.get_type_hints`, which needs the name in module globals), so the
  fix belongs in `workers/__init__.py`, not in `_shell_task.py`.
- **`mahavishnu/bifrost/models.py` is the harness descriptor** the design
  calls for, under a retired name. Its slot map was the right shape, and the
  ids have moved since it was written: `ANTHROPIC_DEFAULT_OPUS_MODEL` →
  `MiniMax-M4`, `..._SONNET_MODEL` → `MiniMax-M3.1-Flash`,
  `..._HAIKU_MODEL` → `MiniMax-M3.1-Flash`. (Updated 2026-12-06 —
  MiniMax-M4 shipped 2026-12-03 and is the fleet's opus equivalent; updated
  2026-12-26 — the sonnet slot moved to M3.1-Flash on 2026-12-13, matching the
  operator's live slots in `~/.claude/settings.json`.)

## 4.5 Requirements

Declared in the frontmatter above; each phase's Integration Contract links
back to the requirement IDs it fulfils. The audit script
(`scripts/audit_requirements.py`) reads the frontmatter as the sole
authority, so a requirement ID that appears only in prose is invisible to it.

______________________________________________________________________

## 5. Implementation Phases

### Phase 0: Capture, then clean up the surface the gateway left

**Goal:** Preserve what the gateway knows before it is gone, and remove
every trace of it from the fleet's configuration.

> **Status (2026-12-26).** Tasks 1 and 2 are done, and the gateway they
> needed is now stopped. Task 3 is done too: the two launch agents and
> their plists are gone, the `bifrost:` settings block left
> `settings/mahavishnu.yaml` in the config sweep (`e6ebfa9ce`), and
> `tests/unit/test_no_bifrost_config.py` guards the surface.

**Why first:** the corpus capture has an expiry condition — it can only be
captured while the gateway is serving, and the gateway is serving *now*
(§4.1: `bifrost-http-0` LISTENING on 8471, `ai.bifrost.gateway` loaded).
Stopping the gateway is Task 3's job, which is why Task 3 follows the two
captures rather than preceding them. Everything else in this plan depends
on the corpus.

**Tasks:** Task 1, Task 2, Task 3.

#### Integration Contract

- **Triggered from**: the live gateway — `bifrost-http-0` on
  `127.0.0.1:8471` (PID 77793), supervised by the `ai.bifrost.gateway`
  launchd job. Task 1 reads `~/.config/bifrost/logs.db` while that process
  is serving; Task 2 attaches its recording proxy to the same host and
  port. The remaining surface is reached from
  the Redis service (Homebrew's `sh.brew.redis`, replacing the retired
  `ai.bifrost.redis-stack` launchd job),
  `~/Library/LaunchAgents/`, and `scripts/regenerate_plan_index.py`.
- **Returns to / updates**: the corpus lands at
  `docs/fixtures/llm-routing-corpus/` (routing decisions as JSONL; wire
  pairs as JSON + SSE transcripts). The Redis surface is reached through the
  Homebrew service `sh.brew.redis`; Task 11 retires the Bifrost-named job
  rather than renaming it.
- **Demonstrable by**: `pytest tests/unit/test_routing_corpus.py -v` passes,
  asserting the routing-decision fixture carries the four rule ids and their
  tier counts. The launch-agent assertion
  (`launchctl list | grep -c "ai.bifrost"` returns 0) is Phase 2's
  demonstrable criterion, not this one: Task 3 removes the two Bifrost
  plists, but `ai.bifrost.redis-stack` survives until Task 11 retires it.
- **Rollback signal**: the corpus fixture is empty or missing a rule id —
  the extraction query is wrong and the window is closing.
- **Observability added**: a log line `routing.corpus.extracted` carrying
  the row count and the rule histogram, so a later session can tell whether
  the corpus was captured or missed.
- **Fulfils**: `REQ-ROUTING-001`, `REQ-ROUTING-002`, `REQ-ROUTING-003`.

______________________________________________________________________

### Task 1: Extract the routing-decision corpus from the log store

> **Status (2026-12-19): done.** `1aad942ca`; the corpus is at `docs/fixtures/llm-routing-corpus/` and `tests/unit/test_routing_corpus.py` passes.

**Files:**

- Create: `docs/fixtures/llm-routing-corpus/routing-decisions.jsonl` (one
  object per **distinct** routing decision)
- Create: `docs/fixtures/llm-routing-corpus/routing-decisions-full.jsonl.gz`
  (one object per request, gzipped)
- Create: `docs/fixtures/llm-routing-corpus/corpus-summary.md`
- Create: `scripts/extract_routing_corpus.py`
- Test: `tests/unit/test_routing_corpus.py`

**Interfaces:**

- Consumes: `~/.config/bifrost/logs.db` (read-only; the `logs` table).

- Produces: `extract_routing_corpus.py --db <path> --out <dir> --days 7`
  writing `routing-decisions.jsonl` (one JSON object per **distinct**
  routing decision, carrying `count`, `first_seen` and `last_seen`),
  `routing-decisions-full.jsonl.gz` (one JSON object per request) and
  `corpus-summary.md` (the rule/tier histogram). Both JSONL files carry
  the fields `routing_rule_id`, `routing_rule_name`,
  `complexity_tier`, `complexity_mechanism`, `complexity_score`,
  `provider`, `model`, `status`, `stop_reason`, `number_of_retries`,
  `fallback_index`, `attempt_trail`, `routing_engines_used`,
  `server_side_fallback_model`, `tool_calls`, `created_at`.

> **Two files, not one (added 2026-11-29).** The plan said "one JSON object
> per row". Measured on the live store, that is 42,182 objects and 26 MB
> of JSONL — past the repo's 1000 KB limit for a newly added file, and
> past the point where a corpus is a corpus rather than a log. The
> decisions themselves repeat: 42,182 requests collapse to **306 distinct
> routing decisions**, and that collapsed table is what the native router
> has to reproduce. So the corpus proper is the collapsed form
> (306 rows, 224 KB), and the raw per-request capture is kept beside it
> gzipped (463 KB). Neither file is lost; the corpus is just the small
> one.

- [x] **Step 1: Write the failing test**

```python
def test_extraction_preserves_the_four_rule_ids(tmp_path: Path) -> None:
    """The corpus must carry the routing decision for every request."""
    # build a 2-row logs.db with the same schema the gateway writes,
    # run the extractor against it, assert both rows survive with their
    # routing_rule_id and complexity_tier intact
```

- [x] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/unit/test_routing_corpus.py -v`
Expected: FAIL — `scripts.extract_routing_corpus` does not exist.

- [x] **Step 3: Implement `extract_routing_corpus.py`**

One function, `extract(db_path: Path, out_dir: Path, days: int) -> dict[str, int]`
that opens the store read-only (`sqlite3.connect(f"file:{p}?mode=ro", uri=True)`),
selects the columns listed above, writes one JSON object per row, and
returns the rule → tier histogram. Never mutate the source store.

- [x] **Step 4: Run the test to verify it passes**

Run: `.venv/bin/pytest tests/unit/test_routing_corpus.py -v`
Expected: PASS.

- [x] **Step 5: Run it against the live store and record the histogram**

Run: `.venv/bin/python scripts/extract_routing_corpus.py --db ~/.config/bifrost/logs.db --out docs/fixtures/llm-routing-corpus --days 7`
Expected: `corpus-summary.md` whose histogram matches §4.3's table
(`route-anthropic-native` 46,807, `route-complexity-simple` 3,176).

- [x] **Step 6: Commit**

```bash
git add scripts/extract_routing_corpus.py tests/unit/test_routing_corpus.py docs/fixtures/llm-routing-corpus/
git commit -m "feat(routing): extract the routing-decision corpus from the retired gateway's log store"
```

______________________________________________________________________

### Task 2: Capture the wire-format corpus with a recording proxy

> **Status (2026-12-19): done.** `9e39147e9`, hardened in `1d0152215`; the proxy is `scripts/record_llm_corpus.py`, captures are in `docs/fixtures/llm-routing-corpus/wire-format/`, and `tests/unit/test_recording_proxy.py` passes.

**Files:**

- Create: `scripts/record_llm_corpus.py`
- Create: `tests/fixtures/llm-routing-corpus/` (captured pairs, gitignored by size — see below)
- Create: `docs/fixtures/llm-routing-corpus/wire-format/README.md`
- Test: `tests/unit/test_recording_proxy.py`

**Interfaces:**

- Consumes: a running upstream on an Anthropic-format endpoint.
- Produces: `record_llm_corpus.py --listen <host:port> --upstream <url> --out <dir>` — a **disposable recording reverse proxy** that forwards
  requests byte-for-byte and writes each request/response pair (and, for
  streaming responses, the raw SSE transcript) as JSON under `<out>/`.
  `README.md` documents the format: `{"request": {...}, "response": {...}, "sse": "...", "request_headers": {...}}`.
- **Credential-bearing headers are redacted before the exchange is
  written** (added 2026-11-29). `authorization`, `x-api-key`, `cookie`
  and any header whose name mentions a key, a token, a secret, a password
  or an auth mechanism have their values replaced with `<redacted>`. The
  header names survive; the values do not. The proxy forwards the real
  values upstream untouched — only the recording is redacted — because a
  corpus written into a tracked fixture directory that carried a live
  bearer token would be a credential leak into the repository. Every
  query *value* is replaced the same way, whatever the parameter is
  called: the upstream chooses the name, and a name can be
  percent-encoded to slip past a name-based check, so a name-based check
  is not a check.
- **The proxy forwards origin-form request targets only** (added
  2026-11-29). A path beginning with a single `/`; an absolute-form
  target (`GET http://elsewhere/x`) and a network-path reference
  (`GET //elsewhere/x`) both name a host, and forwarding a client's
  credential headers to a host the operator did not configure would be
  credential exfiltration. Such a target is refused with `400` before
  any credential header is attached to it.
- **The output directory is mode `0700` and each exchange mode `0600`,
  written atomically.** A corpus can carry live traffic, so a capture on
  disk is private to the operator whatever the process umask says, and a
  reader never sees a half-written exchange. A corpus *committed* to the
  repository must still be captured from synthetic requests — the bodies
  are the corpus, so the rule is about what goes in.

**Why a proxy and not the log store:** `content_hidden=1` on 55,544 of
55,580 recent rows means the bodies were never persisted. The proxy is the
only way to get them.

- [x] **Step 1: Write the failing test**

```python
def test_proxy_records_a_request_and_streams_the_response() -> None:
    """A captured pair must contain the request body and the SSE transcript."""
    # run a stub upstream that answers with a two-event SSE stream,
    # drive one request through the proxy, assert the recorded file has
    # both the request body and the raw event text
```

- [x] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/unit/test_recording_proxy.py -v`
Expected: FAIL — `scripts.record_llm_corpus` does not exist.

- [x] **Step 3: Implement the proxy**

A single file using `httpx2` as the client and `http.server`/asyncio for the
listener; it must pass through status code, headers and body without
transformation, and for `text/event-stream` responses it must tee the
chunks to both the client and the recorder.

- [x] **Step 4: Run the test to verify it passes**

Run: `.venv/bin/pytest tests/unit/test_recording_proxy.py -v`
Expected: PASS.

- [x] **Step 5: Capture against the live provider**

Run the proxy in front of `https://api.minimax.io/anthropic`, point a
client at it, exercise a tool call, and stop the proxy.
Expected: at least one captured pair containing a `tool_use` block and its
`tool_result`.

> **Captured on 2026-11-29.** Three exchanges, against
> `https://api.minimax.io/anthropic/v1/messages` with `MiniMax-M3`:
> `0001.json` streaming (the SSE transcript, carrying the `input_json`
> delta for the tool call), `0002.json` non-streaming (the `tool_use`
> block whole, in a JSON body), `0003.json` streaming (the follow-up: the
> assistant's `tool_use` block and the user's `tool_result` block). Together
> they are one full tool round trip — request with tools, response with
> `tool_use`, request with `tool_result`, response.

- [x] **Step 6: Commit**

```bash
git add scripts/record_llm_corpus.py tests/unit/test_recording_proxy.py docs/fixtures/llm-routing-corpus/wire-format/README.md
git commit -m "feat(routing): capture the wire-format corpus with a recording proxy"
```

______________________________________________________________________

### Task 3: Remove the retired gateway's configuration from the fleet

> **Status (2026-12-26): done.** Step 3's outcome holds: neither launch
> agent is loaded and neither plist is on disk. The `bifrost:` block left
> `settings/mahavishnu.yaml` in the config sweep (`e6ebfa9ce`, 2026-12-19)
> — earlier than this note said — so the remaining work was the guard test:
> `tests/unit/test_no_bifrost_config.py` now asserts that no fleet plist
> declares a retired `ONEIRIC_BIFROST_*` key, that the plist generator emits
> none and drops the retired ones when it rewrites a plist, that the two
> `ai.bifrost.*` plists are absent, and that the shipped settings carry no
> live `bifrost:` key.

**Files:**

- Modify: `~/.claude/scripts/mcp-launchd/mcp-ctl.sh` (already changed — see
  the note below)
- Modify: `settings/mahavishnu.yaml` (remove the live `bifrost:` block —
  already done by the config sweep, `e6ebfa9ce`)
- Delete: `~/Library/LaunchAgents/ai.bifrost.gateway.plist`,
  `~/Library/LaunchAgents/ai.bifrost.cache-sweep.plist`
- Test: `tests/unit/test_no_bifrost_config.py`

**Interfaces:**

- Consumes: the launchd job registry; the Redis service's config and state
  directories.
- Produces: no `ONEIRIC_BIFROST_*` key in any service's environment; no
  `ai.bifrost.*` launch agent except the Redis one, which Task 11 retires to
  the Homebrew service `sh.brew.redis`; no `bifrost:` block in
  `settings/mahavishnu.yaml`.

> **Already done on 2026-11-28** (so this task is the verification and the
> remainder): `mcp-ctl.sh` no longer emits the Bifrost keys for the
> mahavishnu server, `_RETIRED_ENV_KEYS` actively drops them from a
> regenerated plist, `generate` takes an optional server name, and
> `com.mcp.mahavishnu.plist` has been regenerated with exactly six semantic
> changes — the six Bifrost key removals.

> **Scope added 2026-11-29.** The original scope stopped at the plists, and
> the live tree is wider than that. Measured against §4.1:
>
> - `settings/mahavishnu.yaml:111` still carries a **live** `bifrost:`
>   block (`route_qwen_code: true`, `ssl_show_warn: true`). The commented
>   block above it is inert; this one is not.
> - **`config/bifrost/config.template.json` holds the only copy of the
>   198-keyword classifier fallback**, and Task 9 deletes that file in
>   Phase 2 — a phase *before* Task 13 writes the replacement in Phase 3.
>   The keyword lists have to be carried across that gap, or the fallback is
>   deleted with its own source and Task 13 has nothing to wrap. The
>   carry-across is a Phase 0 step, not a Task 3 one.
> - `oneiric/adapters/llm/bifrost.py` is a **sibling repo's** registered
>   adapter (`oneiric/adapters/bootstrap.py:57`; exports
>   `BifrostLLMRouter`, `BifrostLLMSettings`, `RouteKind`, `get_router`).
>   It is out of this repo's reach and is deleted in the Oneiric repo, under
>   the `implementation_repo:` declaration on the matching requirement
>   (Rule 5 of the wire-up contract).
> - The five production modules that import from `mahavishnu/bifrost/` —
>   `pools/pi_pool.py`, `engines/agno_adapter_impl.py`,
>   `workers/cloud_worker.py`, `workers/capabilities/_probes.py`, and
>   `_main_cli.py` via the CLI surface — have their imports rewritten in the
>   same change that deletes the package, or they fail at import time.
> - `mahavishnu/core/health.py` probes the gateway's `/health` and exposes
>   `HealthResponse.bifrost`; both go with the gateway.

- [x] **Step 1: Write the failing test**

```python
def test_no_fleet_service_declares_a_bifrost_setting() -> None:
    """No MCP server's plist may carry a retired Bifrost key."""
    # scan ~/Library/LaunchAgents/com.mcp.*.plist and the generator's
    # _server_env_lines output; assert no ONEIRIC_BIFROST_* key appears


def test_no_bifrost_launch_agent_or_settings_block() -> None:
    """The gateway's launch agents and settings block are gone."""
    # assert ai.bifrost.gateway.plist and ai.bifrost.cache-sweep.plist are
    # absent from ~/Library/LaunchAgents/, and that settings/mahavishnu.yaml
    # has no live `bifrost:` key
```

> **Implemented (2026-12-26)** in `tests/unit/test_no_bifrost_config.py`,
> which covers the sketch above in five tests:
> `test_no_fleet_service_declares_a_bifrost_setting` (the fleet's
> `com.mcp.*.plist` files), `test_generator_emits_no_retired_bifrost_setting`
> (the generator's `_server_env_lines` output, run out of
> `~/.claude/scripts/mcp-launchd/mcp-ctl.sh`),
> `test_generator_drops_the_retired_keys_when_it_rewrites_a_plist` (the
> `_RETIRED_ENV_KEYS` filter),
> `test_retired_key_scan_reports_a_planted_key` (the control that proves the
> scan is not vacuous), and `test_no_bifrost_launch_agent_or_settings_block`
> (the two plists are absent, and neither `settings/mahavishnu.yaml` nor
> `settings/mahavishnu.yaml.example` declares a `bifrost:` key).

- [x] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/unit/test_no_bifrost_config.py -v`
Expected: FAIL — the `ai.bifrost.*` plists are still on disk and
`settings/mahavishnu.yaml:111` still carries a live `bifrost:` block. The
`ONEIRIC_BIFROST_*` half of the first test already passes; it is the
verification half, not the failing half.

> **Actual (2026-12-26): PASS, not FAIL.** The expected failure was no
> longer reachable: the launch agents went on 2026-11-28 (Step 3) and the
> config sweep (`e6ebfa9ce`, 2026-12-19) removed the `bifrost:` block, so
> there was no retired surface left to trip the new test. The detector is
> proven instead by `test_retired_key_scan_reports_a_planted_key`, which
> plants a `ONEIRIC_BIFROST_ENABLED` plist in a temporary directory and
> asserts the scan reports it: the guard fails when the surface is there.

- [x] **Step 3: Unload and remove the two dead launch agents**

```bash
launchctl bootout gui/$(id -u)/ai.bifrost.gateway 2>/dev/null || true
launchctl bootout gui/$(id -u)/ai.bifrost.cache-sweep 2>/dev/null || true
rm -f ~/Library/LaunchAgents/ai.bifrost.gateway.plist \
      ~/Library/LaunchAgents/ai.bifrost.cache-sweep.plist
```

The gateway process goes with the bootout: `bifrost-http-0` is launchd's
child, so the port 8471 listener disappears with the job.

- [x] **Step 4: Run the test to verify it passes**

Run: `.venv/bin/pytest tests/unit/test_no_bifrost_config.py -v`
Expected: PASS.

> **Actual (2026-12-26): PASS** — 5 passed
> (`.venv/bin/python -m pytest tests/unit/test_no_bifrost_config.py -v --no-cov`). The settings surface stays green with the block gone:
> `tests/unit/test_config.py`,
> `tests/unit/test_mahavishnu_config.py`,
> `tests/unit/test_unified_config.py`,
> `tests/unit/test_config_source_resolution.py`,
> `tests/unit/test_config_xdg_loader.py`,
> `tests/unit/test_config_validator_cli.py`,
> `tests/unit/test_feature_flags.py` and `tests/unit/config/` — 287 passed;
> `tests/unit/test_doc_claims.py`, `tests/unit/test_audit_doc_drift.py`,
> `tests/unit/test_phase_f_migration.py`,
> `tests/unit/cli/test_cli_wireup_invariants.py`,
> `test_health_bifrost.py (since deleted with Bifrost)` and
> `test_bifrost_anthropic_probe_guard.py (since deleted with Bifrost)` — 127 passed.

- [x] **Step 5: Commit**

```bash
git add tests/unit/test_no_bifrost_config.py docs/plans/2026-11-28-native-llm-routing-service-implementation.md
git commit -m "test(routing): no fleet service declares a retired Bifrost setting"
```

> `settings/mahavishnu.yaml` is not in the commit: the config sweep
> (`e6ebfa9ce`) had already removed the `bifrost:` block, so there is
> nothing left to change there.

______________________________________________________________________

### Phase 1: The provider catalogue moves to Oneiric

**Goal:** One provider table, in one place, loaded by code that works.

**Why first among the build phases:** it stands alone — it is useful even if
the gateway never arrives — and everything after it depends on it.

**Tasks:** Task 4, Task 5, Task 6, Task 7.

#### Integration Contract

- **Triggered from**: `oneiric.adapters.llm.config.LLMSettings.from_yaml`,
  revived from dead code, and the new
  `oneiric.routing.catalogue.load_catalogue()`.
- **Returns to / updates**: the shipped catalogue at
  `oneiric/settings/providers.yaml`, packaged into the wheel; local
  overrides at `~/.config/oneiric/local.yaml`.
- **Demonstrable by**: `pytest oneiric/tests/adapters/llm/test_llm.py -k catalogue -v`
  passes, and a wheel build contains `oneiric/settings/providers.yaml`.
- **Rollback signal**: `get_enabled_providers()` raises `ValidationError`
  again — the operator file has grown a field `ProviderConfig` cannot model.
- **Observability added**: a log line `routing.catalogue.loaded` carrying the
  provider count, the fallback chain and the catalogue's source path.
- **Fulfils**: `REQ-ROUTING-004`, `REQ-ROUTING-005`, `REQ-ROUTING-006`, `REQ-ROUTING-007`.

______________________________________________________________________

### Task 4: The catalogue schema and a loader that works

> **Status (2026-12-26): done.** The `ProviderConfig` fields and the shipped
> catalogue already landed on oneiric main in `af0b1fa`;
> `get_enabled_providers()` now validates every declared provider
> (Oneiric `216e20c`), `tests/adapters/llm/test_catalogue.py` adds six tests,
> and `tests/routing/test_catalogue.py` was updated for the plan-literal
> whole-file validation. Evidence: `pytest tests/adapters/llm tests/routing -q` → 292 passed.

**Files:**

- Modify: `oneiric/adapters/llm/config.py` (`ProviderConfig`, `LLMSettings`)
- Create: `oneiric/settings/providers.yaml`
- Test: `oneiric/tests/adapters/llm/test_catalogue.py`

**Interfaces:**

- Consumes: the operator file's shape.

- Produces: `ProviderConfig` gains `endpoint_id_env: str | None = None` and
  `base_url_template: str | None = None`, and its `task_routing` lookup
  becomes case-normalised (Task 5). `LLMSettings.from_yaml(path)` returns
  settings whose `get_enabled_providers()` validates the whole operator
  file — including `runpod_public` — rather than only the providers that
  happen to be in `fallback_chain`.

- **2026-11-29 — the catalogue owns the `openai` provider leg.** The shipped
  `oneiric/settings/providers.yaml` must declare an `openai` provider whose
  fallback model id is **`gpt-6-luna`** — the id the provider chain uses
  (Task 15: `minimax-anthropic:MiniMax-M4` →
  `minimax-anthropic:MiniMax-M3.1-Flash` → `openai:gpt-6-luna`). This leg is
  **new work, not a copy-forward**: `settings/models.yaml` declares **no
  `openai` provider today** — its providers are `minimax`, `llama_server`
  and `runpod_public` — and the model id itself survives the gateway's
  retirement only if this task declares it. The id was the one the retired
  Bifrost template and the live gateway seed carried; decision rule 7 gives
  the catalogue a canonical home for it, and this is that home.

- [x] **Step 1: Write the failing test**

```python
def test_catalogue_loads_a_provider_with_template_fields(tmp_path: Path) -> None:
    """A provider carrying endpoint_id_env must not raise on construction."""
    # write a catalogue with runpod_public carrying endpoint_id_env and
    # base_url_template; assert LLMSettings.from_yaml(...).get_enabled_providers()
    # returns it rather than raising
```

- [x] **Step 2: Run it to verify it fails**

Run: `oneiric/.venv/bin/pytest tests/adapters/llm/test_catalogue.py -v`
Expected: FAIL with `ValidationError` on the extra fields.

- [x] **Step 3: Implement the schema change**

Add the two optional fields to `ProviderConfig`, and make
`get_enabled_providers()` validate every declared provider rather than
only the `fallback_chain` members — the latent failure has to be fixed
deliberately, not discovered in production.

- [x] **Step 4: Run the test to verify it passes**

Run: `oneiric/.venv/bin/pytest tests/adapters/llm/test_catalogue.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add oneiric/adapters/llm/config.py oneiric/settings/providers.yaml oneiric/tests/adapters/llm/test_catalogue.py
git commit -m "feat(oneiric): the provider catalogue loads the operator file"
```

______________________________________________________________________

### Task 5: Task-routing keys match regardless of case

> **Status (2026-12-26): done.** The case-insensitive lookup landed in `af0b1fa`;
> the plan-named `test_task_routing_key_matches_regardless_of_case` was added in
> Oneiric `dafbab6`. No production change was required; Step 2's expected failure
> was not observable because the lookup was already casefolded on main.

**Files:**

- Modify: `oneiric/adapters/llm/config.py` (`ProviderConfig.task_routing`)
- Test: `oneiric/tests/adapters/llm/test_catalogue.py`

**Interfaces:**

- Consumes: `ProviderConfig.task_routing`.
- Produces: a `resolve_task_routing(task: str) -> str | None` method on
  `ProviderConfig` that matches the key case-insensitively; an unmatched
  task still returns `None` so the caller falls through to the default.

**Why:** the shipped YAML carries the 16 `TaskCategory` names in upper case
plus two meta-keys (`FALLBACK`, `FALLBACK_HIGHSPEED`), and a lowercase task
type paired with an upper-case key silently misses today.

- [x] **Step 1: Write the failing test**

```python
def test_task_routing_key_matches_regardless_of_case() -> None:
    """A lowercase task type must find an upper-case catalogue key."""
    # provider with task_routing {"CODE_GENERATION": "MiniMax-M4"};
    # assert resolve_task_routing("code_generation") == "MiniMax-M4"
    # and resolve_task_routing("not_a_task") is None
```

- [x] **Step 2: Run it to verify it fails**

Run: `oneiric/.venv/bin/pytest tests/adapters/llm/test_catalogue.py -k case -v`
Expected: FAIL — the lookup misses.

- [x] **Step 3: Implement the case-normalised lookup**

Normalise both sides with `.casefold()` at lookup time; keep the catalogue
file itself upper-case so the shipped defaults read the way the fleet names
its categories.

- [x] **Step 4: Run the test to verify it passes**

Run: `oneiric/.venv/bin/pytest tests/adapters/llm/test_catalogue.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add oneiric/adapters/llm/config.py oneiric/tests/adapters/llm/test_catalogue.py
git commit -m "fix(oneiric): task-routing keys match regardless of case"
```

______________________________________________________________________

### Task 6: The alias map, at catalogue level

> **Status (2026-12-26): done.** The resolver and catalogue landed in `af0b1fa`;
> `tests/routing/test_resolver.py` was added in `dafbab6`.

**Files:**

- Create: `oneiric/routing/catalogue.py`
- Create: `oneiric/routing/resolver.py`
- Test: `oneiric/tests/routing/test_resolver.py`

**Interfaces:**

- Consumes: `Catalogue.alias_map` in the shipped catalogue.

- Produces: `resolve_model_id(model_id: str, catalogue: Catalogue) -> str`
  — returns the resolved id, or **the input unchanged** when the catalogue
  does not know it. `Catalogue` holds `providers: tuple[ProviderSpec, ...]`,
  `alias_map: Mapping[str, str]` and `fallback_chain: tuple[str, ...]`.

  `ProviderSpec` is introduced here and is the catalogue's per-provider
  record: `name`, `base_url`, `api_key_env`, `models`, `task_routing` and
  `wire_format`. `wire_format` is
  `Surface.ANTHROPIC` or `Surface.OPENAI` — the two upstreams are **not**
  interchangeable, and the Anthropic-native one returns genuine Anthropic
  responses with signed thinking blocks while the chat-completions one
  returns reasoning inline in the assistant text.

  `Surface` is a `StrEnum` with the members `ANTHROPIC` and `OPENAI`, and
  it lives here in `oneiric/routing/catalogue.py` — not in the gateway —
  because the router resolves a provider *for a surface* and the gateway
  only maps HTTP paths onto it. Task 20's `oneiric/gateway/surfaces.py`
  consumes this enum rather than defining its own.

- [x] **Step 1: Write the failing test**

```python
def test_unknown_model_id_passes_through_unchanged() -> None:
    """A model the catalogue never heard of must not 404."""
    # assert resolve_model_id("some-model-we-do-not-host", catalogue) == "some-model-we-do-not-host"
```

- [x] **Step 2: Run it to verify it fails**

Run: `oneiric/.venv/bin/pytest tests/routing/test_resolver.py -v`
Expected: FAIL — the module does not exist.

- [x] **Step 3: Implement the resolver**

`resolve_model_id` looks the id up in the alias map and returns the mapped
value on a hit; on a miss it returns the input verbatim. The ten `claude-*`
→ `MiniMax-*` entries live in the catalogue file, not in code.

- [x] **Step 4: Run the test to verify it passes**

Run: `oneiric/.venv/bin/pytest tests/routing/test_resolver.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add oneiric/routing/ oneiric/tests/routing/test_resolver.py
git commit -m "feat(oneiric): the catalogue resolves model ids through one alias map"
```

______________________________________________________________________

### Task 7: Ship the catalogue in the wheel, with an XDG override layer

> **Status (2026-12-26): done.** The packaged catalogue and `load_catalogue`
> landed in `af0b1fa`; `dafbab6` added the `routing` PEP 735 dependency group
> (`pydantic-ai-slim[typesafe]~=2.71`) and `tests/routing/test_catalogue_packaging.py`
> (wheel contents, `importlib.resources`, XDG override, optional dependency).

**Files:**

- Modify: `oneiric/pyproject.toml` (`artifacts`, optional-dependencies)
- Create: `oneiric/routing/__init__.py`
- Test: `oneiric/tests/routing/test_catalogue_packaging.py`

**Interfaces:**

- Consumes: `importlib.resources` for the packaged catalogue.

- Produces: `load_catalogue() -> Catalogue` in `oneiric/routing/__init__.py`,
  reading the packaged defaults and overlaying
  `~/.config/oneiric/local.yaml` when it exists.

- [x] **Step 1: Write the failing test**

```python
def test_catalogue_ships_in_the_wheel() -> None:
    """The packaged catalogue must be discoverable without a source checkout."""
    # build a wheel, assert oneiric/settings/providers.yaml is inside it,
    # and that importlib.resources can read it
```

- [x] **Step 2: Run it to verify it fails**

Run: `oneiric/.venv/bin/pytest tests/routing/test_catalogue_packaging.py -v`
Expected: FAIL — the catalogue is not packaged.

- [x] **Step 3: Implement the packaging and the loader**

Add `artifacts = ["oneiric/schemas/*.md", "oneiric/settings/*.yaml"]` to
`[tool.hatch.build.targets.wheel]`, and add the optional dependency group
`routing = ["pydantic-ai-slim[typesafe]~=2.71"]` — optional so Oneiric takes
no **mandatory** new dependency.

- [x] **Step 4: Run the test to verify it passes**

Run: `oneiric/.venv/bin/pytest tests/routing/test_catalogue_packaging.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add oneiric/pyproject.toml oneiric/routing/__init__.py oneiric/tests/routing/test_catalogue_packaging.py
git commit -m "feat(oneiric): ship the provider catalogue in the wheel with an XDG override"
```

______________________________________________________________________

### Phase 2: Stage 1 — delete the gateway's control plane

**Goal:** Everything that exists only to *manage* the gateway goes. Nothing
on the request path is touched, so nothing can break.

**Tasks:** Task 8, Task 9, Task 10, Task 11.

> **Status (2026-12-26): complete.** Tasks 8, 9, 10, and 11 have landed; `mahavishnu/bifrost/`, `mahavishnu/cli/bifrost_cli.py`, `config/bifrost/`, and the retired gateway launchd templates are gone, with the 198-keyword fallback preserved in the corpus fixtures.

#### Integration Contract

- **Triggered from**: `scripts/regenerate_plan_index.py` (already re-pointed)
  and the module imports the fleet still performs.
- **Returns to / updates**: the repository tree — `mahavishnu/bifrost/`,
  `mahavishnu/cli/bifrost_cli.py`, `config/bifrost/`, and 22 test files
  leave it.
- **Demonstrable by**: `grep -ri bifrost mahavishnu/ tests/ config/` returns
  nothing, and `pytest tests/unit -k "not bifrost"` passes.
- **Rollback signal**: a live call site raises `ImportError` for a deleted
  module — the inventory missed a consumer.
- **Observability added**: none. This phase removes code; the observable
  change is the absence of a module.
- **Fulfils**: `REQ-ROUTING-008`, `REQ-ROUTING-009`, `REQ-ROUTING-010`, `REQ-ROUTING-011`.

______________________________________________________________________

### Task 8: Delete the semantic-cache modules

> **Status (2026-12-26): done.** Landed in `9ae98790b` (`5423fcee6` records the deleted e2e test in the closed-plan artifact guard). Step 1's "only `toggles.py`" expectation was stale: `workers/cloud_worker.py`, `adapters/orchestration/agno.py`, `bifrost/__init__.py`, and `cli/bifrost_cli.py` also imported the cache modules, so the retirement carried through to them. The credential half moved to `mahavishnu/bifrost/gateway_auth.py`; `toggles.py` now only strips a legacy cache header; the cache-sweep CLI commands and launchd plist/template were removed. `toggles.apply()` keeps its signature.

**Files:**

- Delete: `mahavishnu/bifrost/cache_headers.py`
- Delete: `mahavishnu/bifrost/cache_eviction.py`
- Delete: `tests/unit/test_bifrost_cache_headers.py`
- Delete: `tests/unit/test_bifrost_cache_eviction.py`
- Delete: `tests/integration/test_bifrost_cache_eviction_e2e.py`
- Delete: `tests/integration/test_bifrost_semantic_cache_e2e.py`
- Modify: `mahavishnu/bifrost/toggles.py` (drop the cache import)

**Interfaces:**

- Consumes: nothing — these modules are leaf code.

- Produces: `mahavishnu/bifrost/toggles.py` no longer imports
  `cache_headers`, and `toggles.apply()` keeps its signature.

- [x] **Step 1: Confirm nothing outside the cache imports them**

Run: `grep -rn "cache_headers\|cache_eviction" --include="*.py" mahavishnu/ tests/ | grep -v "^mahavishnu/bifrost/cache_"`
Expected: only the `toggles.py` import.

- [x] **Step 2: Delete the modules and their tests, and drop the import**

- [x] **Step 3: Run the affected tests**

Run: `.venv/bin/pytest test_bifrost_toggles.py (since deleted with Bifrost) -v`
Expected: PASS — the toggle surface is untouched.

- [x] **Step 4: Commit**

```bash
git add -A mahavishnu/bifrost/cache_headers.py mahavishnu/bifrost/cache_eviction.py mahavishnu/bifrost/toggles.py tests/unit/test_bifrost_cache_headers.py tests/unit/test_bifrost_cache_eviction.py tests/integration/test_bifrost_cache_eviction_e2e.py tests/integration/test_bifrost_semantic_cache_e2e.py
git commit -m "refactor(bifrost): delete the semantic-cache modules"
```

______________________________________________________________________

### Task 9: Delete the control plane, the CLI surface and the config template

> **Status (2026-12-26): done.** Landed in `08879cace` (preservation fixture `31e25c24a`; stale gateway launchd templates removed in the integration commit). The 198-keyword fallback is preserved at `docs/fixtures/llm-routing-corpus/complexity-analyzer-config.json` with `tests/unit/test_complexity_analyzer_config.py`. The control plane, CLI module/sub-app and `config/bifrost/` are gone; shared credential helpers moved to `mahavishnu/core/gateway_auth.py`, and the production callers (`agno.py`, `cloud_worker.py`, `_probes.py`) were repointed. Step 1's "only tests remain" assumption was stale: no production import of `mahavishnu.bifrost` remains.

**Files:**

- Delete: `mahavishnu/bifrost/` (the remaining modules:
  `__init__.py`, `complexity_report.py`, `gateway.py`, `lifecycle.py`,
  `live_config.py`, `models.py`, `paths.py`, `policy.py`, `toggles.py`,
  `verify.py`)
- Delete: `mahavishnu/cli/bifrost_cli.py`
- Delete: `config/bifrost/README.md`, `config/bifrost/config.template.json`
- Modify: `mahavishnu/_main_cli.py` (drop the `bifrost` sub-app registration)
- Delete: the remaining `tests/unit/test_bifrost_*.py` and
  `tests/integration/test_bifrost_*.py`

**Interfaces:**

- Consumes: the harness descriptor's requirements — `models.py`'s
  `CC_MODEL_SLOTS` and the base-URL write move to Task 16 **before** this
  task runs.
- Produces: no `bifrost` sub-command on the CLI; no `mahavishnu/bifrost/`
  package.

**Order matters:** Task 16 (the harness descriptor) must land before this
task, because `mahavishnu/bifrost/models.py` is where the harness base-URL
and slot writes live today.

- [x] **Step 1: Move the harness descriptor out** (Task 16) and confirm the
  only remaining consumers of `mahavishnu/bifrost/` are the tests.

- [x] **Step 2: Delete the package, the CLI module, the config directory and
  the tests; drop the sub-app registration**

- [x] **Step 3: Run the suite**

Run: `.venv/bin/pytest tests/unit -q -x`
Expected: PASS.

- [x] **Step 4: Commit**

```bash
git add -A mahavishnu/bifrost mahavishnu/cli/bifrost_cli.py mahavishnu/_main_cli.py config/bifrost tests/
git commit -m "refactor(bifrost): delete the gateway control plane and its CLI surface"
```

______________________________________________________________________

### Task 10: Retire the gateway's launch agents

> **Status (2026-12-26): done.** Landed in `e0a543a59`. The repo hook and its unit test are deleted; `~/.claude/hooks/bifrost-anthropic-probe-guard.py` is gone and its single `PreToolUse` block was removed from `~/.claude/settings.json` (JSON validated); `launchctl list` reports 0 `ai.bifrost.gateway` jobs; `tests/unit/test_no_bifrost_config.py` has the probe-guard assertions (9 pass).

**Files:**

- Delete: `~/Library/LaunchAgents/ai.bifrost.gateway.plist` (done in Task 3)
- Delete: `~/.claude/hooks/bifrost-anthropic-probe-guard.py`
- Test: `tests/unit/test_no_bifrost_config.py` (extended)

**Interfaces:**

- Consumes: the launchd registry.

- Produces: no `ai.bifrost.gateway` job, and no orphan probe guard hook.

- [x] **Step 1: Extend the test to assert the probe guard is gone**

- [x] **Step 2: Delete the hook and confirm the job is unloaded**

Run: `launchctl list | grep -c ai.bifrost.gateway` → 0.

- [x] **Step 3: Run the test**

Run: `.venv/bin/pytest tests/unit/test_no_bifrost_config.py -v`
Expected: PASS.

- [x] **Step 4: Commit**

```bash
git add -A .claude/hooks/bifrost-anthropic-probe-guard.py tests/unit/test_no_bifrost_config.py
git commit -m "refactor(bifrost): retire the gateway's launch agents and probe guard"
```

______________________________________________________________________

### Task 11: Retire the Redis launchd job — Homebrew owns Redis now

> **Status (2026-12-19): done.** `60b7ba010`; Redis is `sh.brew.redis`, the Bifrost-era files are gone, and `tests/unit/test_redis_job_ownership.py` passes.

> **Rewritten 2026-12-05.** This task originally read "rename the Redis job
> and move it to plain Redis", with a new `ai.bodai.redis` launchd job and a
> `scripts/redis-stack.zsh` to write. That shape is superseded: the swap was
> completed against Homebrew's `redis` formula instead, so Redis is now the
> Homebrew service `sh.brew.redis` and there is no launchd job of ours to
> rename. What remains is deletion, not construction.

**Files:**

- Delete: `config/launchd/ai.bifrost.redis-stack.plist`
- Delete: `mahavishnu/launchd_templates/ai.bifrost.redis-stack.plist`
- Delete: `scripts/redis-stack-bifrost.zsh`
- Delete: `scripts/redis-stack-ctl` (drove the retired job, and targeted
  port 6380 — the old Bifrost cache instance)
- Delete: `config/bifrost/README.md` (its `redis-stack-ctl` section is dead;
  the rest of `config/bifrost/` is removed by Phase 2's gateway cleanup)
- Test: `tests/unit/test_redis_job_ownership.py`

**Interfaces:**

- Consumes: nothing — the job, the Stack binary and its launchd plist are
  already gone.
- Produces: **no launchd job of our own.** Redis is the Homebrew service
  `sh.brew.redis`, running **plain `redis-server` 8.12.1** (core only, no
  Stack modules) on 6379. State: `~/.local/state/bodai-redis/`. Config:
  `/usr/local/etc/redis.conf`, which Homebrew owns and `brew upgrade`
  preserves.

**Why plain Redis is safe:** every key on 6379 is a stream; no `FT.*` /
`JSON.*` / `TS.*` call exists in any fleet repo; the only RediSearch indexes
belonged to the dropped semantic cache. The three `Bifrost*` indexes went
with the Stack server rather than being dropped by hand — the RDB that
carried them was abandoned (Redis 8 refuses to load an RDB carrying AUX data
for an unknown module), and the node started fresh with no system of record
behind it.

**Two Redis-8 requirements that shaped the end state** (both in
`/usr/local/etc/redis.conf`):

- `cluster-enabled no`. Redis 8 refuses to start unless
  `cluster-bus-port-protected-mode` is off or `tls-cluster` is on, but that
  check is gated on `cluster_enabled` (`src/config.c`), so standalone
  satisfies it with no protection waived. `cluster-enabled yes` also had to
  go: the preserved RDB carried no cluster slot state, so a fresh
  `nodes.conf` would have left every key in an unserved slot.

- `appendonly no`. With `appendonly yes` Redis does not read `dump.rdb` at
  all (`src/server.c`: the RDB branch is only reached when
  `aof_state != AOF_ON`), which is how a restored RDB gets silently ignored
  and the node comes up empty.

- [x] **Step 1: Write the failing test**

```python
def test_redis_is_homebrew_owned_and_serves_plain_redis() -> None:
    """No Bifrost-named Redis job survives; the brew service serves plain Redis."""
    # assert no ai.bifrost.redis-stack job is loaded, that the brew service
    # is registered, that the running server reports no search/json/
    # timeseries modules, and that it binds to loopback only
```

- [x] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/unit/test_redis_job_ownership.py -v`
Expected: FAIL — the Bifrost-named job is still loaded.

- [x] **Step 3: Unload the job and delete the Bifrost-era files**

```bash
launchctl bootout "gui/$(id -u)/ai.bifrost.redis-stack"
rm ~/Library/LaunchAgents/ai.bifrost.redis-stack.plist
git rm config/launchd/ai.bifrost.redis-stack.plist \
       mahavishnu/launchd_templates/ai.bifrost.redis-stack.plist \
       scripts/redis-stack-bifrost.zsh scripts/redis-stack-ctl
```

Then `brew services start redis` and confirm the fleet's streams come back.

- [x] **Step 4: Run the test to verify it passes**

Run: `.venv/bin/pytest tests/unit/test_redis_job_ownership.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add -A config/launchd mahavishnu/launchd_templates scripts
git commit -m "refactor(redis): the fleet's Redis runs plain Redis under Homebrew, not a Bifrost-named job"
```

______________________________________________________________________

### Phase 3: The router

**Goal:** One routing decision, made by code the fleet owns.

**Tasks:** Task 12, Task 13, Task 14, Task 14a, Task 15.

#### Integration Contract

- **Triggered from**: `oneiric.routing.resolve(...)`, called by internal
  services in process.
- **Returns to / updates**: the resolved model id and the upstream provider,
  returned to the caller; the decision is logged.
- **Demonstrable by**: `pytest tests/routing/ -v` passes, and a service
  that calls the router in process resolves a `SIMPLE` prompt to
  `MiniMax-M3.1-Flash` without an HTTP hop.
- **Rollback signal**: a routing decision is logged with no resolved model,
  or a `MEDIUM` request comes back on a model the caller did not ask for.
- **Observability added**: an OTel span `routing.select` carrying the tier,
  the selected model, the classifier that answered (`jev` or `keyword`) and
  the confidence.
- **Fulfils**: `REQ-ROUTING-012`, `REQ-ROUTING-013`, `REQ-ROUTING-014`, `REQ-ROUTING-015`, `REQ-ROUTING-027`.

______________________________________________________________________

### Task 12: The routing package and its catalogue resolver

> **Status (2026-12-27): done.** Oneiric resolver landed in `af0b1fa`; its pinned resolver tests and `routing` extra merged via `35f91a5`; `tests/routing tests/adapters/llm/test_catalogue.py` passed (27).

**Files:**

- Create: `oneiric/routing/__init__.py` (extended)
- Create: `oneiric/routing/catalogue.py` (extended — `ProviderSpec`)
- Create: `oneiric/routing/resolver.py` (extended)
- Test: `oneiric/tests/routing/test_resolver.py` (extended)

**Interfaces:**

- Consumes: `load_catalogue()` from Task 7.

- Produces: `resolve_task_model(task: str, catalogue: Catalogue) -> str | None`
  (the category → model mapping, case-normalised), and
  `resolve_provider(model_id: str, surface: Surface) -> ProviderSpec` —
  `Surface` and `ProviderSpec` both come from Task 6.

- [x] **Step 1: Write the failing test**

```python
def test_task_model_resolves_through_the_catalogue() -> None:
    """A SIMPLE task must resolve to the concise model."""
    # assert resolve_task_model("simple", catalogue) == "MiniMax-M3.1-Flash"
```

- [x] **Step 2: Run it to verify it fails**

Run: `oneiric/.venv/bin/pytest tests/routing/test_resolver.py -k task -v`
Expected: FAIL — the function does not exist.

- [x] **Step 3: Implement the resolver functions**

- [x] **Step 4: Run the test to verify it passes**

Run: `oneiric/.venv/bin/pytest tests/routing/test_resolver.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add oneiric/routing/ oneiric/tests/routing/test_resolver.py
git commit -m "feat(oneiric): the routing package resolves tasks and providers from the catalogue"
```

______________________________________________________________________

### Task 13: The classifier — a decision model, with the keyword fallback

> **Status (2026-12-27): done.** Landed in Oneiric `1480e3f`: `Tier`, `TierDecision`, `JevClassifier` (lazy TypeSafe import), `KeywordClassifier` over the preserved 198-phrase table, and `classify_tier` fallback.

**Files:**

- Create: `oneiric/routing/classifier.py`
- Modify: `oneiric/pyproject.toml` (the `routing` extra)
- Test: `oneiric/tests/routing/test_classifier.py`

**Interfaces:**

- Consumes: `TYPESAFE_API_KEY` from `~/.config/secrets.env`.
- Produces:

```python
class Tier(StrEnum):
    SIMPLE = "SIMPLE"
    MEDIUM = "MEDIUM"
    COMPLEX = "COMPLEX"

class TierClassifier(Protocol):
    async def classify(self, prompt: str) -> TierDecision: ...

@dataclass(frozen=True)
class TierDecision:
    tier: Tier
    confidence: float
    source: Literal["jev", "keyword"]
```

`JevClassifier` uses `TypeSafeModel("jev-latest", provider="typesafe")` with
an `output_type` of `Literal["SIMPLE", "MEDIUM", "COMPLEX"]`; `KeywordClassifier`
matches the fleet's existing **198-keyword** fallback table. `classify_tier(prompt, classifier)` tries the decision model and **falls back to the keyword
classifier on any error**, recording `source="keyword"`.

> **The fallback table, precisely (corrected 2026-11-29).** The plan said
> "the fleet's existing 98-regex classifier". There is no such classifier.
> `config/bifrost/config.template.json` holds
> `governance.complexity_analyzer_config`, and it says:
>
> ```json
> "complexity_analyzer_config": {
>   "classifier": "decision",
>   "decision": {"model": "jev-latest", "provider": "typesafe", "timeout": "1.5s"},
>   "keywords": {
>     "complex_keywords": [64 entries],
>     "medium_keywords": [66 entries],
>     "simple_keywords": [68 entries]
>   }
> }
> ```
>
> So the fleet's classifier is **already a decision model** — the same
> `jev-latest`-over-typesafe shape this task designs — with a **198-keyword**
> phrase table as its fallback, not 98 compiled regexes. The entries are
> example phrases ("add a docstring to this function."), matched as text.
>
> Two consequences, both of which the old wording hid:
>
> - The fallback table's **only** source is that config template, and Task 9
>   deletes it in Phase 2 — before Task 13 writes the replacement in Phase
>   3\. The 198 keywords have to be preserved across that gap (a Phase 0
>   step), or the fallback is deleted along with its own source.
> - The decision-model shape is not new work to design; it is a shape the
>   fleet has already run. Task 13 ports it, with the fallback table
>   carried along.

> **Scope (amended 2026-12-19).** This classifier serves the in-process and
> proxy paths. `terminal-pax` does not consume it while the conditional
> exception in Task 14a stands; Task 14a's Step 0 decides whether it still
> does.

- [x] **Step 1: Write the failing test**

```python
async def test_classifier_falls_back_to_keyword_when_jev_errors() -> None:
    """A decision-model failure must not fail the request."""
    # stub the Jev classifier to raise, assert classify_tier() returns a
    # tier with source == "keyword"
```

- [x] **Step 2: Run it to verify it fails**

Run: `oneiric/.venv/bin/pytest tests/routing/test_classifier.py -v`
Expected: FAIL — the module does not exist.

- [x] **Step 3: Implement the classifier**

Use `pydantic_ai.models.decision.DecisionModelSettings` with
`decision_boolean_threshold` and `decision_route_threshold`; the tier
taxonomy is a `Literal` output type, which the Decisions protocol answers
as a distribution with a confidence. Import the decision model **lazily**,
so the module imports without the `typesafe` extra installed.

- [x] **Step 4: Run the test to verify it passes**

Run: `oneiric/.venv/bin/pytest tests/routing/test_classifier.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add oneiric/routing/classifier.py oneiric/pyproject.toml oneiric/tests/routing/test_classifier.py
git commit -m "feat(oneiric): classify request complexity with a decision model and a keyword fallback"
```

______________________________________________________________________

### Task 14: The tier policy — downward only

> **Status (2026-12-27): done.** Landed in Oneiric `1480e3f`: downward-only `tier_selector` keeps the caller model for MEDIUM/COMPLEX and returns the catalogue SIMPLE route.

**Files:**

- Create: `oneiric/routing/selector.py`
- Test: `oneiric/tests/routing/test_selector.py`

**Interfaces:**

- Consumes: `TierDecision` from Task 13, `Catalogue` from Task 7.
- Produces: `tier_selector(catalogue: Catalogue, classifier: TierClassifier) -> ModelSelector` — the callable Pydantic AI's `SelectModel` capability
  holds: `Callable[[ModelSelectionContext], ModelSelection]`. It returns the
  caller's model unchanged for `MEDIUM` and `COMPLEX`, and the concise model
  for `SIMPLE`.

```python
from pydantic_ai.capabilities import SelectModel

capability = SelectModel(selector=tier_selector(catalogue, classifier))
```

**The invariant, stated as a test:** the classifier can only *downgrade*.
It never upgrades a request and never overrides an explicit model choice.

> **Where `SelectModel` applies (amended 2026-12-19).** `SelectModel` runs
> before each model request step of an `Agent` the fleet runs in process
> (`pydantic_ai/capabilities/select_model.py`). `terminal-pax` has no such
> step: Mahavishnu picks one model and launches a subprocess. This selector
> is therefore not wired to `terminal-pax`; see Task 14a.

- [x] **Step 1: Write the failing test**

```python
async def test_selector_never_overrides_the_callers_model() -> None:
    """MEDIUM and COMPLEX must return the caller's model unchanged."""
    # build a ModelSelectionContext whose model is MiniMax-M4,
    # stub the classifier to answer MEDIUM, assert the selector returns
    # MiniMax-M4 -- not the concise model
```

- [x] **Step 2: Run it to verify it fails**

Run: `oneiric/.venv/bin/pytest tests/routing/test_selector.py -v`
Expected: FAIL — the module does not exist.

- [x] **Step 3: Implement the selector**

`ctx.model` is the caller's model; the selector reads `ctx.prompt`,
classifies it, and returns `ctx.model` for anything but `SIMPLE`.

- [x] **Step 4: Run the test to verify it passes**

Run: `oneiric/.venv/bin/pytest tests/routing/test_selector.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add oneiric/routing/selector.py oneiric/tests/routing/test_selector.py
git commit -m "feat(oneiric): the tier policy downgrades and never overrides the caller"
```

______________________________________________________________________

### Task 14a: `terminal-pax` keeps the deterministic resolver (conditional exception to decision rule 12)

> **Status (2026-12-27): done.** Step 0 re-confirmed **STILL VALID** by two independent read-only reviews (MiniMax-M3-Pro; `minimax:DeepSeek-Flash`, both served via the MiniMax platform because Anthropic and OpenAI credits were exhausted) and recorded against rule 12. Added `classify_task_scored` / `TaskClassification`; unmatched prompts (`top_score == 0`) now resolve through the catalogue `FALLBACK` route and log `source=keyword-unmatched` beside the resolved model. Focused tests: 65 passed; ruff and ty clean.

> **Status (added 2026-12-19).** The operator approved an exception to rule
> 12 of `docs/decisions/2026-11-27-native-llm-routing-service.md` (Jev
> primary, keywords as fallback) for `terminal-pax` only, **on the condition
> that a multi-agent review at implementation time finds it still valid**.
> The exception is not in force until Step 0 records that verdict.
>
> The basis is a three-reviewer read-only review on 2026-12-19 (Claude Opus,
> Claude Sonnet, and MiniMax-M4 working from verified excerpts). All three
> recommended keeping the deterministic resolver, for these reasons:
>
> - **No agent step.** Every `terminal-pax` path resolves once and spawns a
>   subprocess (`mahavishnu_pool.py:535-538`, `shell_backend.py:399-402`,
>   `worker_contract_tools.py:294`, `registry.py:308-311`), so `SelectModel`
>   has nothing to attach to. The spec concedes the same for the proxy path
>   (design:963-968).
> - **Different key spaces.** The resolver keys on Mahavishnu's
>   `TaskCategory` (`pax_launch.py:73`); Task 13 emits SIMPLE/MEDIUM/COMPLEX.
>   The mapping is an open schema decision (design:973-980), and Task 14's
>   "downgrade the caller's model" rule has no caller's model here: the
>   resolver runs only when no model was given (`pax_launch.py:41`).
> - **Egress and no evidence.** Jev is hosted, so every worker prompt would
>   leave the machine, which needs operator approval. The `typesafe` extra is
>   not declared (`pyproject.toml:395-397`). `docs/fixtures/llm-routing-corpus/`
>   holds routing decisions but no prompts or labels, so no accuracy
>   comparison exists.
>
> The reviewers' main argument against the exception is that rule 12 is the
> operator's recorded choice on accuracy grounds. They also found one real
> weakness: a prompt that matches no keyword classifies as `GENERAL`, which
> the catalogue routes to `MiniMax-M3.1-Flash`
> (`oneiric/settings/providers.yaml`, `task_routing.GENERAL`). A coding task
> can therefore silently get the concise model. Steps 1 to 3 fix that without
> Jev.

**Files:**

- Modify: `mahavishnu/core/model_routing.py` (expose the match score)
- Modify: `mahavishnu/workers/pax_launch.py` (`resolve_catalogue_pax_model`)
- Modify: `docs/decisions/2026-11-27-native-llm-routing-service.md` (record the
  exception, or its retirement, against rule 12)
- Test: `tests/unit/workers/test_pax_model_resolution.py`,
  `tests/unit/test_task_router.py`

**Interfaces:**

- Consumes: the catalogue from Task 7, `resolve_task_model` from Tasks 5-6.
- Produces: `classify_task_scored(prompt, context=None) -> TaskClassification`,
  a frozen dataclass of `category`, `top_score` and `margin` (top score minus
  the runner-up). `classify_task` keeps its signature and returns
  `classify_task_scored(...).category`, so no other caller changes.
  `PaxModelResolver` stays synchronous.

Step 0 is a gate: nothing below it runs until it records a verdict.

- [x] **Step 0: Re-confirm the exception with a multi-agent review**

Before any code, run a read-only review with at least two independent
reviewers on different providers. Ask each to re-check the three reasons
above against the code as it stands, and to answer one question: does the
exception still hold?

- **Still valid** (a majority, with no reviewer finding a factual error that
  removes a reason): record the exception against rule 12 in the decision
  record, citing the review, then continue with Step 1.
- **No longer valid** (for example, `terminal-pax` gained an in-process agent
  step, a labelled Pax prompt set shows Jev beating the keyword table, or the
  operator approved the egress): skip Steps 1 to 5 and mark this task
  superseded. `terminal-pax` then takes Task 13's classifier through a direct
  call in `resolve_catalogue_pax_model`, not through `SelectModel`. That path
  still needs the tier-to-`TaskCategory` mapping decision (design:973-980)
  and an async-capable resolver.

Either way, the verdict and the reviewers' names go into the decision record.

- [x] **Step 1: Write the failing tests**

```python
def test_unmatched_prompt_resolves_to_the_fallback_route() -> None:
    """A prompt with no keyword hit must not fall to the concise model."""
    # stub a catalogue whose FALLBACK route is MiniMax-M4 and GENERAL is
    # MiniMax-M3.1-Flash; assert resolve_catalogue_pax_model("tidy the
    # thing up") returns "minimax:MiniMax-M4"


def test_classify_task_scored_reports_the_margin() -> None:
    """The score that classify_task already computes is exposed, not recomputed."""
    # assert top_score == 0 for an unmatched prompt, and margin > 0 for a
    # prompt that matches one category only
```

- [x] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/unit/workers/test_pax_model_resolution.py tests/unit/test_task_router.py -v`
Expected: FAIL. `classify_task_scored` does not exist, and an unmatched
prompt resolves to `minimax:MiniMax-M3.1-Flash`.

- [x] **Step 3: Implement**

Add `classify_task_scored` from the scores `classify_task` already builds
(`model_routing.py:609-630`). In `resolve_catalogue_pax_model`, resolve an
unmatched prompt (`top_score == 0`) through the catalogue's `FALLBACK` route
instead of `GENERAL`, and log which path answered (`keyword` or
`keyword-unmatched`) beside the resolved model. Change no catalogue entry:
`GENERAL` keeps its route for every other consumer.

- [x] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/unit/workers/test_pax_model_resolution.py tests/unit/test_task_router.py tests/unit/workers/test_pax_launch.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add mahavishnu/core/model_routing.py mahavishnu/workers/pax_launch.py \
        docs/decisions/2026-11-27-native-llm-routing-service.md \
        tests/unit/workers/test_pax_model_resolution.py tests/unit/test_task_router.py
git commit -m "fix(workers): terminal-pax routes an unmatched prompt to the fallback model"
```

**Re-entry criteria for Jev on `terminal-pax`.** Revisit the exception when
all four exist: a labelled set of real `terminal-pax` prompts with correct
categories; a shadow run of Jev beside the keyword resolver, which records
both answers but never routes on Jev's (the 2026-10-14 spec's shadow-and-gate
method, `docs/specs/2026-10-14-decision-adapter-category-design.md`); the
tier-to-`TaskCategory` mapping decision; and the operator's approval of the
egress. The margin from Step 3 is then the natural trigger for a Jev call
only when the keyword table is unsure.

**Verification.** The gate in
`docs/decisions/2026-12-14-pax-only-worker-surfaces.md` applies unchanged:
one real Vishnu-pool read-only `terminal-pax` run records the
provider-qualified model string Pax received.

______________________________________________________________________

### Task 15: The provider chain — framework fallback plus the fleet's breaker

> **Status (2026-12-27): done.** Landed in Oneiric `1480e3f`: `provider_chain` composes `ModelFallback` with `CircuitBreaker`, exact chain `minimax-anthropic:MiniMax-M3` → `minimax-anthropic:MiniMax-M3.1-Flash` → `openai:gpt-6-luna`.

**Files:**

- Create: `oneiric/routing/chain.py`
- Modify: `oneiric/adapters/llm/fallback.py` (expose `CircuitBreaker`)
- Test: `oneiric/tests/routing/test_chain.py`

**Interfaces:**

- Consumes: `Catalogue.fallback_chain`, `oneiric.adapters.llm.fallback.CircuitBreaker`.
- Produces: `provider_chain(catalogue: Catalogue) -> ModelFallback` — the
  framework's fallback capability, composed with the fleet's breaker.

**The chain, exactly:** `minimax-anthropic:MiniMax-M3` →
`minimax-anthropic:MiniMax-M3.1-Flash` → `openai:gpt-6-luna`. It may not
reach for the chat-completions-only upstream from the Anthropic ingress.

**Compose, do not delete:** `ModelFallback` is *try-the-next-one-on-error*
and holds no state; the fleet's `CircuitBreaker` is *don't-call-this-one-for-now*
(closed → open after 5 failures → half-open probe after 60 s) and its state
survives between calls. Pydantic AI has no equivalent, so the breaker is
extracted and composed — not replaced.

- [x] **Step 1: Write the failing test**

```python
def test_chain_never_crosses_surfaces() -> None:
    """Every entry in the chain must serve the Anthropic ingress."""
    # assert no chain entry is the chat-completions-only upstream
```

- [x] **Step 2: Run it to verify it fails**

Run: `oneiric/.venv/bin/pytest tests/routing/test_chain.py -v`
Expected: FAIL — the module does not exist.

- [x] **Step 3: Implement the chain builder**

- [x] **Step 4: Run the test to verify it passes**

Run: `oneiric/.venv/bin/pytest tests/routing/test_chain.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add oneiric/routing/chain.py oneiric/adapters/llm/fallback.py oneiric/tests/routing/test_chain.py
git commit -m "feat(oneiric): compose the provider chain with the fleet's circuit breaker"
```

______________________________________________________________________

### Phase 4: The library path and the harness workers

**Goal:** The fleet gets the benefit with no new process, and Pax (with
Claude Code only as transitional protocol coverage) gets one configuration
authority.

**Tasks:** Task 16, Task 17, Task 18, Task 19.

#### Integration Contract

- **Triggered from**: `mahavishnu/harness/descriptors.py` (the harness
  descriptor) and the internal services' call sites.
- **Returns to / updates**: Pax's gateway/model configuration for the native
  gateway (resolve the exact file/keys against installed Pax and document
  them in Task 16; Task 17 passes `-m <model>` to `terminal-pax`), plus
  transitional `~/.claude/settings.json` only as protocol-regression support
  while `terminal-claude` remains; the routing decision, returned to the
  caller. No Qwen or other-harness settings writer is added.
- **Demonstrable by**: `pytest tests/unit/test_harness_descriptor.py -v`
  passes, and the `mahavishnu bifrost`-free CLI writes the Pax (or
  transitional Claude) config whose base URL points at the native gateway
  and whose model slots come from the catalogue.
- **Rollback signal**: a target config whose base URL points at a port with
  no listener.
- **Observability added**: a log line `routing.harness.configured` carrying
  the harness, the base URL and the three slot values.
- **Fulfils**: `REQ-ROUTING-016`, `REQ-ROUTING-017`, `REQ-ROUTING-018`, `REQ-ROUTING-025`, `REQ-ROUTING-026`.

______________________________________________________________________

### Task 16: The harness descriptor module

> **Status (2026-12-26): done.** Landed in `fe3f17882`. `mahavishnu/harness/descriptors.py` now owns `HarnessDescriptor`, `CC_MODEL_SLOTS`, `write_harness()` and the Pax `.env` descriptor factory; bifrost keeps a compatibility subclass until Task 9 deletes it. Installed Pax reads `OPENAI_BASE_URL`/`OPENAI_API_KEY` from the environment or `<launch_dir>/.env` (no model slots; `-m`/`PAX_MODEL`). The descriptor adds `settings_format` (`json-env` | `dotenv`). The Sonnet slot was aligned to `MiniMax-M3.1-Flash` on 2026-12-26 to match live settings/AGENTS.

**Files:**

- Create: `mahavishnu/harness/__init__.py`
- Create: `mahavishnu/harness/descriptors.py`
- Test: `tests/unit/test_harness_descriptor.py`

**Interfaces:**

- Consumes: the retired `mahavishnu/bifrost/models.py` — its
  `CC_MODEL_SLOTS` map, its `HarnessDescriptor` and its base-URL writer.
- Produces:

```python
@dataclass(frozen=True)
class HarnessDescriptor:
    label: str
    settings_path: Path
    base_url_key: str          # "ANTHROPIC_BASE_URL" | "OPENAI_BASE_URL"
    auth_token_key: str | None
    custom_headers_key: str | None
    model_slots: Mapping[str, str]

def write_harness(descriptor: HarnessDescriptor, base_url: str, token: str) -> None:
    """Write the base URL, the auth token and the model slots."""
```

**Forward scope is Pax only.** Before finalising the descriptor, verify how
installed Pax reads its gateway base URL, auth token and model setting.
Task 17 passes `-m <model>` to `terminal-pax`; add the explicit Pax
base-URL/token configuration path here rather than assuming Claude's
`ANTHROPIC_BASE_URL` + three slot model is sufficient. The CLI
`ANTHROPIC_DEFAULT_OPUS_MODEL` / `..._SONNET_MODEL` (`MiniMax-M3.1-Flash`) and
`..._HAIKU_MODEL` (`MiniMax-M3.1-Flash`) map remains only as transitional
Claude protocol-regression support while `terminal-claude` exists; do not
add a Qwen/Codex/other-harness descriptor.

- [x] **Step 1: Write the failing test**

```python
def test_descriptor_writes_base_url_and_slots(tmp_path: Path) -> None:
    """One module writes the base URL and the three model slots."""
    # call write_harness() against a temp settings file, assert the base
    # URL, the token and all three slots are present
```

- [x] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/unit/test_harness_descriptor.py -v`
Expected: FAIL — the module does not exist.

- [x] **Step 3: Move the descriptor out of `mahavishnu/bifrost/`**

- [x] **Step 4: Run the test to verify it passes**

Run: `.venv/bin/pytest tests/unit/test_harness_descriptor.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add mahavishnu/harness/ tests/unit/test_harness_descriptor.py
git commit -m "feat(harness): one module writes the base URL and the model slots"
```

______________________________________________________________________

### Task 17: `terminal-pax` receives a model; retire `terminal-clai` and `terminal-ipython`

> **Status (2026-12-27): done.** The opt-in `terminal-pax` path and retired `terminal-clai`/`terminal-ipython` rows landed on main 2026-12-16. The validated `pools.auto_spawn_worker_type` setting landed in `4621a53be` (default `terminal-shepherd`), and directly constructed pools now default to the catalogue resolver (`9822dccf`). Read-only canary 2026-12-27 on a temporary copy of the fleet profile (`run.permissions=read-only`, current policy plugin, executable `/Users/les/.local/bin/pydantic-ai-pax`, model `minimax:MiniMax-M3.1-Flash`, workspace `/Users/les/Projects/mahavishnu`): success via `demo terminal-pax` completed `DISPATCH-OK` (exit 0); forced invalid-model failure exited 1; 3s timeout exited 2; every path left no tmux worker or Pax process. Fleet policy plugin synced. The operator-local default in `~/.config/mahavishnu/local.yaml` is now `pools.auto_spawn_worker_type: terminal-pax` (server restart required to load).

**Files:**

- Modify: `mahavishnu/workers/registry.py`
- Modify: `mahavishnu/workers/contract/manager.py` (the `spawn()` model
  parameter — `DurableWorkerManager` is defined here, not in
  `mahavishnu/workers/manager.py`, whose nearest method is
  `spawn_workers()`)
- Modify: `mahavishnu/mcp/tools/worker_contract_tools.py` (direct launch),
  `mahavishnu/pools/mahavishnu_pool.py` (one-shot launch and result), and the
  worker factory, shell backend and terminal launch path as needed to carry
  the resolved model to the actual argv.
- Modify: `settings/mahavishnu.yaml` (shipped worker capability registry)
- Modify: `mahavishnu/core/config.py`, `mahavishnu/pools/manager.py` and `mahavishnu/mcp/tools/pool_tools.py` as needed to validate and apply the local default consistently.
- Remove `terminal-clai` and `terminal-ipython` from both registries and update their CLI, documentation and test references.
- Test: `tests/unit/test_worker_registry.py`, `tests/unit/test_core_config_worker_registry.py` and `tests/integration/test_pool_bootstrap_e2e.py`.

**Interfaces:**

- Consumes: a verified released Oneiric resolver for the model id. Oneiric
  0.40.0 in this checkout does not provide `oneiric.routing`; confirm the
  public API, catalogue and result type before adding a production import.
  An injected resolver is sufficient for the opt-in contract tests, not for
  a live fleet-route canary. Do not silently use Pax's saved model on failure.
- Produces: a `terminal-pax` registry entry whose command is
  `pydantic-ai-pax -p -m <model>` and whose `requires_tool` is **`"pydantic-ai-pax"`**;
  `DurableWorkerManager.spawn(..., model: str | None = None)` forwarding the
  model to the worker; `mahavishnu_launch_worker(model=...)` passing it
  through instead of echoing it back.

**Two hazards this task must not get wrong:**

- **`/bin/pax` is the BSD archive utility**, present on every macOS box, and
  `scripts/launch_mcp.py` *appends* `~/.local/bin` to PATH rather than
  prepending it. A worker gated on `requires_tool="pax"` would report READY
  on a machine with no Pax installed at all. The gate is
  `requires_tool="pydantic-ai-pax"`.

- **Pax has no `--permission-mode` flag.** Its vocabulary is
  `{full, auto, read-only}` and Pax 0.x (0.83.1 installed at refresh)
  defaults to `auto`. Verify the effective mode in the worker's launch
  context before dispatch; use `read-only` for the canary. Pax approval modes do not provide process
  isolation or restrict MCP writes; preserve the worker isolation and tool
  access boundaries. An unattended run must not depend on approval prompts.

- [x] **Step 1: Write the failing test**

```python
def test_terminal_pax_is_gated_on_the_pax_package() -> None:
    """The gate must not resolve to /bin/pax."""
    # Assert both the readiness gate and the launched command resolve the
    # coding CLI when the BSD archiver is first on PATH.
```

- [x] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/unit/test_worker_registry.py -k pax -v`
Expected: FAIL — there is no `terminal-pax` entry.

- [x] **Step 3: Add Pax and verify it before retiring the old workers**

Start with an opt-in `terminal-pax` entry in both registries. Use a test
executable and injected resolver to check direct MCP and pooled one-shot
launches. Assert actual argv, not the response echo: BSD `pax` first on
PATH, missing package executable, explicit versus resolved model, unusable
route, literal prompt/model arguments, correct worktree cwd, and unchanged
explicit `terminal-claude` behavior. In the pool result, carry the numeric
exit code already parsed by `ShellWorker`.

Before changing any default, run a read-only success and failure canary
against a dedicated Vishnu server and pool, not the running fleet. Verify
its service and tmux launch contexts use the intended executable, model,
effective permissions and least-privilege MCP scope. Assert observable
output, exit status, cleanup and return to idle. A Git worktree does not
replace Shepherd's process isolation; agree on the worker boundary before
cutover. This smoke test does not reopen the superseded Phase C paired
pilot or prove the native gateway cutover (Task 23).

After the smoke passes, set Vishnu's local default to `terminal-pax` via a
validated worker-type setting. Cover both SessionStart bootstrap and
empty-registry auto-spawn; leave explicitly named workers and running pools
unchanged. The previous implicit local pool worker is `shepherd`; verify
rollback to it, rejection of an invalid setting, and no effect on nonlocal
substrates. Keep the merge-review pool's explicit backend unchanged. Check active
launchers, configuration and consumers for both retired IDs and migrate any
remaining callers before removing `terminal-clai` and `terminal-ipython`
from both registries. Assert neither retired ID is offered or accepted for
new worker launches via CLI, pool MCP and direct durable MCP, including
when a stale local overlay still names them.

`terminal-ipython` is a bare REPL, not an agent, and the repository audit
found no production consumer of `worker:ipython`. Retire the Vishnu worker
entry, not IPython itself. Developers can still run IPython directly for
interactive debugging; Pax need not reproduce its REPL API.

- [x] **Step 4: Run the test to verify it passes**

Run: `.venv/bin/pytest tests/unit/test_worker_registry.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git diff --cached --check
git commit -m "feat(workers): adopt terminal-pax and retire clai and ipython workers"
```

______________________________________________________________________

### Task 18: Internal services call the router in process

> **Status (2026-12-27): done.** Session-Buddy's provider table is catalogue-backed
> (`58febd4b`), Crackerjack's fixer/table migration landed with component-adoption
> Phase 6 (`e9466189`), and Oneiric's `LLMSettings.default_provider` now heads the
> provider chain (`7a8a36e`; operator chose "make it live"). The remaining
> Mahavishnu model/provider literals were swept into catalogue-backed lookups
> (`32bd449ed`) and guarded by `tests/unit/test_model_literals.py` (`19f54a63a`).
> Focused suite: 198 passed + the guard.

**Files:**

- Modify: `session_buddy/llm_providers.py` (the provider table → the
  catalogue)
- Modify: `crackerjack/adapters/ai/unified.py` (the second provider table →
  the catalogue)
- Modify: `mahavishnu/core/model_routing.py` (the category → model path)
- Modify: `mahavishnu/engines/goal_team_factory.py`,
  `mahavishnu/engines/agno_teams/config.py`,
  `mahavishnu/engines/llamaindex_adapter_impl.py`,
  `mahavishnu/engines/agno_adapter_impl.py`,
  `mahavishnu/workers/cloud_worker.py`,
  `mahavishnu/workers/capabilities/_probes.py` (the in-code model and
  provider-URL literals → the catalogue)
- Test: `session_buddy/tests/unit/test_llm_providers.py`,
  `crackerjack/tests/adapters/ai/test_unified.py`
- Test: `mahavishnu/tests/unit/test_model_literals.py` (the fleet-wide
  guard)

**Interfaces:**

- Consumes: `oneiric.routing.resolve(...)`.
- Produces: no in-code provider table anywhere in the fleet. The two live
  ones are `session_buddy/llm_providers.py:533-568` and
  `crackerjack/adapters/ai/unified.py:21-46`, and **both name
  `MiniMax-M2.7`**, which the fleet has already retired from.
- Also produces: **no in-code model literal and no in-code provider URL** in
  production source outside the catalogue and the settings schema. The
  operator-facing truth lives in the **shipped catalogue** —
  `oneiric/settings/providers.yaml` (providers, models, `task_routing`,
  `reasoning_effort`), which is `settings/models.yaml` moved into the
  Oneiric package by Phase 1 (Task 4 creates it, Task 7 ships it in the
  wheel) — and in `settings/mahavishnu.yaml` (the
  provider chain order), and the fleet reads it — see Step 6 for the
  measured list of the sites this replaces. *(2026-11-29: this sentence
  said the truth "stays in `settings/models.yaml`", which contradicted
  Phase 1's move to the Oneiric package and the Outcome bullet above.)*

**The two halves of this task, and why they are one task.** Replacing two
provider *tables* is not the same as removing hard-coded models, and the
second is the one that actually breaks the operator's promise that editing a
YAML file changes a model. A provider table is a mapping; a hard-coded model
is a *default* — `model="MiniMax-M3"` in a dataclass field, a
`llm_model="qwen3-8b-q4_k_m"` fallback, a `base_url or "http://localhost:8081"`. Both are "the fleet knows a model id in Python",
and both have to go through the same catalogue. Fixing the tables and
leaving the defaults would leave the operator's change half-applied, which
is the failure mode `docs/plans/2026-11-05-config-that-nobody-reads.md` §4.3
already documents for the config knobs.

**Note on the sizing:** the task-category → model table produces a log line
and a concurrency-gate key in production, not a model choice — the dispatch
goes to a terminal worker, not an LLM API. Porting it is the cheapest part
of the migration and the least load-bearing; do it, but do not build the
dispatch path around it.

- [x] **Step 1: Write the failing test**

```python
def test_provider_table_comes_from_the_catalogue() -> None:
    """No in-code provider table may name a retired model."""
    # assert the module resolves providers through oneiric.routing and that
    # "MiniMax-M2.7" appears nowhere in the fleet's source
```

- [x] **Step 2: Run it to verify it fails**

Run: `session_buddy/.venv/bin/pytest tests/unit/test_llm_providers.py -v`
Expected: FAIL.

- [x] **Step 3: Replace the two tables with catalogue lookups**

- [x] **Step 4: Run the tests to verify they pass**

Run: `session_buddy/.venv/bin/pytest tests/unit/test_llm_providers.py -v` and
`crackerjack/.venv/bin/pytest tests/adapters/ai/test_unified.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git -C session-buddy add session_buddy/llm_providers.py tests/unit/test_llm_providers.py
git -C session-buddy commit -m "feat(llm): the provider table comes from the shared catalogue"
git -C crackerjack add crackerjack/adapters/ai/unified.py tests/adapters/ai/test_unified.py
git -C crackerjack commit -m "feat(ai): the provider table comes from the shared catalogue"
```

- [x] **Step 6: Sweep the remaining in-code model and provider literals**

Measured on 2026-11-28 with an AST scan over non-test `.py` across the
fleet, excluding the `.crackerjack/uv/cache/archive-v0` wheel archives and
`build/lib` trees — **both of which inflate a naive count** (the
surface-completion plan §4.16 records the same inflation for the lowercase
`bodai` repo: "an earlier count of 16,909 was inflated by a
`.crackerjack/uv/cache` tree of wheel archives").

Assignment-form model-id literals in production code:

| Repo | Count | Sites |
|---|---|---|
| mahavishnu | 5 | `bifrost/complexity_report.py:90`, `bifrost/verify.py:87`, `core/model_routing.py:273`, `engines/goal_team_factory.py:89`, `workers/cloud_worker.py:77` |
| crackerjack | 4 | `adapters/ai/unified.py:50`, `config/settings.py:118`, `config/settings.py:313`, `services/improvement_overseer.py:22` |
| session-buddy | 0 | its provider table is a dict literal, not an assignment — `session_buddy/llm_providers.py:533-568`, covered by Step 3 |
| oneiric | 0 | — |
| akosha | 0 | — |
| mcp-common | 0 | — |

The AST scan **undercounts**: it matches assignment targets named like a
model, so a call-site default such as `default="MiniMax-M3"` in a
constructor signature is invisible to it. Those are in the list below.

The **code-level** sites confirmed by reading:

> **M4 sweep landed 2026-12-06.** MiniMax-M4 shipped on 2026-12-03 and took
> the deep tier fleet-wide. The model-id literals below now read
> `MiniMax-M4`; the `MiniMax-M3` they named is the mid tier (Claude Code's
> sonnet slot), and `MiniMax-M3.1-Flash` stays the fast tier. The rows for
> `bifrost/verify.py` and `bifrost/complexity_report.py` keep their
> `MiniMax-M3` literal because Task 9 deletes them.

| Site | Literal | Kind |
|---|---|---|
| `mahavishnu/core/model_routing.py:274` | `DEFAULT_WORKER_MODEL = "MiniMax-M4"` | **the live routing module's own default** |
| `mahavishnu/workers/cloud_worker.py:81` | `model = "MiniMax-M4"` | worker default |
| `mahavishnu/engines/goal_team_factory.py:89` + 9 call sites | `model: str = "qwen3-8b-q4_k_m"` | dataclass default — the literal is the local Qwen id, not a MiniMax one; the earlier reading of it as `MiniMax-M3` was stale |
| `mahavishnu/engines/agno_teams/config.py:96` (+ `:76`, `:148`, `:155`, `:305`, `:316`, `:328`, `:346`) | `default="MiniMax-M4"` | CLI/field default |
| `mahavishnu/engines/llamaindex.py:514`, `:532`, `:1728` | `llm_model="qwen3-8b-q4_k_m"` | fallback model |
| `mahavishnu/engines/agno_adapter_impl.py:351` | `base_url or "http://localhost:8081"` | provider URL |
| `mahavishnu/workers/cloud_worker.py:42` | `MINIMAX_OPENAI_BASE_URL = "https://api.minimax.io/v1"` | module constant |
| `mahavishnu/workers/capabilities/_probes.py:235` | `"minimax": ("MINIMAX_API_KEY", "https://api.minimax.io/v1/models")` | provider table |
| `mahavishnu/cli/demo_cli.py:1491`, `:1495` | `https://api.minimax.io/v1` | demo literal |
| `mahavishnu/bifrost/complexity_report.py:90` | `CHEAP_MODEL = "MiniMax-M3.1-Flash"` | **deleted in Phase 2** |
| `mahavishnu/bifrost/verify.py:87` | `QWEN_ROUTE_MODEL = "MiniMax-M3"` | **deleted in Phase 2** |
| `mahavishnu/bifrost/toggles.py:50` | `"anthropic": "https://api.minimax.io/anthropic"` | **deleted in Phase 2** |
| `crackerjack/adapters/ai/unified.py:50` | `model = "MiniMax-M2.7"` | **Step 3** |
| `crackerjack/config/settings.py:118` | `llama_server_model = "qwen3.5"` | fallback model |
| `crackerjack/config/settings.py:313` | `model = "claude-sonnet-4-20250514"` | default |
| `crackerjack/services/improvement_overseer.py:22` | `DEFAULT_OVERSEER_MODEL = "MiniMax-M3-highspeed"` | **a name the provider rejects — see below** |

**One of these is a live defect, not a duplication.**
`crackerjack/services/improvement_overseer.py:22` defaults to
`MiniMax-M3-highspeed`. The MiniMax API does **not** expose that variant —
verified 2026-09-16, the model name is rejected with error **2013** — and
the repo's own `CLAUDE.md` records it. A default pointing at a model the
provider refuses is a failure with a traceback, not a silent one, so it is
the easiest of the twelve to find and the most embarrassing to leave.

Two of these are already-divergent copies, not merely duplicated:
`settings/agno_teams/*.yaml` ships `model: "MiniMax-M3"` for the same teams
that `mahavishnu/engines/agno_teams/config.py` declares with a *different*
model, and neither copy is the one in production
(`docs/plans/2026-11-05-config-that-nobody-reads.md` §4.3, row 4). The
sweep resolves that row rather than adding to it.

**The stale worktrees carry a different answer, which is the drift made
visible.** Three worktrees sit inside `.claude/` (the same three §4.7.1 of
the fleet-adoption plan warns about), and their
`engines/goal_team_factory.py:89` says `model = "qwen3-8b-q4_k_m"` where
the main tree says `model = "MiniMax-M3"`. The guard test in Step 8 must
exclude `.claude/worktrees/` for the same reason it excludes `build/lib`:
a stale copy is not a second source of truth, it is a snapshot of a
different past.

Each site becomes a catalogue lookup. Where the site is a **fallback for a
provider with no configured model**, the fallback moves into the catalogue's
own default — the catalogue is the one place a default is allowed to live.

- [x] **Step 7: Make `settings/models.yaml::default_provider` live, or
  delete it** (operator chose **make it live**; Oneiric `7a8a36e`.)

`settings/models.yaml:202` sets `default_provider: "minimax"`. It is
**parsed** into the settings model (`oneiric/adapters/llm/config.py:214`)
but **nothing selects on it** — `get_enabled_providers()` iterates
`fallback_chain` alone (`oneiric/adapters/llm/config.py:238`). This is the
same "looks live, is inert" class as the `bifrost.route_qwen_code` flag and
the `caller_quota` numbers in `docs/plans/2026-11-05-config-that-nobody-reads.md`
§4.2. Two options, and the choice is the operator's: make the chain honour
`default_provider` as the head of the chain, or delete the key. Do not
leave it as a key that changes nothing.

- [x] **Step 8: Add the fleet-wide guard test**

The Step 1 test guards one retired model name. This one guards the
*shape*, so the literals cannot grow back:

```python
# mahavishnu/tests/unit/test_model_literals.py
ALLOWED = {
    # the catalogue and the settings schema are allowed to name models
    "oneiric/routing/catalogue.py",
    "oneiric/adapters/llm/config.py",
    "mahavishnu/core/model_routing.py",
    "mahavishnu/core/config.py",
}

def test_no_in_code_model_literals() -> None:
    """A production module may not hard-code a model id or a provider URL.

    The operator's promise is that a model is changed in one YAML file.
    A literal in Python breaks that promise silently: the YAML is edited,
    the literal keeps winning, and nothing reports the disagreement.
    """
```

Scan production `.py` files, skip `tests/`, `docs/`, `examples/`, `scripts/`,
`build/`, `dist/`, `.crackerjack/` and `.claude/worktrees/`, plus the
allowlist, and fail on a string literal that matches a model-id shape
(`MiniMax-*`, `gpt-*`, `claude-*`, `qwen*`, `text-embedding-*`) or a
provider base URL, **outside** a docstring. The docstring exclusion
matters: the codebase documents its model ids heavily, and a guard that
fires on prose would be disabled within a week.

The `build/`, `dist/`, `.crackerjack/` and `.claude/worktrees/` exclusions
are not housekeeping — each of those trees was measured inflating a naive
count, and `.claude/worktrees/` in particular holds three **stale copies
with different answers**, which a guard that read them would report as a
disagreement that does not exist.

- [x] **Step 9: Run the guard and the affected suites**

Run: `.venv/bin/pytest tests/unit/test_model_literals.py -v`
Expected: FAIL on the Step 6 sites until they are swept; PASS afterwards.

Run: `.venv/bin/pytest tests/unit/test_task_router.py -v` and
`crackerjack/.venv/bin/pytest tests/adapters/ai/test_unified.py -v`
Expected: PASS.

- [x] **Step 10: Commit**

```bash
git add mahavishnu/engines mahavishnu/workers mahavishnu/cli \
  mahavishnu/tests/unit/test_model_literals.py settings/models.yaml
git commit -m "feat(routing): no in-code model literals; the YAML is the only source"
```

______________________________________________________________________

### Task 19: Session-Buddy's embedding leg gets one width declaration

> **Status (2026-12-27): done.** Fleet Standardisation landed the single width
> declaration at the operator-decided 1024 (`65b877f2`: `DEFAULT_EMBEDDING_DIM = 1024`, `EMBEDDING_DIM` and `OPENAI_EMBEDDING_DIM` bound to it) and deleted the
> gateway leg (`_try_openai_gateway`, the only `x-bf-vk` sender). Added the
> explicit equality assertion in Session-Buddy `818fb183` and verified
> `tests/unit/test_embedding_dim.py` (5 passed). The task's interim-768 premise
> is historical; the width number remains owned by Fleet Standardisation.

**Files:**

- Modify: `session_buddy/reflection/embeddings.py`
- Modify: `session_buddy/memory/embedding_dim.py`
- Test: `session_buddy/tests/unit/test_embedding_dim.py`

**Interfaces:**

- Consumes: the width declaration.
- Produces: one width constant, and a direct OpenAI path — the gateway leg
  (`_try_openai_gateway`, the only live `x-bf-vk` sender in the fleet) is
  deleted.

**The width conflict, and who owns the number:** the fleet standardisation
spine settles the fleet width at **1024** as a "do not reopen" operator
decision dated 2026-11-20, but it is `status: draft`, 2 of 126 checkboxes
done, and formally deferred until the green baseline measures green. The
routing service therefore owns the **declaration**, not the number: the
interim value is whatever the fleet is on today (768), and the spine's
1024 lands on top when it executes.

**The trap this task must not fall into:** `session_buddy/memory/embedding_dim.py:39`
holds `DEFAULT_EMBEDDING_DIM = 768` and
`session_buddy/reflection/embeddings.py:81` holds an **independent literal**
`OPENAI_EMBEDDING_DIM = 768`. Moving one makes every leg ineligible, the
chain returns `None`, and every write degrades to a NULL vector — silently.
Move both in one change and assert both.

- [x] **Step 1: Write the failing test**

```python
def test_both_width_declarations_read_the_same_value() -> None:
    """A check that reads only one constant is not a check."""
    # assert DEFAULT_EMBEDDING_DIM == OPENAI_EMBEDDING_DIM, and that a
    # single source declares the width
```

- [x] **Step 2: Run it to verify it fails**

Run: `session_buddy/.venv/bin/pytest tests/unit/test_embedding_dim.py -v`
Expected: FAIL — two independent literals. (The collapse had already landed
via Fleet Standardisation; the explicit equality assertion pins the result.)

- [x] **Step 3: Collapse the two literals into one declaration and delete
  the gateway leg**

- [x] **Step 4: Run the test to verify it passes**

Run: `session_buddy/.venv/bin/pytest tests/unit/test_embedding_dim.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git -C session-buddy add session_buddy/reflection/embeddings.py session_buddy/memory/embedding_dim.py tests/unit/test_embedding_dim.py
git -C session-buddy commit -m "refactor(embeddings): one width declaration, and the direct path replaces the gateway leg"
```

Verified 2026-12-27 in Session-Buddy `818fb183`.

______________________________________________________________________

### Phase 5: The gateway, the cutover, and the last deletion

**Goal:** A gateway that behaves exactly like the provider's own API, and
the retired gateway's process gone for good.

**Tasks:** Task 20, Task 21, Task 22, Task 23.

#### Integration Contract

- **Triggered from**: `launchd` job `ai.bodai.gateway`; the harness's base
  URL; `mahavishnu bifrost` CLI.
- **Returns to / updates**: the harness's `ANTHROPIC_BASE_URL` and
  `OPENAI_BASE_URL`, pointed at the native gateway; the gateway's own
  routing decisions, logged and spanned.
- **Demonstrable by**: the corpus replay passes — every captured request
  produces a response with equal semantics — and a live Claude Code session
  exercises a tool call against the native gateway.
- **Rollback signal**: the replay comparison reports any semantic
  difference, or the gateway's `/health` reports degraded.
- **Observability added**: an OTel span per proxied request carrying the
  upstream, the model, the status and the latency; a `routing.gateway.request`
  metric per upstream.
- **Fulfils**: `REQ-ROUTING-019`, `REQ-ROUTING-020`, `REQ-ROUTING-021`, `REQ-ROUTING-022`, `REQ-ROUTING-023`, `REQ-ROUTING-024`.

______________________________________________________________________

### Task 20: The gateway process, supervised and healthy

> **Status (2026-12-27): done.** Landed in Oneiric `81dd5a9`:
> `oneiric/gateway/{auth,surfaces,server}.py`, `oneiric/cli/gateway.py`, and
> the registered `oneiric gateway serve --port 8473` command. `GET /health`
> reports configured upstreams, and `verify_token` reads
> `ONEIRIC_GATEWAY_TOKEN` from the environment or `~/.config/secrets.env`.
> 7 gateway tests passed. Launchd installation is operator-side at cutover;
> no plist path is specified by this task.

**Files:**

- Create: `oneiric/gateway/__init__.py`
- Create: `oneiric/gateway/server.py`
- Create: `oneiric/gateway/auth.py`
- Create: `oneiric/gateway/surfaces.py`
- Create: `oneiric/cli/gateway.py`
- Modify: `oneiric/cli/__init__.py`
- Test: `oneiric/tests/gateway/test_server.py`

**Interfaces:**

- Consumes: `oneiric.routing` for the resolution.
- Produces: `oneiric gateway serve --port <port>` — a **transparent proxy**
  that forwards bytes; `GET /health` returning `{"status": "ok", "upstreams": [...]}`; `oneiric/gateway/auth.py`'s
  `verify_token(request) -> bool` reading a static token from
  `~/.config/secrets.env`.

**The port is a new one — 8473 — not 8471.** The corpus replay and a live
A/B both need the native gateway and the retired gateway's behaviour
available at the same time. (The retired gateway's process is already
stopped, so the port is free, but the corpus replay compares against the
*captured* pairs, which needs the native gateway to stand alone — and
taking 8471 would make a rollback ambiguous.)

- [x] **Step 1: Write the failing test**

```python
def test_health_reports_the_upstreams_it_can_serve() -> None:
    """A health endpoint that says nothing is not a health endpoint."""
    # start the app, GET /health, assert the payload names the surfaces
    # and their upstreams
```

- [x] **Step 2: Run it to verify it fails**

Run: `oneiric/.venv/bin/pytest tests/gateway/test_server.py -v`
Expected: FAIL — the module does not exist.

- [x] **Step 3: Implement the server, the surfaces and the CLI**

The surfaces are exactly:

| Surface | Base URL | Upstream path |
|---|---|---|
| Anthropic-native (`Surface.ANTHROPIC`) | `http://127.0.0.1:<port>/anthropic` | `/anthropic/v1/messages` |
| OpenAI-compatible (`Surface.OPENAI`) | `http://127.0.0.1:<port>/v1` | `/v1/chat/completions` |

`oneiric/gateway/surfaces.py` maps HTTP paths onto the `Surface` enum from
Task 6; it does not define its own.

- [x] **Step 4: Run the test to verify it passes**

Run: `oneiric/.venv/bin/pytest tests/gateway/test_server.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add oneiric/gateway/ oneiric/cli/gateway.py oneiric/cli/__init__.py oneiric/tests/gateway/test_server.py
git commit -m "feat(oneiric): the gateway process serves both surfaces and reports health"
```

______________________________________________________________________

### Task 21: The Anthropic surface, including count_tokens

> **Status (2026-12-27): done.** Landed in Oneiric `2693a1e`: explicit
> `/anthropic/v1/messages` and `/anthropic/v1/messages/count_tokens` routes
> mapped onto `Surface.ANTHROPIC`, provider selection pinned to the
> Anthropic-native upstream, and no idle read timeout. 4 Anthropic surface
> tests and 11 gateway tests passed.

**Files:**

- Modify: `oneiric/gateway/surfaces.py`
- Modify: `oneiric/gateway/server.py`
- Test: `oneiric/tests/gateway/test_anthropic_surface.py`

**Interfaces:**

- Consumes: the catalogue's provider selection.
- Produces: routes `POST /anthropic/v1/messages` (streaming and not) and
  `POST /anthropic/v1/messages/count_tokens`.

**`count_tokens` is the one most likely to be forgotten** — Claude Code calls
it, and a gateway that 404s it fails the session in a way that looks like a
provider problem rather than a routing problem.

**Two constraints this task must satisfy:**

- **The Anthropic surface must reach the Anthropic-native upstream.** The
  two upstreams are *not* interchangeable: the Anthropic-native one returns
  genuine Anthropic responses with signed thinking blocks, and the
  chat-completions one returns reasoning inline in the assistant text. A
  client on this surface that reaches the wrong upstream loses signed
  thinking blocks.

- **No idle window may turn a slow upstream into a failed request.** The
  retired gateway failed 5.0% of requests this way (§4.2), with failing
  requests averaging ten times longer than successful ones. The proxy must
  wait.

- [x] **Step 1: Write the failing test**

```python
async def test_count_tokens_is_served() -> None:
    """Claude Code calls count_tokens; a 404 fails the session."""
    # POST /anthropic/v1/messages/count_tokens, assert a 200 and a token count
```

- [x] **Step 2: Run it to verify it fails**

Run: `oneiric/.venv/bin/pytest tests/gateway/test_anthropic_surface.py -v`
Expected: FAIL — the route does not exist.

- [x] **Step 3: Implement the routes and the provider selection**

- [x] **Step 4: Run the test to verify it passes**

Run: `oneiric/.venv/bin/pytest tests/gateway/test_anthropic_surface.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add oneiric/gateway/ oneiric/tests/gateway/test_anthropic_surface.py
git commit -m "feat(gateway): the Anthropic surface, including count_tokens"
```

______________________________________________________________________

### Task 22: The OpenAI surface, and the corpus replay

> **Status (2026-12-27): done.** Landed in Oneiric `c2a1e1b`
> (`oneiric/gateway/replay.py`, `tests/gateway/test_corpus_replay.py`) and
> Mahavishnu `c858cd8ab` (`scripts/replay_corpus.py`):
> `/v1/chat/completions`, semantic replay comparison normalising request and
> message ids/timestamps while preserving content blocks, tool ids,
> `stop_reason` and usage, and the `--corpus --gateway` CLI. 15 gateway tests
> passed.

**Files:**

- Modify: `oneiric/gateway/server.py`
- Create: `oneiric/tests/gateway/test_corpus_replay.py`
- Create: `scripts/replay_corpus.py`

**Interfaces:**

- Consumes: the captured corpus from Task 2.
- Produces: `POST /v1/chat/completions` (streaming and not);
  `replay_corpus.py --corpus <dir> --gateway <url>` comparing every captured
  pair.

**The comparison is byte-and-semantics equality on the response**, not
"a 200 came back": the same content blocks in the same order, the same tool
ids, the same `stop_reason`, and the same usage fields.

- [x] **Step 1: Write the failing test**

```python
async def test_replay_matches_the_captured_semantics() -> None:
    """A mapping bug breaks the harness, not a unit test."""
    # replay the captured pairs against the gateway and assert the
    # comparison reports zero differences
```

- [x] **Step 2: Run it to verify it fails**

Run: `oneiric/.venv/bin/pytest tests/gateway/test_corpus_replay.py -v`
Expected: FAIL — the route does not exist.

- [x] **Step 3: Implement the OpenAI surface and the replay comparison**

The comparison must normalise the fields that legitimately differ (request
id, timestamp) and compare everything else exactly.

- [x] **Step 4: Run the test to verify it passes**

Run: `oneiric/.venv/bin/pytest tests/gateway/test_corpus_replay.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add oneiric/gateway/server.py oneiric/tests/gateway/test_corpus_replay.py scripts/replay_corpus.py
git commit -m "feat(gateway): the OpenAI surface, and the corpus replay proves the semantics"
```

______________________________________________________________________

### Task 23: The cutover, and the last deletion

> **Status (2026-12-27): done.** The retired Oneiric adapter is deleted (`037db3f`),
> Mahavishnu callers are migrated (`14b1a0be5`), Session-Buddy residual lookups
> are removed (`2063f718`), and Crackerjack's fixer/provider table was migrated
> with Phase 6 (`e9466189`). The harness descriptor now exposes the native gateway
> origin (`http://127.0.0.1:8473`) and the Task 23 tests cover gateway and rollback
> base URLs (`32bd449ed`). Live acceptance in a fresh temporary worktree: the
> native gateway resolved `DeepSeek-Flash` to `minimax-openai`
> (`https://api.minimax.io/v1`), Pax (`openai-chat:DeepSeek-Flash`) answered
> `pong` through the gateway on `127.0.0.1:8473`, and the direct-provider rollback
> profile also answered `pong`. Operator personal config was not modified.

**Pax acceptance:** From a fresh external worktree, use the configured
Pax gateway model to get a real response and correlate it with the native
service's routing record for the selected provider/model. Then restore the
known direct-provider profile and verify it answers. Transitional Claude
Code remains protocol regression coverage only while `terminal-claude`
exists; it is not a forward target or evidence of Pax cutover. A3 owns
operator setup and Kit recall; Task 17 owns the worker launch contract.

**Files:**

- Modify: `mahavishnu/harness/descriptors.py` (the base URL → the native
  gateway)
- Delete: `~/Library/LaunchAgents/ai.bifrost.gateway.plist` (done in Task 3)
- Test: `tests/unit/test_harness_descriptor.py` (extended)

**Interfaces:**

- Consumes: the native gateway's URL and token.

- Produces: Pax's configuration (and transitional Claude settings if
  retained) pointing at the native gateway; the retired gateway's process
  and launch agent gone for good.

- [x] **Step 1: Write the failing test**

```python
def test_harness_points_at_the_native_gateway() -> None:
    """The harness must not point at a port with no listener."""
    # write the descriptor against a temp settings file and assert the
    # base URL is the native gateway's
```

- [x] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/unit/test_harness_descriptor.py -v`
Expected: FAIL — the descriptor still points at the retired gateway.

- [x] **Step 3: Re-point the harness and confirm the rollback path**

The rollback is a one-line change of the harness's base URL back to
`https://api.minimax.io/anthropic` — the state the fleet is in today, and
a working configuration.

- [x] **Step 4: Run the test to verify it passes**

Run: `.venv/bin/pytest tests/unit/test_harness_descriptor.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add mahavishnu/harness/descriptors.py tests/unit/test_harness_descriptor.py
git commit -m "feat(harness): point the harnesses at the native gateway"
```

______________________________________________________________________

## 6. Required Code Changes

**Oneiric — created**

- `oneiric/routing/__init__.py` — `load_catalogue()`
- `oneiric/routing/catalogue.py` — `ProviderSpec`, `Catalogue`, `AliasMap`
- `oneiric/routing/resolver.py` — `resolve_model_id`, `resolve_task_model`, `resolve_provider`
- `oneiric/routing/classifier.py` — `Tier`, `TierDecision`, `TierClassifier`, `JevClassifier`, `KeywordClassifier` (the 198-keyword fallback table, carried from `config/bifrost/config.template.json`)
- `oneiric/routing/selector.py` — `tier_selector()`
- `oneiric/routing/chain.py` — `provider_chain()`
- `oneiric/gateway/{__init__,server,auth,surfaces}.py`
- `oneiric/cli/gateway.py`
- `oneiric/settings/providers.yaml`
- `oneiric/tests/routing/`, `oneiric/tests/gateway/`

**Oneiric — modified**

- `oneiric/adapters/llm/config.py` — `ProviderConfig` fields, case-normalised `task_routing`; drop the `"bifrost"` entry
- `oneiric/adapters/llm/fallback.py` — expose `CircuitBreaker`
- `oneiric/cli/__init__.py` — register the `gateway` sub-app
- `oneiric/pyproject.toml` — `artifacts`, the `routing` extra

**Oneiric — deleted** (added 2026-11-29 — the sibling repo's registered
gateway adapter, which the original scope did not reach)

- `oneiric/adapters/llm/bifrost.py` — `BifrostLLMRouter`, `BifrostLLMSettings`,
  `RouteKind`, `get_router`
- `oneiric/adapters/bootstrap.py:57` — the `from .llm.bifrost import BifrostLLMRouter` registration
- `oneiric/adapters/llm/__init__.py` — the four lazy-export entries
  (`BifrostLLMRouter`, `BifrostLLMSettings`, `RouteKind`, `get_router`)

**Mahavishnu — created**

- `mahavishnu/harness/{__init__,descriptors}.py`
- `scripts/extract_routing_corpus.py`, `scripts/record_llm_corpus.py`, `scripts/replay_corpus.py`
- `scripts/redis-stack.zsh`
- `tests/unit/test_{routing_corpus,recording_proxy,no_bifrost_config,harness_descriptor,redis_job_ownership}.py`

**Mahavishnu — modified**

- `mahavishnu/workers/registry.py` and `settings/mahavishnu.yaml` — `terminal-pax` in; `terminal-clai` and `terminal-ipython` out after verification
- `mahavishnu/workers/contract/manager.py` — `DurableWorkerManager.spawn(model=...)`
- `mahavishnu/terminal/manager.py` — the model-id branch
- `mahavishnu/workers/__init__.py` — lazy `shepherd_backend` import
- `mahavishnu/core/model_routing.py` — the category → model path
- `scripts/regenerate_plan_index.py` — done

**Mahavishnu — modified by the Bifrost teardown** (added 2026-11-29 — the
five modules that import from `mahavishnu/bifrost/`, the health probe, and
the two settings files; each breaks at import time, or serves a dead
reference, if it is not rewritten in the same change that deletes the
package)

- `mahavishnu/pools/pi_pool.py` — `from ..bifrost.gateway import load_secrets_env`, `from ..bifrost.models import VIRTUAL_KEY_ENV`
- `mahavishnu/engines/agno_adapter_impl.py` — `from ..bifrost.cache_headers import ...`, `from ..bifrost.models import VIRTUAL_KEY_ENV`
- `mahavishnu/workers/cloud_worker.py` — `from ..bifrost.cache_headers import ...`
- `mahavishnu/workers/capabilities/_probes.py` — `from mahavishnu.bifrost.models import VIRTUAL_KEY_ENV, VIRTUAL_KEY_HEADER`, `from mahavishnu.bifrost.paths import DEFAULT_BIFROST_PORT`
- `mahavishnu/_main_cli.py` — drop `from .cli.bifrost_cli import bifrost_app`
  and its `add_typer(..., name="bifrost")`
- `mahavishnu/core/health.py` — remove `_probe_bifrost_state` and the
  `HealthResponse.bifrost` field
- `settings/mahavishnu.yaml` — remove the live `bifrost:` block (line 111)
- `settings/models.yaml` — the unread `default_provider` / `fallback_chain`
  keys (REQ-ROUTING-026)

**Mahavishnu — deleted**

- `mahavishnu/bifrost/` (all 12 modules), `mahavishnu/cli/bifrost_cli.py`,
  `config/bifrost/`, `.claude/hooks/bifrost-anthropic-probe-guard.py`,
  22 `test_bifrost_*.py` files

**Session-Buddy — modified**: `session_buddy/llm_providers.py`,
`session_buddy/reflection/embeddings.py`, `session_buddy/memory/embedding_dim.py`

**Crackerjack — modified**: `crackerjack/adapters/ai/unified.py`

**Outside the repos**: `~/.claude/scripts/mcp-launchd/mcp-ctl.sh` (done),
`~/Library/LaunchAgents/ai.bodai.redis.plist` (new),
`~/Library/LaunchAgents/com.mcp.*.plist` (regenerated).

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `pytest tests/unit -k "not bifrost"` | Passes with the gateway gone | Phase 2 exit criteria |
| `pytest oneiric/tests/routing/ -v` | Catalogue, classifier, selector and chain pass | Phase 3 exit criteria |
| `pytest oneiric/tests/gateway/ -v` | Both surfaces serve, and the corpus replay reports zero differences | Phase 5 exit criteria |
| `python scripts/audit_requirements.py` | Exits 0; every declared ID is either implemented or in a closed plan | Phase-wide |
| `pytest tests/unit/test_model_literals.py -v` | No production module names a model id or a provider base URL | Phase 4 exit criteria |
| `python scripts/regenerate_plan_index.py` | The index lists this plan and the gateway's plans as historical | Repo hygiene |
| `python scripts/audit_orphans.py` | No newly orphaned symbols | Repo hygiene |
| `grep -ri bifrost mahavishnu/ tests/ config/` | No hits | Phase 2 exit criteria |
| `launchctl list \| grep -c ai.bifrost` | 0 | Phase 2 exit criteria |
| `crackerjack run -v` | The merge gate passes | The merge gate |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| **Oneiric's release and the consumer pin bumps are the critical path** | High | Oneiric is installed non-editably into dependent venvs, so a new Oneiric feature reaches session-buddy and crackerjack only by release plus a pin bump — and the pin bump is the operator's call, not this plan's. Sequence the release early and do not assume the feature is live until the bump lands. |
| **The gateway's idle window recreates the retired gateway's failure** | Medium | §4.2 measured it at 5.0% of requests, on the long ones. Task 21's acceptance criterion is explicit: a slow upstream must wait, not fail. |
| **A mapping bug in Anthropic content blocks breaks the harness** | Medium | The corpus replay is the gate, and it compares content blocks, tool ids, `stop_reason` and usage — not a status code. |
| **`count_tokens` is forgotten** | Medium | It has its own test in Task 21. |
| **`/bin/pax` shadows the real Pax** | Medium | The gate is `requires_tool="pydantic-ai-pax"`, and Task 17 has a test that asserts it. |
| **Pax's default permission mode is `full`** | Medium | Set the permission mode explicitly before any pilot that executes tools. It has no `--permission-mode` flag — the route is a project `.clai/settings.json`. |
| **The decision model costs one wire request on the critical path** | Medium | Budget it. The keyword table is the fallback, and it is the path a Jev outage degrades to. |
| **The 768/1024 width conflict lands in the middle of this work** | Medium | Task 19 owns the *declaration*, not the number. The spine's 1024 lands on top when it executes; nothing here has to change the number. |
| **Two live in-code provider tables still name a retired model** | Medium | Task 18 deletes both and asserts `MiniMax-M2.7` appears nowhere in the fleet's source. |
| **In-code model *defaults* survive the table sweep, so an operator's YAML edit is silently overridden** | **High** | Task 18 Steps 6–8 sweep the measured literal sites, make `default_provider` live or delete it, and add a fleet-wide guard test that fails when a production module names a model id or provider URL. This is the half of the task that a "two tables" reading would have missed. |
| **The optional `shepherd-ai` dependency keeps breaking the CLI** | Medium | Task 9's fix — a lazy import in `workers/__init__.py` — makes the group genuinely optional again. |
| **The gateway binds a port that collides** | Low | 8473 is unused; confirm with `lsof` before binding. |
| **Redundant work with the sibling plan** | Low | The boundary is the routing service. Code mode, compaction and the Pax decision are the sibling plan's phases A–E. |

## 9. Decision Rule

This plan is done when:

1. No file in the fleet's request path mentions the retired gateway, and no
   service's environment declares a `ONEIRIC_BIFROST_*` key.
2. One catalogue answers "which model, from which provider" for every
   caller, internal and external alike.
3. A `SIMPLE` request is served by the concise model and a `MEDIUM` request
   keeps the caller's model — proven by test, not by inspection.
4. The corpus replay reports zero semantic differences, and a live Claude
   Code session completes a tool call against the native gateway.
5. The Redis instance the fleet depends on runs under a fleet-owned name on a
   build the fleet uses.

Reopening a settled decision — the classifier's provider, the deployment
shape, the deletion staging — requires an operator decision, not a new
argument.

## 10. Related documents

- `docs/specs/2026-11-27-native-llm-routing-service-design.md` — the design
  this plan implements.
- `docs/analysis/2026-11-27-native-llm-routing-evaluation.md` — the research
  record behind the design.
- `docs/decisions/2026-11-27-native-llm-routing-service.md` — the thirteen
  scope decisions.
- `docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md` — the sibling
  plan: the adoption surfaces this one does not cover.
- `docs/plans/2026-11-19-fleet-standardisation.md` — the fleet embedding
  width, which owns the number this plan only declares.
