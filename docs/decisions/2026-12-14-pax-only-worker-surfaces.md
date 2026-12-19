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
3. Crow stays. It is Python. Its worker row is not selectable today: the registry checks for `crow` (`mahavishnu/workers/registry.py:380`) while the installed executables are `crow-cli` and `crow-mcp`, and the factory builds only `shepherd`. Repairing that is cleanup work, not a reason to drop Crow.
4. Pi, OpenClaw and the other non-Python coding harnesses are retirement candidates. No row leaves the registry until the row-by-row review below has decided it.

## Decisions of 2026-12-15

The operator answered the open questions in a walkthrough. These refine the decision above.

- **Registry scope:** a row-by-row review of the 42 built-ins decides each row on reachability and actual use. DeepAgents (`terminal-deepagents`) is decided in that review like any other row. No removal has been approved.
- **Durable session substrate:** not chosen yet. Herdr passed five of six checks on the release binary on 2026-12-14 (state, exact-once multiline prompt, attach and detach, restart resume, launchd). Still to check: the blocked state, a smoke test on the Homebrew build, and Pax's session store. tmux stays.
- **Result channel:** a Pax plugin writes a result file (final text, usage, exit reason) that Mahavishnu reads, pending the session-store inspection. Session-Buddy is the secondary record, not the capture mechanism.
- **Merge review:** Pax runs beside Claude for a fixed number of merges, and the review pool switches only if the verdicts agree.
- **Bifrost:** retired. The caller check comes first, then `mahavishnu/bifrost`, Oneiric's `llm` Bifrost adapter and the settings block go.
- **Host-integration consolidation:** every phase is held until the row review and the substrate evidence are in.
- **Workflow-stage pilot:** redesigned around Pax; `pi-then-local` becomes an on-demand Pax stage, independent of Task 17.
- **Crow:** the `terminal-crow` row is repaired now (executable check, factory entry); direct Python integration is planned for later.
- **Pax herdr plugin:** enabled in the operator's config.
- **Authorization:** nothing beyond this walkthrough counts as authorized.

## What this supersedes

- The closing clause of `2026-12-11-pax-main-harness-adoption.md`: "Pax replaces the operator's harness, not the fleet's worker surfaces." The rest of that record stands.
- `2026-11-05-terminal-codex-worker-and-bifrost-routing.md` in full. The Codex worker does not stay, so its Bifrost route has no producer. Bifrost itself is retired (2026-12-15).

## Not decided here

- The durable session substrate for long-lived Pax workers. Herdr passed five of six checks on the release binary on 2026-12-14; the blocked state, a smoke test on the Homebrew build and Pax's session store are still to be checked.
- The date the merge-review pool switches. It runs `terminal-claude` today; Pax runs beside it for a fixed number of merges and the pool switches only if the verdicts agree.
- The result channel's final shape. A Pax plugin that writes a result file is the working choice, pending the inspection of Pax's session store.
- The row-by-row registry list. The review of 2026-12-15 decides each of the 42 rows on reachability and actual use, DeepAgents included; the operator has not approved any row's removal.

## Gate

No default changes until a real Vishnu-pool read-only task records the executable (`pydantic-ai-pax`, not bare `pax`), the provider-qualified model string Pax receives, the permission source, the working directory, and cleanup on success, failure and timeout. The isolated canary of 2026-12-14 did not record those.

## Consequences

- Three harness rows remain in principle (Pax, Shepherd, Crow) beside the generic shell and MCP infrastructure.
- Session capture and the merge trigger run from Claude Code hooks in akosha, crackerjack and session-buddy today. They need Pax-side triggers before the Claude hooks are removed; removing the hooks first stops auto-merge.
- Source-read estimates across the Core 6 repositories: about 3,150 Python lines deleted and about 2,300 retargeted. The larger saving is duplicated host-integration code, which is a separate plan.
- Some parts grow: Pax-side triggers for session capture and merge, a Pax installer for skills and agents, and a Pax-driven AI-fix loop for Crackerjack.
- Each worker's result is also recorded in Session-Buddy as the secondary store. It stores but does not capture: something else still produces the final text and usage.

## Rollback signal

Any of these, and the registry cleanup does not start:

- Pax cannot run a read-only pool task unattended.
- The model resolver cannot produce a provider-qualified name.
- A denied approval is reported as success (exit 0 under `DenyUnanswered`).
