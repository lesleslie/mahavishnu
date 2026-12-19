---
status: active
role: canonical
kind: decision
date: 2026-12-19
last_reviewed: 2026-12-19
superseded_by:
blocks_on: []
topic: pax-only-focus
title: "Mahavishnu supports and integrates only Pydantic AI and Pax going forward"
related:
  - docs/decisions/2026-12-11-pax-main-harness-adoption.md
  - docs/decisions/2026-12-14-pax-only-worker-surfaces.md
  - docs/decisions/2026-12-06-pydantic-ai-posture.md
  - docs/decisions/2026-11-28-pax-and-bodai-memory.md
---

# Mahavishnu supports and integrates only Pydantic AI and Pax going forward

## Context

Mahavishnu was recently being developed as a harness-agnostic control plane, with
compatibility layers for several coding-agent harnesses and agent frameworks.
On 2026-12-19 the operator changed that direction: the fleet's focus is now
Pydantic AI and Pax only.

## Decision

1. **Pydantic AI is the agent framework, and Pax is the coding-agent harness,
   that Mahavishnu supports and integrates going forward.** New features, tools,
   hooks, plugins, worker surfaces and tests target Pydantic AI and Pax directly.
2. **Harness-agnosticism is no longer a design goal.** Do not invest in keeping
   other coding-agent harnesses or agent frameworks at feature parity, and do
   not add new compatibility shims for them. Existing abstraction layers are
   candidates for simplification or removal when they are next touched.
3. **The existing estate is not deleted by this record.** Existing adapters,
   compatibility copies and test fixtures for other harnesses remain until a
   separate change retires them. This decision sets the forward direction; it
   does not schedule or authorise any particular deletion.

## Relationship to earlier decisions

- `2026-12-11-pax-main-harness-adoption.md` made Pax the primary harness; this
  decision narrows the forward focus to Pydantic AI and Pax only.
- `2026-12-14-pax-only-worker-surfaces.md` kept Shepherd and Crow as standing
  worker surfaces and treated other harnesses as retirement candidates. To the
  extent that record treats non-Pydantic-AI or non-Pax surfaces as ongoing
  commitments, this decision supersedes it: the forward target is Pydantic AI
  and Pax only. Retirement timing remains a separate decision.
- `2026-12-06-pydantic-ai-posture.md` listed Agno as staying; that posture is
  superseded for future work by this decision, which targets Pydantic AI and
  Pax only.

## Consequences

- Roadmaps, plans and reviews should evaluate new work against Pydantic AI and
  Pax, not against parity across multiple harnesses or agent frameworks.
- Harness-agnostic frameworks and compatibility layers are legacy surfaces,
  maintained only as needed before retirement.
- Repository-local assets and docs should describe and support Pax as the
  operating harness rather than maintaining multi-harness parity.
