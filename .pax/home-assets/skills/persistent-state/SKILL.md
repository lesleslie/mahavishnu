---
name: persistent-state
description: >-
  Proactive durable storage skill. Use automatically when state needs to survive beyond the
  current session. Captures notes through the Mahavishnu jot store, tracks metrics over time
  through the observability feeds, manages adapters through the Oneiric registry, and records
  service lifecycle events through the Mahavishnu ecosystem registry. NOT user-invoked — Claude
  activates this autonomously at "durability moments."
---

# Persistent State

## Overview

## Available MCP Servers

| Server | Port | Context Mode | Relevant Tools | Default Timeout |
|--------|------|-------------|---------------|----------------|
| mahavishnu | 8680 | grep | mcp\_\_mahavishnu\_\_mahavishnu_jot_add, mcp\_\_mahavishnu\_\_mahavishnu_jot_search, mcp\_\_mahavishnu\_\_mahavishnu_record_event, mcp\_\_mahavishnu\_\_mahavishnu_upsert_service | 30s |
| oneiric | 8681 | grep | mcp\_\_oneiric\_\_oneiric_list_adapters, mcp\_\_oneiric\_\_oneiric_get_adapter, mcp\_\_oneiric\_\_oneiric_validate_adapter | 30s |
| session-buddy | 8678 | grep | mcp\_\_session-buddy\_\_session_buddy_store_reflection, mcp\_\_session-buddy\_\_session_buddy_quick_search | 30s |

State that should survive session restarts deserves durable storage, not in-memory variables or temp files. This skill teaches Claude to use the fleet's durable stores whenever it encounters a "durability moment" — any point where ephemeral state would be more valuable if persisted.

**Core principle:** Will I need this after the session ends? If yes, persist it. If no, in-memory is fine.

The fleet provides four storage capabilities, each suited to different types of state:

| Capability | Home | Best For | Example |
|---|---|---|---|
| Note store | Mahavishnu jot store | Short-lived state, follow-ups, captured context | Deferred work, a decision worth remembering |
| Knowledge store | Session-Buddy reflections | What was learned, searchable by meaning | A fix and the reasoning behind it |
| Adapter registry | Oneiric MCP server | Adapter discovery, validation, health | Which adapters exist, are they healthy |
| Service registry | Mahavishnu ecosystem registry | Service lifecycle, status tracking | Service start/stop, deployments, health changes |

Metrics that change over time are not written by hand — they are read from the observability feeds that the components already publish.

## Activation

**Reactive** — triggers automatically when Claude is about to:

- Capture a note, follow-up or decision that should survive session restart
- Store what was learned so a later session can find it by meaning
- Track a metric or value that changes over time
- Discover, validate, or manage an adapter in the ecosystem
- Record a service lifecycle event (startup, shutdown, health change)

**Not a slash command.** Claude uses this autonomously.

**Trigger pattern:** The skill fires at "durability moments" — any point where Claude is about to create ephemeral state that would be more valuable if persisted.

## Quick Reference

```
# Note store (Mahavishnu jot)
jot_add(text)                    # Capture a note
jot_search(query)                # Lexical substring search
jot_list(status)                 # List notes, newest first
jot_show(id)                     # Read one note in full
jot_edit(id, text)               # Amend a note
jot_defer(id, ...)               # Postpone a note to a later point
jot_done(id)                     # Close a note out
jot_reopen(id)                   # Reopen a closed note
jot_delete(id)                   # Remove a note
jot_resurface(...)               # Bring back notes relevant to the current context

# Knowledge store (Session-Buddy)
store_reflection(content, tags) # Persist what was learned
quick_search(query)              # Retrieve by meaning, with lexical fallback

# Adapter registry (Oneiric MCP server)
oneiric_list_adapters(domain=None, category=None)
oneiric_get_adapter(domain, key, provider=None, version=None)
oneiric_validate_adapter(domain, key, provider, version=None)
oneiric_get_adapter_health(domain, key, provider)
oneiric_store_adapter(domain, key, provider, version, factory_path, ...)

# Service registry (Mahavishnu)
mahavishnu_upsert_service(service_id, service_type, status, capabilities)
mahavishnu_list_services()
mahavishnu_get_service(service_id)
mahavishnu_record_event(event_type, source_service, payload)
mahavishnu_list_events(source_service, event_type)
```

## Implementation

### Flow 1: Note Store

**When to use:** Capturing a follow-up, a decision, a pointer to work in progress — anything short enough to read in full later.

**Step 1: Decide whether a note or a reflection**

| The content is | Use | Why |
|---|---|---|
| A fact, a fix, a pattern worth searching by meaning | `store_reflection` | Session-Buddy indexes reflections for semantic retrieval |
| A task, a pointer, something with a lifecycle | `jot_add` | Jots carry status (open/done) and can be deferred and reopened |
| A secret or credential | neither | See "When NOT to Activate" |

**Step 2: Capture the note**

```
Call mcp__mahavishnu__mahavishnu_jot_add with:
  - text: the content to persist, including enough context to act on it later
```

**Step 3: Retrieve later**

```
Call mcp__mahavishnu__mahavishnu_jot_search with:
  - query: a distinctive substring of the note
```

If nothing matches, `jot_list` with status `open` shows what is outstanding. For knowledge rather than tasks, `mcp__session-buddy__session_buddy_quick_search` retrieves by meaning instead of substring.

### Flow 2: Knowledge Store

**When to use:** A fix, a pattern, or a decision that a future session should be able to find by describing the problem rather than remembering a phrase.

**Step 1: Write the reflection**

```
Call mcp__session-buddy__session_buddy_store_reflection with:
  - content: what was learned, stated so that it stands alone
  - tags: ["project"] or ["reference"], plus topic tags
```

State the cause and the fix, not just the outcome. A reflection that only says "fixed the bug" is not retrievable by meaning later.

**Step 2: Read it back**

```
Call mcp__session-buddy__session_buddy_quick_search with:
  - query: how the problem would be described, not the exact wording stored
```

### Flow 3: Metrics and Trends

**When to use:** Observing something that changes over time — adapter latency, quality scores, task duration, service uptime.

These metrics are published by the components themselves. Read the feeds rather than writing data points by hand.

**Step 1: Read the current picture**

```
Call mcp__mahavishnu__mahavishnu_get_observability_metrics for fleet-wide metric state
Call mcp__mahavishnu__mahavishnu_get_workflow_statistics for workflow and pool timing
Call mcp__mahavishnu__mahavishnu_get_monitoring_dashboard for the aggregated view
Call mcp__session-buddy__session_buddy_get_metrics_summary for session-side counters
```

**Step 2: Look for patterns**

```
Call mcp__akosha__akosha_analyze_trends with:
  - metric_name: the tracked metric to analyse (required)
  - time_window_days: the window to analyse (default 7)
```

If a trend is worth acting on, capture the conclusion as a note or a reflection rather than as raw numbers — numbers age, conclusions do not.

### Flow 4: Adapter Registry

**When to use:** Before relying on an adapter for critical work, when exploring what adapters are available, or when registering a new adapter.

**Step 1: Discover available adapters**

```
Call mcp__oneiric__oneiric_list_adapters
```

**Step 2: Get specific adapter details**

```
Call mcp__oneiric__oneiric_get_adapter with:
  - domain, key: the adapter to look up (provider and version are optional)
```

**Step 3: Validate before critical use**

```
Call mcp__oneiric__oneiric_validate_adapter with:
  - domain, key, provider: the adapter to validate (version optional)
```

This checks: factory path importable, dependencies available, configuration valid, capabilities declared.

**Step 4: Check adapter health**

```
Call mcp__oneiric__oneiric_get_adapter_health with:
  - domain, key, provider: the adapter to check
```

Returns healthy/unhealthy status. Use this before relying on an adapter for critical work.

**Step 5: Register new adapter (rare)**

Only when adding a genuinely new adapter — not for normal workflow.

```
Call mcp__oneiric__oneiric_store_adapter with:
  - domain, key, provider: the adapter identity
  - version: semantic version (e.g., "1.0.0")
  - factory_path: import path to the adapter factory
  - plus configuration, dependencies, capabilities and metadata
```

## Flow 5: Service Lifecycle

**When to use:** A service starts, stops, deploys, or changes health status. Building a living map of the ecosystem.

**Step 1: Record a lifecycle event**

```
Call mcp__mahavishnu__mahavishnu_record_event with:
  - event_type: "startup" | "shutdown" | "deployment" | "health_change" | "configuration_change"
  - source_service: the service that generated the event
  - payload: event details (optional)
  - related_service: affected service (optional)
```

**Step 2: Update the service record**

```
Call mcp__mahavishnu__mahavishnu_upsert_service with:
  - service_id: unique service identifier
  - service_type: "mcp" | "worker_pool" | "orchestrator"
  - status: "unknown" | "healthy" | "degraded" | "unhealthy"
  - capabilities: list of capability strings (optional)
  - heartbeat_at: ISO timestamp of the last heartbeat (optional)
```

**Step 3: Discover services**

```
Call mcp__mahavishnu__mahavishnu_list_services with:
  - user_id: the caller's identity, required for the read
```

**Step 4: Get service details**

```
Call mcp__mahavishnu__mahavishnu_get_service with:
  - service_id: the service to retrieve
```

**Step 5: Query event history (diagnostic)**

```
Call mcp__mahavishnu__mahavishnu_list_events with:
  - source_service: filter by source (optional)
  - event_type: filter by type (optional)
  - related_service: filter by related service (optional)
```

## Key Naming Conventions

### Service Identifiers

Use lowercase, hyphenated names. Standard Bodai services:

| Service | service_id | service_type |
|---|---|---|
| Mahavishnu | `mahavishnu` | `orchestrator` |
| Session-Buddy | `session-buddy` | `worker_pool` |
| Crackerjack | `crackerjack` | `worker_pool` |
| Akosha | `akosha` | `worker_pool` |
| Oneiric | `oneiric` | `worker_pool` |
| mcp-common | `mcp-common` | `worker_pool` |

Standard event types: `startup`, `shutdown`, `deployment`, `health_change`, `configuration_change`.

### Metric Identifiers

When recording a metric in a note or reflection, name the entity explicitly:

| metric_type | entity_id pattern | When to Record |
|---|---|---|
| `adapter_latency` | `crackerjack:adapter:{name}` | After observing adapter execution time |
| `adapter_success_rate` | `crackerjack:adapter:{name}` | After adapter completes (success or failure) |
| `pool_task_duration` | `mahavishnu:pool:{pool_id}` | After pool task completes |
| `service_uptime` | `ecosystem:service:{service_id}` | During health checks |
| `quality_score` | `crackerjack:repo:{repo_path}` | After quality gate runs |

### Reflection Tags

Use `project` or `reference` as the namespace tag, plus topic tags. The namespace decides who can read the reflection back — `user` and `feedback` are for the Claude Code memory system, not for this store.

## Common Mistakes

| Mistake | Symptom | Fix |
|---|---|---|
| **Persisting everything** | Storage bloat, noise in queries | Apply the durability test — only persist what has future value |
| **Storing a secret** | Credential exposure | Never persist tokens, keys or credentials — see "When NOT to Activate" |
| **Inconsistent service ids** | Can't find the record later | Use the lowercase hyphenated names from the table above |
| **Recording metrics without an entity id** | Can't query by entity later | Always include a structured entity_id |
| **Validating adapter after critical failure** | Too late — work already failed | Validate BEFORE relying on adapter for critical work |
| **Missing heartbeat in upsert_service** | Stale service status | Always include `heartbeat_at` with the current timestamp |
| **Recording events for trivia** | Event log noise | Only record events that indicate meaningful state changes |
| **Using the note store for knowledge** | Nothing retrievable by meaning | Jots are for tasks and pointers; reflections are for knowledge |

## When NOT to Activate

- **Scratch calculations:** Temporary variables, intermediate computations
- **One-time lookups:** Values with no reuse potential
- **Already persisted:** Data stored in Session-Buddy, git, or other durable systems
- **User preferences:** Use Claude Code memory system for user-level preferences
- **Auto-generated data:** Boilerplate, scaffolding, generated code
- **Sensitive data:** Don't persist secrets, API keys, or credentials

## Related Skills

- `learn-from-errors` — Error learning that may produce reflections worth persisting
- `code-knowledge-builder` — Code graph enrichment that may identify adapter relationships
- `ecosystem-awareness` — Repo discovery that complements service lifecycle tracking
- `run-quality-checks` — Quality gate results worth tracking over time

## Complementary Relationship

```
learn-from-errors          persistent-state          code-knowledge-builder
      |                          |                          |
   Reactive                   Reactive                   Reactive
      |                          |                          |
 Error fixed              State needs              Code explored/
      |                      durability                   |
      |                          |                          |
 Records error->fix         Persists to:              Records code
 via Session-Buddy          - Note store                structure
      |                      - Knowledge store            |
      |                      - Adapter registry           |
      |                      - Service registry           |
      |                          |                          |
      +---- All three feed into the Bodai ecosystem ----+
                                    |
                          Future sessions benefit from:
                          - Faster debugging (seen before)
                          - Durable state (survives restarts)
                          - Code understanding (graph context)
                          - Adapter intelligence (registry)
                          - Service awareness (lifecycle)
```

## MCP Tools Used

| Tool | Cluster | Purpose | Required |
|------|---------|---------|----------|
| `mcp__mahavishnu__mahavishnu_jot_add` | Note Store | Capture a note | Yes |
| `mcp__mahavishnu__mahavishnu_jot_search` | Note Store | Retrieve notes by substring | Yes |
| `mcp__mahavishnu__mahavishnu_jot_list` | Note Store | List notes by status | Yes |
| `mcp__mahavishnu__mahavishnu_jot_show` | Note Store | Read one note in full | Yes |
| `mcp__mahavishnu__mahavishnu_jot_edit` | Note Store | Amend a note | No |
| `mcp__mahavishnu__mahavishnu_jot_defer` | Note Store | Postpone a note | No |
| `mcp__mahavishnu__mahavishnu_jot_done` | Note Store | Close a note out | No |
| `mcp__mahavishnu__mahavishnu_jot_reopen` | Note Store | Reopen a closed note | No |
| `mcp__mahavishnu__mahavishnu_jot_delete` | Note Store | Remove a note | No |
| `mcp__session-buddy__session_buddy_store_reflection` | Knowledge Store | Persist what was learned | Yes |
| `mcp__session-buddy__session_buddy_quick_search` | Knowledge Store | Retrieve by meaning | Yes |
| `mcp__mahavishnu__mahavishnu_get_observability_metrics` | Metrics | Read fleet-wide metric state | Yes |
| `mcp__mahavishnu__mahavishnu_get_workflow_statistics` | Metrics | Read workflow and pool timing | No |
| `mcp__mahavishnu__mahavishnu_get_monitoring_dashboard` | Metrics | Read the aggregated view | No |
| `mcp__session-buddy__session_buddy_get_metrics_summary` | Metrics | Read session-side counters | No |
| `mcp__akosha__akosha_analyze_trends` | Metrics | Find patterns across metrics | No |
| `mcp__oneiric__oneiric_list_adapters` | Adapter Registry | List available adapters | Yes |
| `mcp__oneiric__oneiric_get_adapter` | Adapter Registry | Get specific adapter details | Yes |
| `mcp__oneiric__oneiric_validate_adapter` | Adapter Registry | Validate adapter configuration | Yes |
| `mcp__oneiric__oneiric_get_adapter_health` | Adapter Registry | Check adapter health | Yes |
| `mcp__oneiric__oneiric_store_adapter` | Adapter Registry | Register new adapter | No (rare) |
| `mcp__mahavishnu__mahavishnu_upsert_service` | Service Registry | Create/update service record | Yes |
| `mcp__mahavishnu__mahavishnu_list_services` | Service Registry | List services with filters | Yes |
| `mcp__mahavishnu__mahavishnu_get_service` | Service Registry | Get service details | Yes |
| `mcp__mahavishnu__mahavishnu_record_event` | Service Registry | Record lifecycle event | Yes |
| `mcp__mahavishnu__mahavishnu_list_events` | Service Registry | Query event history | No (diagnostic) |
