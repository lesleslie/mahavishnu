---
status: active
role: canonical
topic: registry-scope-private-withholding
title: "Registry scope, private-component withholding, and what a plan may narrow"
date: 2026-11-22
last_reviewed: 2026-12-15
---

## Context

The fleet publishes its own inventory: `BODAI_REPO_REGISTRY.md` is
tracked in a **public** repository and lists every Bodai-maintained
repository with its role, path, and Python floor. Some of the
operator's repositories are proprietary, and their names and roles are
not public information.

Two independent questions came up while consolidating the registries
(the plan `docs/plans/.archive/2026-11-22-fleet-registry-consolidation.md`):

1. **What may a plan narrow without asking?** The consolidation plan
   was written as "no proprietary component name appears in a tracked
   file in a public repository". Measurement showed about seventy
   tracked mentions across thirty files, and they are not equivalent:
   some are load-bearing configuration whose removal changes behaviour,
   some are dated records, and some describe the operator's own fleet
   composition. The plan's own exit criterion could not be met as
   written, and the narrowing existed only in a gitignored execution
   ledger — invisible to the next reader.

2. **How is a private component withheld?** The marker that decides
   whether a repository appears in the published registry is
   `visibility: private` on the repository's entry in
   `settings/ecosystem.yaml`. That file is **gitignored**: it is
   per-machine by design, because it carries this machine's absolute
   paths.

## Decision rule

**A plan may narrow its own scope, but the narrowing must be recorded
in a tracked decision file and reflected in the plan's decision rules
before the plan is marked complete.** The execution ledger is scratch
space; it is not the record. Where a plan's exit criterion cannot be
met as written, the criterion is amended in the plan itself, and the
reason and the residual risk live in a `docs/decisions/` file.

**A private repository is withheld from every section of the rendered
registry** — the active tables, the Deprecated/Archived section, the
Excluded section, and the summary counts. The marker is matched
case-insensitively, so the withholding is a rule and not a spelling
convention.

**The withholding is necessarily per-machine.** The marker lives in a
gitignored file, because the file also carries absolute paths. A
machine whose catalog lists a proprietary repository without the marker
will publish it. The tracked template
`settings/ecosystem.yaml.example` documents the field so the marker is
discoverable, and a fresh machine that seeds from the template has no
proprietary repositories to mark. **Tracking the names of the private
repositories in order to withhold them would defeat the purpose**, so
no such list exists in tracked data.

**The published registry is the artifact with a publication boundary.**
The rest of the fleet's tracked files keep their names:

- *Load-bearing* — `scripts/audit_mcp_launchers.py` carries a
  skip-list, `mahavishnu/workers/registry.py` registered an
  `application-synxis-crs` worker until the row review of 2026-12-15
  retired it (`docs/decisions/2026-12-14-pax-only-worker-surfaces.md`),
  and `patterns/**/*.yaml` lists a repository as a source. Removing a
  name changes behaviour.
- *Dated records* — ADRs, dated plans, dated reviews, dated security
  verifications, follow-ups, and the CHANGELOG. They record what was
  decided and audited at the time.
- *Fleet-composition documentation* — documents describing the
  operator's own machine. How much of that to publish is the operator's
  judgement, not this decision's.

## Status

Active. Applied by the phases 1 and 3 of
`docs/plans/.archive/2026-11-22-fleet-registry-consolidation.md`, and by the
bodai registry split (`config/components.yaml` /
`config/mcp-servers.yaml`).

The fleet-composition group is still open for the operator to decide.
