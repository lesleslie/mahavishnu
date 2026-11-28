---
name: workflows:deployment:api-versioning
title: API Versioning & Deprecation Workflow
owner: Delivery Operations
last_reviewed: '2026-11-17'
risk: high
status: active
id: 01a1e928ac2f7371b0cf05d3e0b2d219
category: deployment
description: Use this workflow to introduce API changes safely and retire old versions without breaking consumers.
---

______________________________________________________________________

## API Versioning & Deprecation Workflow

Use this workflow to introduce API changes safely and retire old versions without breaking consumers.

## Focus areas

- Versioning strategy and compatibility rules
- Breaking change detection
- Contract tests and usage analytics
- Deprecation notices and migration guides
- Sunset timing and customer communication

## Workflow

1. Classify the change as compatible, breaking, or deprecation-only.
2. Verify the current API docs, contracts, and consumer usage.
3. Choose the right versioning approach and release plan.
4. Define the deprecation timeline and migration support.
5. Monitor usage before fully sunsetting old versions.

## Output

- Versioning plan
- Deprecation and migration checklist
- Customer communication brief

## Inputs

- `$ARGUMENTS`
- `$CHANGE_TYPE`
- `$AFFECTED_VERSION`
- `$NEW_VERSION`
