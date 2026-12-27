---
status: complete
role: superseded
kind: plan
superseded_by: docs/plans/2026-11-28-native-llm-routing-service-implementation.md
date: 2026-11-25
last_reviewed: 2026-11-25
topic: gpt-6-luna-model-id-update
plan_kind: implementation
requirements:
  - id: REQ-GPT6-001
    title: Active Bifrost routing uses GPT-6 Luna and retains the intended OpenAI fallback
  - id: REQ-GPT6-002
    title: Retired small-embedding and local-Qwen entries are absent from active Bifrost lists and fallbacks
  - id: REQ-GPT6-003
    title: Mahavishnu and Oneiric default provider/team choices use MiniMax/Bifrost rather than local Qwen
---

# GPT-6 Luna and fallback alignment — Implementation Plan

> **Superseded 2026-11-28.** The Bifrost gateway this plan configures was
> shut down on 2026-11-27 and is being deleted:
> `docs/decisions/2026-11-27-native-llm-routing-service.md` §10 removes
> Bifrost "outright, with no compatibility window", and
> `docs/plans/2026-11-28-native-llm-routing-service-implementation.md`
> Task 9 deletes `config/bifrost/` and the CLI surface. The work is over, so
> the document is retained for the chain — but **the `status: complete` it
> carried was false**: none of its mahavishnu-side code changes ever landed
> (`git log --all -S'gpt-6-luna'` is empty for both
> `config/bifrost/config.template.json` and
> `tests/unit/test_bifrost_config_template.py`), and the test counts it
> records ("582 Mahavishnu tests passed", "112 Oneiric LLMSettings passed")
> were never produced against these changes.
>
> Oneiric's half **did** land: `oneiric/adapters/llm/config.py:163-164`
> carries `# req: REQ-GPT6-003` and a MiniMax-only `fallback_chain`.
>
> The model id is not lost. `gpt-6-luna` is the OpenAI fallback leg of the
> YAML-configured provider catalogue that replaces the gateway, owned by
> `docs/plans/2026-11-28-native-llm-routing-service-implementation.md`
> (Phase 1; `:1223` names `openai:gpt-6-luna`). `settings/models.yaml` has
> no `openai` provider today, so that leg is that plan's new work rather than
> a repair of this one. The Bifrost template's policy was brought into line
> with the live seed under
> `docs/plans/.archive/2026-11-29-doc-contradiction-remediation.md` (REQ-DOCDRIFT-001).

> **For agentic workers:** Use `superpowers:executing-plans` or
> `superpowers:subagent-driven-development`. The operator selected Vishnu-pool
> delegation where it can honor the task cwd; after dispatch timed out, local
> execution was explicitly authorized. Preserve the checklist as the recovery
> record.

**Goal:** Align active Bifrost model lists and Mahavishnu/Oneiric defaults with
MiniMax-through-Bifrost routing and GPT-6 Luna failover, without rewriting
historical evidence or changing the live gateway store.

**Architecture:** Bifrost remains responsible for OpenAI outage/quota fallback.
Remove the retired small embedding and local-Qwen entries from active Bifrost
configuration, while leaving explicit local-provider choices available outside
Bifrost defaults. Set Oneiric and Mahavishnu defaults, including Agno team model
choices, so they do not add or select a local-Qwen tier behind the gateway.

**Tech Stack:** JSON configuration, Python/Pydantic, pytest, Markdown, and
read-only SQLite verification.

**Spec:** `docs/specs/2026-11-25-gpt-6-luna-model-id-update-design.md`

## Global Constraints

- Keep GPT-6 Luna as Bifrost's OpenAI outage/quota fallback; do not remove OpenAI.
- Remove `text-embedding-3-small` and `llama-server/qwen3-8b-q4_k_m` from active
  Bifrost model lists, allowlists, and fallbacks; retain
  `text-embedding-3-large` and the semantic-cache width of 3072.
- Do not write to or restart live Bifrost SQLite. Leave its unrouted Qwen
  allowlist entry untouched and report it as an outstanding admin-side item.
- Oneiric's omitted/default fallback chain is `["minimax"]`; explicit
  configured chains remain honoured.
- Mahavishnu's default Agno fallbacks are empty; CloudWorker defaults to
  MiniMax through Bifrost, and Agno/goal-team model defaults are `MiniMax-M3`.
  RunPod is a separately configured optional tier. Explicit local-provider
  choices remain supported.
- Do not change Session-Buddy or Crackerjack's explicit fallback chains.
- Preserve dated GPT-5.6 Luna and small-embedding measurements/configuration as
  historical evidence; do not relabel them as current.
- Leave unrelated pre-existing working-tree changes untouched. Do not commit or
  push as part of this task.

## Review Focus

- **Gateway bypass:** the default CloudWorker path must not retry local Qwen
  after a Bifrost request fails; an explicit `LLAMA_SERVER_URL` opt-in remains
  available and is tested separately.
- **Implicit local fallback:** Agno and Oneiric defaults must be local-provider
  free, while explicitly configured local fallback remains covered by tests.
- **Default team models:** Agno team members and goal-team skills with no model
  override must select MiniMax-M3 and use the configured provider route.
- **Environment leakage:** an ambient `RUNPOD_PUBLIC_ENDPOINT_ID` must not make
  a test expecting the default chain nondeterministic; clear it in that test.
- **Historical model attribution:** old GPT-5.6 Luna and small-embedding records
  remain dated and accurately labelled, not rewritten as current configuration.
- **Live/seed divergence:** verify the local seed and repo template without
  writing the live SQLite store; report the remaining unrouted live Qwen key.

______________________________________________________________________

## 1. Outcome

Active Bifrost configuration uses GPT-6 Luna for OpenAI fallback and no longer
advertises the retired small embedding or local-Qwen fallback. Mahavishnu and
Oneiric default chains route through MiniMax/Bifrost without appending a local
Qwen tier; omitted Agno team model IDs default to MiniMax-M3. Explicit provider
configurations remain opt-in, and historical records retain their original
model attribution.

## 2. Goals

1. Align `config/bifrost/config.template.json` and the local first-run seed on
   GPT-6 Luna, the large embedding model, and no active Qwen provider/fallback.
2. Keep current Bifrost docs and tests consistent while preserving dated GPT-5.6
   Luna evidence.
3. Make Oneiric's generic fallback default MiniMax-only.
4. Make Mahavishnu's generic LLM, Agno, Agno-team, and goal-team defaults
   MiniMax/Bifrost aligned; remove CloudWorker's automatic local-Qwen tier and
   local readiness probe.
5. Prove explicit local-provider overrides and Agno fallback remain available.

## 3. Non-Goals

1. Do not change live Bifrost SQLite or restart the gateway.
2. Do not remove explicit local-provider support from Oneiric or Mahavishnu.
3. Do not change Session-Buddy/Crackerjack's explicit provider chains.
4. Do not change `text-embedding-3-large`, its semantic-cache dimension of 3072,
   or unrelated working-tree changes.
5. Do not rewrite dated GPT-5.6 Luna measurements or older embedding snapshots.

## 4. Current Findings

- The 2026-11-25 read-only live check found all eight Bifrost routing rules use
  `openai/gpt-6-luna` as their OpenAI fallback. The live OpenAI allowlist has
  `gpt-6-luna` and `text-embedding-3-large`; a separate local-server key still
  lists Qwen, but no live route uses it. The live store remains read-only.
- The checked-in template and local seed have been updated for GPT-6 Luna and
  removal of the retired active Bifrost model entries.
- The Bifrost template removes its local-Qwen route tail; direct local-server
  health/dispatch tests remain independent of Bifrost routing.
- The original model-ID-only plan was expanded by the operator to include
  small-embedding/Qwen retirement and Mahavishnu/Oneiric default alignment.
- Oneiric's external worktree is
  `~/.local/state/mahavishnu/worktrees/oneiric/llm-fallback-default-bifrost`.
- Initial Mahavishnu test-first red state: 9 failures, 449 passes. After the
  implementation and explicit opt-in updates to two stale Agno fallback tests,
  the focused run passed 458 tests. Oneiric's focused LLMSettings suite passed
  112 tests using its existing test environment with the worktree on
  `PYTHONPATH`; `uv --locked` could not start because the worktree lockfile is
  stale.

## 4.5 Requirements

```yaml
requirements:
  - id: REQ-GPT6-001
    title: Active Bifrost routing uses GPT-6 Luna and retains the intended OpenAI fallback
  - id: REQ-GPT6-002
    title: Retired small-embedding and local-Qwen entries are absent from active Bifrost lists and fallbacks
  - id: REQ-GPT6-003
    title: Mahavishnu and Oneiric default provider/team choices use MiniMax/Bifrost rather than local Qwen
```

## 5. Implementation Phase

### Phase 1: Align Bifrost configuration and documentation

**Goal:** Make active repo/seed configuration match the GPT-6 Luna policy and
remove the retired Bifrost model entries without touching live SQLite.

### Task 1: Align the Bifrost template, seed, tests, and current guidance

**Files:**

- Modify: `config/bifrost/config.template.json`
- Modify: `~/.config/bifrost/config.json` (local seed only)
- Modify: `config/bifrost/README.md`
- Modify: `tests/unit/test_bifrost_config_template.py`
- Modify: `tests/unit/test_bifrost_verify_gate.py`
- Modify: `tests/integration/test_bifrost_local_provider_e2e.py` (deleted
  2026-12-26 with the retired gateway's control plane — the superseding
  plan's Task 9 removed
  `tests/integration/test_bifrost_local_provider_e2e.py`)
- Modify: `tests/integration/test_bifrost_semantic_cache_e2e.py` (deleted
  2026-12-26 with the semantic cache — the superseding plan's Task 8
  removed `tests/integration/test_bifrost_semantic_cache_e2e.py`)
- Modify: `docs/plans/2026-11-19-fleet-standardisation.md`

**Interfaces:**

- Consumes: Bifrost's JSON schema and the current OpenAI/MiniMax route policy.

- Produces: a seed/template that use GPT-6 Luna and `text-embedding-3-large`,
  contain no active small-embedding/Qwen entries, and preserve truthful history.

- [x] **Step 1: Pin the expanded Bifrost contract in tests.** Tests now assert
  the GPT-6 fallback, no local-Qwen route tail, no small-embedding or Qwen
  allowlist entry, and continued large-embedding semantic-cache configuration.

- [x] **Step 2: Update template and local seed.** Preserve GPT-6 as OpenAI
  fallback, remove the active retired entries, align the seed's eight fallback
  arrays with the template, and leave live SQLite untouched.

- [x] **Step 3: Update current docs and dated snapshot.** Identify current GPT-6
  state while preserving dated GPT-5.6 Luna measurements and prior snapshots.

- [x] **Step 4: Run focused Bifrost tests and validate JSON.** The Bifrost tests
  are included in the 458-passed Mahavishnu focused run; template and seed were
  parsed and checked for retired active entries.

**Exit criteria:** Active template/seed model and fallback assertions pass;
semantic-cache model/dimension remain intact; historical entries retain their
actual dates/model IDs; no live SQLite write occurs.

#### Integration Contract

- **Triggered from**: Bifrost first-run seed/bootstrap and routing rules loaded
  from `config/bifrost/config.template.json`.
- **Returns to / updates**: Future seed/bootstrap inputs and current operator
  guidance; live SQLite remains outside this change.
- **Demonstrable by**: `tests/unit/test_bifrost_config_template.py`,
  `tests/unit/test_bifrost_verify_gate.py`, the focused Bifrost integration
  tests, JSON parsing, and a read-only query of `config.db` (REQ-GPT6-001, REQ-GPT6-002).
- **Rollback signal**: A focused contract test fails, the semantic-cache model
  or dimension changes, or GPT-6/large-embedding entries disappear from active
  configuration.
- **Observability added**: None; runtime behavior is configuration-driven and
  the gateway's existing request logs remain authoritative.

### Phase 2: Align Oneiric and Mahavishnu defaults

**Goal:** Ensure default provider chains do not add a direct local-Qwen retry
behind Bifrost's own fallback.

### Task 2: Remove implicit local-Qwen fallback from shared defaults

**Files:**

- Modify: `oneiric/adapters/llm/config.py` in the external Oneiric worktree
- Modify: `tests/adapters/llm/test_llm.py` in the external Oneiric worktree
- Modify: `mahavishnu/core/config.py`
- Modify: `mahavishnu/workers/cloud_worker.py`
- Modify: `mahavishnu/engines/agno_adapter_impl.py`
- Modify: `mahavishnu/engines/agno_teams/config.py`
- Modify: `mahavishnu/engines/goal_team_factory.py`
- Modify: focused Mahavishnu config, Agno-team, goal-team, and CloudWorker tests

**Interfaces:**

- Consumes: Oneiric `LLMSettings`, Mahavishnu `AgnoLLMConfig` and `LLMConfig`,
  CloudWorker's provider builder, and the existing Bifrost router.

- Produces: Oneiric default chain `['minimax']`; Agno default fallback list `[]`;
  generic OpenAI default `gpt-6-luna`; generic LLM and omitted team-member model
  defaults `MiniMax-M3` through the configured provider; CloudWorker default
  chain `['minimax']`, with optional separately configured RunPod and explicit
  local-provider support.

- [x] **Step 1: Pin the new defaults in tests.** Tests expect MiniMax-only
  Oneiric defaults, empty Agno fallbacks, GPT-6 Luna for OpenAI, MiniMax-M3
  defaults for Agno/goal-team models, and no local provider/probe in
  CloudWorker's default chain. An explicit `LLAMA_SERVER_URL` opts the worker
  into a local tier after the existing MiniMax/RunPod order.

- [x] **Step 2: Run tests to establish the red state.** Mahavishnu showed 9
  expected failures and 449 passes with old source defaults. The first Oneiric
  `uv --locked` invocation stopped before test collection because the lockfile
  was stale.

- [x] **Step 3: Implement the smallest source changes.** Oneiric defaults and
  YAML omissions now resolve to MiniMax only; Mahavishnu config, CloudWorker,
  Agno teams, and goal-team defaults no longer select local Qwen implicitly.

- [x] **Step 4: Run focused suites.** The final rerun passed 582 Mahavishnu
  Bifrost/config/Agno/CloudWorker/team/goal-team unit tests; the separate
  config-validator CLI/library/MCP suite passed 89 tests; Oneiric LLMSettings
  passed 112 tests with the worktree source on `PYTHONPATH`.

- [x] **Step 5: Finish targeted lint and requirement audits.** Ruff passed on
  changed Python files with the known baseline TRY002 isolated at
  `tests/unit/test_agno_adapter_impl.py:103`. All three plan IDs are referenced
  with no target orphans/phantoms; the full audit reports six pre-existing
  orphans elsewhere. The orphan audit found no new symbols in this task; its
  broader inventory contains pre-existing findings.

**Exit criteria:** Default chains do not include local Qwen; explicit local
fallback remains test-covered; all focused tests pass; no consumer's explicit
chain is changed.

#### Integration Contract

- **Triggered from**: Mahavishnu CloudWorker, Agno, Agno-team, and goal-team
  model construction, plus Oneiric `LLMSettings` default or YAML loading.
- **Returns to / updates**: Requests routed through MiniMax/Bifrost; Bifrost
  performs its configured GPT-6 Luna OpenAI failover. Explicit provider chains
  remain caller-controlled.
- **Demonstrable by**: CloudWorker, Agno, Agno-team, and goal-team unit tests,
  `tests/adapters/llm/test_llm.py` in the Oneiric worktree, and an audit that
  confirms no dead/unused new code was introduced (REQ-GPT6-003).
- **Rollback signal**: A default chain includes `llama_server`, a Bifrost-routed
  request bypasses the gateway, or an explicitly configured provider chain
  stops being honored.
- **Observability added**: None; CloudWorker retains provider health reporting
  and Bifrost retains its existing routing/request logs.

## 6. Validation Matrix

| Tool / command | Expected outcome | Evidence |
|---|---|---|
| Parse Bifrost template and local seed | Valid JSON; 8 rules use GPT-6; large embedding at 3072; no active small/Qwen entries | Passed for both JSON files |
| Focused Mahavishnu Bifrost/config/Agno/CloudWorker/team/goal-team unit suite | Provider and model-default contracts pass | 582 passed (46.72s; final rerun after explicit local opt-in) |
| Config-validator CLI/library/MCP unit suite | Omitted generic URL does not fail validation; explicit URLs remain checked | 89 passed (28.03s) |
| Focused Oneiric tests | LLMSettings default and explicit-chain tests pass | 112 passed with external worktree selected on `PYTHONPATH` |
| Final-review CloudWorker suite | MiniMax-only default; explicit local opt-in after existing tiers; missing MiniMax key reaches the local provider through `FallbackChain` | 22 passed |
| Final-review live route checks | Read route targets, fallbacks, and CEL from authoritative SQLite in `mode=ro`; no service writes | 2 passed; all eight live routes target MiniMax and each live fallback array is exactly `openai/gpt-6-luna` |
| Ruff on changed Python | No new diagnostics; earlier Task 2 test has the baseline TRY002 finding at line 103 | Final-review Python files pass unfiltered; prior changed-file run passed with only the baseline TRY002 ignored |
| Read-only live SQLite query | Eight routes use MiniMax targets and GPT-6 Luna-only fallback arrays; separate unrouted Qwen allowlist entry remains | Confirmed by selected route fields; no keys or credential/value columns read and no writes |
| `scripts/audit_requirements.py --plans docs/plans --root ~/Projects/mahavishnu --include-tests` | This plan's IDs have no target orphans/phantoms | 300 declarations, 494 references, 6 pre-existing orphans, 0 phantoms, 9 external, 0 unverified, 11 unstamped; all three REQ-GPT6 IDs referenced |
| `scripts/audit_orphans.py` | No newly introduced orphan symbols | 149 files / 510 symbol findings; only pre-existing scoped findings are DistillSettings/JotRetrySettings in core/config and create_crew/execute_task_batch in agno_adapter_impl; no new CloudWorker, config_validator, or goal_team_factory symbols |
| `git diff --check` | No whitespace errors | Passed for all scoped Task 2 and final-review paths |
| Historical-reference search | Old model references are dated history or explicit local-provider material, not active Bifrost entries | Reviewed; README's April 2026 snapshot restored to GPT-5.4 mini and dated explicitly |

Suite counts above are separate command results and can overlap; do not sum them
as a total. The initial 580-test run predates the final-review additions, which
were separately verified with the 22-test CloudWorker suite and two read-only
route checks.

## 7. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| A historical measurement is relabelled as GPT-6 Luna | Medium | Preserve dates and old model attribution; search every remaining reference. |
| A local Qwen fallback still bypasses Bifrost through a default chain | Medium | Assert exact Oneiric and CloudWorker defaults and no local provider in the chain. |
| Live store and local seed differ on the remaining local-server key | Medium | Keep the live store read-only and report the unrouted Qwen allowlist entry for admin handling. |
| Test results depend on developer-shell RunPod configuration | Low | Clear `RUNPOD_PUBLIC_ENDPOINT_ID` in default-chain tests. |

## 8. Decision Rule

Complete when the template and local seed are valid and aligned, focused
Mahavishnu and Oneiric tests pass, no default chain adds local Qwen, historical
evidence remains accurate, live SQLite was not modified, and outstanding audit
results and the live Qwen allowlist distinction are reported plainly.
