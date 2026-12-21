---
name: manage-pools
description: Use when managing Mahavishnu worker pools for horizontal scaling. Use when user asks to spawn, scale, monitor, or route tasks to pools. Use when workflow execution requires pool capacity planning or pool health checks.
---

# Manage Pools

## Overview

## Available MCP Servers

| Server | Port | Context Mode | Relevant Tools | Default Timeout |
|--------|------|-------------|---------------|----------------|
| mahavishnu | 8680 | summary | mcp\_\_mahavishnu\_\_mahavishnu_pool_spawn, mcp\_\_mahavishnu\_\_mahavishnu_pool_route_execute, mcp\_\_mahavishnu\_\_mahavishnu_pool_health | 60s |
| session-buddy | 8678 | grep | mcp\_\_session-buddy\_\_session_buddy_get_activity_summary | 30s |

Mahavishnu supports four pool types for different deployment scenarios. This skill guides you through selecting the right pool type, scaling appropriately, and monitoring pool health.

**Core principle:** Choose pool type based on deployment scenario, then scale based on workload requirements.

## When to Use

```dot
digraph pool_decision {
    "Need to execute workflow tasks?" [shape=diamond];
    "Deployment scenario known?" [shape=diamond];
    "Pool already exists?" [shape=diamond];
    "Use manage-pools" [shape=box];

    "Need to execute workflow tasks?" -> "Deployment scenario known?";
    "Deployment scenario known?" -> "Pool already exists?" [label="yes"];
    "Deployment scenario known?" -> "Use manage-pools" [label="no"];
    "Pool already exists?" -> "Use manage-pools" [label="yes or needs scaling"];
}
```

**Use when:**

- User mentions "pools", "workers", "scaling", "horizontal scaling"
- Workflow execution fails due to capacity issues
- User wants to distribute workloads across multiple workers
- User needs cloud-native or distributed execution

**Don't use when:**

- Simple single-worker workflows (use direct workflow execution)
- Pool already exists and healthy (use `orchestrate-workflow`)

## Pool Type Selection

| Pool Type | Best For | Scaling | Latency | Management |
|-----------|----------|---------|---------|------------|
| **mahavishnu** | Local development, debugging | Dynamic (min-max) | Low | Direct |
| **session-buddy** | Distributed workloads, multi-server | Fixed (3 workers per instance) | Medium | Delegated |
| **runpod** | GPU/ML workloads in cloud | Serverless, on demand | High | Cloud |
| **pi** | Model-agnostic one-shot CLI agent | None (`scale(n>1)` raises) | Medium | Direct |

**Selection guidance:**

- Local development/debugging → mahavishnu
- Distributed across servers → session-buddy
- GPU workloads in cloud → runpod
- Model-agnostic agent execution → pi

The authoritative list is `mahavishnu.pools._registry.list_pool_types()`; the CLI
rejects any other `--type` with `ERROR: Unsupported pool type`.

## Quick Reference

```bash
# 1. Spawn pool
mahavishnu pool spawn --type mahavishnu --name local --min 2 --max 5
mahavishnu pool spawn --type session_buddy --name distributed
mahavishnu pool spawn --type runpod --name gpu --min 1 --max 10

# 2. List pools
mahavishnu pool list

# 3. Execute on specific pool
mahavishnu pool execute pool_abc --prompt "Write tests"

# 4. Auto-route to best pool
mahavishnu pool route --prompt "Write code" --selector least_loaded

# 5. Scale pool
mahavishnu pool scale pool_abc --target 10

# 6. Monitor health
mahavishnu pool health

# 7. Close pools
mahavishnu pool close pool_abc
mahavishnu pool close-all
```

## Implementation

### Step 1: Choose Pool Type

**MahavishnuPool (Local)**

```python
from mahavishnu.pools import PoolManager, PoolConfig

config = PoolConfig(
    name="local-dev",
    pool_type="mahavishnu",
    min_workers=2,
    max_workers=5,
)
```

**SessionBuddyPool (Delegated)**

```python
config = PoolConfig(
    name="distributed",
    pool_type="session-buddy",
    # Each Session-Buddy instance manages 3 workers
    min_workers=3,
    max_workers=3,  # Fixed size
)
```

### Step 2: Spawn Pool

```python
from mahavishnu.pools import PoolManager

pool_mgr = PoolManager(terminal_manager=tm, message_bus=MessageBus())

pool_id = await pool_mgr.spawn_pool(
    pool_type="mahavishnu",
    config=config,
)

print(f"Pool spawned: {pool_id}")
```

**Via MCP:**

```python
pool_id = await mcp.call_tool("mcp__mahavishnu__mahavishnu_pool_spawn", {
    "pool_type": "mahavishnu",
    "name": "local",
    "min_workers": 2,
    "max_workers": 5,
})
```

### Step 3: Route Tasks

**Option A: Execute on Specific Pool**

```python
result = await pool_mgr.execute_on_pool(
    pool_id="pool_abc",
    task_data={"prompt": "Write unit tests for X"},
)
```

**Option B: Auto-Route (Recommended)**

```python
from mahavishnu.pools import PoolSelector

result = await pool_mgr.route_task(
    task_data={"prompt": "Write tests"},
    pool_selector=PoolSelector.LEAST_LOADED,
)
```

**Routing strategies:**

- `ROUND_ROBIN` - Distribute evenly
- `LEAST_LOADED` - Send to the pool with the fewest tasks in flight
- `RANDOM` - Random selection
- `AFFINITY` - Route to same pool for related tasks
- `SIZE_AWARE` - Route to the pool carrying the least expected work (duration-weighted)
- `PEER_AFFINITY` - Pin to an allowlisted pool (server-side `caller_pool_allowlist`)

### Step 4: Scale Dynamically

```python
# Scale up for increased load (the pool owns its own scaling)
pool = pool_mgr._pools["pool_abc"]  # or the pool object spawn_pool returned
await pool.scale(target_worker_count=10)

# Scale down when load decreases
await pool.scale(target_worker_count=3)
```

**Via CLI:**

```bash
mahavishnu pool scale pool_abc --target 10
```

### Step 5: Monitor Health

```python
status = await pool_mgr.health_check()

# Check:
# - Worker count (current vs target)
# - Task queue depth
# - Success/failure rates
# - Average task duration
```

**Via MCP:**

```python
health = await mcp.call_tool("mcp__mahavishnu__mahavishnu_pool_health", {})
```

## Pool Configuration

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

## Memory Aggregation

Pools automatically sync memory to Session-Buddy and Akosha for cross-pool search:

```python
from mahavishnu.pools import MemoryAggregator

aggregator = MemoryAggregator()

# Start periodic sync
await aggregator.start_periodic_sync(pool_manager)

# Search across all pools
results = await aggregator.cross_pool_search(
    query="API implementation patterns",
    pool_manager=pool_mgr,
)
```

## Validation Checklist

Before spawning pool:

- [ ] Pool type matches deployment scenario
- [ ] Min/max workers appropriate for workload
- [ ] Sufficient system resources (CPU, memory)
- [ ] Network connectivity (for delegated and cloud pools)
- [ ] Configuration loaded (Oneiric patterns)

After spawning pool:

- [ ] Pool status is "healthy"
- [ ] Worker count matches target
- [ ] No worker initialization errors
- [ ] Task queue accepting requests
- [ ] Memory aggregation syncing (if enabled)

## Common Mistakes

| Mistake | Symptom | Fix |
|---------|---------|-----|
| **Wrong pool type for scenario** | High latency or poor scaling | Match pool type to deployment scenario |
| **Overscaling local pool** | System resource exhaustion | Monitor CPU/memory during scaling |
| **Ignoring pool health** | Tasks fail silently | Check pool health before routing tasks |
| **Not using auto-routing** | Manual pool selection errors | Use `route_task` with appropriate selector |
| **Forgetting memory sync** | Cross-pool search returns no results | Enable memory aggregation for distributed pools |

## Related Skills

- **REQUIRED:** `orchestrate-workflow` - Pools serve workflow execution

## Related Documentation

- Pool Architecture (`docs/pools/POOL_ARCHITECTURE.md`) - Complete architecture guide
- Migration Guide (`docs/pools/POOL_MIGRATION.md`) - From WorkerManager to pools
- MCP Tools Spec (`docs/mcp/MCP_TOOLS_SPECIFICATION.md`) - Pool MCP tool reference
