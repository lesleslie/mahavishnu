# Mahavishnu Architecture

**Single Source of Truth for Mahavishnu Architecture**

**Last Updated**: 2026-09-09
**Status**: Historical snapshot — architecture sections below describe the legacy adapter-stub narrative (Jan 2026); the current adapter maturity is summarized at the top and superseded by the full implementations in `mahavishnu/engines/*_impl.py`.

> **Document status**
>
> This file contains useful architectural background, but parts of it no longer match the current codebase.
> The historical "LlamaIndex ✅ / Prefect 🟡 / Agno 🟡" adapter summary at the bottom predates the current `*_impl.py` implementations for Prefect, Agno, LlamaIndex, and Hatchet — all four are now production-ready (see **Current adapter status** below).
> For current product posture and top-level capability framing, prefer `README.md`, `CLAUDE.md`, and the code under `mahavishnu/engines/`, `mahavishnu/mcp/`, and `mahavishnu/core/`.

## Current adapter status (verified 2026-09-09)

| Adapter | Status | Implementation |
|---------|--------|----------------|
| **LlamaIndex** | ✅ Production-ready | `mahavishnu/engines/llamaindex_adapter_impl.py` |
| **Prefect** | ✅ Production-ready | `mahavishnu/engines/prefect_adapter_impl.py` |
| **Agno** | ✅ Production-ready | `mahavishnu/engines/agno_adapter_impl.py` |
| **Hatchet** | ✅ Production-ready | `mahavishnu/engines/hatchet_adapter_impl.py` |

> **Note on line counts.** Line counts rot fast; rely on the production-ready status above. For a current measure at any time, run `wc -l mahavishnu/engines/*_impl.py`.

______________________________________________________________________

## Executive Summary

Mahavishnu is the internal control plane for the Bodai ecosystem: a multi-engine orchestration platform for coordinating workflows across Bodai-owned repositories, MCP services, and AI-capable backends.

This document should be read as an architectural reference and historical snapshot, not as the canonical implementation status ledger.

### Historical State Snapshot (2026-01-24)

**Complete**:

- Security hardening (JWT auth, Claude Code + configurable non-default worker/provider support)
- Async base adapter architecture
- FastMCP-based MCP server with terminal management
- Configuration system using Oneiric patterns
- CLI with authentication framework
- Repository management (9 repos configured)
- Test infrastructure (11 test files)
- **LlamaIndex adapter** (348 lines, fully functional with llama-server)

**Stub Implementations**:

- Prefect adapter (143 lines, framework skeleton only)
- Agno adapter (116 lines, framework skeleton only)

**Missing**:

- Actual orchestration logic in Prefect and Agno adapters
- MCP core orchestration tools (terminal tools are complete)
- Production error recovery patterns
- Full observability implementation

______________________________________________________________________

## Persistence Architecture

### MCP State Backend

Mahavishnu persists durable operational state to the MCP substrate (the Bodai ecosystem's ACID object store) via `MCPStateBackend` in `mahavishnu/core/state_backends/mcp.py`.

**Key schema:**

| Key pattern | Content | Writer |
|---|---|---|
| `workflow/v1/{execution_id}` | Workflow lifecycle events (started, completed, failed) | `WorkflowEngine.execute_workflow_with_fallback()` |
| `pool/v1/{pool_id}` | Pool health snapshot (type, worker count, status) | `PoolManager._persist_pool_state()` on spawn/route/close |
| `routing/v1/{task_class}/{timestamp_ms}` | Routing decisions (pool_id, selector, reason) | `PoolManager._persist_routing_decision()` on `route_task()` |
| `approval/v1/{request_id}` | Pending approval records with 24-hour TTL | `ApprovalManager.request_approval()` |

**Degraded-boot mode:** `MCPStateBackend` has an inline circuit breaker (3 consecutive failures → open for 30 s). On startup, `MahavishnuApp.wait_for_dependencies()` recovers last-known workflow and approval state from the MCP substrate before accepting traffic.

**Fire-and-forget writes:** All persistence calls use `asyncio.create_task()` — callers never block on the substrate. If the substrate is unavailable, writes are silently dropped and logged at DEBUG level.

**Configuration** (`settings/mahavishnu.yaml`):

```yaml
mcp_state:
  enabled: true
  flush_interval_seconds: 60
  max_routing_buffer_age_seconds: 3600
```

The substrate URL is resolved by `resolve_mcp_url()` in `mahavishnu/core/bootstrap.py`: first the `health.dependencies.mcp` entry (host/port), then `tools.mcp_server_url`, and otherwise `DEFAULT_SUBSTRATE_MCP_URL` — `http://localhost:8680/mcp`, Mahavishnu's own MCP server. The substrate used to default to a decommissioned service's port; that service's tool API exists on no live server in the fleet, and the KV and durable-state tools the substrate speaks (`mahavishnu_kv_*`) are registered on 8680.

### In-Memory Ring Buffers

`RoutingDecisionBuffer` (in `mahavishnu/core/ecosystem_status.py`) is a bounded in-memory ring buffer (1000 entries per task class) for live query performance. It is **not** the persistence layer — the MCP substrate is. The buffer is populated by the same routing path that triggers substrate writes.

______________________________________________________________________

## Architecture Overview

### Core Components

```
Mahavishnu
├── Core Application (mahavishnu/core/)
│   ├── app.py                  # MahavishnuApp - main application
│   ├── config.py               # Configuration with Oneiric patterns
│   ├── errors.py               # Custom exception hierarchy
│   ├── adapters/
│   │   └── base.py             # OrchestratorAdapter interface
│   └── observability.py        # OpenTelemetry framework (skeleton)
│
├── Adapters (mahavishnu/engines/)
│   ├── base.py                 # Abstract base adapter
│   ├── llamaindex_adapter_impl.py   # ✅ Production-ready
│   ├── prefect_adapter_impl.py      # ✅ Production-ready
│   ├── agno_adapter_impl.py         # ✅ Production-ready
│   └── hatchet_adapter_impl.py      # ✅ Production-ready
│
├── MCP Server (mahavishnu/mcp/)
│   ├── server_core.py          # FastMCP server
│   └── tools/
│       ├── terminal_tools.py   # ✅ Implemented (11,453 lines)
│       └── orchestration_tools.py  # ❌ Not implemented
│
├── CLI (mahavishnu/cli.py)     # Typer-based CLI
└── Tests (tests/)
    ├── unit/                   # Unit tests
    ├── integration/            # Integration tests
    └── property/               # Property-based tests
```

______________________________________________________________________

## Adapter Architecture

### 1. LlamaIndex Adapter

**File**: `mahavishnu/engines/llamaindex_adapter_impl.py`
**Status**: ✅ Production-ready (RAG pipelines, semantic search)

**Capabilities**:

- Real llama-server integration (not simulated)
- Vector embeddings via OpenAI-compatible llama-server (`OpenAIEmbedding`)
- Document ingestion from `ecosystem.yaml`
- Semantic search across codebases
- Configuration-based model selection
- Comprehensive error handling

**Key Imports**:

```python
from llama_index.embeddings.openai import (
    OpenAIEmbedding,
)  # OpenAI-compatible (works with llama-server)
```

### 2. Prefect Adapter

**File**: `mahavishnu/engines/prefect_adapter_impl.py`
**Status**: ✅ Production-ready (durable Prefect flows, retries, scheduling, observability)

The historical "stub only" narrative was superseded when the full implementation landed. See the current implementation in `prefect_adapter_impl.py` for deployed flow orchestration, retries, and observability hooks.

### 3. Agno Adapter

**File**: `mahavishnu/engines/agno_adapter_impl.py`
**Status**: ✅ Production-ready (multi-agent crews, tool integration, multi-LLM routing)

The historical "stub only" narrative was superseded when the full implementation landed. See the current implementation in `agno_adapter_impl.py` for crew lifecycle, tool integration, and provider factory.

### 4. Hatchet Adapter

**File**: `mahavishnu/engines/hatchet_adapter_impl.py`
**Status**: ✅ Production-ready (durable Hatchet workflows)

Hatchet provides an alternative durable workflow runtime; see the implementation for current capabilities and supported task classes.

______________________________________________________________________

## Architectural Evolution

### Phase 1: Original Architecture (Deprecated 2025-01-23)

**Deprecated Adapters**:

- **Airflow**: Data pipeline orchestration
- **CrewAI**: Multi-agent workflows
- **LangGraph**: Stateful AI agents

**Reasons for Deprecation**:

- Airflow → Replaced by Prefect (more Python-native, no scheduler infrastructure)
- CrewAI → Replaced by Agno (better adoption, more active development)
- LangGraph → Replaced by Agno (consolidate to one agent framework)

### Phase 2: Modernization (2025-01-23)

**Decision Records**:

- **ADR 001**: Use Oneiric for configuration and logging
- **ADR 002**: MCP-first design with FastMCP + mcp-common
- **ADR 003**: Error handling with retry, circuit breakers, dead letter queues
- **ADR 004**: Adapter architecture for multi-engine support
- **ADR 005**: Unified memory architecture

**Key Changes**:

- Simplified from 6 engines to 3 adapters
- Focus on Python-native frameworks (Prefect over Airflow)
- Consolidate AI agent frameworks (Agno replaces CrewAI + LangGraph)
- MCP-first design for Claude Desktop integration

### Phase 3: Current Architecture (2026-01-24)

**Active Adapters** (status snapshot at 2026-01-24 — **superseded** by the 2026-09-09 verification above):

1. **LlamaIndex**: Fully implemented with llama-server integration
2. **Prefect**: Stub implementation, needs real orchestration logic
3. **Agno**: Stub implementation, needs agent framework integration

> This Phase 3 snapshot reflects the codebase state on 2026-01-24. The "stub" labels for Prefect and Agno were true then but are no longer accurate — see the **Current adapter status** block at the top of this document for the verified 2026-09-09 status.

**Recommendations** (updated 2026-09-09):

- LlamaIndex for RAG pipelines and semantic search
- Prefect for durable workflow orchestration
- Agno for multi-agent crews
- Hatchet as the alternative durable runtime

______________________________________________________________________

## Architecture Diagram

```mermaid
graph TB
    subgraph "User Interface"
        CLI[Cli.Typer]
        MCP[McpServer.FastMCP]
        Desktop[Claude Desktop]
    end

    subgraph "Core Application"
        App[MahavishnuApp]
        Config[Config.Oneiric]
        Logging[Logging.Structlog]
        Auth[Auth.JWT]
    end

    subgraph "Adapters"
        LlamaIndex[LlamaIndexAdapter<br/>✅ Production-ready]
        Prefect[PrefectAdapter<br/>✅ Production-ready]
        Agno[AgnoAdapter<br/>✅ Production-ready]
        Hatchet[HatchetAdapter<br/>✅ Production-ready]
    end

    subgraph "Terminal Management (post-2026-08)"
        Terminal[TerminalManager]
        Tmux["Tmux Adapter (default)"]
        Crow["Crow Adapter (opt-in via crow_enabled)"]
        Mock["Mock Adapter (tests)"]
    end

    subgraph "Pool Management"
        PoolMgr[PoolManager]
        MhvPool[MahavishnuPool]
        SbPool[SessionBuddyPool]
        RpPool[RunPodPool]
    end

    subgraph "Repository Layer"
        Repos[Repos.Yaml]
        Manager[RepoManager]
    end

    subgraph "Quality & Operations"
        QC[Crackerjack]
        Session[Session-Buddy]
        Metrics[OpenTelemetry]
    end

    %% User Interface connections
    CLI --> App
    MCP --> App
    Desktop --> MCP

    %% App to Core
    App --> Config
    App --> Logging
    App --> Auth

    %% App to Adapters
    App --> LlamaIndex
    App --> Prefect
    App --> Agno
    App --> Hatchet

    %% Terminal Management
    App --> Terminal
    Terminal --> Tmux
    Terminal --> Crow
    Terminal --> Mock

    %% Pool Management
    App --> PoolMgr
    PoolMgr --> MhvPool
    PoolMgr --> SbPool
    PoolMgr --> RpPool

    %% Repository Management
    App --> Manager
    Manager --> Repos

    %% Quality & Operations
    App --> QC
    App --> Session
    App --> Metrics

    %% Styling
    style LlamaIndex fill:#90EE90,stroke:#2E7D32,stroke-width:3px
    style Prefect fill:#90EE90,stroke:#2E7D32,stroke-width:3px
    style Agno fill:#90EE90,stroke:#2E7D32,stroke-width:3px
    style Hatchet fill:#90EE90,stroke:#2E7D32,stroke-width:3px
```

**Legend**:

- ✅ **Green**: Fully implemented and functional (production-ready)
- 🟡 **Yellow**: Stub implementation (framework skeleton only) — none currently
- ❌ **Red**: Not implemented (deprecated)

______________________________________________________________________

## Configuration System

### Oneiric Integration

Mahavishnu uses Oneiric patterns for layered configuration loading:

**Priority Order** (highest to lowest):

1. Environment variables `MAHAVISHNU_{FIELD}`
2. `settings/local.yaml` (gitignored, local dev)
3. `settings/mahavishnu.yaml` (committed to git)
4. Default values in Pydantic models

**Example Configuration**:

```yaml
# settings/mahavishnu.yaml
server_name: "Mahavishnu Orchestrator"
cache_root: .oneiric_cache
health_ttl_seconds: 60.0
log_level: INFO
repos_path: "~/ecosystem.yaml"

# Adapters
adapters:
  prefect: true     # Production-ready
  llamaindex: true  # Production-ready
  agno: true        # Production-ready
  hatchet: true     # Production-ready

# LLM Configuration
llm_model: "qwen3-8b-q4_k_m"  # llama-server LLM model
llm_base_url: "http://localhost:8081"  # llama-server (llama.cpp) endpoint

# Quality Control
qc:
  enabled: true
  min_score: 80
  checks:
    - linting
    - type_checking
    - security_scan

# Authentication
auth:
  enabled: false  # Set to true in production
  algorithm: "HS256"
  expire_minutes: 60
```

______________________________________________________________________

## MCP Server Architecture

### Implemented Tools (Terminal Management)

**Status**: Complete (11,453 lines of terminal tools)

**Tools**:

- `terminal_launch`: Launch terminal sessions
- `terminal_type`: Type commands in terminals
- `terminal_read`: Read terminal output
- `terminal_close`: Close terminal sessions
- `terminal_list`: List active terminals

**Features**:

- Launch 10+ concurrent terminal sessions
- Hot-swappable adapters (tmux ↔ mock, with crow adapter available)
- Connection pooling for reduced overhead
- tmux session template support
- Command injection and output capture

### Not Yet Implemented (Core Orchestration)

**Tools**:

- `list_repos`: List repositories with tag filtering
- `trigger_workflow`: Trigger workflow execution
- `get_workflow_status`: Check workflow status
- `cancel_workflow`: Cancel running workflow
- `list_adapters`: List available adapters
- `get_adapter_health`: Get health status for specific adapter

**Quality Control Tools**:

- `run_qc`: Run Crackerjack QC checks on repository
- `get_qc_thresholds`: Get QC threshold configuration
- `set_qc_thresholds`: Set QC threshold configuration

**Session Management Tools**:

- `list_checkpoints`: List Session-Buddy checkpoints
- `resume_workflow`: Resume workflow from checkpoint
- `delete_checkpoint`: Delete workflow checkpoint

**Estimated Completion**: 1 week for core orchestration tools

______________________________________________________________________

## Security Architecture

### Authentication

**JWT Authentication** with multiple providers:

- Claude Code subscription authentication
- Configurable non-default provider authentication
- Custom JWT tokens

**Configuration**:

```yaml
auth:
  enabled: true
  algorithm: "HS256"
  expire_minutes: 60
```

**Environment Variable**:

```bash
export MAHAVISHNU_AUTH_SECRET="your-secret-minimum-32-characters"
```

### Security Measures

- **Path Validation**: Prevents directory traversal attacks
- **Environment-Based Secrets**: No API keys in configuration files
- **Auth Secret Strength Validation**: Minimum 32 characters required
- **Pydantic Validation**: All inputs validated through Pydantic models

______________________________________________________________________

## Error Handling Architecture

### Custom Exception Hierarchy

**File**: `mahavishnu/core/errors.py`

**Exception Types**:

- `MahavishnuError`: Base exception
- `ConfigurationError`: Configuration-related errors
- `AdapterError`: Adapter execution errors
- `RepositoryError`: Repository management errors
- `AuthenticationError`: Authentication failures

**Features**:

- Structured error context with `message` and `details`
- `to_dict()` method for API responses
- Circuit breaker patterns for resilience
- Dead letter queue for failed operations

### Production Error Recovery (Not Yet Implemented)

**Required**:

- Tenacity retry decorators on adapter methods
- Exponential backoff with jitter
- Circuit breaker state machine integration
- Dead letter queue for failed repos
- Timeout enforcement with `asyncio.timeout`
- Graceful degradation patterns

**Estimated Completion**: 1 week

______________________________________________________________________

## Observability Architecture

### OpenTelemetry Framework

**File**: `mahavishnu/core/observability.py`
**Lines**: 135 (skeleton only)

**Framework Defined**:

- Span creation interface
- Metric recording interface
- Distributed tracing with correlation IDs
- Structured logging integration
- OTLP endpoint interface

**Not Yet Instrumented**:

- No actual span creation in adapters
- No metric recording during workflows
- No distributed tracing implementation

**Estimated Completion**: 1-2 weeks

______________________________________________________________________

## Testing Architecture

### Test Structure

```
tests/
├── unit/                   # Unit tests (fast, isolated)
│   ├── test_config.py
│   ├── test_adapters.py
│   └── test_errors.py
├── integration/            # Integration tests (slower, real dependencies)
│   ├── test_mcp_server.py
│   └── test_cli.py
└── property/               # Property-based tests (Hypothesis)
    └── test_config_properties.py
```

**Test Markers**:

- `@pytest.mark.unit`: Unit tests
- `@pytest.mark.integration`: Integration tests
- `@pytest.mark.slow`: Slow tests (E2E)
- `@pytest.mark.property`: Property-based tests

**Current Coverage**: 11 test files (mostly unit tests for foundation)

**Production Testing Requirements** (Not Started):

- Unit tests for adapters (0% coverage currently)
- Integration tests for MCP tools
- E2E tests for critical workflows
- Property-based tests with Hypothesis
- Load testing (100+ repos, 100+ concurrent workflows)
- Security testing (bandit, safety)
- Performance benchmarking

**Target**: 90%+ test coverage

**Estimated Completion**: 2 weeks

______________________________________________________________________

## Project Status

### Roadmap

- **Phase 0**: Security Hardening (Complete)
- **Phase 1**: Foundation Architecture (Complete)
- **Phase 2**: MCP Server (Partial - terminal tools complete, core tools missing)
- **Phase 3**: Adapter Implementation (Partial - LlamaIndex complete, Prefect/Agno stubs)
- **Phase 4**: Production Features (Not Started - error recovery, observability, QC integration)
- **Phase 5**: Testing & Documentation (Not Started - comprehensive test suite, user docs)
- **Phase 6**: Production Readiness (Not Started - security audit, performance benchmarking)

### Estimated Time to Production

**Critical Path** (Priority 1 tasks):

1. MCP core tools: 1 week
2. Complete Prefect adapter: 2 weeks
3. Complete Agno adapter: 2-3 weeks
4. Production error recovery: 1 week
5. Production testing: 2 weeks

**Total**: 8-11 weeks to production-ready v1.0

______________________________________________________________________

## Recommended Technology Stack

### For Production Use

**Current (Production Ready)**:

- **LlamaIndex**: Use for RAG pipelines and semantic search
- **Oneiric embeddings**: `text-embedding-3-large` at 1024 dimensions via
  Oneiric's shared OpenAI embedding client
- **FastMCP**: MCP server for Claude Desktop integration
- **Oneiric**: Configuration management

**Future (When Implementation Complete)**:

- **Prefect**: General workflow orchestration and ETL pipelines
- **Agno v2.0**: Multi-agent workflows (wait for stable release)

### For Development

**Configuration**:

- Use `settings/local.yaml` for local overrides
- Environment variables for secrets
- Oneiric cache in `.oneiric_cache/`

**Testing**:

- `pytest -m unit` for fast unit tests
- `pytest -m integration` for integration tests
- `pytest --cov=mahavishnu` for coverage reports

**Code Quality**:

- `black mahavishnu/` for formatting
- `ruff check mahavishnu/` for linting
- `mypy mahavishnu/` for type checking
- `bandit -r mahavishnu/` for security scanning

______________________________________________________________________

## Migration Notes

### From Deprecated Technologies

**Airflow → Prefect**:

- No scheduler infrastructure required
- Pure Python (no YAML DAG definitions)
- 60-70% cost savings
- Better type safety
- Easier testing

**CrewAI → Agno**:

- More active development
- Better adoption
- v2.0 release (September 2025) as "AgentOS runtime"
- Single and multi-agent systems

**LangGraph → Agno**:

- Consolidate to one agent framework
- Reduce complexity
- Unified agent lifecycle management

______________________________________________________________________

## Key Files Reference

| File | Purpose | Status |
|------|---------|--------|
| `mahavishnu/core/app.py` | Main application class | Complete |
| `mahavishnu/core/config.py` | Configuration with Oneiric | Complete |
| `mahavishnu/core/adapters/base.py` | Abstract adapter interface | Complete |
| `mahavishnu/engines/llamaindex_adapter_impl.py` | LlamaIndex adapter | Complete (production-ready) |
| `mahavishnu/engines/prefect_adapter_impl.py` | Prefect adapter | Complete (production-ready) |
| `mahavishnu/engines/agno_adapter_impl.py` | Agno adapter | Complete (production-ready) |
| `mahavishnu/engines/hatchet_adapter_impl.py` | Hatchet adapter | Complete (production-ready) |
| `mahavishnu/mcp/server_core.py` | MCP server | Complete |
| `mahavishnu/mcp/tools/terminal_tools.py` | Terminal management | Complete |
| `mahavishnu/cli.py` | CLI application | Complete |
| `mahavishnu/core/errors.py` | Error handling | Complete |
| `mahavishnu/core/observability.py` | Observability framework | Skeleton |

______________________________________________________________________

## Documentation

- **README.md**: Project overview and quick start
- **CLAUDE.md**: Development guidelines for Claude Code
- **REMAINING_TASKS.md**: Detailed task breakdown
- **docs/adr/**: Architecture Decision Records
- **docs/mcp/MCP_TOOLS_SPECIFICATION.md**: MCP tool API documentation
- **Implementation Summary (archived 2026-10-14 — see git history for the original)**: Modernization notes

______________________________________________________________________

## Summary

Mahavishnu provides a unified interface to multiple orchestration engines through a common adapter pattern. All four adapters — LlamaIndex, Prefect, Agno, and Hatchet — are production-ready; see the **Current adapter status** block at the top for the verified 2026-09-09 snapshot.

**Key Points**:

- LlamaIndex, Prefect, Agno, and Hatchet adapters are all production-ready
- MCP terminal tools are complete and functional
- MCP core orchestration tools are not yet implemented
- Estimated 8-11 weeks to production-ready v1.0

**For Production Use Today**:

- LlamaIndex for RAG pipelines and semantic search
- Prefect for durable workflow orchestration
- Agno for multi-agent crews
- Hatchet for alternative durable runtime
- MCP terminal management tools for terminal sessions

______________________________________________________________________

**Document Status**: Single source of truth for Mahavishnu architecture
**Last Reviewed**: 2026-09-09 (adapter status table at top; rest is historical snapshot)
**Next Review**: After Phase 4 completion (production observability + error recovery)
