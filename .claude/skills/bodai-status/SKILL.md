---
name: bodai-status
title: Bodai Status
owner: Delivery Operations
last_reviewed: '2026-11-28'
status: active
id: 01a221fdebf277bba7a8dd4bc5593f96
category: monitoring
description: '"Auto-trigger skill that surfaces cross-component Bodai activity (Mahavishnu, Akosha, Crackerjack) when the user asks "what is Bodai doing?", "show me activity", or similar phrasings. Calls the mahavishnu_get_bodai_status MCP tool, which reads the Oneiric EventBridge stream (Redis Streams). Use this for the cross-component view; use the mahavishnu-status skill for Mahavishnu-only."'
---

# Bodai Status (auto-trigger)

Visibility surface for cross-component Bodai activity (Mahavishnu + Akosha +
Crackerjack). Fires when the user wants visibility across the ecosystem, rather
than dispatch or single-component status.

## When to use

This skill is **observation**, not **dispatch**. Trigger when the user wants
cross-component visibility, e.g.:

- "What is Bodai doing right now?"
- "Show me cross-component activity."
- "Are there any workflows / aggregations / test runs in progress?"
- "What has Akosha or Crackerjack surfaced recently?"

The skill is *not* for requests like "dispatch this to Mahavishnu" (use
`/vishnu`) or "what is the pool status" (use the `mahavishnu-status` skill).

## Behavior

When this skill fires, call the MCP tool
`mcp__mahavishnu__mahavishnu_get_bodai_status` (`count=100`) and render
the returned `sources` as a markdown table per component. The tool reads
the **newest** envelopes on the Oneiric EventBridge stream and groups them
by the publishing source (Mahavishnu, Akosha, Crackerjack); each envelope
carries the canonical Oneiric fields — `topic`, `payload`, `headers` —
with the source in `headers["source"]`.

The tool reports `bus_reachable`. When it is `False`, report no recent
activity — not an error. The skill is safe to fire at any time.

Do not re-implement the read in Python. The tool is the capability; the
skill is the trigger.

## Distinction from the `mahavishnu-status` skill

| Surface | Purpose | Effect |
|-------------------|------------------------------------------|---------------------------------------------------------------|
| `mahavishnu-status` skill | Observe / *show state* of Mahavishnu only | Surfaces pool health, workflow metrics, dispatch status (Mahavishnu-only) |
| `bodai-status` skill | Observe / *show state* across Bodai | Surfaces merged events from Mahavishnu + Akosha + Crackerjack via the unified EventBridge stream |

Use the `mahavishnu-status` skill for "is Mahavishnu healthy" or "what's running on
Mahavishnu" (Mahavishnu-only view). Use `bodai-status` for "what has anyone
done recently" — the cross-component view that captures Akosha aggregations,
Crackerjack test runs, and Mahavishnu workflows in one timeline.

## Plan Index reads

When the user asks about plan-level activity (e.g., "what plans are
in flight?", "show me the plan index"), the skill calls
`mcp__mahavishnu__mahavishnu_plan_list({status: "active"})` (FULL profile only,
auth-gated). On degraded MCP response, fall back to filesystem
read of `docs/plans/PLAN_INDEX.md`.

See `docs/feature-tracking/plan-index-metadata.md` §Read
paths for the full read-path contract.

## Where to find more

- MCP tool: `mcp__mahavishnu__mahavishnu_get_bodai_status` — reads the bus
  and groups the envelopes by source.
- Bodai event subscriber: `mahavishnu/core/events/bodai_subscriber.py`
  (Phase 6A) — consumes `bodai:events` from Oneiric EventBridge.
  `read_bodai_events_since()` is the reader this skill's data comes from;
  Phase 12a Task 5 made the Redis stream the single source of truth for
  this view.
- Plan: `docs/plans/2026-07-11-phase-6-bodai-observability.md` §Phase 6.3.
