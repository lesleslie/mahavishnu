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

- **Backend:** Oneiric's `PostgresDatabaseAdapter`
  (`oneiric.adapters.database.postgres`, configured with
  `PostgresDatabaseSettings`), per ADR 017's rule that Oneiric is the
  persistence substrate. Not the MCP self-call in
  `core/state_backends/mcp.py` (process-local, fire-and-forget) and not
  the legacy `core/database.py` pool for this new seam.
- **Credential source:** the repo's canonical secret file
  `~/.config/secrets.env` (`DATABASE_URL` /
  `MAHAVISHNU_PERSISTENCE__POSTGRES_URL`) feeding the adapter's `dsn`;
  no credential is embedded in settings.
- **Transport:** the asyncpg pool the Oneiric adapter constructs, owned
  and initialised through the adapter lifecycle (`init()`/`cleanup()`),
  not an HTTP round-trip to the MCP server.
- **Authentication:** the PostgreSQL role from that credential source,
  scoped to the workflow-outcomes table/schema only.
- **Adapter compatibility (checked 2026-12-25):** the installed
  `PostgresDatabaseAdapter` exposes `execute`, `fetch_one`, `fetch_all`,
  `health`, `init` and `cleanup`; it is sufficient for a single-statement
  outcome upsert. It does not expose a transaction context manager, a
  raw pool accessor, or asyncpg's JSONB codec, so the write is one
  upsert with a JSON string (or `$n::jsonb`), and multi-statement
  transactions would need an adapter extension. Mahavishnu's existing
  `core/database.py` pool (JSONB codec, transactions, health/metrics,
  used by `EventStore`, repositories, migrator and search) stays in
  place for those callers; the outcome seam is the first Oneiric
  database consumer.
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

- Wired in `core/workflow/outcome_store.py`: `substrate.aput` writes
  both the local store and the Oneiric adapter when a DSN is resolved,
  the `workflow_outcomes` table is created on first use, and
  `substrate.get` falls back to the durable store for
  `workflow-results/` misses. `record_workflow_outcome` is async and
  awaited by both callers.
- With no DSN configured (env vars first, then `~/.config/secrets.env`)
  the seam stays on the process-local KV fallback, so outcomes do not
  survive a restart until the operator provides a credential.
- Unit tests inject fake adapters and never require a live database; a
  live Postgres verification needs a reachable database and a DSN.
