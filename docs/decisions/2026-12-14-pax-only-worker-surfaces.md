---
status: active
role: canonical
kind: decision
date: 2026-12-14
last_reviewed: 2026-12-18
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
2. Shepherd stays. It is a Python syscall jail (`mahavishnu/workers/shepherd_backend.py`), not a coding harness, and it remains the live default. On 2026-12-18 the registry row was renamed from `shepherd` to `terminal-shepherd` for consistency with `terminal-pax` and `terminal-crow`; no legacy alias is kept.
3. Crow stays. It is Python. Its worker row is not selectable today: the registry checks for `crow` (`mahavishnu/workers/registry.py:319`) while the installed executables are `crow-cli` and `crow-mcp`, and the factory builds only `shepherd`. Repairing that is cleanup work, not a reason to drop Crow.
4. Pi, OpenClaw and the other non-Python coding harnesses are retirement candidates. The row review below has now decided each row.

### Final worker roster (operator confirmation, 2026-12-18)

The fleet keeps three worker surfaces. They divide by execution model and
specialty, not by interchangeable coding harnesses:

| Worker | Strong point | Role |
|---|---|---|
| `terminal-pax` | General coding harness: one-shot CLI, repository context, MCP and policy plugins, explicit model selection | The default coding worker once the merge-review pilot agrees |
| `terminal-shepherd` | Python syscall jail: bodyless task or allowlisted shell command inside a confined workspace | Isolated execution and the pool default |
| `terminal-crow` | `crow-cli` ACP agent over HTTP-ACP: autonomous multi-step structured work through the Agent Client Protocol | ACP worker; not pool-capable |

`terminal-claude` is transitional only. It is retired after `terminal-pax` is
working and the merge-review pilot agrees; its `claude_tui` durable records
are re-tagged at that point. This confirmation corrects any reading of the
2026-12-14 decision as keeping only one worker.

## Decisions of 2026-12-15

The operator answered the open questions in a walkthrough. These refine the decision above.

- **Registry scope:** a row-by-row review of the 42 built-ins decides each row on reachability and actual use, DeepAgents (`terminal-deepagents`) included. That review is complete; see below.
- **Durable session substrate:** not chosen yet. Herdr passed five of six checks on the release binary on 2026-12-14 (state, exact-once multiline prompt, attach and detach, restart resume, launchd). Still to check: the blocked state, a smoke test on the Homebrew build, and Pax's session store. tmux stays.
- **Result channel:** a Pax plugin writes a result file (final text, usage, exit reason) that Mahavishnu reads, pending the session-store inspection. Session-Buddy is the secondary record, not the capture mechanism.
- **Merge review:** Pax runs beside Claude for a fixed number of merges, and the review pool switches only if the verdicts agree.
- **Bifrost:** retired. The caller check comes first, then `mahavishnu/bifrost`, Oneiric's `llm` Bifrost adapter and the settings block go.
- **Host-integration consolidation:** every phase is held until the row review and the substrate evidence are in.
- **Workflow-stage pilot:** redesigned around Pax; `pi-then-local` becomes an on-demand Pax stage, independent of Task 17.
- **Crow:** the `terminal-crow` row is repaired now (executable check, factory entry); direct Python integration is planned for later. The repair landed on 2026-12-16 — see "The Crow repair of 2026-12-16" below.
- **Pax herdr plugin:** enabled in the operator's config.
- **Authorization:** nothing beyond this walkthrough counts as authorized.

## Row review of 2026-12-15

The operator reviewed all 42 tracked rows group by group, on reachability and actual use. The pool factory builds shell workers and `terminal-shepherd` (then named `shepherd`) only, and rejects every other row; 23 rows were pool-capable.

| Outcome | Rows |
|---|---|
| Retired | 39 |
| Retired after the merge-review pilot, with its records re-tagged | `terminal-claude` |
| Repaired on 2026-12-16 | `terminal-crow` |
| Kept | `terminal-shepherd` (then `shepherd`) |
| Added by Task 17 on 2026-12-16 (opt-in) | `terminal-pax` |

The 39 retired rows are `terminal-qwen`, `terminal-codex`, `terminal-deepagents`, `terminal-clai`; the 16 utility rows (`terminal-shell`, `terminal-python`, `terminal-ipython`, `terminal-node`, `terminal-ssh`, `terminal-mysql`, `terminal-psql`, `terminal-turso`, `terminal-redis`, `terminal-wasmtime`, `terminal-wasmer`, `terminal-sqlite`, `terminal-mongo`, `terminal-kubectl`, `terminal-terraform`, `application-inkscape`); the six dead rows (`container`, `container-executor`, `apple-container`, `e2b-sandbox`, `gateway-openclaw`, `a2a`); the twelve application rows (`application-gimp`, `application-blender`, `application-vscode`, `application-penpot`, `application-grafana`, `application-porkbun-dns`, `application-porkbun-domain`, `application-synxis-crs`, `application-synxis-pms`, `application-graphics`, `application-neo4j`, `application-pycharm`); and `openhands` with its four MCP tools, worker module, settings block and two error codes.

Findings that drove the outcome:

- `deepagents-cli` 0.3.0 is deprecated deployment tooling, and the row's command exits 2. The coding agent is now `deepagents-code`. DeepAgents is LangChain's project on LangGraph, with a TypeScript package too.
- `clai` is the deprecated predecessor of Pax. Task 17 landed on 2026-12-16, so with `terminal-clai` gone the registry carries `terminal-pax` as an opt-in row.
- The twelve application rows only named an `mcp_server`; nothing read that field and their module was deleted in the 2026-09-24 purge. Those MCP servers are host-configured and unaffected.
- `openhands` had four MCP tools in the standard profile, no server on port 3000, no authentication in the client, and a `quality_score` that was the output's character count.
- Retiring `application-synxis-crs` removes the load-bearing example in `docs/decisions/2026-11-22-registry-scope-and-private-component-withholding.md`; that record is amended alongside.

A private row, `application-mdinject`, comes from the gitignored `settings/workers.local.yaml` and is not part of this review.

## The Crow repair of 2026-12-16

The row review left `terminal-crow` registered but unusable, and said so in two places: the row checked for an executable named `crow`, which does not exist (the installed executables are `crow-cli` and `crow-mcp`), and the worker factory built only `shepherd`, so the row could not be constructed. The two halves are repaired together, because either one alone leaves the row lying: fixing only the executable check would flip the row to `READY` in `mahavishnu workers list-types` while both spawn paths still refused it.

- **The executable check** now names the binary the operator has: `requires_tool="crow-cli"` (`mahavishnu/workers/registry.py`). The availability probe, the capability report and the factory's "tool not on PATH" error all read that field, so they now report the truth instead of naming a tool that does not exist.
- **The factory entry** is new: `mahavishnu/workers/acp_backend.py` holds `AcpWorker`, the client-side counterpart of `mahavishnu/acp/` (which is the server side). The worker launches `crow-cli acp --http --host <host> --port <port>` — Crow's ACP v1 agent over Streamable HTTP — unless the registry row names an `endpoint` to use instead, then opens a session and exchanges prompts with it. `WorkerManager._create_worker` dispatches `terminal-crow` to it explicitly (`ACP_WORKER_TYPES`).
- **The row's shape is unchanged**: no shell command, `complete_on_valid_json`, `MCP_CREDENTIAL` auth, not one-shot. Crow stays out of the pool allowlist — the pool layer routes the SHELL-runtime rows and `terminal-shepherd`, and an ACP agent is neither. Embedding Crow's Python API directly is still deferred, as the 2026-12-15 walkthrough decided.
- **The row is now `READY` in `mahavishnu workers list-types`, and that is true**: the binary is installed and the factory builds the row. It is still not pool-routable — `pool spawn`, the MCP `pool_spawn` tool and the envelope's worker allowlist all read the pool-capable set, which excludes an ACP agent. Only the worker factory builds it.
- **The host-privilege gate now covers it.** `mahavishnu workers execute --type terminal-crow` runs an agent on the host with the operator's credentials and no approval gate, exactly like the shell agents, so `--allow-host-agent` is required for it as well.

The wire contract is Crow's, and it is not the obvious one. The agent serves ACP at `<base>/acp`; `initialize` is the only POST that answers in the response body, and it returns `200` plus an `Acp-Connection-Id` header. Every other POST returns `202` with an empty body, and the reply arrives on a GET SSE stream — the connection-scoped one for `session/new`, the session-scoped one (connection id plus session id) for a session's prompt replies and notifications. A `session/prompt` POST must carry the `Acp-Session-Id` header, and `session/new` must carry an absolute `cwd`.

`tests/unit/workers/test_acp_backend.py` pins that contract: the fake agent answers `initialize` in the body, answers everything else with `202`, and delivers the replies on the event stream, so a client that speaks the wrong shape fails the tests. One test drives the client against the *installed* `crow-cli acp --http` and is skipped when the binary is absent.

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

- Three harness rows remain in principle (Pax, Shepherd, Crow). Until the merge-review pilot passes the registry holds `terminal-claude` and `terminal-crow` (repaired on 2026-12-16) alongside `terminal-shepherd`; Task 17 landed on 2026-12-16 and added `terminal-pax` as an opt-in row.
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
