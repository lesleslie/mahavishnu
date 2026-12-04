---
status: active
role: canonical
kind: decision
date: 2026-12-04
last_reviewed: 2026-12-04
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

**Not changed — and deliberately so.** The identity channel itself is
still a claim. Wiring mcp-common's `BearerTokenMiddleware` and
`JWTIdentityProvider` into the server, so `require_mcp_auth` reads a
*verified* principal instead of a caller-supplied name, is the real
fix — but it changes the behaviour of every gated tool on the server
and needs its own plan, review and rollout.

Until that lands, the rules above are the mitigation: capabilities that
matter are either credential-gated (`READ_PLAN_INDEX`), moved off the
network surface (user provisioning), or explicitly accepted as
unprotected with the reasoning recorded here.

## Status

Active. The next piece of work is the bearer-auth wiring named above.

Related:

- `docs/plans/2026-11-30-execution-index-consumable-surface.md` —
  REQ-EXECIDX-014, the credential-verified plan-index gate.
- `mahavishnu/mcp/fleet_auth.py` — the fleet credential.
- `mahavishnu/mcp/auth.py` — `require_mcp_auth`.
- `mahavishnu/core/principals.py` — the declared-principals store.
