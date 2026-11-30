---
name: workflows:WORKFLOW-CATALOG
title: Workflow Catalog & Decision Tree
owner: Platform Engineering Guild
last_reviewed: '2026-11-29'
risk: low
status: active
id: 01a1e928ac267382a40e9201de2cdba5
category: workflow
description: Use this catalog to pick the smallest workflow that matches the task, then route to that workflow.
---

______________________________________________________________________

## Workflow Catalog

Use this catalog to pick the smallest workflow that matches the task.

Every workflow listed here is a skill one level under `.claude/skills/`, so
its path is `../<slug>/SKILL.md` relative to this file.

## Quick Routing

- New feature or product work -> `../feature-delivery-lifecycle/SKILL.md`
- Incident, outage, or system instability -> `../incident-response/SKILL.md` or `../stability-lifecycle/SKILL.md`
- Disaster recovery -> `../disaster-recovery/SKILL.md`
- Legacy modernization -> `../legacy-modernize/SKILL.md`
- Security hardening -> `../security-hardening/SKILL.md`
- Container rollout -> `../container-deployment/SKILL.md`
- ML pipeline promotion -> `../ml-pipeline/SKILL.md`
- Database change -> `../database-migration/SKILL.md`
- API contract change -> `../api-versioning/SKILL.md`
- Release readiness and launch -> `../release-governance/SKILL.md`
- Automation tasks -> `../automation-orchestration/SKILL.md`
- Adoption or usage tracking -> `../adoption-analytics/SKILL.md`
- Phase-boundary review of a delivery -> `../task-orchestration-review/SKILL.md`
- Deep review of a diff -> `../multi-stage-code-review/SKILL.md`
- Work that needs a planning gate first -> `../plan-then-execute/SKILL.md`
- Discovery and hypothesis validation -> `../product-discovery-sprint/SKILL.md`
- Agent prompt or metadata improvement -> `../improve-agent/SKILL.md`

## Catalog by Risk

The reader picks the workflow that matches the largest risk, so every
workflow carries its `risk:` value here. The value is the workflow's own
frontmatter field, not a judgement made by this catalog.

| Risk | Workflow | Path | Category | Use it when |
|------|----------|------|----------|-------------|
| critical | `workflows:maintenance:incident-response` | `../incident-response/SKILL.md` | maintenance | a service degradation or outage is declared |
| critical | `workflows:deployment:database-migration` | `../database-migration/SKILL.md` | deployment | a schema or data change lands |
| critical | `workflows:maintenance:disaster-recovery` | `../disaster-recovery/SKILL.md` | maintenance | a catastrophic failure needs executive coordination |
| high | `workflows:deployment:container-deployment` | `../container-deployment/SKILL.md` | deployment | a containerized service is rolled out |
| high | `workflows:deployment:api-versioning` | `../api-versioning/SKILL.md` | deployment | an API change must not break consumers |
| high | `workflows:deployment:ml-pipeline` | `../ml-pipeline/SKILL.md` | deployment | an ML pipeline moves from experiment to production |
| high | `workflows:deployment:release-governance` | `../release-governance/SKILL.md` | deployment | a release moves from readiness review to launch |
| high | `workflows:maintenance:legacy-modernize` | `../legacy-modernize/SKILL.md` | maintenance | a legacy system is modernized in stages |
| high | `workflows:maintenance:security-hardening` | `../security-hardening/SKILL.md` | maintenance | attack surface is reduced or a security gap is closed |
| high | `workflows:maintenance:stability-lifecycle` | `../stability-lifecycle/SKILL.md` | maintenance | a degradation summary needs triage through hardening |
| medium | `workflows:feature:feature-delivery-lifecycle` | `../feature-delivery-lifecycle/SKILL.md` | workflow | a feature ships from discovery to adoption monitoring |
| medium | `workflows:feature:product-discovery-sprint` | `../product-discovery-sprint/SKILL.md` | workflow | a discovery problem needs research and a brief |
| medium | `workflows:automation:automation-orchestration` | `../automation-orchestration/SKILL.md` | automation | automation spans pipelines, gates, or telemetry |
| medium | `workflows:maintenance:improve-agent` | `../improve-agent/SKILL.md` | maintenance | an agent's scope, tone, playbook, or metadata is revised |
| medium | `workflows:monitoring:adoption-analytics` | `../adoption-analytics/SKILL.md` | monitoring | feature adoption, usage, and sentiment are reviewed |
| medium | `workflows:monitoring:task-orchestration-review` | `../task-orchestration-review/SKILL.md` | monitoring | a delivery phase boundary needs a pooled multi-agent review |
| low | `workflows:multi-stage-code-review` | `../multi-stage-code-review/SKILL.md` | workflow | a diff needs a deep security, performance, test, and docs review |
| low | `workflows:plan-then-execute` | `../plan-then-execute/SKILL.md` | workflow | complex work needs a planning gate before implementation |

## Rule of Thumb

- Choose the workflow that matches the largest risk or coordination burden.
- Prefer a specific workflow over the catalog when one clearly fits.
- Use the catalog only to route, not to execute.
- Two workflows overlap on purpose: `multi-stage-code-review` reads a diff,
  `task-orchestration-review` gates a phase. Pick the one that matches the
  boundary you are standing on.
