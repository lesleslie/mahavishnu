---
name: ecosystem-pulse
description: Use when user asks about ecosystem performance trends, recent metrics, "how has the ecosystem been?", "any concerning trends?", "pulse check", "ecosystem metrics", "performance this week", post-deploy degradation analysis, or onboarding context about system behavior patterns. Distinct from bodai-radar (current health) — use this for historical trend analysis across Crackerjack, Mahavishnu, Akosha, and Session-Buddy.
---

# Ecosystem Pulse

## Overview

Provides a time-windowed performance and trend summary across all 4 Bodai components using Akosha as the primary analytics engine. Shows how the ecosystem *has been performing*, not just whether it is currently up.

**Core principle:** Bodai Radar tells you what's happening now. Ecosystem Pulse tells you what's been happening and whether it's getting better or worse.

## When to Use

**Use when:**

- User asks about performance trends, not just current status
- Post-deploy: "Did things degrade after that change?"
- Onboarding: "Give me context on how this ecosystem normally behaves"
- Weekly/sprint review: "How has the ecosystem been this week?"
- Investigating gradual degradation that isn't yet a hard failure

**Don't use when:**

- Checking if something is currently up/down → use `bodai-radar`
- Triggering quality gates right now → use `run-quality-checks`
- Investigating a specific quality score → use `quality-pulse`
- Pre-deployment go/no-go decision → use `deployment-readiness-gate`

## Available MCP Servers

| Server | Port | Relevant Tools |
|--------|------|----------------|
| akosha | 8682 | `mcp__akosha__akosha_get_system_metrics`, `mcp__akosha__akosha_analyze_trends`, `mcp__akosha__akosha_detect_anomalies`, `mcp__akosha__akosha_get_graph_statistics`, `mcp__akosha__akosha_correlate_systems` |
| mahavishnu | 8680 | `mcp__mahavishnu__mahavishnu_get_monitoring_dashboard`, `mcp__mahavishnu__mahavishnu_get_active_alerts` |
| crackerjack | 8676 | (no Crackerjack MCP call in this skill; quality history is read through Session-Buddy) |
| session-buddy | 8678 | `mcp__session-buddy__session_buddy_get_metrics_summary`, `mcp__session-buddy__session_buddy_get_activity_summary`, `mcp__session-buddy__session_buddy_get_crackerjack_quality_metrics` |

## Implementation

### Step 1: Set the time window

Default to `days=7` unless the user specifies otherwise. For post-deploy checks, use the window since the deploy. For onboarding, use `days=30`.

### Step 2: Fan-out analytics queries in parallel

```
mcp__akosha__akosha_get_system_metrics()
mcp__akosha__akosha_analyze_trends(metric_name="conversation_count", time_window_days=7)
mcp__akosha__akosha_detect_anomalies(metric_name="conversation_count", time_window_days=7, threshold_std=2.0)
mcp__akosha__akosha_get_graph_statistics()
mcp__mahavishnu__mahavishnu_get_monitoring_dashboard()
mcp__session-buddy__session_buddy_get_crackerjack_quality_metrics(days=7)
mcp__session-buddy__session_buddy_get_metrics_summary()
```

All calls are independent — a failure in one does not block others.

### Step 3: Synthesize by signal type

Organize findings into three categories:

**Trends (directional):**

- Quality score trajectory from `get_crackerjack_quality_metrics` — improving, stable, or declining?
- Akosha trend analysis — what patterns are strengthening or weakening?
- Session-Buddy activity — is engagement increasing or dropping?

**Anomalies (deviations from normal):**

- Akosha `detect_anomalies` — any metric outside normal range?
- Active alerts from `get_monitoring_dashboard` — what's currently flagged?

**Structural health (steady-state):**

- Graph statistics — knowledge graph growth or stagnation?
- System metrics — capacity utilization patterns?

### Step 4: Format the pulse report

```markdown
## Ecosystem Pulse — [date] (window: [N] days)

### Trends
| Component | Direction | Key Signal |
|-----------|-----------|-----------|
| Crackerjack | ↑/→/↓ | Quality: [score] ([change]) |
| Akosha | ↑/→/↓ | [top trend detected] |
| Session-Buddy | ↑/→/↓ | [activity pattern] |

### Anomalies
[anomaly list, or "None detected in window"]

### Structural Health
| Component | Signal | Detail |
|-----------|--------|--------|
| Akosha knowledge graph | [growing/stable/stagnant] | [node/edge count] |
| Mahavishnu alerts | [N active] | [alert summary] |

### Pulse Summary
[1-2 sentence synthesis — is the ecosystem trending better or worse, and what's the most notable signal?]
```

Direction symbols: `↑` improving, `→` stable, `↓` declining

### Step 5: Route to related skills

| Finding | Recommended next step |
|---------|----------------------|
| Declining Crackerjack quality trend | `quality-pulse` for deep analysis, then `run-quality-checks` |
| Strong anomaly (≥3.0 std dev) | `bodai-radar` for current state, then investigate the specific component |
| Stagnant knowledge graph | `code-knowledge-builder` to trigger re-indexing |
| Active Mahavishnu alerts | `manage-pools` if pool-related, `orchestrate-workflow` if workflow-related |

## Graceful Degradation

Each query is independent. If a tool call fails or returns no data:

- Mark that signal as `grey — no data` rather than fabricating a trend
- Continue with remaining signals
- Note at the bottom: "N signal(s) unavailable: [list]. Ensure all MCP servers are running."

**Missing data ≠ stable trend.** If Akosha has no metrics for the window, report "insufficient data" — not "stable."

## Edge Cases

| Situation | Response |
|-----------|----------|
| Window covers a service restart | Note the restart as context for any trend breaks |
| All metrics stable | Report "stable across all signals" — this is a valid and useful answer |
| Akosha has no metrics yet | Report "insufficient history for trend analysis — data accumulates with sessions" |
| Post-deploy window too short (< 2h) | Note "post-deploy window may be too short for trend signal — check again in 4–8h" |

## Common Mistakes

| Mistake | Fix |
|---------|-----|
| Reporting instantaneous status as a trend | Trends require at least a before/after comparison — use the time window |
| Treating "no anomalies" as "all healthy" | No anomalies means "nothing unusual detected" — not a quality certification |
| Duplicating Bodai Radar | If user just wants current up/down status, route to `bodai-radar` instead |
| Missing `correlate_systems` when anomalies appear | When anomalies are detected, call `mcp__akosha__akosha_correlate_systems` to find cross-component relationships |

## Related Skills

- **RELATED:** `bodai-radar` — current health snapshot (not trends)
- **RELATED:** `quality-pulse` — deep Crackerjack quality trend analysis
- **RELATED:** `run-quality-checks` — trigger quality gates immediately
- **RELATED:** `deployment-readiness-gate` — go/no-go before shipping
