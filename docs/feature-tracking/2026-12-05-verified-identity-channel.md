---
name: verified-identity-channel
status: wired
date: 2026-12-05
last_reviewed: 2026-12-05
owner: Les
role: canonical
kind: reference
---

# Feature: verified-identity-channel

**Owner:** Les
**Created:** 2026-12-05
**Last updated:** 2026-12-05
**Repo(s):** `/Users/les/Projects/mahavishnu`

## State — pick one

- [ ] **built** (code merged, no callers wired)
- [x] **wired** (entry-point exists; integration contract executed end-to-end)
- [ ] **adopted** (in active use by ≥1 user/workflow/agent)

The mechanism is wired and proven end to end. **Adoption is the
operator's remaining step**: the mode still defaults to `claimed`, and
the flip to `verified` is one setting once the operator's MCP client
presents a bound credential.

## Wiring checklist

- [x] Entry point registered (CLI command / MCP tool / FastAPI route / handler) — `mahavishnu auth status`, `mahavishnu user create --credential-env-var`, and the `@require_mcp_auth` gate on every gated tool.
- [x] Trigger path identified (who calls this, and from where) — the `Authorization` header on every MCP request, verified by `AuthContextMiddleware` before the tool body runs.
- [x] Returns / state updates land in expected destination — the verified principal is recorded in FastMCP Context state under `mahavishnu.verified_principal`; the binding registry is built from the environment and `~/.mahavishnu/principals.yaml`.
- [x] End-to-end smoke check documented (one command that proves it works) — `pytest tests/integration/mcp/test_verified_identity_channel_e2e.py`
- [x] Observability hook in place (log/metric/trace) — the boot warning names the live mode; every gate decision emits an `AuthAuditEvent` whose `reason` says whether the identity was verified.
- [x] Rollback signal defined — set `MAHAVISHNU_IDENTITY__MODE=claimed` and restart the server; the mode is read at start.

## Built (yes/no)

yes — `mahavishnu/mcp/identity.py` (the registry), the middleware
verification, the gate's verified branch, `identity.mode` in the
settings, `mahavishnu auth status`, and
`mahavishnu user create --credential-env-var`.

## Wired (yes/no)

yes — the chain is proven over a real FastMCP session by
`tests/integration/mcp/test_verified_identity_channel_e2e.py`:

- a request presenting a bound credential is authorised as the
  principal the credential names, and the `user_id` argument it also
  sent is ignored;
- a request presenting no credential is denied with
  `AUTH_IDENTITY_UNVERIFIED`, and the RBAC lookup never runs;
- a request presenting an unregistered credential is denied the same
  way.

## Adopted (yes/no)

no — pending the operator's rollout:

1. `MAHAVISHNU_OPERATOR_CREDENTIAL` is installed in
   `~/.config/secrets.env` (server side) and `~/.zshenv` (client side).
1. `mahavishnu-operator` is declared in `~/.mahavishnu/principals.yaml`
   with `credential_env_var: MAHAVISHNU_OPERATOR_CREDENTIAL`.
1. The local-scope `~/.claude.json` entry for mahavishnu carries
   `Authorization: Bearer ${MAHAVISHNU_OPERATOR_CREDENTIAL}` — Claude
   Code expands `${VAR}` in a remote server's headers.
1. A new Claude Code session picks the header up (`~/.claude.json` is
   read at session start).
1. `MAHAVISHNU_IDENTITY__MODE=verified` is set for the server, and the
   server is restarted.

Step 5 is the moment the fix goes live. Until it happens, the gate
still authorises a claimed name — and says so, in the boot log and in
`mahavishnu auth status`.

## Notes

The operator's client needs its **own** credential rather than the
fleet's. The fleet credential is bound to `mahavishnu-plan-reader`,
which carries exactly `READ_PLAN_INDEX`; binding the operator's client
to it would leave the operator unable to reach anything else once the
mode flips.

`docs/decisions/2026-12-04-verified-identity-channel.md` records the
rule and the two deviations from its first proposal (no JWT provider,
and no mcp-common `BearerTokenMiddleware`).
`docs/plans/2026-12-05-verified-identity-channel.md` is the plan.
