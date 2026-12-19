# Bodai Ecosystem Architecture Audit — 2026-12-18

**Status:** advisory audit verdict and sequencing recommendation
**Scope:** Mahavishnu, Oneiric, Session-Buddy, Akosha, Crackerjack, mcp-common,
and Bodai
**Related:** `docs/adr/020-bodai-ecosystem-memory-architecture.md`,
`docs/architecture/ARCHITECTURE.md`

## Verdict

**Architecturally sound, but not yet architecturally converged.**

No redesign, new orchestration layer, or repository consolidation is needed.
The existing component boundaries are workable; the remaining work is to
converge authority, evidence, and operational contracts across those
boundaries.

Component ownership in ADR 020 is endorsed:

| Component | Owns |
|---|---|
| Mahavishnu | Orchestration and workflow state |
| Oneiric | Substrate and adapters |
| Session-Buddy | Session evidence |
| Akosha | Semantic intelligence |
| Crackerjack | Quality evidence |
| mcp-common | Protocols, auth, and transport |
| Bodai | Curated continuity |

mcp-common owns **how** components communicate, not **what** they decide.

## Highest-priority risk

Worker isolation versus shared operator authority.

The worker launch path in
`integration/fanout-2026-12-18-1-mergeable`
(`mahavishnu/workers/pax_launch.py:146-158`) gives a fleet worker the operator's
full Session-Buddy profile. As a result, `run.permissions=read-only` does not
reach MCP tools. Keep memory sharing, but separate the worker's identity and
read/write/admin capability from the operator's.

## Other findings

- Fleet embedding target is **1024** (operator decision, 2026-11-20), while the
  live Session-Buddy default is **768**.
- mcp-common owns how components communicate, not what they decide.
- OTel producer transport is HTTP/protobuf on `:4318`.
- The execution index is advisory and reads no machine state; preserves marked
  holds and never turns the index into an authorization grant.

## Recommended sequence

### Wave 0 — Convergence

- Converge branches and worktrees.
- Regenerate indexes rather than hand-editing generated files.
- Preserve `execution_hold` and authorization metadata on ranked plans.

### Wave 1 — Authority and baseline

- Worker identity and scoped MCP authority.
- Verified authentication channel.
- Control-plane consolidation.
- Golden workflow provenance.
- Green quality baseline and orphan triage.

### Wave 2 — Contracts and evidence

- Embedding width target of 1024.
- Oneiric contracts.
- Session-Buddy evidence.
- Akosha warm tier.
- Configuration and observability convergence.

### Wave 3 — Runtime and lifecycle

- Native LLM routing.
- Pax lifecycle and policy.
- Pydantic AI adoption surface completion.
- Host integration.
- Review economics.

### Wave 4 — Quality and output

- Retrieval and content quality.
- Worker output compaction.

## Operating principles

- Prefer narrowing and simplifying existing surfaces over adding parallel
  abstractions.
- Keep memory sharing while separating worker identity and authority.
- Treat generated indexes and audit output as evidence, not authorization.
- Record architectural decisions in `docs/decisions/` or `docs/adr/` as
  appropriate; keep recommendations executable through the plan index.
