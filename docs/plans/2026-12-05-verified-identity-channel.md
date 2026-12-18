---
status: complete
role: implementation
kind: plan
date: 2026-12-05
last_reviewed: 2026-12-18
superseded_by:
topic: mcp-auth-identity
title: "The MCP identity channel reads a verified principal, not a claimed name"
requirements:
  - id: REQ-IDENT-001
    title: "A credential is bound to a principal in a server-held registry"
  - id: REQ-IDENT-002
    title: "The auth middleware verifies the presented bearer credential"
  - id: REQ-IDENT-003
    title: "The gate reads the verified principal and ignores the claimed name"
  - id: REQ-IDENT-004
    title: "The identity mode is a setting, and claimed mode is the default"
  - id: REQ-IDENT-005
    title: "An operator can see the live identity mode and the bound credentials"
---

# The MCP identity channel reads a verified principal, not a claimed name

**Date**: 2026-12-05
**Status**: complete
**Owner**: Les
**Scope**: `mahavishnu` — the MCP identity channel, the auth gate, the
operator surface.
**Purpose**: close the hole named in
`docs/decisions/2026-12-04-verified-identity-channel.md` — the gate
authorises a *name the caller chose*, so a caller that names an existing
privileged principal passes every permission check in the system.

## 1. Outcome

`mahavishnu`'s auth gate answers "may this principal exercise this
permission" about a principal the **server** chose, not one the caller
wrote into the tool's arguments.

Concretely, when the identity mode is `verified`:

- A request that presents a registered bearer credential is authorised
  as the principal that credential is bound to. The `user_id` argument
  the caller sent is **ignored**.
- A request that presents no credential is **denied**. It cannot reach a
  gated tool by naming a user id.
- A request that presents an *unregistered* credential is **denied**. It
  cannot fall back to the claim by presenting a bad credential.

The proof is a single HTTP call: the same tool, the same `user_id`
argument, once with the credential and once without, answering
differently — `status: ok` with the credential, `AUTH_IDENTITY_UNVERIFIED`
without.

## 2. Goals

1. A credential→principal binding lives in the **server**, in a registry
   the server reads at boot. The binding is not in the caller's hands.
2. The `Authorization` header is verified **at the transport boundary**,
   before the gate runs, so the gate never has to guess who is speaking.
3. The gate (`@require_mcp_auth`) reads the verified principal, and the
   tools that authorise in their own bodies (`kv_tools`,
   `capability_tools`) read the same value.
4. The switch is a **setting**, not a code change, and the default is the
   current behaviour so the change is safe to land before the rollout.
5. An operator can see, from the CLI, which mode is live and which
   credentials are bound — without the values ever being printed.

## 3. Non-Goals

1. **JWT inter-service auth.** mcp-common's `JWTIdentityProvider` is the
   fleet's standard for *service-to-service* tokens, but no fleet service
   mints one today: the fleet presents static secrets, and Claude Code's
   MCP client can only send a static header. Adopting JWTs is a
   fleet-wide project with its own publish cycle (mcp-common is
   versioned, and the version bump is the operator's).
2. **mcp-common's `BearerTokenMiddleware` installation.** See §4.3 — it
   is the wrong shape for this server today. The verification is behind
   the same `IdentityProvider` seam mcp-common defines, so it can be
   swapped in later without the gate changing.
3. **Changing the RBAC model.** Roles, permissions and the in-memory user
   store are untouched. This plan changes *who the gate believes is
   speaking*, not what the gate allows.
4. **Removing the `user_id` tool parameter.** 52 tools declare it. It
   stays; in `verified` mode it is simply not what the gate trusts.
5. **The `~/.claude.json` client edit and the Claude Code restart.** Those
   are operator actions (§5, Phase 4).

## 4. Current Findings

### 4.1 The gate trusts the caller

`mahavishnu/mcp/auth.py:211` reads the identity from the tool-call
arguments:

```python
user_id = kwargs.get("user_id")
```

and `mahavishnu/mcp/middleware/auth_context.py:135` fills that same
Context state from `extract_auth_from_request(request_dict)` — the
caller's arguments. The middleware's own docstring calls it "a claim,
not a proof".

Two principals are exempt from the claim, and both are exempt by
*credential* rather than by name:

- `mahavishnu-internal` — requires the per-process token
  (`mahavishnu/mcp/internal_auth.py`).
- `READ_PLAN_INDEX` — requires the fleet credential
  (`mahavishnu/mcp/fleet_auth.py`).

Every other permission — including `EXECUTE_MERGE_PIPELINE` — is
satisfied by a name the caller wrote.

### 4.2 The fleet credential already binds a principal — but only for one permission

`mahavishnu/mcp/fleet_auth.py:56` defines `PLAN_READER_USER_ID`, and
`mahavishnu/core/bootstrap.py:979` registers it with the `plan_reader`
role. The credential and the principal are already a pair; the credential
is simply never used to *name* the caller. The gate only consults it for
`READ_PLAN_INDEX`.

**This is the shape to generalise**: a credential that resolves to a
principal, checked once, at the boundary.

### 4.3 Why mcp-common's `BearerTokenMiddleware` is not installed here

`mcp_common/auth/middleware.py` is the house transport-boundary
verifier, and mcp-common's `IdentityProvider` protocol is the seam this
plan uses. The middleware itself is the wrong shape for mahavishnu today,
for three reasons that were checked against the code rather than assumed:

1. **It fails closed at the transport, not at the gate.** `on_request`
   re-raises `AuthError`, so an unregistered credential kills the request
   with a JSON-RPC error instead of the house's denial envelope
   (`feedback-mcp-output-schema-must-admit-denial-envelope`). A tool that
   never runs cannot return the envelope its output schema promises.
2. **It would reject the internal self-call token.** The substrate
   client presents a per-process random secret, not a JWT. A JWT-only
   provider set makes the KV substrate — the tools mahavishnu uses on
   itself — unauthenticatable.
3. **It changes every gated tool at once, with no way to test the change
   in isolation.** The middleware is all-or-nothing: the first client
   that presents an unregistered credential breaks every tool.

So the verification lives in mahavishnu's own `AuthContextMiddleware`,
which already reads the `Authorization` header and already writes
Context state, and it produces an mcp-common `Principal`. The provider
implements mcp-common's `IdentityProvider` protocol, so the middleware
remains a drop-in replacement later.

### 4.4 The operator's MCP client cannot mint a credential

Claude Code's HTTP MCP client sends a static `headers` map. It cannot
mint a per-request token, so the operator's client must present a
**static secret** — which is why this plan binds secrets, not JWTs.

`~/.claude.json` (local scope, untracked) already carries
`Authorization: Bearer ${MAHAVISHNU_FLEET_CREDENTIAL}` for the
mahavishnu server. That credential is bound to `plan_reader`, which
carries exactly one permission — so the operator's client needs its own
credential, bound to a broader principal. That is Phase 4.

### 4.5 The blast radius is 174 call sites

`@require_mcp_auth` appears 174 times outside the tests, across the
tool modules. Every one of them changes behaviour when the mode flips.
This is why the mode is a setting with a safe default: the code lands
dark, and the flip is one environment variable.

## 5. Implementation Phases

### Phase 1: The credential registry

**Goal**: a server-held binding from a credential to a principal name,
built at boot from the environment and the declared-principals file.

**Tasks**:

1. `mahavishnu/core/principals.py` — `PrincipalSpec` gains
   `credential_env_var: str | None`. The reader accepts it; the writer
   round-trips it. The credential *value* never enters the file: the
   file names an environment variable, the secret stays in the
   environment.
2. `mahavishnu/mcp/identity.py` (new) —
   - `CredentialBinding` — one credential and the principal it names.
   - `build_credential_bindings()` — the built-in bindings (the internal
     per-process token, the fleet credential) plus one binding per
     declared principal that names a credential env var.
   - `resolve_credential(token)` — constant-time comparison over every
     binding; returns the principal name or `None`.
   - `identity_mode()` — `"claimed"` or `"verified"`, from settings.

**Exit criteria**: a unit test proves that a registered credential
resolves to its principal, an unregistered one does not, and the
comparison does not leak through timing (the comparison is
`hmac.compare_digest` over every candidate, never an early `==`).

#### Integration Contract — Phase 1

- **Triggered from**: `mahavishnu/mcp/identity.py::build_credential_bindings`,
  called once at server start by `mahavishnu/mcp/middleware/auth_context.py`.
- **Returns to / updates**: an in-process registry of
  credential→principal bindings. No file is written; the source of truth
  is `~/.mahavishnu/principals.yaml` plus the environment.
- **Demonstrable by**: `pytest tests/unit/mcp/test_identity_channel.py`
  and `mahavishnu auth status` (Phase 3).
- **Rollback signal**: `mahavishnu auth status` reporting `mode=claimed`
  while `identity.mode=verified` in the settings — the mismatch means
  the bindings did not load.
- **Observability added**: `logger.info("Loaded N credential bindings for M principals")`
  at boot; the count only, never a value.
- **Fulfils**: REQ-IDENT-001.

### Phase 2: The gate reads the verified principal

**Goal**: `@require_mcp_auth` authorises the principal the server
verified, and the tools that authorise in their bodies read the same
value.

**Tasks**:

1. `mahavishnu/mcp/middleware/auth_context.py` — verify the presented
   bearer token against the registry and record the resolved principal in
   Context state under `mahavishnu.verified_principal`. A request that
   presents no credential, or an unregistered one, records nothing.
2. `mahavishnu/mcp/auth.py` —
   - `verified_principal()` — read the Context state, the same way
     `fleet_credential_verified()` reads its key.
   - `require_mcp_auth` — in `verified` mode, the verified principal is
     authoritative and the claim is ignored; a request with no verified
     principal is denied with `AUTH_IDENTITY_UNVERIFIED`. In `claimed`
     mode the claim is used, exactly as today.
   - `resolved_user_id()` — prefer the verified principal over the
     claim, so the tools that authorise in their bodies follow the same
     answer as the gate.
3. `mahavishnu/mcp/tools/capability_tools.py` — `_check_scope` is
   called with `await resolved_user_id(user_id)` rather than the raw
   argument, so the capability scope check follows the same identity as
   the gate.

**Exit criteria**: the HTTP proof in §7 — the same call, with and
without the credential, answers differently in `verified` mode.

#### Integration Contract — Phase 2

- **Triggered from**: `mahavishnu/mcp/auth.py::require_mcp_auth`, on every
  gated tool call.
- **Returns to / updates**: the auth decision, plus an `AuthAuditEvent`
  recording the caller id the decision was made about.
- **Demonstrable by**: `curl` against `http://localhost:8680/mcp` — one
  `tools/call` with the credential and one without, answering
  `status: ok` and `AUTH_IDENTITY_UNVERIFIED` respectively.
- **Rollback signal**: a rise in `AUTH_IDENTITY_UNVERIFIED` denials in
  the audit log — a legitimate caller that cannot present its
  credential. The fix is the credential, not the mode.
- **Observability added**: the audit event's `caller_id` is the verified
  principal in `verified` mode and the claim in `claimed` mode; the
  `reason` field names which was used.
- **Fulfils**: REQ-IDENT-002, REQ-IDENT-003.

### Phase 3: The mode switch and the operator surface

**Goal**: the mode is a setting with a safe default, and an operator can
see the live state without a debugger.

**Tasks**:

1. `mahavishnu/core/config.py` — `IdentityConfig` with
   `mode: Literal["claimed", "verified"] = "claimed"`, added to
   `MahavishnuSettings` as `identity`. The env overlay gives
   `MAHAVISHNU_IDENTITY__MODE` for free.
2. `settings/mahavishnu.yaml` — the `identity:` block, commented.
3. `mahavishnu/cli/auth_cli.py` (new) — `mahavishnu auth status`:
   the live mode, the bound principals, and whether the credential in
   the environment resolves. Values are never printed; only the
   principal names and the *presence* of a credential.
4. The server logs a warning at boot when the mode is `claimed`: the
   identity channel is a claim, and every gated tool is name-gated.
5. **Uncertainty never downgrades the mode.** `claimed` is the *more
   permissive* channel, so a gate that answered "I do not know which
   channel is live" with `claimed` would quietly turn a verified
   channel back into a forgeable one. Three rules, all of them
   fail-closed:
   - an unknown mode is **refused**, not rounded down to a default;
   - the server **refuses to start** in verified mode when no
     credential is bound to a principal an external caller could
     present — that deployment would answer `AUTH_IDENTITY_UNVERIFIED`
     to everything while reporting itself healthy;
   - the gate **denies** when it cannot determine the mode at all.
6. The mode is resolved **once, at startup**, and the middleware
   records it in Context state. The gate reads that answer rather than
   re-deriving it per request, so the two cannot drift apart — and a
   config read that fails in one does not silently succeed in the
   other.

#### Integration Contract — Phase 3

- **Triggered from**: `mahavishnu auth status` (operator) and
  `MahavishnuSettings` load (server start).
- **Returns to / updates**: nothing persistent. The mode is read from
  the layered config; the CLI reports it.
- **Demonstrable by**: `mahavishnu auth status` printing the mode and
  the bound principals.
- **Rollback signal**: n/a — a read-only reporting surface. The
  rollback signal for the mode itself is the settings file.
- **Observability added**: the boot warning naming the mode, and the
  CLI's exit code (0 in `claimed`, 0 in `verified` with at least one
  binding, 1 when `verified` with no binding — a configuration that
  would deny every caller).
- **Fulfils**: REQ-IDENT-004, REQ-IDENT-005.

### Phase 4: Rollout — the operator's credential

**Goal**: the operator's MCP client presents a credential bound to a
broad principal, so `verified` mode can be turned on without cutting
the operator off.

**Tasks**:

1. `scripts/install-operator-credential.py` generates
   `MAHAVISHNU_OPERATOR_CREDENTIAL` and installs it in
   `~/.config/secrets.env` (0600) and `~/.zshenv` — the same two places
   the fleet credential lives, for the same reason: the server reads it
   from the first and the MCP client from the second. It also points
   the local-scope `~/.claude.json` entry for mahavishnu at the
   operator credential, declares `mahavishnu-operator` with the
   `admin` role and the credential binding, and sets
   `MAHAVISHNU_IDENTITY__MODE=verified` in the server's environment.

   The credential files are written through the repo's atomic
   owner-only write, and the script **repairs the permissions of the
   files it is about to write into** first — reporting the repair
   rather than making it silently. That is not hypothetical:
   `~/.zshenv` was at 0644, so the fleet credential already sitting in
   it was readable by every other account on the machine.

2. Restart the server, then start a new Claude Code session.

**The ordering is load-bearing.** The declared principals are read at
boot and the identity mode is read at boot, so the declaration and the
flip take effect *together* at the next server start. There is no
window in which an `admin` principal exists while the gate still trusts
a claimed name — and in `claimed` mode the gate would honour any
caller that named `mahavishnu-operator`, which is the hole this whole
plan exists to close.

The script's writes were **blocked by the safety classifier** when the
implementation tried to run them: writing a live credential into the
operator's secret stores needs the operator to name the credential
entry and the destinations explicitly. So the script ships, and the
operator runs it.

#### Integration Contract — Phase 4

- **Triggered from**: `scripts/install-operator-credential.py`, run by
  the operator; then the operator's MCP client, on every call.
- **Returns to / updates**: `~/.config/secrets.env`, `~/.zshenv`,
  `~/.mahavishnu/principals.yaml`, `~/.claude.json` (local scope).
  None of these are tracked by git.
- **Demonstrable by**: `mahavishnu auth status` showing
  `mahavishnu-operator` bound, and the §7 HTTP proof returning
  `status: ok` with the credential and `AUTH_IDENTITY_UNVERIFIED`
  without it.
- **Rollback signal**: set `MAHAVISHNU_IDENTITY__MODE=claimed` in
  `~/.config/secrets.env` and restart the server — the mode is read at
  start, so the rollback is one edit and one restart.
- **Observability added**: the boot warning is silent in `verified`
  mode and loud in `claimed` mode, so the operator can tell from the
  log which mode the server is actually in.
- **Fulfils**: REQ-IDENT-001, REQ-IDENT-004.

## 6. Required Code Changes

**Production code**

- [x] `mahavishnu/mcp/identity.py` (new) — the credential registry.
- [x] `mahavishnu/mcp/auth.py` — the gate, `resolved_user_id`.
- [x] `mahavishnu/mcp/middleware/auth_context.py` — the verification.
- [x] `mahavishnu/core/principals.py` — `credential_env_var`.
- [x] `mahavishnu/core/config.py` — `IdentityConfig`.
- [x] `mahavishnu/mcp/tools/capability_tools.py` — `_check_scope` uses
  the resolved identity.
- [x] `mahavishnu/cli/auth_cli.py` (new) — `mahavishnu auth status`.
- [x] `mahavishnu/cli/user_cli.py` — `user create --credential-env-var`,
  and the binding shown by `user list`.
- [x] `mahavishnu/_main_cli.py` — register the `auth` sub-app.
- [x] `mahavishnu/mcp/server_core.py` — the middleware takes the
  server's settings, and the boot warning names the live mode.
- [x] `settings/mahavishnu.yaml` — the `identity:` block.
- [x] `scripts/install-operator-credential.py` (new) — the rollout.

**Not created:** `mahavishnu/mcp/credential_provider.py`. The provider
set is built by `identity.py` instead, and mcp-common's middleware is
not installed (§4.3), so a separate provider module would have had
zero callers — which `scripts/audit_orphans.py` flags as a defect.

**Tests**

- [x] `tests/unit/mcp/test_identity_channel.py` — the registry.
- [x] `tests/unit/mcp/test_verified_identity_gate.py` — the gate's
  branches.
- [x] `tests/unit/cli/test_auth_cli.py` — the CLI.
- [x] `tests/integration/mcp/test_verified_identity_channel_e2e.py` —
  the wiring, over a real FastMCP session.

**Docs**

- [x] `docs/decisions/2026-12-04-verified-identity-channel.md` — the
  "not changed" section becomes the record of what changed.
- [x] `docs/CONFIGURATION.md` — the new environment variables and the
  `identity.*` block.
- [x] `docs/feature-tracking/2026-12-05-verified-identity-channel.md` —
  the `{built, wired, adopted}` state.

## 7. Validation Matrix

| # | Tool / command | Expected outcome | Evidence location |
|---|---|---|---|
| 1 | `pytest tests/unit/mcp/test_identity_channel.py` | the registry resolves a registered credential and refuses an unregistered one | test output |
| 2 | `pytest tests/unit/mcp/test_verified_identity_gate.py` | in `verified` mode a claim-only request is denied and a credentialed request is allowed | test output |
| 3 | `pytest tests/unit/cli/test_auth_cli.py` | `mahavishnu auth status` reports the mode and the bound principals | test output |
| 4 | `mahavishnu auth status` | the live mode, and `mahavishnu-operator` bound | command output |
| 5 | `curl` — one `tools/call` with the credential, one without | `status: ok` and `AUTH_IDENTITY_UNVERIFIED` | this session's transcript |
| 6 | `crackerjack run -v -f` | the merge gate | gate output |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| The mode flip cuts off a legitimate caller that cannot present a credential | medium | the default is `claimed`; the flip is one env var and one restart; `mahavishnu auth status` exits 1 when `verified` has no binding |
| The operator's client presents the *fleet* credential and is downgraded to `plan_reader` | medium | the operator credential is a separate secret with a separate binding; the fleet credential's binding stays least-privilege |
| The credential registry is built at boot and a rotation needs a restart | certain | documented; rotation is one edit plus one restart, the same cost the fleet credential already has |
| A binding is compared in a way that leaks timing | low | every candidate is compared with `hmac.compare_digest`; no early exit |
| The declared-principals file gains a field and older readers break | low | the field is optional and defaulted; the reader tolerates its absence |

## 9. Decision Rule

This plan is done when **the gate's answer is about a principal the
server chose**, in a mode the operator can see and turn off:

- The registry resolves registered credentials and refuses the rest.
- The gate, in `verified` mode, ignores the claim and denies a
  request that presents no verified principal.
- The mode is a setting, defaulting to the current behaviour.
- The operator can see the mode and the bindings from the CLI.
- The HTTP proof in §7 answers differently with and without the
  credential.

Cut scope, in this order, if the budget runs out: the CLI status
surface (Phase 3's second task) → the `capability_tools` change
(Phase 2's third task) → the operator credential provisioning
(Phase 4). The registry, the middleware verification and the gate are
not cuttable: without them there is no fix, only a rename.

## References

- `docs/decisions/2026-12-04-verified-identity-channel.md` — the rule
  this plan implements.
- `docs/decisions/wire-up-contract.md` — the contract every phase
  answers.
- `docs/plans/TEMPLATE.md` — the shape this plan follows.
- `mcp_common/auth/provider.py` — the `IdentityProvider` protocol the
  provider implements.
- `mcp_common/auth/middleware.py` — the house transport-boundary
  verifier, and the reason it is not installed here (§4.3).
