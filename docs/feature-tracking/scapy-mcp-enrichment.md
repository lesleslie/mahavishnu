---
name: scapy-mcp-enrichment
status: built
date: 2026-09-06
last_reviewed: 2026-12-19
owner: mahavishnu-orchestrator
role: canonical
---

# Feature: scapy-mcp-enrichment

**Owner:** mahavishnu-orchestrator
**Created:** 2026-09-06
**Last updated:** 2026-09-06
**Repo(s):** `~/Projects/flowscape/`, `~/Projects/scapy-mcp/`, `~/Projects/mahavishnu/`

## State — pick one

- [x] **built** (code merged, no callers wired)
- [ ] **wired** (entry-point exists; integration contract executed end-to-end)
- [ ] **adopted** (in active use by ≥1 user/workflow/agent)

> Filed per `wire-up-contract.md` after L6 B2 finding in `docs/adr/0016-multi-agent-review.md`. The Flowscape plan (`docs/plans/.archive/2026-08-31-flowscape.md` rev 5) ships the `EnrichmentRegistry` plumbing but with `enrichment.scapy_mcp_enabled = false` default, so the production code path does not exercise the hook. Per the contract, this is `built, not wired` — adoption requires flipping the default AND proving an end-to-end smoke check.

## Wiring checklist

- [ ] Entry point registered (CLI command / MCP tool / FastAPI route / handler)
- [x] Trigger path identified (who calls this, and from where)
- [ ] Returns / state updates land in expected destination
- [ ] End-to-end smoke check documented (one command that proves it works)
- [ ] Observability hook in place (log/metric/trace)
- [ ] Rollback signal defined

## Built (yes/no)

yes — code merged to `docs/plans/.archive/2026-08-31-flowscape.md` rev 5 and `docs/specs/.archive/2026-08-31-flowscape-design.md` rev 3 (2026-09-06). Hook scaffolding specified; the scapy-mcp server plan (`docs/plans/.archive/2026-09-06-scapy-mcp.md`, `status: shipped`) has landed.

## Wired (yes/no)

no — `enrichment.scapy_mcp_enabled = false` default means no production code path exercises the hook.

## Trigger path

`src/flowscape/graph.py:derive_snapshot()` calls `EnrichmentRegistry.default().enrich_edge(edge)` per `FlowEdge` at the 10Hz publish cadence (plan line 197-198, plan line 430). `src/flowscape/heuristics.py:BeaconingDetector.__init__` / `PortScanDetector.__init__` accept `EnrichmentHook | None` via DI for confidence boost (plan line 832). Both call sites default to no-op when `scapy_mcp_enabled = false`.

## Integration point

scapy-mcp enrichment metadata merges into the `FlowEdge` proto published over the Swift↔Python `data.sock` (SOCK_SEQPACKET, spec lines 234-249). The no-payload guarantee (spec line 29) is preserved because the hook receives `(FlowEdge, HeuristicEvent)` metadata, never packet bytes. **Note:** `GraphEdge` and `HeuristicEvent` types referenced by ADR 0016 do not exist in `proto/flowscape.proto` today (L2 B1 finding) — proto edit is a v2 follow-up.

## End-to-end check

> **Cannot be named until v2 fixes ship.** Required pieces (per L5 BLOCKERs):
>
> 1. Add 4 mandatory feed observability metrics to `EnrichmentRegistry` (`entities_count`, `last_updated_timestamp`, `errors_total`, `cycles_total`)
> 2. Specify `flowscape doctor --enrichment` output envelope
> 3. Define SLO targets (latency p99, availability, error rate)
> 4. Fix the 100ms × 5000-edges-per-tick math (batch per-tick OR document drop policy)
>
> Once those are in place, the canonical end-to-end check will be: a FastMCP in-memory mock scapy-mcp server + a Flowscape integration test asserting `enrich_edge()` round-trips and the feed-state signals increment correctly.

## Blocker

Five BLOCKERs from the 6-agent review of ADR 0016 must close before state transitions to `wired`. Four are deferred to a v2 revision (GDPR reframe, timeout batching math, phantom APIs/types, observability/SLO/rollback); one is closed by this file (built-not-wired declaration). The scapy-mcp server itself is built: `docs/plans/.archive/2026-09-06-scapy-mcp.md` is `status: shipped` (corrected 2026-12-19 — the earlier claim it was not yet built was stale; its registration is in `settings/ecosystem.yaml`).

## Next action

**Corrected 2026-11-28 — Phase 0a is done.** The previous next action
listed "Phase 0a (immediate, prerequisite for `wired`)" as
outstanding: register `scapy-mcp` in `settings/ecosystem.yaml`. That
registration is present (`settings/ecosystem.yaml:441-446` — `name: scapy-mcp`, `package: scapy_mcp`, `nickname: scapy`, `role: tool`,
`status: active`), and both named plans are `status: shipped`:
`docs/plans/.archive/2026-09-06-registry-manifest-migration.md` and
`docs/plans/.archive/2026-09-06-scapy-mcp.md`. Note that
`settings/ecosystem.yaml` is gitignored, so the registration lives in
the operator's local manifest rather than in version control.

**Phase 1 (owner: mahavishnu-orchestrator, target: 2026-12-12)**: Ship
the 5 BLOCKERs in `docs/adr/0016-multi-agent-review.md` §"Recommended
path forward" items 3-7 (feed observability, SLOs, doctor envelope,
timeout batching, registry realignment). Re-run the integration test as
the canonical "wired" smoke check. (The previous target, 2026-09-13,
has passed.)

The state stays `built`: the Flowscape enrichment hook is still gated
behind `enrichment.scapy_mcp_enabled = false`, so no production code
path exercises it.

## Related

- Plan: `docs/plans/.archive/2026-08-31-flowscape.md` (revision 5, 2026-09-06)
- Spec: `docs/specs/.archive/2026-08-31-flowscape-design.md` (revision 3, 2026-09-06)
- ADR: `docs/adr/0016-scapy-mcp-integration.md` (companion review at `docs/adr/0016-multi-agent-review.md`)
- Sibling plans: `docs/plans/.archive/2026-09-06-scapy-mcp.md`, `docs/plans/.archive/2026-09-06-registry-manifest-migration.md`, `docs/plans/.archive/2026-09-06-port-bodai-reconciliation.md`
- Precedent: `docs/adr/0015-multi-agent-review.md` (multi-agent review pattern)
- Policy: `docs/decisions/wire-up-contract.md` (built/wired/adopted states)
- Policy: `docs/decisions/mcp-backend-wiring-discipline.md` (§3 feed observability requirements)

## How to save to Session-Buddy

After completing this file, persist a one-line summary to Session-Buddy
for cross-session retrieval by calling the Session-Buddy MCP tool
`store_reflection` with the following shape (replace the `<…>` values
from the fields above):

```python
mcp__session - buddy__store_reflection(
    content=(
        "Feature scapy-mcp-enrichment: state=built, "
        "built=yes, wired=no, "
        "blocker=5 BLOCKERs from ADR 0016 6-agent review must close before wired (feed observability, SLOs, doctor envelope, timeout batching, registry realignment), "
        "next=close BLOCKERs in 0016-multi-agent-review.md §Path Forward items 3-7 by 2026-12-12 (Phase 0a registry-migration task is already done)"
    ),
    tags=[
        "feature-tracking",
        "scapy-mcp-enrichment",
        "wire-up-state",
        "built-not-wired",
    ],
)
```

That call returns a reflection ID; paste that ID into the section below
so the long-form record and the searchable reflection stay linked.

## Session-Buddy

- Reflection ID: \<returned by store_reflection, e.g. "r_abc123…">
- Saved at: \<ISO timestamp from the call's response>
