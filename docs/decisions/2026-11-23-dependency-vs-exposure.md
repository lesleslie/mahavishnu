---
status: active
role: canonical
kind: decision
date: 2026-11-23
last_reviewed: 2026-12-26
superseded_by:
topic: mcp-dependency-vs-exposure
title: "A consumer-side MCP dependency is not an MCP exposure"
---

# A Consumer-Side MCP Dependency Is Not an MCP Exposure

## Context

A component that *calls* an MCP server and a component that *serves* an MCP
surface look like the same integration from the outside, and they are not:
only the second changes the trust boundary. The distinction was worked out for
a private product repository's client-mode enrichment provider and is reusable
across the fleet.

## Decision rule

**1. Calling is a dependency; serving is an exposure.**

- A component that *serves* an MCP surface is an **exposure**: anyone holding
  MCP credentials can drive it, which widens the trust boundary. It takes the
  server-mode gate — an approved ADR, a DPIA (Article 35), and a
  contributing-guide update — before the surface is enabled.
- A component that *calls* an external MCP server as an enrichment provider,
  plugin, or external dependency is a **dependency**: it exposes no tools to
  other clients, and the call sits on a local socket or loopback connection
  under the same user. It is no wider an exposure than `pip install`ing a
  library, and takes no server-mode gate.

**2. A dependency is a first-class component, not a bypass.**

Every consumer-side integration is covered by the §7 consumer-side aggregation
rule in `mcp-backend-wiring-discipline.md`: it is registered in
`settings/ecosystem.yaml` with a `path` and `mcp:` field, exposes the same four
feed observability signals, surfaces the same health envelope, and carries the
same end-to-end smoke test as a server-side tool.

**3. The trust-boundary answer does not replace the regulatory analysis.**

The dependency/exposure distinction is a *security* argument, and it is
orthogonal to the GDPR axis: controller vs processor (Articles 4(7) and
4(8)), which follows who determines the purposes and means of processing, not
where the call runs. "Same machine" is not a "same controller" answer, and the
metadata a consumer passes upstream can itself be personal data (Recital 30;
CJEU *Breyer*, C-582/14). A consumer-side dependency still needs its own
controller/processor framing, a lawful basis, and a consent gate when the
capability is switched on.

## Worked instance

The worked instance is the private product repository's client-mode MCP
enrichment integration; its design record, multi-agent review and privacy
posture now live with that repository. See
`docs/plans/2026-11-23-private-product-doc-relocation.md` for why the name is
not recorded in this public repository.

## Cross-references

- `docs/decisions/mcp-backend-wiring-discipline.md` §7 — the consumer-side
  aggregation rule that follows from this distinction.
- `docs/plans/2026-11-23-private-product-doc-relocation.md` — the relocation
  this record is the public replacement for.

## Status

Active — decided 2026-11-23; written 2026-12-26 as Phase C of the relocation
plan.
