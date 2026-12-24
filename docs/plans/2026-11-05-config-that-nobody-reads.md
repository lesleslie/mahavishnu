---
status: complete
role: implementation
kind: plan
date: 2026-11-05
last_reviewed: 2026-12-23
superseded_by:
topic: config-that-nobody-reads
title: "Config that nobody reads — a settings/ sweep for the dead-knob pattern"
requirements:
  - id: REQ-DEAD-001
    title: "No documented config knob is inert"
  - id: REQ-DEAD-002
    title: "A YAML key and the code that implements it cannot disagree"
  - id: REQ-DEAD-003
    title: "A config file that no code loads is removed or wired"
---

# Config that nobody reads — a `settings/` sweep for the dead-knob pattern

> **Bifrost knob retired 2026-11-28.** The Bifrost gateway was shut down on
> 2026-11-27 and is no longer used by the fleet. §3's `bifrost.route_qwen_code: true` finding was already "this does nothing" because `BifrostConfig` was
> deleted from `mahavishnu/core/config.py`; it is now dead twice over — the
> knob and the gateway it named are both gone. The whole `bifrost:` config
> block is retired with the gateway, and `ONEIRIC_BIFROST_ENABLED` (which is
> `false` in `~/.zshenv` as of 2026-11-27) becomes the last Bifrost-shaped
> setting to be swept. See
> `docs/decisions/2026-11-27-native-llm-routing-service.md` rule 10.

> **Why this plan exists.** The jot recorded 2026-11-02 (`4abc180f…`) said:
> *"Both baselines independently wrote YAML-parsing machinery against
> `settings/models.yaml`, a file no production code loads. Whatever the
> ladder's final numbers, that duplication is real and recurring."*
>
> The `models.yaml` half was fixed on 2026-11-05
> (`docs/plans/.archive/2026-11-05-yaml-backed-model-routing.md`): the file is now the
> authoritative routing, loaded by `core/model_routing.py`.
>
> This document records the sweep that was never run: **does the same pattern
> recur elsewhere in `settings/`?** It does — in two whole files and nineteen
> top-level keys of a third. The audit result is §4; the proposed remediation
> is §5.
>
> **Phases 1–4 landed 2026-12-23 in `e6ebfa9ce`** (merged from
> `feat/config-sweep-remaining`). Re-verified 2026-12-23 against the
> post-sweep tree:
>
> - **Phase 1 (REQ-DEAD-001):** the loader warns on unknown top-level keys at
>   `mahavishnu/core/config.py:3862-3868` and on unknown sub-keys at
>   `mahavishnu/core/config.py:4274-4278`, naming the key and section. Tests:
>   `tests/unit/test_config.py:623-715` (`test_unknown_top_level_key_warns`,
>   `test_unknown_subkey_warns_with_section_and_key`,
>   `test_known_keys_do_not_warn_unknown`,
>   `test_shipped_config_emits_no_dropped_key_warnings`).
> - **Phase 2 (REQ-DEAD-003):** `settings/embeddings.yaml` is wired through
>   `mahavishnu/core/embeddings_oneiric.py` (`_read_yaml_section` reads the
>   nested `embeddings:` block; `EmbeddingConfig.load()` layers
>   `mahavishnu.yaml`, `embeddings.yaml`, `local.yaml`). `settings/agno_teams/*.yaml`
>   is wired through `mahavishnu/cli/team_cli.py` (`team create --config` takes a
>   YAML path or a bare name under `agno.teams_config_path`).
> - **Phase 3 (REQ-DEAD-001, REQ-DEAD-002):** dead YAML keys removed from
>   `settings/mahavishnu.yaml` and `settings/mahavishnu.yaml.example` (including
>   `bifrost:`, `runpod_pool:`, `worker_contract:`, `pi_pool.default_model`);
>   `caller_quota` reconciled to `60`/`60` in YAML and read by `pools/manager.py`;
>   `task_orphan_sweeper` values passed through `mahavishnu/mcp/lifecycle.py`.
> - **Phase 4 (REQ-DEAD-001):** `docs/CONFIGURATION.md` rewritten to describe
>   only keys with a consumer.
>
> Requirement markers (`# req: REQ-DEAD-001/002/003` comments and
> `@pytest.mark.req(...)` markers) were added on 2026-12-23 in the close-out
> change, after the `e6ebfa9ce` landing.
>
> **Status `complete` (2026-12-23, tracked-repo scope).** The §9 Decision Rule is
> met: the six INERT keys in tracked `settings/registry_metadata.yaml`
> (`version`, `schema`, `last_updated`, `sources`, `phase_order`,
> `requires_python_pin`) were deleted, leaving READ 9 (tooling) / INERT 0.
> `server_name` is live (read via `app.config` in `mcp/server_core.py:224,265,456`
> and `mcp/tools/health_tools.py:78-85`). Phase 5 (sibling-repo sweep) remains
> deferred, `AdapterRegistryConfig` stays owned by the control-plane plan, and
> the untracked operator-local `settings/registry_metadata.local.yaml` is an
> operator-owned residual — see §11.

## 1. Outcome

No key in `settings/` describes a knob the code does not have, and no
document tells an operator that a key is live when it is not.

Success signal: a sweep of `settings/` reports zero INERT keys, and
`docs/CONFIGURATION.md` describes only keys that a reader can find a consumer
for.

For settings used by an acceptance demo, the sweep also requires live
readback: the running service must report the resolved value, and the demo
must show the setting affecting the route, provider, profile, or health
result it claims to control. This closes the gap between configuration
validation and ecosystem behaviour.

## 2. Goals

1. Every key in `settings/` is READ, or is documented as inert (REQ-DEAD-001).
2. A YAML key and the code that implements it cannot disagree (REQ-DEAD-002).
3. A config file that no code loads is removed or wired (REQ-DEAD-003).

## 3. Non-Goals

1. **Not** changing any runtime behaviour in this plan. The findings below
   need per-key decisions (wire it, delete it, or document it as inert);
   those decisions are §5, and each is a separate piece of work.
2. **Not** auditing `config/` (Bifrost, Prometheus), `.mcp.json`, or the
   sibling repos' settings. (The `config/bifrost/` tree is deleted with the
   gateway on 2026-11-27; nothing in it is left to audit.)
3. **Not** re-auditing `settings/models.yaml` — that file was fixed on
   2026-11-05 and is now live.

## 4. Current Findings

Audited 2026-11-05 (line references re-anchored 2026-12-23 against the
post-sweep tree; the verdicts below are the 2026-11-05 audit record, with
items resolved in `e6ebfa9ce` marked **Resolved**). Method: enumerate every
key programmatically
(`yaml.safe_load` + `model_fields` introspection against
`mahavishnu/core/config.py`), then grep `mahavishnu/`, `scripts/`, `tests/`,
`docs/` and `config/` for the key name and for the section accessor.

**How `mahavishnu.yaml` and `local.yaml` bind** — the mechanism that makes
the dead knobs *silent*:

- `mahavishnu/core/config.py:3862-3868` merges oneiric's extras into
  `MahavishnuSettings` **only if the key is a declared field**. A top-level
  YAML key that is not a declared field is dropped before it reaches the
  settings object at all (and, since Phase 1, logged as a WARNING).
- `config.py:3892-3910` → `_filter_subconfig_keys()` (`config.py:4233-4283`)
  drops unknown *sub*-keys of declared sections, failing soft (warning at
  `:4274-4278`).
- `config.py:3206-3210` — `MahavishnuSettings.model_config` is
  `extra="allow"`, so anything that does reach the constructor is accepted
  without error.

So a wrong key name produces no warning, no log line, and no test failure.
That is the whole mechanism of this failure mode.

### 4.1 Verdicts per file

| File | Git | READ | READ (test-only) | VALIDATED ONLY | INERT |
|---|---|---|---|---|---|
| `settings/embeddings.yaml` | tracked | 0 | 0 | 16 | 0 (functionally all 16 dead) |
| `settings/agno_teams/code_review.yaml` | tracked | 0 | 0 | 0 | 10 (whole file) |
| `settings/agno_teams/research.yaml` | tracked | 0 | 0 | 0 | 11 (whole file) |
| `settings/mahavishnu.yaml` | tracked | 24 (+5 partial) | 0 | 0 | 19 top-level (+7 sub-keys) |
| `settings/local.yaml` | untracked | 7 | 0 | 0 | 0 |
| `settings/ecosystem.yaml` | untracked | 5 + 10/repo + 4/role | 0 | 1 | 2 + 1/repo |
| `settings/repos.yaml` | untracked | 6 (fallback only) | 0 | 2 | 1 |
| `settings/registry_metadata.yaml` | tracked | 9 (tooling) | 0 | 0 | 0 (six deleted 2026-12-23) |
| `settings/registry_metadata.local.yaml` | untracked | 7 (tooling) | 0 | 0 | 5 |
| `settings/crackerjack.yaml` | tracked | 1 (cross-repo) | 0 | 0 | 0 |

The four untracked files are gitignored operator-local state. They are
audited because they are live on disk, but a finding against them is a
finding against a local copy — `settings/*.example` is the tracked stand-in.

### 4.2 Top findings, most severe first

1. **`settings/agno_teams/*.yaml` are never loaded by any production path.**
   **Resolved in Phase 2 (2026-12-23).** The knob that should point at them,
   `agno.teams_config_path` (`config.py:496`, default `settings/agno_teams`),
   had **zero production readers** — only two test assertions. The loader
   `create_team_from_yaml` (`mahavishnu/engines/agno_teams/manager.py:226`)
   requires an explicit path; `mahavishnu team create --config` now loads a
   YAML path or a bare name under `agno.teams_config_path`
   (`mahavishnu/cli/team_cli.py:230-279`). Production goal teams are still
   built in code at `mahavishnu/engines/goal_team_factory.py:296-320`.
   `docs/CONFIGURATION.md:409` now describes the knob as the directory
   `mahavishnu team create --config <name>` loads.

2. **`settings/embeddings.yaml` is never opened by any code.**
   **Resolved in Phase 2 (2026-12-23).** The only reference had been
   `mahavishnu/core/unified_config.py:34` with an **empty** required-key list
   — the file was syntax-checked and nothing more. `CLAUDE.md:312` and
   `docs/CONFIGURATION.md:110` present it as the live embedding model
   configuration. Compounding it: the `EmbeddingConfig` loader used to parse
   the YAML **top level**, so the nested `embeddings:` block — and the
   `embeddings:` block in `mahavishnu.yaml` — were unreachable.
   `mahavishnu/core/embeddings_oneiric.py:102-130` now reads the nested
   section and `EmbeddingConfig.load()` layers `mahavishnu.yaml`,
   `embeddings.yaml`, and `local.yaml`.

3. **`bifrost.route_qwen_code: true` does nothing.**
   **Resolved (2026-11-28 / Phase 3, 2026-12-23).** `BifrostConfig` was
   deleted from `mahavishnu/core/config.py`, so the `bifrost:` key was no
   longer a declared field. `MahavishnuSettings` sets `extra="allow"`
   (`mahavishnu/core/config.py:3209`), so the block was accepted and ignored
   rather than rejected; the Phase 1 warning now flags any reintroduced
   unknown key. The `bifrost:` block was deleted from
   `settings/mahavishnu.yaml` with the gateway. The remedy is settled
   (2026-11-29): drop the key — the gateway was shut down on 2026-11-27 and
   is deleted outright (decision rule 10), so there is nothing for the flag
   to revive.

4. **`caller_quota` is inert, and the YAML disagrees with the code by 60×.**
   **Resolved in Phase 3 (2026-12-23).** `settings/mahavishnu.yaml:425-428`
   now says `default: 60, window_seconds: 60`, matching the code defaults at
   `mahavishnu/pools/manager.py:223-224`, and `PoolManager` reads
   `settings.caller_quota` (`mahavishnu/pools/manager.py:400-408`).
   `docs/CONFIGURATION.md:498-503` documents the reconciled values.

5. **`docs/CONFIGURATION.md` documents ten blocks that nothing reads**
   **Resolved in Phase 4 (2026-12-23).** At the 2026-11-05 audit the doc
   described `verification.*`, `caller_quota.*`, `feature_flags.use_*`,
   `persistence.*`, `worker_contract.*`, `worktree_providers.*`,
   `adapter_registry.*`, `otel_storage.*`, `embeddings.*`, and
   `runpod_pool.*`; only `persistence.postgres_url` had a reader
   (`mahavishnu/cli/metrics_cli.py:53-64`, a direct `yaml.safe_load` that
   bypasses the settings model). The dead blocks were removed from the doc,
   and the surviving keys are described in `docs/CONFIGURATION.md:490-503`.

6. **`task_orphan_sweeper:` is a shadow copy of code defaults.**
   **Resolved (verified 2026-12-19).** The five values (`enabled`, `stream`,
   `consumer_group`, `block_ms`, `count`) were duplicated as constructor
   defaults, and the production wiring passed **none** of them.
   `_load_sweeper_settings()` now reads them (`mahavishnu/mcp/lifecycle.py:215-223`;
   settings at `settings/mahavishnu.yaml:538-543`).

7. **`worker_contract:` is test-only.** **Resolved in Phases 3-4 (2026-12-23).**
   Its single reader was `tests/unit/config/test_worker_contract_settings.py`
   (now asserting `worker_contract` is absent, `:6-10`). `docs/CONFIGURATION.md`
   no longer documents `worker_contract.*`, the non-existent
   `worktree_storage.*` / `idempotency.*` fields, or `pi_pool.default_model`.

8. **`settings/embeddings.yaml` is a stale, renamed mirror of live
   sections.** **Resolved in Phase 2 (2026-12-23):** the stale mirror keys
   were removed; the file now carries only the `embeddings:` fleet block
   (`model`, `dimensions`, `batch_size`) read by `EmbeddingConfig`.

### 4.3 Drift risks — declared in YAML *and* hardcoded in Python

| Key | YAML site | Python site | Consequence |
|---|---|---|---|
| `caller_quota.default` / `.window_seconds` | `mahavishnu.yaml:472-473` (`100`/`3600`) | `pools/manager.py:107-111` (`60`/`60`) | 60× disagreement; YAML ignored |
| `task_orphan_sweeper.*` (5 keys) | `mahavishnu.yaml:704-708` | `mcp/sweepers/task_orphan_sweeper.py:97-103` | exact duplicates; YAML ignored |
| `pools.default_writable_root` | `mahavishnu.yaml:162` | `pools/mahavishnu_pool.py:150-185` | the YAML name is not the field the code reads (`writable_root`), and `PoolConfig` forbids extra |
| `agno_teams` team definitions | `settings/agno_teams/*.yaml` (model `MiniMax-M4`) | `engines/agno_teams/config.py:287-373` (model `claude-sonnet-4-6`) | two divergent copies of the same teams; neither is used in production |
| `embeddings.{provider,model,batch_size,enable_cache}` | `settings/embeddings.yaml:35,45,52,53` | `core/embeddings_oneiric.py:48-80` | two copies; the YAML one is unreachable |
| `runpod_pool.{default_gpu,default_workers,default_endpoint_name,default_dependencies}` | `mahavishnu.yaml:167-173` | — | the values exist nowhere in Python |

Every row was reconciled, wired, or deleted with the key it describes in
`e6ebfa9ce`; sites above are the 2026-11-05 audit positions.

### 4.4 The generalizable lesson

`settings/models.yaml` was not special. It failed the same way these keys
fail: **a key whose name looks plausible, bound by a config loader that
fails soft, consumed by nothing.** The fix that worked there was to make
the file *live* (load it for real) rather than to document it as inert.

For keys with no intended consumer, the equivalent fix is to **delete them**,
not to annotate them — an annotated dead knob is still a trap for the next
reader.

## 5. Implementation Phases

Each phase below is a separate decision. §5.1 is proposed first because it
is the cheapest and because it fixes the recurrence, not just the instance.

### Phase 1: Make the loader loud about unknown keys (REQ-DEAD-001)

**Goal:** a key that binds to nothing produces a warning, so the next dead
knob is visible at startup instead of at audit time.

**Tasks:** in `mahavishnu/core/config.py`, log a WARNING for each top-level
YAML key dropped at `config.py:3863` and each sub-key dropped at
`config.py:4275`, naming the key and the section. Add a test asserting the
warning fires for an unknown key and does not fire for a known one.

#### Integration Contract

- **Triggered from:** `get_settings()` (`mahavishnu/core/config.py:3764`).
- **Returns to / updates:** the logger; no settings state.
- **Demonstrable by:** `pytest tests/unit/test_config.py -k "unknown or known_keys" -v`
  and a startup log line naming the dropped key.
- **Rollback signal:** the warning volume — a config with many stale keys
  would emit a warning storm; suppress per-section after the first.
- **Observability added:** one WARNING per dropped key, naming key + section.
- **Fulfils**: `REQ-DEAD-001`.

### Phase 2: Delete or wire the two unread files (REQ-DEAD-003)

**Goal:** `settings/embeddings.yaml` and `settings/agno_teams/*.yaml` are
either loaded or gone.

**Tasks:** decide per file — delete the file and its `CLAUDE.md` /
`docs/CONFIGURATION.md` mentions, or wire the loader. For `agno_teams`,
wiring means making `agno.teams_config_path` reachable from
`mahavishnu team create`; for `embeddings.yaml`, wiring means fixing the
top-level-vs-nested shape mismatch in `embeddings_oneiric.py:102-130` (which
also affects the `embeddings:` block in `mahavishnu.yaml`).

#### Integration Contract

- **Triggered from:** `mahavishnu team create` / the embeddings loader.
- **Returns to / updates:** `settings/`, `docs/CONFIGURATION.md`,
  `CLAUDE.md`, `settings/README.md`.
- **Demonstrable by:** `pytest tests/unit/engines/test_agno_teams.py -v`,
  `pytest tests/unit/test_team_cli.py -k TestCreateTeamFromConfig -v`,
  `pytest tests/unit/test_core_embeddings_oneiric.py -v`;
  `mahavishnu team create --config settings/agno_teams/research.yaml` prints
  the team's members.
- **Rollback signal:** `audit_orphans.py` flags a newly-orphaned loader.
- **Observability added:** the loader's existing log line names the file it
  loaded.
- **Fulfils**: `REQ-DEAD-003`.

### Phase 3: Reconcile the inert `mahavishnu.yaml` keys (REQ-DEAD-001)

**Goal:** the nineteen inert top-level keys are removed or given a consumer.

**Tasks:** per key, decide. The ones with an obvious intended consumer are
`caller_quota` (values disagree with the code by 60× — decide which is
right, then make the other one read it), `task_orphan_sweeper` (pass the
five values through `mcp/lifecycle.py:215-223`), `bifrost.route_qwen_code`
(**drop the key** — settled 2026-11-29: `BifrostConfig` is deleted and the
gateway is retired, so there is nothing to revive; the `bifrost:` block
goes with it), and `worker_contract`
(its only reader is a test). The remainder —
`server_name`, `cache_root`, `health_ttl_seconds`, `otel_storage`,
`runpod_pool`, `pi_pool`, `embeddings`, `adapter_registry`, `verification`,
`caller_quota`, `feature_flags`, `worktree_providers`, `worktree_storage`,
`idempotency`, `jot`, `goal_teams.goal_parsing`, `goal_teams.limits`,
`hatchet.max_runs`, `workers.default_type`, `workers.timeout_seconds`,
`workers.session_buddy_integration`, `workers.container.runtime`,
`persistence.read_source`, `persistence.task_store_write`,
`persistence.search_write`, `persistence.event_write`,
`pools.default_writable_root`, `health.feed_halflife_seconds` — are
candidates for deletion, subject to a check that no *other* repo or a
deployment script reads them.

#### Integration Contract

- **Triggered from:** `get_settings()`; `docs/CONFIGURATION.md` readers.
- **Returns to / updates:** `settings/mahavishnu.yaml`,
  `docs/CONFIGURATION.md`, `mahavishnu/core/config.py` (delete the now-unused
  fields), `settings/mahavishnu.yaml.example`.
- **Demonstrable by:** the Phase 1 warning stream is empty for the shipped
  config; `pytest tests/unit/test_config.py -q`.
- **Rollback signal:** `audit_orphans.py` flags a settings field that lost
  its last reader.
- **Observability added:** Phase 1's warnings, which become the regression
  detector for this phase.
- **Fulfils**: `REQ-DEAD-001`, `REQ-DEAD-002`.

### Phase 4: Correct `docs/CONFIGURATION.md` (REQ-DEAD-001)

**Goal:** the doc describes only knobs a reader can find a consumer for.

**Tasks:** after Phases 1-3 settle which keys survive, delete the sections
for the deleted keys and mark any deliberately-inert key as inert with the
reason. Fix the fields documented but non-existent —
`worktree_storage.backend_preference` / `.local.base_path` / `.s3.*` /
`.gcs.*`, `idempotency.default_ttl_seconds` / `.pending_timeout_seconds`,
`pi_pool.default_model`.

#### Integration Contract

- **Triggered from:** a reader following the configuration doc.
- **Returns to / updates:** `docs/CONFIGURATION.md` only.
- **Demonstrable by:** every key named in the doc has a consumer greppable
  in `mahavishnu/`.
- **Rollback signal:** n/a — documentation-only phase.
- **Observability added:** none.
- **Fulfils**: `REQ-DEAD-001`.

### Phase 5: Sweep the sibling repos

**Goal:** the pattern is not unique to this repo.

**Tasks:** run the same audit against `oneiric`, `akosha`, `session-buddy`,
`crackerjack`, and `mcp-common` `settings/` directories.

#### Integration Contract

- **Triggered from:** this plan's audit method.
- **Returns to / updates:** sibling repos — cross-repo, separate PRs.
- **Demonstrable by:** a per-repo verdict table like §4.1.
- **Rollback signal:** n/a.
- **Observability added:** none.
- **Fulfils**: n/a — the phase is a read-only sweep of sibling repos' `settings/`; it files no change in this repo and no declared requirement names the sweep.

## 6. Required Code Changes

- [x] `mahavishnu/core/config.py` — warn on dropped top-level and sub-keys — **done in `e6ebfa9ce`:** warnings at `config.py:3862-3868` and `:4274-4278`, marked `# req: REQ-DEAD-001`.
- [x] `mahavishnu/core/config.py` — remove fields whose keys are deleted — **done in `e6ebfa9ce`** (goal-team/worker/jot/pi_pool/otel_storage/worktree_storage/idempotency fields removed; `AdapterRegistryConfig` class retained — owned by the control-plane plan, see §11).
- [x] `mahavishnu/mcp/lifecycle.py` — pass the `task_orphan_sweeper` values — **done (verified 2026-12-19):** `_load_sweeper_settings()` is read and all five values reach `TaskOrphanSweeper` (`mahavishnu/mcp/lifecycle.py:215-223`).
- [x] `mahavishnu/core/embeddings_oneiric.py` — fix the top-level parse, or
  leave the file deleted — **done in `e6ebfa9ce`:** nested `embeddings:` section read (`embeddings_oneiric.py:102-130`).
- [x] `mahavishnu/cli/team_cli.py` — accept a YAML team config, or leave the
  files deleted — **done in `e6ebfa9ce`:** `team create --config` (`team_cli.py:230-279`).
- [x] `settings/mahavishnu.yaml`, `settings/embeddings.yaml`,
  `settings/agno_teams/*.yaml` — delete or complete — **done in `e6ebfa9ce`:** dead keys removed; embeddings.yaml and agno_teams wired.
- [x] `settings/mahavishnu.yaml.example` — track the same removals — **done in `e6ebfa9ce`**.
- [x] `docs/CONFIGURATION.md`, `CLAUDE.md`, `settings/README.md` — correct — **done in `e6ebfa9ce`**.

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence |
|---|---|---|
| `pytest tests/unit/test_config.py -q` | pass | pytest output |
| `pytest tests/unit/engines/test_agno_teams.py -q` | pass | pytest output |
| `python scripts/audit_orphans.py` | no newly-orphaned settings field | script output |
| `python scripts/audit_requirements.py --json` | 0 phantoms, no `REQ-DEAD-*` orphan/unstamped (4 pre-existing `REQ-MCP-*` orphans) | stdout JSON |
| startup log scan for dropped-key warnings | empty for the shipped config (`test_shipped_config_emits_no_dropped_key_warnings`) | pytest output |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| A deleted key was read by a deployment script outside this repo | Medium | Grep the fleet and the sibling repos before deleting; Phase 5 surfaces it |
| Warning noise from a config with many stale keys | High | Collapse to one warning per section |
| A key is deleted while a plan intends to revive it | Medium | Check `docs/plans/` for the key before deleting; record the decision in §5 |
| The doc is corrected but the key stays dead | Medium | Phase 1's warnings are the regression detector; doc edits alone are not the fix |

## 9. Decision Rule

This plan is done when: no key in `settings/` is INERT; every key the
`docs/CONFIGURATION.md` names has a greppable consumer; the two unread files
are loaded or gone; and Phase 1's warnings are empty for the shipped config.
If Phase 1 proves too noisy to ship, cut to Phases 2-4 — deleting the dead
keys is worth doing even without the warning stream.

**Status 2026-12-23:** met for the tracked-repo scope — the six INERT keys in
`settings/registry_metadata.yaml` are deleted. Phase 5 (sibling repos) remains
deferred and the untracked operator-local overlay stays an operator-owned
residual; see §11.

## 10. Known limitations of this audit

- The sub-key diff inside `settings/mahavishnu.yaml` was exhaustive
  (programmatic `model_fields` comparison, which found exactly two
  non-field sub-keys), and every leaf name was grepped across `mahavishnu/`
  and `scripts/`. A leaf with a hit was assumed READ; a coincidental hit (the
  same identifier used for an unrelated concept) could hide an INERT key.
  The INERT list in §4.2 was hand-verified.
- `settings/repos.yaml` is dead at runtime *on this machine* only because
  `settings/ecosystem.yaml` exists. It is a live fallback elsewhere.
- `repos[].mcp` and `repos[].status` are read only by `scripts/` doc
  generators, not by a runtime service. Classified READ (tooling).
- `settings/crackerjack.yaml` is read by the sibling crackerjack repo, and
  only when crackerjack runs with a mahavishnu checkout as its project root
  (`mahavishnu/core/merge_to_main.py:221-244`). If that path is out of band,
  this file is INERT too.

## 11. Residual / deferred (2026-12-23)

- **Phase 5 (sibling-repo sweep) was not performed.** No per-repo verdict
  table exists for `oneiric`, `akosha`, `session-buddy`, `crackerjack`, or
  `mcp-common`; the sweep is deferred to a separate cross-repo task. It files
  no change in this repo and no declared requirement names it.
- **`settings/registry_metadata.yaml`'s six INERT keys are resolved.**
  `version`, `schema`, `last_updated`, `sources`, `phase_order`, and
  `requires_python_pin` were unread by `mahavishnu/`, `scripts/`, and tests,
  and were deleted on 2026-12-23 (plan §4.4: delete dead keys, do not wire
  stale decoration). `tests/unit/test_bodai_registry_paths.py` now pins the
  tracked overlay to the live schema (`repos`, `excluded_repos`,
  `archived_repos`, plus the live per-entry fields).
- **Untracked `settings/registry_metadata.local.yaml` is an operator-local
  residual.** The gitignored copy on this machine still carries `version`,
  `schema`, `last_updated`, and an `archived_on` field; it is not modified
  here. The tracked stand-in
  `settings/registry_metadata.local.yaml.example` had the same dead metadata
  keys removed. Like the operator-local `settings/local.yaml` `bifrost:`
  warning below, this is operator-owned and left to the operator.
- **`server_name` is live, not inert.** The field is declared at
  `mahavishnu/core/config.py:3215` and set at `settings/mahavishnu.yaml:9`;
  production code reads it via `app.config` in
  `mahavishnu/mcp/server_core.py:224,265,456` and
  `mahavishnu/mcp/tools/health_tools.py:78-85`, matching
  `docs/CONFIGURATION.md:156`.
- **`AdapterRegistryConfig` is a dead class owned by the control-plane
  plan** (`mahavishnu/core/config.py:2040`; the `adapter_registry` field was
  removed in `e6ebfa9ce`). Not deleted here — the control plane owns it.
- **Operator-local `settings/local.yaml` warning is operator-owned.** The
  untracked local file carries a top-level `bifrost:` key that emits a
  Phase 1 dropped-key warning; it is not modified here. The tracked config
  is clean (`test_shipped_config_emits_no_dropped_key_warnings` passes).
