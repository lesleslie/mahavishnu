# Adaptive Routing System

> **Note**: Refreshed on 2026-10-30 after the standalone MCP server component was retired (2026-09-20). Runtime references (ports, CLI flags, config blocks) now describe the current Oneiric-backed substrate.

Mahavishnu implements intelligent adaptive routing with statistical learning and cost optimization.

## Routing Components

**StatisticalRouter**: Analyzes adapter performance and generates preference orders based on historical data.

**CostOptimizer**: Pareto frontier analysis for multi-objective optimization (cost vs latency vs success rate).

**TaskRouter**: Coordinates adapters with fallback chains and graceful degradation when primary adapters fail.

**ExecutionTracker**: Storage-agnostic metrics collection with batch writes and TTL cleanup.

**Lazy metric initialization**: Prevents duplicate Prometheus registration errors by deferring metric setup.

## Monitoring & Alerting

**Routing Metrics** (`mahavishnu/core/routing_metrics.py`):

- Prometheus metrics on the main HTTP port 8680, alongside every other
  mahavishnu metric family (`/metrics`). The dedicated
  `monitoring.routing_metrics_port` (9091) is **deprecated** and nothing
  listens on it — the routing collectors register in the shared
  `prometheus_client` registry that the 8680 `/metrics` route renders.
- Counter metrics: decisions, executions, fallbacks, costs, budget alerts, A/B test events
- Histogram metrics: routing latency, adapter latency, fallback chain length, cost distribution
- Gauge metrics: current costs, active experiments

**Alerting System** (`mahavishnu/core/routing_alerts.py`):

- Adapter degradation detection (success rate < 95%)
- Cost spike detection (2x multiplier triggers alert)
- Excessive fallback detection (> 10% rate)
- Alert handlers: Logging, Webhook (Slack/PagerDuty/etc.)
- Background evaluation loop (60s intervals)

## Grafana Dashboard

Pre-built dashboard at `docs/grafana/Routing_Monitoring.json`:

1. Open Grafana: `http://localhost:3000`
2. Dashboards → Import → Upload `Routing_Monitoring.json`
3. Select Prometheus datasource: the one pointing at your Prometheus
   server (`http://localhost:9090` for a native install). See
   `monitoring/QUICKSTART.md` — the datasource must exist before any of
   these panels can query anything.
4. View 12 panels: routing decisions, success rates, latency percentiles, fallbacks, costs, budgets, A/B tests

## Metrics API

```python
from mahavishnu.core.routing_metrics import get_routing_metrics

metrics = get_routing_metrics()  # Lazy singleton pattern

# Metrics server starts automatically with MahavishnuApp
# Available at: http://localhost:8680/metrics
```

## Routing Configuration

There is no `routing:` settings block — `MahavishnuSettings` has no such
field. The routing-relevant settings live on the `pools:` and `monitoring:`
blocks. In `settings/mahavishnu.yaml`:

```yaml
pools:
  routing_strategy: "least_loaded"  # round_robin, least_loaded, random, affinity, peer_affinity

# Optional — the shipped config ships no `monitoring:` block and takes the
# model defaults (routing_metrics_enabled=True, routing_metrics_port=9091).
monitoring:
  routing_metrics_enabled: true   # register the routing collectors on the shared /metrics route
  routing_metrics_port: 9091      # deprecated; nothing listens on it
```

The `PoolSelector` strategies are `round_robin`, `least_loaded`, `random`,
`affinity`, `peer_affinity` and `size_aware`
(`mahavishnu/pools/manager.py:55-74`).

`least_loaded` measures the work a pool is carrying right now — the
tasks running in it — not the number of workers it has. A pool with
eight idle workers is less loaded than a pool with two workers both
running a task. When several pools carry the same load the choice
rotates among them, so an idle fleet spreads its work instead of
sending every task to the same pool.

`size_aware` weighs the work a pool is carrying by the duration the
caller expects, so a long task is not handed to a pool already running
long work. It reads the estimate from the route request's
`estimated_duration_seconds`; a task without one contributes the
default estimate. It is additive — the other selectors keep their
behaviour.

See `docs/plans/.archive/2026-05-10-minimax27-provider-migration.md` for
task-to-model routing details. (That plan is archived — `docs/plans/.archive/`
is gitignored — so it is present only in a working checkout, not in a fresh
clone.)

## Bodai Observability — Component Survey

Claude Code's "observe Bodai" surface (Phase 6 of the ultracode
integration wiring plan) reads from Oneiric EventBridge — not from
per-component WebSockets. See
`docs/decisions/bodai-observability-pattern.md` for the full rule.

The table below classifies each component's existing observability
surface and tells you whether Phase 6 will consume it directly,
republish it through EventBridge, or leave it untouched per the
Convergence Plan §4 ownership rules.

| Component | Port | Raw surface | Phase 6 verdict |
|---|---|---|---|
| **Mahavishnu** | 8680 | `ws://localhost:8690` — workflow/pool/worker/global channels | Phase 6A subscriber + 6.2c publisher shipped (commit b7072f6 + Phase 6 close). |
| **Akosha** | 8682 | `akosha/websocket/server.py:431` — metrics channel | Phase 6B slash command reads queue; publisher is cross-repo work (6.2a, not started). |
| **Crackerjack** | 8676 | `crackerjack/websocket/server.py:266-281` — test_started/completed | Phase 6B slash command reads queue; publisher is cross-repo work (6.2b, not started). |
| ~~**MCP store**~~ | ~~8683~~ | *Removed 2026-09-20* | The standalone MCP server was retired; the substrate's role is now handled by Oneiric. |
| **Session-Buddy** | 8678 | Slack/Signal/terminal events via `event_models.py` | Intentional per Convergence Plan §4 — no general surface exists. (unchanged) |

**Live surface (today):** Claude Code reads activity from Oneiric
EventBridge via the PostToolUse hook at
`.claude/hooks/bodai-activity-post-tool-use.py` (wired in
`.claude/settings.json`). The earlier Mahavishnu-only WebSocket hook
at `.claude/hooks/mahavishnu-activity-stream.py` has been removed —
`find` for `*activity-stream*` returns zero files.

**Still open:** Akosha and Crackerjack publish their events to
EventBridge under the canonical envelope from Convergence Plan C2 —
that publisher work (Phase 6.2a / 6.2b) is cross-repo and not
started, so only the Mahavishnu side surfaces activity today.
