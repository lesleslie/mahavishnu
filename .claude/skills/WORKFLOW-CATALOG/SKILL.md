---
name: workflows:WORKFLOW-CATALOG
title: Workflow Catalog & Decision Tree
owner: Platform Engineering Guild
last_reviewed: '2026-11-17'
risk: low
status: active
id: 01a1e928ac267382a40e9201de2cdba5
category: workflow
description: Use this catalog to pick the smallest workflow that matches the task, then route to that workflow.
---

______________________________________________________________________

## Workflow Catalog

Use this catalog to pick the smallest workflow that matches the task.

## Quick Routing

- New feature or product work -> `../feature-delivery-lifecycle/SKILL.md`
- Incident, outage, or system instability -> `../incident-response/SKILL.md` or `../stability-lifecycle/SKILL.md`
- Disaster recovery -> `../disaster-recovery/SKILL.md`
- Legacy modernization -> `../legacy-modernize/SKILL.md`
- Security hardening -> `../security-hardening/SKILL.md`
- Container, ML, DB, or API release work -> deployment workflow in the same category
- Automation tasks -> `../automation-orchestration/SKILL.md`
- Adoption or usage tracking -> `../adoption-analytics/SKILL.md`

## Rule of Thumb

- Choose the workflow that matches the largest risk or coordination burden.
- Prefer a specific workflow over the catalog when one clearly fits.
- Use the catalog only to route, not to execute.
