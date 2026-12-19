---
name: deployment-readiness-gate
description: >-
  Use when user says "ready to ship?", "safe to deploy?", "deployment check", "release
  gate", "merge gate", "PR gate", "is this ready for staging?", "can we promote to
  production?", or before merging a release branch or pushing to main. Runs a go/no-go
  checklist across all 4 Bodai components: Crackerjack quality, Mahavishnu routing
  readiness, Akosha anomaly state, and Session-Buddy blocking decisions.
---

# Deployment Readiness Gate

## Overview

Runs a structured pre-ship checklist across all 4 Bodai components and returns a single **GO** or **NO-GO** decision with a per-component breakdown. Designed to be used before merging release branches, promoting to staging/production, or closing a PR.

**Core principle:** Every component must pass its gate. One NO-GO blocks the deploy — partial passing is not good enough.

## When to Use

**Use when:**

- About to merge a release branch
- About to deploy to staging or production
- Acting as a PR merge gate
- User asks "are we ready to ship?"

**Don't use when:**

- Investigating current system health → use `bodai-radar`
- Reviewing performance trends → use `ecosystem-pulse`
- Running quality gates as part of development (not pre-deploy) → use `run-quality-checks`

## Available MCP Servers

| Server | Port | Relevant Tools |
|--------|------|----------------|
| crackerjack | 8676 | `mcp__crackerjack__crackerjack_get_comprehensive_status`, `mcp__crackerjack__crackerjack_get_filtered_status` |
| session-buddy | 8678 | `mcp__session-buddy__session_buddy_get_crackerjack_quality_metrics`, `mcp__session-buddy__session_buddy_search_conversations` |
| mahavishnu | 8680 | `mcp__mahavishnu__mahavishnu_ecosystem_routing_readiness`, `mcp__mahavishnu__mahavishnu_get_repository_health`, `mcp__mahavishnu__mahavishnu_get_active_alerts` |
| akosha | 8682 | `mcp__akosha__akosha_detect_anomalies`, `mcp__akosha__akosha_get_system_metrics` |

## The Four Gates

Run all four gate checks in parallel. Each gate has a **pass threshold** — any gate below threshold is a NO-GO.

| Gate | Tool | Pass Threshold |
|------|------|----------------|
| **Quality** | `mcp__session-buddy__session_buddy_get_crackerjack_quality_metrics` | Score ≥ 80/100; no adapter failures |
| **Routing readiness** | `mcp__mahavishnu__mahavishnu_ecosystem_routing_readiness` | Status: `ready` |
| **Active alerts** | `mcp__mahavishnu__mahavishnu_get_active_alerts` | Zero critical alerts |
| **Anomaly state** | `mcp__akosha__akosha_detect_anomalies(metric_name="conversation_count", time_window_days=3, threshold_std=3.0)` | No anomalies ≥ 3.0 std dev |

And one **advisory check** (does not block go/no-go, but surfaces for human review):

| Advisory | Tool | Flag when |
|----------|------|-----------|
| **Unresolved blocking decisions** | `mcp__session-buddy__session_buddy_search_conversations(query="blocking unresolved decision release", limit=5)` | Recent conversations contain unresolved decisions tagged as blockers |

## Implementation

### Step 1: Fan-out all gate checks in parallel

```
mcp__session-buddy__session_buddy_get_crackerjack_quality_metrics(days=7)
mcp__mahavishnu__mahavishnu_ecosystem_routing_readiness()
mcp__mahavishnu__mahavishnu_get_active_alerts()
mcp__akosha__akosha_detect_anomalies(metric_name="conversation_count", time_window_days=3, threshold_std=3.0)
mcp__session-buddy__session_buddy_search_conversations(query="blocking unresolved decision release", limit=5)
```

### Step 2: Evaluate each gate

**Quality gate:**

- PASS: score ≥ 80, all adapters showing passing status
- NO-GO: score < 80 OR any adapter in failure state
- UNKNOWN: no Crackerjack data in last 7 days → treat as NO-GO (must run checks before deploying)

**Routing readiness gate:**

- PASS: `ecosystem_routing_readiness` returns status `ready` or equivalent
- NO-GO: status `degraded`, `unavailable`, or call failed
- UNKNOWN: call failed → treat as NO-GO

**Active alerts gate:**

- PASS: zero critical-severity alerts
- NO-GO: one or more critical alerts active
- WARN (advisory): non-critical alerts present — include in report but do not block

**Anomaly gate:**

- PASS: no anomalies at ≥ 3.0 standard deviations in the 3-day window
- NO-GO: anomaly ≥ 3.0 std dev detected (strong signal of ecosystem instability)
- NOTE: a 2.0–2.9 std dev anomaly is advisory only — include in report, do not block

### Step 3: Format the gate report

```markdown
## Deployment Readiness Gate — [date]

### Gate Results

| Gate | Status | Detail |
|------|--------|--------|
| Quality (Crackerjack) | PASS / NO-GO / UNKNOWN | Score: [N]/100; [adapters summary] |
| Routing Readiness | PASS / NO-GO / UNKNOWN | [status detail] |
| Active Alerts | PASS / NO-GO / WARN | [N critical, N warning alerts] |
| Anomaly State (Akosha) | PASS / NO-GO | [anomaly detail or "none detected"] |

### Advisory
[Unresolved decisions found or "No blocking decisions found in recent conversations"]

---

## Decision: GO ✓ / NO-GO ✗

[If NO-GO]: Blocking issues:
- [Component]: [specific issue]
[Action required before retrying the gate]
```

### Step 4: If NO-GO, route to resolution

| Failing gate | Resolution path |
|--------------|----------------|
| Quality | `run-quality-checks` to fix, then re-run the gate |
| Routing readiness | `manage-pools` to investigate pool issues |
| Active alerts | `bodai-radar` for current state, then `orchestrate-workflow` to resolve |
| Anomaly | `ecosystem-pulse` to understand the trend context; investigate root cause |

## Graceful Degradation

If a gate check MCP call fails entirely (timeout, server down):

- **Mark that gate as UNKNOWN** — not PASS
- UNKNOWN gates count as NO-GO by default
- Add to report: "[Gate] check unavailable — ensure [server] MCP is running before deploying"

**Do not silently skip failed checks.** An unavailable health check is not the same as a healthy system.

## Edge Cases

| Situation | Response |
|-----------|----------|
| No Crackerjack runs in 7 days | Quality gate = UNKNOWN → NO-GO. Note: "Run `crackerjack run` before deploying" |
| All components pass but advisory shows blockers | Deliver GO with prominent advisory warning — human must decide |
| Quality at exactly 80 | PASS (≥ 80 is the threshold) |
| 2.0–2.9 std dev anomaly only | PASS with advisory note about anomaly |

## Common Mistakes

| Mistake | Fix |
|---------|-----|
| Treating WARN as NO-GO | Only UNKNOWN and explicit NO-GO block the deploy; WARNs are advisory |
| Treating UNKNOWN as PASS | UNKNOWN = cannot verify = NO-GO. Must resolve before shipping |
| Skipping the advisory check | Unresolved blocking decisions are easy to miss; always surface them |
| Running gate once and not re-running after fixes | Gate results are a point-in-time snapshot — re-run after each fix |

## Related Skills

- **PREREQUISITE:** `run-quality-checks` — run before this gate if quality is uncertain
- **RELATED:** `bodai-radar` — current health snapshot (not a go/no-go decision)
- **RELATED:** `ecosystem-pulse` — trend analysis to understand anomaly context
- **RELATED:** `manage-pools` — resolve pool/routing issues that block the gate
- **RELATED:** `orchestrate-workflow` — resolve workflow issues that block the gate
