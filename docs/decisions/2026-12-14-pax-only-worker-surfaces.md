---
status: active
role: canonical
kind: decision
date: 2026-12-14
last_reviewed: 2026-12-15
superseded_by:
blocks_on: []
topic: pax-only-worker-surfaces
title: "Pax is the fleet's only coding-agent harness; Shepherd and Crow stay"
related:
  - docs/decisions/2026-12-11-pax-main-harness-adoption.md
  - docs/decisions/2026-11-05-terminal-codex-worker-and-bifrost-routing.md
  - docs/plans/2026-11-28-native-llm-routing-service-implementation.md
---

# Pax is the fleet's only coding-agent harness; Shepherd and Crow stay

## Context

Pax became the operator's harness on 2026-12-11. The fleet's own worker surfaces stayed harness-agnostic. `mahavishnu/workers/registry.py` still carries 42 built-in entries (21 `terminal-*` rows, Shepherd, OpenHands, the OpenClaw gateway, four container runtimes, thirteen application rows and A2A), and the isolated-worker factory builds one type (`mahavishnu/workers/manager.py:134`).

The operator decided on 2026-12-14 that this is the wrong shape. The fleet should launch one Python-native coding harness, and the per-harness surface (permission vocabulary, environment injection, command-safety rules, capability probes, CLI allowlists, settings, help text) should collapse to one.

## Decision

1. Pax is the only coding-agent harness the fleet launches as a worker.
2. Shepherd stays. It is a Python syscall jail (`mahavishnu/workers/shepherd_backend.py`), not a coding harness, and it remains the live default.
3. Crow stays. It is Python. Its worker row is not selectable today: the registry checks for `crow` (`mahavishnu/workers/registry.py:319`) while the installed executables are `crow-cli` and `crow-mcp`, and the factory builds only `shepherd`. Repairing that is cleanup work, not a reason to drop Crow.
4. Pi, OpenClaw and the other non-Python coding harnesses are retirement candidates. The row review below has now decided each row.

## Decisions of 2026-12-15

The operator answered the open questions in a walkthrough. These refine the decision above.

- **Registry scope:** a row-by-row review of the 42 built-ins decides each row on reachability and actual use, DeepAgents (`terminal-deepagents`) included. That review is complete; see below.
- **Durable session substrate:** not chosen yet. Herdr passed five of six checks on the release binary on 2026-12-14 (state, exact-once multiline prompt, attach and detach, restart resume, launchd). Still to check: the blocked state, a smoke test on the Homebrew build, and Pax's session store. tmux stays.
- **Result channel:** a Pax plugin writes a result file (final text, usage, exit reason) that Mahavishnu reads, pending the session-store inspection. Session-Buddy is the secondary record, not the capture mechanism.
- **Merge review:** Pax runs beside Claude for a fixed number of merges, and the review pool switches only if the verdicts agree.
- **Bifrost:** retired. The caller check comes first, then `mahavishnu/bifrost`, Oneiric's `llm` Bifrost adapter and the settings block go.
- **Host-integration consolidation:** every phase is held until the row review and the substrate evidence are in.
- **Workflow-stage pilot:** redesigned around Pax; `pi-then-local` becomes an on-demand Pax stage, independent of Task 17.
- **Crow:** the `terminal-crow` row is repaired now (executable check, factory entry); direct Python integration is planned for later.
- **Pax herdr plugin:** enabled in the operator's config.
- **Authorization:** nothing beyond this walkthrough counts as authorized.

## Row review of 2026-12-15

The operator reviewed all 42 tracked rows group by group, on reachability and actual use. The pool factory builds shell workers and `shepherd` only, and rejects every other row; 23 rows were pool-capable.

| Outcome | Rows |
|---|---|
| Retired | 39 |
| Retired after the merge-review pilot, with its records re-tagged | `terminal-claude` |
| Repair pending | `terminal-crow` |
| Kept | `shepherd` |
| Added by Task 17 on 2026-12-16 (opt-in) | `terminal-pax` |

The 39 retired rows are `terminal-qwen`, `terminal-codex`, `terminal-deepagents`, `terminal-clai`; the 16 utility rows (`terminal-shell`, `terminal-python`, `terminal-ipython`, `terminal-node`, `terminal-ssh`, `terminal-mysql`, `terminal-psql`, `terminal-turso`, `terminal-redis`, `terminal-wasmtime`, `terminal-wasmer`, `terminal-sqlite`, `terminal-mongo`, `terminal-kubectl`, `terminal-terraform`, `application-inkscape`); the six dead rows (`container`, `container-executor`, `apple-container`, `e2b-sandbox`, `gateway-openclaw`, `a2a`); the twelve application rows (`application-gimp`, `application-blender`, `application-vscode`, `application-penpot`, `application-grafana`, `application-porkbun-dns`, `application-porkbun-domain`, `application-synxis-crs`, `application-synxis-pms`, `application-graphics`, `application-neo4j`, `application-pycharm`); and `openhands` with its four MCP tools, worker module, settings block and two error codes.

Findings that drove the outcome:

- `deepagents-cli` 0.3.0 is deprecated deployment tooling, and the row's command exits 2. The coding agent is now `deepagents-code`. DeepAgents is LangChain's project on LangGraph, with a TypeScript package too.
- `clai` is the deprecated predecessor of Pax. Task 17 landed on 2026-12-16, so with `terminal-clai` gone the registry carries `terminal-pax` as an opt-in row.
- The twelve application rows only named an `mcp_server`; nothing read that field and their module was deleted in the 2026-09-24 purge. Those MCP servers are host-configured and unaffected.
- `openhands` had four MCP tools in the standard profile, no server on port 3000, no authentication in the client, and a `quality_score` that was the output's character count.
- Retiring `application-synxis-crs` removes the load-bearing example in `docs/decisions/2026-11-22-registry-scope-and-private-component-withholding.md`; that record is amended alongside.

A private row, `application-mdinject`, comes from the gitignored `settings/workers.local.yaml` and is not part of this review.

## What this supersedes

- The closing clause of `2026-12-11-pax-main-harness-adoption.md`: "Pax replaces the operator's harness, not the fleet's worker surfaces." The rest of that record stands.
- `2026-11-05-terminal-codex-worker-and-bifrost-routing.md` in full. The Codex worker does not stay, so its Bifrost route has no producer. Bifrost itself is retired (2026-12-15).

## Not decided here

- The durable session substrate for long-lived Pax workers. Herdr passed five of six checks on the release binary on 2026-12-14; the blocked state, a smoke test on the Homebrew build and Pax's session store are still to be checked.
- The date the merge-review pool switches. It runs `terminal-claude` today; Pax runs beside it for a fixed number of merges and the pool switches only if the verdicts agree.
- The result channel's final shape. A Pax plugin that writes a result file is the working choice, pending the inspection of Pax's session store.
- The date `terminal-claude` leaves the registry. It goes after the Pax-beside-Claude merge-review pilot agrees, and its 1,105 `claude_tui` durable records are re-tagged to the new backend at that point.

## Gate

No default changes until a real Vishnu-pool read-only task records the executable (`pydantic-ai-pax`, not bare `pax`), the provider-qualified model string Pax receives, the permission source, the working directory, and cleanup on success, failure and timeout. The isolated canary of 2026-12-14 did not record those.

## Consequences

- Three harness rows remain in principle (Pax, Shepherd, Crow). Until the merge-review pilot passes the registry holds `terminal-claude` and `terminal-crow` (under repair) alongside `shepherd`; Task 17 landed on 2026-12-16 and added `terminal-pax` as an opt-in row.
- Session capture and the merge trigger run from Claude Code hooks in akosha, crackerjack and session-buddy today. They need Pax-side triggers before the Claude hooks are removed; removing the hooks first stops auto-merge.
- Source-read estimates across the Core 6 repositories: about 3,150 Python lines deleted and about 2,300 retargeted. The larger saving is duplicated host-integration code, which is a separate plan.
- Some parts grow: Pax-side triggers for session capture and merge, a Pax installer for skills and agents, and a Pax-driven AI-fix loop for Crackerjack.
- Each worker's result is also recorded in Session-Buddy as the secondary store. It stores but does not capture: something else still produces the final text and usage.

## Rollback signal

Any of these, and the registry cleanup does not start:

- Pax cannot run a read-only pool task unattended.
- The model resolver cannot produce a provider-qualified name.
- A denied approval is reported as success (exit 0 under `DenyUnanswered`).

The row review of 2026-12-15 is the operator's later decision: it retires the 39 rows while the conditions above are still unmet. Task 17 landed on 2026-12-16 and added `terminal-pax` as an opt-in row, so the registry has a Pax terminal worker again. The rollback for this cleanup is the commit that restores the rows.
