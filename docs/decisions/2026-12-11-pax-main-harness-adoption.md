---
status: active
role: canonical
kind: decision
date: 2026-12-11
last_reviewed: 2026-12-11
superseded_by:
blocks_on: []
topic: pax-harness
title: "Pax is adopted as the main harness without the Phase C pilot"
related:
  - docs/plans/2026-12-11-pax-main-harness-and-review-economics.md
  - docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md
  - docs/decisions/2026-11-28-pax-and-bodai-memory.md
  - docs/decisions/2026-12-11-oneiric-pax-bridge.md
  - docs/decisions/2026-12-14-pax-only-worker-surfaces.md
---

# Pax is adopted as the main harness without the Phase C pilot

> **Superseded in part (2026-12-14).** The closing clause of *Consequences* — "Pax replaces the operator's harness, not the fleet's worker surfaces" — is superseded by `docs/decisions/2026-12-14-pax-only-worker-surfaces.md`. The rest of this record stands.

## Context

Phase C of `docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md`
is a two-day, eight-person-hour paired pilot: four task cases run in Pax,
in the current harness and in Hermes Agent, plus a 45-minute
session-import probe, with a predeclared decision rule. It has been
`ready` since 2026-11-30 and has never run.

On 2026-12-11 the operator decided that the pilot is **not** a
precondition: Pax is to become the main harness without it. This record
states what that decision accepts.

## Decision

**Pax is adopted as the main harness. Phase C's paired pilot is not run,
and is superseded by this decision.**

## What the pilot would have measured

The four paired cases, and what each was for:

| Case | What it tested | Now |
|---|---|---|
| Instruction and agent routing | that a named agent's role, description and declared tools reach the run, including a folded `description: >-` agent | **Unmeasured by comparison.** Phase A1 of `docs/plans/2026-12-11-pax-main-harness-and-review-economics.md` makes the estate readable instead, and its exit criterion is a round-trip through the harness's own reader. |
| Single-repo code change | a bounded change with its focused test, and the exact diff | **Unmeasured by comparison.** Ordinary use. |
| MCP/profile integration | 3-5 calls across Mahavishnu and Session-Buddy/Akosha, the `standard` profile, the real `tools/list` surface | **Unmeasured by comparison.** The `bodai` server is mounted for a Pax run by Phase A3 of `docs/plans/2026-12-11-pax-main-harness-and-review-economics.md`, per rule 1 of `2026-11-28-pax-and-bodai-memory.md`, so memory is exercised rather than only tool-calling. |
| Quality-gated delivery | a small failure under a pytest + Ruff/ty contract, with worktree isolation verified | **Unmeasured by comparison.** The merge pipeline's own worktree isolation is unchanged by the harness. |

The session-import probe was separate from the paired cases, and had no
part in the decision rule:

| Probe | What it tested | Now |
|---|---|---|
| Session-import probe | `/resume claude` fidelity for a session with a tool call, an attachment and a subagent result | **Unmeasured, and accepted as lossy.** Nothing in the fleet's workflow depends on importing a Claude Code session into another harness. |

The decision rule the pilot would have applied: every safety, worktree
and MCP-profile check passes; at least 3 of the 4 paired cases meet the
same independent acceptance rubric with no MCP regression; and a
measurable benefit of about 15% on cost or wall-clock without more than
10% worsening of the other. The probe was not one of the four, and did
not count towards the 3.

## What is accepted as unmeasured risk

1. **No paired comparison exists**, so "Pax is not worse" is an
   assumption, not a measurement. The first weeks of ordinary use are
   the substitute, and they are not a controlled comparison.
2. **The 15% benefit bar is not tested.** The review-economics phases of
   `docs/plans/2026-12-11-pax-main-harness-and-review-economics.md` are
   what make cost measurable at all; before them no review dispatch
   records its tokens.
3. **Pax is 0.x.** 0.80.0 was installed when this record was written
   (2026-12-11); 0.81.0 was installed on 2026-12-12. The harness policy
   allows API changes between minors, and 1.0 was expected around late
   December 2026. Every finding about Pax in the adoption plan must be
   re-read after an upgrade; the findings were re-checked against
   0.81.0 on 2026-12-13 and their verdicts did not change.

## What replaces the pilot's gates

The pilot's setup gates that still bind are now phases of
`docs/plans/2026-12-11-pax-main-harness-and-review-economics.md`, and each
is a precondition for ordinary use rather than for a measurement:

| Pilot gate | Now |
|---|---|
| Tighten `permissions` to `auto` or stricter | **Met by the default.** `run.permissions` defaults to `auto` at 0.80.0 and at 0.81.0. |
| Pin the repo-context walk-up roots to the worktree | **Phase A3**, operator setting. `repo_context.walk_up_roots` defaults to `['~']`, a home-wide read scope. On this machine it reads `[]` (re-read 2026-12-13), so A3 verifies it rather than setting it. |
| MCP trust | **Phase A3**, operator accept per repo. This repository is trusted (re-read 2026-12-13); the other repos still need the accept. |
| Same model on both sides | **Phase A3**, operator setting. At the 2026-12-11 reading Pax had no model configured; the 2026-12-13 re-read finds two configured models, neither of them the fleet's MiniMax route. |
| Agent estate readable | **Phase A1** of `docs/plans/2026-12-11-pax-main-harness-and-review-economics.md`. 56 of 58 agent files carry a folded description that the harness's YAML-less reader turns into the literal `>-`. |
| The session's events reach the bus | **Phase A2** of `docs/plans/2026-12-11-pax-main-harness-and-review-economics.md`. The bridge publishes a Pax event, but its vocabulary does not name `pax` and its event map has no entry for Pax's four event names, so the event reaches the unknown fallback. |
| Memory over MCP, never over the database | Rule 1 of `2026-11-28-pax-and-bodai-memory.md`, unchanged; the `bodai` server is mounted for the run by **Phase A3** of `docs/plans/2026-12-11-pax-main-harness-and-review-economics.md`. |

## Rollback signal

Any of these means the adoption is wrong and the decision is reopened:

- a required operator control (approval, worktree isolation, MCP profile
  scoping) cannot be reproduced under Pax;
- a session reads outside the workspace after Phase A3;
- an agent is routed by a description the file does not carry after
  Phase A1.

## Consequences

- Phase C is no longer ready work. Its row in the adoption plan's phase
  table is marked superseded by this decision.
- The plan that carries the replacement work is
  `docs/plans/2026-12-11-pax-main-harness-and-review-economics.md`.
- Nothing here removes the harness-agnostic posture of the fleet's own
  code: the adapters, the terminal workers and the jail are unchanged.
  Pax replaces the operator's harness, not the fleet's worker surfaces.
