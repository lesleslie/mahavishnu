---
name: orchestrate-workflow
description: Use when orchestrating workflows across multiple repositories with Mahavishnu adapters (LlamaIndex, Prefect, Agno). Use when user asks to run workflows, sweep repositories, or execute orchestration tasks but hasn't specified adapter, targets, or validation approach.
---

# Orchestrate Workflow

## Available MCP Servers

| Server | Port | Context Mode | Relevant Tools | Default Timeout |
|--------|------|-------------|---------------|----------------|
| mahavishnu | 8680 | summary | mcp\_\_mahavishnu\_\_mahavishnu_trigger_workflow, mcp\_\_mahavishnu\_\_mahavishnu_get_workflow_status, mcp\_\_mahavishnu\_\_mahavishnu_list_workflows | 60s |
| crackerjack | 8676 | grep | mcp\_\_crackerjack\_\_crackerjack_execute | 120s |

Mahavishnu provides three orchestration adapters, each optimized for specific use cases. This skill guides you through selecting the right adapter, targeting appropriate repositories, and executing workflows with proper validation.

**Core principle:** Validate adapter availability and repository targets BEFORE executing workflows.

## When to Use

```dot
digraph orchestrate_decision {
    "User requests workflow execution" [shape=diamond];
    "Adapter specified?" [shape=diamond];
    "Targets specified?" [shape=diamond];
    "Use orchestrate-workflow" [shape=box];

    "User requests workflow execution" -> "Adapter specified?";
    "Adapter specified?" -> "Targets specified?" [label="yes or unclear"];
    "Adapter specified?" -> "Use orchestrate-workflow" [label="no"];
    "Targets specified?" -> "Use orchestrate-workflow" [label="no or unclear"];
}
```

**Use when:**

- User asks to "orchestrate", "run workflows", "sweep repos", "execute tasks"
- User mentions specific adapters (LlamaIndex, Prefect, Agno) but unclear on process
- User wants to coordinate operations across multiple repositories
- User needs to choose between orchestration engines

**Don't use when:**

- Simple single-repository operations (use repo-specific commands)
- Manual task execution without orchestration
- Pool/worker management (use `manage-pools` skill)

## Adapter Selection

| Adapter | Best For | Key Capability | Prerequisite |
|---------|----------|----------------|--------------|
| **LlamaIndex** | RAG pipelines, document processing | Implemented; OpenAI-compatible embeddings | `adapters.llamaindex_enabled: true` |
| **Prefect** | Workflow orchestration, scheduling | Implemented; durable flows, retries, scheduling | `adapters.prefect_enabled: true` |
| **Agno** | Agent execution, multi-step reasoning | Implemented; agent loops with tools and memory | `adapters.agno_enabled: true` |

**Selection guidance:**

- RAG/document workflows → LlamaIndex
- Complex DAG orchestration → Prefect
- Agent-based workflows → Agno

All three are enabled by default in `settings/mahavishnu.yaml`; the switch is the
`adapters.<name>_enabled` key, and `AdapterConfig` rejects any other spelling.

## Quick Reference

```bash
# 1. Verify adapter availability
mahavishnu mcp status

# 2. Discover target repositories
mahavishnu list-repos --tag <tag>
mahavishnu list-repos --role <role>

# 3. Execute workflow
# Via sweep (multiple repos)
mahavishnu sweep --tag <tag> --adapter <adapter>

# Via MCP tool
mcp__mahavishnu__mahavishnu_trigger_workflow(adapter="<adapter>", task_type="<task type>", repos=["<repo>"], params={...})
```

## Implementation

### Step 1: Validate Adapter Availability

**CRITICAL:** Always check adapter status before proceeding.

```python
# Check Mahavishnu configuration
from mahavishnu.core.config import get_settings

settings = get_settings()

if not settings.adapters.llamaindex_enabled:
    raise AdapterNotAvailableError("LlamaIndex adapter not enabled in configuration")
```

**Available via MCP:**

```python
await mcp.call_tool("mcp__mahavishnu__get_health", {})
```

### Step 2: Discover Target Repositories

Use role-based queries to find appropriate repositories:

```bash
# Find by role (recommended)
mahavishnu list-repos --role app        # End-user applications
mahavishnu list-repos --role backend    # Backend services
mahavishnu list-repos --role orchestrator  # Workflow coordinators

# Find by tag
mahavishnu list-repos --tag python
mahavishnu list-repos --tag ml
```

**Available via MCP:**

```python
# list_repos filters by tag only, and returns {path, exists};
# role and tags come from settings/ecosystem.yaml.
repos = await mcp.call_tool("mcp__mahavishnu__mahavishnu_list_repos", {"tag": "python"})
```

### Step 3: Execute Workflow

**Option A: Repository Sweep (Multiple Targets)**

```bash
# Sweep across all python repos with LlamaIndex
mahavishnu sweep --tag python --adapter llamaindex

# Sweep across specific role
mahavishnu sweep --role backend --adapter llamaindex
```

**Option B: Single Repository via MCP**

```python
result = await mcp.call_tool("mcp__mahavishnu__mahavishnu_trigger_workflow", {
    "adapter": "llamaindex",
    "task_type": "rag_pipeline",
    "repos": ["/path/to/repo"],
    "params": {"query": "user query here"},
})
```

### Step 4: Monitor Results

```python
# Check workflow status
status = await mcp.call_tool("mcp__mahavishnu__mahavishnu_get_workflow_status", {
    "workflow_id": result["workflow_id"]
})

# Get execution statistics
stats = await mcp.call_tool("mcp__mahavishnu__mahavishnu_get_workflow_statistics", {})
```

## Validation Checklist

Before executing workflows:

- [ ] Adapter enabled in `settings/mahavishnu.yaml`
- [ ] Target repositories identified (role/tag query)
- [ ] Adapter supports requested workflow type
- [ ] Pool capacity available (if using pools)
- [ ] Required configuration loaded (Oneiric patterns)

After workflow execution:

- [ ] Workflow status is "completed" (not "failed" or "timeout")
- [ ] Results aggregated from all target repositories
- [ ] Errors logged and reviewed
- [ ] Performance metrics within acceptable bounds

## Common Mistakes

| Mistake | Symptom | Fix |
|---------|---------|-----|
| **Assuming adapter availability** | "Adapter not found" errors | Always validate with `mcp status` first |
| **Using wrong adapter for task** | Workflow fails or unsupported | Match task to adapter capabilities table |
| **Targeting all repositories** | Slow execution, many failures | Use role/tag filters to target appropriately |
| **Skipping pool validation** | Tasks timeout, pool exhausted | Check pool health before executing |
| **Not aggregating results** | Incomplete data from sweep | Always retrieve and review sweep results |

## Related Skills

- **REQUIRED:** `manage-pools` - When workflow execution requires pool management
- **REQUIRED:** `sweep-repositories` - For coordinated multi-repo operations

## Related Documentation

- MCP Tools Specification (`docs/mcp/MCP_TOOLS_SPECIFICATION.md`) - Complete tool reference
- ADR 004: Adapter Architecture (`docs/adr/004-adapter-architecture.md`) - Design decisions
- Pool Architecture (`docs/pools/POOL_ARCHITECTURE.md`) - Pool-based execution
