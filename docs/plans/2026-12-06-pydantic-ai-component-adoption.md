---
status: partial
role: implementation
kind: plan
date: 2026-12-06
last_reviewed: 2026-12-28
superseded_by:
blocks_on: []
topic: pydantic-ai-adoption
title: "Pydantic AI in the components: typed extraction, the legacy provider deletion, and the Oneiric seams adoption needs"
related:
  - docs/decisions/2026-12-06-pydantic-ai-posture.md
  - docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md
  - docs/plans/2026-11-19-fleet-standardisation.md
  - docs/plans/2026-11-28-native-llm-routing-service-implementation.md
authorization: authorized
---

# Pydantic AI in the components: typed extraction, the legacy provider deletion, and the Oneiric seams adoption needs

**Date:** 2026-12-06
**Status:** active. The operator set this status on 6 December 2026, after
the decision record it implements became active and the four choices that
record left open were answered: the floor is `~=2.79`, Phase 4 deletes
`base.py` and `security.py` with the providers, Phase 6 deletes the fixer,
and each requirement id is minted with its phase. Phases 1, 2, 4 and 6 wait
on nothing; starting one is the operator's word.

> **Operator decision 2026-12-24.** Authorization granted
> (`authorization: authorized`): Phases 1, 2, 4 and 6 may start; Phase 3
> remains gated on Phase 2's finding, and Phase 5 on its first consumer.
> Re-evaluate each phase's framing against the 2026-12-19 Pax-only focus
> decision before starting.

**Spec:** `docs/decisions/2026-12-06-pydantic-ai-posture.md`. This plan argues
from it; an executor reads both.

> **2026-12-19 — Pax-only focus.** `docs/decisions/2026-12-19-pydantic-ai-pax-only-focus.md`
> supersedes the 2026-12-06 posture for future work (Agno is no longer a
> standing target). Re-evaluate each phase's framing against the Pax-only
> decision before starting; the `blocks_on` entry remains the posture
> record the plan argues from.

**Goal:** the fleet's first Pydantic AI code outside mahavishnu lands where it
removes a silent failure, the record stops contradicting the tree, and the
Oneiric seams a bridge or a tool loop would need exist with an owner.

**Architecture:** three repositories change, none of them mahavishnu's
runtime, and mahavishnu's only change is one dependency clause in its `ai`
group, which the operator owns. Session-Buddy gets one `Agent` with a typed
output in place of a three-provider cascade that does not route and swallows
every failure, and
loses a legacy provider package nothing instantiates. Crackerjack decides
whether its AI fixer is worth keeping, without touching the provider table its
CLI needs. Oneiric gets additive changes that import no Pydantic AI, because
ADR 0001 Rule 2 forbids harness SDK imports in the import graph of any code
path reachable from its public surface. Mahavishnu's own Pydantic AI work
stays in the umbrella plan
(`docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md`), which
this plan reconciles in Phase 1 and references everywhere else. The Pax
decision's rule 6 says bounded edits belong inside the plan that owns them,
which is why Phase 1 exists and why it is the only phase that touches the
umbrella plan; the other five are new cross-repo work with no carrier.

**Tech stack:** `pydantic-ai-slim~=2.79`, the fleet's floor;
`pydantic_ai.Agent`; `pydantic_ai.capabilities.ModelFallback` and
`pydantic_ai.capabilities.RetryOnModelErrors`; `pydantic_ai.UsageLimits`;
`pydantic_ai.models.test.TestModel` and
`pydantic_ai.models.function.FunctionModel` for offline tests. Python 3.14 in
every repository.

## Global constraints

- Python 3.14: `requires-python = ">=3.14"` in session-buddy, crackerjack and
  akosha.
- One fleet floor for `pydantic-ai-slim`: `~=2.79`, chosen by the operator on
  6 December 2026 (decision record rule 3) and written into each repository
  that takes it. Mahavishnu's `ai` group used to declare `>=2.55.0` with a
  lock at 2.77.0, below the floor; changing that clause and moving the lock
  were the operator's, not a phase's, and the operator moved them on
  2026-12-09. The clause now reads `~=2.79` (`pyproject.toml:392`) and the
  lock resolves 2.80.0 (`uv.lock:4942-4943`). **The clause and the lock
  landed in the same change** — a clause at `~=2.79` with a lock at 2.77.0
  makes `uv lock` and `uv sync` fail — and the lock took 2.80.0 by carving
  both packages of the resolution's closure out of the repository's
  seven-day dependency cooldown, seven days before that cooldown would have
  admitted the release. The decision record names the fastmcp downgrade the
  `mcp` extra's cap carries — it reaches every install, because uv resolves
  one version per package for the whole lock — and the `authlib` 1.9.11 that
  downgrade adds to the production closure, because both are costs the
  operator took knowingly. Nothing enforces agreement between repositories,
  which is why the floor is written once and by hand.
- No Pydantic AI or harness import in any code path reachable from Oneiric's
  public surface (ADR 0001 Rule 2,
  `oneiric/docs/adr/0001-deployability-discipline.md:65-73`).
- House code rules in every repository: `from __future__ import annotations`
  first, no `assert` in production code, no `print()` in library code,
  `logger.exception` in except blocks, 88-column limit.
- The merge gate is `crackerjack run -v -f` in the repository that changed. It
  mutates files, and its churn is its own commit.
- Publishing a sibling package and bumping mahavishnu's
  `session-buddy>=0.38.1` floor (`pyproject.toml:318`) are the operator's. No
  phase here publishes or bumps. Oneiric's seams reach a consumer only by
  release plus a pin bump.
- Requirement ids are minted with the marker that implements them. The
  operator chose on 6 December 2026 to declare each id in this plan's
  frontmatter in the same commit as its marker, so none is declared yet.
- The routing plan is concurrently rewriting `session_buddy/llm_providers.py`
  and Session-Buddy's embedding declaration (its Task 19). Phase 2 reads that
  module and Phase 3 bypasses it; check its state before starting either.

## Review focus

The five conditions most likely to bite, each pinned by a task:

1. **The extraction path runs.** The shipped configuration sets
   `entity_extraction.enable: true`
   (`session-buddy/settings/session-buddy.yaml:170-171`) and
   `EntityExtractionConfig.enable` defaults to `True`
   (`session_buddy/settings.py:731`). The `False` on
   `session_buddy/config/feature_flags.py:28` is a dataclass default the
   resolver discards: `get_feature_flags()` reads
   `settings.entity_extraction.enable` (`feature_flags.py:96-99`). Pinned by
   Phase 2 task 1.
2. **The cascade does not route, and its label is false.**
   `LLMManager.generate` ignores `provider` and `use_fallback`
   (`session_buddy/llm_providers.py:616`, `:616`); the chain is
   `["minimax", "llama_server"]` (`:567`) with `task_routing` pinning
   `MiniMax-M2.7` (`:547-550`). So `providers = ["openai", "anthropic", "gemini"]` makes three identical calls and `llm_provider` records a name
   that did not serve. Pinned by Phase 2 tasks 2 and 5.
3. **A schema failure is not a transport error, and a hung call is neither.**
   `ModelFallback` acts on `ModelAPIError`, `ContentFilterError` and
   `OutputTokenLimitExceeded`; `RetryOnModelErrors` acts on
   `TRANSIENT_MODEL_ERRORS`. A malformed output surfaces as
   `UnexpectedModelBehavior`, which neither catches. The only wallclock bound
   today is `asyncio.wait_for(..., timeout=self.timeout_s)`
   (`entity_extractor.py:379-384`). Pinned by Phase 3 tasks 2, 3 and 5.
4. **One caller swallows the raise.** `app_monitor._fire_and_forget_extraction`
   creates a task nobody awaits (`session_buddy/app_monitor.py:363`), so an
   exception inside it is never retrieved. Pinned by Phase 3 task 8.
5. **Two resolutions of `pydantic-ai-slim`.** Pinned by the global constraint
   and the decision record's rule 3, which is where the rules that governed
   the move live: the clause and the lock land together, and the resolution
   is gated by the repository's own dependency cooldown unless the packages
   are carved out of it. Mahavishnu's move took the carve-out path on
   2026-12-09.

## 1. Outcome

When this plan ships:

- The umbrella plan's record matches the tree on seven points, and D3 has an
  answer.
- Session-Buddy's entity extraction either returns a typed `ProcessedMemory`
  or fails loudly, its label names the model that served, and its offline path
  is chosen by configuration rather than by a catch-all.
- No module in Session-Buddy advertises a tool-capable provider path the fleet
  does not have.
- Oneiric's additive seams each have a caller inside Oneiric or a recorded
  trigger.
- Crackerjack's AI fixer is gone, and its provider table still works.

## 2. Goals

1. Make the fleet's record of Pydantic AI true of the tree.
2. Remove a silent schema failure from the only LLM extraction path in
   Session-Buddy, and correct a label that is already false.
3. Delete code that advertises a capability the fleet does not have.
4. Give the Oneiric changes that adoption depends on an owner, so they are not
   specified and then lost.
5. Keep every behavioural change behind a measurement or an operator decision.

## 3. Non-Goals

1. Converting or removing the Agno engine (decision record rule 1).
2. Adopting `PrefectDurability` (rule 2).
3. Any embedding change, including `Embedder` (rule 6).
4. The Oneiric to Pax bridge (rule 4).
5. Mahavishnu's own Pydantic AI phases, which the umbrella plan owns: F
   (pydantic-evals), H (control and safety), I (structured verdicts), J and K
   (the adapter), L (the `gen_ai.*` spans), T (compaction).
6. Any change to the Kit, whose runtime is compiled bytecode plus a Node build.
7. Rebuilding Crackerjack's AI fixer on `Agent`. That needs its own plan,
   because it re-implements the dangerous-pattern and AST security checks.

## 4. Current Findings

### 4.1 The installed reality

| Package | Where | Version |
|---|---|---|
| `pydantic-ai-slim` | mahavishnu lock | 2.80.0 |
| `pydantic-graph` | mahavishnu lock | 2.80.0 |
| `pydantic_evals` | no fleet repository venv | present only in the `clai` uv-tool venv, at 2.79.0 |
| `pydantic_ai_harness` | Pax uv-tool venv only | 0.79.0, pins `pydantic-ai-slim==2.79.0` |
| `agno` | mahavishnu venv | 3.2.1 |

**The lock and the venv are two facts, and here they differ.** The lock
resolves `pydantic-ai-slim` 2.80.0 and `pydantic-graph` 2.80.0 from the
2026-12-09 lock move; mahavishnu's checkout venv still holds 2.77.0 and
fastmcp 4.2.7 until the next `uv sync`. The lock is what ships; the venv is
what a checkout has installed. Where this table is about the lock, it says
so — a row that names a venv is an installed measurement.

`pydantic_ai_harness` is not declared in mahavishnu's `pyproject.toml`.
Session-Buddy, Crackerjack and Akosha import neither `pydantic_ai` nor the
harness, and none carries a plan, spec or decision about them.

### 4.2 Session-Buddy's extraction path

`session_buddy/memory/entity_extractor.py` holds `EntityExtractionEngine`
(`:323`). Its `extract_entities` (`:348`) builds two `LLMMessage` turns, then
walks a hard-coded cascade, `providers = ["openai", "anthropic", "gemini"]`
(`:369`). Each leg retries inside `except Exception` (`:386-389`), which
**re-raises** when the retry budget is spent, so it is a bounded retry rather
than a catch-all. Each leg's failure, including a schema failure in
`ProcessedMemory.model_validate_json(resp.content)` (`:391`), is then caught
by the outer `except Exception: logger.exception(...); continue`
(`:400-402`). After three legs it returns `PatternBasedExtractor`'s output
with `llm_provider="pattern"` (`:404-413`).
`session-buddy/tests/unit/test_entity_extractor_fallback.py:22` asserts that value.

Facts that bound the change:

- **The cascade does not route.** `LLMManager.generate` declares
  `provider: str | None = None,  # ignored — FallbackChain controls order`
  and `use_fallback: bool = True,  # ignored` (`llm_providers.py:612`, `:616`).
  The chain is `["minimax", "llama_server"]` (`:567`) and `task_routing` pins
  `MiniMax-M2.7` (`:547-550`), a model mahavishnu's `CLAUDE.md` records as
  retired by MiniMax on 18 November 2026. So the three legs are one call
  repeated, and `llm_provider=provider` (`:398`) records a name that did not
  serve.
- **The feature is on.** `extract_and_store_memory`
  (`session_buddy/mcp/tools/advanced/entity_extraction_tools.py:19`) is gated
  by `flags.enable_llm_entity_extraction` (`:31-36`), which the resolver
  builds from `settings.entity_extraction.enable` (default `True`), and the
  shipped YAML sets it `true`.
- **There are two callers.** The MCP tool of the same name
  (`entity_extraction_tools.py:107-109`, which returns the function's result
  directly) and `session_buddy/app_monitor.py`, which imports the function at
  `:355` and calls it inside `asyncio.create_task` at `:363`, wrapped in
  `with suppress(Exception)` (`:351`). The `suppress` covers only the
  synchronous setup; an exception inside the task is never retrieved.
- `EntityExtractionResult` is a dataclass (`:100-108`) carrying
  `processed_memory`, `entities_count`, `relationships_count`,
  `extraction_time_ms` and `llm_provider`.
- `assert resp is not None` at `:390` is an `assert` in production code. It
  cannot fire today: `resp` is initialised at `:374-376` and the loop either
  breaks with a value or raises.
- `LLMEntityExtractor` (`:111`) has no caller outside its own module and
  `tests/unit/memory/test_entity_extractor.py`; it carries a third
  `except Exception` at `:273`. `PatternBasedExtractor` is at `:292` and is
  used by the engine at `:343`.
- `EntityExtractionConfig` (`session_buddy/settings.py:725-747`) has exactly
  three fields: `enable`, `timeout`, `retries`. There is no field that selects
  an offline path.

### 4.3 Session-Buddy's legacy provider package

`session_buddy/llm/` contains `__init__.py`, `base.py`, `models.py`,
`security.py` and `providers/` (three provider modules plus its own
`__init__.py`). Production imports exactly one thing from it:
`session_buddy/llm_providers.py:14`,
`from session_buddy.llm.models import LLMMessage, LLMResponse`. The
`LLMProvider` that production code uses is Oneiric's enum
(`oneiric.adapters.llm.llm_interface.LLMProvider`), imported at
`llm_providers.py:12`, `entity_extractor.py:17` and `worker.py:17`, not
Session-Buddy's ABC.

So `models.py` stays, and `base.py`, `security.py`, `providers/` and the
package's re-exports of them are deletion candidates. Seven test files import
the candidates: `tests/unit/test_llm_base.py`, `tests/unit/test_llm_security.py`,
`tests/unit/llm/test_security.py`,
`tests/unit/llm/providers/test_gemini_provider.py`,
`tests/unit/test_llm_providers_anthropic.py`,
`tests/unit/test_llm_providers_gemini.py` and
`tests/unit/test_llm_providers_openai.py`. Four import only `models` and
stay: `tests/unit/test_llm_models.py`, `tests/unit/test_coverage_gaps.py`,
`tests/unit/test_llm_providers.py` and
`tests/integration/test_zai_fallback_chain.py`.

Two stale comments name a module that would be deleted:
`entity_extractor.py:341` and `llm_providers.py:575`. Two feature probes read
`session_buddy.llm_providers`, which stays:
`session_buddy/core/features.py:142` and
`session_buddy/mcp/tools/intelligence/llm_tools.py:45`.

**What the umbrella plan already says.** D14's row (`:4495`) and §6.2's row
(`:4470`) scope the deletion to `llm/providers/{openai,anthropic,gemini}_provider.py`
and are right that nothing but tests instantiates those three. They do not
mention `models.py` (live), `base.py` or `security.py`. Extending the deletion
to the last two is a separate decision, and Phase 4 asks for it.

### 4.4 Crackerjack's AI fixer

`crackerjack/adapters/ai/` is 733 lines across four modules: `base.py` (511),
`unified.py` (130), `registry.py` (71) and `__init__.py` (21). `registry.py`
carries two unrelated things:

- **The provider table**, which the CLI needs:
  `ProviderID` (`MINIMAX`, `LLAMA_SERVER`), `ProviderInfo`, `PROVIDER_INFO`,
  `list_providers()` and `get_provider_info()`.
  `crackerjack/cli/handlers/provider_selection.py:11-16` imports all four, and
  `ProviderSelectionCLI` uses them in six signatures and two lookups
  (`:57`, `:65`, `:93-94`, `:126-127`, `:163`, `:191-194`). The class is
  reachable from a real flag: `crackerjack/__main__.py:303-305` calls
  `_handle_provider_selection()`, which imports the handler at `:431`.
- **The fixer factory**, `get_code_fixer() -> BaseCodeFixer` (`registry.py:68`),
  called from one place: `provider_selection.py:141`, inside
  `_offer_connection_test` (`:134`), which is gated on
  `Confirm.ask("Test connection to provider?", default=False)` (`:135`) and
  then sends a real request. No quality gate calls it.

Three test files import the package: `tests/adapters/test_ai_adapter.py`
(`BaseCodeFixer`, `BaseCodeFixerSettings`), `tests/adapters/test_provider_chain.py`
(`BaseCodeFixer`, `get_code_fixer`, `ProviderID`) and
`tests/adapters/test_ai_registry.py` (`ProviderID`, `ProviderInfo`,
`get_code_fixer`, `get_provider_info`, `list_providers`).

### 4.5 Akosha

Akosha imports no LLM client: no `openai`, `anthropic`, `pydantic_ai`,
`google.genai` or `litellm` import exists in `akosha/akosha`. Its embedding
module is a 163-line shim over Oneiric
(`akosha/processing/embeddings.py:45`). Its six `gen_ai.*` span columns are
write-only: `akosha/storage/span_query.py` contains no `gen_ai` reference,
while `akosha/observability/otlp_receiver.py:2002-2015` parses them. The read
path belongs to the umbrella plan's Phase L, not here.

### 4.6 Oneiric's seams

Each of these is additive, imports no Pydantic AI, and is something a bridge,
a status segment or a tool loop would need. Two of the six the research named
are not seams for adoption; they are recorded in §5.7.

| Seam | Where | Why it matters |
|---|---|---|
| A data-only catalogue of the 59 builtin entries | `oneiric/adapters/bootstrap.py:17-166` | the 20 family imports live inside `builtin_adapter_metadata()`, so every first call pays them. The docstring's 2.3 s is the cost of the **old** module-scope imports, which are already gone; the import of the module is cheap today |
| `capability_descriptors` on `AdapterMetadata` | `oneiric/adapters/metadata.py:21-61` | the resolver reads `metadata.get("capability_descriptors")` (`oneiric/core/resolution.py:431`) and the remote loader writes that key (`oneiric/remote/loader.py:658`), but `to_candidate()` builds the metadata from a fixed key list plus `extras`, so a new model field is dropped unless it is passed through |
| `ActionMetadata.input_schema` | `oneiric/actions/metadata.py:21-63` | the kits declare a `settings_model` but not the **payload** schema: `CompressionAction.execute(payload)` reads `payload.get("mode")`, `"algorithm"` and `"text"` and validates at runtime with `LifecycleError` (`oneiric/actions/compression.py:54-63`) |

Two facts constrain the catalogue. `RemoteManifestEntry`
(`oneiric/remote/models.py:29-45`) carries `settings_model` as a string and
has no `health` field, while `AdapterMetadata.health` is a callable
(`metadata.py:33`), so a literal entry must name the callable or drop it. And
a literal list is a second source of truth for the 59 `.metadata` objects, so
it needs a guard that the two agree.

### 4.7 The umbrella plan's corrections

Verified against the tree on 6 December 2026. **Re-verified 2026-12-28:** the `pyproject.toml` anchors have moved — `watchfiles>=1.3.0` is at `:173`, the dependencies list closes at `:174`, `:158` is `"llama-cpp-python>=0.3.36"`, and the `ai` group's slim floor is at `:406`; `uv.lock:4806-4807` resolves `pydantic-ai-slim` 2.83.0 (since `f51129ca5`, 2026-12-27), and the Pax uv-tool venv holds `pydantic-ai-harness` 1.1.1.dev14+ac83f79ebb pinning `pydantic-ai-slim==2.85.1.dev14+ac83f79ebb` (latest published 1.1.0 pins 2.85.0). The 6 December figures below stay as recorded.

1. **Six references to `pyproject.toml:159` are wrong.** Line 158 is
   `"watchfiles>=1.3.0"` and line 159 is the closing bracket. The harness
   claim is at `:825`, `:1781` and `:4003`; the `acp` extra is cited at
   `:4047`, `:4483` and `:4726`. No `pydantic-ai-harness` line exists in the
   file; the `ai` group declares
   `pydantic-ai-slim[mcp,openai,anthropic,google,groq]~=2.79` at `:392`.
2. **The version table is stale.** §4.1 (`:148-157`) says the machine resolves
   2.71.0, which appears 22 times, and that harness 0.77.0 pins 2.77.0. The
   lock resolves 2.80.0 — mahavishnu's checkout venv holds 2.77.0 until the
   next `uv sync` — the published harness 0.80.0 pins 2.80.0, and the
   installed harness tool venv still holds 0.79.0 and 2.79.0. `0.77.0` at
   `:3217` is a Pax version and must not be touched.
3. **D14's scope is narrower than the deletion proposed here** (§4.3).
4. **Phase N's status disagrees with itself.** §6.1's table (`:3178`) lists N
   as waiting on nothing, while §5 (`:3093`) and §6.3 (`:4484`) say it waits
   on D3.
5. **The routing decision record is stale.**
   `docs/decisions/2026-11-27-native-llm-routing-service.md:180` says the
   installed slim is 2.68.0, and `:54` describes `text-embedding-3-large` at
   768 dimensions.
6. **The Pax decision's owed edits have not landed.**
   `mahavishnu/bodai_hook_bridge.py` has no `pax` harness value, and the
   per-agent scratch notebook is still listed in §6.2 with no carrier.
7. **§6.2's output-validation row** names `entity_extractor.py` as a call site
   with no carrier; Phase 3 gives the Session-Buddy half one.
8. **The class-4 carve-out is a ceiling until it is deleted.** The two
   entries in `[tool.uv.exclude-newer-package]` are stamped
   `2026-12-16T01:14:36Z`, and while they stand no `pydantic-ai-slim` or
   `pydantic-graph` release published after that instant is eligible — the
   two packages stay frozen at 2.80.0, and a fix landing in either stays
   unreachable exactly as fastmcp's already is. Delete the two entries on
   or after that date; the plain seven-day cooldown then admits 2.80.0
   unaided, and every later release is scrutinised for a week again.
   **Dated: 2026-12-16.** The decision record's rule-3 amendment carries
   the same date and the reason the stamp is bounded rather than open.

### 4.8 What is not adoptable

- `resolve_context_window` is a **harness** symbol
  (`pydantic_ai_harness.compaction._context_window:45`), not a pydantic-ai
  core one. The umbrella plan cites it correctly; the fleet has no harness
  installed, so the row is not actionable until a repository takes the
  harness.
- `ConversationSearch` is an `AbstractCapability` over `ModelMessage` lists
  (`pydantic_ai_harness.conversation_search._capability:50`, with
  `HistorySource.run_history -> list[ModelMessage]`). It is not a library that
  can be pointed at Session-Buddy's flat-text rows, so a BM25 leg beside the
  cosine search is not an adoption item. The umbrella already records this at
  `:1631` and `:2873`.
- `Embedder` has no fallback chain and no width gate. It accepts
  `EmbeddingSettings`, which carries `dimensions`
  (`pydantic_ai.embeddings.settings:17`), so it is compatible with the
  fleet's width contract, but the leg must declare its width rather than
  infer it.

## 4.9 Requirements

Six ids are reserved, one per phase in document order:
`REQ-PYAICOMP-001` to `REQ-PYAICOMP-006`. **None is declared in the
frontmatter**, for the reason the umbrella plan gives: an id is minted with
the marker that implements it (`# req: REQ-...`, `# implements: REQ-...`, or
`@pytest.mark.req([...])`), and the operator chose on 6 December 2026 to mint
each of the six in the same commit as its marker: the `requirements:` key is
added to this plan's frontmatter one id at a time, as each phase lands. A
declared id whose marker has not landed is reported `unstamped`, and an id
implemented in this repository without a declaration is reported as an
orphan.

Five of the six phases land in a sibling repository. When they are minted they
need `implementation_repo: session-buddy`, `implementation_repo: oneiric` or
`implementation_repo: crackerjack`, which is what lets
`scripts/audit_requirements.py` look for the marker there.

## 5. Implementation Phases

### 5.1 Phase status and ordering

| Phase | Repository | Status | Waits on | Cost of waiting |
|---|---|---|---|---|
| 1 | mahavishnu (docs) | **complete** (2026-12-28) | — | — |
| 2 | session-buddy | **in progress** (2026-12-28; tasks 1–3 landed, sample running) | nothing; it is a measurement | the false `llm_provider` label keeps being written |
| 3 | session-buddy | gated | Phase 2's finding; the floor is `~=2.79` | a silent schema failure stays silent |
| 4 | session-buddy | **complete** (2026-12-28) | nothing; the extension is confirmed | dead code keeps advertising a provider path |
| 5 | oneiric | partly gated | item 3 on its first consumer | the seams stay unspecified |
| 6 | crackerjack | **complete** (2026-12-27, `e9466189`) | nothing; the fixer is deleted | — |

**Status reconciliation (2026-12-28).** Phase 6 landed in crackerjack
(`e9466189`: unused fixer deleted, provider metadata moved to the routing
catalogue). Phase 1 is complete (2026-12-28) — the umbrella's six
`pyproject.toml:159` references are replaced with the verified anchors, D3
reads as answered, the routing decision record is corrected, and the Pax
owed-edit state is recorded; see Phase 1's progress note. Phase 2 is in
progress (2026-12-28): tasks 1–3 landed and the outcome sample is running.
Phase 4 is complete (2026-12-28): the legacy provider layer is deleted.
Phases 3 and 5 are not started. The fastmcp cap cost noted under Global
constraints is
superseded by `docs/decisions/2026-12-26-fastmcp-4.2.9-override.md`.

Three rules govern the sequence. Phase 2 precedes Phase 3 because the cascade
does not route, so the replacement is a correction as well as a swap and the
operator should see the measurement first. Phase 4 is independent of both,
because deleting modules nothing instantiates needs no Pydantic AI. Phase 5's
items are independent of each other.

### Phase 1: Reconcile the umbrella plan with the decision

**Goal:** the fleet's Pydantic AI record stops contradicting the tree, and D3
has an answer.

**Files:**

- Modify: `docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md`
  at `:148-157`, `:3093`, `:3178`, `:3832-3866`, `:4448-4472`, `:4484`,
  `:4495`, `:825`, `:1781`, `:4003`, `:4047`, `:4483`, `:4726`.
- Modify: `docs/decisions/2026-11-27-native-llm-routing-service.md` at `:54`
  and `:180`.

**Tasks:**

- [x] **D3.** In §6.3's D3 row (`:4484`) record the answer: (b), skip the pilot,
  with (c) declined and its trigger, and say that the six-way routing
  duplication Phase N would have measured is left to the routing plan. In
  §6.1's table (`:3178`) change N's status from `ready` to `not run`, a value
  the table's vocabulary does not yet have, and say what its `Waits on` cell
  becomes. In §5 (`:3093`) drop N from the list of phases waiting on a
  decision. In Phase N's body (`:3832-3866`) add a disposition line.
- [x] **Versions.** Add a dated "current versions" note at the head of §4.1
  stating that the lock resolves 2.80.0, that the installed harness 0.79.0
  pins 2.79.0, and that the published harness 0.80.0 pins 2.80.0.
  Correct only the sentences that state the present. **Do not rewrite the
  historical measurements**, and do not touch `0.77.0` at `:3217`, which is a
  Pax version.
- [x] **The six `pyproject.toml:159` references.** Replace each with the verified
  state: line 158 is `"watchfiles>=1.3.0"`, line 159 is the closing bracket,
  no `pydantic-ai-harness` line exists, and the `ai` group declares the slim
  floor at `:392`. The three that cite `:159` for the `acp` extra should say
  the extra is not declared anywhere.
- [x] **D14.** In §6.3's D14 row (`:4495`) and §6.2's row (`:4470`) record that
  the rows are right about the three provider modules, name the three modules
  they do not mention (`models.py`, live; `base.py`; `security.py`), and
  point at Phase 4, where the operator confirmed on 6 December 2026 that
  `base.py` and `security.py` go and `models.py` stays.
- [x] **Phase N's status.** Align §6.1 with §5 and §6.3 (item 1 covers the
  substantive half).
- [x] **§6.2 rows.** Update the output-validation row (`:4450`) to name Phase 3
  as the carrier for its Session-Buddy half, and the Prefect COMPOSE row to
  add the verified fact that our Prefect engine runs no model, tool or MCP
  call. Do not add a duplicate row for either.
- [x] **The routing decision record.** `:180` says the installed slim is 2.68.0;
  the lock resolves 2.80.0. `:54` describes `text-embedding-3-large` at 768
  dimensions; the 20 November decision sets 1024.
- [x] **The Pax decision's owed edits.** Record the state: no `pax` value in
  `mahavishnu/bodai_hook_bridge.py`, and the scratch notebook still has no
  carrier. Either land them or name an owner.

> **Progress — 2026-12-28.** Phase 1 is complete on branch
> `docs/pydantic-ai-phase1-reconcile`; all eight tasks are ticked. Tasks 1
> and 5 had already landed (D3 = (b) reads answered in the umbrella §6.1,
> §6.3 and Phase N's body). The rest:
>
> - **Versions.** §4.1 of the umbrella now carries a dated "current
>   versions" note. The 6 December values were re-verified and have moved:
>   `uv.lock:4806-4807` resolves `pydantic-ai-slim` 2.83.0 (since
>   `f51129ca5`, 2026-12-27), not 2.80.0; the Pax uv-tool venv holds
>   `pydantic-ai-harness` 1.1.1.dev14+ac83f79ebb pinning
>   `pydantic-ai-slim==2.85.1.dev14+ac83f79ebb`, not 0.79.0/2.79.0; and the
>   latest published harness is 1.1.0 pinning 2.85.0, not 0.80.0/2.80.0.
>   The note records the verified state and leaves the 6 December
>   measurements as written.
> - **`pyproject.toml:159`.** All six references are gone (`rg` returns
>   nothing). The verified 2026-12-28 anchors differ from §4.7's 6 December
>   ones: `:158` is `"llama-cpp-python>=0.3.36"`, `:159` is a comment `# Serverless GPU`, the dependencies list closes at `:174`,
>   `watchfiles>=1.3.0` is at `:173`, and the `ai` group's slim floor is at
>   `:406`. The three references that cited `:159` for the `acp` extra now
>   say the extra is not declared anywhere in `pyproject.toml`.
> - **D14.** §6.2's row and §6.3's D14 row now state they are right about
>   the three provider modules, name the three omitted in
>   `session_buddy/llm/` — `models.py` (live,
>   `session_buddy/llm_providers.py:14`), `base.py`, `security.py` — and
>   point at Phase 4 of this plan, where `base.py` and `security.py` go and
>   `models.py` stays.
> - **§6.2 rows.** The output-validation row names Phase 3 of this plan as
>   the carrier for its Session-Buddy half; the Prefect COMPOSE row records
>   the verified fact that `mahavishnu/adapters/orchestration/prefect.py`
>   runs no model, tool or MCP call. No duplicate rows.
> - **Routing record.**
>   `docs/decisions/2026-11-27-native-llm-routing-service.md` `:54` now says
>   1024 dimensions (verified as the fleet width in
>   `session_buddy/memory/embedding_dim.py:42`), and `:180` says the
>   installed slim is 2.83.0.
> - **Pax decision's owed edits.** The `pax` harness value **landed** on
>   2026-12-13 in `a0dd4acc1` (`feat(hooks): teach the Bodai hook bridge the pax harness`, REQ-PAXADOPT-002): `mahavishnu/bodai_hook_bridge.py`
>   lists `"pax"` among the harness values and maps Pax's four hook events
>   (`before_tool`, `after_tool`, `turn_start`, `turn_end`). The per-agent
>   scratch notebook still has **no carrier**; the owner named is the
>   operator through the umbrella's D1 (§6.3), because it waits on whether
>   the fleet runs its own pydantic-ai agents at all (the Pax plan defers it
>   at §3 item 9).
>
> Phases 2–5 remain open; the plan stays `status: partial`.

**Exit criteria:** `rg -n 'pyproject\.toml:159'` on the umbrella plan returns
nothing; D3 reads as answered; the two other records are corrected.

#### Integration Contract

- **Triggered from**: the operator changing
  `docs/decisions/2026-12-06-pydantic-ai-posture.md` from `status: draft` to
  `active`. The edits are made by hand; no script owns them.
- **Returns to / updates**:
  `docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md`,
  `docs/decisions/2026-11-27-native-llm-routing-service.md`, and
  `docs/plans/PLAN_INDEX.md` through `scripts/regenerate_plan_index.py`.
- **Demonstrable by**:
  `rg -n 'pyproject\.toml:159' docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md`
  returning nothing. Today it returns six lines, so the check discriminates.
- **Rollback signal**: n/a, documentation only. `git revert` of the commit is
  the whole rollback, and no runtime path changes.
- **Observability added**: n/a, documentation-only phase (rationale: nothing
  executes).
- **Fulfils**: n/a. `REQ-PYAICOMP-001` is reserved and is minted with the
  marker that implements it.

### Phase 2: Characterise the live extraction path

**Goal:** know what `EntityExtractionEngine.extract_entities` actually does in
this deployment before replacing it.

**Files:**

- Read: `session_buddy/config/feature_flags.py:88-120`,
  `session_buddy/settings.py:725-747`,
  `session_buddy/llm_providers.py:540-625`,
  `session_buddy/mcp/tools/advanced/entity_extraction_tools.py:19-60`.
- Modify: `session_buddy/memory/entity_extractor.py` (two log lines at the
  return).
- Test: `tests/unit/memory/test_entity_extractor.py` (exists).

**Tasks:**

1. Read the live flag with a command, not from a default:
   `cd ~/Projects/session-buddy && .venv/bin/python -c "from session_buddy.config.feature_flags import get_feature_flags; print(get_feature_flags().enable_llm_entity_extraction)"`.
   The shipped YAML sets it `true`; record what this deployment resolves.
2. Record what the cascade actually calls. `LLMManager.generate` ignores
   `provider` and `use_fallback`, so the three legs are one call to the
   `minimax` then `llama_server` chain, with `task_routing` pinning
   `MiniMax-M2.7`.
3. Add two structured log lines at the engine's return:
   `entity_extraction.provider=<llm_provider>` and
   `entity_extraction.outcome=<ok|schema_error|transport_error|pattern>`.
4. Sample the next 50 calls, or seven days, whichever comes first, and record
   the counts of both fields.
5. Answer one question in the exit note: **is Phase 3 a like-for-like
   replacement or a behaviour change?** Given task 2, the honest answer is
   that it is both: the label is already false, and a real model call may or
   may not be succeeding today.

> **Progress 2026-12-28 (phase 2, in progress).** Tasks 1–3 are done; task
> 4's sample runs from 2026-12-28 (50 calls or seven days, whichever comes
> first).
>
> - **Flag:** `get_feature_flags().enable_llm_entity_extraction` resolves
>   `True` in this deployment.
> - **What the cascade actually calls:** the Oneiric routing catalogue's
>   fallback chain is now `('minimax-anthropic', 'minimax-openai', 'openai')`;
>   `LLMManager` keeps only `Surface.OPENAI` providers and skips any whose
>   env key is unset, so `LLMManager().list_providers()` resolves to
>   `['minimax-openai']` (`openai` skipped: `OPENAI_API_KEY` unset;
>   `minimax-anthropic` is an anthropic-wire provider; `llama_server` is
>   gone). The catalogue's `task_routing` has no `chat` key (it routes
>   `simple`, `code_generation`, ... to `DeepSeek-Flash`), and the engine
>   passes no `model`, so `OpenAICompatibleAdapter._resolve_model` returns
>   `""`: all three legs repeat the same call asking `minimax-openai` for an
>   empty model id, then fall to pattern. This supersedes the §4.2 chain/model
>   note, which was measured before the catalogue changed.
> - **Log lines (task 3) landed:** `EntityExtractionEngine.extract_entities`
>   now classifies each leg (`transport_error` when the call raises,
>   `schema_error` when the reply fails `ProcessedMemory` validation, `ok` on
>   a validated reply) and the pattern fallback (`pattern`), emitting
>   `entity_extraction.provider=<name> entity_extraction.outcome=<value>` at
>   each point. Landed in session-buddy on
>   `feat/rank5-phase2-extraction-outcomes`; tests cover all four outcomes.
> - **Task 5, preliminary answer:** it is both a like-for-like replacement
>   and a behaviour change: the label is already false, and in this
>   deployment the call resolves an empty model so it cannot be succeeding
>   today. The sample's counts will confirm the outcome distribution.

**Exit criteria:** a one-paragraph finding with the resolved flag, what the
cascade calls, the two count distributions, and the answer.

#### Integration Contract

- **Triggered from**: the MCP tool `extract_and_store_memory`
  (`session_buddy/mcp/tools/advanced/entity_extraction_tools.py:19`) and
  `session_buddy/app_monitor.py:363`, the two callers.
- **Returns to / updates**: this plan's Phase 2 exit note, and two structured
  log lines. This is a diagnostic, so the destination is a note and a log, not
  a store.
- **Demonstrable by**:
  `cd ~/Projects/session-buddy && .venv/bin/pytest tests/unit/memory/test_entity_extractor.py -q -k outcome`
  green, with a new case that asserts both log lines are emitted.
- **Rollback signal**: n/a, measurement only. A failing test is the signal for
  the log lines.
- **Observability added**: the two `entity_extraction.*` log lines, which
  Phase 3 keeps as its rollback signal.
- **Fulfils**: n/a. `REQ-PYAICOMP-002` is reserved and is minted with the
  marker that implements it.

### Phase 3: Typed extraction on Pydantic AI

**Goal:** a schema failure stops being silent, and the label names the model
that served.

**Files:**

- Create: `session_buddy/memory/extraction_model.py`, the only place a model
  or an agent is constructed for this path.
- Modify: `session_buddy/memory/entity_extractor.py:323-413`.
- Modify: `session_buddy/settings.py:725-747` (a new field on
  `EntityExtractionConfig`).
- Modify: `session_buddy/pyproject.toml` (`[dependency-groups]`, `:371`).
- Modify: `session_buddy/mcp/tools/advanced/entity_extraction_tools.py:97-109`
  and `session_buddy/app_monitor.py:344-369` (the two callers).
- Test: `tests/unit/memory/test_entity_extractor.py` (exists),
  `tests/unit/test_entity_extractor_fallback.py` (exists).

**Interfaces:**

- Consumes: `ProcessedMemory` (`entity_extractor.py:51`),
  `EntityExtractionResult` (`:100`).
- Produces, in `extraction_model.py`:
  `build_extraction_model() -> Model` and
  `build_extraction_agent() -> Agent[None, ProcessedMemory]`. The agent
  carries `output_type=ProcessedMemory`, `retries={"output": 2}`,
  `capabilities=[ModelFallback(...), RetryOnModelErrors(...)]` and a
  `UsageLimits` with `total_tokens_limit` and `cost_limit`.
  `entity_extractor.py` imports this module lazily, so importing the extractor
  does not import Pydantic AI.
- Produces, unchanged: `EntityExtractionEngine.extract_entities(user_input: str, ai_output: str) -> EntityExtractionResult`, so
  `extract_and_store_memory` needs no signature change.
- Produces, new: `EntityExtractionConfig.mode: Literal["llm", "pattern"] = "llm"`, the field that selects the offline path.

**Tasks:**

01. Add `pydantic-ai-slim~=2.79` to Session-Buddy's dependency groups, with the
    extras the configured model needs (decision record rule 3). Do not let this
    repository resolve its own version. Record the version the lock resolves.
02. Build the agent in `extraction_model.py` (see Interfaces), including the
    lazy-import seam. Use the default tool-based output mode, never
    `NativeOutput`; the MiniMax output-mode question belongs to the umbrella
    plan's Phase I. `build_extraction_model()` takes its model from the routing
    service's seam when that lands, and until then from Oneiric's chain.
03. Name the mechanism that governs a malformed output: the agent's `retries`
    budget for output validation, set to 2 rather than the default 1. When it
    is exhausted the caller sees `UnexpectedModelBehavior`, not a
    `ValidationError`. `ModelFallback` and `RetryOnModelErrors` cover transport
    errors only.
04. Keep a wallclock bound: wrap `agent.run()` in
    `asyncio.wait_for(..., timeout=self.timeout_s)`, as the cascade does today.
05. Keep the inner retry's semantics at `:386-389` or replace them with
    `RetryOnModelErrors`; do not delete that block, which re-raises when the
    budget is spent. Delete the outer catch-all at `:400-402` and the `assert`
    at `:390`.
06. Add `EntityExtractionConfig.mode` and select `PatternBasedExtractor` from
    it, so the offline path is configuration rather than a fallback.
07. Record the model that served in `llm_provider`, taken from the agent
    result. Do not copy the cascade's name.
08. Make both callers handle the raise. The MCP tool returns a structured error
    envelope instead of propagating. `app_monitor._fire_and_forget_extraction`
    keeps a reference to the task and attaches a done-callback that logs the
    exception and increments a counter.
09. Add a guard test that `extraction_model.py` is the only module under
    `session_buddy/memory/` that constructs an `Agent`.
10. Tests, offline, with `TestModel` or `FunctionModel` through
    `agent.override(model=...)`: a valid structured output records the serving
    model; a malformed output raises `UnexpectedModelBehavior` after the
    output budget; `mode="pattern"` returns `"pattern"`; a fallback storm
    hits `total_tokens_limit`; the timeout fires.
11. Re-check the API at the resolved version. `ModelFallback`,
    `RetryOnModelErrors`, `UsageLimits(total_tokens_limit=..., cost_limit=...)`,
    `TestModel` and `FunctionModel` were read in the installed 2.77.0 sources;
    this repository now resolves 2.80.0. Confirm each import and each
    signature at the version the lock resolves, before the agent is written,
    and record the result in the exit note.

**Exit criteria:** no catch-all remains in
`EntityExtractionEngine.extract_entities`; a schema failure reaches a caller
that handles it; `tests/unit/test_entity_extractor_fallback.py`'s `"pattern"`
assertion passes through `mode`, not through a catch-all; the guard passes;
the API check at the resolved version is recorded.

#### Integration Contract

- **Triggered from**: the MCP tool `extract_and_store_memory` and
  `session_buddy/app_monitor.py:363`.
- **Returns to / updates**: the same `EntityExtractionResult`, then
  `insert_processed_memory` as today. The stored shape does not change.
- **Demonstrable by**:
  `cd ~/Projects/session-buddy && .venv/bin/pytest tests/unit/memory/test_entity_extractor.py tests/unit/test_entity_extractor_fallback.py -q`
  green, including one test that fails if the catch-all is reintroduced.
- **Rollback signal**: the `entity_extraction.outcome=schema_error` and
  `transport_error` counts exceeding Phase 2's baseline over the same sample
  size. The `pattern` share is not the signal, because `mode="pattern"` makes
  a high share the intended state.
- **Observability added**: the two `entity_extraction.*` log lines from
  Phase 2, plus the failure counter from task 8. Pydantic AI's own spans are
  the umbrella plan's Phase L, not this phase.
- **Fulfils**: n/a. `REQ-PYAICOMP-003` is reserved and is minted with the
  marker that implements it.

### Phase 4: Delete the legacy provider layer

**Goal:** D14 option (a) for the three provider modules, and the extension
to `base.py` and `security.py` that the operator confirmed on 6 December
2026\.

**Files:**

- Delete: `session_buddy/llm/base.py`, `session_buddy/llm/security.py`,
  `session_buddy/llm/providers/` (three provider modules and its
  `__init__.py`).
- Modify: `session_buddy/llm/__init__.py` to export only the models.
- Keep: `session_buddy/llm/models.py`.
- Modify: `session_buddy/memory/entity_extractor.py:341` and
  `session_buddy/llm_providers.py:575` (two stale comments).
- Delete: the seven test files named in §4.3, and `LLMEntityExtractor`
  (`entity_extractor.py:111-288`) with the tests that reference it
  (`rg -l LLMEntityExtractor tests`).

**Interfaces:**

- `session_buddy/llm_providers.py:14` keeps importing `LLMMessage` and
  `LLMResponse` from `session_buddy.llm.models`. Production's `LLMProvider`
  stays Oneiric's enum.

**Tasks:**

1. **Sub-decision, answered.** D14's rows name the three provider modules.
   This phase also deletes `base.py` and `security.py`, which no row mentions.
   The operator confirmed the extension on 6 December 2026, so the phase
   deletes all five and keeps `models.py`.
2. Confirm `LLMEntityExtractor` has no in-module caller, then delete it with
   its tests.
3. Delete the modules and the package's re-exports of them.
4. Edit the two stale comments.
5. Run both sweeps (see Demonstrable by) and the suite. The four models-only
   test files must still pass.

> **Progress 2026-12-28.** Phase 4 is complete in session-buddy on branch
> `feat/rank5-phase4-delete-legacy-llm`. Deleted `session_buddy/llm/base.py`,
> `security.py` and `providers/` (with its `__init__.py` and the three
> provider modules), and the seven legacy test files;
> `session_buddy/llm/__init__.py` now exports only the four models;
> `LLMEntityExtractor` and its helper `_catalogue_openai_model` (plus its
> tests) are gone; the two stale comments are reworded. Both Demonstrable-by
> sweeps return nothing, `session_buddy/llm/` holds only `__init__.py` and
> `models.py`, the feature-probe modules import cleanly, and the affected
> test files pass (202 tests). `REQ-PYAICOMP-004` stays reserved (no code
> marker was minted, as in Phase 1).

**Exit criteria:** both sweeps return nothing; `session_buddy/llm/` contains
only `models.py` and an `__init__` that exports it.

#### Integration Contract

- **Triggered from**: n/a, a deletion has no entry point. The guard is the
  import sweep (rationale: nothing instantiates these modules, so "wired"
  means "nothing imports them").
- **Returns to / updates**: `session_buddy/llm/`, the two comment sites and
  the test files.
- **Demonstrable by**: both of these returning nothing, from
  `~/Projects/session-buddy`:
  `rg -n '^\s*(from|import)\s+session_buddy\.llm(\.(base|providers|security))?(\s|$)' session_buddy tests`
  and
  `rg -n 'session_buddy\.llm\.(base|providers|security)' session_buddy tests`.
  The first ends the module path at a token boundary, so it does not match
  `session_buddy.llm.models`, which production imports at `llm_providers.py:14`
  and this phase keeps. It does match a bare `from session_buddy.llm import …`,
  which after this phase is legal only for the models; nothing does that today,
  and a future file should import from `session_buddy.llm.models` directly.
  The second covers imports, re-exports and comments. Today the first matches
  9 lines in 7 files and the second 115 lines in 14 files; after the deletion
  the only survivors are the two stale comments and the three imports in
  `llm/__init__.py`, and this phase edits all five, so the end state is zero.
- **Rollback signal**: an import error at Session-Buddy's MCP server start, or
  either feature probe changing value
  (`session_buddy/core/features.py:142`,
  `session_buddy/mcp/tools/intelligence/llm_tools.py:45`).
- **Observability added**: n/a, a deletion adds no signal (rationale: nothing
  ran before and nothing runs now).
- **Fulfils**: n/a. `REQ-PYAICOMP-004` is reserved and is minted with the
  marker that implements it.

### Phase 5: The Oneiric seams adoption would need

**Goal:** the additive, Pydantic-AI-free changes a bridge or a tool loop
depends on, with an owner.

**Files:** `oneiric/adapters/bootstrap.py`, `oneiric/adapters/metadata.py`,
`oneiric/actions/metadata.py`, `oneiric/remote/models.py` (only if the literal
catalogue needs a field).

**Tasks**, each independently landable, none importing Pydantic AI:

1. **A data-only catalogue** of the 59 builtin entries, so
   `builtin_adapter_metadata()` stops importing twenty families on every first
   call. A literal entry carries `settings_model` as a string and cannot carry
   `health`, which is a callable, so name the callable or drop it. Add a guard
   test that the literal list and the 59 `.metadata` objects agree. This is
   unconditional.
2. **`capability_descriptors` through `to_candidate()`.** Add the field to
   `AdapterMetadata` and pass it into `build_metadata` (or `extras`), so
   `oneiric/core/resolution.py:431` reads it. A field that is not passed
   through is dropped silently. Unconditional.
3. **`ActionMetadata.input_schema`** for the payload, not the settings.
   **Waits on its first consumer**: an MCP tool or an agent that exposes an
   action kit as a callable.

**Exit criteria:** every landed item has a caller inside Oneiric or a
recorded trigger; no item adds a harness import; the catalogue guard passes.

**Release.** These seams reach a fleet consumer only by an Oneiric release
plus a pin bump, which is the operator's. The routing plan records that as the
critical path (`docs/plans/2026-11-28-native-llm-routing-service-implementation.md:2315`).

**Coordination.** The real collision is with the routing plan, whose Task 19
owns Session-Buddy's embedding declaration and whose Session-Buddy step
rewrites `session_buddy/llm_providers.py`. Phase 2 reads that module and
Phase 3 bypasses it. Check the routing plan's state before starting either.
Another session is also working in a Oneiric worktree on Fleet Standardisation
§3.2, the embedding and pgvector adapters; this phase does not touch those
adapters.

#### Integration Contract

- **Triggered from**: `builtin_adapter_metadata()`
  (`oneiric/adapters/bootstrap.py:17`), `AdapterMetadata.to_candidate()`
  (`oneiric/adapters/metadata.py:40`), and `builtin_action_metadata()`
  (`oneiric/actions/bootstrap.py:26`).
- **Returns to / updates**: `oneiric/adapters/bootstrap.py` (the catalogue),
  `oneiric/adapters/metadata.py` (the candidate metadata the resolver reads),
  `oneiric/actions/metadata.py` (the action catalogue).
- **Demonstrable by**:
  `cd ~/Projects/oneiric && .venv/bin/python -m pytest tests/unit/test_adapter_metadata.py -q`
  with the new cases: the catalogue guard, a resolver case that selects by
  descriptor, and an action case that exposes its payload schema. Do not add a
  near-synonym test file beside `test_adapter_registry_runtime_facts.py`.
- **Rollback signal**: an adapter that resolved before no longer resolving, or
  the `oneiric.adapters` meter counts dropping.
- **Observability added**: none new; the existing `oneiric.adapters` meter is
  the signal.
- **Fulfils**: n/a. `REQ-PYAICOMP-005` is reserved and is minted with the
  marker that implements it.

### Phase 6: Crackerjack's AI fixer, delete or keep

**Goal:** stop carrying a 641-line fixer that only an interactive connection
test reaches, without breaking the provider table the CLI needs.

**Files:** `crackerjack/adapters/ai/base.py`,
`crackerjack/adapters/ai/unified.py`,
`crackerjack/adapters/ai/registry.py:68`,
`crackerjack/cli/handlers/provider_selection.py:11-16` and `:134-150`,
`tests/adapters/test_ai_adapter.py`, `tests/adapters/test_provider_chain.py`,
`tests/adapters/test_ai_registry.py`.

**Tasks:**

1. **The operator chose (a) on 6 December 2026: delete the fixer, keep the
   provider table.** Delete `base.py` and `unified.py`, remove `get_code_fixer`
   and its `BaseCodeFixer` import from `registry.py`, remove
   `_offer_connection_test` and its call site, delete
   `tests/adapters/test_ai_adapter.py` and `tests/adapters/test_provider_chain.py`,
   and remove the `get_code_fixer` cases from `tests/adapters/test_ai_registry.py`
   while keeping its `ProviderID` and `ProviderInfo` cases. **(b) Rebuild** on
   `Agent`: not in this plan. It re-implements the dangerous-pattern and AST
   security checks, and it needs its own plan; the trigger is an AI-fix stage
   being wanted.
2. Removing `_offer_connection_test` removes Crackerjack's only provider
   connection test, because the test is a `fix_code_issue` call on a
   three-line file. The operator accepted that with the choice. If a
   connection test is wanted later, it is a direct request to the provider and
   its own small change.
3. Record the choice in this phase's exit note.

**Exit criteria:** both guards below pass.

#### Integration Contract

- **Triggered from**: Crackerjack's interactive provider selection,
  `_offer_connection_test`
  (`crackerjack/cli/handlers/provider_selection.py:134`).
- **Returns to / updates**: `crackerjack/adapters/ai/` and the
  provider-selection handler.
- **Demonstrable by**, from `~/Projects/crackerjack`:
  `rg -n 'get_code_fixer|BaseCodeFixer' crackerjack tests` returning nothing,
  **and**
  `.venv/bin/python -c "import crackerjack.cli.handlers.provider_selection"`
  exiting 0. The second guard is the one that catches the failure mode this
  phase was reviewed for: deleting the whole package would pass the sweep and
  break `--select-provider` at import.
- **Rollback signal**: an import error when Crackerjack's CLI starts. The path
  is interactive and has no production caller, so there is no runtime signal
  to watch.
- **Observability added**: n/a (rationale: an interactive path with no
  production caller).
- **Fulfils**: n/a. `REQ-PYAICOMP-006` is reserved and is minted with the
  marker that implements it.

### 5.7 Deliberately not phased

| Item | Owner | Trigger or reason |
|---|---|---|
| `Embedder` in any repository | `docs/plans/2026-11-19-fleet-standardisation.md` for the width; the routing plan's Task 19 for Session-Buddy's declaration | the width lands at 1024 and the leg declares its width capability. `Embedder` has no fallback chain and no width gate |
| A BM25 leg beside Session-Buddy's cosine search | nobody | `ConversationSearch` is a capability over message lists, not a library; Session-Buddy stores flat text |
| `Instrumentation` as a producer for Session-Buddy's runs | umbrella Phase L (REQ-PYAI-010) | Akosha's `gen_ai.*` columns are write-only; the read path is Phase L's |
| `chat_with_llm` and `generate_with_llm` on `Agent` | nobody yet | a caller needs tools or typed output. The three management tools (list, test, configure) have no analogue and stay |
| The Oneiric to Pax bridge | umbrella Phase C | Pax is adopted |
| `PrefectDurability` for agent runs | umbrella §6.2's Prefect COMPOSE row; Phase E | the first Pydantic AI agent that runs inside a fleet-owned `@flow` |
| `UsageLimits` beside `mahavishnu/core/budget.py` | nobody yet | an agent path needs a per-call request or USD cap. The budget module has per-run token, turn and wallclock caps and no request or USD cap |
| `ResolveModelId` for `resolve_model_id` | the routing implementation plan | Option D's model resolution lands |
| `LLMMessage.tool_call_id` and stream usage fields | umbrella D10 | D10's recorded trigger: the first fleet component that needs a tool-calling loop on a native model path. This plan does not choose a D10 option |
| A real health probe in Oneiric's MCP adapter registry | nobody | the registry stores records, not instances (`oneiric/mcp/adapter_registry.py:494-535`), so `health()` needs an instantiation path it does not have |
| Mahavishnu's own replace rows | umbrella Phases F, H, I, J, K, T | already phased there |
| The Kit | nobody | compiled bytecode plus a Node build; no code-level assessment is possible |

## 6. Required Code Changes

| Repository | Path | Change |
|---|---|---|
| mahavishnu | `docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md` | seven corrections (Phase 1) |
| mahavishnu | `docs/decisions/2026-11-27-native-llm-routing-service.md` | two corrections (Phase 1) |
| mahavishnu | `docs/decisions/2026-12-06-pydantic-ai-posture.md` | `status: active`, set by the operator on 6 December 2026 |
| mahavishnu | `pyproject.toml:392`, `uv.lock` | `ai` group's `pydantic-ai-slim` clause at `~=2.79`, and the lock moved up to 2.80.0 (the operator's, not a phase's; done 2026-12-09). **The clause and the lock landed in the same change**: a clause at `~=2.79` with a lock at 2.77.0 makes `uv lock` and `uv sync` fail, so the clause cannot land ahead of the resolution it demands |
| session-buddy | `session_buddy/memory/extraction_model.py` | new: the model and agent seam (Phase 3) |
| session-buddy | `session_buddy/memory/entity_extractor.py` | typed `Agent`, explicit offline path, no outer catch-all, no `assert`, two log lines (Phases 2, 3, 4) |
| session-buddy | `session_buddy/settings.py` | `EntityExtractionConfig.mode` (Phase 3) |
| session-buddy | `session_buddy/pyproject.toml` | `pydantic-ai-slim~=2.79` (Phase 3) |
| session-buddy | `session_buddy/mcp/tools/advanced/entity_extraction_tools.py`, `session_buddy/app_monitor.py` | handle the raise (Phase 3) |
| session-buddy | `session_buddy/llm/` | delete `base.py`, `security.py`, `providers/`; keep `models.py` (Phase 4) |
| session-buddy | `session_buddy/llm_providers.py:575` | stale comment (Phase 4) |
| session-buddy | seven test files, plus `LLMEntityExtractor`'s tests | delete or rewrite (Phase 4) |
| oneiric | `adapters/bootstrap.py`, `adapters/metadata.py`, `actions/metadata.py` | three seams (Phase 5) |
| crackerjack | `crackerjack/adapters/ai/base.py`, `unified.py`, `registry.py`, `cli/handlers/provider_selection.py` | delete the fixer, keep the provider table (Phase 6) |

## 7. Validation Matrix

Every command runs from the directory named in its first column.

| Check | Command | Expected | Evidence |
|---|---|---|---|
| Frontmatter schema (`~/Projects/mahavishnu`) | `.venv/bin/python scripts/audit_doc_frontmatter.py` | exit 0 | this plan's and the decision record's frontmatter |
| Fleet floor (`~/Projects/mahavishnu`) | `rg -n 'pydantic-ai-slim' pyproject.toml` | the `ai` group's requirement reads `~=2.79` at `:406` — the other matches are comments, and the class-4 carve-out entries were deleted on 2026-12-18 (`pyproject.toml:1228-1232`); `uv.lock` resolves 2.83.0 (verified 2026-12-28) | rule 3; the operator's edit, made on 2026-12-09 |
| Plan index in sync (`~/Projects/mahavishnu`) | `.venv/bin/python scripts/regenerate_plan_index.py --check` | exit 0, once this plan is tracked | `docs/plans/PLAN_INDEX.md` |
| Umbrella corrections (`~/Projects/mahavishnu`) | `rg -n 'pyproject\.toml:159' docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md` | no matches (six before Phase 1 landed, 2026-12-28) | Phase 1 |
| Extraction measurement (`~/Projects/session-buddy`) | `.venv/bin/pytest tests/unit/memory/test_entity_extractor.py -q -k outcome` | green | Phase 2 |
| Extraction tests (`~/Projects/session-buddy`) | `.venv/bin/pytest tests/unit/memory/test_entity_extractor.py tests/unit/test_entity_extractor_fallback.py -q` | green, including the anti-regression test | Phase 3 |
| Deletion sweeps (`~/Projects/session-buddy`) | the two `rg` commands in Phase 4's Demonstrable by | no matches; the first matches 9 lines and the second 115 today | Phase 4 |
| Oneiric seams (`~/Projects/oneiric`) | `.venv/bin/python -m pytest tests/unit/test_adapter_metadata.py -q` | green, with the catalogue guard | Phase 5 |
| Oneiric first-call cost (`~/Projects/oneiric`) | `.venv/bin/python -c "import time; from oneiric.adapters.bootstrap import builtin_adapter_metadata as b; t=time.perf_counter(); b(); print(time.perf_counter()-t)"` | below the pre-change figure recorded in the same command | Phase 5, item 1 |
| Crackerjack guards (`~/Projects/crackerjack`) | the two commands in Phase 6's Demonstrable by | no matches, and exit 0 | Phase 6 |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| The fleet carries two resolutions of `pydantic-ai-slim` while repositories adopt the floor at different times | certain until every repository has moved | the clause and the lock move are the operator's, per repository; mahavishnu moved on 2026-12-09, and Phase 3 records the version its own lock resolves |
| A schema failure that used to be silent now reaches a caller | high, by design | Phase 3 task 8 makes both callers handle it; the MCP tool returns an envelope and the app_monitor task gets a done-callback |
| A fallback storm costs more than the token limit bounds | medium | `UsageLimits` carries `cost_limit` as well as `total_tokens_limit`; note that `request_limit` does not count fallback attempts and `RetryOnModelErrors` gives each model `max_attempts=3` |
| A hung provider call has no wallclock bound | medium | Phase 3 task 4 keeps `asyncio.wait_for(..., timeout=self.timeout_s)` |
| The `mcp` extra's cap on fastmcp puts a second gate in front of the carve-out's emergency path for fastmcp | certain while the cap holds, and invisible until it matters | the cap (`fastmcp-slim[client]<4.2.6`, from pydantic-ai-slim 2.78.0) excludes the fastmcp releases at or above 4.2.6 — the ones the carve-out exists to admit — and the cap is what binds now: the lock holds fastmcp 4.2.5, published outside the window, so the fastmcp carve-out is inert and the cap, not the window, is the obstacle. uv resolves one version per package for the whole lock, so the cap decides the version every install takes — including `uv sync --no-dev`, which is what the MCP server runs on — and the lock gains `authlib` 1.9.11 in the process. A fastmcp fix is remedied by moving pydantic-ai-slim, or by this repository's own `[tool.uv] override-dependencies` (dropping the `mcp` extra is a third way, but it is a code change: the adapter imports `pydantic_ai.mcp.MCPToolset`), which this repository already uses to hold `websockets>=17.1,<18.0` against prefect's cap — the specifiers must be written out, because an override stands in place of the declared requirement: `fastmcp>=4.2.6,<5` and `fastmcp-slim[client,server]>=4.2.6,<5`, both ceilings kept and the `server` extra too, because `fastmcp` 4.2.5 requires `fastmcp-slim[client,server]==4.2.5` exactly; the decision record names the coupling |
| A minor floor drifts when a new 2.x ships: a slim-only repository moves on a lock refresh, a harness repository stays at the version its own harness pins | certain, by the choice of a minor floor | none; this is what `~=2.79` accepts. On 6 December 2026, 2.79.0 was the newest 2.x, but the dependency cooldown still excluded it — it was not admissible until 2026-12-11T21:58:48Z — so no repository resolved the harness's pin then either; on 9 December 2026 the harness published 0.80.0 (pinning 2.80.0) and 2.80.0 followed it. The cooldown still governs when a lock may take either: 2.79.0 is admissible from 2026-12-11T21:58:48Z and 2.80.0 from 2026-12-16T01:14:36Z. Mahavishnu took 2.80.0 on 2026-12-09 under the operator's authorisation, carved out of the cooldown; without that carve-out the floor would have been unsatisfiable until 2026-12-16T01:14:36Z rather than stale |
| Oneiric work collides with the routing plan's Session-Buddy step or with another session's Fleet Standardisation work | medium | Phase 5 names the files it touches and the collisions it does not; check before starting |
| Deleting the legacy provider layer removes a re-entry point if Oneiric's transport stops sufficing | low | D14's option (b) argument is recorded; the operator confirmed the deletion on 6 December 2026 |
| Deleting Crackerjack's whole `adapters/ai/` package breaks `--select-provider` | high if the phase is read carelessly | Phase 6 keeps the provider table and its second guard imports the handler |
| Phase 1 rewrites history in a 4,851-line plan | low | the task says correct the present tense only, keep the dated measurements, and leave the Pax `0.77.0` alone |
| The six-way routing duplication stays unmeasured | certain, by choice | recorded in the decision record's Consequences; the routing plan is where it belongs |

## 9. Decision Rule

This plan is done enough when all five hold:

1. The umbrella plan and the routing record no longer contradict the tree on
   the corrections Phase 1 names, and D3 reads as answered.
2. Session-Buddy's extraction either returns a typed result or fails loudly,
   its label names the model that served, and the offline path is chosen by
   configuration.
3. No module in Session-Buddy advertises a provider path the fleet does not
   have.
4. Each Oneiric seam has a caller inside Oneiric or a recorded trigger.
5. Crackerjack's fixer is gone and its provider table still imports.

If scope pressure forces a cut, cut Phase 6 first, then Phase 5's
unconditional items, then Phase 3. Never cut Phase 1 or Phase 2: the first
keeps the record honest, and the second keeps a behaviour change from shipping
unnoticed. If a gate never opens, the phase stays unstarted and its row in
§5.1 says what the wait costs.

## 10. Index and execution index

`docs/plans/PLAN_INDEX.md` and `docs/plans/EXECUTION_INDEX.md` are generated.
Never hand-edit either. The plan-index generator reads the **git-tracked**
corpus, so this plan cannot appear in the index while it is untracked. The
operator's sequence is: `git add` the plan, then
`python scripts/regenerate_plan_index.py`. The execution index additionally
needs the operator manifest, so it is not regenerated from this plan.

## 11. Related documents

- `docs/decisions/2026-12-06-pydantic-ai-posture.md`: the decision this plan
  implements.
- `docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md`: the
  umbrella plan, 20 phases, 13 open operator decisions.
- `docs/plans/2026-11-28-native-llm-routing-service-implementation.md`: the
  routing service that will own model selection, and whose Task 19 owns
  Session-Buddy's embedding declaration.
- `docs/plans/2026-11-19-fleet-standardisation.md`: the owner of the fleet
  embedding width.
- `docs/decisions/2026-11-28-pax-and-bodai-memory.md`: how a Pax agent reaches
  Kit memory, and the three edits it still owes.
- `docs/decisions/wire-up-contract.md` and `docs/plans/TEMPLATE.md`: the
  contract and the shape this plan follows.
