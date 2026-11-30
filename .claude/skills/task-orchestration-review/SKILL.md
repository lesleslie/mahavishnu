---
name: workflows:monitoring:task-orchestration-review
title: Phase-Boundary Multi-Agent Review
owner: Quality Engineering Guild
last_reviewed: '2026-11-29'
risk: medium
status: active
id: 01a221fd8df1734b9b14c4fc231cea58
category: monitoring
description: >-
  Use when reviewing a delivery phase boundary. Coordinates pooled multi-agent reviews for
  security, database, and API quality. Use at the end of a phase or before a release.
related_tools:
  - .claude/skills/feature-delivery-lifecycle/SKILL.md
  - .claude/skills/WORKFLOW-CATALOG/SKILL.md
---

# Phase-Boundary Multi-Agent Review

**Purpose**: Coordinate pooled multi-agent reviews at the boundary of a delivery
phase, so code quality, security, and architectural consistency are checked
before the next phase starts.

**Invocation**: `workflows:monitoring:task-orchestration-review`

The phase boundaries this gate sits on are the ones in the
`feature-delivery-lifecycle` workflow (`workflows:feature:feature-delivery-lifecycle`).

______________________________________________________________________

## Available MCP Servers

Every tool below is a live, served name. The served name carries the
component prefix (`mahavishnu_`, `akosha_`, `session_buddy_`, ...) — it is part
of the name, not decoration. A reference that drops the prefix names a tool
that does not exist.

| Server | Port | Context Mode | Relevant Tools | Default Timeout |
|--------|------|-------------|---------------|----------------|
| mahavishnu | 8680 | summary | `mcp__mahavishnu__mahavishnu_pool_route_execute`, `mcp__mahavishnu__get_health`, `mcp__mahavishnu__mahavishnu_get_workflow_status` | 60s |
| akosha | 8682 | summary | `mcp__akosha__akosha_search_all_systems`, `mcp__akosha__akosha_query_knowledge_graph`, `mcp__akosha__akosha_run_fitness_analysis` | 60s |
| oneiric | 8681 | summary | `mcp__oneiric__read_context`, `mcp__oneiric__write_context`, `mcp__oneiric__read_progress` | 60s |
| session-buddy | 8678 | summary | `mcp__session-buddy__session_buddy_search_conversations`, `mcp__session-buddy__session_buddy_store_reflection`, `mcp__session-buddy__session_buddy_quick_search` | 60s |
| crackerjack | 8676 | summary | `mcp__crackerjack__crackerjack_get_comprehensive_status`, `mcp__crackerjack__crackerjack_run_stage`, `mcp__crackerjack__crackerjack_analyze_errors` | 120s |

The Default Timeout column is the read timeout for a single MCP call. A pooled
review dispatch has its own, much longer budget — see the sample below.

The quality gate itself is the CLI (`crackerjack run -v -f`), not an MCP tool.
Use the crackerjack MCP tools to read the gate's status, to run a single
stage and poll the job it returns, and to analyse the errors a previous run
cached. Use the CLI to run the full gate.

______________________________________________________________________

## When to Use

```dot
digraph review_decision {
    "Phase boundary reached?" [shape=diamond];
    "Pre-deployment?" [shape=diamond];
    "Security critical change?" [shape=diamond];
    "Use workflows:monitoring:task-orchestration-review" [shape=box];

    "Phase boundary reached?" -> "Use workflows:monitoring:task-orchestration-review" [label="yes"];
    "Phase boundary reached?" -> "Pre-deployment?";
    "Pre-deployment?" -> "Use workflows:monitoring:task-orchestration-review" [label="yes"];
    "Pre-deployment?" -> "Security critical change?";
    "Security critical change?" -> "Use workflows:monitoring:task-orchestration-review" [label="yes"];
}
```

**Use when:**

- End of a delivery phase, before the next phase starts
- Security-critical code review
- Database schema changes
- API design validation
- Pre-deployment review

**Do not use for** the deep read of a single diff — that is
`workflows:multi-stage-code-review`. This gate is about the phase boundary,
not the diff.

______________________________________________________________________

## Reviewer Roster

Every role below resolves to a real agent in this repository. All fourteen
names are bare repo agents, each backed by a file under `.claude/agents/`.

| Role | Agent | Source |
|------|-------|--------|
| Security Auditor | `security-auditor` | repo |
| Python Pro | `python-pro` | repo |
| Postgres Pro | `postgresql-specialist` | repo |
| SRE Engineer | `sre-engineer` | repo |
| Architect | `architecture-council` | repo |
| Backend Dev | `backend-developer` | repo |
| UX Researcher | `ux-researcher` | repo |
| NLP | `nlp-engineer` | repo |
| ML | `ml-engineer` | repo |
| Frontend | `frontend-developer` | repo |
| Accessibility | `accessibility-auditor` | repo |
| QA | `qa-strategist` | repo |
| DBA | `database-operations-specialist` | repo |
| DevOps | `devops-troubleshooter` | repo |

The repo also carries `api-security-specialist` (API-scoped security),
`observability-incident-lead` (SLOs and incident playbooks),
`performance-review-specialist` (hot-path profiling), and
`critical-audit-specialist` (end-to-end audit). Substitute them when the
review is narrower than the role implies.

______________________________________________________________________

## Review Pool Configuration

### Pool Types by Review Scope

The registered pool types are `eval`, `mahavishnu`, `pi`, `runpod`,
`runpod_public`, and `session-buddy`. Review pools are `mahavishnu` pools:
`eval` is disabled in `settings/mahavishnu.yaml`, and there is no
`multi-pool` type — run concurrent review types by spawning one pool per
review type.

| Review Type | Reviewers | Pool type | Duration |
|-------------|-----------|-----------|----------|
| **Security Review** | `security-auditor` + `python-pro` | `mahavishnu` | 30 min |
| **Database Review** | `postgresql-specialist` + `sre-engineer` + `architecture-council` | `mahavishnu` | 45 min |
| **API Design Review** | `backend-developer` + `ux-researcher` | `mahavishnu` | 30 min |
| **Full Review** | every reviewer on the roster | `mahavishnu` | 60 min |

______________________________________________________________________

## Pooled Review Pattern

```
┌─────────────────────────────────────────────────────────────────┐
│                    Pooled Review Dispatch                       │
├─────────────────────────────────────────────────────────────────┤
│   Component ──────► Review Orchestrator                         │
│                           │                                     │
│          ┌────────────────┼────────────────┐                   │
│          ▼                ▼                ▼                    │
│   ┌──────────┐    ┌──────────┐    ┌──────────┐                │
│   │ Security │    │  Python  │    │   SRE    │                │
│   │ Auditor  │    │   Pro    │    │ Engineer │                │
│   └────┬─────┘    └────┬─────┘    └────┬─────┘                │
│        └───────────────┴───────────────┘                        │
│                        ▼                                        │
│               ┌────────────────┐                               │
│               │  Consolidated  │                               │
│               │  Review Report │                               │
│               └────────────────┘                               │
└─────────────────────────────────────────────────────────────────┘
```

______________________________________________________________________

## Review Checklist by Type

### Security Review Pool

**Agent A: `security-auditor`**

- [ ] Input validation (all user inputs sanitized)
- [ ] SQL injection prevention (parameterized queries)
- [ ] Path traversal prevention (validated paths)
- [ ] Authentication/authorization checks
- [ ] Secrets management (no hardcoded credentials)
- [ ] Audit logging (sensitive operations logged)

**Agent B: `python-pro`**

- [ ] Type hints complete and accurate
- [ ] Pydantic v2 validation (field_validator usage)
- [ ] Exception handling (specific exceptions, chaining)
- [ ] Async patterns (proper async/await usage)

### Database Review Pool

**Agent A: `postgresql-specialist`**

- [ ] Normalization (appropriate level)
- [ ] Index strategy (covering indexes, partial indexes)
- [ ] Foreign key constraints (ON DELETE/UPDATE behavior)
- [ ] pgvector setup (HNSW indexes for vectors)

**Agent B: `sre-engineer`**

- [ ] Migration rollback plan
- [ ] Connection pooling configuration
- [ ] Backup/restore testing
- [ ] Monitoring queries (slow query log)

______________________________________________________________________

## Mahavishnu Pool Commands

```python
# 1. Spawn the review pool (review pools are `mahavishnu` pools).
spawn = mcp__mahavishnu__mahavishnu_pool_spawn(
    name="security-review",
    pool_type="mahavishnu",
    min_workers=2,
    max_workers=2,
)
pool_id = spawn["pool_id"]  # the id, not the name — the monitor takes ids

# 2. Send the security review to the pool. `pool_affinity` accepts the
#    pool name or its id.
mcp__mahavishnu__mahavishnu_pool_route_execute(
    pool_selector="affinity",
    pool_affinity="security-review",
    prompt="Review [FILE] for security vulnerabilities...",
    timeout=1800,
)

# 3. Send the Python quality review to the same pool.
mcp__mahavishnu__mahavishnu_pool_route_execute(
    pool_selector="affinity",
    pool_affinity="security-review",
    prompt="Review [FILE] for Python code quality...",
    timeout=1800,
)

# 4. Collect the results: monitor the pool, then search its memory.
mcp__mahavishnu__mahavishnu_pool_monitor(pool_ids=[pool_id])
mcp__mahavishnu__mahavishnu_pool_search_memory(query="security review findings")

# 5. After execution, the orchestrator agent collects the results and
#    writes a synthesis report. Close the pool when the review is done:
mcp__mahavishnu__mahavishnu_pool_close(pool_id=pool_id)
```

The `timeout=1800` above is the dispatch budget for one review (30 minutes),
not the MCP call timeout. A dispatch runs out of band — poll the pool rather
than waiting on the call.

______________________________________________________________________

## Review Schedule by Phase

The schedule is keyed to the `feature-delivery-lifecycle` phases, so it
tracks the delivery work that is actually in flight. The four boundary rows
always run; the five change-triggered rows run when the change matches.

| Boundary | Review Type | Reviewers | Blocking |
|----------|-------------|-----------|----------|
| Design -> Wiring | Security | `security-auditor`, `python-pro` | Yes |
| Wiring -> Validate | Full | every reviewer on the roster | Yes |
| Validate -> Launch | Quality | `qa-strategist`, `sre-engineer` | Yes |
| Launch -> Monitor | Deployment | `devops-troubleshooter`, `security-auditor`, `sre-engineer` | Yes |
| Any boundary, schema or query change | Database | `postgresql-specialist`, `database-operations-specialist`, `sre-engineer` | Yes |
| Any boundary, API contract change | API design | `backend-developer`, `ux-researcher` | Yes |
| Any boundary, model or NLP change | ML/NLP | `nlp-engineer`, `ml-engineer`, `python-pro` | Yes |
| Any boundary, user-facing surface change | UI/UX | `frontend-developer`, `ux-researcher`, `accessibility-auditor` | Yes |
| Any boundary, hot-path or query-latency change | Performance | `sre-engineer`, `database-operations-specialist` | Yes |

A blocking review that reports a critical issue stops the phase: fix the
issue, then re-run the review. A non-blocking review reports, it does not
gate.

______________________________________________________________________

## Success Metrics

| Metric | Target |
|--------|--------|
| Critical issues caught before merge | > 95% |
| Review completion time | < 60 min |
| False positive rate | < 10% |
| Coverage (files reviewed) | 100% of critical paths |

______________________________________________________________________

## Related Documentation

- `feature-delivery-lifecycle` workflow — the phase boundaries this gate sits
  on: `../feature-delivery-lifecycle/SKILL.md`
- Wire-up contract — the Integration Contract block every phase deliverable
  needs: `docs/decisions/wire-up-contract.md`
- Plan template — the shape of that block: `docs/plans/TEMPLATE.md`
- Workflow catalog — routing to the sibling workflows:
  `../WORKFLOW-CATALOG/SKILL.md`
