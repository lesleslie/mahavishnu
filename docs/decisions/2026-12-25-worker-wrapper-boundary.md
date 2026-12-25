---
status: active
role: canonical
kind: decision
date: 2026-12-25
last_reviewed: 2026-12-25
superseded_by:
blocks_on: []
topic: worker-wrapper
title: "The worker adapter wraps WorkerManager, not a pool; pool selection stays at the PoolManager lane"
related:
  - docs/plans/2026-11-01-control-plane-consolidation.md
  - docs/pools/POOL_ARCHITECTURE.md
---

# The worker adapter wraps WorkerManager, not a pool; pool selection stays at the PoolManager lane

## Context

Control-plane Phase 3 task 8 considered letting the worker adapter own a
pool. Two structural facts rule that out:

- Pool selection, scaling, per-`CallerKind` quota, fitness-aware routing and
  queueing all live in `PoolManager`, above the pool. A pool constructed
  inside the adapter would be invisible to `PoolManager`.
- `core/bootstrap.py` derives `app._worker_manager` from
  `worker_adapter.worker_manager`, and `mcp/bootstrap.py` skips
  `register_worker_tools` when that is `None`. Dropping it would silently
  remove nine worker MCP tools and zero the `workers_running` gauge.

## Decision

The worker adapter keeps wrapping `WorkerManager` as the leaf substrate it
already is. Pool selection and scaling stay at the lane level: a workflow
stage dispatches through `PoolManager.route_task`, and workflow identity
comes from the orchestration layer as an opaque correlation id. This
preserves the "pool types wrap substrates" invariant and keeps the worker
MCP tools registered.
