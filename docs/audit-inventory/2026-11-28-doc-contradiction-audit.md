---
status: complete
role: canonical
kind: audit
date: 2026-11-28
last_reviewed: 2026-11-28
superseded_by:
topic: doc-contradiction-audit
title: "Documentation contradiction and drift audit — 2026-11-28"
---

# Documentation contradiction and drift audit — 2026-11-28

**Date:** 2026-11-28
**Scope:** every plan, spec, ADR, decision, runbook, tracker and root doc in
`mahavishnu`, plus the claims they make about the five sibling repos.
**Mode:** read-only. No file in the repository was modified by this audit.

## Summary

The corpus is **structurally sound but factually stale**. Frontmatter conforms
everywhere, the machine gates are wired, and the lifecycle vocabulary is
applied consistently — but the *narrative* layer has drifted from the *code*
layer badly enough that an agent following the docs will call tools that do not
exist, install dependency groups that do not exist, and read configuration keys
the settings model does not accept.

The failures concentrate in three places:

1. **`CLAUDE.md` is the most-cited document in the ecosystem and is wrong in
   at least nine specific places.** It is the file every agent loads first, so
   each error propagates into every session.
2. **Deleted surfaces are documented as live.** Removed worker backends,
   removed MCP tools, removed config keys, removed dependency groups.
3. **The docs describe a fleet that is not running.** Four WebSocket servers
   labelled "Production Ready" or "already deployed" are bound to nothing.

No finding required a judgement call about intent: every one is a pair of
documents (or a document and the code) that cannot both be true.

### Totals

**259 findings** across twelve partitions — 5 BLOCKER, 116 MAJOR, 138 MINOR — plus
roughly 15 further findings made directly in the parent session.

| Partition | Total | Blocker | Major | Minor |
|---|---:|---:|---:|---:|
| Root docs, `CLAUDE.md`, `AGENTS.md`, `README.md` | 44 | 0 | 21 | 23 |
| Cross-cutting invariants sweep | 35 | 0 | 15 | 20 |
| Runbooks and operational docs | 27 | 2 | 15 | 10 |
| Status-tracking corpus (feature-tracking, followups, initiatives) | 21 | 0 | 12 | 9 |
| Cross-repo claims (five sibling repos) | 21 | 0 | 5 | 16 |
| Completed plans and the archive boundary | 18 | 0 | 9 | 9 |
| Specs | 17 | 1 | 8 | 8 |
| Partial and draft plans | 16 | 0 | 5 | 11 |
| Active platform / routing / Python plans | 15 | 0 | 5 | 10 |
| Active MCP-surface plans | 13 | 2 | 8 | 3 |
| Decisions layer | 13 | 0 | 5 | 8 |
| ADRs | 19 | 0 | 8 | 11 |
| **Total** | **259** | **5** | **116** | **138** |

## The BLOCKERs

Five findings have a consequence beyond a documentation inaccuracy. They fall
into two classes, and the distinction matters for triage:

- **A–C are live.** Something is wrong *right now*; following the docs today
  causes harm.
- **D–E are latent.** A plan, if implemented as written, would break the gate
  it is meant to install. Nothing is broken yet, but the next agent to pick up
  those plans breaks it.

### BLOCKER A — `mahavishnu bifrost rebootstrap` reverts the operator's live Bifrost config to a retired policy, and a tracked test enforces the old policy

**`mahavishnu bifrost rebootstrap` reverts the operator's live Bifrost config
to a retired policy — and a tracked test enforces the old policy.**

- **Tracked template** `config/bifrost/config.template.json`: `gpt-6-luna`
  **absent**; `gpt-5.6-luna` present; `llama-server` provider present;
  `text-embedding-3-small` present.
- **Live seed** `~/.config/bifrost/config.json`: `gpt-6-luna` present;
  `gpt-5.6-luna` **absent**; `llama-server` provider **absent**;
  `text-embedding-3-small` **absent**. The two files hold opposite policies.
- **The copy path:** `mahavishnu/bifrost/lifecycle.py:57-58` —
  `SOURCE_CONFIG = REPO_ROOT / "config" / "bifrost" / "config.template.json"`,
  `TARGET_CONFIG = BIFROST_CONFIG_DIR / "config.json"`; `:292` —
  `shutil.copy(SOURCE_CONFIG, TARGET_CONFIG)`. `mahavishnu/bifrost/gateway.py:448-449`
  copies it on first start; `mahavishnu/cli/bifrost_cli.py:159-174` exposes it
  as `mahavishnu bifrost rebootstrap` — "Re-seed the gateway config from the repo
  template, then restart" — and `docs/CLI_REFERENCE.md:207` documents it.
- **Consequence:** running `mahavishnu bifrost rebootstrap`, or any first-run
  bootstrap, silently restores `openai/gpt-5.6-luna` in place of
  `openai/gpt-6-luna`, re-adds the `llama-server/qwen3-8b-q4_k_m` route the
  current policy forbids, and re-adds `text-embedding-3-small`.
- **The test enforces the old policy:** `tests/unit/test_bifrost_config_template.py:743`
  asserts `"openai/gpt-5.6-luna"`; `:765` asserts `"gpt-5.6-luna" in openai_models`;
  `:781-782` asserts `fallbacks == ["openai/gpt-5.6-luna", "llama-server/qwen3-8b-q4_k_m"]`;
  and its docstring at `:769-772` claims "The live store already uses GPT-5.6
  Luna as the first OpenAI fallback" — false for the live seed too. The guard
  test therefore *protects* the stale template rather than catching the drift.
- **Docs asserting the new policy as if in force:** `docs/specs/2026-11-25-gpt-6-luna-model-id-update-design.md:36`;
  `docs/plans/2026-11-25-gpt-6-luna-model-id-update.md:270` — "**Passed for both JSON files**".
- **Fix:** update `config/bifrost/config.template.json` **and**
  `tests/unit/test_bifrost_config_template.py` to the live-seed policy in the
  same change that lands the gpt-6-luna spec and plan — or mark the plan
  `partial` and record the template as outstanding.

### BLOCKER B — the Crow runbooks send an operator to port 8675, the port Prefect owns

- **Runbooks say (seven occurrences):** `docs/runbooks/BODAI_CROW_SERVER.md:10` —
  "the Bodai crow HTTP MCP server exposes file, web, and terminal tools over
  HTTP at `http://localhost:8675/mcp`"; `:152` — "The server binds to
  `127.0.0.1:8675` by default"; `:157` — `curl -fsS http://localhost:8675/health`;
  `docs/runbooks/CROW_ADAPTER_MCP_CLIENT.md:16,181,196,229` — the same port,
  including as a config example (`http_port: 8675`).
- **Code says:** `mahavishnu/mcp/crow/settings.py:22` — `http_port: int = 8693`;
  `mahavishnu/terminal/config.py:83` — `crow_http_port: int = Field(default=8693, …)`;
  `mahavishnu/mcp/crow_server.py:51` — `_DEFAULT_CROW_HTTP_PORT = 8693`.
- **`CLAUDE.md:28-31` says:** "Prefect (8675) and Bodai Crow (8693) used to both
  default to 8675, which made Crow's bundled HTTP server collide with Prefect's
  local uvicorn. Crow moved to 8693 (this repo, 999f69ec)."
- **Contradiction:** the runbooks direct an operator to bind and probe the port
  that was deliberately vacated to break exactly that collision. Debugging Crow
  at 8675 either probes Prefect's uvicorn or re-creates the conflict.
- **Secondary defect on the same lines:** `BODAI_CROW_SERVER.md:152` says the
  *server* honours `MAHAVISHNU_CROW_HTTP_HOST`/`MAHAVISHNU_CROW_HTTP_PORT`.
  It does not — `CrowSettings` is a plain `pydantic.BaseModel`
  (`mahavishnu/mcp/crow/settings.py:17`) with no env plumbing, and
  `create_crow_server()` (`mahavishnu/mcp/crow_server.py:168-171`) just
  constructs `CrowSettings()`. Only the *client* reads those variables.

### BLOCKER C — the deployment pre-flight runs a command that does not exist, and the nearest valid form publishes to PyPI

- **Runbook says:** `docs/runbooks/DEPLOYMENT.md:21` — "# Run all quality checks" /
  `crackerjack run all`.
- **Reality (run to confirm):** `crackerjack run` takes **options only** —
  `Usage: crackerjack run [OPTIONS]` — and `crackerjack run all` fails with
  `Error: Got unexpected extra argument(s) (all)`.
- **The trap:** the option the author plainly meant is `--all`/`-a`, which
  `crackerjack/cli/options.py:313-322` documents as "Full release workflow:
  **bump version, run quality checks, and publish** (patch, minor, major,
  auto)". That is precisely what the merge gate forbids — `CLAUDE.md` says
  "`crackerjack run -v` gates the merge (NEVER `-p`)", and
  `docs/mcp/MCP_TOOLS_SPECIFICATION.md:1483` says "never `-p`".
- **Contradiction:** the pre-flight command errors out, and the obvious
  correction (`-a`) would bump and publish instead of gating.
- **Fix:** `crackerjack run -v`, plus an explicit "do not pass `-p`/`-a`/`--all`"
  warning in the deployment checklist.

## Method

| Step | Detail |
|---|---|
| Machine baseline first | `audit_doc_drift.py`, `audit_plan_citations.py`, `audit_plan_index.py`, `audit_doc_frontmatter.py` run read-only (no `--out`, no `--write-baseline`) so agents would not rediscover mechanical drift. |
| Gate mode | Both citation/drift audits were re-run with `--baseline`. `doc_drift` reports **zero** new findings; every one of its raw findings is already baselined. `plan_citations` reports new findings in exactly **one** file. |
| 12 read-only auditors | Dispatched in parallel, one per independent partition of the corpus. Each ran in its **own git worktree** (`isolation: worktree`) so a reviewer's `git stash`/`checkout` could not reach the shared checkout. |
| Verification standard | Every finding must cite `file:line` for **both** sides and the reporting agent must have re-read those lines. Findings that could not be confirmed are marked *unverified*. |
| Parent-side re-verification | Every MAJOR finding and every finding contradicting `CLAUDE.md` was independently re-checked in the parent session against the code, the lockfiles, the launchd plists and a live `lsof` port census. |

### A methodology hazard worth recording

`.gitignore:499` is `**/.archive/`, so **`docs/plans/.archive/` (245 files),
`docs/archive/` (35 files) and `docs/adr/.archive/` (3 files) are untracked by
design** (commit `784a2abb0`, "untrack docs/plans/.archive"). A fresh checkout
therefore contains none of them.

Worktree isolation made the audit safe but also made it *blind* to the archive:
every agent was heading toward "referenced path does not exist" findings that
were artifacts of its own isolation. The running agents were warned mid-flight
and told to verify archive paths against the shared checkout and to report the
real form of the defect — **the pointer resolves on the author's machine but is
unresolvable in a fresh checkout or by any CI path-existence gate.**

That reframing is itself a finding: **every archive-backed authority citation
in the repo is unresolvable outside this machine.**

### Machine gate status at audit time

| Gate | Result |
|---|---|
| `audit_doc_frontmatter.py` | **OK** — every schema-governed document has conformant frontmatter. |
| `audit_doc_drift.py --baseline` | **0 new** findings (all raw findings already baselined). |
| `audit_plan_citations.py --baseline` | New findings in **one** file: `docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md` (152 `missing_path`). |
| `audit_plan_index.py` | **FAIL** — `docs/decisions/2026-11-28-mcp-run-tools-are-not-callable.md` missing from `docs/plans/PLAN_INDEX.md`. |

## Headline contradictions

Ranked by how likely they are to cause a wrong action. All verified
first-hand against the code.

### 1. `CLAUDE.md` names a dependency floor that crashes the server on import

- **Doc says:** `CLAUDE.md:74` — "The pin is `session-buddy>=0.38.0` in this repo's `pyproject.toml`".
- **Code says:** `pyproject.toml:302` — `"session-buddy>=0.38.1",`, under a nine-line comment explaining that 0.38.0's `SessionBuddySettings` "raised `pydantic.ValidationError` at import time, which killed the mahavishnu MCP server before it bound port 8680 (28 launchd restarts on 2026-11-06)".
- **Contradiction:** the doc instructs agents to trust a floor the repo explicitly rejects.
- **Fix:** `CLAUDE.md:74` → `session-buddy>=0.38.1`, with the crash reason.

### 2. `CLAUDE.md` and `AGENTS.md` name a CLI entry point that does not exist

- **Docs say:** `CLAUDE.md:885` — "Entry point: `mahavishnu/cli.py`"; `AGENTS.md:12` — "CLI entrypoints in `cli.py`".
- **Code says:** `mahavishnu/cli.py` does not exist. The entry point is `mahavishnu/_main_cli.py` (per `pyproject.toml`'s console script), and `README.md:710` already shows it correctly.
- **Fix:** both files → `mahavishnu/_main_cli.py`.

### 3. `CLAUDE.md` tells operators to install two dependency groups that cannot work

- **Doc says:** `README.md:448-449` — "`uv sync --group gpu` # RunPod GPU pool" and "`uv sync --group sandbox` # E2B sandbox worker".
- **Code says:** `pyproject.toml:376` — `gpu = [` / `]` — **empty**. There is **no `sandbox` group** at all in `[dependency-groups]`.
- **Contradiction:** `CLAUDE.md:668` already documents the truth ("Empty since 2026-10-24 … Operators who want the RunPod provider install it themselves"); the README contradicts it.
- **Fix:** README → the `CLAUDE.md:668` form; delete the `sandbox` line.

### 4. `CLAUDE.md` describes a local fallback the routing file has switched off

- **Doc says:** `CLAUDE.md:332` — "**Local fallback**: `llama_server` (llama.cpp) at `http://localhost:8081` with `qwen3.5`"; `CLAUDE.md:329` — "the local `llama_server` provider as the last resort".
- **Code says:** `settings/models.yaml:16,94,96` — "**DISABLED (2026-11-22): this deployment is cloud-only. No llama.cpp server listens on :8081**"; the block is `enabled: false` and routes to `qwen3-8b-q4_k_m`, not `qwen3.5`.
- **Double contradiction:** the provider is dead *and* the model name is wrong (`qwen3.5` appears nowhere as a configured default; `PROVIDER_DEFAULT_MODEL` in `mahavishnu/core/config.py:153-158` says `qwen3-8b-q4_k_m`).
- **Fix:** correct both the model id and the disabled status in `CLAUDE.md`, `docs/CONFIGURATION.md:567` and `docs/CONFIGURATION.md:389`.

### 5. `CLAUDE.md` says mypy and pyright are the gates; the fleet runs `ty`

- **Doc says:** `CLAUDE.md:1006-1007` — "**Mypy strict** … **Pyright strict** … Both run; both must pass."
- **Code says:** measured across the six core repos — `[tool.ty]` present in **4 of 6** (absent in crackerjack, mcp-common); `[tool.mypy]` present in **1 of 6** (mahavishnu only); `[tool.pyright]` in 5 of 6 (absent in oneiric).
- **Contradiction:** the doc names a gate that four of six repos do not have, and both 3.15 plans assert the opposite ("There is no `mypy` pin … the fleet type-checks with `ty`") — which is *also* wrong for crackerjack and mcp-common.
- **Fix:** rewrite the "Type checker configuration" section to name `ty` as primary and drop the "all six" wording in both plans.

### 6. `CLAUDE.md` lists a superseded ADR as one of five live architectural decisions

- **Doc says:** `CLAUDE.md:416` — "**ADR 005**: Unified memory architecture", listed under "Critical Architecture Decisions" with no marker.
- **Code/docs say:** `docs/adr/005-memory-architecture.md:3` — `role: superseded`; `:7` — `superseded_by: docs/adr/020-bodai-ecosystem-memory-architecture.md`; `:19` — "**Historical** as of 2026-11-10. The proposed `MahavishnuMemoryIntegration` class was never implemented." ADR 020:30 confirms it "was never implemented."
- **Second contradiction inside ADR 005 itself:** its footer (`:330-332`) still reads "**Status:** Accepted - Ready for Implementation" while its header reads "Historical — superseded by ADR 020".
- **Fix:** `CLAUDE.md` → ADR 020 (or mark 005 superseded); fix ADR 005's footer.

### 7. ADR 013 mandates a tool surface that was deleted a month ago

- **Doc says:** `docs/adr/013-mahavishnu-adapter-tool-boundary.md:21` — "`mcp__mahavishnu__adapter_list` / `adapter_metadata` **continue to serve** orchestration-time queries against the live `HybridAdapterRegistry` in-process"; `:182-183` — "Option C (remove Mahavishnu's surface) is **not chosen** by this amendment."
- **Code says:** `mahavishnu/mcp/tools/adapter_registry_tools.py` does not exist; `adapter_list`/`adapter_metadata` have **0 hits** in `mahavishnu/mcp/tool_versions.py`; and the checked-in surface snapshot `tests/fixtures/mcp_surface/tools_list.json` contains neither.
- **Third party says:** `docs/specs/2026-09-14-mcp-decomposition-design.md:506` — "**ADR 013 (active) — REVERSAL.** … This spec **overturns** that amendment and adopts Option C … **The amended ADR-013 must record this reversal explicitly with date and rationale**."
- **Contradiction:** the ADR is the governing document, still asserts Option B, and the reversal it is required to record was never written.
- **Fix:** add a dated reversal section to ADR 013; update its Status line.

### 8. ADR 014's canonical contract is contradicted by its own addendum — and by the code

- **Doc says:** `docs/adr/014-honcho-peer-model-routing-precedence.md:50` — "The shortcut form `acl_wins := (acl_permits and not peer_suggests_within_acl) -> apply routing_strategy(acl_pools)` is **the canonical contract**."
- **Same file, later:** `:166-170` (Addendum, 2026-11-16) — "**The operator's policy is a pin gate.** … It does not restrict where the server routes."
- **Code says:** `mahavishnu/pools/manager.py:944-949` implements the *addendum* wording verbatim.
- **Contradiction:** the ADR's body states a contract the code does not implement, with no supersession marker and a `last_reviewed` (2026-10-15) that predates the addendum.
- **Fix:** fold the addendum into the Decision section; mark the old rule superseded.

### 9. ADR 010 is `active`/`canonical` for a subsystem that was retired

- **Doc says:** `docs/adr/010-adapter-security.md:2-3` — `status: active`, `role: canonical`; `:23` — "The Hybrid Adapter Registry (ADR 009) introduces dynamic adapter discovery…"; `:36-42` prescribes `AdapterDiscoveryEngine._is_allowed()`.
- **Code says:** `rg 'class HybridAdapterRegistry|class AdapterDiscoveryEngine' mahavishnu/` → **0 hits**. Only the now-orphaned config fields `allowlist_patterns` / `verify_signatures` / `reject_unsigned` remain (`mahavishnu/core/config.py:2072-2083`).
- **Fix:** mark ADR 010 superseded by ADR 017, and update `docs/schemas/topic-vocabulary-v1.md:39`.

### 10. Four WebSocket servers are labelled live; nothing is bound

- **Docs say:** `docs/websocket/WEBSOCKET_DEPLOYMENT.md:17,19,20` — session-buddy 8765, crackerjack 8686, akosha 8692, all "**Production Ready**"; `CLAUDE.md:728` — "Session-Buddy: 8765 (**already deployed**)".
- **Live census says:** `lsof -nP -iTCP -sTCP:LISTEN` shows only **8676, 8678, 8680, 8681, 8682** bound. No 8765, 8686, 8690 or 8692. No launchd plist mentions them.
- **Sibling says:** `session_buddy/cli/base.py:80` — `websocket_port: int = 8677` (the sibling's own setting is **8677**, not 8765); and crackerjack's own shipped plan `docs/plans/2026-11-14-remove-dead-module-cluster.md` marks its WebSocket "never instantiated in production … scheduled for deletion".
- **Fix:** correct 8765 → 8677 in four places; relabel all three rows "not deployed".

### 11. `CLAUDE.md` and `README.md` describe deleted worker backends as live

- **Docs say:** `README.md:417` — "**Isolated workers** - `apple-container`, `e2b-sandbox`…"; `README.md:764-765` lists both as components; `docs/VISUAL_GUIDE.md:64-65` places `AppleContainerWorker` and `E2BSandboxWorker` in the Worker Layer graph.
- **Code says:** `mahavishnu/workers/` contains only `shell_backend.py` and `shepherd_backend.py`. `mahavishnu/workers/registry.py:994-996` — "Everything else in the registry is either a **retired backend whose module was deleted** (`apple-container`, `e2b-sandbox`, `container-executor`)".
- **`CLAUDE.md:867` already states the truth** ("removed 2026-09").
- **Fix:** delete the README and VISUAL_GUIDE references.

### 12. Two documents give different tool counts for the same four MCP modules

| Module | `docs/FILE_REFERENCE.md` | `CLAUDE.md` | Code |
|---|---|---|---|
| `pool_tools.py` | 8 | 10 | **10** |
| `worker_tools.py` | 9 | 8 | **9** |
| `otel_tools.py` | 5 | 4 | **5** |
| `session_buddy_tools.py` | 9 | 7 | **9** |

Each doc is wrong on a different module, and the two docs disagree with each other on all four.

### 13. The fleet plan asserts a dependency cap was lifted that is still in the tree

- **Doc says:** `docs/plans/2026-11-28-fleet-python-3.15-rollout.md:133` — "Mahavishnu's `msgspec>=0.21.1,<0.22` cap was the only thing holding it back — **lifted 2026-11-28**"; `:510-511` — "(lifted 2026-11-28, **already in the tree**)".
- **Code says:** `pyproject.toml:81` — `"msgspec>=0.21.1,<0.22",` — unchanged since commit `f103bcc40` (2026-07-15).
- **Contradiction:** Phase 1's exit criterion ("no repo locks a version of these three that lacks a cp315 wheel") is **unreachable**, because `uv lock --upgrade-package` cannot cross a `<0.22` bound and 0.22.0 is the only release with a cp315 wheel.
- **Fix:** lift the cap, or restate the plan to include mahavishnu among the affected repos.

### 14. The provider catalogue is given two names in two repositories, and `CLAUDE.md`'s pointer is left dangling

- **Plan says:** `docs/plans/2026-11-28-native-llm-routing-service-implementation.md:170` — "`settings/models.yaml` moves into the Oneiric package as the shipped catalogue"; `:586` — "Create: `oneiric/settings/providers.yaml`".
- **Same plan says:** `:1447` — "The operator-facing truth **stays in** `settings/models.yaml`".
- **`CLAUDE.md:338` says:** "`settings/models.yaml` is the **authoritative** source for that mapping".
- **Contradiction:** two files, two repos, two names — and the plan's §6 "Required Code Changes" deletes neither nor updates `CLAUDE.md:338`, so after it lands an operator following CLAUDE.md edits a file nothing reads.

### 15. The `discover_tools` decision's "zero users" claim is false

- **Decision says:** `docs/decisions/2026-11-28-discover-tools-contract-divergence.md:45-50` — "the library's canonical implementation has exactly **zero users in the fleet**"; repeated at `docs/decisions/README.md:24`.
- **Sibling says:** `session_buddy/mcp/tools/profiles.py:102` imports `register_baseline_tools`; `:257` puts it in `REGISTRATION_MAP`; `:329` puts it in `SESSION_BUDDY_MANDATORY_GROUPS` — mounted at **every** profile tier.
- **Contradiction:** not zero — one. The reason its envelope never reaches the wire is a later `remove_tool("discover_tools")` in `mcp_common/tools/dispatch.py:242-252`, which is a materially different fact with a materially different fix.
- **Note:** the decision's *other* central claim — that the fleet does not share one `discover_tools` contract — was independently verified as **correct**.

### 16. The active slash-commands decision names two crackerjack tools renamed a month earlier

- **Decision says:** `docs/decisions/2026-10-09-slash-commands-multi-call-only.md:97-98` — `mcp__crackerjack__init_crackerjack` and `mcp__crackerjack__execute_crackerjack`.
- **Sibling says:** `crackerjack/mcp/tools/execution_tools.py:18` — `@mcp_app.tool(name="crackerjack_execute")`; `:164` — `name="crackerjack_init"`. The rename landed in crackerjack commit `6c9eff2f` on **2026-09-10**, a month *before* the decision.
- **Fix:** update the two rows to `mcp__crackerjack__crackerjack_init` / `mcp__crackerjack__crackerjack_execute`.

### 17. The merge gate is stated three ways, and the *governing* document is the wrong one

- **Governing decision says:** `docs/decisions/2026-10-03-trunk-based-agent-review.md:53` — "| 3. Quality gate | AI worker | `crackerjack run -v` | non-zero exit blocks merge |". `CLAUDE.md:1067` names this file as the workflow authority.
- **Sibling decision says:** `docs/decisions/2026-10-03-mainautopush.md:27` — "stages 1–4 (worktree → branch → ensemble review → `crackerjack run -v -f` → squash-merge)".
- **Code says:** `mahavishnu/core/merge_to_main.py:140` — `CRACKERJACK_INVOCATION: str = "crackerjack run -v -f "`.
- **A plan repeats the wrong form:** `docs/plans/2026-11-21-merge-review-convergence.md:60` — "**Not changing the gate.** Stage 3 (`crackerjack run -v`) is the merge gate"; `:800` — the validation matrix row `crackerjack run -v`. Its "not changing" non-goal restates the gate incorrectly, and its validation matrix would have an implementer run a different command than the pipeline pins.
- **Contradiction:** three statements, two spellings, and the one `CLAUDE.md` points at is the one that disagrees with the code.
- **Fix:** `trunk-based-agent-review.md:16,53`, `2026-10-14-fast-hooks-vs-comprehensive.md:25` and the merge-review plan → `crackerjack run -v -f`; and `CLAUDE.md:1067` should name `2026-10-03-mainautopush.md` as the authority instead.

### 18. The plan index is stale by exactly one file

- **Gate says:** `audit_plan_index.py` → FAIL — `docs/decisions/2026-11-28-mcp-run-tools-are-not-callable.md` missing from `docs/plans/PLAN_INDEX.md`.
- **Cause:** that file landed in today's commit `2faa928d3`, after the index was last regenerated.
- **Fix:** `scripts/regenerate_plan_index.py` — the index is generated ("Do not edit by hand"), so this is a regenerate-and-commit, not an edit.

### 19. ADR numbers `015` and `0016` each cover two distinct documents

- `015-multi-agent-review.md` (a review) vs `015-worktree-and-cache-storage-v4.md` (the canonical storage ADR); `0016-multi-agent-review.md` (a review) vs `0016-scapy-mcp-integration.md` (the canonical scapy ADR); plus the zero-padding twins `0001-mahavishnu-niche.md` and `001-use-oneiric.md`.
- No downstream citation is currently broken — every reference found is filename-qualified — but a bare "ADR 015" resolves to two documents, and `docs/adr/0016-multi-agent-review.md:103,107` cites "ADR 015 BLOCKER B10/B11", which resolves to the *review*, not the ADR of the same number.

### 20. A spec contradicts itself about the class it cites

- `docs/specs/2026-10-30-task-workflow-backlink-design.md:204` cites `mahavishnu/mcp/bodai_component_client.py::BodaiComponentClient`.
- The real class is `BodaiComponentMCPClient` (`mahavishnu/mcp/bodai_component_client.py:31`), and **the same spec says so at line 399** — "C9 named the class `BodaiComponentClient`; the real name is `BodaiComponentMCPClient`".
- The plan behind it, `docs/plans/2026-10-30-task-workflow-backlink.md:321`, also names the wrong class.

## Systemic findings

### The archive is unversioned, so every archive-backed authority citation is unresolvable outside this machine

`.gitignore:499` (`**/.archive/`) keeps `docs/plans/.archive/` (245 files), `docs/archive/` (35), `docs/adr/.archive/` (3) and `docs/specs/.archive/` out of git, by design. Consequences:

- `docs/archive-index.md` is a 420-link index into those untracked directories. Its own design note claims "no index points at it … it *is* tracked" — which is false; `git ls-files "*/.archive/*"` returns exactly **one** tracked file repo-wide.
- 13 of its `superseded by` pointers name non-archive paths for documents that are themselves archived, so they resolve nowhere at all.
- `CLAUDE.md:65` points at `docs/specs/2026-09-29-task-system-design.md`, which now lives only at `docs/specs/.archive/…`.
- `docs/ROUTING_GUIDE.md:75` points at `docs/plans/2026-05-10-minimax27-provider-migration.md`; `CLAUDE.md:408` correctly uses the `.archive/` path for the same file.
- `docs/SHEPHERD_BACKEND.md:4,230,232` and `docs/CONFIGURATION.md:104` carry stale non-archive paths.

### The 152 "missing paths" in the newest plan are ambiguous, not missing

`docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md` accounts for **every** new `missing_path` finding in `audit_plan_citations.py --baseline`. The cited targets resolve — `pydantic_ai/...` and `pydantic_ai_harness/...` under `.venv/lib/python3.14/site-packages/`, and bare repo-relative paths like `agno_tools/file_tools.py` once their `mahavishnu/engines/` prefix is restored. The defect is that a bare third-party path is unresolvable by the gate *and* by a reader, so 152 false positives crowd out a real missing path.

Two related errors in the same plan: it cites `pydantic-ai-harness` at `pyproject.toml:159` (that line is `]`; the package is installed in the venv but **not declared or locked**), and it states the venv "has pydantic-ai-slim **2.71.0**" and that its APIs were "verified against 2.71.0" when the lock and the installed `dist-info` both say **2.68.0** — two of its cited APIs (`pydantic_ai/profiles/minimax.py`, `pydantic_ai/capabilities/retry_on_model_errors.py`) do not exist in the installed package.

### Eight plans carry no Integration Contract block

`CLAUDE.md`'s Process Discipline requires one ("Triggered from / Returns to / Demonstrable by / Rollback signal / Observability added") on every phase deliverable. **8 of 73** plans have none: `2026-09-20-delete-all-legacy-named-code.md`, `2026-10-14-decision-adapter-category.md` *(active)*, `2026-11-01-adapter-composition-executor.md`, `2026-11-07-archived-requirements-registry.md` *(active)*, `2026-11-14-ty-only-migration.md`, `2026-11-19-fleet-standardisation.md` *(draft)*, `2026-11-27-native-llm-routing-evaluation.md` *(draft)*, `README.md`.

### The pending `docs/archive/` relocation carries pre-scrub copies

`docs/archive/` is untracked and pending commit. It holds 29 basenames that also exist live, and the divergent copies are the **pre-scrub** versions: `docs/archive/reports/ADMIN_SHELL.md:96` still spells the home directory out in full where the live file uses the `~/Projects/oneiric/oneiric/shell/` home-relative form. Three live plans also still carry machine-specific absolute paths (`2026-11-25-gpt-6-luna-model-id-update.md:278`, `2026-11-28-fleet-python-3.15-rollout.md:194-195`, `2026-11-28-pydantic-ai-adoption-surface-completion.md:4169`).

### Near-duplicate filenames that will drift

`POOL_REFERENCE.md` exists as three files — `docs/POOL_REFERENCE.md`, `docs/pools/POOL_REFERENCE.md` and `docs/archive/reports/POOL_REFERENCE.md`. The two live copies differ only in relative link targets, and every pointer in the repo resolves to the `docs/pools/` copy, leaving the root copy orphaned.

## Findings by partition

### Partition: cross-cutting invariants (35 findings)

15 MAJOR, 20 MINOR. Ten invariants swept across the whole tree, with a place-count
for each so the coverage is explicit rather than implied:

| # | Invariant | Places checked | Disagreements |
|---|---|---|---:|
| 1 | MCP tool surface | 22 claims across 9 files | 5 |
| 2 | Ports | 60+ mentions across 14 files | 4 |
| 3 | LLM / model ids | 40+ claims across 12 files | 5 |
| 4 | Plan/spec locations | 3 deviations across 3 files | 3 |
| 5 | Worktree bucket | 8 claims across 6 files | 2 |
| 6 | Merge workflow | 12 claims across 7 files | 3 |
| 7 | Memory routing | 12 claims across 6 files | **0** |
| 8 | Quality limits | 20 claims across 9 files | 4 |
| 9 | Forbidden vocabulary | 30+ hits across 8 files | 2 |
| 10 | Deprecated / removed surfaces | 35 hits across 10 files | 5 |

The MAJOR findings:

- **`MEMORY_ARCHITECTURE.md` carries a pre-2026-11-28 surface size.** `:309` — "174+ tools organized into 14 groups"; `:440` — "`TOOL_VERSIONS` dict (174+ entries)"; `:732`, `:1142`, `:1294` repeat it. The live values are 180 tools and 41 groups (verified: `len(FULL_REGISTRATIONS)` = 41; `tool_versions.py` = 180 entries; the surface snapshot lists 180). The document also **contradicts itself** — `:732` says "`profiles.py` lists 24 registration entries beyond STANDARD (10 `_register_*` methods + 14 inline `jot_*` keys)" while `:768` and `:1142` say "**22** registration entries — 8 groups … plus 14 inline `jot_*` keys". The code says 24/10. Its STANDARD row lists 9 groups where the code adds 13. It also cites "`docs/CLI_REFERENCE.md` says '~174 tools'" — `rg -c '174' docs/CLI_REFERENCE.md` returns **0**, and that file has no `MAHAVISHNU_TOOL_PROFILE` mention at all, so the citation is to text that does not exist.
- **`settings/mahavishnu.yaml.example` advertises a removed adapter.** `:37` — "# Adapter preference: "auto", "mock", "crow", "tmux", or "mcpretentious"" and `:38` — `adapter_preference: "auto"`. `mcpretentious` was deleted 2026-08-12 (`docs/followups/2026-08-12-mcpretentious-removed.md`) and appears nowhere in `mahavishnu/`; the adapter registry holds only `mock`, `tmux`, `crow`. The shipped config says `adapter_preference: "tmux"` (`settings/mahavishnu.yaml:402`), the schema default is `mock` (`mahavishnu/terminal/config.py:58-60`), and `docs/CONFIGURATION.md:507` lists neither `mcpretentious` nor `auto` as the default.
- **`RULES.md` states the wrong limits.** `:9` — "**Line length**: Maximum 100 characters (configured in Ruff)" where `pyproject.toml:408` says `line-length = 88`; `:289` — "minimum 80% coverage" where `pyproject.toml:659` says `--cov-fail-under=88`. A contributor following `RULES.md` writes lines the gate rejects and sets a coverage bar 8 points below the enforced one.
- **The skill every coding agent loads states the wrong coverage floor.** `.claude/skills/crackerjack-compliant-code/SKILL.md:70` — "the **89%** coverage floor" (the enforced floor is 88%) and names "mypy and pyright" as required, which the repo has since retired in favour of `ty`.
- **`docs/src/installation.md:38-40` carries the same broken group block as README** — `uv sync --group gpu` (an empty group) and `uv sync --group sandbox` (a group that was never in `pyproject.toml`).
- **`docs/decisions/2026-10-03-trunk-based-agent-review.md` states the gate as `crackerjack run -v` and assigns the push to the AI worker** — the same divergence as headline 17, from the decision layer's side.
- **`docs/worktree/WORKTREE_MANAGEMENT.md` tells the operator the worktree root is `~/worktrees`**, where the canonical bucket is `~/.local/state/mahavishnu/worktrees/` (see the runbooks partition).
- **`docs/websocket/WEBSOCKET_DEPLOYMENT.md` lists seven services and three ports that are not in the canonical portmap, and calls them "Production Ready"** (see headline 10).

MINOR findings include: ADR 011 naming `qwen3.5` for every local-provider row *and* omitting `EMBEDDING` from the M3 set, where CLAUDE.md's table includes it; the slash-command-consolidation plan recording the group migration as 39 → 40 when the code landed 41 (which is where CLAUDE.md's 41 comes from); `MEMORY_ARCHITECTURE.md` listing `adapter_enable`/`adapter_discover` as removed but `HybridAdapterRegistry` as live, and presenting the removed `apple_container`/`e2b_sandbox` era as an open gap; and the three fleet-vocabulary breaches below.

**The three vocabulary breaches — these are explicit fleet rules, not stylistic preferences:**

- **An active canonical plan carries two "Dhara" requirement titles.** `docs/plans/2026-11-07-archived-requirements-registry.md:48` — "Cross-component orchestration includes Akosha, **Dhara**, Session-Buddy, Crackerjack integrations"; `:87` — "Per-binding merge_strategy field in SettleRunRecord (**Dhara**-persisted)". The rule is stated in `docs/plans/2026-11-23-execution-index.md:138` — "**Do not reference Dhara in any Bodai context** — code, comments, docs, runbooks." The file is `status: active`, `role: canonical`.
- **`docs/REPOSITORY_ROLES.md` presents `*-mcp` repos as ecosystem members with roles.** `:18` — "| **visualizer** | … | **excalidraw-mcp** |"; `:20` — "| **tool** | … | **mailgun-mcp**, **raindropio-mcp** |". `BODAI_REPO_REGISTRY.md:69` puts the 19 `*-mcp` repos in a section explicitly marked **standalone**, separate from the "Core 6" member list.
- **The shipped config uses the `bodai` prefix in two operator-facing identifiers.** `settings/mahavishnu.yaml:795` — `stream: "bodai:events"`; `:796` — `consumer_group: "bodai-task-orphan-sweeper"`. No *key* breaches (`rg '^\s*bodai[_-]' settings/*.yaml` → 0); these are values only.

Plus `docs/GETTING_STARTED.md:551` — "pip install iterm2" — instructing an install for an adapter the code refuses to construct (`mahavishnu/terminal/manager.py:593-595`: "adapter_preference='iterm2' is deprecated and has been removed").

### Partition: status-tracking corpus (21 findings)

12 MAJOR, 9 MINOR, over `docs/feature-tracking/` (24 files), `docs/followups/` (32 + README + TEMPLATE) and `docs/initiatives/` (18).

- **`dispatch_to_pool` is tracked as live-and-wired in one tracker and removed-and-closed in another.** `docs/feature-tracking/2026-09-25-pool-worker-mcp-audit.md:11,43,45` — "**Status: KEEP — code is correct**", "Code is registered in `mahavishnu/mcp/tools/pool_tools.py`" — and it explicitly certifies the sibling tracker as accurate. `docs/feature-tracking/2026-07-11-dispatch-to-pool.md:9,31-32` — "Superseded — the `dispatch_to_pool` surface no longer exists"; "**`dispatch_to_pool` has no occurrences in live code**". Verified: `rg -c 'dispatch_to_pool' mahavishnu/` → **0 files**.
- **The same tracker's frontmatter says `deferred` while its body says "superseded … This entry is closed".** `2026-07-11-dispatch-to-pool.md:3` is `status: deferred`; `:31` — "**2026-11-22: superseded, not deferred.**"; `:43` — "This entry is closed." `docs/feature-tracking/TEMPLATE.md:3` defines the vocabulary as `built|wired|adopted`, and `PLAN_INDEX.md:285` renders the row as `` `deferred` `` — a value outside it.
- **`pool-queueing-routing` claims `adopted` via a class that was deleted.** `:3` `status: adopted`; `:28-30` names `QueueingScorer` as the composing step; `:57` — "Entry point: `PoolManager.route_task` (`mahavishnu/pools/manager.py:558`)" (the method is at 910). `mahavishnu/pools/queueing/scorer.py:213` — "**QueueingScorer class was removed.**" The live re-ranking is `PoolManager._apply_queueing_penalty` (`manager.py:1284`). `tests/unit/pools/test_queueing_scorer.py:255` asserts `not hasattr(queueing, "QueueingScorer")` — the test suite asserts the *absence* of the class the tracker calls the live trigger path.
- **`tier2-math-deferred` claims its trigger is "wired to monthly CI"; the repository has no CI at all.** `:40` — "[x] **Observability hook in place: monthly CI run via `make tier2-eligibility` is the recurring signal**"; `:99` — "Wait for the next monthly CI run". The `Makefile:18` comment says "Wired into monthly CI" but the recipe at `:19-21` is a bare `uv run python scripts/feature_eligibility.py` with no scheduler. Verified: `.github/` contains **only `FUNDING.yml`** — no `workflows/` directory — and no `.gitlab-ci.yml`, `.circleci`, `.buildkite` or `azure-pipelines.yml`. The signal that is supposed to flip four deferred Tier-2 followups (`docs/followups/2026-09-10-tier2-*.md`, all `status: active`) can never fire.
- **`m-webhook-durable` sits in `built` with a named follow-up plan that does not exist.** `:3` `status: built`; `:111` — "Target: **M-WEBHOOK-DURABLE-WIRED** (follow-up plan)"; `:149` — "**Open follow-up:** M-WEBHOOK-DURABLE-WIRED"; but `find docs -iname '*M-WEBHOOK-DURABLE-WIRED*'` finds only the tracker itself. It also contradicts itself: the Wiring checklist ticks "Entry point registered" while the Blocker says the receiver is not mounted in production. (The premise is stale in the other direction too — `mahavishnu/mcp/bootstrap.py:927` does call `mount_durable_webhooks(app)`, but the mount sits inside `_register_a2a_routes_block` and is short-circuited when `a2a.enabled` is false, which `settings/mahavishnu.yaml:567` sets.)
- **`worktree-autoremove` claims `built` while its own plan is `complete` and the CLI is live and caller-wired.** The tracker has no `## Next action` section at all — failing CLAUDE.md's "open and dated" rule — yet `mahavishnu/worktree_cli.py:522` registers `@worktree_app.command("prune-merged")` and `mahavishnu/core/merge_to_main.py:1524` invokes it from the merge pipeline's stage 6. The command is registered *and* has a live production caller.
- **`plan-index-metadata`'s `adopted` state is gated by a script reading a different, nonexistent file.** `:88-90` — the gate "`scripts/check_step8_ready.py` … only after … **this file's** status is `adopted`". The script's default at `scripts/check_step8_ready.py:107` is `docs/feature-tracking/plan-index-mcp.md`, which exists nowhere. Run read-only, it prints "ready: no".
- **`plan-index-metadata` ticks all three mutually-exclusive states in its "State — pick one" block.** `:28-32` has `built`, `wired` **and** `adopted` all `[x]`. `docs/decisions/wire-up-contract.md` defines them as a state machine. The same pattern appears in `2026-08-10-m-workflow-outcome.md:24-25`, `2026-07-11-loop-until-dry.md:31-32` and `2026-07-11-verification-gate.md:33-34`.
- **`docs/followups/README.md` declares itself "the single source of truth for each note's state" and its rows contradict the notes they index three ways.** `:97-98` — "**This index's 'Verified state' column is the source of truth**". But `:31` says a producer "has not landed" for a note whose own frontmatter is `status: complete`; `:48` says "Open — behavioral decision required" for a note that was consolidated and resolved (its successor is `status: complete`, `resolved_at: 2026-10-18`); `:50` says "Documented; deferred" for a note whose frontmatter is `status: shipped`.
- **The followups README asserts the archive is "git-tracked and never deleted"; git tracks zero files there.** `:54-56` — "These are **git-tracked and never deleted** — `.gitignore` re-includes `docs/followups/.archive/`"; `:87-88` — "**Never delete it** — the record must survive a clean checkout." There is no `!` negation for `docs/followups/.archive/` anywhere in `.gitignore`; `git ls-files docs/followups/.archive/` returns **0** and the directory holds 21 untracked files. The README guarantees a durability property git does not provide — and the same claim appears in `2026-10-03-plans-specs-canonical-paths.md:68-69`.
- **The followups README lists nine notes in its "Active follow-ups" table that live in `.archive/`**, and omits one archived note entirely — while the three consolidated "batch" notes that superseded them have no row at all. Verified for three samples: `2026-09-05-metrics-schema-p50-formula`, `2026-09-05-permissions-mutable-dataclass` and `2026-06-29-dlq-silent-fallback` all resolve **only** under `docs/followups/.archive/`.
- **`acp-v15-followups` says "7 items", "six remaining" and audits six — v1.5.8 is counted out of existence.** `:13` — "**Open** — 7 items, 1 resolved. Originally 8 items deferred"; `:36-37` — "All **six** remaining items verified"; the audit table at `:41-46` has six rows and no v1.5.8, though v1.5.8 has a full section at `:153-173`. `docs/followups/README.md:30` says "Open (6 of 8 items)". The true open count is 7 and every "6" is wrong.
- **`tui.md` says the ACP gate is "not yet shipped"; the ACP followup and the plan say `shipped`.** `docs/feature-tracking/tui.md:117-118` — "that gate is unblocked but **not yet shipped**"; `docs/followups/2026-07-27-acp-v15-followups.md:41` — "**v1.0 is now `shipped`**".
- **`2026-11-05-external-skill-pattern-port` claims `wired`; its plan is `partial` and still queued as open work at high priority.** The same slug appears with two states in two generated indexes — `wired` in `PLAN_INDEX.md:270` and `partial` in `EXECUTION_INDEX.md:33`, ranked #8 open work.
- **`scapy-mcp-enrichment` is `built` with a past-due "immediate" next action that has already been completed.** `:67` — "**Phase 0a (immediate, prerequisite for `wired`)** … register `scapy-mcp` in `settings/ecosystem.yaml`"; `:69` — "**Phase 1** … target: **2026-09-13**". `settings/ecosystem.yaml:441-446` already carries the registration, and both named plans are `status: shipped`.

MINOR findings include a tracker claiming "no internal callers in `mahavishnu/` or `tests/`" when three test modules import the class; a tracker citing `mahavishnu/workers/__init__.py` line numbers that have all shifted (the import is at 33, the `__all__` entries at 57-58, not 26/32/64-65); two trackers left at `wired` whose plans are `shipped` with no adoption-trigger recorded; an initiative whose frontmatter says `complete` and whose body says `not_started`; the initiatives README omitting `01-health-schema-spec.md`; **four feature-tracking files with no YAML frontmatter at all** (`2026-07-11-ultracode-tier2-parking-lot.md`, `apple-container-worker.md`, `e2b-sandbox-worker.md`, `oneiric-event-envelope-wire-standardization.md`) — invisible to the generated index, one of which asserts "[x] wired" while being untracked by any consumer; and a followup whose frontmatter says `complete` while its body says "NOT closed" and "keep this followup `active`".

### Partition: active MCP-surface plans (13 findings)

2 BLOCKER, 8 MAJOR, 3 MINOR, over the 11 active plans about the MCP/tooling
surface.

- **BLOCKER D — `check_name_prefix` as designed would fail the gate on arrival.** `docs/plans/2026-11-22-mcp-surface-prefix-consistency.md:246-249` — "Add `check_name_prefix` — every served tool name must start with its component prefix … the allowed exceptions are named explicitly and **must be empty for a clean run**." Its `REQ-MCPPREFIX-001` (`:15`) states the rule with no exemption clause, and the plan never mentions the twelve-name shared set. But `docs/decisions/2026-11-08-mcp-tool-component-prefix-convention.md:61-62` — "The full shared set is **twelve names**"; `:72-74` — "**The guard's allowlist is these twelve**" — and the shipped guard already encodes it at `scripts/check_mcp_tool_surface.py:78` (`SHARED_BASELINE_TOOLS`, used at `:319`). Measured against the snapshot, **43 served names** are in that set: akosha 10, crackerjack 10, mahavishnu 12, oneiric 0, session-buddy 11. Implementing the check as written rejects 43 served tools. The plan's own Non-Goals at `:45-47` is also false ("all 53 crackerjack tools, all 178 mahavishnu tools carry the prefix") — crackerjack serves 10 and mahavishnu 12 shared unprefixed names.
- **BLOCKER E — the `discover_tools` decision and the disambiguation plan give opposite instructions, and the plan has already marked the opposite as done.** `docs/decisions/2026-11-28-discover-tools-contract-divergence.md:109-112` — "**mahavishnu** — **replace the inline `discover_tools` … with `register_baseline_tools`**, and move the `routable_workers` extension into mcp-common". `docs/plans/2026-11-07-mcp-tool-disambiguation.md:552-556` — "**Keep mahavishnu's** … **Do not fold it into the baseline**" — and its Phase-2 table at `:500` records the task as "**done** (decision recorded) — mahavishnu keeps its own `discover_tools`". So the decision's migration step 2 reads as already-resolved when it is not: `rg -c 'register_baseline_tools' mahavishnu/` → **0**.
- **Two active plans claim the same new guard check with no supersession.** `2026-11-07-mcp-tool-disambiguation.md:676-679` (Phase 4 task 1.3, `REQ-MCPTD-007`) and `2026-11-22-mcp-surface-prefix-consistency.md:245-248` (Phase 3 task 1, `REQ-MCPPREFIX-003`) each specify `check_known_tools_served` in the same script, with different requirement ids and different semantics (the disambiguation version carries a "profile-gated vs. genuinely stale" caveat; the prefix version does not). Neither exists today: `scripts/check_mcp_tool_surface.py` has exactly four checks — `check_descriptions`, `check_duplicates`, `check_registry`, `check_signatures`.
- **The prefix plan's stale-allowlist premise is already fixed, and its mapping contradicts the other plan's own correction.** `2026-11-22-mcp-surface-prefix-consistency.md:37` — "`KNOWN_TOOLS` … names 8 crackerjack tools that no live server serves"; Phase 1 (`:152-153`) says "Replace the 4 stale crackerjack entries with their live prefixed names", mapping `crackerjack_run` → `crackerjack_run_stage`. But `2026-11-07-mcp-tool-disambiguation.md:313-333` — "**Correction (2026-11-28).** … `crackerjack_run_stage` … is **not** a rename target … **Neither is a rename target.**" Verified: `KNOWN_TOOLS` has **121 entries, 0 bare**, and the eight names were removed in `2faa928d3` — the commit at the tip of this branch. Implementing Phase 1 as written reintroduces the exact defect the other plan forbids.
- **Tool-count drift: three plans say 178 / 514 / 483; the live surface is 180 / 516 / 485.** `2026-11-22-mcp-surface-prefix-consistency.md:47` — "all **178** mahavishnu tools"; `:229` — "The live `full` surface is **178**"; `2026-11-07-mcp-profile-groups-and-shared-llm-egress.md:197`; `2026-11-23-oneiric-adapter-naming-convention.md:554` — "178-tool server". The live surface is 180 tools, 516 across the fleet, 485 distinct. The prefix plan **misquotes its own cited source** — the snapshot it names reads 180. An implementer diffing against the plan would "fix" a correct 180-tool surface down to 178.
- **`REQ-MCPTD-002` has two different semantics inside the same plan.** Frontmatter `:16` — "Same-named tools **document their parameter contract**" (divergence permitted); §5 table `:342` — "Same-named tools **expose an identical parameter contract across servers**" (divergence forbidden). The plan's own Phase 1 (`:398`) documents the channel-session auth-parameter divergence rather than unifying it. `docs/plans/2026-11-22-cross-repo-requirement-stamping.md:96,122-141` builds on `REQ-MCPTD-001..006`, so a stamping pass will bind markers to whichever wording is normative.
- **The stamping plan gives two different expected values for the same audit command.** Phase 1 exit criteria `:214-215` — "the audit's `unstamped` bucket holds **only `REQ-GREENBASE-002`**"; its Integration Contract `:225-227` — "reports **`Unstamped: 1`**". But §4.4 at `:165` — "The audit now reports **unstamped 10**, and `REQ-GREENBASE-002` is not among them"; Phase 2's exit criteria `:266-268` and Validation Matrix `:375` — "**`Unstamped: 0`**". Since §4.4 records Phase 2 as landed, Phase 1's criterion is unreachable.
- **The profile-groups plan still carries a withdrawn requirement, goal, outcome and a live Phase 5.** `2026-11-07-mcp-profile-groups-and-shared-llm-egress.md:42-46` — "**Bifrost half retired 2026-11-28.** … **REQ-MCP-008 is withdrawn**" — yet `:79` (Outcome) still says "The fleet's internal LLM calls share Bifrost's semantic cache", `:112` (Goal 4) still says "Share Bifrost's semantic cache across the fleet's internal LLM egress", `:255-261` still says "This is the one place Bifrost earns its keep", `:339` still lists `REQ-MCP-008` as a requirement, and Phase 5 (`:507-591`) is still live and only marked "BLOCKED 2026-11-22".
- **Two active plans reshape `mahavishnu_pool_health`; one asserts no plan owns it, and they disagree on the version bump.** `2026-11-22-pool-health-aggregate-parity.md:123-127` — "**No open plan owns this.** The 43 open work items contain **no plan for the pool-health surface.**" But `2026-11-21-fleet-session-start-status-banners.md:192-193` — "`mahavishnu/mcp/tools/pool_tools.py` — extend `mahavishnu_pool_health` with the banner-ready pool summary"; "`mahavishnu/mcp/tool_versions.py` — **bump `mahavishnu_pool_health` for the new response shape**." The parity plan's change list (`:255-260`) omits `tool_versions.py`, so a parity-first merge ships a changed response under an unchanged version string (`tool_versions.py:74` — `"mahavishnu_pool_health": "1.0.0"`). **Resolved 2026-12-18:** both plans are closed, the parity plan's change list names `tool_versions.py`, and `mahavishnu_pool_health` is at `2.0.0` — MAJOR, because the semantics of `status` changed. This audit records what was true on 2026-11-28; the annotation says what is true now.
- **The decision-adapter plan is `active` with unchecked build steps its own amendment declares dead.** `2026-10-14-decision-adapter-category.md:13-38` (the 2026-11-28 amendment) — "**The `decision/` category this plan would have built is not going to be built** … it is **replaced**, not reimplemented" — yet Task 1 (`:141-160`) still lists unchecked creation steps for six Oneiric modules and six test files, and `docs/decisions/2026-10-14-decision-adapter-category.md:2-3` is still `status: active`, `role: canonical`, mandating "**A `decision/` category lands in Oneiric with three initial adapters**".

MINOR findings: the disambiguation plan's validation baselines are stale (`:138` — "**103 entries**" for `KNOWN_TOOLS`, which now has 121; `:806,808` — "unchanged from 161" and "225" against 180 and 226); and the sweeper plan's Phase 4 (`:303-315`) ships with no Integration Contract block, which `CLAUDE.md:747-750` requires on every phase deliverable (the file has three such blocks for four phases).

Verified clean: all 11 plans are `status: active` in frontmatter; the oneiric-adapter-naming plan's six-clause rule matches `docs/decisions/2026-11-23-adapter-naming-convention.md` clause-for-clause; the worker-capability plan's code citations are accurate as written; the pool-health plan's quoted code is accurate; and the prefix-convention decision's Rule 3 conflicts with nothing in the partition.

### Partition: root docs, `CLAUDE.md`, `AGENTS.md`, `README.md` (44 findings)

21 MAJOR, 23 MINOR. Verified clean: the 180-tool count (27 inline + 152 profile-gated + `discover_tools`, arithmetic consistent across `CLAUDE.md:42,426,434`, `README.md`, `docs/ECOSYSTEM.md:225` — and confirmed against `tests/fixtures/mcp_surface/tools_list.json`, which lists exactly 180 mahavishnu tools); the port map; the `MiniMax-M3` / `MiniMax-M3.1-Flash` routing table against `settings/models.yaml` including the `reasoning_effort` map; and the CLI demo commands.

Beyond the headlines above, MAJOR findings include: `README.md` documents `uv sync --group sandbox`; `FILE_REFERENCE.md:16` still lists the deleted `coordination_tools.py`; `docs/CONFIGURATION.md:508` documents `fallback_on_probe_failure`, removed from the schema per `settings/mahavishnu.yaml:403`; `docs/CONFIGURATION.md:27-29,166-168` and `CLAUDE.md:307` document a `websocket:` settings block that does not exist in `MahavishnuSettings`; `docs/ROUTING_GUIDE.md:69-76` documents a `routing:` block whose four keys exist nowhere; `docs/TERMINAL_MANAGEMENT.md:65-67,76` documents four `tmux_*` keys that exist nowhere in the repo; `docs/llm-routing.md:75,77` cites an `mcp_common/llm/` package that no longer exists; `CLAUDE.md:526` and `docs/ROUTING_GUIDE.md:100` both point at `.claude/hooks/mahavishnu-activity-stream.py`, which does not exist; `settings/ecosystem.yaml` is gitignored but documented as the committed manifest in 17 places; `docs/POOL_REFERENCE.md` omits `PiPool` and `RunPodPool` and undercounts the routing strategies (5, not 4); `CLAUDE.md:160-161` describes `PiPool` as a `--rpc` JSON-RPC bridge while `docs/CONFIGURATION.md:201` and the code say one-shot CLI; `docs/VISUAL_GUIDE.md:56-57` marks Prefect and Agno "In Development" against `CLAUDE.md:38`'s "all production-ready"; `docs/LEARNING_TELEMETRY_DASHBOARD.md` and `docs/SEMANTIC_EMBEDDINGS_QUICKSTART.md` reference five scripts that do not exist and point at the wrong ADR 006; `docs/VECTOR_DATABASE_RECOMMENDATIONS.md` checkmarks two files that were never created; `docs/VISUAL_INDEX.md` routes 17 diagrams into `WORKFLOW_DIAGRAMS.md`, which it itself declares removed; and `.claude/CLAUDE.md`'s inventory is wrong on all four counts (48 agents but also "52 curated agents" in the same paragraph; "49 active development tools" for a `.claude/tools/` directory that does not exist; "15 MCP servers" against 17 in `.mcp.json`).

MINOR findings include `CLAUDE.md:674` claiming `dev` pulls in the `gpu` group it cannot; `CLAUDE.md:664-671` omitting six shipped dependency groups; `CLAUDE.md:998` naming a deleted test file; `CLAUDE.md:1023` prefixing a path with `mahavishnu/`; `.claude/CLAUDE.md:52` naming `removed-scripts.md` without its directory; `docs/ECOSYSTEM.md:431` showing a port conflict its own table makes impossible; `docs/MONITORING.md:31` calling Crow "not yet live" against `CLAUDE.md`'s "moved to 8693"; `docs/CONFIGURATION.md:212` documenting `cache_size` default 10000 against the shipped yaml's 1000; `docs/llm-routing.md:84` pinning a Pi package version the default does not; `AGENTS.md:29` pinning `textual>=8.2.7` against the project's `>=8.2.8`; `docs/CLI_REFERENCE.md:76-77` omitting three registered pool types; and dead pointers in `docs/PRODUCTION_DEPLOYMENT_GUIDE.md:229` (`kubernetes/`), `docs/MONITORING.md:160` (`.claude/plans/`), `docs/ADMIN_SHELL.md:306` (`mahavishnu/shell/helpers.py`) and `docs/CONFIGURATION.md:546`.

### Partition: ADRs (19 findings)

8 MAJOR, 11 MINOR. Headlines 6, 7, 8, 9 and 19 above. Further MAJOR: ADR 009 and ADR 013 are both `role: superseded` with a pointer to a file that exists only in the untracked archive — the adapter-registry decision line has no reachable successor in version control, and ADR 017 never claims the role; ADR 0001 states "173 tools across 35 profile-gated groups" twice, against CLAUDE.md's 180/41 and the snapshot's 180; ADR 015 v4's body reads "**Proposed v4**" while being the declared superseder of ADR 006 and ADR 008 and the unblocked dependency of accepted ADR 016; ADR 005's footer contradicts its own header.

MINOR: ADR 013's Decision Review still says "Proposed, awaiting maintainer review" beneath an "Accepted" header; ADR 018's Status block puts "Proposed — pending review" immediately above "Ratified 2026-10-18"; ADR 019 warns against a `mahavishnu/CLAUDE.md` ecosystem table row that does not exist, and mischaracterises what ADR 013 established; ADR 004 names Airflow/CrewAI/LangGraph as the adapter set that `docs/decisions/2026-09-25-langgraph-as-engine-adapter.md` explicitly blocks; ADR 0016 defers its runtime guard to "v3" under a heading that says v4+ while its own history defers it to v5+; ADR 018 gives Oneiric port 8681 against CLAUDE.md's "N/A"; the mcp-decomposition spec's required ADR 017 amendment was never made and the spec still calls ADR 017 "proposed"; the OTel v7 spec attributes a sentence to ADR 017 that ADR 017 does not contain.

Verified clean: ADR 020 vs ADR 017 (complementary, not conflicting); ADR 011 vs CLAUDE.md's MiniMax routing table; ADR 012 vs CLAUDE.md's unregistered-tool-modules table; CLAUDE.md's pool/terminal/process-pool split; the decisions layer against every ADR's direction.

### Partition: cross-repo claims (21 findings)

5 MAJOR, 16 MINOR. Headlines 1, 4, 10, 15 and 16 above.

MINOR: the OTel v7 spec names three akosha tools without the `akosha_` prefix; ADR 018 names `mcp__akosha__pycharm_search_code_patterns`, which akosha never served; `docs/architecture/MEMORY_ARCHITECTURE.md` names `mcp__session-buddy__store_reflection` (the served name is `session_buddy_store_reflection`), three crackerjack tools that exist in neither crackerjack nor the documented consumer (`crackerjack_metrics`/`crackerjack_history` are *session-buddy* tools), and a oneiric path and class that do not exist (`oneiric/mcp/tools/adapter_registry.py` / `Adapter.version_history` — the real path is `oneiric/mcp/adapter_registry.py` / `AdapterRecord.version_history`); `docs/reports/golden-paths-guide.md` names five oneiric tools without the `oneiric_` prefix; `QUICKSTART.md:13,161` points at `code_graph_tools.yaml` when mcp-common ships `.md`; ADR 015 names a oneiric module and a `StorageSettings` class that exist in neither repo; `docs/decisions/2026-10-15-archive-dir-canonical.md:37` cites a per-repo README at a path that no longer exists anywhere; the substrate spec names a `mcp__session-buddy__backup` tool that does not exist; the decomposition spec names `mcp__akosha__query_local_traces_fitness`, which akosha never served (the real name is `query_local_traces`); the pydantic-ai plan's own "live name" corrections are both wrong (`smart_error_analysis` → `crackerjack_analyze_errors`, and the session-buddy name is `session_buddy__code_search_symbols_impl`, not `session_buddy_code_search_symbols`); and `CLAUDE.md:24` lists Oneiric as "N/A" while a oneiric MCP server is deployed and listening on 8681.

Verified clean: akosha 8682, session-buddy 8678, crackerjack 8676; the four dependency floors; `tasks_link_workflow` presence; ADR 012's learning-pipeline ownership; ADR 020's substrate and EventBridge claims; the `discover_tools` divergence table itself; and mcp-common's `capability="ready"` no-op claim.

### Partition: runbooks and operational docs (27 findings)

2 BLOCKER, 15 MAJOR, 10 MINOR, across ~90 files in `docs/runbooks/`,
`docs/operations/`, `docs/incident-response/`, `docs/slos/`, `docs/policies/`,
`docs/guides/`, `docs/terminal/`, `docs/testing/`, `docs/websocket/`,
`docs/pools/`, `docs/ingestion/`, `docs/mcp/`, `docs/grafana/`, `docs/schemas/`,
`docs/eval/`, `docs/ecosystem/`, `docs/cookbook/`, `docs/research/`,
`docs/legal/`, `docs/acp/`, `docs/integration/`, `docs/integrations/`,
`docs/debug-sessions/`, `docs/audit-inventory/`, `docs/assets/`, `docs/src/`,
`docs/session-buddy/` and `docs/worktree/`. BLOCKERs B and C are above.

The MAJOR findings cluster into one shape: **the runbooks describe an
operating system that does not exist.**

- **The primary "restart the service" procedure calls commands that are
  no-op errors.** `docs/incident-response/INCIDENT_RESPONSE_RUNBOOK.md:611`
  and `docs/incident-response/DISASTER_RECOVERY_RUNBOOK.md:307` use
  `mahavishnu mcp stop` / `mahavishnu mcp restart`; `mahavishnu/_main_cli.py:741-746`
  and `:749-767` make both print "ERROR: MCP server stop/restart not yet
  implemented" and exit 1 **without touching the process**. The operator then
  runs `mahavishnu mcp start`, which fails on the still-held port. Also
  affected: `STREAMING_TAR_ROLLOUT.md:148`, `GOAL_DRIVEN_TEAMS_RUNBOOK.md:576,603-604`,
  `AGNO_ADAPTER_INITIALIZATION.md:135`, `CROW_ADAPTER_MCP_CLIENT.md:179`.
- **Two disaster-recovery runbooks prescribe different backup restores, and
  neither's scripts exist.** `docs/runbooks/disaster_recovery.md:120-133` says
  the backup is a Postgres `.dump` in S3 restored with `pg_restore`;
  `docs/incident-response/DISASTER_RECOVERY_RUNBOOK.md:375-408` says it is a
  `.tar.gz` of `.sql` under `~/Projects/mahavishnu/backups/` restored with
  `sqlite3`. Different location, format, engine and commands. All four
  referenced scripts (`scripts/list_backups.sh`, `restore_backup.sh`,
  `verify_backup.py`, `test_restore.sh`) are absent; the real surface is
  `mahavishnu backup create|list|restore|info|check|procedures`.
- **Backup retention in the DR runbook is 3–4× the shipped policy.**
  `DISASTER_RECOVERY_RUNBOOK.md:102-104` says daily 30 days / weekly 12 weeks
  / monthly 6 months; `mahavishnu/core/backup_recovery.py:47-53` sweeps
  daily 7 / weekly 4 / monthly 12. An operator planning a restore from "the
  daily backup 30 days ago" finds it already deleted.
- **The Redis-outage remediation sets an env var nothing reads.**
  `docs/runbooks/disaster_recovery.md:180-194` sets `MAHAVISHNU_CACHE_ENABLED`;
  there is no top-level `cache_enabled` field. The real switch is
  `MAHAVISHNU_CACHE__L2_ENABLED` (`settings/mahavishnu.yaml:420-423`, under
  `env_prefix="MAHAVISHNU_"` / `env_nested_delimiter="__"`).
- **The DLQ runbook documents six config keys and six env vars that do not
  exist — and they are silently accepted.** `docs/runbooks/DEAD_LETTER_QUEUE.md:112-129`;
  `mahavishnu/core/config.py:1317-1343` gives `DLQConfig` exactly two fields
  (`fail_on_opensearch_unavailable`, `max_size`) with `extra="forbid"`, while
  `MahavishnuSettings` is `extra="allow"` — so the operator's YAML edit is
  accepted and ignored. They believe they enabled the DLQ with an exponential
  retry policy; nothing changed.
- **The plan-index runbook points at port 8683, a retired port that a
  regression test exists to keep clear.** `docs/runbooks/MIGRATE_PLAN_INDEX.md:88,95,120`
  use `http://localhost:8683/mcp` as "the canonical Bodai layout";
  `mahavishnu/core/mcp_adapter.py:49` uses 8680, and
  `tests/unit/test_mcp_substrate_rewire.py:53-61` is literally named
  `test_never_returns_the_retired_port` — "The retired service held 8683. No
  default may point at it."
- **Runbooks curl REST endpoints the server does not serve.** `/health/all`,
  `/health/db`, `/api/tasks`, `/api/webhooks/stats`, `/api/webhooks/failures`,
  `/api/webhooks/cleanup` appear in `disaster_recovery.md:35,38,244`,
  `DEPLOYMENT.md:134,186,189`, `on_call_handbook.md:215` and
  `SECURITY.md:86,89,149`. `mahavishnu/mcp/bootstrap.py` registers exactly three
  custom routes — `/health`, `/healthz`, `/metrics` — plus FastMCP's `/mcp`.
  Every one of those curls returns 404 at incident time.
- **Four different severity vocabularies across four operational docs.**
  `on_call_handbook.md:31-34` uses P0–P3 (Critical = 5 minutes);
  `INCIDENT_RESPONSE_RUNBOOK.md:26-29` uses P1–P4 (Critical = 15 minutes);
  `DISASTER_RECOVERY_RUNBOOK.md:830-833` uses P1–P3; `disaster_recovery.md:20-22`
  uses SEV1–SEV3. "Page for P1" means a different urgency in different files.
- **Two runbooks prescribe `mahavishnu db` and `mahavishnu sre` subcommands
  that do not exist.** `disaster_recovery.md:340-355` (a monthly failover drill)
  and `error_budget_enforcement.md:251` (a daily error-budget report) are built
  entirely on them. `mahavishnu/_main_cli.py` registers 37 sub-apps; neither
  `db` nor `sre` is among them.
- **The worktree-management doc points at a worktree root that is neither the
  canonical bucket nor the code default.** `docs/worktree/WORKTREE_MANAGEMENT.md`
  uses `~/worktrees/<repo>/<branch>` in ~20 places;
  `mahavishnu/core/paths.py:215-245` resolves `MAHAVISHNU_WORKTREE_BASE_PATH`
  → `STATE_DIR/"worktrees"`, and `CLAUDE.md:1030` says
  `~/.local/state/mahavishnu/worktrees/<basename-of-cwd>/`.
- **Runbooks grep log files this stack never writes.** `SECURITY.md:33,36,39`,
  `on_call_handbook.md:175`, `ECOSYSTEM_INTAKE.md:16,44` and
  `MARKDOWN_WATCHER.md:25,49` all grep `/var/log/mahavishnu/*.log`. The code's
  actual path is `~/.local/state/mcp/logs/mahavishnu.log`
  (`mahavishnu/core/bootstrap.py:68`), which itself disagrees with
  `CLAUDE.md:523`'s `~/.mahavishnu/logs/mcp.log`.
- **`jq .event_store` / `jq .eventbridge_publisher` read keys the health body
  does not have.** `WORKTREE_ISOLATION.md:58,85` and
  `ECOSYSTEM_INTAKE.md:69`. `mahavishnu/core/health_aggregator.py:506` nests
  every feed under a single `"checks"` key, and the canonical feed names are
  `storage`, `message_bus`, `adapters`. Both `jq` expressions return `null`,
  so the operator concludes "not reported" and escalates on a false signal.
- **The Agno runbook checks the wrong env var for the master switch.**
  `AGNO_ADAPTER_INITIALIZATION.md:48,55,58,175` greps
  `MAHAVISHNU_AGNO__ENABLED`; the switch the adapter registry consults is
  `adapters.agno_enabled` (`mahavishnu/core/bootstrap.py:394`), whose env form
  is `MAHAVISHNU_ADAPTERS__AGNO_ENABLED`. The runbook's diagnosis branch
  therefore finds nothing and takes the wrong remediation.
- **The ecosystem-intake runbook points at a config file that does not
  exist.** `ECOSYSTEM_INTAKE.md:75` — "check `settings/webhook_intake.yaml` for
  `eventbridge_publisher` configuration". There is no such file, and the real
  `webhook_intake:` block (`settings/mahavishnu.yaml:741-743`) ships
  `enabled: false` with no `eventbridge_publisher` key.

MINOR findings: the Crow adapter runbook still believes `crow` is the shipped
default (`settings/mahavishnu.yaml:402` says `tmux`; the code default is
`mock`); `MAHAVISHNU_CROW_CROW_MCP_COMMAND` is an env var that does not exist
(and the doubled prefix signals an unchecked derivation); `mahavishnu mcp start crow`
passes an argument the command does not accept, and `create_crow_server()` has
no production call site at all; the incident runbook restores backups through
`mahavishnu.scripts.backup_manager`, a module that does not exist; the Grafana
deployment doc invokes `scripts/generate_embeddings.py` and
`scripts/migrate_to_postgres.py`, neither of which exists; the Agno runbook's
plan pointer names a deleted file; a typo'd Agno provider is a loud startup
`ValidationError`, not a "silent failure inside `initialize()`"; three SLO
per-objective runbook links are dead (two are marked TODO, which is why it is
MINOR); `ON_CALL_HANDBOOK.md` is linked with the wrong case and so breaks on a
case-sensitive checkout while working on macOS; and `docs/runbooks/DEAD_LETTER_QUEUE_CLI_GUIDE.md`
sits in the runbooks directory presenting ~50 `mahavishnu dlq` commands that do
not exist, with no "not implemented" banner.

Verified clean: the severity enum and halflife in `mcp-common`; the reason
codes; and the SLO targets against the runbook thresholds that were sampled.

### Partition: completed plans and the plan-archive boundary (18 findings)

9 MAJOR, 9 MINOR, over all 38 tracked plans with `status: complete|shipped`
plus the 39th (the untracked gpt-6-luna plan).

- **The newest "complete" plan has every box ticked and none of its code changes in the tree.** `docs/plans/2026-11-25-gpt-6-luna-model-id-update.md:169-171` marks Task 1 Step 2 `[x]`; `:270` scores the Validation Matrix "**Passed for both JSON files**". `config/bifrost/config.template.json` still has 4 occurrences of `gpt-5.6-luna` and **0** of `gpt-6-luna`; the README still documents the retired chain; `tests/unit/test_bifrost_config_template.py:743-744` still asserts "GPT-5.6 Luna should be the SIMPLE-tier fallback" and `:781-783` asserts the Qwen fallback tail is **present**. `git log -1 -- config/bifrost/config.template.json` → `e73a552a8`, 2026-11-23, two days *before* the plan's date. This is BLOCKER A seen from the plan side.
- **A plan marked `complete` still has its own acceptance criterion unmet, and `CLAUDE.md` documents the deleted hook as live.** `docs/plans/2026-07-11-phase-6-bodai-observability.md:205` sets the exit criterion "`grep -rn 'mahavishnu-activity-stream' .claude/ .claude/settings.json` returns zero hits". Run verbatim, it returns **one hit**: `.claude/skills/mahavishnu-status/SKILL.md:118`. `find` for `*activity-stream*` returns **zero** files. `CLAUDE.md:526` still tells an agent the hook "surfaces a compact stream of worker events directly in the conversation". Five further tracked docs carry the same stale reference: `docs/ROUTING_GUIDE.md:97,100`, `docs/decisions/bodai-observability-pattern.md:63,153`, `docs/architecture/MEMORY_ARCHITECTURE.md:524`, `.claude/skills/mahavishnu-status/SKILL.md:118-120`.
- **A later decision tracks that same work as pending.** `docs/decisions/2026-10-15-unified-event-bus-wrapper.md:52,59,73` — "Phase 6.4 cleanup work **still pending**" — against a plan that declares itself complete and was re-reviewed three days later.
- **`CLAUDE.md`'s Agno fallback-chain claim is false at runtime.** `CLAUDE.md:372-377` — "`agno.llm.fallback_providers: [llama_server]` — the local llama-server is only reached when the primary has no usable credential." Measured through the real loader: `load_config().agno.llm.fallback_providers` → **`[]`**. The code default is `[LLAMA_SERVER]` (`mahavishnu/core/config.py:244-245`) but `settings/mahavishnu.yaml:64` overrides it to `[]`.
- **A completed plan's exit criteria are unsatisfied by the shipped configuration.** `docs/plans/2026-10-29-agno-llm-provider-chain.md:251-252` — "**Exit criteria:** … `fallback_providers` is `[llama_server]`" — and `:258`'s own "Demonstrable by" command prints the *code* default rather than the loaded value, so the gate as written could never have caught the divergence.
- **The tracked `EXECUTION_INDEX.md` is only current on this machine.** `scripts/regenerate_execution_index.py --check` exits 0 here ("execution index is current: 36 plans") — but `PLAN_INDEX.md:361,435,482` and `EXECUTION_INDEX.md:52` all reference the two **untracked** gpt-6-luna documents, and the generator builds its corpus by walking the filesystem (`mahavishnu/plan_index/cron_core.py:752` `discover_records()`). In a clean clone the generator renders a corpus without those rows, so the tracked index is stale and the gate fails. The tracked artifact is machine-dependent.
- **A completed plan declares ten requirements, four test files and three demo commands — none of which exist.** `docs/plans/2026-11-01-terminal-cli-harness-demos-and-dispatch-trust.md:2` is `status: complete`, with `REQ-TERMCLI-001…010`, four test files at `:594-600`, and a "Demonstrable by" command at `:405-407`. All four test files are missing, `demo_cli.py` registers no `terminal-claude`, and the plan has **15 unticked boxes**. `rg -n 'REQ-TERMCLI' --glob '!docs/plans/**'` → no output. `scripts/audit_requirements.py:64` puts `complete`/`shipped`/`superseded` in `CLOSED_PLAN_STATUSES` and `:446` skips them — so the requirements gate reports "Phantoms: 0" **only because the status excludes the plan from the check**. The successor `2026-11-01-control-plane-consolidation.md` is honestly `partial`.
- **A completed plan's validation matrix names a CLI command that does not exist.** `docs/plans/2026-11-01-adapter-composition-executor.md:300` — "| `mahavishnu demo workflow-engine-and-worker` | both legs settle in one run |". `demo_cli.py` registers 19 demos, none of them that.
- **A plan says `complete`; a later spec says the same plan is `partial` with unfinished live work.** `docs/plans/2026-10-21-bifrost-cli-consolidation.md:2-6` — `status: complete`, `role: superseded`, `last_reviewed: 2026-11-28`; `docs/specs/2026-11-27-native-llm-routing-service-design.md:814` — "`2026-10-21-bifrost-cli-consolidation` (`partial` — an unfinished live CLI surface) … **A `partial` plan is not history.**" The plan was re-reviewed a day *after* the spec said this, and left as history. Its `mahavishnu bifrost smoke` command does not exist, and its exit criterion "`ls scripts/bifrost*` returns nothing" fails (`scripts/bifrost_perf_compare.py` exists).
- **The absolute-path scrub's own guard is red on `main`.** `docs/plans/2026-11-23-mahavishnu-absolute-path-scrub.md:171` — "after the scrub, `tests/unit/test_absolute_path_leaks.py` reports **17 passed**". Measured now: **1 failed, 16 passed**, naming the two 2026-11-28 plans that reintroduced machine-specific paths. The guard passed on 2026-11-23; the regression came later — the plan's asserted end state no longer holds, though it did when written.
- **`CLAUDE.md` still mandates mypy and pyright; the "ty is the only type checker" plan claims mypy's configuration is gone.** `docs/plans/2026-11-14-ty-only-migration.md:520-522` — "mypy's configuration removed fleet-wide … **every one of them is gone**". `pyproject.toml:615-617` still carries `[[tool.mypy.overrides]]`. The mypy *dependency* is genuinely gone; the configuration table is not.

MINOR findings: `docs/plans/README.md:20` says the archived plans are "tracked from `PLAN_INDEX.md`" while `PLAN_INDEX.md:46` says the index "**skips**" the archive (it is indexed by `docs/archive-index.md`); a shipped plan's `blocks_on` and PLAN_INDEX's Authority Matrix both point into the gitignored archive, and `scripts/verify_plan_blocks.py:368` deliberately skips any path containing `.archive`, so nothing reports them; an archived plan carries `status: shipped` while its body says `partial` with a task marked "NOT shipped"; the execution-index spec's title says "active and partial plans" while the shipped artifact ranks 8 `draft` plans and titles itself "open plans"; the archive decision and the Phase-6 plan both cite "PLAN_INDEX line 50" for the observability authority, which is now line 51 and names a *spec*; the frontmatter schema's feature-tracking counts are stale; `docs/README.md:84` says "`docs/archive/` was removed in 2026-10-14" while `docs/decisions/2026-10-15-archive-dir-canonical.md:120` says the directory never existed here and the defensive gitignore is still **pending** (verified: `git check-ignore -v docs/archive/guides/ROUTING_GUIDE.md` → exit 1, not ignored); two same-day pool-affinity plans share a topic with no supersession marker while the shipped code implements only the later one's semantics; and a completed plan's REQ-REGISTRY-004 forbids "no account name" while `BODAI_REPO_REGISTRY.md:3` names the account.

Verified clean: `docs/archive-index.md` is accurate and complete — 421 data rows, every one resolving to a real file, and its header counts (421 documents, 262 plans, 287 closed-status, 64 without a date) reproduce exactly from the archive's own frontmatter; `PLAN_INDEX.md` vs disk shows **75 registry rows ↔ 75 live plan files, zero status mismatches**, and every other store has zero files missing from the index; `EXECUTION_INDEX` declares 36 ranked plans / 4 bundles and renders 36 / 4 with every row's status matching its file; and comparing all 75 live plans against all 262 archived plans by stem overlap found **no live/archived near-duplicate replan** — every candidate is a legitimate umbrella+instance pair or a declared successor.

### Partition: partial and draft plans (16 findings)

5 MAJOR, 11 MINOR.

**The headline result is a clean one: every one of these 11 plans' `status` field is honest.** Each was verified against the code rather than taken from the prose — the `partial` plans have verifiably unlanded phases, the `draft` plans have zero requirement markers and (for `2026-08-31-zsh-modernization`) all 61 checkboxes unticked. The findings are contradictions, traceability breaks and cross-plan status drift, not status dishonesty.

- **The fleet embedding width is stated two ways, and the number in the memory plan is wrong.** `docs/plans/2026-11-20-fleet-memory-retrieval-quality.md:46,65,646` — "width superseded → **1536**"; `docs/plans/2026-11-19-fleet-standardisation.md:77` — "Fleet width | **1024** — a fixed fleet width, independent of the model". The cited source plan says **1024** and calls 1536 "a legacy width". Live code is 768, so neither number is shipped.
- **A compaction plan sequences itself behind a plan whose work was cancelled.** `docs/plans/2026-11-02-worker-tool-output-compaction.md:703-707` — "`2026-10-29-bifrost-bodai-cache-wiring.md` — ordering / **Active, canonical.** … **It lands first.**" That plan is `status: complete`, `role: superseded`, and `:25-27` — "**Retired 2026-11-28.** … **Phase 5 is cancelled rather than finished**". The ordering constraint points at work that will never land.
- **The control-plane plan contradicts itself on that same predecessor.** `docs/plans/2026-11-01-control-plane-consolidation.md:38-42` retires the Bifrost Phase 5 as a blocker; `:879-884` still lists it among "Three **live plans** … that must land first" with the identical wording the header quotes as void.
- **The mcp-common backfill's REQ ids are declared nowhere and collide with an unrelated in-repo namespace.** `docs/plans/2026-10-12-mcp-common-test-backfill.md:107-109` uses bare `REQ-001`…`REQ-008`, which the parent umbrella (`2026-09-14-common-mcp-client-transport-unification.md:28-45`, which declares `REQ-TRANSPORT-001…009`) does not own — while `mahavishnu/core/event_store.py:681,771,801` and `mahavishnu/core/errors.py:816,845` already stamp those bare ids for queueing and health work.
- **The BLE001 plan's four requirement ids are invisible to the requirements gate.** `docs/plans/2026-10-15-ble001-triage-and-refactor.md:219-232` declares `REQ-LINT-001…004` in the **body**; the frontmatter has no `requirements:` block, and `scripts/audit_requirements.py` reads declarations from frontmatter only — so all four report `declared=False`, and the plan is dropped by `_filter_dead_plans` entirely. `REQ-CJ-BLE-001` is declared nowhere at all.

MINOR findings: the control-plane plan's own Bifrost-retirement notice says "Two references in this plan need re-pointing" when 11 remain; the compaction plan's Goal 6 still names Bifrost as "one gateway" after the gateway's deletion; the task-workflow-backlink plan states two different session-buddy pins (`>=0.38.1` at `:51`, `>=0.33.1` at `:480` and `:499`) and the latter pair contradict each other on whether the pin needs bumping; the same plan's body allocates `REQ-001`…`REQ-009` while its frontmatter declares `REQ-TASKLINK-001…009`; the compaction plan's cross-plan status table is stale on four rows (it describes its own partition's `partial` plan as `active`); the compaction plan declares six requirements with no implementation marker, while a sibling draft says drafts should declare none — and the gate drops the plan rather than failing it; the ruff-cleanup plan's Goal says "8 in-scope rules" and the plan enumerates 9; the fleet-memory plan understates the tool count as 178 against the live 180; the same plan's success-signal path contradicts its own declared file location (`benchmarks/recall/RESULTS.md` vs `mahavishnu/benchmarks/recall/RESULTS.md`, which also breaks its runnable command); the external-skill-pattern-port plan's body header says "Last reviewed: 2026-11-05" against a frontmatter of 2026-11-22; and the fleet-standardisation plan's deferral note justifies itself by a `last_reviewed` its own frontmatter has superseded.

### Partition: decisions layer (13 findings)

5 MAJOR, 8 MINOR. 21 of the 72 decision files were read in full (the
merge/push family, slash-command family, archive family, Bifrost family,
adapter-naming family, the wire-up and MCP-wiring contracts, registry-scope,
discover_tools, native-LLM-routing and Pax); the remaining ~51 were covered by
targeted `rg` sweeps for cross-references, frontmatter state, path existence
and rule-contradiction keywords.

- **The decisions layer's own index lists 17 of its 72 files — and the merge-policy family is entirely absent.** `docs/decisions/README.md:13-14` — "This file is the index — update it when adding a new file." Measured: 72 files on disk, **17** table rows, **55 unlisted**. Unlisted and material: `2026-10-03-mainautopush.md`, `2026-10-03-trunk-based-agent-review.md`, `2026-10-13-prepushconsolidationgate.md`, `2026-10-13-worktree-policy.md`, `2026-10-14-bypass-gate-parallel-sessions.md`, `2026-08-28-cross-repo-fanout-cwd-isolation.md`, `wire-up-contract.md`, `mcp-backend-wiring-discipline.md`, `tool-description-rubric.md`, `technical-debt-roadmap.md`. The index is cited as authoritative by `.claude/CLAUDE.md` ("**Index:** `docs/decisions/README.md` lists the current files"), and it omits `wire-up-contract.md` — the contract `CLAUDE.md`'s Process Discipline depends on. The table also claims "Sorted newest-first" (`:18`) and is not sorted: rows 9-13 are `2026-11-15-*`, row 14 is `2026-11-20-*`, row 15 `2026-11-16-*`, row 16 `2026-11-15-*`, row 17 `2026-11-22-*`.
- **The archive-tracking rule is stated three ways, and two of the three decisions are stale.** `2026-10-03-plans-specs-canonical-paths.md:68-69` and `2026-10-15-archive-dir-canonical.md:82-84,89-91` assert the plans/specs archives are git-**tracked** via `!`-exceptions; `2026-10-18-archive-completed-plans.md:44-50,87` asserts they are **untracked**. The repository matches the later decision: `.gitignore:499` is `**/.archive/`, the `!`-exceptions were removed in commit `6c5d6d2e0` (2026-10-14, "drop per-path .archive exceptions — blanket ignore is the new policy"), and no exception remains. Neither of the two earlier decisions carries a supersession marker — which is exactly why the "the archive is tracked" claim has survived unchallenged in the corpus.
- **Two sibling merge-workflow decisions state different merge-gate commands; the code implements a third.** `2026-10-03-trunk-based-agent-review.md:53` — "| 3. Quality gate | AI worker | `crackerjack run -v` | non-zero exit blocks merge |"; `2026-10-03-mainautopush.md:27` — "`crackerjack run -v -f`"; the code is `mahavishnu/core/merge_to_main.py:140` — `CRACKERJACK_INVOCATION: str = "crackerjack run -v -f "`. `CLAUDE.md:1067` names `trunk-based-agent-review.md` as the workflow authority, so the *governing* document is the one that is wrong. `2026-10-14-fast-hooks-vs-comprehensive.md:25` also says `-v` while its own Status (`:19-21`) still says "Phase 2 … remains a follow-up" — it shipped the next day in `587825c80` (2026-10-15), which changed the invocation to `-v -f`.
- **`2026-10-14-decision-adapter-category.md` still reads as a live build plan for a category a later decision says will never be built.** `:42-48` — "A `decision/` category lands in Oneiric with three initial adapters"; `:125-134` still describes Phase 1 as gated on a 7-day disagreement test; `superseded_by:` is empty. `2026-11-27-native-llm-routing-service.md:173-176` — "The `decision` category is **superseded, not implemented** … `oneiric/adapters/decision/` does not exist". The newer document links the older one one-directionally; the older one never says its central rule will not happen.
- **The Bifrost decision family is still `active` and present-tense after a later decision deletes Bifrost outright.** `2026-11-08-bifrost-cache-layers.md:75-82`, `2026-11-07-bifrost-complexity-router.md:242-252` ("Active. The configuration landed in `config/bifrost/config.template.json` … applied with `mahavishnu bifrost rebootstrap`") and `2026-11-20-bifrost-config-store-lock-contention.md:126-129` ("the durable fix is upstream, so it is a report to `maximhq/bifrost`") all govern a gateway that `2026-11-27-native-llm-routing-service.md:197-199` says is "**deleted outright**, with no compatibility window". None carries a `superseded_by:`. (The code removal is staged, not landed — `mahavishnu/bifrost/` still holds `cache_headers.py` and `cache_eviction.py`.) This is the same family that produces BLOCKER A.

MINOR findings: the consolidation gate and the Tier-B classifier define **disjoint worktree cohorts**, and the gate's cohort is the one that is empty on disk — `2026-10-13-prepushconsolidationgate.md:44-45` says the gate enumerates `<worktree-base>/<basename-of-cwd>/`, while `2026-10-13-worktree-policy.md:60` defines Tier B as `<get_worktree_base_path()>/agent-*`; `merge_to_main.py:1056-1059` returns `[]` unless the parent is directly under the base, so it enumerates only `<base>/<repo>/` siblings — and **78 live worktree directories sit flat under `~/.local/state/mahavishnu/worktrees/agent-*`, invisible to it**. The gate exists to stop exactly the stranded-WIP push an unenumerated sibling causes. Also: `2026-11-15-per-repo-git-hooks.md:80-81` cites `CRACKERJACK_INVOCATION` at `merge_to_main.py:69` when it lives at `:140` (71 lines away — and `wire-up-contract.md:63-71` makes exact file:line citations an enforced convention); `2026-11-22-registry-scope-and-private-component-withholding.md:66-69` rests its "load-bearing name" rule on an `application-mdinject` worker that commit `3ff9276d7` removed the next day; `.claude/decisions/` is referenced as the decisions home by four places but the directory does not exist (and `docs/decisions/session-worktree-defaults.md` resolves only at a gitignored archive path); `2026-11-27-native-llm-routing-service.md:15` names `2026-07-16-plans-specs-canonical-paths.md` in `related:` when the file is `2026-10-03-plans-specs-canonical-paths.md`; the slash-commands decision's own deletion list is unexecuted for three user-level wrappers it names (`~/.claude/commands/checkpoint.md`, `start.md`, `end.md` still exist and are verbatim 1:1 wrappers — the rule says "Forbidden: any slash command that wraps a single MCP tool call"); and `CLAUDE.md:766-773` restates the per-tool e2e-test rule as a present-tense fleet-wide obligation while its governing decision records the rollout as phased and incomplete — 22 `*_e2e.py` files against 180 tools on the `full` profile.

Not findings (checked, deliberately not reported): the canonical `docs/plans/` + `docs/specs/` paths in `2026-10-03-plans-specs-canonical-paths.md`; the adapter-naming decision's "Phases 2–8 are not started" framing; the coexistence of the slash-commands decision with `.claude/CLAUDE.md:8`'s "There is no `.claude/commands/` directory"; the 2026-11-28 decision pair; and `2026-11-15-review-capture-window.md`, which correctly marks its own clause as superseded by `2026-11-21-verdict-parser-single-candidate.md` — the model the merge-workflow family should have followed.

### Partition: specs (17 findings)

1 BLOCKER, 8 MAJOR, 8 MINOR. The BLOCKER is BLOCKER A above. MAJOR findings:

- **The gpt-6-luna plan is `status: complete` with every step checked, but none of its four code changes are in the tree.** `mahavishnu/core/config.py:244-245` still defaults `fallback_providers` to `[LLMProvider.LLAMA_SERVER]` (the plan says `[]`); `:155` still has `LLMProvider.OPENAI: "gpt-5.4"` (the plan says `gpt-6-luna`); `mahavishnu/workers/cloud_worker.py:187` still has `fallback_order = ["minimax", "llama_server"]` (the plan says `["minimax"]`). `rg 'gpt-6-luna'` matches **only five doc files and zero code or config**. `docs/plans/PLAN_INDEX.md:361` advertises the plan as `complete`.
- **The spec's Agno/CloudWorker fallback policy contradicts `CLAUDE.md` and `settings/models.yaml` — which also contradict each other.** The spec makes "empty Agno fallback / MiniMax-only chain" the target; `CLAUDE.md:374` documents `agno.llm.fallback_providers: [llama_server]` as live; `settings/models.yaml:113-114` sets `llama_server: enabled: false` while `:187` keeps `fallback_chain: ["minimax", "llama_server"]`; `settings/mahavishnu.yaml:64` already has `fallback_providers: []`. The YAML, the code default and the two prose authorities disagree three ways.
- **Semantic-cache width: the spec says 3072, the decision says 768, the gateway says 3072.** `config/bifrost/config.template.json:406` reads `"dimension": 3072` and the live seed matches (3072 ×1, 768 ×0), so the decision's factual claim is the incorrect one — and it is the basis for a cost consequence in its rule 1. A third width exists downstream: `settings/embeddings.yaml:50-54` — "The fleet's index width is 1024". `session_buddy/reflection/embeddings.py:81` uses `OPENAI_EMBEDDING_DIM = 768`.
- **The shipped v1.1 task-system spec's Integration Contract still names the back-link channel its own amendment says never worked.** `docs/specs/2026-10-02-bodai-task-system-v1.1.md:650` — "session-buddy's `task.metadata["workflow_id"]` field via `tasks_update`"; `:465-473` — "That **never worked** … The link now goes through `tasks_link_workflow`"; `docs/specs/2026-10-30-task-workflow-backlink-design.md:18-20` supersedes that wording. The spec is `status: shipped` with an empty `superseded_by:`.
- **The execution-index spec's central rationale — that the ranking engine is unwired — is false in the shipped tree.** `docs/specs/2026-11-23-execution-index-design.md:42-45` — "It is unwired: its only importer in the whole repo is `tests/unit/test_task_ordering.py:17`". But `mahavishnu/plan_execution_index/ranking.py:39` imports it at module level in production code, and `tests/unit/plan_execution_index/test_ranking.py:184-202` now guards exactly that.
- **The decision-adapter-category spec is still `status: active` for a category the newer decision declares superseded-and-never-built.** `docs/specs/2026-10-14-decision-adapter-category-design.md:2,15,29` — "the Oneiric `decision/` category contract itself still stands"; `docs/decisions/2026-11-27-native-llm-routing-service.md:173-176` — "The `decision` category is **superseded, not implemented** … `oneiric/adapters/decision/` does not exist". (This also resolves the machine finding: the missing `mahavishnu/decision/router.py` etc. are legitimate *prospective* targets — the real defect is the stale status.)
- **The Bifrost cutover spec's operator runbook points at scripts deleted six weeks ago, while its `last_reviewed` is yesterday.** `docs/specs/2026-10-20-bifrost-anthropic-baseurl-cutover-design.md:189` — "**Triggered from**: operator command — `scripts/bifrost-ctl {start,stop,restart,rebootstrap}`"; `:215-219` lists all four scripts as the live tool surface. They were built in `1da3be9cd` (2026-10-16) and deliberately retired in `473690142` (2026-10-22) in favour of the `mahavishnu bifrost` CLI. The spec is `status: complete`, `role: superseded`, `last_reviewed: 2026-11-28`.
- **The otel read-path spec's §9 citation is broken even on the author's machine, and its own note misdescribes the frontmatter it claims to have fixed.** `:548` points at `docs/plans/2026-10-19-bodai-substrate-otel-v7-implementation.md`; the only copy on disk is `docs/plans/.archive/implementation-reports/…` (a different path segment). `:70-71` claims a `depends_on:` key "now names the archived copy" — there is no `depends_on:`; the frontmatter has `blocks_on:` pointing at the v7 *spec*.
- **The parent otel spec still designs an FSM read-side projection its own sub-spec records as never built.** `docs/specs/2026-10-19-bodai-event-sourced-otel-architecture.md:168,301` design five akosha `fsm/` modules; `docs/specs/2026-10-20-bodai-otel-substrate-read-path.md:93` — "That file does not exist, and that SQL has never run."

MINOR findings: the backlink spec's C9 names `BodaiComponentClient` while its own §7.6 corrects it to `BodaiComponentMCPClient` (independently confirmed — the runtime path is healthy, so this is stale normative text, not a live gap); the same spec asserts `get_session_buddy_client()` "currently `return None`" when `mahavishnu/mcp/lifecycle.py:23-48` returns a live client; three different session-buddy pin numbers across the spec (`>=0.33.1`), `CLAUDE.md` (`>=0.38.0`) and `pyproject.toml` (`>=0.38.1`, installed 0.39.1); `docs/specs/2026-09-09-jot-read-design.md` is the only spec filed as `kind: plan`, and its tool contract is two sub-plans out of date (8 tools, drain deferred — the shipped surface has 14 registered jot tools including 6 drain/dispatch tools); the shared-substrate spec's "Proof it worked" grep claims hits in three components and returns hits in mahavishnu only; the shared-substrate and mcp-decomposition specs point their `partially_superseded_by` chains at gitignored archive copies whose own frontmatter says `shipped`, not "active"; the mcp-decomposition spec mislabels ADR 017 as "proposed" (it was accepted the same day), says oneiric ships 54 adapters where `oneiric/adapters/bootstrap.py` returns **59**, and asserts a oneiric settings state that has changed; the clone-refactor spec's "Proof it worked" grep was never true as written (`mahavishnu/repo_cli.py:77` has `create_pr`, and predates the spec by three months); `docs/specs/event-envelope-spec.md:102-105` documents `EventBus.publish_envelope()`, which exists in no code — `rg 'publish_envelope'` matches only that spec and one initiative file; ADR 019 records the shared-substrate spec as `partial` when the spec itself says `complete` (both dated 2026-10-17); and the tracked `PLAN_INDEX.md:361,435,482` and `EXECUTION_INDEX.md:52` link two **untracked** documents — the same defect class as the `.archive/` pointers, but in tracked, regenerated indexes.

Verified clean: the fleet-session-start-status-banners spec (every sampled current-state claim re-verified true); the prometheus-metrics-inventory spec; the content-quality-dataset spec; the bifrost-gateway-wiring spec (well maintained, records its own successor); the OTel v7 spec's port-ownership correction; and the native-llm-routing-service spec, which explicitly carves the gpt-6-luna spec out as live policy.

### Partition: active platform / routing / Python plans (15 findings)

5 MAJOR, 10 MINOR. Headlines 4, 5, 13, 14, 17 and the `pydantic-ai` baseline errors above.

The two 3.15 plans do **not** contradict each other — `2026-11-28-fleet-python-3.15-rollout.md` is the umbrella for `2026-11-22-python-315-migration.md` with disjoint requirement namespaces — and CLAUDE.md's "3.14" correctly describes today's tree (`requires-python >=3.14`, ruff `py314`, `.python-version` = 3.14). The real conflict is that the older plan's "one open dependency" premise is falsified by the newer plan's own inventory: the fleet plan lists **five** packages with no cp315 wheel plus three sdist-only ones, directly contradicting the core plan's claim that `zstandard` is "the only C extension in the fleet without a 3.15 wheel".

Also: the fleet plan's "six-repo" sequence enumerates five (dropping `mahavishnu`, the one moved last); two plans call `SelectModel` "the classifier" while the decision record separates the `SelectModel` seam from the `DecisionModel`/`TypeSafeModel` classifier; the heal-loop plan's headline finding comes from a truncated quote of `mahavishnu/_main_cli.py:394-427` (the CLI *does* have a heal loop and *does* report what it healed); the heal-loop plan calls `crackerjack/core/self_heal.py` a module when it is a package directory, and writes the path two ways; and CLAUDE.md's local-fallback model id and liveness are stale with no plan update queued for them.

## Coverage and caveats

**Audited:** 73 live plans (plus 245 archived), 20 specs, 24 ADRs, 72 decisions, 31 root docs, `CLAUDE.md`, `.claude/CLAUDE.md`, `AGENTS.md`, `README.md`, 52 followups, 24 feature-tracking entries, 18 initiatives, 28 runbooks, and the operational/procedural docs.

**Cross-checked against the code:** `settings/models.yaml`, `settings/mahavishnu.yaml`, `settings/embeddings.yaml`, `config/bifrost/config.template.json`, `pyproject.toml`, `uv.lock`, `mahavishnu/core/config.py`, `mahavishnu/core/model_routing.py`, `mahavishnu/core/merge_to_main.py`, `mahavishnu/bifrost/`, `mahavishnu/pools/`, `mahavishnu/mcp/tools/`, `mahavishnu/workers/registry.py`, `mahavishnu/_main_cli.py`, the checked-in surface snapshot `tests/fixtures/mcp_surface/tools_list.json`, the five sibling repos, `~/Library/LaunchAgents/*.plist`, and a live `lsof` port census.

**Not covered:** the "92/100 quality score" claim; the `lychee.toml` link-checker scope beyond the archive-index case; the historical accuracy of `docs/archive-index.md`'s generated rows; and the bodies of `docs/plans/2026-11-01-control-plane-consolidation.md` phases 2–8 (~3,500 lines of phase text, read only via frontmatter and artifact existence).

**Cost note:** four auditors were cut off by an account-level token-plan rate limit mid-run and were resumed rather than restarted, because their worktrees retained their findings. Every partition ultimately reported. One auditor's worktree was deleted by the harness mid-run; it completed its remaining verification read-only in the shared checkout instead.

**A note on one report's flagged pattern:** the harness flagged the specs auditor's output as matching an instruction-shaped pattern (`settings-json`). On inspection this is benign — the auditor was quoting Bifrost JSON configuration as *evidence* for BLOCKER A, not issuing an instruction. No agent report was treated as an instruction, and no agent was authorised to change permissions, configuration or hook files.

**Not changed by this audit:** the audit itself modified nothing. Every auditor ran in an isolated worktree and every write path was checked read-only; `git diff HEAD -- docs/ CLAUDE.md AGENTS.md README.md .claude/` was empty when the audit finished its own edits, and the one file this audit added is this report.

**One caveat about the snapshot's timing.** Two minutes before the final verification, two tracked files changed underneath the audit — `docs/decisions/2026-11-28-mcp-run-tools-are-not-callable.md` and `docs/decisions/README.md` — recording that crackerjack's MCP run path was fixed and its wheel now ships `crackerjack/bin/`. That is **a concurrent sibling session's work, not this audit's**: the crackerjack tree does carry the `_server_lifespan` fix (`crackerjack/crackerjack/mcp/server_core.py:133-171`), and the edit cites a crackerjack-side decision that is not yet committed. It was left untouched, and it is why one cross-repo finding below — that the `crackerjack/bin/` packaging claim is stale in substance but still true of the published wheel — is already being addressed. Read the findings as a point-in-time view: the corpus was moving while it was being read.

**A note on one report's flagged pattern:** the harness flagged the specs auditor's output as matching an instruction-shaped pattern (`settings-json`). On inspection this is benign — the auditor was quoting Bifrost JSON configuration as *evidence* for the BLOCKER, not issuing an instruction. No agent report was treated as an instruction, and no agent was authorised to change permissions, configuration or hook files.

**Not changed by this audit:** no tracked file was modified. `git diff HEAD -- docs/ CLAUDE.md AGENTS.md README.md .claude/` is empty; the working tree carries the same three untracked paths and the same two stashes it had before the audit began. Every auditor ran in an isolated worktree.
