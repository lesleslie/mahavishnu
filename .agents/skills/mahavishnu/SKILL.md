---
name: mahavishnu
title: Mahavishnu Routing
owner: Developer Enablement Guild
last_reviewed: '2026-11-28'
status: active
id: 01a221fd8df973078e86aa79b4f82e76
category: automation
description: >-
  Route a coding task through Mahavishnu worker pools for observability and cross-server
  delegation. Use this when the user wants the work to appear in ecosystem observability
  (Oneiric, Akosha) or run on a specific pool.
---

# Mahavishnu Orchestration (auto-trigger)

When the user asks Claude to route work through Mahavishnu (e.g., "use mahavishnu
for this", "route through the orchestrator"), dispatch `<task>` through Mahavishnu
rather than running it locally.

## Behavior

1. **Parse the task** from the invocation argument. If no task follows the
   command, ask the user what to route.

2. **Pick the entry point.**

   - **Dispatch** → `mcp__mahavishnu__mahavishnu_pool_route_execute(prompt=..., pool_selector="least_loaded")`.
   - **Plan only** → `mcp__mahavishnu__mahavishnu_execute_capability(requires=["engine:rag-retrieve", "worker:ai-context"], prompt=...)` compiles an ExecutionDAG and returns `status="planned"` with a `trace_id`. It dispatches nothing and returns no `workflow_id`.

3. **Provide a clear dispatch prompt.** Refine the user's raw task into
   a prompt that includes:

   - Goal
   - Target repos or paths
   - Constraints (tests to run, files to skip, etc.)
   - Expected output

4. **Surface the result** to the user: the dispatch result, or the plan's `status` and `trace_id` when the planner was used.

5. **Fall back gracefully.** If `mcp__mahavishnu__mahavishnu_pool_health` reports `status="unhealthy"` — or `pool_status="unhealthy"`, the pool fleet's own verdict — or the planner returns `status="rejected"`, tell the user Mahavishnu is unavailable and ask whether to proceed locally (with no observability) or wait. A `degraded` verdict is not unavailability: the fleet is still serving, so say what is degraded and carry on.

## What this skill is NOT

- This is **not** a permission to bypass the orchestrator's review. If
  the task is high-stakes (cross-repo refactor, version bump, publish),
  the verification gate still runs.
- This is **not** a replacement for CLAUDE.md's Tool Preferences. It is
  a shortcut for users who want to *force* Mahavishnu on a specific task.

## Examples

```
mahavishnu: run the test suite
mahavishnu: refactor the auth module to use Pydantic v2
mahavishnu: deploy this branch to staging
mahavishnu: audit this repo for security issues
```

## When to use this skill vs. just letting Claude pick

Use the Mahavishnu dispatch tools when:

- The user explicitly wants the work routed through Mahavishnu
- The user wants the work to appear in ecosystem observability
- The work should be auditable / replayable

Let Claude pick tools normally when:

- The task is trivial (\<5 lines, conversation-local)
- The task is exploratory (read-only discovery)
- The user did not indicate a preference for observability
