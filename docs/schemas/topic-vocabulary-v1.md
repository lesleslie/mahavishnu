---
title: Oneiric Topic Vocabulary
status: active
role: canonical
topic: lifecycle
last_reviewed: 2026-12-27
---

# Topic Vocabulary v1

**Date:** 2026-07-16
**Status:** accepted <!-- legacy status — see YAML frontmatter -->

## Goal

This document provides a curated seed list of topic slugs used in
the `topic:` field of YAML frontmatter across Bodai documentation. The
vocabulary is intentionally small and opinionated: it exists to keep the most
common documentation areas consistently labeled so they can be grouped,
filtered, and cross-referenced. Free-form values are **allowed** — a document
may use a `topic:` slug that is not in this seed list — but the frontmatter
validator will emit a **warning** for any slug it does not recognize, nudging
authors either to reuse an existing slug or to add a new one here via the
contribution workflow below. The validator loads the packaged oneiric seed
list and unions it with this repo-local file, so this file acts as the
supplemental additions layer for Mahavishnu-specific topics.

## Seed List

| Slug | Definition |
|------|------------|
| `oneiric-config` | Oneiric layered configuration (defaults, settings/*.yaml, MAHAVISHNU\_* env vars). |
| `mcp-design` | MCP-first architecture, tool registration, server design. |
| `error-handling` | Exception hierarchy, retry, circuit breaker, dead-letter queue (ADR 003). |
| `storage-consolidation` | Akosha/Oneiric/Session-Buddy storage ownership. |
| `memory-architecture` | Unified memory layer across Bodai components (ADR 005). |
| `adapter-architecture` | Engine adapter (Prefect/LlamaIndex/Agno/Pydantic-AI) patterns. |
| `adapter-registry` | Hybrid adapter registry with dynamic discovery (ADR 009). |
| `adapter-security` | Adapter security specification (ADR 010 — superseded by ADR 017, `docs/adr/017-oneiric-shared-persistence-substrate.md`; the ADR is `role: superseded`). |
| `adapter-tool-boundary` | Mahavishnu ↔ adapter-registry tool boundary (ADR 013). |
| `saga-pattern` | Saga coordinator for distributed transactions (ADR 007). |
| `zero-downtime-migration` | Zero-downtime SQLite-to-PostgreSQL migration (ADR 008). |
| `terminal` | iTerm2, MockTerminal, CrowTerminal, GenericShellWorker, workers/protocol.py. |
| `worker-output-compaction` | Tool-output compaction for LLM worker sessions — RTK-style output filters, the context-composition measurement that sizes the lever, and the agent hook seam that keeps compacted bytes in the cached request prefix. |
| `routing-composition` | Two-router composition, fitness feedback loop, peer affinity (ADR 011 / ADR 014). |
| `honcho-routing` | Honcho peer-model routing precedence (ADR 014). |
| `learning-pipeline` | Skill distillation, conscious agent, pattern library (ADR 012). |
| `observability` | Bodai observability surface, EventBridge subscriber pattern, Phase 6. |
| `auth` | Auth standardization (Bodai auth spec), JWT, multi-provider. |
| `convergence-control-plane` | Convergence program C0-C7, umbrella plans. |
| `worktree-management` | Worktree MCP dispatcher, isolation, planning. |
| `persistence` | State persistence across checkpoints, session restarts, and subagent dispatch windows (covers git stash/rebase cycles, auto-checkpoint hooks, durable storage paths). |
| `lifecycle` | Wiring lifecycle for components, plans, and followups — drafted/active/partial/shipped/complete transitions, completion reports, plan-to-followup handoffs. |
| `plugin-standardization` | Claude Code plugin manifest, marketplace layout, slash command namespace, plugin validation scaffold (introduced for Bodai plugin rollout 2026-07-16). |
| `resolver` | Oneiric candidate discovery, precedence, explainability, and universal component resolution. |
| `lifecycle-hooks` | Oneiric activation, health-check, hot-swap, rollback, and cleanup hook contracts. |
| `decision-index` | `.claude/decisions/` README index file (canonical decision inventory). |
| `deployability-discipline` | Bodai deployability rule: standalone-by-default, harness-agnostic interface, serverless-deployable runtime. See `oneiric/docs/adr/0001-deployability-discipline.md` (proposed 2026-09-26). |
| `absolute-path-scrub` | Removing absolute home-directory paths from a tracked tree so a published artifact discloses no machine-specific path. |
| `acp-v15-followups` | The follow-ups deferred from the ACP v1.0 server build plan — seven open items and one resolved. |
| `adapter-composition` | Composing an engine adapter and a terminal worker substrate into one workflow: one execution id, one span tree, one cost rollup. |
| `agent-cost-telemetry` | Splitrail agent token and cost telemetry flowing into the Akosha OpenTelemetry substrate. |
| `agno-failover-gateway` | The Agno adapter's mid-run provider failover, its gateway credential resolution, and the Pi pool's missing gateway key. |
| `agno-llm-routing` | The Agno adapter's LLM provider chain — MiniMax primary, the local llama-server as fallback. |
| `agno-memory-field-validator-silent-skip` | The Agno memory config's `@field_validator` silently skipping when `connection_string` is omitted. |
| `ai-dep-group-transitive-bloat` | The `ai` optional dependency group pulling five LLM providers and a heavy `google-cloud-*` chain into a lean install. |
| `archived-requirements-registry` | The registry of requirement declarations carried forward from retired plans, so an archived plan's contract is not lost. |
| `backup-cli-broad-typer-exit` | The backup CLI's broad `except Exception` swallowing `typer.Exit`, which printed the error twice. |
| `beartype-pytest-cov-py314` | The circular-import block where beartype, pytest-cov and Python 3.14 meet during coverage collection. |
| `bifrost-anthropic-baseurl-cutover` | Cutting Claude Code's `ANTHROPIC_BASE_URL` over to the Bifrost gateway's Anthropic surface. |
| `bifrost-cache-eviction-and-threshold` | The Bifrost gateway's semantic-cache eviction sweep, and the retune of its two cache gates against measured data. |
| `bifrost-cache-wiring` | Wiring the Bifrost gateway's Bodai routing, virtual-key auth and `cache_mode` setting so each actually takes effect. |
| `bifrost-cli-consolidation` | Collapsing the Bifrost gateway's seven standalone scripts into one `mahavishnu bifrost` Typer application. |
| `bifrost-complexity-accounting` | Pricing the Bifrost gateway's complexity router: what the classifier cost, what the cheap model served, and how often the session binding overruled the tier. |
| `bifrost-gateway-wiring` | Wiring the Bifrost gateway into the Bodai fleet — its routing, its auth, and the services that call it. |
| `bifrost-mcp-skills-aggregation` | Aggregating MCP servers and distributing Claude Code skills through the Bifrost gateway under a single virtual key. |
| `bifrost-minimax-routing` | Routing Claude Code through the Bifrost gateway to MiniMax with genuine Anthropic-shaped responses. |
| `bifrost-oneiric-gateway-adapter` | The Bifrost gateway as a Oneiric LLM router, consolidating the fleet's LLM call sites behind one adapter. |
| `bifrost-readiness-budget` | The Bifrost gateway's readiness budget clearing the observed cold start instead of timing out on a gateway that is about to come up. |
| `bodai-ecosystem-candidates` | The triage of 20 candidate Bodai ecosystem projects, and the five deep-dives that survived it. |
| `bodai-task-system-v1-1` | The Bodai task system's v1.1 shape — its deferred items and the cross-repo merge order the pin rule enforces. |
| `bodai-tui-shell-surface` | The Bodai operator surfaces — the `bodai shell` REPL, the `bodai dashboard` Textual TUI, and `mahavishnu monitor --tui`. |
| `changepoint-two-stage-polish` | The two-stage change-point detector's log polish — the drift warning's format string and the fields it omits. |
| `cli-deprecation-drift` | The CLI's drift behind its own deprecations — `pool spawn` offering a worker type retired months earlier. |
| `clone-refactor-wireup` | Wiring the clone-refactor surface to dispatch, and the environment failure that stopped a pool dispatch from reaching the refactor. |
| `config-consolidation` | Consolidating scattered configuration surfaces into one owned place — the 2026-04 config consolidation and the zsh stack modernisation that followed it. |
| `config-that-nobody-reads` | The dead-knob sweep over `settings/`: a key that describes a knob the code does not have. |
| `constellation-tui` | The Pax Constellation layout — the fleet footer, `/fleet`, `/activity`, and `/tasks` panels on Pax's own surfaces. |
| `content-ingestion` | Content ingestion pipelines — webpage and document ingestion, readability extraction, and SSRF hardening. |
| `content-quality` | The labelled dataset schema and evaluation rubric behind the content quality scoring system. |
| `continuity-contract` | The Penny/Pax, Session-Buddy, and Bodai-Kit continuity contract: identity, capture, failure modes, and read-only Phase 1 projections. |
| `continuity-ownership` | The record-type ownership map for operator continuity, session evidence, tasks, code graph, model routing, and capture/read state across Penny/Pax, Session-Buddy, and Bodai-Kit. |
| `contract-requirement-linkage` | Contract requirement linkage — every plan phase declares and links the requirements it delivers. |
| `control-plane-consolidation` | One registry, one envelope and one workflow lane for the fleet's control plane — forward-only, with no deprecation window. |
| `crow-mcp-client` | The Crow terminal adapter's `mcp_client=None` wiring gap that crashed `mahavishnu mcp start` on default configuration. |
| `decision-adapter-category` | The `decision` adapter category — a distinct engine category for rule-driven adapters, separate from the LLM adapters. |
| `delete-all-legacy-named-code` | Deleting the four legacy-named surfaces a prior rename plan left behind, whose right answer was deletion rather than rename. |
| `demo-surface` | The demo surface — which substrate runs on which port and the start command each one needs, so an operator can bring the fleet up locally. |
| `doc-contradiction-remediation` | Repairing the contradictions the 2026-11-28 documentation audit found, so documented behaviour matches the code. |
| `encrypted-sqlite` | SQLCipher-backed `EncryptedSQLite` storage for sensitive local stores. |
| `event-sourced-otel` | The event-sourced OpenTelemetry architecture — the fleet's producer side wired unevenly and its backend side largely empty. |
| `execution-index` | The advisory execution index that ranks open plans by readiness, and the generator that rebuilds it. |
| `fleet-green-baseline` | The sequential per-repository measurement that establishes a genuinely green test baseline across the six Bodai core repos. |
| `fleet-memory-retrieval` | Making the fleet's memory layer measurable, then improving retrieval quality across its components. |
| `fleet-registry-consolidation` | Retiring Mahavishnu's legacy repository manifest and splitting Bodai's component registry so one registry owns component identity. |
| `fleet-session-status` | The session-start status banners that report each Bodai component's readiness to the operator. |
| `fleet-standardisation` | The cross-fleet standardisation spine that makes the six Bodai core repos work as intended together. |
| `followups-index` | The `docs/followups/` index — every follow-up and its state, re-verified against the current code rather than against the note's own status line. |
| `fresh-session-handoff` | Fresh-session handoff — a gate-formatter drift pre-flight, two unpushed repos, and two Session-Buddy storage bugs. |
| `gpt-6-luna-model-id-update` | Aligning the fleet's GPT-6 Luna model ids and the fallback chain that serves them. |
| `host-integration-consolidation` | One host integration per surface, hosted in mcp-common — merge trigger, skill and agent catalogue, and instruction files. |
| `jot-read` | The jot inbox's read sub-plan — the MCP tool surface and the read path behind `jot_read`. |
| `legacy-mcp-server-decommissioning` | ADR 019: retiring the legacy standalone MCP servers from the Bodai core fleet. |
| `lint-coverage-gap` | The BLE001 triage that replaced 753 blanket `noqa` markers with a per-site refactor or a narrow, justified suppression. |
| `llm-routing` | The native LLM routing service: the provider catalogue, task-routing resolution, and the route policy that replaces the retired gateway. |
| `mahavishnu-absolute-path-scrub` | The Mahavishnu-instance absolute-path scrub: no tracked file in this public repository names an absolute home path. |
| `mahavishnu-niche` | ADR 0001: Mahavishnu's niche — the LLM control plane and repo orchestrator role. |
| `mahavishnu-pool-error-code-attribute` | `MahavishnuPool.start()` referencing a nonexistent `MahavishnuError.code` attribute. |
| `mcp-dispatch-liveness` | Reporting pool dispatch liveness so a long-running dispatch survives the MCP client's idle timeout. |
| `mcp-enrichment-posture` | ADR 0016: the enrichment posture for client-mode MCP servers — where a statistical tool like scapy-mcp belongs. |
| `mcp-profile-groups` | MCP profile groups and shared LLM egress — the replacement for MCP server aggregation. |
| `mcp-stub-activation` | Activating the fleet's MCP stub servers, and the sibling legacy repository-manifest audit recording which stub stood in for which server. |
| `mcp-substrate-implementation` | The MCP substrate's own implementation — the decomposition of the legacy package into separate products. |
| `mcp-substrate-rewire` | Rewiring the MCP substrate's calls from the decommissioned service to the servers that are live. |
| `mcp-tool-disambiguation` | MCP tool disambiguation — unique, self-describing names across the fleet, with one parameter contract per shared name. |
| `mcp-traffic-debugging` | mcpsnoop integration for MCP traffic capture and tool-surface checks. |
| `mcpretentious-removed` | The mcpretentious terminal adapter's removal, after a dead upstream dependency made it a hard startup failure. |
| `mcpserver-settings-convention` | The MCP server settings convention — `OneiricMCPConfig` plus `mcp-common`'s shared client and health-feed contract. |
| `merge-review` | Converging the merge-review flow so the fleet pays only for the reviews a change actually needs. |
| `merge-semantic-duration-instrumentation` | The `merge.semantic.duration_ms` OpenTelemetry histogram that times the semantic merge path. |
| `metrics-schema` | The metrics schema fixes batch — the shapes and semantics the fleet's metric names and labels are supposed to carry. |
| `model-evaluation` | The model evaluation adapter — `EvalPool` as a pool with its own model backend, for Phase 1. |
| `oneiric-adapter-naming` | The naming convention Oneiric adapters follow to register as a component and resolve as one. |
| `oneiric-runtime-registry` | Oneiric runtime registry, store writers, and truthful substrate feeds. |
| `opensearch-diverged-flags` | Two independent `OPENSEARCH_AVAILABLE` flags, each declared by its own `try/except ImportError`, that could disagree. |
| `otel-producer-reporting` | Producer span reporting — making the heartbeat roster mean something by having every rostered service report within the watcher's window. |
| `pax-adoption` | Adopting Pax as the main development harness, and the review economics that pay for it. |
| `permissions` | The permissions fixes batch — the macOS accessibility and automation prompts that were hardcoded rather than requested. |
| `pool-routing-affinity` | The shipped pool-routing affinity policy: which pools a task may be pinned to, and which worker types each pool accepts. |
| `private-product-doc-relocation` | Relocating a product's design record out of the public repository into the private store that owns it. |
| `private-repo-leak-scrub` | Scrubbing proprietary product and company names out of the artifacts a public repository publishes. |
| `pydantic-ai-adoption` | The fleet's adoption of Pydantic AI as the agent harness, and the surfaces each component exposes to it. |
| `pytest-observability` | Emitting OpenTelemetry spans from pytest runs into the Bodai substrate, so test time is observable like production time. |
| `quality-gate-complexity` | Complexity inside the quality gate — the pyscn cyclomatic ceiling of 15 and the refactors that brought hotspots under it. |
| `redis-stream-consumer-groups` | Redis Streams consumer-group hygiene: reclaiming orphaned pending entries, pruning stale groups, and reporting honest health. |
| `registry-paths` | The registry's path disclosure — root-relative paths and no account name in `BODAI_REPO_REGISTRY.md`. |
| `ruff-cleanup-post-regrowth` | The Ruff cleanup wave that followed the regrowth of lint errors after the first wave-plan. |
| `scapy-mcp-enrichment-wiring` | The enrichment wiring across the repositories scapy-mcp spans, and the gate that audits it. |
| `scapy-mcp-integration-review` | The six-agent multi-agent review of ADR 0016 that gated its ratification. |
| `session-transcript-intelligence` | Session-Buddy transcript-derived intelligence: blame, fix/how, handoff packets, and staleness. |
| `shared-frontmatter-validator` | The shared document frontmatter validator — its move out of mcp-common into crackerjack and the consumer repos' follow-up. |
| `shared-oneiric-substrate` | The shared Oneiric substrate — cache, warm tier, cold consolidation, embeddings, and the settings substrate the fleet adopts. |
| `slash-command-consolidation` | Consolidating the Bodai core six's slash commands onto one shared definition, resolving the three-way split. |
| `storage-abstraction-review` | The nine-agent multi-agent review of ADR 015 that fed its v2 revision. |
| `streaming-tar-evolution` | ADR 016: Phase 4 — the Python 3.15 ecosystem migration and streaming tar evolution. |
| `substrate-calltime-rewire` | Binding the substrate's call sites to the live store instead of a dead module lookup, so they stop discarding data. |
| `substrate-otel` | The Bodai OpenTelemetry substrate — the v3 to v7 span architecture, the read path, and the OTLP MetricsService. |
| `task-leases` | Kata-inspired task claim leases: next-unowned selection, comments, and commit-linked completion. |
| `task-workflow-backlink` | The task to workflow back-link — a typed channel so a handed-off task returns its `workflow_id` and provenance, durably. |
| `tier2-hyperbolic-embeddings` | Tier 2: hyperbolic embeddings for Session-Buddy code graphs, and the scale at which they would start to pay. |
| `tier2-multi-metric-drift` | Tier 2: multi-metric drift detection, beyond the change-point detector's single monitored metric. |
| `tier2-optimal-transport` | Tier 2: optimal transport for comparing Akosha pattern distributions across components. |
| `tier2-phase-d-cross-repo` | Tier 2: wiring the change-point detector across repos into Akosha's `pytrendy`-backed slot. |
| `ty-only-migration` | The fleet's migration from mypy-syntax suppressions to `ty`. |
| `type-checking` | Type-checking toolchain findings across the fleet — the zuban panic report and what the fleet uses in its place. |
| `websocket-broadcaster-default` | The websocket integration's settings default and its `WebSocketBroadcaster` positional argument. |
| `worker-dispatch-trustworthiness` | The terminal CLI harness demos and the one-shot dispatch protocol that proves a failed CLI is reported as a failure. |
| `worker-status-isoformat-crash` | `worker_status` crashing on a malformed `last_seen_at` when `isoformat()` was called outside its guard. |
| `worktree-cohort-consolidation` | Consolidating the co-located worktree cohort and fixing the pre-push gate's false positives. |
| `worktree-prune` | The prune sweep that recognises squash-merged branches and every worktree git knows about, so it removes only dead worktrees. |
| `yaml-backed-model-routing` | `settings/models.yaml` as the live source of task-to-model routing — an operator's edit changes the next dispatch. |

## Contribution Workflow

Anyone can add a topic to this list via a normal documentation PR — **no schema
amendment is needed**. To add a topic, edit this file's seed list table in a PR
that includes:

- **Slug** — kebab-case, matching `^[a-z][a-z0-9-]{2,40}$`.
- **One-line definition** — a concise description of what the topic covers.
- **Area association** — the ecosystem area, component, or ADR the topic maps to.

The validator rejects malformed slugs (see the validation rules below), so a PR
that introduces a slug not matching the pattern will fail validation before it
can be merged.

## Validation Rules

- Slug is **kebab-case**.
- Slug **length is 3-40 characters**.
- Slug **starts with a letter** (matches `^[a-z][a-z0-9-]{2,40}$`).
- Slugs **must be unique** within this file.
- Slug **must not be a reserved word**. The reserved words are:
  `draft`, `active`, `partial`, `shipped`, `complete`, `canonical`,
  `implementation`, `umbrella`, `historical`, `superseded`.

## Cross-Reference

See [document-frontmatter-v1.md](document-frontmatter-v1.md) for the frontmatter
contract that consumes this vocabulary.
