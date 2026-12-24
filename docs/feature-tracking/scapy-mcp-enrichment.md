---
name: scapy-mcp-enrichment
status: built
date: 2026-09-06
last_reviewed: 2026-12-24
owner: mahavishnu-orchestrator
role: canonical
---

# Feature: scapy-mcp-enrichment

**Owner:** mahavishnu-orchestrator
**Created:** 2026-09-06
**Last updated:** 2026-12-24
**Repo(s):** `~/Projects/flowscape/`, `~/Projects/scapy-mcp/`, `~/Projects/mahavishnu/`

## State — pick one

- [x] **built** (code merged, no callers wired)
- [ ] **wired** (entry-point exists; integration contract executed end-to-end)
- [ ] **adopted** (in active use by ≥1 user/workflow/agent)

> Filed per `wire-up-contract.md` after the L6 B2 finding in
> `docs/adr/0016-multi-agent-review.md`. The Flowscape plan ships the
> `EnrichmentRegistry` plumbing but with `enrichment.scapy_mcp_enabled
> = false` default, so the production code path does not exercise the
> hook. Per the contract, this is `built, not wired` — adoption
> requires flipping the default AND proving an end-to-end smoke check.

> **Corrected 2026-12-24.** This record previously described the
> trigger path as `EnrichmentRegistry.default().enrich_edge(edge)` per
> edge. That is the v1 shape: `default()` was removed on purpose (a
> defaulting lookup masks wiring bugs), and the call site is a
> per-tick *batch*. It also claimed the end-to-end check "cannot be
> named until v2 fixes ship" — the v2/v3 ADR revisions did ship, so the
> check is named below and is runnable today. The state is unchanged:
> still `built`.

## Wiring checklist

- [x] Entry point registered (CLI command / MCP tool / FastAPI route / handler)
- [x] Trigger path identified (who calls this, and from where)
- [ ] Returns / state updates land in expected destination
- [x] End-to-end smoke check documented (one command that proves it works)
- [ ] Observability hook in place (log/metric/trace)
- [x] Rollback signal defined

## Built (yes/no)

yes — the decision and its specifications are complete through ADR 0016
rev 4 (`docs/adr/0016-scapy-mcp-integration.md`), and Flowscape ships
the registry, the provider ABC, the batch interface and the no-op
default on `main`.

## Wired (yes/no)

no — no code path reaches scapy-mcp. `EnrichmentSettings.default_provider`
is `"noop"`, the no-op default is the only registered provider, and
there is no provider that calls `dissect_bytes`.

## Trigger path

`flowscape/graph.py:derive_snapshot_with_enrichment()` calls
`EnrichmentRegistry.get_provider(EnrichmentSettings.default_provider)`
and then `.enrich_batch(snapshot.edges)` — **once per publish tick**,
over the whole edge batch, not once per edge. The 100 ms budget is the
per-tick batch budget. A provider that raises (timeout, unreachable
backend) causes the whole snapshot to be dropped, and the publisher's
50 ms backpressure policy takes over.

Both call sites resolve to the no-op provider today:
`flowscape/graph_enrichment.py` registers `NoOpEnrichmentProvider`
under the name `"noop"` at module import, and
`flowscape/settings.py` sets `default_provider: str = "noop"`.

## Integration point

Enrichment metadata rides on the Python-side edge model
(`GraphEdgeData.enrichment`) and reaches the Swift side through the
JSON envelope the CLI emits. It does **not** reach the protobuf: the
wire format has no `enrichment` field, and `proto/flowscape.proto`
defines neither `GraphEdge` nor `HeuristicEvent` — the two types ADR
0016 §"Proto contracts" specifies. The no-payload guarantee is
unaffected either way: the hook receives edge and heuristic *metadata*,
never packet bytes.

## End-to-end check

```bash
python scripts/audit_scapy_enrichment.py --strict
```

One command, three repositories. It checks every surface the wiring
depends on against the repository that owns it, and exits non-zero
until they are all in place. The exit code is the answer to "is it
wired yet?", and the report names the surface that is missing.

The audit is a *wiring* audit: it says whether the surfaces exist. The
behavioural half of the check — an enrichment round-trip against a
mock scapy-mcp server, asserting the feed-state signals increment —
belongs to Flowscape's own integration suite
(`tests/integration/test_enrichment.py` per the wiring-discipline
policy §7.5), because that is where the code under test lives. It does
not exist yet; see the Blocker.

## Blocker

The provider that reaches scapy-mcp does not exist. `flowscape` ships
the registry, the ABC and the no-op default, but no implementation of
`EnrichmentProvider` calls `dissect_bytes` over an MCP client, so
there is nothing for the hook to select and no enrichment ever leaves
the machine.

Three surfaces are also absent on `flowscape` `main`, and the audit
names each one:

1. **The client provider** — the `EnrichmentProvider` implementation
   that calls scapy-mcp's `dissect_bytes`. Flowscape has no `mcp` or
   `fastmcp` dependency at all, so this is a new dependency and a new
   module.
2. **The feed signals** — `entities_count`, `last_updated_timestamp`,
   `errors_total` and `cycles_total` (wiring-discipline §7.2). They are
   specified in ADR 0016 and implemented on the unmerged Flowscape
   branch `feature/scapy-enrichment-feed-metrics` (`108bfaa`), together
   with `flowscape doctor --enrichment`. Neither is on `main`.
3. **The wire-format guard and the proto types** — the runtime guard
   (`wire_format_violation_total`, ADR 0016 review L5 B-Op6) and the
   `GraphEdge` / `HeuristicEvent` proto messages (review CB-5). These
   are not on the critical path for proving the hook is wired; the
   enrichment currently rides on the Python-side edge model alone.

The GDPR posture document (`docs/legal/GDPR_POSTURE.md`) exists and
takes a position. Its full controller/processor reframe and the
Article 35 DPIA are v1.x-public-release prerequisites, not pre-1.0
internal work, and do not block this transition.

## Next action

**Owner: flowscape, target 2027-01-07** — implement the client
provider: a `ScapyMcpEnrichmentProvider(EnrichmentProvider)` that
calls `dissect_bytes` over an MCP client and implements `enrich_batch`
over the whole edge batch. Then merge
`feature/scapy-enrichment-feed-metrics` (`108bfaa`) into Flowscape
`main`, so the feed signals and `flowscape doctor --enrichment` are
present. Then add the §7.5 integration test against an in-memory
FastMCP mock scapy-mcp server.

Re-run `python scripts/audit_scapy_enrichment.py --strict` after each
step: the surfaces flip to present as they land, and the command
becomes the canonical "wired" proof.

**Owner: mahavishnu-orchestrator** — re-run the audit when the
Flowscape work lands, and flip this record to `wired` on the strength
of the audit's exit code rather than on prose.

## Related

- ADR: `docs/adr/0016-scapy-mcp-integration.md` (rev 4 — the decision)
- Review findings: `docs/adr/0016-multi-agent-review.md` (the 25
  BLOCKERs; items 3-7 closed as ADR body edits, the rest tracked here)
- Policy: `docs/decisions/mcp-backend-wiring-discipline.md` §7
  (consumer-side aggregation — the amendment that made this surface a
  first-class component)
- Policy: `docs/decisions/wire-up-contract.md` §4 (the built / wired /
  adopted vocabulary)
- Legal: `docs/legal/GDPR_POSTURE.md` (the posture document)
- Audit: `scripts/audit_scapy_enrichment.py` (the end-to-end check)
- Audit evidence: `docs/audit-inventory/scapy-enrichment-baseline.json`
  (the known gaps)

> The Flowscape and scapy-mcp implementation plans this record used to
> cite (`docs/plans/.archive/2026-08-31-flowscape.md`,
> `docs/plans/.archive/2026-09-06-scapy-mcp.md`) were untracked from
> git in `c9d7e1300` and do not resolve on a fresh clone. The ADR and
> the review findings are the durable record of what they decided.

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
        "blocker=no flowscape provider calls scapy-mcp's dissect_bytes, so no enrichment leaves the machine; "
        "feed signals and doctor --enrichment sit on unmerged flowscape branch 108bfaa, "
        "next=implement the client provider in flowscape, merge 108bfaa, add the 7.5 integration test, "
        "then re-run python scripts/audit_scapy_enrichment.py --strict to flip the record to wired"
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
