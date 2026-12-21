---
status: active
role: canonical
kind: decision
date: 2026-12-04
last_reviewed: 2026-12-05
superseded_by:
topic: mcp-auth-identity
title: "The MCP identity channel must be verified, not claimed"
---

# The MCP Identity Channel Must Be Verified, Not Claimed

## Context

Mahavishnu's MCP server resolves the caller's identity from the
**tool-call arguments**. `AuthContextMiddleware` reads `user_id` out of
the arguments the caller sent, and `require_mcp_auth` reads it from the
same place, falling back to the arguments when the middleware recorded
nothing. The middleware's own docstring says it plainly: this is *"a
claim, not a proof."*

The RBAC check that follows is a **lookup, not an authentication**: it
answers "may this user id exercise this permission", and a caller that
names an existing user id passes it. `require_mcp_auth`'s docstring says
the same thing from the other side.

Three consequences followed, and the third is the one that bites:

1. **A principal is not durable.** `RBACManager` keeps its users in
   memory — `self.users` is a plain dict with no store behind it — so a
   principal created at runtime is gone when the process ends.
2. **`mahavishnu_create_user` was a privilege-escalation path.** The
   tool carried no auth gate at all, and its only check sat inside
   `if user_id_caller:` — a parameter that defaulted to `None`. A
   caller that omitted it reached `rbac_manager.create_user` with any
   role it named. Any client that could reach the server could mint
   itself an `admin` principal and hold every permission in the system.
3. **Any authorization rule built on a name is theatre.** A gate that
   asks "does this *named* principal hold this permission?" is answered
   by the caller. So a gate added to `create_user` — even a correct
   one, checking `MANAGE_WORKFLOWS` — would have been satisfiable by
   claiming the name of any existing admin.

The plan-index surfaces already carry the right shape: `READ_PLAN_INDEX`
is satisfied only when the request *also* presents a credential
(`MAHAVISHNU_FLEET_CREDENTIAL`), so a self-minted `admin` cannot read
the ranking without the secret. That is a capability check layered on
top of the role check, and it is the model the rest of the surface
should move to.

## Decision rule

**An MCP tool that changes state, or reads a capability worth
protecting, must require a credential — not a name.**

Concretely:

- A permission check answers *authorization*. It is only a boundary
  when something upstream answers *authentication*. Where no verified
  identity exists, the honest response is to **remove the capability
  from the network surface**, not to gate it on a name.
- A capability that must survive a restart is **declared**, not
  created at runtime: the declared-principals store holds the
  declarations, the server registers them at boot, and
  `mahavishnu user create` writes the file.
- The store is **machine-local and owner-only**:
  `~/.mahavishnu/principals.yaml`, written at 0600 inside a directory
  created at 0700, written atomically. It is deliberately *not* in the
  repository. The repository is public, and this file holds the list
  of names the forgeable identity channel accepts — a tracked copy
  would publish that list on the next push, and `git checkout` would
  reset its permissions and discard the operator's declarations.
- A credential is a *capability*, not an identity. It authorises what
  the bearer may do; the name says which principal is speaking. The two
  are independent factors and a permission worth guarding needs both.

## What changed, and what did not

**Changed (2026-12-04).** `mahavishnu_create_user` is no longer an MCP
tool. User provisioning is `mahavishnu user create|list|delete`, which
runs in the operator's shell, where the caller already holds full
trust. The principal is declared in `~/.mahavishnu/principals.yaml` and
registered by the server on its next start.

**Changed (2026-12-05).** The identity channel itself. The gate now has
two modes, and which one is live is a setting rather than a property of
the code:

- `identity.mode: claimed` (the default, and the behaviour that
  existed before) — the gate authorises the `user_id` the caller sent.
  This is what this document used to describe as "a claim".
- `identity.mode: verified` — the gate authorises only the principal a
  **bound credential** names. The caller's `user_id` argument is not
  consulted, and a request that presents no recognised credential is
  denied with `AUTH_IDENTITY_UNVERIFIED`.

The binding lives server-side, in the registry built by
`mahavishnu/mcp/identity.py`: the per-process self-call token names the
internal principal, the fleet credential names the plan reader, and a
declared principal may name the environment variable that holds its
own credential. The gate reads the principal the server verified, so
the RBAC check became a real boundary rather than a lookup of a name
the caller chose.

**The mode is resolved once, at startup, and uncertainty never
downgrades it.** `claimed` is the *more permissive* channel, so a
gate that answered "I do not know which channel is live" with
`claimed` would quietly turn a verified channel back into a forgeable
one. Three rules follow:

- an unusable mode — one this build does not know — is **refused**,
  not rounded down to a default;
- the server **refuses to start** in verified mode when no credential
  is bound to a principal an external caller could present, because
  that deployment would answer `AUTH_IDENTITY_UNVERIFIED` to
  everything while reporting itself healthy;
- the gate **denies** when it cannot determine the mode, rather than
  guessing.

The middleware records the mode it resolved in Context state, so the
gate reads the same answer the middleware acted on rather than
re-deriving it per request. The two cannot drift apart.

**Two deviations from what this document first proposed**, both forced
by facts that were checked rather than assumed:

1. **Not `JWTIdentityProvider`.** The fleet presents *static* secrets
   today, and Claude Code's HTTP MCP client can only send a static
   header — it cannot mint a per-request token. A JWT is the right
   answer for service-to-service auth across the fleet, but adopting it
   is a fleet-wide project with its own publish cycle, not a change to
   one server. The `IdentityProvider` protocol is the seam, and the
   provider that implements it here binds secrets rather than verifying
   JWTs. The seam is left in place for the swap.
2. **Not mcp-common's `BearerTokenMiddleware`.** It fails closed at the
   *transport*, so an unregistered credential kills the request with a
   JSON-RPC error rather than the house's denial envelope; it would
   reject the per-process self-call token, which is not a JWT; and it
   is all-or-nothing, so the first client that presents an unregistered
   credential breaks every gated tool at once. The verification lives in
   mahavishnu's own `AuthContextMiddleware` instead, which already reads
   the `Authorization` header and already writes Context state.

**Not changed.** The RBAC model, the role set and the permission set are
untouched — this changes *who the gate believes is speaking*, not what
the gate allows. A credential proves who is speaking; the role still
decides what the speaker may do.

## Status

Active. The mechanism ships with the mode defaulting to `claimed`, so
the code lands without changing any tool's behaviour; the flip to
`verified` is one setting, and the rollout is recorded in
`docs/plans/.archive/2026-12-05-verified-identity-channel.md`.

Related:

- `docs/plans/.archive/2026-11-30-execution-index-consumable-surface.md` —
  REQ-EXECIDX-014, the credential-verified plan-index gate.
- `docs/plans/.archive/2026-12-05-verified-identity-channel.md` — the bearer-auth
  wiring: REQ-IDENT-001 … REQ-IDENT-005.
- `mahavishnu/mcp/identity.py` — the credential registry.
- `mahavishnu/mcp/fleet_auth.py` — the fleet credential.
- `mahavishnu/mcp/auth.py` — `require_mcp_auth`.
- `mahavishnu/core/principals.py` — the declared-principals store.
