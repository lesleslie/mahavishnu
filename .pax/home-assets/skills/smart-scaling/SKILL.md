---
name: smart-scaling
description: Use when Claude spawns multiple individual workers or makes repeated pool_execute calls without a pool. Detects ad-hoc worker patterns and suggests pool-based batching for efficiency. Triggers reactively after 3+ sequential worker/pool calls.
---

# Smart Scaling

## Available MCP Servers

| Server | Port | Context Mode | Relevant Tools | Default Timeout |
|--------|------|-------------|---------------|----------------|
| mahavishnu | 8680 | grep | mcp\_\_mahavishnu\_\_mahavishnu_pool_spawn, mcp\_\_mahavishnu\_\_mahavishnu_pool_health | 60s |

This skill detects when Claude is spawning individual workers for parallel tasks (an ad-hoc pattern) and suggests switching to a pool-based approach for better resource efficiency. Pools provide routing strategies, health monitoring, memory aggregation, and automatic cleanup — features that individual workers lack.

**Core principle:** If you're running 3+ workers, you should be using a pool.

## Activation

**Reactive** — triggers when Claude makes 3+ sequential calls to these MCP tools without first creating a pool:

| Trigger Pattern | Threshold | Suggested Action |
|----------------|-----------|-----------------|
| `mahavishnu_launch_worker` calls | 3+ without pool | Suggest `mahavishnu_pool_spawn` + `mahavishnu_pool_route_execute` |
| `mahavishnu_pool_route_execute` calls with an explicit pool each time | 3+ manual selections | Suggest `pool_selector="least_loaded"` |
| `mahavishnu_worker_run_with_settle` calls | 3+ individual executions | Suggest batching via pool |

```dot
digraph activation {
    "Claude calls worker/pool tool" [shape=box];
    "Pool exists?" [shape=diamond];
    "Consecutive calls >= 3?" [shape=diamond];
    "Suggest pool approach" [shape=box];
    "User approves?" [shape=diamond];
    "Spawn pool" [shape=box];
    "Route tasks" [shape=box];
    "Monitor health" [shape=box];
    "Close pool" [shape=box];
    "Continue individual" [shape=box];

    "Claude calls worker/pool tool" -> "Pool exists?";
    "Pool exists?" -> "Continue individual" [label="yes"];
    "Pool exists?" -> "Consecutive calls >= 3?" [label="no"];
    "Consecutive calls >= 3?" -> "Suggest pool approach" [label="yes"];
    "Consecutive calls >= 3?" -> "Continue individual" [label="no"];
    "Suggest pool approach" -> "User approves?";
    "User approves?" -> "Spawn pool" [label="yes"];
    "User approves?" -> "Continue individual" [label="no"];
    "Spawn pool" -> "Route tasks";
    "Route tasks" -> "Monitor health";
    "Monitor health" -> "Close pool";
}
```

## When to Use

**Use when:**

- Claude has called `mahavishnu_launch_worker` 3+ times in a session without a pool
- Claude is manually selecting pools for each task instead of using auto-routing
- Claude is executing tasks on individual workers that could be batched
- User asks to "run this across multiple repos", "test in parallel", "sweep and execute"

**Don't use when:**

- Pool already exists and healthy (use `manage-pools` for configuration)
- Single worker task (no benefit from pooling)
- User explicitly requested individual worker execution
- Pool management tasks like scaling or health checks (use `manage-pools`)

## Pool Type Quick Reference

| Pool Type | Best For | Scaling | Latency | Use When |
|-----------|----------|---------|---------|----------|
| **mahavishnu** | Local dev, debugging | Dynamic (min-max) | Low | Default for most tasks |
| **session_buddy** | Distributed workloads | Fixed (3 per instance) | Medium | Multi-server deployments |

## Routing Strategies

| Strategy | Behavior | Best For |
|----------|----------|----------|
| `least_loaded` | Route to the pool with the fewest tasks in flight | General use (recommended default) |
| `round_robin` | Distribute evenly across pools | Uniform task distribution |
| `random` | Random pool selection | Load testing, no preference |
| `affinity` | Route to same pool for related tasks | Stateful/sequential tasks |
| `size_aware` | Weigh tasks by expected duration, not just count | Mixed short and long tasks |
| `peer_affinity` | Route to the pool a peer's model recommends | Following a Session-Buddy hint |

## Quick Reference

```bash
# 1. Detect: 3+ mahavishnu_launch_worker calls → suggest pool
# (auto-detected by this skill)

# 2. Spawn pool (suggested action)
mcp__mahavishnu__mahavishnu_pool_spawn(
    pool_type="mahavishnu",
    name="task-batch",
    min_workers=2,
    max_workers=5
)

# 3. Route tasks (instead of individual mahavishnu_worker_run_with_settle calls)
mcp__mahavishnu__mahavishnu_pool_route_execute(
    prompt="Run tests across repos",
    pool_selector="least_loaded"
)

# 4. Check health
mcp__mahavishnu__mahavishnu_pool_health()

# 5. Scale if needed
mcp__mahavishnu__mahavishnu_pool_scale(pool_id="pool_abc", target_workers=10)

# 6. Close when done
mcp__mahavishnu__mahavishnu_pool_close(pool_id="pool_abc")
```

## Implementation

### Step 1: Detect the Pattern

Count consecutive worker/pool tool calls in the current session:

| Call | Running Count | Action |
|------|--------------|--------|
| `mahavishnu_launch_worker` #1 | 1 | No action |
| `mahavishnu_launch_worker` #2 | 2 | No action |
| `mahavishnu_launch_worker` #3 | 3 | **Trigger smart-scaling** |
| `mahavishnu_pool_route_execute` (explicit pool) #1 | 1 | No action |
| `mahavishnu_pool_route_execute` (explicit pool) #2 | 2 | No action |
| `mahavishnu_pool_route_execute` (explicit pool) #3 | 3 | **Trigger smart-scaling** |

### Step 2: Suggest Pool Approach

When the threshold is reached, suggest:

```
You've spawned 3+ individual workers for parallel tasks. A pool would be more
efficient — it provides auto-routing, health monitoring, and cleanup.

Suggested approach:
1. Create a pool: pool_spawn(pool_type="mahavishnu", name="batch", min=2, max=5)
2. Route tasks: pool_route_execute(prompt="...", pool_selector="least_loaded")
3. Monitor: pool_health()
4. Cleanup: pool_close(pool_id)

Shall I create the pool?
```

### Step 3: Create Pool (If Approved)

```python
# Spawn pool with appropriate type
pool_result = await mcp.call_tool("mcp__mahavishnu__mahavishnu_pool_spawn", {
    "pool_type": "mahavishnu",
    "name": "task-batch",
    "min_workers": 2,
    "max_workers": 5,
})

pool_id = pool_result["pool_id"]
```

**Pool type selection guide:**

- Local development → `mahavishnu`
- Cross-server execution → `session_buddy`

### Step 4: Route Tasks via Pool

Instead of individual `mahavishnu_worker_run_with_settle` calls, batch them through the pool:

```python
# Instead of three mahavishnu_worker_run_with_settle calls on individual workers

# Use auto-routing:
result = await mcp.call_tool("mcp__mahavishnu__mahavishnu_pool_route_execute", {
    "prompt": "task description",
    "pool_selector": "least_loaded",
})
```

### Step 5: Monitor and Cleanup

```python
# Monitor pool health during execution
health = await mcp.call_tool("mcp__mahavishnu__mahavishnu_pool_health", {})

# After all tasks complete, suggest cleanup
await mcp.call_tool("mcp__mahavishnu__mahavishnu_pool_close", {
    "pool_id": pool_id,
})

# Report metrics
print(f"Pool {pool_id}: {tasks_completed} tasks completed, avg {avg_duration}s")
```

## Scaling Decision Matrix

| Scenario | Recommended Approach | Why |
|----------|---------------------|-----|
| 1-2 parallel tasks | Individual workers | Pool overhead not justified |
| 3-5 parallel tasks | MahavishnuPool (min=2, max=5) | Efficiency gains from routing |
| 5-10 parallel tasks | MahavishnuPool (min=3, max=10) | Scale up for throughput |
| 10+ parallel tasks | SessionBuddyPool or RunPodPool | Horizontal scaling needed |
| Cross-repo sweep | Pool + `least_loaded` selector | Distribute across repos |
| Repeated similar tasks | Pool + `affinity` selector | Cache warmth on same workers |

## Validation Checklist

Before suggesting pool:

- [ ] 3+ consecutive worker/pool calls detected (threshold met)
- [ ] No existing pool is active (or existing pool is unhealthy)
- [ ] Tasks are independent (no inter-task dependencies)
- [ ] Sufficient system resources for pool workers

After creating pool:

- [ ] Pool status is "healthy" via `pool_health()`
- [ ] Worker count matches min_workers target
- [ ] Tasks routing successfully via `pool_route_execute`
- [ ] No worker initialization errors

After tasks complete:

- [ ] Pool closed via `pool_close()` (no resource leaks)
- [ ] Metrics reported (tasks completed, avg duration)
- [ ] No orphaned workers remaining

## Common Mistakes

| Mistake | Symptom | Fix |
|---------|---------|-----|
| **Pool too small for workload** | Tasks queue up, timeouts | Size max_workers to task count |
| **Wrong pool type for scenario** | High latency or poor scaling | Match pool type to deployment (see table) |
| **Not closing pool after use** | Resource leak, zombie workers | Always `pool_close()` after tasks complete |
| **Using round_robin for related tasks** | Cache misses, no affinity | Use `affinity` selector for related tasks |
| **Ignoring pool health** | Tasks fail silently | Check `pool_health()` before routing |
| **Mixing individual workers and pool** | Confusion, resource waste | Once pool is created, route all tasks through it |

## Related Skills

- **REQUIRED:** `manage-pools` - Explicit pool configuration and management
- **REQUIRED:** `orchestrate-workflow` - Workflow execution that may need pools
- **RELATED:** `ecosystem-awareness` - Repo discovery for task routing targets
- **RELATED:** `auto-coordinate` - Issues that may require pool-based resolution
