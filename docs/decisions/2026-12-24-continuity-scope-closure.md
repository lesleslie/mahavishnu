---
status: active
role: canonical
kind: decision
date: 2026-12-24
last_reviewed: 2026-12-24
topic: continuity-contract
title: "Continuity remaining scope: sync closure, read-only models, recall-all, and independent policy layers"
related:
  - docs/decisions/2026-12-23-continuity-ownership-map.md
  - docs/decisions/2026-12-24-continuity-action-bridges.md
  - docs/decisions/2026-12-24-continuity-policy-guard.md
  - docs/specs/2026-12-23-penny-sb-kit-continuity-contract-design.md
  - docs/plans/2026-12-24-continuity-recall-all.md
  - docs/plans/2026-12-24-continuity-model-list.md
---

# Continuity remaining scope: sync closure, read-only models, recall-all, and independent policy layers

## Context

The ownership map left four item-5 areas open after the explicit action bridges
and narrow policy guard: bidirectional sync, Kit as model/credential broker, a
unified recall service, and a composite policy gate. This decision records the
selected scope for each.

## Decision

1. **Bidirectional sync is closed.** It is removed from further implementation
   rather than left deferred: Kit and Session-Buddy remain single writers of
   their own records, with explicit action bridges and typed links only.
2. **Kit model integration is read-only display only.** `/models` reads Kit's
   accessible `GET /models` registry and displays owner-labelled names,
   surface, family, and availability without credentials; `/model-matrix/*`
   remains 403 with the current key. Kit as Pax model/credential broker and any
   credential bridge remain deferred pending a separate security decision.
3. **Unified recall is a read-only command, not a new service.** `/recall-all
   <query>` in Penny federates work-scope Kit memory results with
   Session-Buddy conversation evidence, labels every section by owner, carries
   existing source links, scopes Session-Buddy by project, filters personal Kit
   memories, and performs no writes.
4. **Composite policy gate remains not authorized.** The policy layers stay
   independently owned; the narrow explicit reflection-aware `lint_memory`
   preflights for `/candidate` and `/loop add` remain single-owner checks and
   do not become cross-layer enforcement.

## Consequences

- The deferred list is closed or explicitly bounded for item 5; no
  bidirectional sync or new recall service is planned.
- `/recall-all` gives the operator one read-only federated view while keeping
  provenance and ownership visible.
- Model credential brokerage stays out of scope unless a future security
  decision changes it.
