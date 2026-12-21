---
status: complete
role: canonical
kind: decision
date: 2026-07-16
last_reviewed: 2026-11-28
superseded_by:
blocks_on: []
decision_date: 2026-06-08
topic: honcho-routing
---

# ADR 014: Honcho Peer-Model Routing Precedence

## Status

<!-- legacy status: **Accepted** — see YAML frontmatter -->

**Accepted**

**Date:** 2026-06-08

## Context

Session-Buddy Phase 1.5 introduced `user_models` (the Honcho peer model): an LLM-derived summary of a user's preferences, working style, and past routing outcomes. Phase 1.5 publishes per-user `peer_model_suggested_pool` as a routing *hint* — not an authority.

Mahavishnu's pool router currently uses `POOL_ROUTING_STRATEGY` (`round_robin`, `least_loaded`, `random`, `affinity`) to choose a pool when a task is dispatched. Phase 1.6 wants the router to additionally consult the user's peer model when a `user_id` is present in the request envelope.

Two authority surfaces now overlap:

1. **ACL** — the existing `pool_access_control` table / settings (who is allowed to run on which pool, repo-scoped or user-scoped). ACL is the security boundary: it answers "is this user permitted to dispatch to this pool at all?"
2. **Peer model** — the LLM-derived preference hint. Peer model is the optimization signal: it answers "given what we know about this user, which pool is *likely* best for them?"

The risk is precedence confusion. If the two surfaces disagree, a single dispatcher that consults both must have a deterministic answer for which wins, and the answer must be auditable from the trace log. Today there is no documented rule; the dispatcher would either silently drop the hint (no improvement) or silently override the ACL (security regression).

This ADR pins the rule so the dispatcher, the pool tools (`pool_route_execute`, `pool_execute`), and the WebSocket trace stream can all rely on a single contract.

## Decision

**The ACL is authoritative. The peer model is a hint that is honoured only inside the pin gate — and the operator's policy is a pin gate, not a dispatch restriction.**

Concretely, when a `pool_route_execute` (or equivalent) call carries a `peer_id` / `project_id` and selects the `PEER_AFFINITY` selector:

1. **ACL gate.** Before the peer model is read at all, the resolver checks the caller's ACL for the `peer_models:read` scope (`mahavishnu/pools/peer_routing.py` — `has_pool_acl_grant`). The default provider denies every peer, so a deployment that wants peer-aware routing must pass an explicit `acl_provider` to `PeerRouteResolver`. Without the grant the resolver returns `None` **without** consulting Session-Buddy.
2. **Peer hint.** The resolver reads the peer model and resolves the suggested pool.
3. **Pin gate.** The suggested pool is honoured only if it is in the *pin allowlist* — the pools a caller is allowed to choose. A suggested pool outside the pin allowlist means the hint is discarded and the router falls back to `LEAST_LOADED`.
4. **Server-side routing is not gated by the operator's policy.** The pin allowlist governs the single-candidate selectors (`AFFINITY`, `PEER_AFFINITY`) — the choices a *caller* makes. It does not restrict which pools the *server* may route to when it chooses on its own.
5. **A caller-supplied allowlist binds everywhere.** When a caller supplies its own `caller_pool_allowlist`, it is bound by it everywhere, because it said where its tasks may go. Only the operator's policy is pin-only.
6. Emit a trace event (`task.pool_routing.hint_discarded` or `task.pool_routing.hint_applied`) so an operator can see which path was taken.

**The operator's policy is a pin gate** (2026-11-16). It names the pools a caller may *choose*. It does not restrict where the server routes, because a pool the server chose is not the caller's choice. This correction unblocked the policy: the earlier reading turned it into a de-facto whitelist of every pool the deployment may use, and an ordinary dispatch failed with an authorization error about a pool the caller never asked for.

**Both sides of the comparison resolve to a pool's id.** The operator policy's values are names (a config file cannot hold a per-spawn id), so they resolve to ids; the caller's `pool_affinity` resolves too. A name-based request is never compared verbatim against a resolved id.

**Superseded (2026-11-16) — the shortcut form is no longer the canonical contract.** The earlier rule, `acl_wins := (acl_permits and not peer_suggests_within_acl) -> apply routing_strategy(acl_pools)`, treated the ACL as a pool allowlist that also bounded the router's own choices. The implementation does not do that: `PoolManager.route_task` splits the declared allowlist into a *pin* allowlist (the single-candidate selectors) and a *dispatch* allowlist (`None` for the operator's policy), and the server's own routing is not filtered by the operator's policy. The ACL gate is a read-scope grant, not a pool allowlist. Superseded by the addendum at the end of this document, which this section now folds in.

**Why ACL wins by construction, not by tiebreak:** A tiebreak rule ("if both say something, ACL wins") still requires the dispatcher to read the peer model in cases where it would have been ignored anyway, and it leaves room for a future bug that consults the peer model before the ACL is loaded. The "ACL first, then peer-within-the-pin-gate" composition is impossible to misorder: there is no code path where the peer model can cause a denied pool to be selected.

## How it composes with the rest of the system

| Surface | Role | Authority level |
|---------|------|-----------------|
| ACL `peer_models:read` grant | Security boundary | **Authoritative** |
| `user_models.peer_model_suggested_pool` (Honcho) | Optimization hint | Advisory, pin-gate-scoped |
| `POOL_ROUTING_STRATEGY` | Tiebreak between equally-allowed pools | Default when no peer hint |
| `pool_health` (crashed/overloaded) | Eligibility filter | Hard filter, applied after the ACL gate |

Health filtering happens *after* the ACL gate: a pool the user is allowed to use but that is currently unhealthy is dropped, regardless of whether the peer model picked it. The peer model never overrides health either — a `peer_suggested` pool that just crashed is rerouted via the routing strategy, with the trace event `task.pool_routing.hint_discarded(reason=unhealthy)`.

## Consequences

### Positive

- **Smarter routing for known users.** Users with rich peer models get their preferred pool when it is also ACL-allowed, which empirically reduces p99 latency and tool-failure rate for repeat operators.
- **Auditable.** Every routing decision is a trace event. Operators can replay decisions, measure how often the peer-model hint changed the outcome, and tune the LLM that produces the hint without touching the router.
- **ACL is unchanged.** The security boundary does not move. A user with peer-model access to a pool they are not allowed to use still cannot get there. This is a contract decision, not a relaxation.
- **Phase 1.6 ships without a new ACL surface.** The peer model is a *consumer* of the existing ACL, not a peer authority that requires reconciliation code.

### Negative

- **LLM-derived hints can be wrong.** Honcho's peer model is an inference, not a fact. The "ACL is the safety net" framing means a stale or wrong hint is a UX regression (slower routing, more failed dispatches) but never a security one. We accept that trade.
- **Two reads per dispatch.** The router now does an ACL lookup and (optionally) a peer-model lookup. Both are O(1) for the in-memory ACL and a single Postgres point read for the peer model, so the latency cost is negligible — but it is real, and it shows up in the trace.
- **Operator confusion risk.** "Why didn't the peer model pick pool X for user Y?" will be a common question. The trace event vocabulary (`hint_applied`, `hint_discarded`, `hint_missing`) is the answer. Documentation in the routing guide and in the `pool_route_execute` tool docstring must spell this out.
- **No cross-user peer model.** The hint is per-user. A shared service account or a CI bot has no peer model, and gets the routing strategy with no hint — same as today. That is correct, but worth flagging.

## Implementation evidence

This decision is not speculative; the supporting pieces are landing in Items 1 and 2 of the same Session-Buddy Phase 1.6 batch:

- **Item 1 — Akosha `source_type` discriminator:** Akosha's reflection ingest now tags memory rows with `source_type ∈ {reflection, user_model, peer_signal}`. This is the storage layer that lets the dispatcher fetch the right row type without scanning. The trace event `task.pool_routing.hint_applied` carries the same `source_type` for cross-system correlation.
- **Item 2 — `PEER_AFFINITY` selector:** Mahavishnu's `PoolSelector` enum gains `PEER_AFFINITY` as a first-class selector. When the dispatcher sees `user_id` and the ACL is non-empty, it uses `PEER_AFFINITY`; when `user_id` is absent, it falls back to the configured `POOL_ROUTING_STRATEGY`. `PEER_AFFINITY` *is* the "honor the peer model within the ACL" branch. The selector is registered in `mahavishnu/pools/manager.py` and exposed via the `pool_route_execute` MCP tool.

Together, Items 1 and 2 are the implementation; this ADR is the contract they implement.

## Rejected alternatives

- **Peer model is authoritative, ACL is advisory.** Rejected. ACL exists to prevent a misclassified or compromised user from dispatching to a pool that holds production credentials. The peer model is an LLM output and cannot be trusted to be a security boundary.
- **Both vote, highest weight wins.** Rejected. Voting implies a shared metric space ("which is the *right* pool?"), and the two surfaces are answering different questions (security vs. preference). Composing them numerically is unprincipled and hard to audit.
- **Run them sequentially, last write wins.** Rejected. The natural last-write ordering depends on which lookup returns first, which is non-deterministic. The "ACL first, peer within ACL" composition is order-independent by construction.

## References

- `mahavishnu/pools/manager.py` — `PoolManager.route_task` and `PoolSelector.PEER_AFFINITY`
- `mahavishnu/mcp/tools/pool_tools.py` — `pool_route_execute` and `pool_execute` MCP tools
- `mahavishnu/pools/peer_routing.py` — ACL resolution (`has_pool_acl_grant`, `PeerRouteResolver`, `DEFAULT_ACL_PROVIDER`)
- `mahavishnu/docs/ROUTING_GUIDE.md` — operator-facing routing strategy + selector reference
- Session-Buddy `user_models` table (Phase 1.5) — peer model storage
- Akosha `source_type` discriminator (Item 1) — `reflection` vs. `user_model` vs. `peer_signal`
- `PoolSelector.PEER_AFFINITY` (Item 2) — first-class selector for peer-scoped routing

## Implementation status — Item D (caller-side authorization)

**Date:** 2026-06-12

The "until then" condition flagged in the original Item 2
commit is satisfied. `PoolManager.route_task` now takes a
`caller_pool_allowlist: set[str] | None = None` parameter
that is the gate for any selector that resolves to a specific
pool (AFFINITY and PEER_AFFINITY). The contract:

- **Allowlist set, pool in the set** → the specific pool
  path is honored. For PEER_AFFINITY, the peer-suggested pool
  is used (when it is also registered).
- **Allowlist set, pool not in the set** → the hint is
  discarded. The route falls back to LEAST_LOADED within the
  allowlist (`reason = "peer_affinity_allowlist_filtered_fallback"`
  or `"affinity_allowlist_filtered_fallback"`).
- **Allowlist is `None`** → the caller has not declared which
  pools it is authorized to dispatch into. The router refuses
  to honor the specific-pool path and falls back to
  LEAST_LOADED (`reason = "peer_affinity_no_caller_allowlist_fallback"`
  or `"affinity_no_caller_allowlist_fallback"`).

The `*` wildcard in the allowlist means "every
currently-registered pool" — the intersection is computed
against the live pool set at call time, so the allowlist
stays accurate across pool respawns.

The MCP-level refusal in `pool_route_execute` has been
removed. The tool now forwards the call to
`PoolManager.route_task` with the caller's allowlist (from
the explicit `caller_pool_allowlist` argument, or from the
`MAHAVISHNU_PEER_AFFINITY_ALLOWLIST` environment variable as
a comma-separated list, or `*` for all registered pools).
Authorization is enforced inside the manager.

## Addendum — the gate is a pin gate (2026-11-16)

*This addendum is folded into the Decision section above; it is retained here as the dated record of the change.*

The first line of the section above says the parameter "is the gate"
for any selector that resolves to a specific pool (AFFINITY and
PEER_AFFINITY)". The implementation had drifted from that: the
queueing re-rank (S-4) and the GPU override also filtered their
candidates by the same set, so the policy became a de-facto
whitelist of every pool the deployment may use. Because no
production caller ever supplies the parameter, the operator's policy
always landed in that slot.

The drift made the policy unusable as written. Pools here are spawned
on demand by name, so a policy that also restricted server-chosen
pools would have to name every pool the deployment would ever use,
and an ordinary dispatch failed with an authorization error about a
pool the caller never asked for:

```
RuntimeError: Queueing fallback would route to pool 'mahavishnu_9999'
which is not in caller_pool_allowlist ['merge-review']
```

Two rules now hold:

- **The operator's policy is a pin gate.** It names the pools a caller
  may *choose*. It does not restrict where the server routes, because
  a pool the server chose is not the caller's choice. A caller that
  supplies its own `caller_pool_allowlist` is bound by it everywhere —
  it said where its tasks may go.
- **Both sides of the comparison are resolved to a pool's id.** The
  policy's values are names (a config file cannot hold a per-spawn
  id), so they resolve to ids; the caller's `pool_affinity` resolves
  too. Before this, a name-based request was compared verbatim
  against a resolved id, so a name-based policy was satisfiable only
  by an id no config file can contain.

The shipped policy is now the two pools this deployment names in its
own code and agent documentation: `merge-review` (the merge reviewer
provisions it) and `claude-pool` (the pool the specialist agent
documents for an affinity dispatch).

Plan: `docs/plans/.archive/2026-11-16-narrow-the-affinity-policy.md`.
