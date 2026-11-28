---
name: workflows:maintenance:legacy-modernize
title: Legacy Modernization Workflow
owner: Developer Enablement Guild
last_reviewed: '2026-11-17'
risk: high
status: active
id: 01a1e928ac59754db8790957e13a68ad
category: maintenance
description: Use this workflow to modernize legacy systems with staged, low-risk changes, covering discovery, incremental delivery, and decommission planning.
---

______________________________________________________________________

## Legacy Modernization Workflow

Use this workflow to modernize legacy systems with staged, low-risk changes.

## Focus areas

- Dependency and architecture discovery
- Incremental delivery and feature flags
- Data migration and parity testing
- Decommission planning

## Workflow

1. Inventory the legacy system and define the target state.
2. Choose the migration strategy and safeguards.
3. Deliver the modernization incrementally with validation.
4. Track parity, data correctness, and rollout readiness.
5. Plan the retirement of old components after cutover.

## Output

- Modernization roadmap
- Data and parity validation checklist
- Decommission plan

## Inputs

- `$ARGUMENTS`
- `$MIGRATION_STRATEGY`
- `$CONSTRAINTS`
