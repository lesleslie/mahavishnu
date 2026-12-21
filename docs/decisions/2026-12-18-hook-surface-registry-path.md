---
status: active
role: canonical
topic: hook-surface-registry
title: "The fleet hook surface is recorded in a tracked registry, and drift in either direction is rejected"
date: 2026-12-18
last_reviewed: 2026-12-18
---

## Context

Claude Code runs hooks from three places: a repository's own
`.claude/hooks/` (registered in that repository's `.claude/settings.json`),
the operator's `~/.claude/hooks/`, and installed plugins.

A hook that moves, is renamed or is deleted **without its registration
following it fails silently**. Claude Code does not report a missing
hook; it does not run it, and it does not say so. Nothing in the tree
records what the fleet actually runs.

That is not hypothetical. The Session-Buddy lifecycle hooks
(`sb_checkpoint.py`, `sb_session_end.py`, `pre_compact_sync.py`,
`sb_post_tool.py`) lived loose in `~/.claude/scripts/` and called
Session-Buddy's tools by their **old, unprefixed** names — `checkpoint`,
`end`, `pre_compact_sync`, `_code_ingest_file_impl`. Every one of those
calls had been `Unknown tool` since the component-prefix convention
landed, and the scripts discarded the response, so the hooks reported
success while doing nothing. It went unnoticed for a month. The same
morning, the memory-health tools read `<data_dir>/memory/reflections.db`
— a file no writer ever created — so every count came back zero and the
tools reported a healthy, *empty* store.

Both defects were invisible for the same reason: nothing compared what
the tree claimed against what the tree did.

The plan that owns the repair
(`docs/plans/.archive/2026-11-21-fleet-session-start-status-banners.md`, Phase 4)
named `bodai/config/ecosystem.yaml` as the registry's path. **That path
cannot be used**, and the reason is worth recording rather than
discovering again.

## The path conflict

`bodai/config/ecosystem.yaml` has two other meanings, and both are
enforced:

1. **A legacy combined registry, held retired.**
   `bodai/tests/test_portmap_sync.py::test_the_single_combined_registry_is_gone`
   asserts that the file does not exist, under `REQ-FLEETREG-002`. The
   fleet's registries were split into `config/components.yaml` (the ADR
   019 core set) and `config/mcp-servers.yaml` (the integration
   servers), and the combined file was retired. Recreating it — with
   any content — resurrects a retired path and breaks an enforced test.

2. **A different, gitignored, per-machine catalog.**
   `settings/ecosystem.yaml` is the orchestrator-managed catalog. It is
   **gitignored**, because it carries this machine's absolute paths and
   the `visibility: private` marker that withholds a proprietary
   component from the published registry
   (`docs/decisions/2026-11-22-registry-scope-and-private-component-withholding.md`).
   A tracked hook registry cannot live at that name either, and could
   not carry absolute paths if it did.

One filename, two enforced meanings, neither available.

## Decision rule

**The fleet's hook surface is recorded in a tracked registry, and the
registry is compared to the live trees in both directions.**

- The registry lives at **`bodai/config/hook-surface.yaml`** — a name
  that is used for nothing else, and that follows the sibling
  `config/portmap.yaml` / `config/storage-map.yaml` convention.

- The registry is **tracked**, and therefore carries `~`-relative paths
  only. A tracked file that carried absolute paths would be
  per-machine, and this one ships with the source. This is the same
  line the fleet draws for `settings/ecosystem.yaml`, drawn the other
  way round.

- The registry records **both sides** of every registration: the
  scripts a component owns, and the events each script is registered
  for. One side alone leaves a hole — the registry-only side hides a
  broken registration, the live-only side lets a new hook land without
  anybody recording what the fleet runs.

- Drift is rejected in **both directions** by
  `bodai/tests/test_hook_surface_sync.py`: a registry entry that names
  a hook which is gone, and a hook that exists without being named.
  The operator's own `~/.claude/hooks/` is covered too, including that
  a copy there still matches the repository file it was copied from.
  JSON is compared semantically, so a file rewritten with its keys in a
  different order is not drift.

- A component that is not on this machine is **skipped**, not failed.
  The registry is a fleet statement; the trees it is checked against
  are per-machine.

- The legacy `bodai/config/ecosystem.yaml` stays retired. The
  enforced guard in `bodai/tests/test_portmap_sync.py` is not weakened
  to make room for this.

## Consequences

- The banners plan's Phase 4 exit criterion is **amended** in the plan
  itself, from `bodai/config/ecosystem.yaml` to
  `bodai/config/hook-surface.yaml`, with this record named. The plan's
  narrowing is recorded here and reflected there, as
  `2026-11-22-registry-scope-and-private-component-withholding.md`
  requires.
- The registry is a promise: adding a hook script to a repository's
  `.claude/hooks/` without recording it fails the drift test. That is
  the intent. A hook that lands without being recorded is the exact
  failure this decision exists to prevent.
- The operator-level registrations in `~/.claude/settings.local.json`
  are **backward-checked only** — every registration must name a
  script the registry knows, and the path must resolve — because that
  file is per-machine and a machine without it is not wrong.
- The registry does not replace the hooks' own tests. It says which
  hooks exist and what they are registered for; it does not say they
  work.

## Fulfils

`REQ-FLEETHOOK-004`.
