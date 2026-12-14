---
status: active
role: canonical
kind: reference
date: 2026-10-11
last_reviewed: 2026-11-29
topic: lifecycle
---

# Workflow decisions

A workflow in this repo is a **skill that carries a `risk:` field**.
There are **19** of them, and they live in
`.claude/skills/<name>/SKILL.md` — not in `.claude/workflows/`.

`risk:` is on exactly those nineteen skills and on no other skill in the
directory, so it is what tells a playbook from a general skill here.
`category:` does not: 28 of the 43 skills carry one, nine of them are not
playbooks, and its values are `automation`, `deployment`, `development`,
`maintenance`, `monitoring`, and `workflow` — `feature` belongs to none of
them. `category:` groups the playbooks in the table below; it does not
select them.

A skill's `name:` **is its directory's name**. The reason is the loader:
the skills loader the fleet's second harness uses loads a skill only when
its name is a valid skill name (lowercase letters, numbers, single
hyphens) *and* equals the directory the skill sits in. A namespaced name
is skipped rather than loaded, so the playbooks were renamed on
2026-12-11 — the catalog's directory included, which was upper-case and
could not be loaded at all.

| `category:` | Playbooks |
|---|---|
| `automation` | `automation-orchestration` |
| `deployment` | `api-versioning`, `container-deployment`, `database-migration`, `ml-pipeline`, `release-governance` |
| `maintenance` | `disaster-recovery`, `improve-agent`, `incident-response`, `legacy-modernize`, `security-hardening`, `stability-lifecycle` |
| `monitoring` | `adoption-analytics`, `task-orchestration-review` |
| `workflow` | `feature-delivery-lifecycle`, `multi-stage-code-review`, `plan-then-execute`, `product-discovery-sprint`, `workflow-catalog` |

`task-orchestration-review` joined this list on 2026-11-30, when its
`name:` gained the `workflows:` prefix and `risk:` arrived with it, in
`eafb4a898` (dated 2026-11-30). It became a workflow playbook by the
definition then in force, and under the definition above — which keys on
`risk:` — it is a playbook from that same date. `category:` had arrived
two days earlier, with the file (`2f327b967`, 2026-11-28).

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
workflow added from now on gets a skill directory whose `name:` is the
directory's name, a `category:`, a row in
`.claude/skills/workflow-catalog/SKILL.md`, and — if it settles a rule
worth keeping — a decision file in this directory.
