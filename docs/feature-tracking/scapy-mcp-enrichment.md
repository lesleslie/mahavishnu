---
name: scapy-mcp-enrichment
status: wired
date: 2026-09-06
last_reviewed: 2026-12-26
owner: mahavishnu-orchestrator
role: canonical
---

# Feature: scapy-mcp-enrichment

**Owner:** mahavishnu-orchestrator
**Created:** 2026-09-06
**Last updated:** 2026-12-26
**Repo(s):** `~/Projects/flowscape/`, `~/Projects/scapy-mcp/`, `~/Projects/mahavishnu/`

## State — pick one

- [ ] **built** (code merged, no callers wired)
- [x] **wired** (entry-point exists; integration contract executed end-to-end)
- [ ] **adopted** (in active use by ≥1 user/workflow/agent)

> **Corrected and wired 2026-12-26.** The 2026-12-24 correction stands:
> the lookup is name-driven (no `default()`), the call site is a per-tick
> batch, and the end-to-end check is the audit below. Flowscape `main`
> reached `fe3c655` (following `108bfaa` and `075ab98`), and
> `python scripts/audit_scapy_enrichment.py --strict` exits 0 with
> `state: wired`, 17 present / 0 missing. The behavioural half landed in
> `tests/python/integration/test_enrichment.py`. The shipped default stays
> default-off per ADR 0016 (`enrichment.scapy_mcp_enabled = false`,
> `default_provider = noop`); flipping `scapy_mcp_enabled = true` selects
> `scapy-mcp` through `EnrichmentSettings.selected_provider` and
> `resolve_provider()`.

## Wiring checklist

- [x] Entry point registered (CLI command / MCP tool / FastAPI route / handler)
- [x] Trigger path identified (who calls this, and from where)
- [x] Returns / state updates land in expected destination
- [x] End-to-end smoke check documented (one command that proves it works)
- [x] Observability hook in place (log/metric/trace)
- [x] Rollback signal defined

## Built (yes/no)

yes — the decision and its specifications are complete through ADR 0016
rev 5 (`docs/adr/0016-scapy-mcp-integration.md`), and Flowscape `main`
ships the registry, the provider ABC, the batch interface, the no-op
default, the `ScapyMcpEnrichmentProvider` (`dissect_bytes` over FastMCP),
the enrichment feed signals and `flowscape doctor --enrichment`, the
runtime `wire_format_violation` guard, and the `GraphEdge` /
`GraphEdgeEnrichment` / `HeuristicEvent` proto contracts (`fe3c655`).

## Wired (yes/no)

yes — the shipped CLI snapshot path reaches enrichment. `flowscape/cli.py`
resolves the settings-selected provider (`_cli_provider_name()` →
`EnrichmentSettings.selected_provider` → `resolve_provider()`), derives
the snapshot through `derive_snapshot_with_enrichment()`, and emits the
enrichment metadata in the CLI JSON envelope and maps it onto the wire
`FlowEdge.enrichment` field. With the shipped default (`scapy_mcp_enabled
= false`) the selected provider is the no-op; flipping
`enrichment.scapy_mcp_enabled = true` selects the registered `scapy-mcp`
provider, which calls scapy-mcp's `dissect_bytes`. The strict audit exits
0 (`state: wired`, 17 present / 0 missing).

## Trigger path

`flowscape/cli.py` is the shipped entry point: `replay` and `live` resolve
`_cli_provider_name()` from settings (`EnrichmentSettings.selected_provider`,
name-driven via `resolve_provider()`, with no `EnrichmentRegistry.default()`
fallback) and pass the provider name to `_emit_snapshot()` /
`_publish_tick()`. Those helpers call
`flowscape/graph.py:derive_snapshot_with_enrichment(aggregator,
EnrichmentRegistry, provider_name=...)`, which invokes
`provider.enrich_batch_observed(snapshot.edges)` **once per publish tick**
over the whole edge batch, not once per edge. `live` derives once per tick
and shares that snapshot between emit and publish. The 100 ms budget is
the per-tick batch budget; a provider failure (timeout, unreachable
backend, schema error) returns `None` and drops the whole snapshot/tick
after `enrich_batch_observed` records the failure on the feed.

The shipped default settings remain `scapy_mcp_enabled = false` and
`default_provider = "noop"`. `NoOpEnrichmentProvider` is registered under
`"noop"` at module import and `ScapyMcpEnrichmentProvider` under
`"scapy-mcp"`; leaving `default_provider` at `"noop"` while setting
`scapy_mcp_enabled = true` selects `"scapy-mcp"`, and an explicit
non-`noop` `default_provider` choice is respected.

## Integration point

Enrichment metadata rides on the Python-side edge model
(`GraphEdgeData.enrichment`) and reaches:

- the CLI JSON envelope (`flowscape/cli.py:_emit_snapshot`, explicit
  `enrichment` object on each edge);
- the protobuf wire (`flowscape/to_proto.py` maps it field-for-field onto
  `FlowEdge.enrichment`, whose new optional `GraphEdgeEnrichment` message
  is defined in `proto/flowscape.proto` alongside `GraphEdge` and
  `HeuristicEvent`, per ADR 0016 §"Proto contracts").

The no-payload guarantee is unchanged: the provider synthesizes
header-only frames from edge metadata (addresses, protocol, port, TCP
flags) and never packet bytes; `payload_sha256_prefix` remains the only
payload-derived field and stays 32 bytes. The runtime
`wire_format_violation_total` guard scans hook return values for
payload-shaped field names and logs/counts any hit.

## End-to-end check

```bash
python scripts/audit_scapy_enrichment.py --strict
```

One command, three repositories. It checks every surface the wiring
depends on against the repository that owns it, and exits 0 only when
all are present. As of 2026-12-26 it exits 0 (`state: wired`, 17 present
/ 0 missing) against Flowscape `main` at `fe3c655`.

The behavioural half lives in Flowscape's integration suite
(`tests/python/integration/test_enrichment.py`, wiring-discipline §7.5):
it spins up an in-memory FastMCP mock scapy-mcp server, drives the
provider and the shipped CLI `_emit_snapshot` / `_publish_tick` helpers,
and asserts non-empty enrichment (JSON and proto) with the feed-state
signals incrementing. Unit coverage lives in
`tests/python/unit/test_enrichment_scapy.py`,
`tests/python/unit/test_enrichment_feed.py` and
`tests/python/unit/test_to_proto.py`.

## Blocker

**Adoption blocker:** no user, workflow or agent has yet opted in and run
with `enrichment.scapy_mcp_enabled = true` against a running scapy-mcp
server; the shipped default remains disabled as the ADR 0016 consent
gate, so the feed only advances on an opted-in host. All previously absent
audit surfaces are now implemented (client provider, feed signals and
doctor envelope, runtime wire-format guard, and `GraphEdge` /
`HeuristicEvent` proto contracts). The v1.x-public-release prerequisites
(Article 35 DPIA and consent-gate extension in
`docs/legal/GDPR_POSTURE.md`) remain deferred and do not block pre-1.0
internal adoption.

## Next action

**Owner: operator** — land this record update (branch
`exec-index/p1-record-wired`) and push when desired; no execution/plan
index regeneration is needed for this record-only edit. Flowscape `main`
already contains the wiring commit `fe3c655` locally; push it when
desired. To move from `wired` to `adopted`, enable
`enrichment.scapy_mcp_enabled = true` on a host with scapy-mcp running,
confirm the enrichment feed increments via `flowscape doctor --enrichment`
and `python scripts/audit_scapy_enrichment.py --strict` still exits 0,
then record the first live opt-in.

## Related

- ADR: `docs/adr/0016-scapy-mcp-integration.md` (rev 5 — the decision)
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
  (the pre-wiring gaps)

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
        "Feature scapy-mcp-enrichment: state=wired, "
        "built=yes, wired=yes, "
        "blocker=adoption awaits first opt-in with scapy_mcp_enabled=true against live scapy-mcp; "
        "next=land/push record branch and record first live opt-in for adopted"
    ),
    tags=[
        "feature-tracking",
        "scapy-mcp-enrichment",
        "wire-up-state",
        "wired",
    ],
)
```

That call returns a reflection ID; paste that ID into the section below
so the long-form record and the searchable reflection stay linked.

## Session-Buddy

- Reflection ID: \<returned by store_reflection, e.g. "r_abc123…"\>
- Saved at: \<ISO timestamp from the call's response>
