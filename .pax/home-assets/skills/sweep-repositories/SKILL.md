---
name: sweep-repositories
description: Use when executing workflow sweeps across multiple repositories. Use when user asks to apply workflows, run sweeps, or orchestrate tasks across multiple repos by tag, role, or capability. Use when coordinated multi-repository operations are needed.
---

# Sweep Repositories

## Available MCP Servers

| Server | Port | Context Mode | Relevant Tools | Default Timeout |
|--------|------|-------------|---------------|----------------|
| mahavishnu | 8680 | summary | mcp\_\_mahavishnu\_\_mahavishnu_list_repos, mcp\_\_mahavishnu\_\_mahavishnu_trigger_workflow | 60s |

A sweep executes a workflow across multiple target repositories, aggregating results for analysis. This skill guides you through selecting targets, choosing the adapter, and executing sweeps efficiently.

**Core principle:** Target repositories precisely using role/tag filters to minimize failed executions.

## When to Use

**Use when:**

- User asks to "sweep repos", "run across all backends", "apply to all python repos"
- Coordinated workflow execution across multiple repositories needed
- User needs to aggregate results from multiple repositories
- Bulk operations on repositories (testing, documentation, refactoring)

**Don't use when:**

- Single repository workflow (use `orchestrate-workflow`)
- Pool management (use `manage-pools`)
- Repository discovery without execution (use `find-capability`)

## Quick Reference

```bash
# 1. Discover targets — one filter at a time; the CLI refuses --tag together with --role
mahavishnu list-repos --role app
mahavishnu list-repos --tag python

# 2. Execute sweep — the sweep takes exactly one --tag and one --adapter
mahavishnu sweep --tag python --adapter llamaindex

# 3. Track it — the sweep prints per-repo progress; poll the workflow it started
mahavishnu_get_workflow_status(workflow_id="<id>")
```

## Implementation

### Step 1: Identify Target Repositories

**By Role (Recommended):**

```bash
# End-user applications
mahavishnu list-repos --role app

# Backend services
mahavishnu list-repos --role backend

# All MCP tools
mahavishnu list-repos --role tool
```

**By Tag:**

```bash
# Python repositories
mahavishnu list-repos --tag python

# One filter per call — list-repos rejects --tag together with --role
mahavishnu list-repos --tag backend
```

**Via MCP:**

```python
# list_repos filters by tag only, and returns {path, exists};
# role and tags come from settings/ecosystem.yaml.
repos = await mcp.call_tool("mcp__mahavishnu__mahavishnu_list_repos", {"tag": "python"})
```

### Step 2: Choose Adapter

| Task Type | Recommended Adapter | Status |
|-----------|---------------------|--------|
| RAG pipelines, document processing | `llamaindex` | ✅ Production-ready |
| Complex DAG orchestration | `prefect` | ✅ Production-ready |
| Agent-based workflows | `agno` | ✅ Production-ready |

**Verify adapter availability:**

```bash
mahavishnu mcp status
```

### Step 3: Execute Sweep

**CLI:**

```bash
# Basic sweep
mahavishnu sweep --tag app --adapter llamaindex

# With parameters
mahavishnu sweep \
  --tag python \
  --adapter llamaindex \
  --param workflow_type=rag_pipeline \
  --param query="analyze API patterns"
```

**Via MCP:**

```python
workflow_id = await mcp.call_tool("mcp__mahavishnu__mahavishnu_trigger_workflow", {
    "adapter": "llamaindex",
    "task_type": "rag_pipeline",       # required
    "tag": "python",                   # or "repos": ["/path/to/repo", ...]
    "params": {"query": "user query here"},
})
```

### Step 4: Monitor Progress

```python
# Check sweep status
status = await mcp.call_tool("mcp__mahavishnu__mahavishnu_get_workflow_status", {
    "workflow_id": workflow_id
})

# Status includes:
# - Total repositories
# - Completed/Failed/In-progress counts
# - Per-repository results
# - Aggregated output
```

### Step 5: Aggregate Results

```python
# Get sweep results
results = await mcp.call_tool("mcp__mahavishnu__mahavishnu_search_workflows", {
    "workflow_id": workflow_id
})

# Results include:
# - Success/failure summary
# - Per-repository outputs
# - Errors and warnings
# - Performance metrics
```

## Sweep Strategies

### Parallel Execution (Default)

```yaml
execution_mode: parallel
max_concurrent: 10  # Limit concurrent workflows
```

**Use for:** Independent workflows, I/O-bound tasks

### Sequential Execution

```yaml
execution_mode: sequential
```

**Use for:** Resource-intensive tasks, dependencies between repos

### Batched Execution

```yaml
execution_mode: batched
batch_size: 5
delay_between_batches: 30  # seconds
```

**Use for:** Rate limiting, API quotas

## Validation Checklist

Before sweep:

- [ ] Adapter enabled and healthy
- [ ] Target repositories identified (preview count)
- [ ] Workflow parameters validated
- [ ] Pool capacity available (if using pools)
- [ ] Execution strategy configured

After sweep:

- [ ] Review per-repository results
- [ ] Check failure rate (target: \<5%)
- [ ] Verify aggregated output completeness
- [ ] Document errors and warnings
- [ ] Archive sweep results for reference

## Common Mistakes

| Mistake | Symptom | Fix |
|---------|---------|-----|
| **Sweeping all repositories** | High failure rate (>30%), slow execution | Use role/tag filters to target appropriately |
| **Wrong adapter for task** | Workflow not supported, fails immediately | Match task to adapter capabilities |
| **Not previewing targets** | Executing on unexpected repositories | Always `list-repos` first to verify targets |
| **Ignoring pool capacity** | Tasks timeout, pool exhaustion | Check pool health before sweep |
| **Not aggregating results** | Incomplete data from sweep | Always retrieve and review sweep results |

## Example Workflows

**Document Generation Sweep:**

```bash
# Generate README.md for all app repos
mahavishnu sweep \
  --tag app \
  --adapter llamaindex \
  --param workflow_type=document_generation \
  --param output_file=README.md
```

**Testing Sweep:**

```bash
# Run tests across all backend services
mahavishnu sweep \
  --tag backend \
  --adapter llamaindex \
  --param workflow_type=test_execution \
  --param test_type=integration
```

**Refactoring Sweep:**

```bash
# Apply type hints to all python repos
mahavishnu sweep \
  --tag python \
  --adapter llamaindex \
  --param workflow_type=refactor \
  --param refactor_type=add_type_hints
```

## Related Skills

- **REQUIRED:** `orchestrate-workflow` - Sweeps are coordinated multi-repo workflows
- **REQUIRED:** `find-capability` - For discovering target repositories
- **REQUIRED:** `manage-pools` - For pool-backed sweep execution

## Related Documentation

- MCP Tools Specification (`docs/mcp/MCP_TOOLS_SPECIFICATION.md`) - Complete tool reference
- Pool Architecture (`docs/pools/POOL_ARCHITECTURE.md`) - Pool-based sweep execution
