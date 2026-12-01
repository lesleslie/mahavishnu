# Pool Management Reference

## Pool Types

**MahavishnuPool** — Direct local worker management. Low-latency task execution, dynamic scaling (min_workers to max_workers). Use for: local development, debugging, CI/CD.

**SessionBuddyPool** — Delegated to Session-Buddy instances. Each instance manages exactly 3 workers. Remote execution via MCP. Use for: distributed workloads, multi-server deployments.

**PiPool** — Model-agnostic agent pool. One-shot `npx @earendil-works/pi-coding-agent <prompt>` subprocesses, one per task; no long-lived subprocess and no `--rpc` bridge. One logical worker — `scale(n>1)` raises `NotImplementedError`. Use for: running the Pi coding agent from Mahavishnu.

**RunPodPool** — GPU cloud pool against a pre-existing RunPod serverless endpoint (runpod SDK 2.0 client). Cold start 30-60s on first invocation. Use for: GPU/ML workloads and VISION / REASONING batch work.

**KubernetesPool** — Removed (Option B). Was for production deployments with K8s infrastructure; replaced by RunPodPool for cloud execution.

## Architecture

| Module | Location | Purpose | Scope |
|--------|----------|---------|-------|
| **Multi-pool orchestration** | `mahavishnu/pools/` | Task distribution across pool types | Cross-server, auto-scaling |
| **Terminal adapter registry** | `mahavishnu/terminal/adapters/` | Terminal adapter implementations (tmux, mock, crow) | Local development only |
| **Process pool executor** | `mahavishnu/core/process_pool_executor.py` | CPU-bound operation offload | Single-process |

## Configuration

Enable in `settings/mahavishnu.yaml`:

```yaml
# Pool management (nested under pools:)
pools:
  enabled: true
  default_type: "mahavishnu"
  routing_strategy: "least_loaded"  # round_robin, least_loaded, random, affinity, peer_affinity, size_aware
  min_workers: 1
  max_workers: 10
  memory_aggregation_enabled: true
  memory_sync_interval: 60
  session_buddy_url: "http://localhost:8678/mcp"
  akosha_url: "http://localhost:8682/mcp"
```

There is no `pool_websocket_enabled` / `pool_websocket_port` setting: the pool
broadcaster attaches to the shared Mahavishnu WebSocket server
(`create_broadcaster(websocket_server=...)` in
`mahavishnu/pools/websocket/broadcaster.py`).

## Key Features

- **Auto-routing**: 6 strategies (round_robin, least_loaded, random, affinity, peer_affinity, size_aware)
- **Inter-pool communication**: Async message bus for coordination
- **Memory aggregation**: Automatic sync from pools → Session-Buddy → Akosha
- **Dynamic scaling**: Scale pools up/down based on load
- **Health monitoring**: Track pool and worker status
- **WebSocket broadcasting**: Real-time pool events to connected clients

## Documentation

- [Pool Architecture](POOL_ARCHITECTURE.md) — Complete design guide
- [Pool Migration](POOL_MIGRATION.md) — From WorkerManager to pools
- [MCP Tools Spec](../mcp/MCP_TOOLS_SPECIFICATION.md) — Pool MCP tool reference

## Usage

```python
from mahavishnu.pools import PoolManager, PoolConfig, PoolSelector

# Spawn pool
config = PoolConfig(name="local", pool_type="mahavishnu", min_workers=2, max_workers=5)
pool_id = await pool_mgr.spawn_pool("mahavishnu", config)

# Execute task
result = await pool_mgr.execute_on_pool(pool_id, {"prompt": "Write code"})

# Auto-route to best pool
result = await pool_mgr.route_task(
    {"prompt": "Write tests"},
    pool_selector=PoolSelector.LEAST_LOADED,
)
```

## Sizing semantics by pool type

> **Sizing note (2026-10-09):** When spawning a `session-buddy` pool via `mcp__mahavishnu__mahavishnu_pool_spawn`, the `min_workers` and `max_workers` parameters are accepted for API consistency but **ignored** by the underlying substrate. `SessionBuddyPool` is fixed at 3 workers per instance. The new tool returns `status="warning"` with a structured message when sizing params are passed for a non-`mahavishnu` pool. Only `mahavishnu` pool type honors caller-provided sizing.

```
```
