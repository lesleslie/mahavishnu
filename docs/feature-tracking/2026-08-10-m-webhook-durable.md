---
name: m-webhook-durable
status: wired
date: 2026-08-10
last_reviewed: 2026-12-05
owner: mahavishnu core
role: canonical
---

# Feature: webhook durable ingress (validate-on-write + validate-on-read)

**Owner:** mahavishnu core
**Created:** 2026-08-10
**Last updated:** 2026-12-05
**Repo(s):** ~/Projects/mahavishnu
**Plan:** `docs/plans/.archive/2026-08-10-m-webhook-durable.md` (retired
into the archive; the archive is git-ignored, so this entry and the
requirement declarations it carries are the tracked record). The
declarations live in
`docs/plans/2026-11-07-archived-requirements-registry.md` as
`REQ-WEBHOOK-001` through `REQ-WEBHOOK-004`.

## State — pick one

- [x] **built** (code merged, no callers wired)
- [x] **wired** (entry-point exists; integration contract executed end-to-end)
- [ ] **adopted** (in active use by ≥1 user/workflow/agent)

`built` was reached when Task 1 produced `mahavishnu/webhooks/receiver.py` (commits `cf188d60` + `9dc547c1`), Task 2 produced `mahavishnu/webhooks/replay.py` (commit `7af40ce6`), and Task 3 produced `tests/unit/test_webhooks_roundtrip.py` + this completion report (commit pending). The producer/consumer contract — `substrate.put("webhook-ingress/{webhook_id}/", WebhookIngress)` on write, `substrate.get("webhook-ingress/{webhook_id}/")` on read, with `msgspec.convert(payload, WebhookIngress)` validation — is verified by 3 round-trip tests.

**`wired` was reached on 2026-12-05.** The durable receiver is now mounted on the production HTTP app independently of `a2a.enabled`, and a `POST /durable-webhooks/webhook` against that app answers `202` and persists the validated record at `webhook-ingress/{webhook_id}/`.

> **How `wired` was reached — the mount was decoupled from the A2A block.**
> The mount had existed since 2026-11 but sat inside
> `_register_a2a_routes_block`, which returns early when
> `a2a.enabled` is false — and `settings/mahavishnu.yaml` ships
> `a2a.enabled: false`. The receiver was built, tested, and
> unreachable.
>
> The mount now lives in its own block,
> `_register_durable_webhooks_block`, registered by
> `_register_optional_tools` **before** the A2A block. That order is
> load-bearing: Starlette resolves mounts in declaration order, and the
> A2A app is a catch-all mounted at `/`, so a catch-all declared first
> swallows `/durable-webhooks/webhook`. The previous code had the two
> the other way round from what its own comment claimed, which the
> closed A2A gate had been hiding.
>
> The requirement declarations are carried in
> `docs/plans/2026-11-07-archived-requirements-registry.md` as
> `REQ-WEBHOOK-001` and `REQ-WEBHOOK-002`.
>
> **What `wired` does not claim.** `router.py`'s OpenClaw-typed
> `webhook_router` is still mounted nowhere, and the durable receiver is
> not yet carrying traffic from any named caller. `wired` means the
> entry point exists and the integration contract has been executed
> end-to-end — not that a consumer is live. `adopted` is not reached.

## Wiring checklist

- [x] Entry point registered (`receive_webhook` lives in `mahavishnu/webhooks/receiver.py`; `webhook_replay` lives in `mahavishnu/webhooks/replay.py`; tests cover both)
- [x] Production mount registered (`_register_durable_webhooks_block` in `mahavishnu/mcp/bootstrap.py` mounts the receiver at `/durable-webhooks` on the MCP server's HTTP app, independently of `a2a.enabled`)
- [x] Trigger path identified (inbound HTTP `POST /durable-webhooks/webhook` on the durable receiver, behind the fleet's bearer credential, constructs a `WebhookIngress` and persists via `substrate.put(f"webhook-ingress/{webhook_id}/", validated)`)
- [x] Returns / state updates land in expected destination (`webhook-ingress/{webhook_id}/` prefix in the durable key-value store, typed `WebhookIngress` struct on read with `msgspec.convert(payload, WebhookIngress)`)
- [x] End-to-end smoke check documented (`.venv/bin/python -m pytest tests/unit/test_webhooks_receiver.py tests/unit/test_webhooks_replay.py tests/unit/test_webhooks_roundtrip.py --no-cov` → 11 passed in 10.35s)
- [x] Production-mount smoke check documented (`.venv/bin/python -m pytest tests/unit/mcp/test_durable_webhook_mount.py --no-cov` → 4 passed; the `a2a.enabled=False` case proves the receiver answers on the production app)
- [x] Observability hook in place (oneiric logger via `oneiric.core.logging.get_logger`; `webhook_ingress_recorded` on success, `webhook_persistence_skipped` with distinct `reason` values for `v1_disabled` vs `substrate_write_failed`, `invalid_webhook` on validation failure — never carries `str(exception)` in `extra`)
- [x] Rollback signal defined (a `404` on `POST /durable-webhooks/webhook` in the server's access log, or `webhook_persistence_skipped` with `reason='substrate_write_failed'`, tells an operator to revert the wiring commit. `WEBHOOK_DURABLE_V1_ENABLED=false` is a **write** kill-switch, not a route kill-switch: it stops persistence and the route still answers `202` with `{"status": "accepted_in_memory_only"}`)

## Integration Contract

- **Triggered from**: `POST /durable-webhooks/webhook` on the MCP server's HTTP app. The mount is registered by `mahavishnu/mcp/bootstrap.py:_register_durable_webhooks_block`, reached on the serving path through `mahavishnu/mcp/lifecycle.py:start_server` → `bootstrap.register_profile_tools` → `_register_optional_tools`.
- **Returns to / updates**: the validated `WebhookIngress` record lands at `webhook-ingress/{webhook_id}/` in the durable substrate, and the request answers `202` with `{"status": "accepted", "webhook_id": ...}`.
- **Demonstrable by**: `.venv/bin/python -m pytest tests/unit/mcp/test_durable_webhook_mount.py --no-cov` — the `a2a_enabled=False` case answers `202` against the built app, with the credential the route requires.
- **Published surface**: the mount publishes the whole receiver app, so it publishes **two** routes, not one:
  - `POST /durable-webhooks/webhook` — the durable receiver. It **requires a bearer credential**: the route carries the same `AuthDep` → `validate_auth` dependency as every other webhook ingress in the fleet (the OpenClaw routes in `webhooks/router.py`), so it fails closed — with no credential configured, the request is refused before the payload is read. Beyond the credential, the write is gated by schema validation and by the key-fragment allowlist on `webhook_id`, so a caller cannot shape the substrate key. It still carries **no rate limit and no source allowlist**, where the OpenClaw route is rate-limited and the ecosystem-intake route allowlists sources. The server binds `127.0.0.1` by default (`mahavishnu/mcp/lifecycle.py`).
  - `POST /durable-webhooks/webhooks/ecosystem/{source_name}` — the ecosystem-intake route mounted on the same receiver app (`mahavishnu/webhooks/ecosystem_intake.py`). It is **inert by default**: `webhook_intake.enabled` is `false` in the shipped settings, so it answers `503 {"status": "disabled"}`, and when enabled it 404s any source outside `webhook_intake.allowed_sources`.
- **Rollback signal**: a `404` on `POST /durable-webhooks/webhook` in the server's access log (the mount was lost), or `webhook_persistence_skipped` with `reason='substrate_write_failed'` (the receipt did not land). **What the signal tells us to do is revert the commit** — the inline flag below does not undo the mount.
- **Rollback, inline**: `WEBHOOK_DURABLE_V1_ENABLED=false` stops *persistence* only. The route stays mounted and still answers `202` with `{"status": "accepted_in_memory_only"}`. It is a write kill-switch, not a route kill-switch; the mount itself is undone by reverting the wiring commit.
- **Observability added**: none new. The receiver's existing `webhook_ingress_recorded` / `webhook_persistence_skipped` / `invalid_webhook` structured events, and its `attempted`/`succeeded`/`skipped` write counters, become reachable in production for the first time — this wiring is what makes that observability real rather than theoretical.
- **Fulfils**: `REQ-WEBHOOK-001`, `REQ-WEBHOOK-002`, `REQ-WEBHOOK-003`, `REQ-WEBHOOK-004`

## Built (yes/no)

yes — producer (Task 1), consumer (Task 2), and round-trip test (Task 3) all shipped. Substrate-compat pattern mirrors `decision_writer.py` and `outcome_writer.py` so any future substrate injection lands cleanly.

## Wired (yes/no)

**yes** — the receiver is mounted on the production HTTP app at
`POST /durable-webhooks/webhook`, independently of `a2a.enabled`, and the
mount is declared before the A2A catch-all so the route stays reachable
when A2A is enabled. The route requires the fleet's bearer credential and
refuses a `webhook_id` that is not a usable key fragment, so it fails
closed on both. Evidence:
`tests/unit/mcp/test_durable_webhook_mount.py` — the `a2a_enabled=False`
case answers `202` against the built app, and the ordering test asserts
the durable mount precedes the catch-all in the route table. Both guards
were verified to fail when their defect is reintroduced.

**Ensemble review, 2026-12-05** (spec §4.4, three reviewers, each in
its own worktree): `starlette-specialist` **pass**,
`critical-audit-specialist` **pass**, `critical-audit-specialist` (the
random generalist, drawn from the pool) **needs_adjustment** → aggregate
**proceed**. The reviewers confirmed the mount order, the production
registration path (`start_server` → `register_profile_tools` →
`_register_optional_tools`), and that FastMCP's `run_http_async` calls
`self.http_app(...)`, so the patch reaches every built app. The
non-blocking advisories they raised are recorded in the Integration
Contract's published surface and in "Next action" — not silently
dropped.

**Ensemble review of the security fix, 2026-12-05** (three reviewers,
each in its own worktree): `security-auditor` **pass**,
`critical-audit-specialist` **pass**, `test-coverage-review-specialist`
(the random generalist) **needs_adjustment** → aggregate **proceed**. All
three confirmed the fail-closed behaviour in code — `MultiAuthHandler`
builds no credential handler unless `auth.enabled` and a secret are
set, `JWTAuth.verify_token` is signature-checked with a pinned
algorithm, and `AuthConfig.secret` defaults to `None` with a validator
that requires `MAHAVISHNU_AUTH__SECRET`, so there is no default secret
and no bypass.

The coverage reviewer's HIGH finding — that the *read* path's id guard
was not load-bearing, because the only test asserting it also passes
when the guard is deleted — was **fixed, not dismissed**: the test now
mocks the substrate and asserts it was never read. The read guard is
verified to fail 7 tests when deleted, and the accept set is pinned by
a test that asserts the substrate *was* read, so a near-miss tightening
cannot pass unnoticed. The unbounded `source` log field and the
docstring's 401-vs-422 claim were corrected in the same pass, and the
registry entries were repointed at the archived plan.

**Corrected 2026-12-05 against the current source.** This entry
previously described the producer/consumer call boundary as
`mcp.put` / `mcp.get` with an `mcp.put_unbound` fallback. The code now
calls `mahavishnu.core.substrate.put` / `substrate.get` directly; the
substrate is in-process and always bound, so there is no unbound branch
and the failure signal is `reason='substrate_write_failed'`. The read
side's skip reasons are `rbac_denied` and `invalid_webhook_id`. The
paths above now match the code.

## Trigger path (live)

The mount publishes the receiver app, so two routes are reachable under
`/durable-webhooks`. The ecosystem-intake route is a separate feature
(C-10) that happens to share the app; it is recorded here so the
published surface is not half-described.

01. Inbound HTTP `POST /durable-webhooks/webhook` arrives at `mahavishnu/webhooks/receiver.py:73` (`receive_webhook` handler), reached through the mount registered by `_register_durable_webhooks_block`.
02. Body validated via `msgspec.convert(payload, WebhookIngress)` — failure path returns 422 `WEBHOOK_VALIDATION_ERROR` and emits `invalid_webhook` log (no `str(exception)` in `extra`).
03. The bearer credential is checked before the payload is read: the route's `AuthDep` dependency runs `validate_auth`, so an unauthenticated request is refused (401) without reaching the handler. This is the same dependency the OpenClaw webhook routes carry, so the durable receiver fails closed in the same way and under the same operator switch (`auth.enabled` + `MAHAVISHNU_AUTH_SECRET`).
04. The `webhook_id` is checked against the same key-fragment allowlist the read path uses (`validate_webhook_id`): a failure returns 422 `WEBHOOK_INVALID_ID`, emits `invalid_webhook` with `reason='invalid_webhook_id'`, and writes nothing. The id is caller-supplied — it comes from the payload, not from a server-generated value — and it is spliced into the substrate key below, so the two halves of the contract have to agree on what an id is. Without this the write path would store a record the sanctioned reader refuses to read back, and would let a caller shape the key itself.
05. On validation success: `_webhook_durable_v1_enabled()` flag is consulted. When `false`, the receiver short-circuits to `{"status": "accepted_in_memory_only"}` and emits `webhook_persistence_skipped` with `reason='v1_disabled'`.
06. Durable path: `substrate.put(f"webhook-ingress/{webhook_id}/", validated)` — the record lands at the producer/consumer durability key. A write that does not land still returns `202` (the webhook was received and validated) but emits `webhook_persistence_skipped` with `reason='substrate_write_failed'` and increments the `skipped` counter, so the gap is auditable rather than silent. `webhook_ingress_recorded` info log emitted with `{webhook_id, source}`.
07. Producer returns `202` with `{"status": "accepted", "webhook_id": ...}` on the durable path; `202` with `{"status": "accepted_in_memory_only"}` on the disabled-flag path.
08. Consumer side: any caller invokes `webhook_replay(webhook_id, token=...)` from `mahavishnu/webhooks/replay.py:37`.
09. Read path gates: a missing or non-JWT-shaped `token` returns `None` with a `webhook_replay_skipped` warning (`reason='rbac_denied'`); a `webhook_id` that fails the path-traversal allowlist returns `None` with `reason='invalid_webhook_id'`.
10. Read path: `substrate.get(f"webhook-ingress/{webhook_id}/")` returns the persisted record; `msgspec.convert(payload, WebhookIngress)` returns the typed `WebhookIngress` struct for the caller. A missing record returns `None` with no log line, per the zero-noise contract.
11. The sibling route `POST /durable-webhooks/webhooks/ecosystem/{source_name}` (`mahavishnu/webhooks/ecosystem_intake.py`) is published by the same mount. It answers `503 {"status": "disabled"}` while `webhook_intake.enabled` is `false` — the shipped value — and 404s any source outside `webhook_intake.allowed_sources` once enabled.

## Integration point

- Producer (`receive_webhook`): `mahavishnu/webhooks/receiver.py` — FastAPI app, `POST /webhook` endpoint, `response_model=None` so the `JSONResponse | dict[str, str]` union is accepted by Pydantic. Writes through `mahavishnu.core.substrate.put`.
- Production mount: `mahavishnu/mcp/bootstrap.py:_register_durable_webhooks_block` → `mahavishnu/webhooks/__init__.py:mount_durable_webhooks`, which mounts the receiver app at `/durable-webhooks` on the Starlette app FastMCP builds. Registered by `_register_optional_tools` on the serving path (`mahavishnu/mcp/lifecycle.py:start_server` → `bootstrap.register_profile_tools`).
- Consumer (`webhook_replay`): `mahavishnu/webhooks/replay.py` — leaf module, no FastAPI app. Reads through `mahavishnu.core.substrate.get`.
- Feature flag: `_webhook_durable_v1_enabled()` helper at `mahavishnu/webhooks/receiver.py:39-47` reads `WEBHOOK_DURABLE_V1_ENABLED` env var (default `"true"`, case-insensitive).
- Persistence key: `f"webhook-ingress/{webhook_id}/"` — producer and consumer both pin this format. The round-trip test `test_webhook_round_trip_uses_matching_persistence_keys` locks the contract.

## End-to-end check

The receiver's route is behind the bearer credential, so the tests
authenticate the way the fleet's own webhook tests do — the
`webhook_auth` fixture in `tests/conftest.py` stands in for the auth
handler. The credential is *verified*, not merely present.

```
.venv/bin/python -m pytest \
  tests/unit/test_webhooks_receiver.py \
  tests/unit/test_webhooks_replay.py \
  tests/unit/test_webhooks_roundtrip.py \
  --no-cov
# → 11 passed
```

The production mount, checked separately:

```
.venv/bin/python -m pytest \
  tests/unit/test_webhooks_mount.py \
  tests/unit/mcp/test_durable_webhook_mount.py \
  --no-cov
# → 8 passed
```

Tests cover:

| Test | File | Path covered |
|------|------|--------------|
| `test_webhook_round_trip_struct_equality` | `tests/unit/test_webhooks_roundtrip.py` | Producer→consumer struct equality across all 5 `WebhookIngress` fields |
| `test_webhook_round_trip_uses_matching_persistence_keys` | `tests/unit/test_webhooks_roundtrip.py` | Producer write key == consumer read key (key format lock) |
| `test_webhook_round_trip_with_distinct_ids_isolates_records` | `tests/unit/test_webhooks_roundtrip.py` | Per-`webhook_id` substrate-key isolation |
| `test_post_webhook_persists_the_record` | `tests/unit/test_webhooks_receiver.py` | Happy path: 202 + validated struct persisted |
| `test_post_webhook_rejects_invalid_payload` | `tests/unit/test_webhooks_receiver.py` | Missing `webhook_id` → 422 + no put |
| `test_post_webhook_falls_back_to_in_memory_when_v1_disabled` | `tests/unit/test_webhooks_receiver.py` | `WEBHOOK_DURABLE_V1_ENABLED=false` → 202 + warn with `reason='v1_disabled'` |
| `test_webhook_replay_returns_validated_struct` | `tests/unit/test_webhooks_replay.py` | Happy path: typed `WebhookIngress` round-trips |
| `test_webhook_replay_uses_persistence_key_format` | `tests/unit/test_webhooks_replay.py` | Read key format |
| `test_webhook_replay_returns_none_when_record_missing` | `tests/unit/test_webhooks_replay.py` | Missing record → `None` (no spurious struct) |
| `test_webhook_replay_rejects_missing_token` | `tests/unit/test_webhooks_replay.py` | Missing token → `None` + `reason='rbac_denied'` |
| `test_webhook_replay_rejects_non_jwt_token` | `tests/unit/test_webhooks_replay.py` | Non-JWT-shaped token → `None` + `reason='rbac_denied'` |
| `test_webhook_replay_passes_with_jwt_shaped_token` | `tests/unit/test_webhooks_replay.py` | JWT-shaped token → the record reads back |
| `test_mount_durable_webhooks_reaches_receiver` | `tests/unit/test_webhooks_mount.py` | The mount helper reaches the receiver and the record lands in the store |
| `test_mount_durable_webhooks_invalid_payload_returns_422` | `tests/unit/test_webhooks_mount.py` | Invalid payload → 422 |
| `test_mount_durable_webhooks_does_not_shadow_root` | `tests/unit/test_webhooks_mount.py` | The sub-app owns only its own prefix |
| `test_durable_receiver_is_mounted_regardless_of_a2a` | `tests/unit/mcp/test_durable_webhook_mount.py` | **The wiring guard**: the receiver answers on the built app with `a2a.enabled` false *and* true |
| `test_durable_mount_is_declared_before_the_a2a_catch_all` | `tests/unit/mcp/test_durable_webhook_mount.py` | **The ordering guard**: the durable mount precedes the catch-all in the route table |
| `test_a2a_catch_all_does_not_swallow_the_durable_receiver` | `tests/unit/mcp/test_durable_webhook_mount.py` | **The ordering guard, behaviourally**: the durable POST reaches the receiver with A2A on |

Test count summary:

- Task 1: 3 producer tests in `tests/unit/test_webhooks_receiver.py`
- Task 2: 5 consumer tests in `tests/unit/test_webhooks_replay.py`
- Task 3: 3 round-trip tests in `tests/unit/test_webhooks_roundtrip.py`
- Mount helper: 3 tests in `tests/unit/test_webhooks_mount.py`
- Production-mount wiring: 4 tests in `tests/unit/mcp/test_durable_webhook_mount.py`
- Total: **18**

## Blocker

**None for `wired`.** The blocker this entry carried — the receiver was
not mounted in production — was resolved on 2026-12-05: the mount moved
out of `_register_a2a_routes_block` into its own block, registered
before the A2A block, so it no longer depends on `a2a.enabled` and the
durable mount is declared before the A2A catch-all.

What `wired` still does not claim:

- `router.py`'s OpenClaw-typed `webhook_router` is mounted nowhere.
  Until it is, there is no *second* production webhook ingress — this
  entry's earlier claim that "production webhook traffic still flows
  through `router.py`" was wrong; neither path was live.
- No named caller posts to `/durable-webhooks/webhook` yet. The
  entry point exists and the contract has been executed end-to-end;
  `adopted` requires a real caller.

## Next action

Owner: mahavishnu core.

1. **MEDIUM `rate-limit-allowlist-and-body-size`** — The durable receiver now requires the bearer credential and guards the key fragment, so it fails closed on the two questions that mattered most. What it still lacks is what its siblings have: a **rate limit** (the OpenClaw routes carry `@rate_limit("10/minute")`), a **source allowlist** (the ecosystem-intake route 404s any source outside `webhook_intake.allowed_sources`), and a **request-body size bound** (the ecosystem-intake route caps the payload at `webhook_intake.max_payload_size_bytes`; the durable route does not). A credential-bearing caller can still write as fast as it can authenticate. **Raised by the 2026-12-05 ensemble review** (two of three reviewers) and by the automated security review of the same commit.
   - **Closed on 2026-12-05, in two parts.** The *authentication* half: the route now carries the fleet's own `AuthDep` → `validate_auth` dependency, so it refuses an unauthenticated write exactly as the OpenClaw routes do — the operator's existing `auth.enabled` + `MAHAVISHNU_AUTH_SECRET` switch is the lever, and no new credential concept was invented. The *key-injection* half: the write path now refuses a `webhook_id` that is not a usable key fragment, matching the read path, so a caller can no longer shape the substrate key or store a record the sanctioned reader will refuse.
   - **Consequence to know:** with the shipped *development* configuration (`auth.enabled: false`) the server has no credential to check, so the route refuses every write — fail-closed, and the same posture the OpenClaw routes already have. An operator enables `auth.enabled: true` and sets `MAHAVISHNU_AUTH_SECRET` (the switch `settings/mahavishnu.yaml` already documents as "Set to true in production") to accept writes. The cross-system sender contract — which token, and how a sender obtains one — is the remaining design question.
   - **The body-size bound is not a one-liner, and it is left open deliberately.** FastAPI reads the request body *before* it resolves the route's dependencies, so the credential is checked after the body has been buffered — a bound enforced inside the handler (as `ecosystem_intake` does) caps what the receiver *accepts*, not what it *buffers*. A real bound needs middleware on the receiver app (or on the parent), and it needs a limit: which config key, and whose value. That is a decision, not a patch, so it stays on the list rather than being smuggled into a security fix.
2. **MEDIUM `no-named-caller`** — Name the first caller of `POST /durable-webhooks/webhook`. The receiver is mounted and answers; what it does not yet have is a producer that posts to it. Until then the durable ingress is a reachable endpoint with no traffic. This is the `wired` → `adopted` step.
3. **MEDIUM `router-not-mounted`** — Decide `router.py`'s fate. It defines an OpenClaw-typed `APIRouter` that nothing mounts. Either mount it at `/webhooks` alongside the durable receiver (two contracts, operators choose) or delete it. The tracker previously listed three options for this (A/B/C) plus the mount decoupling (D); **D is done** and B remains the live choice.
4. **MEDIUM `cross-portfolio-consistency-drift`** — The `valid_payload` shape and substrate-compat pattern are now repeated across `tests/unit/test_decision_writer.py`, `tests/unit/approval/test_decision_writer.py`, `tests/unit/approval/test_list_history.py`, `tests/unit/workflow/test_outcome_writer.py`, and `tests/unit/test_webhooks_*.py`. A `tests/conftest.py` factory for substrate-compat fixture + canonical payload builders is overdue (cross-portfolio v1.1 candidate).
5. **MEDIUM `missing-observability-counters`** — Producer uses `logger.info/warn` for v1 visibility; spec calls for `webhook_ingress_recorded_total{source}` and `webhook_replay_total{outcome}` counters. Switch to a metrics sink when one stabilizes. (The receiver does already increment `COUNTERS.attempted/succeeded/skipped` per write; the named Prometheus counters do not exist yet.)
6. **Minor** — Promote the `webhook-ingress/{webhook_id}/` path prefix to a constant in `receiver.py` so the producer and consumer agree on it without string repetition (mirrors the approval-log follow-up).
7. **Minor** — Persist the receiver's POST body verbatim (not just the `WebhookIngress` projection) so future consumers can re-validate against a different schema without losing data — currently the round-trip preserves the substrate schema only.
8. **Cross-portfolio v1.1 hardening items** (from M-APPROVAL-LOG / M-WORKFLOW-OUTCOME backlog, equally applicable here):
   - HIGH — Add RBAC `user_id` + permission check on the read path (`webhook_replay`)
   - MEDIUM — Tighten `webhook_id` allowlist if `webhook_id` is ever constructed from user input
   - MEDIUM — Never log `str(exception)` in `extra=` payloads (this plan's tests already verify `exc_info is None` for both new warning paths)

## Spec coverage map

| Spec section / requirement | Task(s) |
|---|---|
| Goal — close the durable-ingress gap with validate-on-write + validate-on-read | Tasks 1, 2 |
| Architecture — producer (receiver) + consumer (replay) | Tasks 1, 2 |
| Integration Contract: Triggered from `POST /webhook` | Task 1 |
| Integration Contract: Returns to `webhook-ingress/{webhook_id}/` | Task 1 |
| Integration Contract: Demonstrable by round-trip | Task 3 |
| Integration Contract: Triggered from the production HTTP app | Wiring plan, Phase 1 |
| Integration Contract: Demonstrable by the production mount guard | Wiring plan, Phase 1 |
| Rollback signal `WEBHOOK_DURABLE_V1_ENABLED` | Task 1 fix |
| Observability: `webhook_ingress_recorded_total{source}` | Deferred (v1.1 hardening) |

## Related

- Plan: `docs/plans/.archive/2026-08-10-m-webhook-durable.md` (retired
  into the git-ignored archive; this entry is the tracked record). Its
  requirement declarations are forwarded in
  `docs/plans/2026-11-07-archived-requirements-registry.md` as
  `REQ-WEBHOOK-001` through `REQ-WEBHOOK-004`.
- Task 1 commit: `cf188d60` — `feat(webhooks): durable webhook receiver (validate-on-write)`
- Task 1 fix commit: `9dc547c1` — `fix(webhooks): add WEBHOOK_DURABLE_V1_ENABLED flag + runtime gate`
- Task 2 commit: `7af40ce6` — `feat(webhooks): webhook_replay MCP tool — read-back via from_dict`
- Task 3 commit: pending — `test(webhooks): round-trip + completion report for M-WEBHOOK-DURABLE`
- Substrate-compat pattern: `mcp.schema` public re-exports (never `_base` / `_registry`)
- Sibling precedent: `2026-08-10-m-workflow-outcome.md` and `2026-08-10-m-approval-log.md` (same validate-on-write + validate-on-read contract, same substrate-compat pattern)
- Rollback: revert the wiring commit to undo the mount. `WEBHOOK_DURABLE_V1_ENABLED=false` stops persistence only, without a redeploy — the route stays mounted and keeps answering `202` with `{"status": "accepted_in_memory_only"}`.
- **Open follow-up**: the `M-WEBHOOK-DURABLE-WIRED` plan name used by earlier revisions of this tracker never existed anywhere in `docs/`. The work it referred to — decoupling the mount from the A2A-gated block — is done and recorded in this entry.

## Session-Buddy

- Reflection capture deferred to follow-up — this completion report is the canonical record; reflection capture happens during `wired` → `adopted` transition when a downstream consumer exercises the read path in production.
