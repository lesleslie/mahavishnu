---
status: active
role: canonical
kind: reference
date: 2026-10-11
last_reviewed: 2026-11-29
topic: lifecycle
---

# Workflow decisions

A workflow in this repo is a **skill whose `name:` field starts with
`workflows:`**. There are **19** of them, and they live in
`.claude/skills/<name>/SKILL.md` — not in `.claude/workflows/`.

| `name:` prefix | Playbooks |
|---|---|
| `workflows:automation:` | `automation-orchestration` |
| `workflows:deployment:` | `api-versioning`, `container-deployment`, `database-migration`, `ml-pipeline`, `release-governance` |
| `workflows:feature:` | `feature-delivery-lifecycle`, `product-discovery-sprint` |
| `workflows:maintenance:` | `disaster-recovery`, `improve-agent`, `incident-response`, `legacy-modernize`, `security-hardening`, `stability-lifecycle` |
| `workflows:monitoring:` | `adoption-analytics`, `task-orchestration-review` |
| `workflows:` (no category segment) | `multi-stage-code-review`, `plan-then-execute`, `WORKFLOW-CATALOG` |

`workflows:monitoring:task-orchestration-review` joined this list on
2026-11-29, when its `name:` gained the `workflows:` prefix and it
became a workflow playbook by the definition above.

## Decision files

A decision file here records a rule about *how* a workflow is used —
not a copy of the playbook. The playbook is the executable artefact;
this directory is the record of the decisions the playbooks embody.

- **Active** — current. The decision file sits in
  `docs/decisions/workflows/`.
- **Superseded** — replaced by a newer workflow. Move the decision file
  to `docs/decisions/workflows/.archive/` and update its Status.
- **Archived** — no longer relevant. Move the decision file to
  `docs/decisions/workflows/.archive/` and update its Status.

Files use the `YYYY-MM-DD-<name>.md` pattern and the shape in
`docs/decisions/workflows/TEMPLATE.md`; the Status header is
`## Status: Active | Superseded | Archived`.

## Index

**No active workflow decisions as of 2026-11-29.**

The 9 archived decisions cover the coverage-fanout era (crackerjack
waves 1–7 + mahavishnu waves 1–2). Their decision files are in
`docs/decisions/workflows/.archive/`, and the `.js` workflows they
paired with are in `.claude/workflows/.archive/`.

Nothing has been added since: the 19 current playbooks are skill
directories under `.claude/skills/`, not `.js` files in
`.claude/workflows/`, so they carry no paired decision file here. A
workflow added from now on gets a skill directory with a
`workflows:`-prefixed `name:`, a row in
`.claude/skills/WORKFLOW-CATALOG/SKILL.md`, and — if it settles a rule
worth keeping — a decision file in this directory.
