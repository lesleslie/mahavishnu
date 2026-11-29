---
name: mahavishnu-status
title: Mahavishnu Status
owner: Observability Guild
last_reviewed: '2026-11-28'
status: active
id: 01a221fd8df470dd9ab6593c18a52c24
category: monitoring
description: >-
  "Auto-trigger skill that surfaces Mahavishnu pool, verification, and dispatch status
  when the user asks "are workers running?", "what is the pool status?", or similar
  phrasings. Use this for visibility into Mahavishnu without leaving the current session."
---

# Mahavishnu Status (auto-trigger)

Visibility surface for Mahavishnu worker activity. Fires when the user asks
"what is happening in Mahavishnu?" rather than "do something in Mahavishnu."

## When to use

This skill is **observation**, not **dispatch**. Trigger when the user wants
visibility, e.g.:

- "Are any workers running?"
- "What is the pool status?"
- "Show me Mahavishnu activity."
- "What is Mahavishnu doing right now?"
- "Is anything queued / pending / failed?"
- "Surface pool / worker / dispatch metrics."

The skill is *not* for requests like "dispatch this to Mahavishnu" or "run
the workers on X" — those use `mcp__mahavishnu__mahavishnu_execute_capability` (or the
`mahavishnu-orchestrator` subagent for forced delegation).

## Behavior

When this skill fires, surface Mahavishnu status by calling, in order:

```
mcp__mahavishnu__mahavishnu_pool_list
mcp__mahavishnu__mahavishnu_pool_health
mcp__mahavishnu__mahavishnu_mcp_get_metrics
```

…and render a compact, formatted status table to the conversation. The
user sees pool health, pending work, and any verification or dispatch
alerts without leaving the session or opening a second terminal.

If the Mahavishnu server is unreachable or no pools are registered, surface
that explicitly — do not invent status.

### Verification and dispatch metrics

Two of the five sections the retired `commands/mahavishnu-status.md`
rendered are backed by the Mahavishnu key-value store rather than by a
dedicated status tool. Read them with the store's own MCP tool — the
prefixes are the same ones `mahavishnu metrics verification` and
`mahavishnu metrics dispatch` read:

```
mcp__mahavishnu__mahavishnu_kv_list(prefix="verification/")
mcp__mahavishnu__mahavishnu_kv_list(prefix="routing-decisions/")
```

Each returns `{"ok": true, "items": [{"key", "value"}, ...], "count": N}`.
The `verification/` records carry a consensus verdict per verification
(the distribution across accept/reject/escalate, and whether the verdict
persisted); the `routing-decisions/` records carry the dispatch routing
decisions (caller kind, async-callback flag, quota and
result-write-failure counters).

Render each into its own table section:

| Section | Source |
|---|---|
| Pool Status | `mahavishnu_pool_list` — one row per pool (pool_id, type, worker count, status) |
| Pool Health | `mahavishnu_pool_health` — one row per pool with its health summary |
| Recent Activity | `mahavishnu_mcp_get_metrics` — recent workflow / execution counts |
| Verification | `mahavishnu_kv_list(prefix="verification/")` — consensus distribution and persist failures |
| Dispatch | `mahavishnu_kv_list(prefix="routing-decisions/")` — routing decisions, quota and result-write-failure counters |

A prefix that returns no items renders a single placeholder row
(`| verification | no records in the window |`) rather than disappearing —
an empty store and an unwired section are different states, and the
reader is entitled to know which one they are seeing. The same applies
if the call is denied: say the section was not readable, do not render it
as empty.

## Distinction from the Mahavishnu orchestration skill

| Surface | Purpose | Effect |
|----------------------|---------------------------------------|---------------------------------|
| `mcp__mahavishnu__mahavishnu_execute_capability` | Dispatch / *do work* through Mahavishnu | Plans and emits an ExecutionDAG from a `CapabilitySpec` |
| `mahavishnu_pool_list` / `mahavishnu_pool_health` / `mahavishnu_mcp_get_metrics` | Observe / *show state* of Mahavishnu | Surface pool, workflow, dispatch metrics |
| `mahavishnu_kv_list` | Observe / *show state* of Mahavishnu | Read the verification and routing-decision records behind the Verification and Dispatch sections |
| `mahavishnu-orchestrator` (subagent) | Forced delegation with tool isolation | Same as the dispatch tools but with strict `tools:` frontmatter |

If the user says "run X on Mahavishnu" → use the `mcp__mahavishnu__*` dispatch tools.
If the user says "what's running on Mahavishnu" → this skill → the status tools above.

## Plan Index reads

When the user asks about plan-level activity (e.g., "what plans are
in flight?", "show me the plan index"), the skill calls
`mcp__mahavishnu__mahavishnu_plan_list({status: "active"})` (FULL profile only,
auth-gated). On degraded MCP response, fall back to filesystem
read of `docs/plans/PLAN_INDEX.md`.

See `docs/feature-tracking/plan-index-metadata.md` §Read
paths for the full read-path contract.

## Where to find more

- Status tools: `mcp__mahavishnu__mahavishnu_pool_list`,
  `mahavishnu_pool_health`, `mahavishnu_mcp_get_metrics`,
  `mahavishnu_kv_list`.
- Activity surfacing hook: `.claude/hooks/bodai-activity-post-tool-use.py`
  — surfaces per-event summaries streamed from `ws://localhost:8690`. (The
  earlier `.claude/hooks/mahavishnu-activity-stream.py` named here was
  deleted; `find` for it returns zero files.)
- Plan: the ultracode integration wiring plan §Phase 5 — archived and
  untracked, indexed by `docs/archive-index.md`.
