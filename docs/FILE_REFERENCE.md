# File Reference Guide

## Core Application

- `mahavishnu/core/app.py` — MahavishnuApp class
- `mahavishnu/core/config.py` — MahavishnuSettings (Oneiric-based)
- `mahavishnu/core/adapters/base.py` — OrchestratorAdapter interface
- `mahavishnu/core/errors.py` — Custom exception hierarchy
- `mahavishnu/core/repo_models.py` — Repository metadata structures

## MCP & WebSocket

- `mahavishnu/mcp/server_core.py` — FastMCP server (the canonical entry point)
- `mahavishnu/mcp/server.py` — Thin re-export wrapper around `server_core.py` (exposes `build_mahavishnu_mcp_server` for in-process use)
- `mahavishnu/websocket/server.py` — Real-time updates
- `mahavishnu/mcp/tools/` — Tool implementations
  - `pool_tools.py` — Pool management (10 tools)
  - `worker_tools.py` — Worker orchestration (9 tools)
  - `repository_messaging_tools.py` — Inter-repo messaging (7 tools)
  - `otel_tools.py` — OpenTelemetry trace ingestion (5 tools)
  - `session_buddy_tools.py` — Session-Buddy integration (9 tools)

## Pool Management

- `mahavishnu/pools/manager.py` — Multi-pool orchestration
- `mahavishnu/pools/mahavishnu_pool.py` — Direct worker management
- `mahavishnu/pools/session_buddy_pool.py` — Delegated pool
- `mahavishnu/pools/runpod_pool.py` — GPU cloud pool
- `mahavishnu/pools/memory_aggregator.py` — Cross-pool memory sync
- `mahavishnu/pools/websocket/` — Real-time pool events

## Workers & Terminal

- `mahavishnu/workers/manager.py` — Worker lifecycle
- `mahavishnu/workers/base.py` — Abstract worker interface (re-exports `WorkerStatus` from `mahavishnu/core/status.py`)
- `mahavishnu/workers/cloud_worker.py` — OpenAI-compatible cloud worker (MiniMax defaults; routing now lives in `mahavishnu/core/model_routing.py`)
- `mahavishnu/workers/shepherd_backend.py` — OS-level syscall-jail isolated worker (post-Phase-4.5b; only remaining isolated-worker backend per `docs/decisions/2026-09-24-legacy-worker-deprecation.md`)
- `mahavishnu/workers/registry.py` — `WORKER_REGISTRY` + `WorkerCategory` + `WorkerConfig`
- `mahavishnu/terminal/manager.py` — Terminal session management
- `mahavishnu/terminal/adapters/` — Terminal adapter implementations (tmux, mock, crow, base)

## Data Ingestion

- `mahavishnu/ingesters/otel_ingester.py` — Trace ingestion with pgvector
- `mahavishnu/ingesters/content_ingester.py` — Web/book/blog ingestion
- `mahavishnu/ingesters/quality_scorer.py` — Content quality scoring

## CLI Sub-commands

- `mahavishnu/cli/backup_cli.py` — Backup/recovery commands
- `mahavishnu/cli/coordination_cli.py` — Issues/todos/dependencies
- `mahavishnu/cli/ecosystem_cli.py` — Repository management
- `mahavishnu/cli/ingestion_cli.py` — Content ingestion
- `mahavishnu/cli/metrics_cli.py` — Observability metrics
- `mahavishnu/cli/monitoring_cli.py` — Health monitoring
- `mahavishnu/cli/production_cli.py` — Production readiness
- `mahavishnu/cli/quality_cli.py` — Quality evaluation
- `mahavishnu/cli/routing_cli.py` — Adaptive routing system

## Routing System

- `mahavishnu/core/routing_metrics.py` — Prometheus metrics collection (`RoutingMetrics` singleton + collection)
- `mahavishnu/core/routing_alerts.py` — Alert generation and handling

## Configuration & Architecture

- `settings/ecosystem.yaml` — Repository manifest (**gitignored, local-only**; the tracked template is `settings/ecosystem.yaml.example`)
- `settings/mahavishnu.yaml` — Main configuration (committed)
- `settings/local.yaml` — Local overrides (gitignored)
- `settings/models.yaml` — LLM provider routing (its `task_routing` blocks are live)
- `docs/adr/` — Architecture Decision Records
- `docs/plans/` — Implementation plans

## Examples

All examples in `examples/` directory are runnable:

- `websocket_integration.py` — WebSocket server integration
- `pool_monitoring_demo.py` — Pool monitoring with WebSocket
- `web_ingestion_example.py` — Webpage ingestion
- `book_ingestion_example.py` — PDF/EPUB ingestion
- `otel_ingester_example.py` — OpenTelemetry trace ingestion
- `cli_ingestion_examples.sh` — CLI ingestion commands
