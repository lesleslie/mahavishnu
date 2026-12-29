# Repository Guidelines

## Ecosystem Context

Mahavishnu is the control plane for the **Bodai Ecosystem**:

| Component | Role | Port |
|-----------|------|------|
| **Mahavishnu** | Orchestrator | 8680 |
| [Akosha](https://github.com/lesleslie/akosha) | Seer (Intelligence) | 8682 |
| [Session-Buddy](https://github.com/lesleslie/session-buddy) | Builder (Memory) MCP | 8678 |
| [Session-Buddy WebSocket](https://github.com/lesleslie/session-buddy) | Real-time metrics | 8677 |
| [Crackerjack](https://github.com/lesleslie/crackerjack) | Inspector (Quality) | 8676 |
| **Bodai Crow** | Browser/automation MCP bridge | 8693 |
| **Prefect API** | Workflow orchestration backend (`uvicorn prefect.server.api.server`) | 4200 |
| **Mahavishnu WebSocket** | Real-time workflow events | 8690 |
| **Mahavishnu Pool WebSocket** | Pool status events | 8691 |
| **Akosha Pattern WS** | Pattern detection | 8692 |
| **Crackerjack Test WS** | Test execution | 8686 |
| **web_reader** | Webpage ingestion MCP | 8699 |
| [Oneiric](https://github.com/lesleslie/oneiric) | Foundation | 8681 |

Routes tasks to Akosha, tracks context in Session-Buddy, validates with Crackerjack.

> **Portmap note**: Prefect (8675) and Bodai Crow (8693) used to both default
> to 8675, which made Crow's bundled HTTP server collide with Prefect's
> local uvicorn. Crow moved to 8693 (this repo, 999f69ec). The Crow port
> is configured via `terminal.crow_http_port` in
> `settings/mahavishnu.yaml` / `settings/local.yaml`.

## Project Overview

Mahavishnu is repo-centric orchestration infrastructure optimized for the Bodai ecosystem. Not a general-purpose end-user product. Provides:

- **Adapters**: Prefect, LlamaIndex, Agno (all production-ready)
- **Multi-pool orchestration**: Horizontal scaling across local, delegated, cloud workers
- **WebSocket infrastructure**: Real-time workflow monitoring
- **Content ingestion**: Webpages, blogs, books, OpenTelemetry traces
- **MCP tools**: 177 tools registered on a `full`-profile server (27 inline core + 149 profile-gated + `discover_tools`, across 40 profile-gated groups). The five Bodai servers total 513 tools in the checked-in surface snapshot (`tests/fixtures/mcp_surface/tools_list.json`).

**Product posture**: Internal-first. MCP-first. Control-plane scope.

## Decisions

Repo-local decisions and policy live in [`docs/decisions/`](docs/decisions/README.md).
Add a new file there when a non-trivial choice needs to be recorded for future
contributors. Architectural choices that affect system structure belong in
[`docs/adr/`](docs/adr/) instead.

Rule of thumb: use `docs/decisions/` when the decision is about *how to operate
within the current build*; use `docs/adr/` when it is about *what to build* or
affects the structure or long-term direction of the system.

**When to add a file in `docs/decisions/`:**

- A change introduces a recurring rule (e.g. "no speculative
  `required_scripts:` entries") that future contributors will need
  to know.
- A reviewer repeatedly has to explain the same tradeoff — write it
  down so the next reviewer doesn't have to.
- A script or frontmatter reference points at something that
  intentionally does not exist, and the reason for the absence
  should not be lost.

**File shape:** one file per topic. A short header (`## Context`,
`## Decision rule`, `## Status`) is enough; full ADR-style structure
is not required. See `docs/decisions/removed-scripts.md` for an example.

**Index:** `docs/decisions/README.md` lists the current files. See
`docs/adr/` for Architecture Decision Records (listed in **Critical Architecture
Decisions** below).

## Before Implementing an Existing Plan

Read the [Plan Index](docs/plans/PLAN_INDEX.md), [Execution Index](docs/plans/EXECUTION_INDEX.md), and owning plan. The ranking is advisory, not authorization or proof of readiness.

Run a quick, read-only review with at least two independent subagents before writing implementation code. Have one check lifecycle status, supersession, blockers, and overlapping worktrees; have another verify the planned interfaces and acceptance checks against the current code, tests, and landed commits. Use `plan-review` when available. Ask for evidence and the smallest remaining slice, not a second implementation plan.

Reconcile the findings before proceeding: skip completed or superseded work, correct material drift, and resolve or surface blockers. If the configured permissions prevent delegation, report that the independent review is pending; do not widen permissions to obtain it. This is a plan-readiness check, not a substitute for the merge review or quality gate.

## Harness and Branch Workflow

- [Pax is the primary development harness](docs/decisions/2026-12-11-pax-main-harness-adoption.md). Start `pydantic-ai-pax` in the external branch worktree, not with Pax's repo-local worktree option. On macOS, a bare `pax` can resolve to the system archiver.
- At session start Pax injects read-only lane facts — repo, branch, main checkout or linked worktree, tracked changes (`tracked_changes` counts tracked modifications only). Use them when choosing an execution lane: a non-trivial change, or a dirty `main`, belongs in an external worktree (under `MAHAVISHNU_WORKTREE_BASE_PATH`) or a Mahavishnu dispatch with `worktree={"isolation": "worktree"}` and a `Repository: <path>.git` line; keep only a trivial, conversation-local edit on `main`. Do not use Pax's repo-local worktree option (see above).
- Use Bodai for operator memory and the owning MCP service for live state. Check what the current session actually exposes. Claude Code hooks, slash commands, plugin tools, and permission settings do not automatically carry over. Hook translation is not a live enforcement policy, and a Git worktree is not a sandbox.
- Before landing, check branch and worktree identity, formatter changes, and both generated indexes. Follow the [merge procedure](docs/decisions/2026-12-13-merge-execution-procedure.md) from the branch's own worktree, with ensemble review and Crackerjack. Do not push or publish without operator approval.

### Worktree Location Preference (per-repo)

Inherit the user-level convention from the user-level instruction files
(`~/.agents/AGENTS.md` / `~/.claude/CLAUDE.md`). The canonical path for this repo is:

```
~/.local/state/mahavishnu/worktrees/<basename-of-cwd>/
```

The superpowers `using-git-worktrees` skill reads this block before its hard-coded project-local default, so the XDG path wins.

### Plans / Specs Path Preference (per-repo)

Inherit the user-level convention from the user-level instruction files. This repo's
canonical homes:

- **Plans** → `docs/plans/YYYY-MM-DD-<feature-name>.md`
- **Specs** → `docs/specs/YYYY-MM-DD-<topic>-design.md`
- Archived plans/specs → `docs/plans/.archive/` and `docs/specs/.archive/`

`docs/superpowers/` only holds `eval/` here (legacy, unrelated). New
plans and specs do not land under `docs/superpowers/`. See
`docs/decisions/2026-10-03-plans-specs-canonical-paths.md`.

### Merge Workflow

The `mahavishnu_merge_to_main` MCP tool, the shared
`python -m mahavishnu.core.merge_hook` trigger (invoked by Pax's
`session_end` hook), and the `mahavishnu.core.merge_to_main` orchestration
module all live in this repo. The pre-push consolidation gate (stage 4.5)
also lives here — see
`docs/decisions/2026-10-13-prepushconsolidationgate.md`. Other 5
core repos (akosha, session-buddy, crackerjack, oneiric, mcp-common)
inherit the convention without per-repo edits — their workers run
inside mahavishnu's orchestration.

The MCP tool has **no push parameter at all**: the `user_id` the
`@require_mcp_auth` gate reads is caller-supplied, so the permission
documents the capability rather than authorising it — and a parameter any
caller could flip would not be a mitigation. Pushing lives only on the
operator-authorised path — the CLI
(`python -m mahavishnu.core.merge_to_main`), which the operator runs
from a terminal.

The SessionEnd hook **merges but does not push** (2026-11-30): it
invokes the pipeline with `--no-push`, so an unattended session end
lands on the local `main` and stops there. The push is a separate,
operator-issued command. See
`docs/decisions/2026-10-03-mainautopush.md` rule 1a.

See `docs/decisions/2026-10-03-mainautopush.md` — the canonical source of
truth for this workflow and for the quality-gate command `crackerjack run -v -f`
(the same string the code uses: `mahavishnu/core/merge_to_main.py`
`CRACKERJACK_INVOCATION = "crackerjack run -v -f "`) — together with
`docs/decisions/2026-10-03-trunk-based-agent-review.md` (the staged workflow it
amends) and `docs/decisions/2026-10-13-prepushconsolidationgate.md`.

## Quick Start

**Setup**:

```bash
uv venv && source .venv/bin/activate && uv pip install -e ".[dev]"
```

**Testing & Quality**:

```bash
pytest                                    # Run tests
pytest --cov=mahavishnu --cov-report=html
crackerjack run                          # All quality checks
```

**MCP Server**:

```bash
mahavishnu mcp start|status|health|stop
```

**CLI**: See [CLI Reference](docs/CLI_REFERENCE.md) for all commands (repo, content, pool, routing, monitoring, etc.)

## Build, Test, and Development Commands

- `uv sync --group dev` installs runtime and development dependencies for local work.
- `uv run pytest` runs the full test suite; use `uv run pytest tests/unit/test_config.py` or `-k <pattern>` for targeted iteration.
- `uv run pytest --cov=mahavishnu --cov-report=html` generates a local coverage report in `htmlcov/`.
- `uv run ruff check mahavishnu tests` and `uv run ruff format mahavishnu tests` cover linting and formatting.
- `uv run ty check mahavishnu` or `uv run pyright mahavishnu` performs static type checks depending on the issue at hand. `ty` is the fleet's type checker; mypy was removed fleet-wide.
- `uv run mahavishnu mcp start`, `uv run mahavishnu mcp status`, and `uv run mahavishnu mcp health` are the primary local MCP server smoke-test commands.

## CLI Installation

- `uv tool install --editable .` puts `mahavishnu` on `PATH` (symlinked into `~/.local/bin/`) so you can run it from any directory without `uv run`. This is what makes the auto-installed git hooks (see below) and shell commands like `mahavishnu start` work portably across machines.
- The optional TUI (`textual`) lives in the `tui` dependency group and is **not** required for the CLI to start — `mahavishnu/cli/monitoring_cli.py` already lazily imports the TUI under the `TUI_AVAILABLE` flag. Install only if you want the command-palette / monitor app: `uv tool install --editable --with "textual>=8.2.8" .`.
- Re-run `uv tool install --editable --reinstall .` after pulling new changes if the installed console script's import paths go stale.

## Reference Documentation

For detailed information, see:

- **[CLI Reference](docs/CLI_REFERENCE.md)** — All CLI commands organized by subsystem
- **[Routing Guide](docs/ROUTING_GUIDE.md)** — Adaptive routing, metrics, alerting, Grafana setup
- **[Repository Roles](docs/REPOSITORY_ROLES.md)** — Role taxonomy and metadata
- **[Pool Reference](docs/pools/POOL_REFERENCE.md)** — Pool types, configuration, usage patterns
- **[Data Ingestion](docs/ingestion/DATA_INGESTION.md)** — Content and OpenTelemetry trace ingestion
- **[Configuration](docs/CONFIGURATION.md)** — Config files, environment variables, LLM routing
- **[File Reference](docs/FILE_REFERENCE.md)** — Core app, MCP, pools, workers, CLI, ingesters

## Memory Routing

Claude Code memory is split by layer — **do not write `project` or `reference` types to CC memory files**:

| Type | Where | Why |
|------|-------|-----|
| `user` | CC memory file (`~/.claude/projects/.../memory/`) | Needed at session start before MCP is up |
| `feedback` | CC memory file | Same — shapes Claude's behavior immediately |
| `project` | Session-Buddy `store_reflection` MCP tool | Searchable by all Bodai components |
| `reference` | Session-Buddy `store_reflection` MCP tool | Same |

When saving `project`/`reference` memory, call `store_reflection(content, tags=["project"|"reference", <topic-tags>])` via the Session-Buddy MCP. When recalling, use `quick_search` or `search_by_concept`.

## Task System (Bodai)

Mahavishnu owns the **dispatch edge** in the Bodai task system: `mcp__mahavishnu__mahavishnu_tasks_handoff_to_workflow`. This is the only path from a session-buddy task to a running workflow.

### Spec & skill

- Spec (archived): `docs/specs/.archive/2026-09-29-task-system-design.md`
- Skill: `session_buddy/mcp/skills_catalog/bodai-session-buddy-task-system.md` (session-buddy side)

### Cross-repo PR dependency

The two-call flow (lookup → dispatch → back-link) calls session-buddy's `tasks_get` and `tasks_link_workflow`; `tasks_link_workflow` is the only channel that writes `Task.workflow_id`.

The pin is `session-buddy>=0.38.1` in this repo's `pyproject.toml` (per `feedback-mcp-common-version-bump-is-user`, the pin is bumped by the operator). The floor is 0.38.1, not 0.38.0: 0.38.0's `SessionBuddySettings` raised `pydantic.ValidationError` at import time and killed the mahavishnu MCP server before it bound port 8680.

### Feature-flag fallback

`mahavishnu/mcp/tools/tasks_handoff_gate.py:tasks_handoff_to_workflow_available()` lets the registration code in `server_core.py:_register_tools()` activate the tool only when session-buddy's shared envelope matches mahavishnu's inline copy. The check compares field names, requiredness, and **defaults** — a mismatch returns False, the tool is skipped, and the server logs a `logger.warning(...)` instead of raising: server startup stays clean.

The gate is a shape check, not a version check, so it can fail on a session-buddy that is new enough by version number. The envelope's `status` default had to be reconciled in session-buddy before its 0.38.0 release for the same reason.

## Key Architecture

**Oneiric layered config**: Defaults → `settings/mahavishnu.yaml` → `settings/local.yaml` → env vars (`MAHAVISHNU_*`).

**Adapter Pattern**: All engines implement `OrchestratorAdapter` from `mahavishnu/core/adapters/base.py`.

**Error Handling**: Custom exception hierarchy in `mahavishnu/core/errors.py` with structured context.

**Configuration**: `MahavishnuSettings` extends `MCPServerSettings` from mcp-common.

## Pool Management

Mahavishnu supports a **multi-pool orchestration architecture** that enables horizontal scaling across local, delegated, and cloud worker resources.

### Pool Types

**MahavishnuPool** (Direct Management):

- Wraps existing WorkerManager for local worker execution. Pool type is a
  leaf substrate wrapper — see `docs/pools/POOL_ARCHITECTURE.md` "Why pool types
  wrap substrates, not delegate to PoolManager.route_task" for the design
  rationale. Do not rewrite to call `pool_manager.route_task` from inside
  the pool.
- Low-latency task execution
- Dynamic scaling (min_workers to max_workers)
- Use for: local development, debugging, CI/CD

**SessionBuddyPool** (Delegated):

- Delegates worker management to Session-Buddy instances
- Each Session-Buddy instance manages exactly 3 workers
- Remote execution via MCP protocol
- Use for: distributed workloads, multi-server deployments

**RunPodPool** (GPU Cloud):

- Serverless GPU execution via RunPod Flash API
- Auto-scales worker pods on demand
- Use for: GPU/ML workloads in cloud

### Pool and Terminal Architecture

Mahavishnu has three independent pool/executor abstractions with distinct ownership:

| Module | Location | Purpose | Scope |
|--------|----------|---------|-------|
| **Multi-pool orchestration** | `mahavishnu/pools/` | Production task distribution across MahavishnuPool, SessionBuddyPool, RunPodPool | Cross-server, auto-scaling |
| **Terminal backend registry** | `mahavishnu/terminal/backends/` | Terminal backends (`crow`, `mock`, `tmux`) resolved via `get_backend_class()` | Local development only |
| **Process pool executor** | `mahavishnu/core/process_pool_executor.py` | Generic ProcessPoolExecutor for blocking CPU-bound operations | Single-process offload |

These modules share no imports or state. `pools/` is the production orchestration layer. `terminal/backends/` resolves the active terminal backend (`backend_preference` in settings; default is `tmux`). `process_pool_executor.py` is a low-level utility for event loop unblocking.

### Pool CLI Commands

```bash
# Spawn a pool
mahavishnu pool spawn --type mahavishnu --name local --min 2 --max 5

# List all pools
mahavishnu pool list

# Execute on specific pool
mahavishnu pool execute pool_abc --prompt "Write code"

# Auto-route to best pool
mahavishnu pool route --prompt "Write code" --selector least_loaded

# Scale pool
mahavishnu pool scale pool_abc --target 10

# Monitor pools
mahavishnu pool health

# Close pools
mahavishnu pool close pool_abc
mahavishnu pool close-all
```

### Pool Configuration

Enable pools in `settings/mahavishnu.yaml` under the `pools:` group:

```yaml
pools:
  enabled: true
  default_type: "mahavishnu"
  routing_strategy: "least_loaded"  # round_robin, least_loaded, random, affinity

  # Memory aggregation
  memory_aggregation_enabled: true
  memory_sync_interval: 60
  session_buddy_url: "http://localhost:8678/mcp"
  akosha_url: "http://localhost:8682/mcp"
```

### Usage Examples

**Spawn and Execute**:

```python
from mahavishnu.pools import PoolManager, PoolConfig, PoolSelector

# Create pool manager
pool_mgr = PoolManager(terminal_manager=tm, message_bus=MessageBus())

# Spawn local pool
config = PoolConfig(name="local", pool_type="mahavishnu", min_workers=2, max_workers=5)
pool_id = await pool_mgr.spawn_pool("mahavishnu", config)

# Execute task
result = await pool_mgr.execute_on_pool(pool_id, {"prompt": "Write code"})

# Auto-route
result = await pool_mgr.route_task(
    {"prompt": "Write tests"},
    pool_selector=PoolSelector.LEAST_LOADED,
)
```

**Memory Aggregation**:

```python
from mahavishnu.pools import MemoryAggregator

aggregator = MemoryAggregator()
await aggregator.start_periodic_sync(pool_manager)

# Search across pools
results = await aggregator.cross_pool_search("API implementation", pool_mgr)
```

### Key Features

- **Auto-routing**: 6 strategies (round_robin, least_loaded, random, affinity, peer_affinity, size_aware)
- **Inter-pool communication**: Async message bus for coordination
- **Memory aggregation**: Automatic sync from pools → Session-Buddy → Akosha
- **Dynamic scaling**: Scale pools up/down based on load
- **Health monitoring**: Track pool and worker status
- **WebSocket broadcasting**: Real-time pool events to connected clients
- **Pool types**:
  - `mahavishnu`: Direct worker management (low latency)
  - `session_buddy`: Delegated to Session-Buddy instances (3 workers each)
  - `runpod`: GPU cloud execution via RunPod Flash API

### Documentation

- [Pool Architecture](docs/pools/POOL_ARCHITECTURE.md) - Complete architecture guide
- [Migration Guide](docs/pools/POOL_MIGRATION.md) - From WorkerManager to pools
- [MCP Tools Spec](docs/mcp/MCP_TOOLS_SPECIFICATION.md) - Pool MCP tool reference
- Implementation Progress - Implementation status

## Configuration Files

**settings/ecosystem.yaml**: Repository manifest with tags and metadata

```yaml
repos:
  - path: "/path/to/repo"
    tags: ["backend", "python"]
    description: "Backend services"
```

**settings/mahavishnu.yaml**: Main configuration (Oneiric-compatible)

```yaml
server_name: "Mahavishnu Orchestrator"
adapters:
  prefect_enabled: true     # Fully implemented
  llamaindex_enabled: true  # Fully implemented
  agno_enabled: true        # Fully implemented
qc:
  enabled: true
  min_score: 80

# Pool management
pools:
  enabled: true
  default_type: "mahavishnu"  # mahavishnu, session-buddy, runpod, pi

# Content ingestion
#
# There is no `ingestion:` settings group. The content ingester is
# configured through its constructor
# (`create_content_ingester`), and the quality scorer it now runs has
# no threshold setting either: the score is recorded, and nothing is
# rejected on it.
```

**settings/local.yaml**: Local overrides (gitignored)

**settings/embeddings.yaml**: Embedding model configuration loaded by `EmbeddingConfig` (settings nested under `embeddings:`)

**settings/agno_teams/\*.yaml**: Team configs loaded by `mahavishnu team create --config <path-or-name>` (resolved via `agno.teams_config_path`)

**oneiric.yaml**: Legacy Oneiric config (still supported for backward compatibility)

> The example above is abbreviated. `MahavishnuSettings` has no top-level
> `websocket:` block — the WebSocket servers take their host and port as
> constructor arguments (`mahavishnu/websocket/server.py`, default
> `127.0.0.1:8690`), not from a settings group.

## Critical Architecture Decisions

### LLM Provider Configuration (MiniMax M4 Primary)

Mahavishnu uses MiniMax M4 as the primary cloud LLM provider. M4 shipped on 2026-12-03 (2.74T total / 66B active MoE, 1M context, 128K max output, multimodal input, tool calling, always-on reasoning with a live `reasoning_effort` dial) and is the fleet's "opus equivalent": the correctness-sensitive categories route to it, DeepSeek-Flash fills the mid tier, and M3.1-Flash stays the fast tier. The repo references neither M2.7 nor M2.5: MiniMax closed them to new users on 2026-10-19 and retired them on 2026-11-18. The local `llama_server` provider is **disabled** in this deployment — `settings/models.yaml` sets `enabled: false` (2026-11-22) and no llama.cpp server listens on :8081 — so the live chain is MiniMax-only.

The 128K max-output figure is what MiniMax's own `mmx-cli` catalog declares (`maxTokens: 131072`); the API reference page publishes no output ceiling, and the API accepts an oversized `max_tokens` without erroring, so it cannot be probed from the request side.

- **Primary provider**: `minimax` (OpenAI-compatible API at `https://api.minimax.io/v1`)
- **Local provider (disabled)**: `llama_server` (llama.cpp) at `http://localhost:8081`, model `qwen3-8b-q4_k_m` — `enabled: false` since 2026-11-22; this deployment is cloud-only
- **Default models**:
  - `MiniMax-M4` — primary for the correctness-sensitive categories (CODE_GENERATION, CODE_REVIEW, DEBUGGING, REFACTORING, TESTING, REASONING, ANALYSIS, DOCUMENTATION, VISION, ML_INFERENCE); promoted from M3 on 2026-12-06. Verified live against the MiniMax API that day: it answers on both the OpenAI-compatible surface (`/v1/chat/completions`) and the Anthropic-native surface (`/anthropic/v1/messages`), emits real Anthropic `thinking` blocks where M3 emits text only, and accepts tool calls
  - `DeepSeek-Flash` — replaces the deprecated MiniMax-M3/M3-Pro line in the mid tier and is served through MiniMax's OpenAI-compatible API; use it instead of the retired names.
  - `MiniMax-M3.1-Flash` — latency-sensitive bucket (SWARM, QUICK, AGENT_LOOP, CREATIVE, GENERAL): 1M context + multimodal preview model, verified on the MiniMax API; also the final fallback when the deep tier is unavailable, and Claude Code's Sonnet and Haiku slots since 2026-12-13 (replaced `MiniMax-M2.7` / `MiniMax-M2.7-highspeed` on 2026-10-29 — MiniMax closed the M2.x line to new users on 2026-10-19 and retired it on 2026-11-18)
- **Claude Code harness slots** (user-level `~/.claude/settings.json`, outside this repo): Sonnet and Haiku are `MiniMax-M3.1-Flash`, Opus is `MiniMax-M4`. `CLAUDE_CODE_AUTO_MODE_MODEL` is `MiniMax-M3.1-Flash` — that variable names the **auto-mode safety classifier's** model (Anthropic documents it as such from v2.1.302), so a slow or unavailable flagship there denies every tool call in auto mode. It is a separate lever from the tier routing above
- **Optional compatibility provider**: `zai` (OpenAI-compatible API at `https://api.z.ai/api/coding/paas/v4`) when explicitly configured
- **Auth env var**: `MINIMAX_API_KEY` (in the parent shell) is required by both the cloud worker and the `minimax-coding-plan` MCP server in `.mcp.json` — export it in your shell rc, never inline the literal. Region selector `MINIMAX_API_HOST` is already pinned to `https://api.minimax.io` in `.mcp.json`.
- **Task-based routing**: `TaskRouter` in `mahavishnu/core/model_routing.py` maps task categories to optimal models. `settings/models.yaml` is the **authoritative** source for that mapping — edit `task_routing` under a provider and the routing resolves to the model you named, with no code change and no redeploy (the loader re-parses when the file changes). A cloud worker snapshots the routing into its provider chain when it starts, so a worker that is already running keeps the pre-edit routing until it restarts. The in-code `DEFAULT_*_ROUTING` tables are the built-in fallback: they serve a deployment that does not ship the file (a wheel install) and fill in any category the file omits. `MAHAVISHNU_MODELS_PATH` points the loader at a non-default file. Phase 3b (Plan v3) atomically migrated the routing primitives from `mahavishnu/workers/task_router.py` to `mahavishnu/core/model_routing.py`. Plan: `docs/plans/2026-11-05-yaml-backed-model-routing.md`.

**Task-to-Model Mapping (MiniMax cloud)**:

| Categories | Cloud Model |
|------------|-------------|
| CODE_GENERATION, CODE_REVIEW, DEBUGGING, REFACTORING, TESTING, REASONING, ANALYSIS, DOCUMENTATION, VISION, EMBEDDING, ML_INFERENCE | `MiniMax-M4` |
| SWARM, QUICK, AGENT_LOOP, CREATIVE, GENERAL | `MiniMax-M3.1-Flash` |

For local fallback (`llama_server`), see `settings/models.yaml` — the
`llama_server.task_routing` block is live like the others.

**Thinking depth** (`minimax.reasoning_effort` in `settings/models.yaml`): the
per-model thinking-depth policy, keyed by the **resolved** model id — the model
the provider picks after `task_routing`. The cloud worker reads it through
`resolve_minimax_reasoning_effort()` in `mahavishnu/core/model_routing.py` and
hands it to oneiric's `ProviderConfig`, which looks the level up per call.

Three rules matter when editing this:

- **`adaptive` sends no effort field at all** — the model picks its own depth.
  It is the honest setting for `DeepSeek-Flash` where no effort dial is
  available.
- **`MiniMax-M3.1-Flash` honors the field and otherwise defaults to `max`** —
  the deepest, slowest tier. The shipped config pins it to `low`; a miss in
  the map is a *configuration miss*, logged by the provider, and it silently
  costs you the `max` default. **Renaming a model in `task_routing` means
  renaming it in `reasoning_effort` too.**
- **There is no "off" member.** The vocabulary is `adaptive`, `low`,
  `medium`, `high`, `xhigh`, `max`. Thinking is never disabled:
  `MiniMax-M3.1-Flash` answers 400 for a disable request. oneiric's
  `ProviderConfig` rejects a level outside that set, loudly, at chain-build
  time.

**Agno adapter provider chain** (added 2026-10-29): the Agno adapter uses the
same MiniMax-first ordering as the cloud worker. `agno.llm.provider` defaults
to `minimax`, but the shipped `settings/mahavishnu.yaml:64` sets
`agno.llm.fallback_providers: []` — the fallback chain is empty on purpose for
this cloud-only deployment, so the local llama-server is not in the chain
(`mahavishnu/core/config.py:244-245` still defaults the field to
`[LLAMA_SERVER]` for a deployment that does not ship that YAML).
`LLMProviderFactory.create_model()` walks the chain and picks the first
available provider.

Keep provider endpoint resolution separate from the retired Bifrost gateway:

- **`agno.llm.base_url` must not be defaulted to the llama-server URL.** It is
  `None` by default so each provider resolves its own endpoint; a
  provider-agnostic default silently redirected MiniMax traffic to
  `localhost:8081` (the bug this change fixed).
- Do not configure new calls against Bifrost or reuse its virtual keys. See the
  [native routing implementation plan](docs/plans/2026-11-28-native-llm-routing-service-implementation.md)
  for the replacement and its cutover checks.

Model ids are provider-scoped: `AgnoLLMConfig.model_id` defaults per provider
(`DeepSeek-Flash`, `claude-sonnet-5-5`, `gpt-5.4`, `qwen3-8b-q4_k_m`), and a
fallback provider uses its own default rather than inheriting the primary's.
Plan: `docs/plans/2026-10-29-agno-llm-provider-chain.md`.

**Key files**:

- `mahavishnu/workers/cloud_worker.py` — OpenAI-compatible worker for MiniMax
- `mahavishnu/core/model_routing.py` — `TaskCategory` enum, model routing (Phase 3b atomic migration from `mahavishnu/workers/`), the operator-config loader, and the `resolve_*_routing()` accessors
- `settings/models.yaml` — provider and model configuration; its `task_routing` blocks are the live routing
- `tests/unit/test_task_router.py::TestRoutingCoverage` — guard test requiring the operator config to cover every `TaskCategory`
- `tests/unit/test_model_routing_config.py` — precedence and degradation tests for the loader

If MiniMax becomes unavailable, change the routing in `settings/models.yaml`
(or point `MAHAVISHNU_MODELS_PATH` at another file). The provider chain
itself — which provider is tried, and in what order — is configured on the
`MahavishnuSettings` path (`settings/mahavishnu.yaml`), **not** in
`settings/models.yaml`: `default_provider` there was never read by any code.

See `docs/plans/.archive/2026-05-10-minimax27-provider-migration.md` for the M2.7 → M3 migration history and `docs/adr/` for the full Architecture Decision Records.

See `docs/adr/` for full Architecture Decision Records:

- **ADR 001**: Use Oneiric for configuration and logging
- **ADR 002**: MCP-first design with FastMCP + mcp-common
- **ADR 003**: Error handling with retry, circuit breakers, dead letter queues
- **ADR 004**: Adapter architecture for multi-engine support
- **ADR 020**: Bodai ecosystem memory ownership and interoperability — replaces ADR 005 (Unified memory architecture), which is `role: superseded`; the façade it proposed was never implemented

## Project Structure & Module Organization

- `mahavishnu/` contains the application package: core orchestration logic in `core/`, MCP server code in `mcp/`, WebSocket support in `websocket/`, content ingestion in `ingestion/`, and the CLI entrypoint in `_main_cli.py` (`mahavishnu/cli/` holds the Typer sub-command modules).
- MCP tools live under `mahavishnu/mcp/tools/`; keep tool modules narrowly scoped by domain and register new tools through the FastMCP server wiring in `mahavishnu/mcp/server_core.py`.
- Configuration lives in `settings/`, with committed defaults in `settings/mahavishnu.yaml` and developer overrides in `settings/local.yaml` when needed.
- Tests live in `tests/` and include unit, integration, and property coverage; mirror package paths when adding new tests and keep generated artifacts such as `htmlcov/`, `.coverage`, and local SQLite files out of review.

## Key File Locations

### Core Application

- **Core application**: `mahavishnu/core/app.py` - MahavishnuApp class
- **Configuration**: `mahavishnu/core/config.py` - MahavishnuSettings (Oneiric-based)
- **Base adapter**: `mahavishnu/core/adapters/base.py` - OrchestratorAdapter interface
- **Error types**: `mahavishnu/core/errors.py` - Custom exception hierarchy
- **Repo models**: `mahavishnu/core/repo_models.py` - Repository metadata structures

### MCP & WebSocket

- **MCP server**: `mahavishnu/mcp/server_core.py` - FastMCP server (entry point; tool registration lives in `mahavishnu/mcp/tools/`)
- **WebSocket server**: `mahavishnu/websocket/server.py` - Real-time updates
- **MCP tools**: `mahavishnu/mcp/tools/` - Tool implementations
  - `mahavishnu/mcp/tools/pool_tools.py` - Pool management (10 tools)
  - `mahavishnu/mcp/tools/worker_tools.py` - Worker orchestration (8 tools)
  - `mahavishnu/mcp/tools/repository_messaging_tools.py` - Inter-repo messaging (7 tools)
  - `mahavishnu/mcp/tools/otel_tools.py` - OpenTelemetry trace ingestion (4 tools)
  - `mahavishnu/mcp/tools/bodai_activity_tools.py` - Event-bus activity (1 tool)
  - `mahavishnu/mcp/tools/merge_tools.py` - Trunk-based merge cycle (1 tool)
  - `mahavishnu/mcp/tools/session_buddy_tools.py` - Session-Buddy integration (7 tools)

#### Unregistered tool modules

One module defines tools that the server never registers — nothing
outside its own unit tests imports it, so its tools are absent from
`tools/list` and cannot be called:

| Module | Tools | Status |
|---|---|---|
| `learning_pipeline_tools.py` | 5 | Dead, and deliberately so — `docs/decisions/2026-10-29-learning-pipeline-tools-authz-block.md` blocks the wiring branch on an authentication-identity fix. ADR 012 assigns the pipeline itself to mahavishnu. |

`mcp__mahavishnu__mahavishnu_get_tool_versions` does not list these 5 names.
The map holds exactly the 177 served names, and
`scripts/check_mcp_tool_surface.py` keeps it that way: the script
checks the fleet's `tools/list` for empty descriptions, duplicate bare
names, registry drift and parameter-signature drift, and
`tests/unit/test_mcp_tool_surface.py` runs the same analysis over a
checked-in snapshot so CI catches the drift with the servers down.

There is still no generator behind the two `docs/mcp/MCP_TOOLS_*.md`
documents, so those need the same manual attention the map needed.

Coordination has no MCP tool surface. It lives in the
`coordination:` block of `settings/ecosystem.yaml` and is reached
through the `mahavishnu coord` CLI and through `CoordinationManager` in
`mahavishnu/core/coordination/`.

Desktop automation is provided by Atlas, not by a module in this repo.

### Pool Management

- **Pool manager**: `mahavishnu/pools/manager.py` - Multi-pool orchestration
- **Pool implementations**:
  - `mahavishnu/pools/mahavishnu_pool.py` - Direct worker management
  - `mahavishnu/pools/session_buddy_pool.py` - Delegated pool
  - `mahavishnu/pools/runpod_pool.py` - GPU cloud pool
- **Memory aggregator**: `mahavishnu/pools/memory_aggregator.py` - Cross-pool memory sync
- **WebSocket broadcasting**: `mahavishnu/pools/websocket/` - Real-time pool events

### Workers & Terminal

- **Worker manager**: `mahavishnu/workers/manager.py` - Worker lifecycle
- **Worker base**: `mahavishnu/workers/base.py` - Abstract worker interface
- **Isolated workers**: After Plan v3 Phase 4.5b (legacy-worker-deprecation), only `mahavishnu/workers/shepherd_backend.py` (OS-level syscall-jail, fail-closed) remains. The legacy `apple_container.py` (Apple silicon microVMs) and `e2b_sandbox.py` (E2B cloud sandboxes) backends were removed 2026-09 — see `docs/decisions/2026-09-24-legacy-worker-deprecation.md`. For new orchestrated workloads, use `mahavishnu/pools/`.
- **Cloud worker**: `mahavishnu/workers/cloud_worker.py` - OpenAI-compatible cloud worker with MiniMax primary defaults
- **Task router**: `mahavishnu/core/model_routing.py` (Phase 3b atomic migration from `mahavishnu/workers/task_router.py`) - Task classification + model selection
- **Terminal manager**: `mahavishnu/terminal/manager.py` - Terminal session management
- **Terminal backends**: `mahavishnu/terminal/backends/`
  - `mahavishnu/terminal/backends/base.py` - `TerminalBackend` ABC + `TerminalError`/`SessionNotFoundError`
  - `mahavishnu/terminal/backends/mock.py` - in-process backend (always available; used by the test suite)
  - `mahavishnu/terminal/backends/crow.py` - crow-mcp PTY backend (requires `crow_enabled: true` + the crow-mcp MCP server)
  - `mahavishnu/terminal/backends/tmux.py` - default terminal backend (resolved via `backend_preference: "tmux"`)

### Data Ingestion

- **OTel ingester**: `mahavishnu/ingesters/otel_ingester.py` - Trace ingestion with pgvector
- **Content ingester**: `mahavishnu/ingesters/content_ingester.py` - Web/book/blog ingestion
- **Quality scorer**: `mahavishnu/ingesters/quality_scorer.py` - Content quality scoring. Every ingested document is scored; the report travels with the content into Akosha metadata. Nothing is rejected on the strength of the score — see `data/ml/CORPUS_STATE.md` for what the calibration rests on.

### CLI Sub-commands

Every subcommand module lives in `mahavishnu/cli/`. Entry point: `mahavishnu/_main_cli.py`, the only CLI module left at the package root (the `mahavishnu` console script in `pyproject.toml` points at `mahavishnu._main_cli:app`).

#### `mahavishnu/cli/` (cross-cutting subsystems)

- **Backup CLI**: `mahavishnu/cli/backup_cli.py` - Backup/recovery commands
- **Coordination CLI**: `mahavishnu/cli/coordination_cli.py` - Issues/todos/dependencies. This is the **only** path for cross-repo coordination; there is no MCP tool surface for it.
- **Ecosystem CLI**: `mahavishnu/cli/ecosystem_cli.py` - Repository management
- **Ingestion CLI**: `mahavishnu/cli/ingestion_cli.py` - Content ingestion
- **Metrics CLI**: `mahavishnu/cli/metrics_cli.py` - Observability metrics
- **Monitoring CLI**: `mahavishnu/cli/monitoring_cli.py` - Health monitoring
- **Production CLI**: `mahavishnu/cli/production_cli.py` - Production readiness
- **Quality CLI**: `mahavishnu/cli/quality_cli.py` - Quality evaluation

#### `mahavishnu/cli/` (workflow + scaffolding helpers)

- **Approval CLI**: `mahavishnu/cli/approval_cli.py` - Approval workflow commands
- **Docs CLI**: `mahavishnu/cli/docs_cli.py` - Local docs server / generation helpers
- **Help CLI**: `mahavishnu/cli/help_cli.py` - Self-documenting help output
- **Index CLI**: `mahavishnu/cli/index_cli.py` - Index/reindex commands
- **Pre-commit CLI**: `mahavishnu/cli/precommit_cli.py` - Pre-commit hook helpers
- **Rollback CLI**: `mahavishnu/cli/rollback_cli.py` - Rollback / revert commands
- **Scaffold CLI**: `mahavishnu/cli/scaffold_cli.py` - Project scaffolding
- **SOP CLI**: `mahavishnu/cli/sop_cli.py` - Standard-operating-procedure runner
- **Team CLI**: `mahavishnu/cli/team_cli.py` - Team management
- **Config validator**: `mahavishnu/cli/config_validator.py` - `mahavishnu config validate` entry point
- **Events**: `mahavishnu/cli/events.py` - Shared CLI event helpers

## Backend & API

Mahavishnu's public surface is MCP tools and a CLI — not a web API.

- The MCP server is the product surface: the FastMCP server is assembled in `mahavishnu/mcp/server_core.py`, with one tool module per domain under `mahavishnu/mcp/tools/`. The version registry holds 177 tool names (`mahavishnu/mcp/tool_versions.py`); `scripts/check_mcp_tool_surface.py` is the authority on whether that set matches what the server actually serves.
- The server exposes `/mcp` and three HTTP routes on the same listener (`mahavishnu/mcp/bootstrap.py`): `GET /health`, `GET /healthz`, `GET /metrics`. The default endpoint is `http://localhost:8680/mcp` (`DEFAULT_SUBSTRATE_MCP_URL` in `mahavishnu/core/mcp_bridge.py`); start it with `mahavishnu mcp start --port 8680`.
- Tool availability is profile-gated by `MAHAVISHNU_TOOL_PROFILE` (`full`, `standard`, `minimal`), mapped in `mahavishnu/mcp/tools/profiles.py`. `discover_tools` is always registered, so a tool outside the active profile can still be found.
- The CLI is a Typer app (`mahavishnu/_main_cli.py`) whose sub-apps live in their own modules — `pool`, `workflow`, `worktree`, `terminal`, `monitor`, `metrics`, `backup`, `production`, `ingest`, `coord`, `quality`, `launchd`, `eval`, `settle`. `docs/CLI_REFERENCE.md` is the per-command reference, and it lists the commands that do *not* exist as explicitly as the ones that do.
- Two sibling JSON-RPC protocols sit beside MCP: `mahavishnu/a2a/` (the official `a2a-sdk` inbound server + outbound `A2AClient` over `a2a.agents`, surfaced by `mahavishnu a2a agents|send`) and `mahavishnu/acp/` (protocol, auth, events, server).

### gRPC

- gRPC is not a service surface here. The only gRPC in the tree is the OTLP exporter (`mahavishnu/core/observability.py`), and it is off by default: `opentelemetry.exporter.otlp.proto.grpc` loads grpcio, whose threads make every `fork()` in this process unsafe on macOS. The default transport is `http/protobuf`; `docs/decisions/2026-11-16-no-grpc-in-forking-processes.md` has the reasoning.
- Adding a gRPC server would be a new substrate, not a configuration change.

## MCP Server Tools

All MCP tools are registered in `mahavishnu/mcp/tools/` using FastMCP decorators. See `docs/mcp/MCP_TOOLS_SPECIFICATION.md` for complete tool specifications including parameters, returns, and error handling.

### Tool Profile System

Tools are gated by the `MAHAVISHNU_TOOL_PROFILE` environment variable:

- `full` (default): All 40 profile-gated groups + 27 inline core tools + `discover_tools` = 177 registered tools
- `standard`: Core 12 groups (terminal, pool, worker, messaging, git, session-buddy, coordination, ecosystem, health, capability, ...)
- `minimal`: Health probes only

Profile configuration is in `mahavishnu/mcp/tools/profiles.py`. A `discover_tools(query, capability)` meta-tool is always registered so Claude can find unloaded tools; `capability="ready"` adds the routable-worker snapshot. The fleet does **not** share one contract for this tool — see `docs/decisions/2026-11-28-discover-tools-contract-divergence.md`.

## Tool Preferences

This project ships a Mahavishnu control plane with 177 MCP tools (149 profile-gated + 27 inline core + `discover_tools`) across 40 profile-gated groups. For non-trivial work, prefer Mahavishnu workers over direct local invocations.

### When to use Mahavishnu workers

Use `mcp__mahavishnu__*` tools when the task:

- Touches **more than one file** (refactors, multi-file edits, dependency updates)
- Involves **builds, tests, or test runs** (`pytest`, `crackerjack`, `ruff`, `mypy`, type checks)
- Is described as **"refactor," "analyze," "audit," "deploy," "build," "test,"** or **"review"**
- Should appear in **ecosystem observability** (Akosha, Grafana dashboards)
- Might need **retry, recovery, or cross-server delegation**
- Involves **multiple repositories** or cross-cutting changes

The primary entry point for non-trivial work:

```python
mcp__mahavishnu__mahavishnu_pool_route_execute(
    prompt="<clear task description>",
    pool_selector="least_loaded",  # or round_robin, affinity, peer_affinity
    timeout=300,
)
```

For long-running or durable work:

```python
mcp__mahavishnu__mahavishnu_trigger_workflow(
    adapter="prefect",  # or "llamaindex" / "agno"
    task_type="<task-type>",
    params={"prompt": "<task>"},
    timeout=300,
)
```

`trigger_workflow` starts a durable workflow and returns its `workflow_id`;
poll `mcp__mahavishnu__mahavishnu_get_workflow_status` for the outcome.

### When to use local tools (Bash, Edit, Read, Write)

Use the built-in tools **only** when:

- You need **direct file inspection** before deciding what to do (read-only exploration)
- The task is **trivially small** (\<5 lines changed, single file)
- You're **discovering or explaining** the codebase
- The task is **conversation-local** (e.g., updating this file, fixing a typo, drafting docs)
- Mahavishnu pools are **unavailable** (use `mcp__mahavishnu__mahavishnu_pool_health` to check; if down, surface the unavailability to the user — do not silently fall back to local tools, since local fallback breaks the audit trail. See "Degraded mode" below.)

### Dispatching non-trivial work

For tasks that should explicitly bypass the main session's tool set, dispatch the `mahavishnu-orchestrator` subagent (`.claude/agents/mahavishnu-orchestrator.md`). That agent only uses Mahavishnu MCP tools; it does not edit files directly.

### Choosing between the `mahavishnu` skill and mahavishnu-orchestrator

The `mahavishnu` skill is a shortcut that steers tool selection without forcing tool isolation; `mahavishnu-orchestrator` is forced delegation with strict tool restrictions. Both route through Mahavishnu; the difference is who picks the tools. Use the `mahavishnu` skill when you want a quick way to indicate preference; use `mahavishnu-orchestrator` when the parent agent wants strict control over which tools the delegated worker can use.

### MCP tool discovery

To find what Mahavishnu can do, call:

```python
mcp__mahavishnu__discover_tools(query="<capability or task>")
```

Use this before assuming a capability does not exist.

### Degraded mode

If Mahavishnu pools are unhealthy or unreachable, **surface the unavailability to the user** rather than silently falling back. Local fallback would break the audit trail (the plan's primary stated outcome), and silent fallback also erodes user trust in the routing layer.

Recommended behavior when Mahavishnu is down:

1. Run `mcp__mahavishnu__mahavishnu_pool_health` to confirm the failure mode. Read the **pool** verdict from `pool_status` (and each pool's `state` from `pools[].state`); the tool's top-level `status` is the canonical service verdict and carries no pool feed.
2. Tell the user: "Mahavishnu is unavailable; doing this locally without observability. Proceed?"
3. If the user agrees, proceed locally but emit a structured note in the conversation: `[vishnu] local fallback — no observability for {task}`.
4. Queue the task for replay: write a marker to `~/.mahavishnu/fallback-queue/{task-id}.json` so an operator can replay it through Mahavishnu later.

This policy harmonizes with the `mahavishnu-orchestrator` subagent's "fail-loud, no silent fallback" rule and the `mahavishnu` skill's "ask the user" rule. One consistent posture across all surfaces.

### Cost and latency note

Mahavishnu adds ~200-500ms of pool routing overhead vs. local `Bash`. For trivial operations this is wasted time; reserve Mahavishnu for tasks where the overhead is amortized across meaningful work.

### Worker activity visibility

When you dispatch a task to a Mahavishnu worker, the run continues out-of-band — you do not see it inline. Use these surfaces to observe activity while the run is in progress, instead of waiting blindly for the result.

Three external surfaces:

- `mahavishnu-status` skill — calls `mahavishnu_pool_list`, `mahavishnu_pool_health` and `mahavishnu_mcp_get_metrics` to print the pool list, per-pool health, and recent metrics.
- MCP log file at `~/.mahavishnu/logs/mcp.log` — tail it for structured events from every worker call.
- WebSocket subscriber on port `8690` — **not bound in this deployment** (see **Important Implementation Notes**). Its channels are `workflow:{workflow_id}`, `pool:{pool_id}`, `worker:{worker_id}`, and `global`; the broadcast methods are in **WebSocket Real-Time Architecture**.

For inline visibility from inside this Claude session, the `.claude/hooks/bodai-activity-post-tool-use.py` hook (a `PostToolUse` hook on `mcp__*`, wired in `.claude/settings.json`) surfaces a compact stream of worker events directly in the conversation so you can correlate them with the work you dispatched.

See `docs/decisions/mahavishnu-tool-preference-policy.md` for the full operational rule on where tool-selection steering may live.

### Missing built-in tools in MiniMax-modeled Claude Code sessions

When the active model is a `MiniMax-M*` family model proxied through `https://api.minimax.io/anthropic` (the default for this project), the upstream API does not advertise `TodoWrite` or `Grep` in its tool schema, so the parent Claude Code session lacks them. Subagents that declare these tools in their `tools:` frontmatter (`feature-dev:*`, `Explore`, `claude-security:*`) still receive them via Claude Code's harness.

Use these substitutes for the missing built-ins:

| Missing | Use instead |
|---|---|
| `Grep` (regex, single repo) | `mcp__crackerjack__crackerjack_search_code(pattern=..., file_pattern=...)` |
| `Grep` (semantic) | `mcp__crackerjack__crackerjack_search_semantic(query=..., min_similarity=...)` |
| `Grep` (cross-repo, Bodai) | `mcp__akosha__akosha_search_code_patterns(pattern=..., scope="all", limit=100)` |
| `Grep` (symbol-aware) | `mcp__akosha__akosha_find_function_usage(function_name=...)` |
| `TodoWrite` (task tracking) | Maintain a markdown checklist in the response, OR `Write` to `/tmp/todos-{session-id}.md`, OR dispatch the `Explore` subagent (has `TodoWrite`) |
| `TodoWrite` (cross-session) | `mcp__session-buddy__session_buddy_store_reflection(content, tags=["todo", "<topic>"])` |
| `Glob` (file pattern match) | `Bash(find <root> -type f -name '<pattern>' ...)` — already permitted via `Bash(find *)` in settings. For indexed/Bodai-wide search use `mcp__akosha__akosha_search_code_patterns(pattern="*.py", scope="all")`. |
| `MultiEdit` (atomic multi-file edit) | Sequential `Edit(...)` calls. Claude Code's harness serializes them in the order given; there is no atomicity guarantee across files, so review diffs between calls. |
| `BashOutput` (tail background bash) | Avoid backgrounding: run `Bash(...)` synchronously and let output flow inline. For long-running watchers, use `mcp__mahavishnu__mahavishnu_terminal_launch` (returns `session_id`) + `mcp__mahavishnu__mahavishnu_terminal_capture(session_id=...)` instead. |
| `KillShell` / `KillBash` | `Bash(kill <PID>)` or `Bash(pkill -f '<pattern>')` — both permitted via the existing `Bash(kill *)` / `Bash(pkill *)` allowlist in `~/.claude/settings.json`. |
| `NotebookRead` (`.ipynb`) | `Bash(jupyter nbconvert --to script <path>.ipynb --stdout)` to get the code cells, then `Read` for raw JSON. For semantic search of notebook contents, use `mcp__akosha__akosha_search_code_patterns`. |
| `SlashCommand` (programmatic `/<cmd>`) | Invoke the capability as a skill with the `Skill` tool (e.g. `Skill(skill="mahavishnu", args="...")`), or call the underlying MCP server directly (most capabilities have an MCP equivalent under `mcp__crackerjack__*` or `mcp__mahavishnu__*`). |
| `WebSearch` | **Primary**: `mcp__tavily__tavily_search` (and `tavily_extract` / `tavily_crawl` / `tavily_map` / `tavily_research` — AI-agent-native, 6 tools; requires `TAVILY_API_KEY` in shell env). **Fallback chain**: `mcp__minimax-coding-plan__web_search` (always-on, no key, Google-style JSON envelope) → `mcp__crow__web_search` (SearXNG; often captcha'd by upstream engines — last resort, accept HTML responses). |

The MCP search tools return ranked, scored results across an indexed knowledge graph — a strict upgrade over plain `Grep` for cross-repo work. For single-file, single-line inspection, `Read` + targeted `Bash(rg ...)` is fine. To restore `TodoWrite`, `Grep`, `Glob`, `MultiEdit`, `BashOutput`, `KillShell`, `NotebookRead`, `SlashCommand`, and `WebSearch` natively, override `ANTHROPIC_MODEL` in `.claude/settings.local.json` to a native Anthropic model ID (e.g. `claude-opus-5`) at the cost of losing MiniMax routing.

### Cross-harness tool aliases (any MCP harness)

The built-in `Read`/`Write`/`Edit`/`WebFetch` are Claude-Code-specific — they don't exist in Goose, OpenHands, Aider, or other MCP clients.

**What this governs.** Code whose consumer may not be Claude Code: scripts under `scripts/`, hooks, slash commands, MCP server code, the Mahavishnu `crow` terminal adapter, and code a definition in `.claude/agents/` writes for such a host. That code calls the Crow equivalents — same intent, reachable from any MCP client:

| Built-in (Claude Code only) | Cross-harness equivalent |
|---|---|
| `Read` | `mcp__crow__read` (`file_path`, `offset`, `limit`) |
| `Write` | `mcp__crow__write` (`file_path`, `content`) |
| `Edit` (exact match) | `mcp__crow__edit` (fuzzy match — use when the file may have drifted) |
| `WebFetch` | `mcp__crow__web_fetch` (URL → markdown) |
| `Bash` | `mcp__crow__terminal` (`command`) — **one-shot**: each call runs a fresh `bash -c`, so cwd and env do not persist the way Claude Code's `Bash` does |

`mcp__crow__*` is the **crow-mcp** stdio server. This repository's own HTTP server exposes the same capabilities under a **different prefix** — `mcp__bodai-crow__*`, on `http://localhost:8693/mcp` (see `docs/runbooks/BODAI_CROW_SERVER.md`) — and `mahavishnu/terminal/backends/crow.py` proxies there. Match the prefix to the server you actually mean.

**What this does not govern.** A definition's own `tools:` frontmatter is a Claude Code permission list, so it names Claude Code built-ins (`Read`, `Grep`, `Glob`, `Bash`, `Write`, `Edit`) — never a Crow alias. Naming a served MCP tool there (`mcp__mahavishnu__…`) is a call to a tool the server actually serves, not an alias substitution; the same holds for a definition's body, which may name any served MCP tool.

**Default to built-ins in this project** (faster, IDE-integrated, works in MiniMax sessions). Reach for the Crow equivalents only when writing code that needs to survive outside Claude Code. Note: `mcp__crow__edit` is **fuzzy** — a pre-computed exact `old_string` can match a different region if the file drifted; use the built-in `Edit` for precise patches. See `feedback-crow-cross-harness-tool-aliases.md` for the full rule and its dual-store mirror.

## Coding Style & Naming Conventions

- Target modern Python with explicit type hints, small composable functions, and Pydantic models for configuration, request validation, and structured tool inputs.
- Follow the existing package split: orchestration concerns in `core/`, transport concerns in `mcp/` or `websocket/`, and cross-cutting helpers in focused support modules rather than monolith files.
- Keep module names snake_case, classes PascalCase, and CLI or MCP entrypoints explicit about side effects and async boundaries.
- Prefer extending existing adapter, settings, and exception patterns instead of introducing parallel abstractions.

## Working Style & Session Notes

- **Primary language**: Python
- **Implementation work** (algorithms, data structures, refactoring): Show reasoning through code — sketches, examples, tests — then summarize.
- **Architecture work** (design, trade-offs, requirements): Lead with written analysis before proposing code.
- Always use IDE diagnostics to validate code after implementation if available
- Make as few edits as possible by batching related changes together
- Always put implementation plans in a markdown document for review and reference
- Session startup and status are managed by repo scripts and centralized MCP configuration.
- Settings are intended to stay local and configuration-driven, not hard-coded.
- Runtime verbosity and debug controls are available through dedicated commands.

### Principles

1. Keep instructions short and specific.
2. Favor reusable files over duplicated guidance.
3. Treat archived or backup content as non-primary context.
4. Preserve the MCP-first structure of the repo.

### Validation Scripts

- `python scripts/agent_metadata_audit.py`
- `python scripts/tool_frontmatter_validator.py`

### Repository Agent, Hook and Skill Layout (Claude Code host)

- The repo is organized around `.claude/agents/`, `.claude/hooks/`, and `.claude/skills/` — the workflow playbooks are the 19 skills under `.claude/skills/` that carry a `risk:` field; a skill's `name:` is its directory's name. There is no `.claude/commands/` directory: every capability is either an MCP tool or a skill.
- Prefer the workflow catalog when you need help choosing a multi-step process.
- Use specialized agents and tools only when they materially reduce risk or coordination cost.
- Keep changes aligned with the repo-local guidance in `AGENTS.md`.
- **MiniMax-modeled Claude Code sessions lack `TodoWrite`, `Grep`, `Glob`, `MultiEdit`, `BashOutput`, `KillShell`, `NotebookRead`, and `SlashCommand`** (the upstream proxy doesn't advertise them). See **Missing built-in tools in MiniMax-modeled Claude Code sessions** above for the substitution table (`mcp__crackerjack__crackerjack_search_code`, `mcp__akosha__akosha_search_code_patterns`, etc.).

**Inventory summary**:

This repository represents a comprehensive AI-assisted development environment with:

- **58 active ecosystem agents** — 48 Bodai-curated specialists, 7 mycelium-core reviewers promoted into this repo (`security-auditor`, `sre-engineer`, `backend-developer`, `ux-researcher`, `nlp-engineer`, `ml-engineer`, `frontend-developer`), and 3 global-scope specialists promoted in (`quality-strategist`, `pool-router-agent`, `workflow-monitor`); retired agents are archived *outside* the agents dir, at `~/.claude/.archive/agents-removed/`
- **43 skills** in `.claude/skills/` — 24 general skills plus the workflow playbooks below
- **19 production-ready workflows** (100% active, zero deprecated)
- **17 MCP servers** providing enhanced capabilities
- **88% coverage floor** enforced by the test suite (`--cov-fail-under=88`)

The ecosystem covers every aspect of modern software development from simple scripts to enterprise-scale systems. Generic language/framework specialists are provided by the `mycelium-core` plugin (119 agents); the 48 curated agents cover Bodai-specific components and stack specialists not in mycelium-core. Seven mycelium-core reviewers are additionally promoted into this repo, so the phase-boundary review gate (`task-orchestration-review`) resolves its roster without the plugin installed, and three global-scope specialists serving this repo's own components are promoted in so a fresh clone resolves them.

The repo-local Markdown agents and skills do not require the marketplace for discovery. Plugin-provided specialists, tools, hooks, and permission settings are separate; verify what the active harness loads before relying on them.

## Testing Guidelines

- Add tests alongside every substantive change, mirroring package structure under `tests/unit/`, `tests/integration/`, or `tests/property/` as appropriate.
- For MCP features, cover both tool behavior and server registration paths when possible; integration tests should verify realistic inputs and error handling, not just happy paths.
- Reuse existing fixtures and factories before creating new ones, and prefer deterministic inputs for orchestration, routing, and workflow tests.
- Review `htmlcov/index.html` after larger changes to catch untested branches in orchestration code, MCP tools, and adapters.

## Testing & Quality

The gates and the measurements. Where tests live and how to write them is under [Testing Guidelines](#testing-guidelines); this section is about what "done" means and how the numbers are produced.

### Pytest

- `pytest` is the runner, and `pyproject.toml` `[tool.pytest]` is the configuration: `testpaths = ["tests"]`, `asyncio_mode = "auto"` (async tests need no `@pytest.mark.asyncio`), `-n auto` (xdist), `timeout = 300` (thread method), `--strict-markers`.
- Markers must be declared before use — `--strict-markers` fails an undeclared one. The declared set is `unit`, `integration`, `e2e`, `property`, `slow`, `timeout`, `ci`, `crackerjack`, `req`, plus the adapter markers `prefect`, `llamaindex`, `agno`, `hatchet`, `mcp`, `acp`, `acp_stdio`, `chaos`, `requires_network`, `requires_auth`.
- `pytest tests/security/ -v --no-cov` runs the security suite on its own, without the coverage overhead.

### Coverage

- The floor is `--cov-fail-under=88` in `[tool.pytest] addopts`; one run writes term-missing, HTML, XML, and JSON reports.
- `htmlcov/index.html` is the review artifact for untested branches. It is generated output, not source.
- Ruff exempts `tests/property/**` entirely (`[tool.ruff.lint.per-file-ignores]`), so a clean lint there is not evidence of anything.

### Performance

- Performance is measured, not asserted: `mahavishnu/core/routing_metrics.py` registers latency and cost histograms on the shared `prometheus_client` registry that the server's `/metrics` route renders.
- Keep the orchestration layer free of blocking I/O — `time.sleep`, `requests`, and synchronous file I/O inside an async function are a defect, not a style preference. Use `httpx`, `aiofiles`, or `loop.run_in_executor` (`AGENTS.md`).

### Strategy

- The definition of done is the Crackerjack gate plus the coverage floor. The merge-gate invocation is `crackerjack run -v -f` (`CRACKERJACK_INVOCATION` in `mahavishnu/core/merge_to_main.py`); add `-t` when the same pass should also run the test suite (`crackerjack run -v -t`).
- Never pass `-p` / `--publish` to `crackerjack run` outside the release flow — those bump the version and publish to PyPI (`docs/runbooks/DEPLOYMENT.md`).
- Every registered MCP tool needs a working data feed and an end-to-end test asserting non-empty results (`docs/decisions/mcp-backend-wiring-discipline.md`).

### Vitest

- There is no JavaScript test suite in this repository. `package.json` declares one dev dependency (`jsdom`) for the mermaid diagram validator's Node harness; the mermaid CLI itself is a homebrew install, and the guard policy is `required` (`[tool.mermaid_guard]`).
- Setting up Vitest here means starting a new frontend surface — there is no existing suite to migrate.

## Commit & Pull Request Guidelines

- Use focused commits with conventional or clearly scoped subjects such as `feat(mcp): add workflow status tool` or `fix(routing): tighten fallback selection`.
- PRs should describe the user-visible behavior change, affected adapters or MCP tools, commands run for validation, and any follow-up work or known gaps.
- Include CLI transcripts, MCP examples, or screenshots when changing operator-facing output, dashboards, or live monitoring flows.

## MCP & Ecosystem Notes

- Mahavishnu is the orchestrator for the Bodai ecosystem and commonly integrates with Session-Buddy, Akosha, Crackerjack, Oneiric, and related MCP services. (The retired standalone MCP server component was decommissioned on 2026-09-20; its persistence and adapter-registry concerns now live behind Oneiric's MCP server and Mahavishnu's own MCP tools — see `BODAI_REPO_REGISTRY.md`.)
- Treat Mahavishnu as an ecosystem-internal control plane first. When editing docs, features, or examples, prefer language that reflects Bodai-owned repos and services as the primary operating scope unless the work is explicitly about external productization.
- This repository does not use GitHub Actions for active CI or quality gating. Use Crackerjack-based validation and repository-local test commands instead of adding or relying on `.github/workflows/*` for enforcement.
- Treat external service ports, URLs, and auth settings as configuration, not constants embedded in new code.
- New orchestration features should fit the existing adapter model and preserve the MCP-first design: expose reusable capabilities through tools or well-defined service layers rather than repo-local scripts only.
- When dispatching parallel-fanout workflows across repos, ensure the parent session is in a clean main checkout (not inside any Claude-Code worktree) and let each agent create its own worktree under `$XDG_RUNTIME_DIR/...` or `/tmp/<branch>` via raw `git worktree add`; subagents inherit the parent CWD and `EnterWorktree` will refuse. See `docs/decisions/2026-08-28-cross-repo-fanout-cwd-isolation.md`.

## Important Architectural Patterns

### Multi-Auth Provider Support

Mahavishnu supports multiple authentication providers through `MultiAuthHandler`:

1. **Claude Code subscription** - Automatic detection via subscription check
2. **Qwen free service** - Fallback authentication
3. **Custom JWT** - Manual JWT token authentication

Configuration in `settings/mahavishnu.yaml`:

```yaml
auth:
  enabled: true
  algorithm: "HS256"
  expire_minutes: 60
```

Environment variable for JWT secret:

```bash
export MAHAVISHNU_AUTH_SECRET="your-secret-minimum-32-characters"
```

### WebSocket Real-Time Architecture

Mahavishnu implements a WebSocket broadcasting system for real-time updates:

**Server**: `mahavishnu/websocket/server.py` (port 8690)

**Channels**:

- `workflow:{workflow_id}` - Workflow-specific updates
- `pool:{pool_id}` - Pool status updates
- `worker:{worker_id}` - Worker-specific events
- `global` - System-wide orchestration events

**Broadcast Methods**:

```python
await server.broadcast_workflow_started(workflow_id, metadata)
await server.broadcast_workflow_stage_completed(workflow_id, stage_name, result)
await server.broadcast_workflow_completed(workflow_id, final_result)
await server.broadcast_workflow_failed(workflow_id, error)
```

**Integration Example**: `examples/websocket_integration.py`

### Content Ingestion Pipeline

Mahavishnu can ingest web content, blogs, and books into the knowledge ecosystem:

**Ingester Class**: `mahavishnu/ingesters/content_ingester.py`

**Supported Content Types**:

- Webpages (delegated to `web_reader` MCP server on port 8699)
- Blogs (RSS/Atom feeds)
- Books (PDF via pypdf, EPUB via ebooklib)

**Quality Evaluation**: `mahavishnu/ingesters/quality_scorer.py`

- Scores every ingested document for readability, technical depth, completeness
- Records the report with the content in Akosha metadata; nothing is rejected on the score

**Usage**:

```bash
# Ingest a webpage
mahavishnu ingest url "https://example.com"

# Ingest a local file (PDF, EPUB, markdown, text)
mahavishnu ingest file ~/Documents/book.pdf

# Ingest many URLs, listed one per line in a file
mahavishnu ingest batch urls.txt
```

### Optional Dependency Groups (PEP 735)

Several runtime integrations are **not** in `[project].dependencies` because their
backing libraries are large, narrow in scope, or only meaningful on specific
deployments. They live in optional `dependency-groups` so a lean install
(`uv sync`) does not pull them in. Install per-group with `uv sync --group <name>`
or include them in `dev` via `{include-group = "<name>"}`.

`pyproject.toml` declares 15 groups in `[dependency-groups]`: `dev` plus the 14
optional groups below.

| Group | Use it for | Install |
|-------|-----------|---------|
| `a2a` | The official A2A SDK (`a2a-sdk[http-server]>=1.4.1`, spec 1.0 with 0.3 compatibility): Mahavishnu's inbound A2A server (`mahavishnu/a2a/server.py`) and outbound client (`mahavishnu/a2a/client.py`). | `uv sync --group a2a` |
| `ai` | The Pydantic AI agent runtime (`mahavishnu.agents.pydantic_ai`). Lazy-imported at runtime; only needed when that adapter is enabled. | `uv sync --group ai` |
| `cache` | Redis Streams transport — `coredis` + `anyio` for `mahavishnu/core/events/redis_stream_group.py` and the Oneiric queued publisher in `mahavishnu/bodai_hook_bridge.py`. | `uv sync --group cache` |
| `compression` | `turboquant-pro` — the quantised content-ingest compressor (`mahavishnu/ingesters/turboquant_compressor.py`). | `uv sync --group compression` |
| `compression-zstd` | `zstandard` — streaming `tar.zst` in the worktree storage providers (`mahavishnu/core/worktree_providers/`). | `uv sync --group compression-zstd` |
| `content-ingest` | PDF, EPUB, trafilatura readability extraction, and the scoring behind the quality scorer's `RELEVANCE` and `TECHNICAL_PRECISION` metrics. The base `content_ingester.py` lazy-imports `pypdf`/`ebooklib`; `trafilatura` powers the web-extract escalation path; `textblob` supplies the bundled sentiment lexicon and POS tagger that `quality_scorer.score_relevance` uses (corpus-free — no NLTK corpora are downloaded); `tree-sitter` parses the code blocks that `code_precision.score_technical_precision` measures (a missing parser means that language is not measured, not a failure). | `uv sync --group content-ingest` |
| `ecosystem` | The sibling Bodai servers — `akosha`, `crackerjack`, `session-buddy` — installed so local development runs against the real components. | `uv sync --group ecosystem` |
| `gpu` | **Empty since 2026-10-24.** The RunPod SDK moved out of the project: `runpod` needs `boto3>=1.43.97` while oneiric 0.33.2 needs `aiobotocore[boto3]==2.25.1` → `boto3<1.40.62`, and `uv lock` resolves every dependency group, so the group had to leave the project entirely to unblock the oneiric floor. Operators who want the RunPod provider install it themselves. | `uv pip install "runpod>=2.0.0rc1"` |
| `hatchet` | The Hatchet workflow engine SDK, used by the Hatchet adapter (`mahavishnu/engines/hatchet.py`). | `uv sync --group hatchet` |
| `shepherd` | The Shepherd OS-level worker jail (`shepherd-ai`); `mahavishnu/workers/shepherd_backend.py` lazy-imports the SDK so a lean install does not pull pygit2. | `uv sync --group shepherd` |
| `storage-pg` | pgvector codec for Oneiric's registered pgvector adapter (`oneiric.adapters.vector.pgvector`), which the PostgreSQL OTel storage backend lazy-imports. Mahavishnu's own fork was deleted in the Plan #4 Phase 5.3 promotion. | `uv sync --group storage-pg` |
| `treesitter` | Tree-sitter parsing for the MCP treesitter tools (`mahavishnu/mcp/tools/treesitter_tools.py`). | `uv sync --group treesitter` |
| `tui` | The optional Textual terminal UI (`textual>=8.2.8`), lazily imported behind `TUI_AVAILABLE`. | `uv sync --group tui` |
| `vector` | `turbovec[llama-index]` — the vector store used by the LlamaIndex adapter (`mahavishnu/engines/llamaindex.py`). | `uv sync --group vector` |

`dev` already pulls in `a2a`, `ai`, `cache`, `compression-zstd`, `content-ingest`,
`hatchet`, `shepherd` and `storage-pg` via `{include-group = ...}`, so the test
suite exercises those wrapper modules. Production deployments that do not need a
given integration can omit the group; the wrapper code raises a clear
`RuntimeError` pointing to the missing install (e.g. `"pypdf not installed. Install with: uv pip install pypdf"`).

### OpenTelemetry Trace Ingestion

Mahavishnu can ingest and semantically search OpenTelemetry traces:

**Ingester Class**: `mahavishnu/ingesters/otel_ingester.py`

**Storage Options**:

1. **DuckDB** (zero-dependency, in-memory or file-based)
2. **PostgreSQL + pgvector** (production, persistent, vector similarity)

**Semantic Search**: Embeds trace spans with fastembed for semantic search

**Usage**:

```python
from mahavishnu.ingesters import OtelIngester

otel = OtelIngester()
await otel.initialize(storage_type="duckdb")  # or "postgresql"
await otel.ingest_trace(trace_data)
results = await otel.search_traces("error handling")
await otel.close()
```

## Dependency Management

Use `~=` (compatible release clause) for stable dependencies, `>=` only for early-development packages like FastMCP. See `pyproject.toml` for examples.

## Examples Directory

The `examples/` directory contains runnable examples for key features:

- `examples/websocket_integration.py` - WebSocket server integration
- `examples/websocket_client_examples.py` - WebSocket client patterns
- `examples/pool_monitoring_demo.py` - Pool monitoring with WebSocket
- `examples/workflow_monitoring_demo.py` - Workflow status monitoring
- `examples/web_ingestion_example.py` - Webpage ingestion
- `examples/book_ingestion_example.py` - PDF/EPUB book ingestion
- `examples/otel_ingester_example.py` - OpenTelemetry trace ingestion
- `examples/oneiric_workflow_examples.py` - Oneiric workflow patterns
- `cli_ingestion_examples.sh` - CLI ingestion commands

## Important Implementation Notes

1. **All adapters are production-ready** - Prefect, LlamaIndex (0.14.x), and Agno are fully implemented

2. **WebSocket servers run on separate ports** — the ports are reserved,
   but only some are actually bound. A port census on 2026-11-28
   (`lsof -nP -iTCP -sTCP:LISTEN`) found **only 8676, 8678, 8680, 8681 and
   8682** listening; none of the WebSocket ports below had a listener, and
   no launchd plist installs one:

   - Mahavishnu: 8690 (orchestration events) — **not bound**
   - Pool events: 8691 (pool status updates) — **not bound**
   - Session-Buddy: 8677 (real-time metrics) — **not bound**
   - Akosha: 8692 (pattern detection) — **not bound**
   - Crackerjack: 8686 (test execution) — **not bound**

   Session-Buddy's own setting is `websocket_port: int = 8677`
   (`session_buddy/cli/base.py`), not 8765.

3. **MCP tools are organized by domain** - Each file in `mcp/tools/` serves a specific domain

4. **All CLI sub-commands are modular** - Each has its own file in `cli/` or matching module

5. **Authentication is multi-provider** - Claude Code, Qwen, or custom JWT

6. **Configuration is layered** - Oneiric loads from defaults → YAML → env vars

7. **Terminal backends are pluggable** - `mahavishnu/terminal/backends/` resolves the active backend via `backend_preference` (default `tmux`). `crow` requires `crow_enabled: true` plus the crow-mcp server; `mock` is the always-available in-process backend used by the test suite.

## Process Discipline

Features have been built but not wired into apps and workflows. To prevent
that, every plan and every feature delivery must answer the wiring
question explicitly before the work is considered done.

- Use `docs/plans/TEMPLATE.md` for any new plan. Every phase deliverable
  must include an **Integration Contract** block (Triggered from, Returns
  to / updates, Demonstrable by, Rollback signal, Observability added).
- Run `python scripts/audit_orphans.py` before marking a feature
  complete. If the audit reports recently-added symbols with zero
  callers, the feature is not done — either wire it or remove it.
- Track `{built, wired, adopted}` state for every feature using
  `docs/feature-tracking/TEMPLATE.md`. A feature stays in `built` state
  only while the wiring work is open and dated.
- The `feature-delivery-lifecycle` workflow
  contains a dedicated **Wiring** phase between Design and Validate —
  follow it for every non-trivial delivery. The phase-boundary review
  gate is `task-orchestration-review`: a separate
  workflow invoked *at* a boundary, not a sub-step inside the Wiring
  phase. At the **Wiring → Validate** boundary it puts the full
  reviewer roster on the change; at **Design → Wiring** it runs the
  security review.

The full policy lives in `docs/decisions/wire-up-contract.md`. The
canonical template lives in `docs/plans/TEMPLATE.md`.

### MCP backend wiring discipline (Bodai-wide)

`wire-up-contract.md` enforces integration at plan-time. The companion
runtime rule is `docs/decisions/mcp-backend-wiring-discipline.md`:
every Bodai MCP server's `/health` must aggregate per-feed state and
return 503 on degraded; every registered tool must have a working data
feed (`feed.entities_count`, `feed.last_updated_timestamp`,
`feed.errors_total`, `cycles_total`); every tool registration requires
`tests/integration/test_<tool>_e2e.py` asserting non-empty results;
end-to-end smoke tests in CI must spin up the server and assert
non-empty responses per tool. Audit cadence: monthly Bodai-wide.

Mahavishnu-specific guidance:

- `mcp__mahavishnu__mahavishnu_pool_health` and `/health` must both serve the
  same canonical health body; disagreement between them is a bug. The
  pool's own feed states travel beside it, in the tool's `pool_status`
  and `pools[].state` — `/health` carries no pool feed.
- Worker pools with registered tools but no active workers must
  return `degraded`, not `ok`.

## Git Hooks

- The `post-commit`, `post-merge`, and `post-rewrite` hooks generated by `mahavishnu index install-hooks <repo-path>` invoke `mahavishnu index repo --trigger git-event "$(pwd)" &` (background) to keep mahavishnu's repo index current. They assume `mahavishnu` is on `PATH` — see **CLI Installation** above. Without it, every commit logs `mahavishnu: command not found` (non-fatal, but noisy).
- Never edit `.git/hooks/*` by hand to hardcode paths; the install-hooks template already uses bare `mahavishnu` so the hook is portable across machines. Use `mahavishnu index uninstall-hooks <path>` to remove hooks from a repo, and `mahavishnu index install-hooks --force <path>` to regenerate them after a template change.

## DevOps & Infrastructure

Local-first: there is no remote CI, and no container image build is tracked here.

- The gate runs on the operator's machine through Crackerjack rather than on a CI provider — see **MCP & Ecosystem Notes** above for why there is no `.github/workflows/`.
- Docker: `docker/docker-compose.buildpacks.yml` builds and runs the stack with buildpacks (no Dockerfile is tracked); `monitoring/docker-compose.yml` brings up the local observability stack (Prometheus, Grafana, Loki, Jaeger, the OTel collector); `config/clients/docker-compose.otlp.yml` is an OTLP client stack and `tests/integration/docker-compose.yml` is a Prefect fixture — none of them is a deployment.
- macOS service management: `mahavishnu launchd prefect install|uninstall|status` manages the per-service plist in `~/Library/LaunchAgents/`. The plist text comes from a template in `mahavishnu/cli/launchd_cli.py` — change the template, not an installed plist.
- The scaling substrate is the pool layer (`mahavishnu/pools/`): `mahavishnu`, `session-buddy`, `pi`, `runpod`. `mahavishnu pool health` must report `degraded`, not `ok`, for a pool that has registered tools but no live workers (`docs/decisions/mcp-backend-wiring-discipline.md`).

### Docker

- `docker/docker-compose.buildpacks.yml` is the only compose file that runs Mahavishnu itself, and it builds from the project root with buildpacks — no `Dockerfile` is tracked, so the image definition is the `pyproject.toml` build backend plus the platform's buildpack.
- The other compose files (`monitoring/`, `config/clients/`, `tests/integration/`) run supporting services or fixtures; none of them is a deployment.

### Helm

- This repository ships no Helm chart and tracks no `Chart.yaml`. There is no Kubernetes deployment surface here to chart — if you are asked to chart this repo, you are starting a new artifact, and deciding where it belongs comes first.

### Terraform

- This repository ships no Terraform module, no `.tf` files, and no state. Mahavishnu's own runtime configuration is layered YAML under `settings/` plus `MAHAVISHNU_*` environment variables; nothing in this repository provisions infrastructure.

## Observability & Operations

One health body, one metrics registry, one state directory.

- Traces and metrics export over OTLP. The default transport is `http/protobuf` on `:4318` — the substrate's OTLP/HTTP port, not the gRPC `:4317` port (see **Backend & API** → gRPC, and `docs/decisions/2026-11-16-no-grpc-in-forking-processes.md`).
- Prometheus metrics are served by the MCP server's own listener at `http://localhost:8680/metrics`; the routing collectors register in the shared `prometheus_client` registry (`mahavishnu/core/routing_metrics.py`). The dedicated `monitoring.routing_metrics_port` (9091) is deprecated — nothing listens on it.
- Health is one body: `GET /health` and the MCP `get_health` tool both return `build_mahavishnu_health_body()` (`mahavishnu/core/health_aggregator.py`), so the HTTP route and the tool cannot report different verdicts. `/healthz` is the liveness-only route.
- Logs and the audit trail live under `LOG_DIR` and `AUDIT_DIR` in `mahavishnu/core/paths.py`, which are `STATE_DIR / "logs"` and `STATE_DIR / "audit"`. `STATE_DIR` comes from platformdirs: `~/Library/Application Support/mahavishnu/0.3.0/` on macOS, `~/.local/state/mahavishnu/0.3.0/` on Linux.
- Operator commands: `mahavishnu health`, `mahavishnu monitor get-dashboard|get-alerts|acknowledge-alert|trigger-test-alert`, `mahavishnu metrics collect|report|status|dashboard|engines`, `mahavishnu production check|test|benchmark|suite`, `mahavishnu backup create|list|restore|info|check|procedures`.
- Grafana reads Prometheus at `:9090` and serves at `:3000`; the checked-in dashboards are in `monitoring/dashboards/` and `docs/grafana/`.

### Troubleshooting

- Start from the health body — it names the failing feed and its reason code (`docs/runbooks/health_reason_codes.md`).
- `mahavishnu pool health` for worker capacity; `mahavishnu metrics bodai --scope 24h` for cross-component activity.
- The runbooks are in `docs/runbooks/` — `DEPLOYMENT.md`, `on_call_handbook.md`, `disaster_recovery.md`, `SECURITY.md`.

### Incident Response

- The `incident-response` workflow (`.claude/skills/incident-response/`) is the operator path: assign an incident commander and confirm severity, triage and contain, fix or roll back, communicate, then capture prevention actions.
- On-call responsibilities, response times, escalation levels, and per-alert responses are written down in `docs/runbooks/on_call_handbook.md`.

## Databases & Storage

Five storage backends, each behind a declared dependency group.

- PostgreSQL via `asyncpg`: pooled connections, transactions, and health checks in `mahavishnu/core/database.py`; the task event store runs on the same pool (`mahavishnu/core/event_store.py`), and `mahavishnu/core/migrations.py` applies the schema migrations.
- Redis via `coredis`: the Bodai event bus and its consumer groups (`mahavishnu/core/events/redis_stream_group.py`). The client lives in the `cache` dependency group.
- SQLite: the local migration target and eval store (`mahavishnu/core/migrations.py` adapts PostgreSQL DDL for SQLite; `mahavishnu/core/eval/storage_backends/sqlite.py` is the eval backend), plus `mahavishnu/storage/encrypted_sqlite.py` for application-level Fernet encryption (AES-128-CBC + HMAC-SHA256) of sensitive local stores.
- DuckDB: zero-dependency OTel trace storage for development and small datasets (`mahavishnu/ingesters/otel_ingester.py`); PostgreSQL + pgvector is the production path.
- Optional groups: `pgvector` (`storage-pg`), `coredis` (`cache`), `aiosqlite` (dev). `uv sync --all-groups` installs them; a lean `uv sync` does not.

### PostgreSQL

- asyncpg cannot bind identifiers in DDL, so Oneiric's pgvector adapter (`oneiric/adapters/vector/pgvector.py`: `_sanitize_identifier`, `SAFE_IDENTIFIER_PATTERN`) sanitizes schema and table names to `^[A-Za-z_][A-Za-z0-9_]*$` before interpolating them. Mahavishnu's fork of that module was deleted in the Plan #4 Phase 5.3 promotion. Keep that guard when you add DDL.
- `mahavishnu/core/database.py` is the module that opens the PostgreSQL pool — go through it rather than opening your own.

### Redis

- coredis 6.x answers `XREADGROUP` with bytes keys and bytes field names; `mahavishnu/core/events/redis_stream_group.py` documents the comparison bug that silently discarded every entry a consumer was handed.
- Redis does not trim a consumer group's pending list when the stream is trimmed — `XAUTOCLAIM` is what reclaims those entries and removes the orphaned ones.
- A consumer registered under a fresh name per process start is never removed by Redis, so the consumer table grows without bound; `XGROUP DELCONSUMER` releases one, and only when it owns no pending messages.

### SQLite

- `sqlite3` is stdlib and `aiosqlite` is a dev dependency; the migration path, the eval storage backend, and the local adapter-health store (`data/health.db`, `mahavishnu/core/health_integration.py`) all use it.
- Local SQLite files are runtime artifacts — keep them out of review.

### Vector

- Vector search is PostgreSQL + pgvector, not a separate vector database: Oneiric's registered adapter `oneiric/adapters/vector/pgvector.py` (HNSW and IVFFlat index types). The OTel ingester pins `index_type="hnsw"`, `hnsw_m=16`, `hnsw_ef_construction=64`, `hnsw_ef_search=40`, because Oneiric's `create_collection()` drops any ANN index whose method, operator class or build parameters differ from the settings.
- The `vector` dependency group (`turbovec[llama-index]`) is the LlamaIndex adapter's store — it is not the store the pgvector adapter uses.

### Operations

- `mahavishnu backup create --type full|incremental` is the operator's rollback point, and `mahavishnu backup check` verifies the set.
- Injection and traversal coverage lives in `tests/security/`; the database properties live in `tests/property/test_database_properties.py`.

## Programming Languages

Python is the implementation language; no other language has a toolchain here.

- The package requires Python `>=3.14` (`pyproject.toml`), and the tools agree: Ruff `target-version = "py314"`, Pyright `pythonVersion = "3.14"`, `ty` scoped to `mahavishnu/**/*.py`.
- No Rust, Go, TypeScript, or Java sources are tracked. `package.json` exists only for the mermaid diagram validator's Node harness (one dev dependency, `jsdom`).
- `ty` is the type checker, not mypy — mypy was removed fleet-wide and this repo has no `[tool.mypy]` table. Suppress with `# ty: ignore[<code>]`.

### Rust

- No Rust source, no `Cargo.toml`, and no Rust toolchain configuration is tracked here. The build backend is hatchling and the wheel is pure Python (`[tool.hatch.build.targets.wheel]`), so there is no native-extension or FFI boundary to hang Rust off.
- Rust work belongs to a repository that owns a Rust toolchain. Adding one to Mahavishnu is a decision, not an implementation detail — record it in `docs/decisions/` first.

## Security

See `docs/security/SECURITY_CHECKLIST.md` for comprehensive security guidelines. Key points:

- All inputs must use Pydantic models for validation
- Secrets loaded from environment variables only
- JWT authentication when auth_enabled
- Path traversal prevention on all repository paths
- No shell commands with user input

## Security & Configuration Tips

- Never hard-code secrets, bearer tokens, or local machine paths; load them from environment variables or layered settings.
- Preserve path validation and repository safety checks when touching worktree, filesystem, or cross-repo coordination features.
- When adding new MCP tools, validate inputs strictly and keep shell execution isolated from user-controlled strings.

## Security & Compliance

The controls, the scanners, and the governance behind the configuration rules in [Security & Configuration Tips](#security--configuration-tips).

- Secrets stay in the environment: `MAHAVISHNU_AUTH_SECRET` (JWT signing — `mahavishnu/core/auth.py` refuses a secret shorter than 32 characters) and `MAHAVISHNU_WEBHOOK_SECRET` (HMAC webhook signatures). Never write them into `settings/` or a committed file.
- Webhook authenticity: `mahavishnu/core/webhook_auth.py` verifies HMAC-SHA256 signatures with a constant-time comparison and rejects replays using the webhook id plus a timestamp.
- Input handling: `mahavishnu/core/task_models.py` strips null bytes and control characters, validates lengths, whitelists repository names, and blocks dangerous full-text-search patterns.
- Redaction: `mahavishnu/core/task_audit.py` redacts sensitive task fields and any key matching api_key/password/secret/token/credential; `mahavishnu/core/secure_logging.py` redacts credentials out of log output.
- Scanning: `.betterleaks.toml` (Crackerjack's betterleaks hook scans the working tree but deliberately does not auto-load target-repo config, so run the full gate with `BETTERLEAKS_CONFIG="$PWD/.betterleaks.toml" crackerjack run -v` — `.envrc` exports it for direnv shells, and `mahavishnu quality check` defaults it from the nearest `.betterleaks.toml`. The file extends the default rules with path/regex allowlists for docs, tests, runtime state and placeholder credentials), `bandit -r mahavishnu/`, and `pip-audit` (project-local ignore list in `pyproject.toml`). Bandit's B608 is deliberately not skipped — a hard-coded SQL string still needs a manual read.
- The security suite is `tests/security/` (191 tests collected): SQL injection, path traversal, XSS, auth bypass, webhook signatures, input validation, audit logging.

### Privacy

- Sensitivity is a typed classification, not a convention: ADR 020 defines it as "the approved privacy/scope classification carried by the mcp-common profile and enforced by every consumer".
- Correction and deletion are first-class (`docs/adr/020-bodai-ecosystem-memory-architecture.md`, section 8): the owner emits an authenticated tombstone carrying source identity, content hash, reason/scope, and the supersession or deletion relation; projections acknowledge `applied`, `already_absent`, `deferred`, or `rejected`, and a deferred target keeps the operation open.
- Backups and legal-retention exceptions are reported explicitly — no component may report global deletion while a required target is still pending.

<!-- CRACKERJACK_START -->

## Crackerjack Integration

Mahavishnu uses Crackerjack for repo-wide quality gates and can consume Crackerjack MCP capabilities when the server is connected.

### Recommended Workflow

```bash
crackerjack run
pytest -m "not slow"
pytest --cov=mahavishnu --cov-report=html
```

Use the dedicated command sections above for Ruff, type checking, security, and MCP server smoke tests. Avoid duplicating those checks in ad hoc shell scripts.

### MCP-Aware Usage

When Crackerjack MCP is available, prefer using it for quality status, job tracking, and skill discovery instead of re-implementing local wrappers. See the Crackerjack repo docs for current MCP tool names and workflow details.

### Mahavishnu Orchestration Mode

When a request spans multiple repositories or needs concurrent execution:

1. Resolve target repos from the configured repository catalog.
2. Route via Mahavishnu pool/workflow tools instead of manual per-repo shell loops.
3. Use `least_loaded` as the default selector unless the user requests another strategy.
4. Emit workflow and repository status updates for downstream repos when coordination is involved.
5. Report engine choice and execution outcome in the final response.

Default command sequence:

1. `mahavishnu metrics engines --source auto --output table`
2. `mahavishnu pool route --prompt "<task>" --selector least_loaded`
3. If workflow semantics are needed, use workflow-triggering tools instead of ad hoc loops.

## Crackerjack-Compliant Code

> **Hard limits and tool config live in `pyproject.toml`** (Ruff, ty, pyright, pytest, bandit, complexipy). The `crackerjack-compliant-code` skill is the full procedural reference — load it when implementing a feature. This section captures project **conventions that aren't obvious from the config** plus known enforcement gaps.

### Conventions (project-level, not all in config)

- **`from __future__ import annotations`** as the first non-comment line of every source file. Place after any module docstring.
- **Imports sorted within each section** (stdlib → third-party → first-party, with `force-sort-within-sections = true` and `known-first-party = ["mahavishnu"]`).
- **Modern syntax**: `X | None` (not `Optional[X]`), `list[str]` (not `List[str]`), `pathlib.Path` for filesystem paths (not `os.path`). Target Python 3.14.
- **Function arguments with default `None`** must be typed `X | None = None`. `def f(x: int = None)` is an implicit Optional and fails the type check.
- **No `assert` in production code** (`mahavishnu/**`). Use the `mahavishnu/core/errors.py` exception hierarchy. Reported by bandit B101 when `bandit -r mahavishnu/` is run; the Crackerjack gate does not run bandit.
- **No `Any` in tool inputs or orchestration state.** Use `TYPE_CHECKING` and a typed protocol to escape. **Enforcement gap**: the type checkers do not enforce the whole rule; review `Any` by hand.
- **In `except` blocks, use `logger.exception(...)`**, never `logger.error(..., exc_info=True)`.
- **All I/O in the orchestration layer is async.** No blocking calls (`time.sleep`, `requests`, sync file I/O) inside async functions — use `httpx`, `aiofiles`, or `loop.run_in_executor`. Sync code only at worker boundaries and CLI entry points.
- **Never `print()` in library code — use a logger.** Two flavors are in use:
  - `logging.getLogger(__name__)` — house style in `mahavishnu/core/`. The codebase calls this the "oneiric.logging style".
  - `oneiric.core.logging.get_logger(__name__)` — the structlog-backed Oneiric logger, used in a minority of modules. There is **no** `oneiric.logging` module: that phrase is a style name, not an import path.
  - **Follow the surrounding module** — the two are not interchangeable at the call site. `logger.info("msg", key="value")` is the structlog spelling; on a stdlib logger it raises `TypeError: Logger._log() got an unexpected keyword argument 'key'`, and the stdlib root is set to INFO by `bootstrap.configure_logging`, so that is the default outcome. At root WARNING the same call is accepted and silently logs nothing instead, because `Logger.info` short-circuits on `isEnabledFor(INFO)` before reaching `_log`.
  - The `extra={"key": value}` spelling lands the field in a different place per flavor: stdlib puts it flat in `record.__dict__`, structlog nests it as `entry["extra"]["key"]` — the form the structlog modules here read. Code that must accept both uses `payload.get("extra", payload)`.
- **Remove unused imports and dead code immediately** (Ruff F401 / UP).

### Test conventions

- **Use the project pytest markers** (don't invent new ones). The declared set is listed under [Testing & Quality → Pytest](#pytest).
- **Async tests** don't need `@pytest.mark.asyncio` — `asyncio_mode = "auto"`.
- **Per-test timeout: 300 s ceiling, not target.** Any test >10 s should be `@pytest.mark.slow` and skipped with `-m "not slow"` for fast feedback.
- **The `tests.*` namespace has relaxed typing**, but the conventions above (imports, `__future__`, `pathlib`) still apply. Asserts are idiomatic in tests.

### Hard limits (set in `pyproject.toml`; the gate fails on breach)

| Limit | Value | Config key |
|---|---|---|
| Line length | 88 chars | `[tool.ruff] line-length` |
| Function args | 10 (excludes `self`, `cls`, `*args`, `**kwargs`) | `[tool.ruff.lint.pylint] max-args` |
| Branches | 15 | `[tool.ruff.lint.pylint] max-branches` |
| Returns | 6 | `[tool.ruff.lint.pylint] max-returns` |
| Statements | 55 ceiling — practical target 30 | `[tool.ruff.lint.pylint] max-statements` |
| Coverage | 88% floor (89% claim) | `[tool.pytest] addopts --cov-fail-under` |

If the gate is passing but this table disagrees, trust the gate. A sync test (analogous to `tests/unit/test_task_router.py::TestRoutingCoverage`) is worth adding to pin them.

### Lint configuration (Ruff)

- **Active**: `I`, `N`, `UP`, `B`, `C4`, `SIM`, `TCH`, plus the `P` pylint subset for hard limits.
- **Ignored (gate won't catch)**: `B904`, `N806`, `E402`, `SIM102`, `SIM105`, `SIM108`. You may still fix these in new code; do not churn existing code to address them.
- **Per-file-ignore** (configured in `pyproject.toml` `[tool.ruff.lint.per-file-ignores]`):
  - `B008` in `mahavishnu/**/*cli*.py` AND `mahavishnu/cli/**/*.py` (two patterns overlap; both are intentional). Typer idiom: `typer.Option(...)` in default args.
  - `.claude/skills/tools/**/*.py` → `B008` only. Skill scripts use Typer defaults.
  - `tests/property/**/*.py` → `ALL`. Reference planned-but-never-implemented modules (`mahavishnu.learning.database.*` etc.). Pure noise until the tests are completed or removed.
  - `tests/unit/test_core/test_validators_comprehensive.py` → `ALL`. It self-skips at module load via `pytest.skip(..., allow_module_level=True)`.
  - `tests/conftest.py` → `F401`. Uses `try/except ImportError` to re-export fixture symbols for global pytest availability.
  - `tests/**/*.py` → `B017, B007, E741, N801, N802, N803, N814, N818, SIM116, SIM117`. Stylistic test smells (capitalized fixtures, broad-blind `pytest.raises(Exception)`, nested `with`, etc.); enforced for `mahavishnu/` production code.
  - `scripts/**`, `monitoring/**`, `examples/**`, `migrations/**` → stylistic rules (`B007, B008, E741, F401, F841, I001, SIM108, SIM116, SIM117, TC003`, with rule selection tailored per path). Tooling/admin paths — not production.
  - Update this section whenever a new per-file-ignore is added.

### Type checker configuration

- **`ty` is the fleet's type checker.** `[tool.ty]` is present in 4 of the 6 core
  repos (mahavishnu, akosha, session-buddy, oneiric; absent from crackerjack and
  mcp-common). This repo configures it in `pyproject.toml` `[tool.ty]`, and the
  Crackerjack gate enforces it through the diagnostic-count ratchet
  (`[tool.crackerjack] ty_max_errors_prod = 0` — the next production diagnostic
  fails the gate; `ty_max_errors_test` is advisory).
- **Mypy is gone.** The dependency was dropped fleet-wide and this repo's
  `pyproject.toml` has no `[tool.mypy]` table (only a leftover
  `[[tool.mypy.overrides]]` block). Do not add mypy syntax — suppress with
  `# ty: ignore[<code>]`.
- **Pyright** is still configured (`[tool.pyright]`, `typeCheckingMode = "strict"`
  with `reportMissingTypeStubs` downgraded to warning) and is present in 5 of the
  6 core repos (absent from oneiric).

### Known enforcement gaps

- "No Any" is only partially enforced; review by hand.
- Bandit does not scan test files — review auth, deserialization, and shell calls in tests by hand.

<!-- CRACKERJACK_END -->

## Oneiric action kits

Before writing common primitives (HMAC, token gen, schema validation,
retries, redaction, HTTP probing, serialization, compression, hashing,
data transforms), check `oneiric.actions` — catalog lives at
`oneiric/docs/action-kits.md` in the oneiric project. Discovery hint:
`docs/decisions/promote-oneiric-action-kits.md`.

<!-- atlas:start -->

## Test on screen with Atlas

This Mac has Atlas: a hidden second macOS login (the helper) where you can run
and test apps without touching my desktop, windows, keyboard or mouse.

- When a change affects anything on screen (a window, dialog, menu, the menu
  bar, how an app behaves), test it in the helper before saying it works.
- If the atlas skill is loaded, follow it. Otherwise run `atlas agent-guide`
  once per session and follow it; `atlas agent-guide --commands` lists every
  command. Start with `atlas doctor && atlas windows`; if it is not ready, run
  the Atlas commands it suggests, and tell me only what needs me.
- Build, then `atlas open path/to/App.app` and `atlas wait --app NAME`. Check
  the change with `atlas elements --app NAME` and
  `atlas screenshot --app NAME`, show me the screenshots, and
  `atlas close --app NAME` for each app you opened when you are done.
- If the app needs my settings or files, copy only those into the helper
  yourself with `atlas environment`. When you are done, run `atlas cleanup`,
  then `atlas cleanup --apply`, to roll the copies back. Never ask me to copy
  anything.
- Never test on my own desktop and never change privacy permissions. If an
  action's outcome is unknown, never repeat it: take a screenshot, run
  `atlas restart` only if that action was yours, look again, and tell me.

<!-- atlas:end -->
