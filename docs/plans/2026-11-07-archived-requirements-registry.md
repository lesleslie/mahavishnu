---
status: active
role: canonical
kind: reference
date: '2026-11-07'
last_reviewed: '2026-12-21'
superseded_by:
topic: archived-requirements-registry
title: Archived requirements registry — declarations carried forward from retired plans
requirements:
  - id: REQ-CLONE-001
    title: verify_proposal blocks the DAG on a REJECT consensus
    origin_plan: docs/plans/.archive/2026-09-25-clone-refactor-wireup.md
  - id: REQ-CLONE-007
    title: The DAG's initial state write lands before the first step
    origin_plan: docs/plans/.archive/2026-09-25-clone-refactor-wireup.md
  - id: REQ-CLONE-009
    title: "Cluster claim: a refactor job claims its cluster once"
    origin_plan: docs/plans/.archive/2026-09-25-clone-refactor-wireup.md
  - id: REQ-CLONE-013
    title: Subprocess git errors split into typed transient and permanent exceptions, with a retry_condition_fn
    origin_plan: docs/plans/.archive/2026-09-25-clone-refactor-wireup.md
  - id: REQ-CLONE-014
    title: MCPStateBackend.try_put_with_log_context writes best-effort and logs a structured line
    origin_plan: docs/plans/.archive/2026-09-25-clone-refactor-wireup.md
  - id: REQ-CLONE-015
    title: cluster_id is normalized at the MCP tool layer
    origin_plan: docs/plans/.archive/2026-09-25-clone-refactor-wireup.md
  - id: REQ-CLONE-016
    title: The @flow body has an explicit asyncio.CancelledError arm
    origin_plan: docs/plans/.archive/2026-09-25-clone-refactor-wireup.md
  - id: REQ-IDX-001
    title: All 3 broken drafts have YAML-valid frontmatter; semantic content preserved
    origin_plan: docs/plans/.archive/2026-10-12-plan-index-sync-script-hardening.md
  - id: REQ-IDX-002
    title: "extract_frontmatter uses a line-anchored parser; body --- markers do not match"
    origin_plan: docs/plans/.archive/2026-10-12-plan-index-sync-script-hardening.md
  - id: REQ-IDX-003
    title: _has_frontmatter reads the full file, not just the first 4096 bytes
    origin_plan: docs/plans/.archive/2026-10-12-plan-index-sync-script-hardening.md
  - id: REQ-IDX-004
    title: "Regression test: frontmatter with multiline unquoted :-containing value parses"
    origin_plan: docs/plans/.archive/2026-10-12-plan-index-sync-script-hardening.md
  - id: REQ-IDX-005
    title: "Regression test: frontmatter with body --- markers does not mis-extract"
    origin_plan: docs/plans/.archive/2026-10-12-plan-index-sync-script-hardening.md
  - id: REQ-IDX-006
    title: "Regression test: frontmatter larger than 4 KiB parses correctly"
    origin_plan: docs/plans/.archive/2026-10-12-plan-index-sync-script-hardening.md
  - id: REQ-MATH-001
    title: Queueing library exposes M/M/c fit and Kingman/Erlang-C wait-time prediction
    origin_plan: docs/plans/.archive/2026-09-10-bodai-math-initiatives-tier1.md
  - id: REQ-MATH-002
    title: Queueing-theoretic wait estimate is an additive routing signal
    origin_plan: docs/plans/.archive/2026-09-10-bodai-math-initiatives-tier1.md
  - id: REQ-MATH-003
    title: Predicted vs. observed wait time persisted alongside the routing-decision record
    origin_plan: docs/plans/.archive/2026-09-10-bodai-math-initiatives-tier1.md
  - id: REQ-MATH-004
    title: Change-point library exposes CUSUM and Page-Hinkley with ARL₀ ≥ 10,000
    origin_plan: docs/plans/.archive/2026-09-10-bodai-math-initiatives-tier1.md
  - id: REQ-MATH-005
    title: Change-point detector integrates with mahavishnu/core/observability.py
    origin_plan: docs/plans/.archive/2026-09-10-bodai-math-initiatives-tier1.md
  - id: REQ-MATH-006
    title: Reference 3-sigma detector remains available as gated fallback alongside change-point
    origin_plan: docs/plans/.archive/2026-09-10-bodai-math-initiatives-tier1.md
  - id: REQ-MATH-007
    title: Tier 2 and Phase D re-evaluation triggers implemented in scripts/feature_eligibility.py
    origin_plan: docs/plans/.archive/2026-09-10-bodai-math-initiatives-tier1.md
  - id: REQ-MATH-008
    title: Per-pool arrival timestamps recorded at the route boundary
    origin_plan: docs/plans/.archive/2026-09-10-bodai-math-initiatives-tier1.md
  - id: REQ-MATH-009
    title: Continuous metric sample stream available via new fixed-cadence sampler
    origin_plan: docs/plans/.archive/2026-09-10-bodai-math-initiatives-tier1.md
  - id: REQ-ORC-001
    title: Routing fitness scoring respects affinity classes
    origin_plan: docs/plans/.archive/2026-08-29-orchestrator-research-synthesis.md
  - id: REQ-ORC-002
    title: Pool routing strategies cover affinity, peer affinity, least-loaded, round-robin, random
    origin_plan: docs/plans/.archive/2026-08-29-orchestrator-research-synthesis.md
  - id: REQ-ORC-003
    title: Multi-pool orchestration routes work across heterogeneous backends
    origin_plan: docs/plans/.archive/2026-08-29-orchestrator-research-synthesis.md
  - id: REQ-ORC-004
    title: Cross-component orchestration includes Akosha, Dhara, Session-Buddy, Crackerjack integrations
    origin_plan: docs/plans/.archive/2026-08-29-orchestrator-research-synthesis.md
  - id: REQ-ORC-005
    title: Health-aware pool selection can mark degraded pools unavailable
    origin_plan: docs/plans/.archive/2026-08-29-orchestrator-research-synthesis.md
  - id: REQ-OSUB-A-001
    title: SB cache delegates entirely to oneiric MemoryCacheAdapter
    origin_plan: docs/plans/.archive/2026-09-27-shared-bodai-substrate-phase-a.md
  - id: REQ-OSUB-A-002
    title: SB deletes both runtime CREATE TABLE query_cache_l2 blocks (query_cache.py + reflection_adapter_oneiric.py)
    origin_plan: docs/plans/.archive/2026-09-27-shared-bodai-substrate-phase-a.md
  - id: REQ-PI-001
    title: PiPool npx_command allowlist (rejects arbitrary binaries)
    origin_plan: docs/plans/.archive/2026-09-07-pi-pool-backend.md
  - id: REQ-PI-002
    title: PiPool implements BasePool ABC contract
    origin_plan: docs/plans/.archive/2026-09-07-pi-pool-backend.md
  - id: REQ-PI-003
    title: PiPool subprocess env stripping (sensitive keys never leaked)
    origin_plan: docs/plans/.archive/2026-09-07-pi-pool-backend.md
  - id: REQ-PI-004
    title: PiPool.scale raises NotImplementedError for n>1 (matches SessionBuddyPool)
    origin_plan: docs/plans/.archive/2026-09-07-pi-pool-backend.md
  - id: REQ-PI-005
    title: PiPool.start runs startup_self_test and records version
    origin_plan: docs/plans/.archive/2026-09-07-pi-pool-backend.md
  - id: REQ-PI-006
    title: PiPool.health_check exposes rpc_latency_ms and startup_self_test block
    origin_plan: docs/plans/.archive/2026-09-07-pi-pool-backend.md
  - id: REQ-PI-007
    title: PiPool.execute_task maps RPC errors to pool result shape
    origin_plan: docs/plans/.archive/2026-09-07-pi-pool-backend.md
  - id: REQ-PI-008
    title: PiPool unit tests cover scale, env-stripping, npx-allowlist, and registry
    origin_plan: docs/plans/.archive/2026-09-07-pi-pool-backend.md
  - id: REQ-SM-001
    title: Pluggable MergeStrategy enum on MahavishnuSettle.apply path
    origin_plan: docs/plans/.archive/2026-09-10-settle-semantic-merge.md
  - id: REQ-SM-002
    title: Mergiraf shell-out driver with lazy first-call PATH probe
    origin_plan: docs/plans/.archive/2026-09-10-settle-semantic-merge.md
  - id: REQ-SM-003
    title: Loud-failure MergeDriverUnavailableError when mergiraf missing under SEMANTIC
    origin_plan: docs/plans/.archive/2026-09-10-settle-semantic-merge.md
  - id: REQ-SM-004
    title: Per-binding merge_strategy field in SettleRunRecord (Dhara-persisted)
    origin_plan: docs/plans/.archive/2026-09-10-settle-semantic-merge.md
  - id: REQ-SM-005
    title: MahavishnuSettings.merge_driver_required startup guard (MahavishnuApp._init_observability)
    origin_plan: docs/plans/.archive/2026-09-10-settle-semantic-merge.md
  - id: REQ-SM-006
    title: git-merge-tree --name-only diagnostic subprocess for SEMANTIC strategy (deferred)
    origin_plan: docs/plans/.archive/2026-09-10-settle-semantic-merge.md
  - id: REQ-SM-007
    title: MergeStrategy serialization round-trip (to_dict → from_dict → equal)
    origin_plan: docs/plans/.archive/2026-09-10-settle-semantic-merge.md
  - id: REQ-SM-008
    title: scripts/check_merge_driver.py probes binary + tree-sitter grammars + git version
    origin_plan: docs/plans/.archive/2026-09-10-settle-semantic-merge.md
  - id: REQ-SM-009
    title: /health merge_driver.{available, binary, version, grammars, degraded_since}
    origin_plan: docs/plans/.archive/2026-09-10-settle-semantic-merge.md
  - id: REQ-WEBHOOK-001
    title: The durable webhook receiver is mounted on the production HTTP app regardless of a2a.enabled
    origin_plan: docs/plans/.archive/2026-08-10-m-webhook-durable.md
  - id: REQ-WEBHOOK-002
    title: The durable receiver's mount is declared before the A2A catch-all, so /durable-webhooks/webhook stays reachable
    origin_plan: docs/plans/.archive/2026-08-10-m-webhook-durable.md
  - id: REQ-WEBHOOK-003
    title: The durable receiver refuses a webhook_id that is not a usable key fragment, matching the read path's guard
    origin_plan: docs/plans/.archive/2026-08-10-m-webhook-durable.md
  - id: REQ-WEBHOOK-004
    title: The durable receiver's route requires the fleet's bearer credential and fails closed without one
    origin_plan: docs/plans/.archive/2026-08-10-m-webhook-durable.md
  - id: REQ-TASKLINK-001
    title: "session-buddy exposes tasks_link_workflow as the sole writer of Task.workflow_id"
    origin_plan: docs/plans/.archive/2026-10-30-task-workflow-backlink.md
  - id: REQ-TASKLINK-006
    title: "The handoff back-link step uses the typed channel"
    origin_plan: docs/plans/.archive/2026-10-30-task-workflow-backlink.md
  - id: REQ-TASKLINK-007
    title: "The dispatch step produces a real workflow_id"
    origin_plan: docs/plans/.archive/2026-10-30-task-workflow-backlink.md
  - id: REQ-TASKLINK-008
    title: "The handoff tool and the sweeper bind a real session-buddy client"
    origin_plan: docs/plans/.archive/2026-10-30-task-workflow-backlink.md
  - id: REQ-TASKLINK-009
    title: "The orphan sweeper converges"
    origin_plan: docs/plans/.archive/2026-10-30-task-workflow-backlink.md
  - id: REQ-TASKLINK-010
    title: "The workflow's outcome is written back to the task"
    origin_plan: docs/plans/.archive/2026-10-30-task-workflow-backlink.md
  - id: REQ-SUB-001
    title: "Substrate URL resolves to mahavishnu's own MCP server"
    origin_plan: docs/plans/.archive/2026-10-31-mcp-substrate-rewire.md
  - id: REQ-SUB-002
    title: "KV tools are registered at every tool profile tier"
    origin_plan: docs/plans/.archive/2026-10-31-mcp-substrate-rewire.md
  - id: REQ-SUB-003
    title: "Durable state reads and writes through the live KV tools"
    origin_plan: docs/plans/.archive/2026-10-31-mcp-substrate-rewire.md
  - id: REQ-SUB-004
    title: "No default or fallback points at the decommissioned port"
    origin_plan: docs/plans/.archive/2026-10-31-mcp-substrate-rewire.md
  - id: REQ-SUB-005
    title: "Analytics with no writer report the absence of a source"
    origin_plan: docs/plans/.archive/2026-10-31-mcp-substrate-rewire.md
  - id: REQ-SUB-006
    title: "The internal principal is granted only on a verified credential"
    origin_plan: docs/plans/.archive/2026-10-31-mcp-substrate-rewire.md
  - id: REQ-SUBSTR-001
    title: "No call site resolves a substrate function by dynamic module lookup"
    origin_plan: docs/plans/.archive/2026-10-31-substrate-calltime-rewire.md
  - id: REQ-SUBSTR-002
    title: "The substrate and the KV tools share one store instance"
    origin_plan: docs/plans/.archive/2026-10-31-substrate-calltime-rewire.md
  - id: REQ-SUBSTR-003
    title: "Substrate writes persist and reads return the stored payload"
    origin_plan: docs/plans/.archive/2026-10-31-substrate-calltime-rewire.md
  - id: REQ-SUBSTR-004
    title: "Each call site's sync/async shape matches the substrate contract"
    origin_plan: docs/plans/.archive/2026-10-31-substrate-calltime-rewire.md
  - id: REQ-SUBSTR-005
    title: "A reader outside the server process reads through the server"
    origin_plan: docs/plans/.archive/2026-10-31-substrate-calltime-rewire.md
  - id: REQ-BIFROST-046
    title: "The complexity router's cost is measurable from the gateway's own request log"
    origin_plan: docs/plans/.archive/2026-11-07-bifrost-complexity-accounting.md
  - id: REQ-BIFROST-047
    title: "Each classified request is attributed to the outcome it actually had"
    origin_plan: docs/plans/.archive/2026-11-07-bifrost-complexity-accounting.md
  - id: REQ-BIFROST-048
    title: "The accounting is reachable from the operator's command line"
    origin_plan: docs/plans/.archive/2026-11-07-bifrost-complexity-accounting.md
  - id: REQ-FLEETHOOK-002
    title: "The Mahavishnu banner names active pools and their worker counts"
    origin_plan: docs/plans/.archive/2026-11-21-fleet-session-start-status-banners.md
  - id: REQ-FLEETHOOK-003
    title: "mahavishnu_ecosystem_status reports real per-service health"
    origin_plan: docs/plans/.archive/2026-11-21-fleet-session-start-status-banners.md
  - id: REQ-FLEETHOOK-007
    title: "No banner hook can block session startup"
    origin_plan: docs/plans/.archive/2026-11-21-fleet-session-start-status-banners.md
  - id: REQ-PRUNE-001
    title: "A squash-merged branch is classified as merged however many commits it carried"
    origin_plan: docs/plans/.archive/2026-11-21-prune-squash-merged-detection.md
  - id: REQ-PRUNE-002
    title: "The prune sweep enumerates every worktree git knows about, not only the coordinator's registry"
    origin_plan: docs/plans/.archive/2026-11-21-prune-squash-merged-detection.md
  - id: REQ-PRUNE-003
    title: "A locked worktree is never offered for removal"
    origin_plan: docs/plans/.archive/2026-11-21-prune-squash-merged-detection.md
  - id: REQ-PRUNE-004
    title: "The porcelain parser reads git's block format, so the provider lists every worktree"
    origin_plan: docs/plans/.archive/2026-11-21-prune-squash-merged-detection.md
  - id: REQ-PRIVSCRUB-001
    title: "No proprietary repository name appears in a committable file outside a dated-history path"
    origin_plan: docs/plans/.archive/2026-11-22-private-repo-leak-scrub.md
  - id: REQ-PRIVSCRUB-003
    title: "Mahavishnu's live documentation, patterns, and scripts name no private repository"
    origin_plan: docs/plans/.archive/2026-11-22-private-repo-leak-scrub.md
  - id: REQ-PRIVSCRUB-005
    title: "The private-application worker is reachable from per-machine configuration"
    origin_plan: docs/plans/.archive/2026-11-22-private-repo-leak-scrub.md
  - id: REQ-PLANEXEC-001
    title: "Corpus inclusion is an explicit function of status, role and kind"
    origin_plan: docs/plans/.archive/2026-11-23-execution-index.md
  - id: REQ-PLANEXEC-002
    title: "The feature-tracking status vocabulary maps onto the plan lifecycle"
    origin_plan: docs/plans/.archive/2026-11-23-execution-index.md
  - id: REQ-PLANEXEC-003
    title: "PlanRecord carries the plan's declared requirements and related plans"
    origin_plan: docs/plans/.archive/2026-11-23-execution-index.md
  - id: REQ-PLANEXEC-004
    title: "Every fact declares its provenance as verified or advisory"
    origin_plan: docs/plans/.archive/2026-11-23-execution-index.md
  - id: REQ-PLANEXEC-005
    title: "Blocker targets resolve to exactly one of five states"
    origin_plan: docs/plans/.archive/2026-11-23-execution-index.md
  - id: REQ-PLANEXEC-006
    title: "The dependency graph is derived from blocks_on, not declared twice"
    origin_plan: docs/plans/.archive/2026-11-23-execution-index.md
  - id: REQ-PLANEXEC-007
    title: "Bundles are formed only from verified shared signals"
    origin_plan: docs/plans/.archive/2026-11-23-execution-index.md
  - id: REQ-PLANEXEC-008
    title: "Ranking drives the existing TaskOrderer instead of a new ranker"
    origin_plan: docs/plans/.archive/2026-11-23-execution-index.md
  - id: REQ-PLANEXEC-010
    title: "The index renders to a tracked markdown document"
    origin_plan: docs/plans/.archive/2026-11-23-execution-index.md
  - id: REQ-PLANEXEC-011
    title: "A CI gate fails when the execution index is stale"
    origin_plan: docs/plans/.archive/2026-11-23-execution-index.md
  - id: REQ-PLANEXEC-012
    title: "A fleet-wide blocks_on checker fails loudly on broken targets"
    origin_plan: docs/plans/.archive/2026-11-23-execution-index.md
  - id: REQ-PLANEXEC-013
    title: "The fleet deferral is machine-readable, not prose-only"
    origin_plan: docs/plans/.archive/2026-11-23-execution-index.md
  - id: REQ-EXECIDX-001
    title: "The Surface column names the shape of the work and never a registry entry"
    origin_plan: docs/plans/.archive/2026-11-30-execution-index-consumable-surface.md
  - id: REQ-EXECIDX-002
    title: "Every ranked row states the capability it needs"
    origin_plan: docs/plans/.archive/2026-11-30-execution-index-consumable-surface.md
  - id: REQ-EXECIDX-003
    title: "The render path reads no live registry"
    origin_plan: docs/plans/.archive/2026-11-30-execution-index-consumable-surface.md
  - id: REQ-EXECIDX-004
    title: "The ranking reads the mapped lifecycle status, not the raw one"
    origin_plan: docs/plans/.archive/2026-11-30-execution-index-consumable-surface.md
  - id: REQ-EXECIDX-005
    title: "Confidence is 0.5 per pending blocker and nothing else"
    origin_plan: docs/plans/.archive/2026-11-30-execution-index-consumable-surface.md
  - id: REQ-EXECIDX-006
    title: "The corpus includes docs/feature-tracking/"
    origin_plan: docs/plans/.archive/2026-11-30-execution-index-consumable-surface.md
  - id: REQ-EXECIDX-007
    title: "A feature row states its own requirement and its own priority"
    origin_plan: docs/plans/.archive/2026-11-30-execution-index-consumable-surface.md
  - id: REQ-EXECIDX-008
    title: "The corpus directory set is declared once and drives the walk, the pathspec and the disclosure"
    origin_plan: docs/plans/.archive/2026-11-30-execution-index-consumable-surface.md
  - id: REQ-EXECIDX-009
    title: "The ranked result is obtainable as data from one implementation"
    origin_plan: docs/plans/.archive/2026-11-30-execution-index-consumable-surface.md
  - id: REQ-EXECIDX-010
    title: "The callable surface distinguishes no-corpus from an empty ranking"
    origin_plan: docs/plans/.archive/2026-11-30-execution-index-consumable-surface.md
  - id: REQ-EXECIDX-011
    title: "The MCP tool is registered, authorized and e2e-covered"
    origin_plan: docs/plans/.archive/2026-11-30-execution-index-consumable-surface.md
  - id: REQ-EXECIDX-012
    title: "The CLI command mirrors the MCP tool"
    origin_plan: docs/plans/.archive/2026-11-30-execution-index-consumable-surface.md
  - id: REQ-EXECIDX-013
    title: "The tracked document and the callable result agree"
    origin_plan: docs/plans/.archive/2026-11-30-execution-index-consumable-surface.md
  - id: REQ-EXECIDX-014
    title: "The plan-index surfaces are not reachable by name alone"
    origin_plan: docs/plans/.archive/2026-11-30-execution-index-consumable-surface.md
  - id: REQ-YAML-005
    title: "A CI guard requires the operator config to cover every TaskCategory"
    origin_plan: docs/plans/.archive/2026-11-05-yaml-backed-model-routing.md
  - id: REQ-YAML-007
    title: "No unread config key implies a live knob"
    origin_plan: docs/plans/.archive/2026-11-05-yaml-backed-model-routing.md
  - id: REQ-CX2-001
    title: "MCP tool surface functions at or below complexity 15"
    origin_plan: docs/plans/.archive/2026-11-15-pyscn-complexity-ceiling-15.md
  - id: REQ-CX2-002
    title: "Core runtime functions at or below complexity 15"
    origin_plan: docs/plans/.archive/2026-11-15-pyscn-complexity-ceiling-15.md
  - id: REQ-CX2-003
    title: "CLI command functions at or below complexity 15"
    origin_plan: docs/plans/.archive/2026-11-15-pyscn-complexity-ceiling-15.md
  - id: REQ-CX2-004
    title: "Engine, jot, TUI, websocket and bifrost functions at or below complexity 15"
    origin_plan: docs/plans/.archive/2026-11-15-pyscn-complexity-ceiling-15.md
  - id: REQ-DSPROG-001
    title: "Pool dispatch emits progress notifications while in flight"
    origin_plan: docs/plans/.archive/2026-11-15-pool-dispatch-progress-heartbeat.md
  - id: REQ-DSPROG-002
    title: "The injected context stays out of the MCP tool schema"
    origin_plan: docs/plans/.archive/2026-11-15-pool-dispatch-progress-heartbeat.md
  - id: REQ-DSPROG-003
    title: "A dispatch without a client progress token runs unchanged"
    origin_plan: docs/plans/.archive/2026-11-15-pool-dispatch-progress-heartbeat.md
  - id: REQ-SLASHCMD-003
    title: "Cross-component activity is reachable through an MCP tool"
    origin_plan: docs/plans/.archive/2026-11-28-slash-command-consolidation.md
  - id: REQ-SLASHCMD-004
    title: "Merge pipeline is reachable through an MCP tool with push human-gated"
    origin_plan: docs/plans/.archive/2026-11-28-slash-command-consolidation.md
  - id: REQ-SWEEPERHYGIENE-001
    title: "The sweeper reads the messages it is delivered"
    origin_plan: docs/plans/.archive/2026-11-21-task-orphan-sweeper-group-hygiene.md
  - id: REQ-SWEEPERHYGIENE-002
    title: "The sweeper reclaims pending entries held by dead consumers"
    origin_plan: docs/plans/.archive/2026-11-21-task-orphan-sweeper-group-hygiene.md
  - id: REQ-SWEEPERHYGIENE-003
    title: "Zombie PEL entries left by stream trimming are purged"
    origin_plan: docs/plans/.archive/2026-11-21-task-orphan-sweeper-group-hygiene.md
  - id: REQ-SWEEPERHYGIENE-004
    title: "Stale consumers are pruned so the consumer table stays bounded"
    origin_plan: docs/plans/.archive/2026-11-21-task-orphan-sweeper-group-hygiene.md
  - id: REQ-SWEEPERHYGIENE-005
    title: "Recovered entries go through the same recovery path as live ones"
    origin_plan: docs/plans/.archive/2026-11-21-task-orphan-sweeper-group-hygiene.md
  - id: REQ-SWEEPERHYGIENE-006
    title: "Health reports the sweeper's real counters instead of a bare ok"
    origin_plan: docs/plans/.archive/2026-11-21-task-orphan-sweeper-group-hygiene.md
  - id: REQ-CX-001
    title: "pool_route_execute complexity at or below 25"
    origin_plan: docs/plans/.archive/2026-11-07-pyscn-complexity-refactor.md
  - id: REQ-CX-002
    title: "team_from_goal complexity at or below 25"
    origin_plan: docs/plans/.archive/2026-11-07-pyscn-complexity-refactor.md
  - id: REQ-CX-003
    title: "prune_merged_worktrees._run complexity at or below 25"
    origin_plan: docs/plans/.archive/2026-11-07-pyscn-complexity-refactor.md
  - id: REQ-CX-004
    title: "cross_repo_search complexity at or below 25"
    origin_plan: docs/plans/.archive/2026-11-07-pyscn-complexity-refactor.md
  - id: REQ-CX-005
    title: "No redundant bool cast in repository_surface"
    origin_plan: docs/plans/.archive/2026-11-07-pyscn-complexity-refactor.md
---

# Archived requirements registry — declarations carried forward from retired plans

> **Why this file exists.** `scripts/audit_requirements.py` reads requirement
> declarations from plan frontmatter. The plans under `docs/plans/.archive/`
> hold declarations whose implementations are still live in this repository,
> but `.archive/` is **git-ignored and untracked** (`.gitignore`: `.archive/`),
> so those declarations exist only on machines that archived the plans
> locally. The audit now skips `.archive/` entirely, which is what makes its
> verdict identical on every machine — and it means these IDs need a tracked
> home, which is this file.
>
> Each entry names the retired plan that originally declared it. Edit the
> original plan if it still exists on your machine; edit nothing here unless
> you are correcting a title.
>
> **Regenerating.** The set is derived from the audit: every requirement ID
> referenced in this repository that no tracked plan declares. Re-run
> `python scripts/audit_requirements.py` after adding a plan and check that
> nothing new is undeclared.

**108 requirements carried forward.** Every one of them has a live
code reference in this repository, so none of them is an orphan.

The last fifteen arrived when the audit's pytest-marker reference kind
started matching again. That kind was dead — its pattern demanded
exactly one whitespace character before the closing paren, so it never
matched the `["REQ-001"])` every caller writes — which meant the audit
reported zero pytest-marker references across the fleet while the
markers were there. With the kind live, the markers in
`tests/unit/clone/`, `tests/unit/scripts_tests/` and
`tests/integration/test_query_cache_l2_orphaned.py` became visible, and
every ID they carry was declared only in a git-ignored archive. The
registry is where those declarations belong: the implementation is still
live, so the requirement is still live, and the archive is not a tracked
home.

**2026-12-21 archive pass.** 56 further declarations were carried forward from the plans archived in that pass, 2 more from the 2026-11-05 YAML-backed model routing plan, preserving the requirement IDs whose implementations remain live in this repository.
