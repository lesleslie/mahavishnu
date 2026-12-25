---
status: active
role: canonical
kind: decision
date: 2026-12-25
last_reviewed: 2026-12-25
superseded_by:
blocks_on: []
topic: workflow-outcome-durability
title: "Workflow outcomes stay on the substrate facade; the durable seam is an awaited async write to PostgreSQL"
related:
  - docs/plans/2026-11-01-control-plane-consolidation.md
---

# Workflow outcomes stay on the substrate facade; the durable seam is an awaited async write to PostgreSQL

## Context

The outcome writer (`mahavishnu/core/workflow/outcome_writer.py`) persists
`workflow-results/{workflow_id}/` through the substrate facade
(`mahavishnu/core/substrate.py`), which is a process-local KV today
(`mahavishnu/core/kv_store.py`). Sibling components read the same key
through `mahavishnu_kv_*`, so moving the writer off the facade would break
a cross-component contract. The substrate's `put` is synchronous by
contract; a network-backed durable store cannot go behind it without
either changing that contract or adding an acknowledgement path.

## Decision

The outcome writer **stays on the substrate facade**. The durable seam is:

- **Backend:** PostgreSQL through the repo's existing `EventStore`
  database pool (`mahavishnu/core/database.py`, `core/event_store.py`),
  not the MCP self-call in `core/state_backends/mcp.py` (process-local,
  fire-and-forget).
- **Credential source:** the repo's canonical secret file
  `~/.config/secrets.env` (`DATABASE_URL` /
  `MAHAVISHNU_PERSISTENCE__POSTGRES_URL`); no credential is embedded in
  settings.
- **Transport:** an asyncpg connection pool (same process, direct
  Postgres connection), not an HTTP round-trip to the MCP server.
- **Authentication:** the PostgreSQL role from that credential source,
  scoped to the workflow-results table/schema only.
- **Contract change:** `record_workflow_outcome` becomes **async and
  awaited** by its two callers (`finalize_workflow_execution` and
  `_dispatch_and_record`), which are already async. Finalization awaits
  durability before reporting the workflow terminal. The synchronous
  substrate facade's existing producers are unchanged until the seam is
  wired; the process-local backend remains the fallback.

Write-side validation stays as implemented: an invalid workflow id is
rejected at the writer, increments the `skipped` counter, logs a
warning, and never raises; ids are valid by construction at the mint
site (`core/workflow/id_guard.py` holds the one guard).

## Consequences

- Outcomes survive a process restart once the Postgres backend is wired;
  today they still live only in the process-local KV.
- Wiring the Postgres-backed substrate requires a reachable database and
  the secret file; tests keep the substrate monkeypatched.
