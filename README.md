# Mahavishnu Orchestrate

[![Code style: crackerjack](https://img.shields.io/badge/code%20style-crackerjack-000042)](https://github.com/lesleslie/crackerjack)
[![Runtime: oneiric](https://img.shields.io/badge/runtime-oneiric-6e5494)](https://github.com/lesleslie/oneiric)
[![Framework: FastMCP](https://img.shields.io/badge/framework-FastMCP-0ea5e9)](https://github.com/jlowin/fastmcp)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)
[![Python: 3.14+](https://img.shields.io/badge/python-3.14%2B-green)](https://www.python.org/downloads/)

> **Etymology**: From Sanskrit *maha* (great) + *Vishnu* (the preserver in Hindu trinity)

**Mahavishnu** is a multi-repo, multi-engine, async-first orchestration system for coordinating work across many repositories, MCP services, and AI-capable backends. It enables workflow routing, cross-repository coordination, operational tooling, and headless worker orchestration.

## Bodai Ecosystem Role

Mahavishnu is the **orchestrator** of the [Bodai ecosystem](https://github.com/lesleslie/bodai) — it coordinates work across the other components: routing tasks through worker pools, sweeping workflows across multiple Bodai repos, and managing the lifecycle of ecosystem services (Akosha, Session-Buddy, Crackerjack, Oneiric).

Standalone, Mahavishnu is a general-purpose multi-repo orchestration system — useful for any team that needs to coordinate workflows, tools, and AI-capable backends across many repositories. See [bodai/docs](https://github.com/lesleslie/bodai) for the full integration story.

## Quality & CI

Crackerjack is the standard quality-control and CI/CD gate for this project. Prefer Crackerjack-aligned local validation before relying on narrower repo-only checks.

## Capabilities

### Implemented and actively used

- **Multi-repo orchestration** - Coordinate workflows across multiple repositories and services
- **MCP server surface** - FastMCP-based server exposing orchestration, coordination, and operational tools
- **Cross-repository coordination** - Track issues, todos, dependencies, and status across multiple repositories
- **Repository messaging** - Async message passing between repositories for event-driven coordination
- **Headless worker orchestration** - Execute tasks in parallel using terminal-based and adapter-backed workers
- **Goal-driven teams** - Create multi-agent teams from natural-language goals
- **OpenTelemetry ingestion and search** - Ingest traces and search them semantically
- **Role-based organization and routing** - Classify repos and route work by role and task type
- **Jot inbox and workflow dispatch** - Capture, search, defer, and dispatch durable jots
- **Plan index and agent surfaces** - Inspect plan index and registered specialist agents

## Orchestrator Landscape

This is the short version of where each system fits. It is not a scorecard.

Legend:

- `shipped` = already implemented in Bodai or Mahavishnu today
- `external` = comparison-only reference from another project

| System | Primary role | Boundary in Bodai | Status | Use when |
|--------|--------------|-------------------|--------|----------|
| Hermes Agent | End-user agent runtime | External reference; borrow UX/runtime patterns selectively | external | You want a user-facing assistant/runtime first |
| OpenClaw | Channel-aware gateway/runtime | Shipped delivery integration; not the canonical control plane | shipped | You need message delivery, handoffs, or channel operations |
| Mahavishnu | Control plane / orchestrator | Canonical internal control plane | shipped | You want to orchestrate work across many Bodai repos and services |
| Agno | Interactive agent engine | Canonical runtime adapter behind Mahavishnu | shipped | You want an embedded agent runtime inside your own system |
| Prefect | Durable workflow engine | Canonical workflow engine | shipped | You need reliable batch or scheduled automation |
| Hatchet | Durable workflow engine | Optional durable workflow adapter behind Mahavishnu | shipped | You need event-driven agent loops or a Prefect alternative |
| LlamaIndex | Retrieval / knowledge engine | Canonical retrieval engine | shipped | You need knowledge-grounded responses or RAG |

Hatchet is disabled by default and requires the optional `hatchet` dependency
group plus `HATCHET_CLIENT_TOKEN` when enabled.

Practical guidance:

- Use **Hermes** if the product is the assistant itself.
- Use **OpenClaw** if the product is channel-aware delivery or communications.
- Use **Mahavishnu** if the product is cross-repo orchestration and control.
- Use **Agno** if the product needs an agent loop inside a system you already own.
- Use **Prefect** if the product needs dependable workflows, schedules, and retries.
- Use **Hatchet** if the product needs durable event-driven workflows or agent loops.
- Use **LlamaIndex** if the product needs a retrieval and knowledge plane.

### Symbiotic usage

Hermes and OpenClaw can complement Mahavishnu instead of competing with it.

- **Hermes in front of Mahavishnu**: use Hermes as the user-facing assistant runtime for chat, voice, and interactive task intake, then hand orchestration, policy, and long-lived state to Mahavishnu.
- **OpenClaw in front of Mahavishnu**: use OpenClaw as a channel-aware delivery layer for handoffs, notifications, and message routing, then let Mahavishnu decide what should happen next.
- **Mahavishnu in the middle**: keep it as the control plane that owns routing, approvals, workflow state, and ecosystem coordination.

That gives the system a clean split:

- Hermes and OpenClaw handle entry points and delivery
- Mahavishnu handles orchestration and policy
- Agno, Prefect, Hatchet, and LlamaIndex handle specialized execution backends

### Learning and skills

Mahavishnu includes an opt-in, review-gated learning pipeline that turns
recurring execution patterns into governed skill proposals:

1. **Observe** - Collect task outcomes and execution evidence from Session-Buddy.
2. **Store** - Persist evidence for later retrieval and analysis.
3. **Retrieve** - Use Akosha and Session-Buddy to find related goals, repositories, and prior evidence.
4. **Synthesize** - Cluster recurring patterns and produce sanitized `SkillDraft` artifacts.
5. **Review** - Run metadata, trigger-condition, security, and optional Crackerjack quality checks.
6. **Promote** - Human-approved drafts can be activated, deprecated, or rolled back through the skill governance registry.

The pipeline is disabled by default; enable it with `learning.enabled: true` or
`MAHAVISHNU_LEARNING__ENABLED=true`. It never auto-activates a skill: automated
checks can approve a draft for review, but activation still requires an explicit
human approval under the governance policy.

Operators can inspect and trigger the pipeline through the learning MCP tools:
`get_pipeline_status`, `list_evidence`, `trigger_synthesis`,
`list_pending_drafts`, and `get_promotion_history`. The TUI also exposes a
skill-draft review screen. See the [MCP Tools Reference](docs/mcp/MCP_TOOLS_REFERENCE.md)
for the tool contracts.

## Quick Links

- [Getting Started Guide](docs/GETTING_STARTED.md)
- [CLI Reference](docs/CLI_REFERENCE.md)
- [MCP Tools Reference](docs/mcp/MCP_TOOLS_REFERENCE.md)
- [Architecture Documentation](docs/architecture/ARCHITECTURE.md)
- [Visual Guide](docs/VISUAL_GUIDE.md)
- Workflow Diagrams
- [Pool Architecture](docs/pools/POOL_ARCHITECTURE.md)
- Goal-Driven Teams
- [Admin Shell Guide](docs/ADMIN_SHELL.md)

## Table of Contents

- [Architecture](#architecture)
- [Installation](#installation)
- [Quick Start](#quick-start)
- [Core Concepts](#core-concepts)
- [Goal-Driven Teams](#goal-driven-teams)
- [MCP Tools](#mcp-tools)
- [Configuration](#configuration)
- [Development](#development)
- [Documentation](#documentation)
- [Contributing](#contributing)
- [License](#license)

## Architecture

Mahavishnu follows a modular, async-first architecture with these core components:

```
+-----------------------------------------------------------------+
|                         Mahavishnu                              |
+-----------------------------------------------------------------+
|  +-------------+  +--------------+  +--------------------+      |
|  |    CLI      |  | MCP Server   |  |    Admin Shell     |      |
|  |  (Typer)    |  |  (FastMCP)   |  |   (IPython)        |      |
|  +------+------+  +------+-------+  +---------+----------+      |
|         |                |                    |                 |
|         +----------------+--------------------+                 |
|                           |                                     |
|         +-----------------+------------------+                  |
|         |      MahavishnuApp (Core)          |                 |
|         |  - Config (Oneiric patterns)       |                 |
|         |  - Adapter Manager                 |                 |
|         |  - Pool Manager                    |                 |
|         |  - Worker Manager                  |                 |
|         +-----------------+------------------+                  |
|                           |                                     |
|  +------------------------+-----------------------------+      |
|  |                        |                             |      |
|  v                        v                             v      |
| +----------+         +----------+                +---------+   |
| |  Pools   |         | Workers  |                |Coord    |   |
| | - Local  |         | - Claude |                |- Issues |   |
| | - Deleg  |         | - MiniMax|                |- Todos  |   |
| | - Pi     |         | - Session-Buddy          |- Deps   |   |
| | - RunPod |         | - OpenClaw               |-Messages|   |
| +----------+         +----------+                +---------+   |
|                                                                |
|  +-------------------------------------------------------+     |
|  |              Adapters (Pluggable)                     |     |
|  |  +----------+  +----------+  +----------------+       |     |
|  |  |LlamaIndex|  | Prefect  |  |     Agno       |       |     |
|  |  |  (RAG)   |  |(Flows)   |  |  (Agents)     |       |     |
|  |  +----------+  +----------+  +----------------+       |     |
|  +-------------------------------------------------------+     |
+-----------------------------------------------------------------+
```

### Core Components

**Adapter Architecture**

- Async base adapter interface for orchestration engines
- Pluggable adapters for LlamaIndex (RAG), Prefect (flows), Agno (agents), Hatchet (durable workflows)
- Easy to add new orchestration backends

**Configuration System**

- Oneiric-based layered configuration (defaults -> YAML -> env vars)
- Type-safe Pydantic models with validation
- Environment variable overrides via `MAHAVISHNU_{GROUP}__{FIELD}`

**Pool Management**

- Multi-pool orchestration across local, delegated, and cloud workers
- Auto-routing strategies: round_robin, least_loaded, random, affinity
- Memory aggregation across pools with cross-pool search

**Error Handling**

- Custom exception hierarchy with circuit breaker patterns
- Structured error context with `message`, `details`, and `to_dict()`
- Retry logic with exponential backoff

## Installation

### Prerequisites

- macOS or Linux
- Python 3.14 or later
- uv (recommended) or pip
- git

### Install Mahavishnu

```bash
# Clone the repository
git clone https://github.com/lesleslie/mahavishnu.git
cd mahavishnu

# Install the package and development dependency group
uv sync --group dev

# Verify installation
uv run mahavishnu --help
```

See [Getting Started Guide](docs/GETTING_STARTED.md) for detailed installation instructions.

## Quick Start

### 1. Configure Repositories

Edit `settings/ecosystem.yaml` to define your repositories. This is the
canonical repository manifest, and the only one:

```yaml
repos:
  - name: "my-project"
    package: "my_project"
    path: "/path/to/my-project"
    nickname: "myproj"
    role: "app"
    tags: ["backend", "python"]
    description: "My backend application"
    mcp: "native"
```

### 2. Configure Mahavishnu

Edit `settings/mahavishnu.yaml`:

```yaml
server_name: "Mahavishnu Orchestrator"
log_level: INFO
repos_path: settings/ecosystem.yaml

# Pool management
pools:
  enabled: true
  default_type: "mahavishnu"
  routing_strategy: "least_loaded"

# Worker orchestration
workers:
  enabled: true
  max_concurrent: 10
  default_type: "terminal-claude"

# Quality control
qc:
  enabled: true
  min_score: 80
```

### 3. List Repositories

```bash
# List all repositories
mahavishnu list-repos

# Filter by tag
mahavishnu list-repos --tag python

# Filter by role
mahavishnu list-repos --role orchestrator

# Show role details
mahavishnu show-role orchestrator
```

### 4. Start MCP Server

```bash
mahavishnu mcp start
```

The CLI starts the MCP server on `http://127.0.0.1:8680` by default. The lower-level `FastMCPServer.start()` API defaults to port 3000 unless a port is supplied. The server's tool surface is built from 176 tools: 27 inline core tools plus 148 profile-gated tools (and the always-on `discover_tools` meta-tool) across 40 profile groups. Tool exposure is controlled by `MAHAVISHNU_TOOL_PROFILE`: `full` (default), `standard`, or `minimal`.

### 5. Use Admin Shell

```bash
mahavishnu shell
```

Interactive shell commands:

- `ps()` - Show all workflows
- `top()` - Show active workflows with progress
- `errors(n=10)` - Show recent errors
- `%repos` - List repositories

### 6. Live Monitor TUI

```bash
mahavishnu monitor watch
```

Opens a Textual TUI showing mahavishnu's pools and workers. Refreshes
every 5 seconds; press `r` to refresh immediately and `q` to quit.

When `textual` is not installed, the command falls back to a one-shot
Rich status block (same data, no live refresh):

```text
📊 Mahavishnu System Status
  workflows_active:   0
  workflows_completed: 0
  pools_active:       0
  workers_running:    0
  adapter_health:     unknown
```

The `monitor watch` surface is **mahavishnu-internal** (pools + workers).
It complements `bodai dashboard`, which is the **cross-component
aggregator** (every registered Bodai component). See the TUI contract
decision doc at
[`docs/decisions/2026-08-25-bodai-tui-contract.md`](docs/decisions/2026-08-25-bodai-tui-contract.md)
for the per-component vs cross-component split.

For more workflows, see the [Getting Started Guide](docs/GETTING_STARTED.md).

## Core Concepts

### Async Orchestration Flow

A typical async orchestration path looks like this:

1. Load repositories from `settings/ecosystem.yaml`.
2. Classify task intent and select an engine and worker strategy.
3. Route execution to the best pool (`least_loaded`, `round_robin`, `random`, or `affinity`).
4. Execute concurrently on workers (or delegated pools) with async task handling.
5. Emit coordination and repository-messaging events for downstream repos and services.
6. Observe health and status, then apply retries/backoff where configured.

Minimal example (Python):

```python
from mahavishnu.core.app import MahavishnuApp

app = MahavishnuApp()
await app.initialize()

result = await app.pool_manager.route_task(
    prompt="Run quality checks on tagged backend repos",
    strategy="least_loaded",
)
print(result)
```

### Repository Roles

Mahavishnu uses a role-based taxonomy to organize repositories:

| Role | Description | Capabilities |
|------|-------------|--------------|
| **orchestrator** | Coordinates workflows | sweep, schedule, monitor, route |
| **resolver** | Resolves components | resolve, activate, swap, explain |
| **manager** | Manages state | capture, search, restore, track |
| **inspector** | Validates quality | test, lint, scan, report |
| **builder** | Builds applications | render, route, authenticate |
| **tool** | MCP integrations | connect, expose, integrate |

### Pool Types

**MahavishnuPool** (Direct Management)

- Low-latency local worker execution
- Dynamic scaling (min_workers to max_workers)
- Use for: local development, debugging, CI/CD

**SessionBuddyPool** (Delegated)

- Delegates to Session-Buddy instances (3 workers each)
- Remote execution via MCP protocol
- Use for: distributed workloads, multi-server deployments

**PiPool** (Pi coding-agent)

- Runs the Pi coding agent through its JSON-RPC subprocess interface
- Fixed at one worker per pool; spawn additional pools for more capacity
- Requires the Pi runtime configuration and is disabled by default

**RunPodPool** (GPU Cloud)

- Serverless GPU execution via RunPod Flash API
- Register with `pool_type="runpod"`, requires `RUNPOD_API_KEY`
- Disabled by default; enable the RunPod pool in local configuration before spawning it
- Subclass `RunPodPool` and override `_build_endpoint()` for a concrete GPU handler (`GpuHandlerPool`)
- Use for: vision and ML inference workloads

### Worker Types

All workers implement the `BaseWorker` contract. After the row review of 2026-12-15
the registry holds four worker types:

- **`terminal-claude`** - Claude Code CLI, run one-shot as a shell worker by `ShellWorker` (`mahavishnu/workers/shell_backend.py`). The default worker type, and the merge-review worker until the Pax-beside-Claude pilot ends.
- **`terminal-pax`** - Pax one-shot CLI with an explicitly selected model, run as a shell worker by `ShellWorker`. Opt-in: it needs the `pydantic-ai-pax` tool, and the operator sets `MAHAVISHNU_PAX_HOME` (the isolated Pax profile root) and `MAHAVISHNU_PAX_DATABASE` (the settings database inside it); Mahavishnu derives `MAHAVISHNU_PAX_MODEL` and `MAHAVISHNU_PAX_EXECUTABLE` itself. The worker runs under the profile root as its `XDG_CONFIG_HOME`, so its plugins and MCP servers are its own rather than the operator's, and the profile must carry `scripts/pax/mahavishnu_worker_policy.py` or the worker refuses to launch. Landed with Task 17 on 2026-12-16.
- **`terminal-crow`** - crow-cli ACP agent. An HTTP-ACP worker with no shell command: the worker class (`mahavishnu/workers/acp_backend.py`) launches `crow-cli acp --http`, opens a session and exchanges prompts with it. Repaired on 2026-12-16, and still not pool-capable -- the pool layer routes the shell rows and `shepherd`.
- **`shepherd`** - the isolated worker (`mahavishnu/workers/shepherd_backend.py`, OS-level syscall-jail, fail-closed), and the default worker substrate for pools.

The 39 rows retired by that review — the other `terminal-*` CLIs, shells and REPLs, the container and gateway rows, and the `application-*` catalogue entries — are no longer in the registry; see `docs/decisions/2026-12-14-pax-only-worker-surfaces.md`. The `application-*` rows only named MCP servers, which are host-configured and unaffected.

Use `mahavishnu workers list-types --all` to inspect the complete registry and
`mahavishnu workers list-types --ready --explain` to see which types are ready
in the current environment.

Worker selection policy:

- See [Worker Classification Policy](docs/policies/WORKER_CLASSIFICATION_POLICY.md) for the rule set that decides terminal vs gateway vs external reference.

### Routing Notes

- No gateway worker is registered: the `gateway-openclaw` row was retired by the row review of 2026-12-15. Communication-style tasks such as notifications, handoffs, replies, inbox triage, and channel delivery run on the same workers as everything else — `terminal-claude`, or `shepherd` on a pool that uses the default.
- Coding tasks run on `terminal-claude` or the configured cloud provider. OpenClaw remains an external delivery service (see the ecosystem table above), reached through its own webhooks rather than a Mahavishnu worker type.

### Worker Availability and Optional Backends

Inspect worker availability and capability readiness with:

```bash
# List every registered worker type
uv run mahavishnu workers list-types --all

# Show only workers currently ready to route
uv run mahavishnu workers list-types --ready --explain
```

Optional runtime groups are installed with PEP 735 dependency groups, not project extras:

```bash
uv sync --group ai        # Pydantic AI adapter
uv sync --group shepherd  # Shepherd worker backend
```

The `gpu` group is empty since 2026-10-24 (the RunPod SDK moved out of the
project), so operators who want the RunPod provider install it directly:

```bash
uv pip install "runpod>=2.0.0rc1"
```

External worker CLIs must still be installed separately and available on `PATH`.

Structured output note:

- `terminal-claude` runs `claude -p --output-format stream-json` and completes on the `__MAHAVISHNU_DONE__` marker the shell prints when the CLI exits.

## Goal-Driven Teams

Create intelligent multi-agent teams from natural language goals. The `GoalDrivenTeamFactory` converts your task description into a fully-configured team with appropriate agents, roles, and collaboration modes.

```python
from mahavishnu.engines.goal_team_factory import GoalDrivenTeamFactory

# Create factory
factory = GoalDrivenTeamFactory()

# Parse a natural language goal
parsed = await factory.parse_goal("Review this code for security vulnerabilities")
# -> intent: "review", skills: ["security", "quality"], confidence: 0.85

# Create team configuration
team_config = await factory.create_team_from_goal(parsed.raw_goal)
# -> Team with coordinator, security_specialist, quality_specialist
```

### Quick Example

```python
from mahavishnu.engines.agno_adapter import AgnoAdapter
from mahavishnu.core.config import MahavishnuSettings

# Initialize
settings = MahavishnuSettings()
adapter = AgnoAdapter(config=settings)
await adapter.initialize()

# Create team from goal
team_id = await adapter.create_team_from_goal(
    "Review this code for security vulnerabilities"
)

# Run the team
result = await adapter.run_team(team_id, "Analyze the auth module")
```

### CLI Usage

```bash
# Parse a goal to see detected intent and skills
mahavishnu team parse "Build a REST API with authentication"

# Create and run a team from a goal
mahavishnu team create --goal "Review code for security issues" --run
```

See **Goal-Driven Teams Documentation** for complete guide with examples, skill reference, and collaboration modes.

## MCP Tools

Mahavishnu's MCP server is built from **176 tools** (148 profile-gated + 27 inline core + `discover_tools`) across 40 profile-gated groups (see `MAHAVISHNU_TOOL_PROFILE` for gating). The detailed inventory is maintained in the [MCP Tools Reference](docs/mcp/MCP_TOOLS_REFERENCE.md).

### Pool Management (10 tools)

- `pool_spawn` - Spawn new worker pool
- `pool_execute` - Execute task on specific pool
- `pool_route_execute` - Auto-route to best pool
- `pool_list` - List all active pools
- `pool_monitor` - Monitor pool metrics
- `pool_scale` - Scale pool worker count
- `pool_close` - Close specific pool
- `pool_close_all` - Close all pools
- `pool_health` - Get health status
- `pool_search_memory` - Search memory across pools

### Worker Orchestration (8 tools)

- `worker_spawn` - Spawn worker instances
- `worker_execute` - Execute task on worker
- `worker_execute_batch` - Execute on multiple workers
- `worker_list` - List all workers
- `worker_monitor` - Monitor worker status
- `worker_collect_results` - Collect worker results
- `worker_close` - Close specific worker
- `worker_close_all` - Close all workers

### Coordination

Cross-repo issues, todos, plans, and dependencies live in the `coordination:`
block of `settings/ecosystem.yaml` and are driven by the CLI:

```bash
mahavishnu coord create-issue --title "..." --description "..." --repos mahavishnu
mahavishnu coord blocking mahavishnu
mahavishnu coord list-issues --repo mahavishnu
```

There is **no MCP tool surface** for coordination. The `coord_*` MCP module
was deleted on 2026-11-12: it was never registered, so none of its 15 tools
were ever callable. See `docs/CLI_REFERENCE.md` § Coordination for the full
command list.

### Repository Messaging (7 tools)

- `send_repository_message` - Send message between repos
- `broadcast_repository_message` - Broadcast to multiple repos
- `get_repository_messages` - Get messages for repo
- `acknowledge_repository_message` - Acknowledge message
- `notify_repository_changes` - Notify about changes
- `notify_workflow_status` - Notify about workflow status
- `send_quality_alert` - Send quality alert

### OpenTelemetry (4 tools)

- `ingest_otel_traces` - Ingest OTel traces
- `search_otel_traces` - Semantic search traces
- `get_otel_trace` - Get trace by ID
- `otel_ingester_stats` - Get ingester stats

### Session Buddy (7 tools)

- `index_code_graph` - Legacy shim for code indexing; prefer `code_index.index_repo`
- `get_function_context` - Get function context
- `find_related_code` - Legacy shim; prefer `treesitter_tools`
- `index_documentation` - Legacy shim for documentation indexing; prefer `code_index.index_repo`
- `search_documentation` - Legacy shim; prefer `search_tools.hybrid_search`
- `send_project_message` - Send project message
- `list_project_messages` - List project messages

See [MCP Tools Reference](docs/mcp/MCP_TOOLS_REFERENCE.md) for complete documentation with examples.

## Configuration

Mahavishnu uses a layered configuration system:

1. Default values in Pydantic models
2. `settings/mahavishnu.yaml` (committed to git)
3. `settings/local.yaml` (gitignored, local overrides)
4. `$XDG_CONFIG_HOME/mahavishnu/config.yaml` (user configuration)
5. `$XDG_CONFIG_HOME/mahavishnu/local.yaml` (user-local overrides)
6. Environment variables: `MAHAVISHNU_{GROUP}__{FIELD}`

Oneiric uses `~/.config` when `XDG_CONFIG_HOME` is not set, so the default
user configuration locations are `~/.config/mahavishnu/config.yaml` and
`~/.config/mahavishnu/local.yaml`. User-level files override the repository
configuration; environment variables have higher priority than all layered
files. An explicit `MAHAVISHNU_CONFIG` path takes precedence over these
layers.

### Environment Variables

```bash
# Authentication
export MAHAVISHNU_AUTH__SECRET="your-32-character-secret"

# Primary LLM provider (MiniMax — OpenAI-compatible)
export MINIMAX_API_KEY="your-minimax-api-key"
export MINIMAX_BASE_URL="https://api.minimax.io/v1"  # optional override

# RunPod GPU pool (optional)
export RUNPOD_API_KEY="your-runpod-api-key"

# Hatchet durable workflow engine (optional)
export HATCHET_CLIENT_TOKEN="your-hatchet-client-token"

# Pool configuration
export MAHAVISHNU_POOLS__ENABLED="true"
export MAHAVISHNU_POOLS__DEFAULT_TYPE="mahavishnu"

# MCP tool surface (full | standard | minimal)
export MAHAVISHNU_TOOL_PROFILE="full"

# OTel storage
export MAHAVISHNU_OTEL_STORAGE__CONNECTION_STRING="postgresql://..."

# Cross-project auth
export MAHAVISHNU_CROSS_PROJECT_AUTH_SECRET="shared-secret"
```

### Key Configuration Sections

```yaml
# Pool management
pools:
  enabled: true
  default_type: "mahavishnu"
  routing_strategy: "least_loaded"  # round_robin, least_loaded, random, affinity
  memory_aggregation_enabled: true

# Worker orchestration
workers:
  enabled: true
  max_concurrent: 10
  default_type: "terminal-claude"

# OpenTelemetry trace storage
otel_storage:
  enabled: false  # Set to true to enable PostgreSQL + pgvector
  connection_string: ""  # Set via environment variable
  embedding_model: "all-MiniLM-L6-v2"

# OpenTelemetry ingester (DuckDB)
otel_ingester:
  enabled: false  # Set to true for zero-dependency OTel storage
  hot_store_path: ":memory:"  # Use file path for persistence
```

## Development

### Running Tests

```bash
# Run the test suite through the ecosystem quality gate
crackerjack run --run-tests

# Run with verbose progress
crackerjack run --run-tests --verbose

# Preview the validation workflow without applying fixes
crackerjack run --run-tests --dry-run
```

### Code Quality

```bash
# Run the repository quality gates
crackerjack run

# Run quality gates with verbose progress
crackerjack run --verbose
```

Crackerjack is the **CI/quality gate runner** for this project and the authoritative source of validation results.

### Project Structure

```
mahavishnu/
+-- mahavishnu/
|   +-- core/           # Core application logic
|   |   +-- app.py      # MahavishnuApp main class
|   |   +-- config.py   # Configuration models
|   |   +-- adapters/   # Adapter implementations
|   +-- engines/        # Engine implementations
|   |   +-- agno_adapter.py       # Agno multi-agent adapter
|   |   +-- goal_team_factory.py  # Goal-driven team creation
|   |   +-- agno_teams/           # Team configuration and management
|   |   +-- agno_tools/           # Native Agno tools
|   +-- mcp/            # MCP server, tools, agents, and profiles
|   |   +-- server_core.py
|   |   +-- tools/      # MCP tool implementations
|   |   +-- agents/     # Registered specialist agents
|   +-- pools/          # Pool management
|   +-- workers/        # Worker orchestration
|   +-- cli/            # Typer subcommands (teams, jots, plans, monitoring, etc.)
|   +-- jot/            # Durable Jot inbox and workflow dispatch
|   +-- plan_index/     # Plan index (active plans registry)
|   +-- _main_cli.py    # CLI entrypoint
+-- tests/              # Test suite
+-- docs/               # Documentation
+-- examples/           # Example scripts
|   +-- goal_driven_team_tutorial.py  # Goal-driven teams tutorial
+-- settings/           # Configuration files
    +-- mahavishnu.yaml
    +-- ecosystem.yaml
```

## Documentation

- **[Getting Started](docs/GETTING_STARTED.md)** - Installation and first steps
- **[MCP Tools Reference](docs/mcp/MCP_TOOLS_REFERENCE.md)** - Complete API documentation
- **[Architecture](docs/architecture/ARCHITECTURE.md)** - System architecture and evolution
- **[Pool Architecture](docs/pools/POOL_ARCHITECTURE.md)** - Multi-pool orchestration details
- **Goal-Driven Teams** - Create teams from natural language goals
- **[Admin Shell Guide](docs/ADMIN_SHELL.md)** - Interactive debugging
- **[Deployment Guide](docs/PRODUCTION_DEPLOYMENT_GUIDE.md)** - Deployment checklist and operational notes
- **[MCP Tools Specification](docs/mcp/MCP_TOOLS_SPECIFICATION.md)** - Detailed tool specs
- **[Codex + Claude Routing Playbook](docs/integrations/CODEX_CLAUDE_ENGINE_ROUTING_PLAYBOOK.md)** - Configure agents to use Mahavishnu engines and multi-repo orchestration consistently
- **Security Checklist** - Security guidelines

### LLM Gateway Docs

- **LLM Inventory** - Current client routing, direct-provider state, and cross-repo LLM callsite inventory
- **Bifrost Reactivation Runbook** - How to bring the dormant local gateway back later
- **Bifrost Gateway Plan (archived 2026-10-14 — see git history for the original)** - Implementation history, milestones, and paused cutover status

## Contributing

We welcome contributions! Please follow these steps:

1. Fork the repository
2. Create a feature branch: `git checkout -b feature/amazing-feature`
3. Make your changes
4. Run validation with [Crackerjack](https://github.com/lesleslie/crackerjack): `crackerjack run --run-tests`
5. Commit your changes: `git commit -m 'Add amazing feature'`
6. Push to branch: `git push origin feature/amazing-feature`
7. Submit a pull request

## License

This project is licensed under the BSD 3-Clause License - see the [LICENSE](LICENSE) file for details.

## Acknowledgments

Mahavishnu is built on the work of the open-source projects and infrastructure
providers below:

- **FastMCP** - MCP server framework
- **Pydantic** - Typed configuration and request validation
- **Typer** - Command-line interface framework
- **OpenTelemetry** - Tracing, metrics, and observability conventions
- **Shepherd** - OS-level syscall isolation for the `shepherd` worker backend
- **RunPod** - Serverless GPU execution backend

______________________________________________________________________

**Made with** :heart: **by the Mahavishnu team**

For questions and support, please open an issue on GitHub.
