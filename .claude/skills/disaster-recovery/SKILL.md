---
name: workflows:maintenance:disaster-recovery
title: Disaster Recovery & Business Continuity Workflow
owner: Platform Reliability Guild
last_reviewed: '2026-11-17'
risk: critical
status: active
id: 01a1e928ac4d71608fdb9a8df2ca6700
category: maintenance
description: Use this workflow for catastrophic failures needing executive coordination, from classification and failover to validation.
---

______________________________________________________________________

## Disaster Recovery & Business Continuity Workflow

Use this workflow for catastrophic failures that need executive coordination and recovery execution.

## Focus areas

- Disaster classification and incident command
- Failover or restore strategy
- Customer, legal, and executive communication
- Recovery validation and monitoring
- Post-incident review and prevention

## Workflow

1. Classify the disaster and notify the full response team.
2. Assess business, legal, and technical impact.
3. Pick the appropriate recovery strategy and execute it.
4. Validate critical paths and customer communications.
5. Stabilize, then document lessons learned.

## Output

- Recovery plan and timeline
- Communication and escalation checklist
- Post-disaster follow-up actions

## Inputs

- `$ARGUMENTS`
- `$DISASTER_TYPE`
- `$AFFECTED_REGIONS`
- `$ESTIMATED_DURATION`
