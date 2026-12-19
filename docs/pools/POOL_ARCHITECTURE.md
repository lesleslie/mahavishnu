# Pool Architecture - Multi-Pool Orchestration for Mahavishnu

## Executive Summary

The pool management architecture enables Mahavishnu to orchestrate worker tasks across multiple pool types, providing:

- **Horizontal scaling** across local, delegated, and cloud resources
- **Intelligent routing** with multiple selection strategies
- **Inter-pool communication** via async message bus
- **Unified memory aggregation** from all pools to Session-Buddy → Akosha

## Architecture Overview

```
┌─────────────────────────────────────────────────────────────────────────┐
│                         Mahavishnu Orchestrator                        │
│                        (Port 8680 - MCP Server)                        │
├─────────────────────────────────────────────────────────────────────────┤
│                                                                         │
│  ┌─────────────────────────────────────────────────────────────────┐    │
│  │                    PoolManager                                    │    │
│  │  • spawn_pool(pool_type, config)                               │    │
│  │  • execute_on_pool(pool_id, task)                              │    │
│  │  • route_task(task, pool_selector)                             │    │
│  │  • aggregate_results(pool_ids)                                 │    │
│  │  • inter_pool_comm: MessageBus                                 │    │
│  └─────────────────────────────────────────────────────────────────┘    │
│                                │                                        │
│           ┌────────────────────┼────────────────────┐                 │
│           ↓                    ↓                    ↓                 │
│  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────┐        │
│  │ MahavishnuPool  │  │SessionBuddyPool│  │   RunPodPool    │        │
│  │   (Direct)      │  │  (Delegated)    │  │   (GPU Cloud)   │        │
│  ├─────────────────┤  ├─────────────────┤  ├─────────────────┤        │
│  │ Wraps          │  │ Delegates to    │  │ Manages        │        │
│  │ WorkerManager  │  │ Session-Buddy   │  │ RunPod Workers │        │
│  └─────────────────┘  └─────────────────┘  └─────────────────┘        │
│           │                    │                    │                 │
│           ↓                    ↓                    ↓                 │
│  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────┐        │
│  │  Local Workers │  │ Session-Buddy   │  │  K8s Pods       │        │
│  │   (Claude)     │  │  Workers (3)    │  │  (Containers)   │        │
│  └─────────────────┘  └─────────────────┘  └─────────────────┘        │
│                                                                         │
│  Memory Flow:                                                          │
│  ┌─────────────────────────────────────────────────────────────────┐    │
│  │                    MemoryAggregator                             │    │
│  │  • collect_pool_memory() → Session-Buddy MCP                   │    │
│  │  • sync_to_akosha()      → Akosha MCP                         │    │
│  │  • cross_pool_search()   → Unified query                      │    │
│  └─────────────────────────────────────────────────────────────────┘    │
└─────────────────────────────────────────────────────────────────────────┘
           │                                    │
           ↓                                    ↓
┌──────────────────────┐            ┌──────────────────────┐
│   Session-Buddy      │            │      Akosha          │
│   (Port 8678)        │            │   (Port 8682)        │
├──────────────────────┤            ├──────────────────────┤
│ • Pool memory        │            │ • Cross-pool         │
│ • Worker results     │            │   pattern detection │
│ • Session context    │            │ • Global analytics   │
└──────────────────────┘            └──────────────────────┘
```

## Why pool types wrap substrates, not delegate to `PoolManager.route_task`

Each pool type is a **leaf substrate wrapper**. They are peers, not children, of `PoolManager`. The pattern is:

| Pool type | Wraps | Substrate type |
|---|---|---|
| `MahavishnuPool` | `WorkerManager` | In-process worker management (CLI/PTY) |
| `SessionBuddyPool` | `CommonMCPClient` | Out-of-process MCP server (`http://localhost:8678/mcp`) |
| `RunPodPool` | `runpod.Endpoint` | GPU serverless SDK |

Each pool implements the same 8 abstract methods on `BasePool` (`start`, `execute_task`, `execute_batch`, `scale`, `health_check`, `get_metrics`, `collect_memory`, `stop`) by delegating to its substrate. **`PoolManager.route_task` does not enter the picture** — it sits above all pool types, picks one pool, and calls `await pool.execute_task(task)`.

If a pool delegated `execute_task` to `PoolManager.route_task`, three problems would emerge:

1. **Circular dependency**: `PoolManager.route_task → pool.execute_task → PoolManager.route_task` (each pool type would have to hold a back-reference to `PoolManager`).
2. **Double quota enforcement**: `route_task` enforces `_QuotaState` once per dispatch. If a pool re-enters `route_task`, quota is consumed twice for one user task.
3. **Selector drift**: `route_task` may override the selector via `_apply_fitness_aware_routing` (`manager.py:703`) and `_apply_queueing_penalty`. A pool that re-enters `route_task` would get a different pool selected than itself.

### Cross-pool routing vs. in-pool dispatch

| Concern | Layer | Owner |
|---|---|---|
| "Which pool should I send this to?" | Cross-pool | `PoolManager.route_task` (selector strategies + fitness + queueing) |
| "How does the chosen pool execute the task?" | In-pool | The pool's substrate (`WorkerManager` / `CommonMCPClient` / `Endpoint`) |
| "How many calls per `CallerKind` per minute?" | Cross-pool | `PoolManager._QuotaState` (per `caller_kind`) |

Mixing layers breaks the contract. Pool types **must** stay as leaf substrate wrappers.

## What "rewrite to use `route_task` shape" would have meant

If you wanted pool types to use `route_task` semantics, you'd need a different design: `PoolManager` as the only entry point (no pool type ever sees `execute_task` from above). That collapses the architecture into a single layer — which means losing the `BasePool` contract, losing peer extensibility (you can't add a new pool type without registering it with `PoolManager`), and breaking every existing pool implementation (`SessionBuddyPool`, `RunPodPool`, `pi_pool`, `gpu_handler_pool`).

That's the architectural alternative, not a "rewrite" of one file.

## Pool Types

### 1. MahavishnuPool (Direct Management)

**Purpose**: Direct worker management by Mahavishnu

**Use Cases**:

- Local development and testing
- Low-latency task execution
- Debugging and monitoring
- CI/CD pipeline automation

**Implementation**:

- Wraps existing `WorkerManager`
- Workers run locally in Mahavishnu's process
- Supports dynamic scaling (min_workers to max_workers)

**Example**:

```python
config = PoolConfig(
    name="local-pool",
    pool_type="mahavishnu",
    min_workers=2,
    max_workers=5,
    worker_type="terminal-pax",
)

pool_id = await pool_mgr.spawn_pool("mahavishnu", config)
result = await pool_mgr.execute_on_pool(pool_id, {"prompt": "Write code"})
```

**The task shape is prompt-shaped; the pool maps it to the worker's
contract.** `{"prompt": ...}` is the pool-level protocol — every caller
builds it (`pool_route_execute`, the coordination executor, the fix
orchestrator). Worker families disagree about what they accept:

| Worker family | Reads | Mechanism |
|---|---|---|
| SHELL (`terminal-claude`, `terminal-pax`) | `prompt` | typed into a live session (`workers/shell_backend.py`) |
| isolated (`terminal-shepherd`) | `task_ref` XOR `command` | a bodyless task or an allowlisted shell command inside the jail (`workers/shepherd_backend.py`) |

`MahavishnuPool.execute_task` performs that mapping at the pool
boundary (`_adapt_task_for_worker`), because the pool owns its workers.
For an isolated worker the task's text **is** the command — and the pool
**fails closed**: it applies the exec guard
(`mahavishnu.workers.validate_command`) to any command it is about to
hand the substrate, whether it derived the command from a prompt or the
caller supplied it. A prompt whose first word is not on the allowlist is
refused at the pool and never reaches the worker, so the guarantee is
*"no unapproved command leaves the pool"*.

Consequence worth knowing: a **natural-language** prompt is not a
command. Prose dispatched to an isolated worker is refused by the guard
with *"Command 'write' is not in the allowed list"*. Prose runs on a
SHELL worker, whose prompt channel is a session, not a command line.

**Which worker types can back a pool** is derived, not curated:
`mahavishnu.workers.registry.pool_capable_worker_types()` returns every
`RuntimeKind.SHELL` registry entry (today `terminal-claude` and
`terminal-pax`),
plus `terminal-shepherd`. Both the CLI
(`mahavishnu pool spawn --worker-type`) and the MCP `pool_spawn` tool
read that one set, so the two surfaces cannot drift apart and a new
registry entry needs no matching allowlist edit. The registry's
`terminal-crow` row is an ACP worker the factory builds, but the pool
layer routes the shell rows and `terminal-shepherd`, so it is not pool-capable.

**Target roster:** `terminal-pax` (coding harness), `terminal-shepherd` (isolated
executor) and `terminal-crow` (ACP agent) are the three workers the fleet
keeps. `terminal-claude` is a transition-only shell row until the
Pax-beside-Claude merge-review pilot agrees; after that the SHELL rows are
`terminal-pax` alone.

The retired backends — `apple-container`, `e2b-sandbox`,
`container-executor` — are not in it: their modules were deleted by
`docs/decisions/2026-09-24-legacy-worker-deprecation.md`. That decision
retired the *isolated* backends only; the SHELL AI-CLI workers were not
retired then and ran live pool tasks throughout. The row review of
2026-12-15 (`docs/decisions/2026-12-14-pax-only-worker-surfaces.md`)
later retired every SHELL row except `terminal-claude`, and the
`gateway-openclaw` row with them; Task 17 added `terminal-pax` on
2026-12-16.

**Targeting a specific pool.** `pool_route_execute` takes
`pool_selector="affinity"` with `pool_affinity="<pool_id>"`, but the
selector is authorization-gated (ADR-014): the router honours a pinned
pool only when the caller's allowlist contains it. The allowlist is
server-side — a wire caller names a pool, never the set of pools it may
use — and comes from the operator's configuration:

```yaml
pools:
  caller_pool_allowlist: ["merge-review", "claude-pool"]
```

or, per process, from the env var ADR-014 names:

```bash
export MAHAVISHNU_PEER_AFFINITY_ALLOWLIST="merge-review,claude-pool"
```

Values are pool **names** (stable across restarts — a pool id is
generated per spawn) or pool ids, and `*` means every currently-registered
pool. The env var overrides the settings value. Both the policy's values
and the caller's `pool_affinity` are resolved to a pool's id before they
are compared, so a name on either side matches a name on the other.

The policy is deliberately **not** keyed on `caller_kind`. That parameter
is quota attribution (which ClientKind bucket a dispatch counts against),
so a policy keyed on it would let a caller choose its own permissions by
choosing a string. It is one operator-level policy for the deployment.

The policy is a **pin gate**, not a dispatch restriction. It names the
pools a caller may *choose*; it does not restrict where the server routes,
because a pool the server chose is not the caller's choice. A pool spawned
by hand is therefore still routable — it just cannot be pinned until the
operator names it. This matters because pools here are spawned on demand
by name, so a policy that also restricted server-chosen pools would have to
name every pool the deployment would ever use, and an ordinary dispatch
would fail with an authorization error about a pool the caller never asked
for.

With no policy declared — the default, and what a settings read failure
yields — the router refuses a pinned pool and makes the choice itself
(`LEAST_LOADED`). That is the fail-closed default. The effective policy is
logged once per process so an operator can see which one is live.

**Pinning a pool for MCP callers.** A wire caller of `pool_route_execute`
never passes an allowlist, so `pools.caller_pool_allowlist` (or the env var)
*is* its allowlist. To make a pool pinnable, add its name to the list and
restart the MCP server — settings are read once per process, and the env
var is read from the server's own environment. The routing reason recorded
for the dispatch (and the log line beside it) tells you which case applied:

| Reason | Log line | Meaning |
|---|---|---|
| `affinity` | `affinity_honored` | The named pool is in the policy; the pin landed. |
| `affinity_allowlist_filtered_fallback` | `affinity_not_in_allowlist` | A policy is declared but does not name this pool; the router chose instead. |
| `affinity_no_caller_allowlist_fallback` | `affinity_no_caller_allowlist` | No policy is declared in this process; the router chose instead. The log line names the setting to add. |

An in-process caller that passes its own `caller_pool_allowlist` to
`route_task` is judged by that set alone; the operator's policy neither
widens nor replaces it.

**Architecture**:

```
┌─────────────────────────────────────┐
│         MahavishnuPool              │
│  ┌───────────────────────────────┐  │
│  │    WorkerManager (EXISTING)   │  │
│  │  • spawn_workers()            │  │
│  │  • execute_task()             │  │
│  │  • execute_batch()            │  │
│  └───────────────────────────────┘  │
│           │                          │
│           ↓                          │
│  ┌───────────────────────────────┐  │
│  │      Local Workers            │  │
│  │  • ShellWorker (Claude)       │  │
│  │  • ShepherdBackendWorker      │  │
│  └───────────────────────────────┘  │
└─────────────────────────────────────┘
```

### 2. SessionBuddyPool (Delegated Management)

**Purpose**: Delegates worker management to Session-Buddy instances

**Use Cases**:

- Distributed worker management
- Remote worker execution
- Session-Buddy memory integration
- Multi-server deployments

**Implementation**:

- Each Session-Buddy instance manages exactly 3 workers
- Communication via MCP protocol (HTTP)
- Fixed worker count (scaling requires spawning more pools)

**Example**:

```python
config = PoolConfig(
    name="delegated-pool",
    pool_type="session-buddy",
)

pool_id = await pool_mgr.spawn_pool("session-buddy", config)
result = await pool_mgr.execute_on_pool(pool_id, {"prompt": "Analyze code"})
```

**Architecture**:

```
┌─────────────────────────────────────┐
│      SessionBuddyPool              │
│  • HTTP MCP client                 │
│  • worker_spawn (3 workers)        │
│  • worker_execute                  │
└─────────────────────────────────────┘
            │ HTTP (MCP)
            ↓
┌───────────────────────┐
│  Session-Buddy MCP    │
│  (Port 8678)          │
├───────────────────────┤
│  WorkerManager        │
│  • 3 workers          │
│  • Memory storage     │
└───────────────────────┘
```

### 3. KubernetesPool — REMOVED 2026-06-23

KubernetesPool was removed as part of the serverless-only pivot. The
project now relies on managed serverless (Cloud Run) and RunPod for
cloud GPU workloads.

The Kubernetes manifest generator that once accompanied it
(`mahavishnu/core/k8s_manifests.py`) was removed on 2026-11-02. It had
no production callers — nothing invoked it to generate documentation,
and no generated manifest was committed — so it was dead weight kept
alive only by its own test file. The pool implementation and the
manifest generator are both gone.
├───────────────────────┤
│ Namespace: mahavishnu│
│ • Jobs │
│ • Pods │
└───────────────────────┘

````

## Pool Routing Strategies

### ROUND_ROBIN

Distributes tasks evenly across all pools in sequence.

**Best For**:

- General load balancing
- Predictable distribution
- Fair task allocation

**Example**:

```python
result = await pool_mgr.route_task(
    {"prompt": "Task"},
    pool_selector=PoolSelector.ROUND_ROBIN,
)
# Routes: pool0 → pool1 → pool2 → pool0 → ...
````

### LEAST_LOADED

Routes to pool with fewest active workers.

**Best For**:

- Optimal resource utilization
- Preventing overload
- Dynamic load balancing

**Example**:

```python
result = await pool_mgr.route_task(
    {"prompt": "Task"},
    pool_selector=PoolSelector.LEAST_LOADED,
)
# Routes to pool with lowest worker count
```

### RANDOM

Randomly selects a pool for each task.

**Best For**:

- Even distribution over time
- Simple strategy
- Avoiding routing patterns

**Example**:

```python
result = await pool_mgr.route_task(
    {"prompt": "Task"},
    pool_selector=PoolSelector.RANDOM,
)
# Routes to random pool
```

### AFFINITY

Routes to same pool for related tasks.

**Best For**:

- Task groups requiring same context
- Caching warm-up
- Stateful operations

**Example**:

```python
result = await pool_mgr.route_task(
    {"prompt": "Follow-up task"},
    pool_selector=PoolSelector.AFFINITY,
    pool_affinity="pool_abc",  # Always route to this pool
)
# Always routes to pool_abc
```

## Inter-Pool Communication

### Message Types

| Message Type | Purpose |
|-------------|---------|
| `TASK_DELEGATE` | Delegate task from one pool to another |
| `RESULT_SHARE` | Share execution result between pools |
| `STATUS_UPDATE` | Broadcast pool status |
| `HEARTBEAT` | Regular health check |
| `POOL_CREATED` | Announce new pool creation |
| `POOL_CLOSED` | Announce pool shutdown |
| `TASK_COMPLETED` | Announce task completion |

### MessageBus API

```python
from mahavishnu.mcp.protocols.message_bus import MessageBus, MessageType

# Create message bus
bus = MessageBus(max_queue_size=1000)


# Subscribe to messages
async def handle_task_delegate(msg):
    print(f"Task from {msg.source_pool_id}: {msg.payload}")


bus.subscribe(MessageType.TASK_DELEGATE, handle_task_delegate)

# Publish message
await bus.publish(
    {
        "type": "task_delegate",
        "source_pool_id": "pool_abc",
        "target_pool_id": "pool_def",
        "task": {"prompt": "Process this"},
    }
)

# Receive messages for specific pool
msg = await bus.receive("pool_def", timeout=5.0)
```

## Memory Architecture

### Memory Flow

```
┌─────────────────────────────────────────────────────────────────┐
│                    Memory Flow Architecture                     │
└─────────────────────────────────────────────────────────────────┘

1. LOCAL POOL MEMORY
   ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────┐
   │ MahavishnuPool  │  │SessionBuddyPool │  │   RunPodPool    │
   ├─────────────────┤  ├─────────────────┤  ├─────────────────┤
   │ • Worker results│  │ • Worker results│  │ • Job logs      │
   │ • Pool metrics  │  │ • Pool metrics  │  │ • Pod status    │
   └────────┬────────┘  └────────┬────────┘  └────────┬────────┘
            │                    │                    │
            └────────────────────┼────────────────────┘
                                 ↓
2. POOL AGGREGATION
   ┌─────────────────────────────────────────────────────────────┐
   │                  MemoryAggregator                           │
   │  • collect_pool_memory() from all pools                    │
   │  • Transform to Session-Buddy format                       │
   │  • Batch insert to Session-Buddy                           │
   └─────────────────────┬───────────────────────────────────────┘
                          ↓ HTTP (MCP)
3. SESSION-BUDDY STORAGE
   ┌─────────────────────────────────────────────────────────────┐
   │              Session-Buddy (Port 8678)                      │
   ├─────────────────────────────────────────────────────────────┤
   │  • store_memory() - Worker executions                       │
   │  • search_conversations() - Cross-pool query               │
   └─────────────────────┬───────────────────────────────────────┘
                          ↓ Periodic sync
4. AKOSHA AGGREGATION
   ┌─────────────────────────────────────────────────────────────┐
   │                  Akosha (Port 8682)                         │
   ├─────────────────────────────────────────────────────────────┤
   │  • Cross-pool pattern detection                            │
   │  • Global analytics across all Session-Buddy instances     │
   └─────────────────────────────────────────────────────────────┘
```

### MemoryAggregator API

```python
from mahavishnu.pools.memory_aggregator import MemoryAggregator

# Initialize aggregator
aggregator = MemoryAggregator(
    session_buddy_url="http://localhost:8678/mcp",
    akosha_url="http://localhost:8682/mcp",
    sync_interval=60.0,  # seconds
)

# Start periodic sync
await aggregator.start_periodic_sync(pool_manager)

# Manual sync
stats = await aggregator.collect_and_sync(pool_manager)
print(f"Synced {stats['memory_items_synced']} items")

# Cross-pool search
results = await aggregator.cross_pool_search(
    query="API implementation",
    pool_manager=pool_manager,
    limit=100,
)
```

## Configuration

### Environment Variables

```bash
# Enable pool management
export MAHAVISHNU_POOLS_ENABLED=true

# Default pool type
export MAHAVISHNU_DEFAULT_POOL_TYPE=mahavishnu

# Pool routing strategy
export MAHAVISHNU_POOL_ROUTING_STRATEGY=least_loaded

# Memory aggregation
export MAHAVISHNU_MEMORY_AGGREGATION_ENABLED=true
export MAHAVISHNU_MEMORY_SYNC_INTERVAL=60

# External services
export MAHAVISHNU_SESSION_BUDDY_POOL_URL=http://localhost:8678/mcp
export MAHAVISHNU_AKOSHA_URL=http://localhost:8682/mcp

# Pool defaults
export MAHAVISHNU_POOL_DEFAULT_MIN_WORKERS=1
export MAHAVISHNU_POOL_DEFAULT_MAX_WORKERS=10
```

### YAML Configuration

**settings/mahavishnu.yaml**:

```yaml
# Pool configuration
pools_enabled: true
default_pool_type: mahavishnu
pool_routing_strategy: least_loaded

# Memory aggregation
memory_aggregation_enabled: true
memory_sync_interval: 60
session_buddy_pool_url: "http://localhost:8678/mcp"
akosha_url: "http://localhost:8682/mcp"

# Pool defaults
pool_default_min_workers: 1
pool_default_max_workers: 10
```

## MCP Tools

### Pool Management Tools

| Tool | Description |
|------|-------------|
| `pool_spawn` | Create new pool |
| `pool_execute` | Execute task on specific pool |
| `pool_route_execute` | Execute with auto-routing |
| `pool_list` | List all active pools |
| `pool_monitor` | Monitor pool metrics |
| `pool_scale` | Scale pool worker count |
| `pool_close` | Close specific pool |
| `pool_close_all` | Close all pools |
| `pool_health` | Get health status |
| `pool_search_memory` | Search memory across pools |

### MCP Tool Examples

```python
# Spawn pool
result = await mcp.call_tool(
    "pool_spawn",
    {
        "pool_type": "mahavishnu",
        "name": "local",
        "min_workers": 2,
        "max_workers": 5,
    },
)

# Execute with auto-routing
result = await mcp.call_tool(
    "pool_route_execute",
    {
        "prompt": "Write tests",
        "pool_selector": "least_loaded",
    },
)

# List pools
pools = await mcp.call_tool("pool_list", {})

# Health check
health = await mcp.call_tool("pool_health", {})

# Search memory
results = await mcp.call_tool(
    "pool_search_memory",
    {
        "query": "API implementation",
        "limit": 50,
    },
)
```

## Performance Considerations

### Pool Selection Overhead

- **Routing**: < 10ms overhead per task
- **MessageBus**: Async, non-blocking
- **Memory Aggregation**: Batch operations every 60s

### Scaling Limits

- **Maximum Pools**: 100+ concurrent pools
- **Maximum Workers per Pool**: 100 (configurable)
- **Total Concurrent Tasks**: 10,000+ across all pools

### Resource Usage

- **Memory**: ~50MB per pool (base) + worker memory
- **CPU**: Minimal for idle pools
- **Network**: Session-Buddy pools require HTTP connection

## Best Practices

### 1. Pool Type Selection

- **Local Development**: Use `MahavishnuPool`
- **Production**: Use `SessionBuddyPool` for distributed execution
- **Cloud GPU**: Use `RunPodPool` for serverless GPU workloads

### 2. Routing Strategy

- **Default**: Use `LEAST_LOADED` for optimal resource utilization
- **Stateful**: Use `AFFINITY` for related tasks
- **Fair Distribution**: Use `ROUND_ROBIN` for even load spread

### 3. Memory Management

- Enable periodic sync for long-running pools
- Use `cross_pool_search` for unified query
- Monitor memory usage via `pool_monitor`

### 4. Scaling

- Start with minimum workers
- Scale based on load metrics
- Use `pool_health` to monitor before scaling

## Troubleshooting

### Pool Won't Start

```bash
# Check if pools enabled
mahavishnu pool health

# Check configuration
echo $MAHAVISHNU_POOLS_ENABLED

# View logs
tail -f /tmp/mahavishnu.log
```

### Tasks Not Executing

```bash
# Check pool health
mahavishnu pool health

# List active pools
mahavishnu pool list

# Check worker counts
mahavishnu pool monitor
```

### Memory Not Syncing

```bash
# Check Session-Buddy connection
curl http://localhost:8678/mcp/health

# Check Akosha connection
curl http://localhost:8682/mcp/health

# View memory stats
mahavishnu pool search-memory --query "test"
```

## Migration Guide

See [POOL_MIGRATION.md](POOL_MIGRATION.md) for:

- Migrating from WorkerManager to pools
- Example workflows
- Best practices
- Common pitfalls

## Future Enhancements

- [ ] Custom pool type plugins
- [ ] Advanced scheduling algorithms
- [ ] Pool federation across multiple Mahavishnu instances
- [ ] GPU worker pools for ML workloads
- [ ] Cost optimization algorithms

## References

- [BasePool API](#basepool-api)
- [PoolManager API](#poolmanager-api)
- [MemoryAggregator API](#memoryaggregator-api)
- Implementation Progress
