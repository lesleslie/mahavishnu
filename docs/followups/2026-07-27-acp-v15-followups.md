---
status: partial
role: canonical
date: 2026-07-27
last_reviewed: 2026-12-28
topic: acp-v15-followups
---

# 2026-07-27-acp-v15-followups — followup

## Status

**Open** — 4 items remain, 4 resolved. Originally 8 items deferred from the v1.0 ACP
server build plan (`docs/plans/2026-07-26-mahavishnu-acp-server.md`,
promoted 2026-07-27 after multi-lens adversarial review and operator signoff
2026-09-19 — the latter is what made the frontmatter match the body's
`Status: active, implementation` claim that had been in place since the
multi-lens review).

> **2026-12-28 — persistence bundle shipped.** v1.5.1 (session persistence),
> v1.5.4 (UUID v7 session IDs), and v1.5.5 (additional session methods) are
> implemented in `mahavishnu/acp/server.py`, `mahavishnu/acp/protocol.py`, and
> `mahavishnu/acp/sessions.py`, documented in `docs/acp/USAGE.md`, and moved
> to Resolved Items below. Four items remain (v1.5.2, v1.5.3, v1.5.7, v1.5.8);
> all are gated on external upstream specs or operator/client action.

**Trigger-state audit (refresh 2026-12-28):** All **four** remaining items
remain correctly open against their triggers:

| Item | Trigger | State |
|------|---------|-------|
| v1.5.2 (MCP-over-ACP) | upstream RFD lands | unchanged external blocker |
| v1.5.3 (Remote ACP HTTP) | upstream transport draft stabilizes | unchanged external blocker |
| v1.5.7 (Toad smoke) | v1.0 ships + Toad configured | v1.0 ships is satisfied; "Toad configured" is an operator step outside this repo. |
| v1.5.8 (A2UI payload carrier) | client demand for rich-UI rendering | no ACP client has expressed demand yet. |

The resolved persistence bundle items (v1.5.1, v1.5.4, v1.5.5) are recorded
below. Item statuses stay partial until the remaining adoption / external-spec
/ client-demand events fire.

## Trigger

The v1.0 plan shipped with seven items explicitly scoped out to v1.5,
enumerated in the plan's §10 "v1.5 follow-ups" section. Tracking them
in one followup file so a single PR can close them together when v1.5
starts, and so the v1.0 plan's "Decision Rule" item 7 ("open a
follow-up for Toad-integration smoke") is not orphaned.

## Items

The items are listed in the order they appear in the plan's §10, not
in priority order. Each item has: scope, prerequisite, and shipping
context (standalone vs. bundled).

## Resolved Items

### v1.5.6 — License declaration reconciliation ✅ (2026-07-27)

**Scope (historical):** Reconcile `pyproject.toml:16` (declared
`license = {text = "MIT"}`) with the canonical `LICENSE` file
(BSD-3-Clause). One-line fix; non-blocking for the v1.0 plan.

**Resolution:** **Superseded by commit `3b38eb24`** (quality checkpoint
2026-07-27). That commit changed `pyproject.toml:16` from
`license = {text = "MIT"}` to `license = {text = "BSD-3-Clause"}`,
reconciling it with the `LICENSE` file (BSD 3-Clause). Verified
2026-09-06: `grep -n license pyproject.toml` returns `BSD-3-Clause`,
and `head -3 LICENSE` returns `BSD 3-Clause License`. No code change
needed; this item is closed.

**Origin:** License/Compliance review, 2026-07-27.

______________________________________________________________________

### v1.5.1 — ACP session persistence ✅ (2026-12-28)

- **Resolution:** Implemented in `mahavishnu/acp/sessions.py` (`ACPSessionStore`,
  append-only JSONL at `~/.mahavishnu/acp-sessions/<sessionId>.jsonl`, directory
  0700 / file 0600, with `MAHAVISHNU_ACP_SESSIONS_DIR` override) and
  `mahavishnu/acp/server.py` (`session/load`, `session/new` header persistence,
  prompt/response/error/mode/close events). `initialize` now returns
  `loadSession: true`. Canonical UUID validation rejects path traversal.
  Documented in `docs/acp/USAGE.md` § "Session persistence and management
  (v1.5)". Verified by `tests/unit/acp/test_sessions.py` and the ACP suite.
  License/Compliance review re-run and recorded in USAGE.md: local user-owned
  JSONL only, no new dependency/network surface/AGPL obligation.

### v1.5.4 — UUID v7 session IDs ✅ (2026-12-28)

- **Resolution:** `new_session_id()` in `mahavishnu/acp/server.py` now returns
  `str(uuid.uuid7())` (Python 3.14 stdlib); protocol and USAGE docs updated.
  The store accepts any canonical UUID so existing v4 files remain readable;
  new sessions are time-ordered. Verified by `tests/unit/acp/test_sessions.py`
  and `test_server.py`.

### v1.5.5 — Additional session methods ✅ (2026-12-28)

- **Resolution:** Added handlers in `mahavishnu/acp/server.py` and models in
  `mahavishnu/acp/protocol.py` for `session/list`, `session/resume`,
  `session/set_mode`, `session/close`, `session/delete`, and `logout` (logout
  clears the per-process auth gate). All methods require authentication and
  operate on the JSONL store; covered by `tests/unit/acp/test_sessions.py`.

## Open Items

### v1.5.2 — MCP-over-ACP

- **Scope:** When the upstream RFD stabilizes
  ([agentclientprotocol.com/rfds/mcp-over-acp](https://agentclientprotocol.com/rfds/mcp-over-acp)),
  flip `mcpCapabilities.acp: true` in `InitializeResponse` and
  tunnel the existing 174 Mahavishnu MCP tools through ACP sessions.
  Re-run the AGPL §13 analysis (License/Compliance review flagged
  this explicitly).
- **Prerequisite:** upstream RFD lands.
- **Shipping context:** reactive; ship a separate plan when the
  RFD stabilizes.

### v1.5.3 — Remote ACP (Streamable HTTP)

- **Scope:** Add `--transport=http` to `mahavishnu acp serve`.
  Auth posture shifts materially: bearer over HTTP needs additional
  hardening (TLS termination, per-IP rate limit, token rotation
  semantics).
- **Prerequisite:** upstream Streamable HTTP transport draft
  stabilizes.
- **Shipping context:** reactive; ship a separate plan when the
  upstream draft stabilizes.

### v1.5.7 — Toad-integration smoke test

- **Scope:** Manual smoke that wires Toad → Mahavishnu end-to-end,
  captures a sample session, validates streaming and cancel
  behavior. Prerequisite for `docs/feature-tracking/tui.md`
  flipping to `adopted` (the TUI tracker's `adopted` state
  requires "at least one Toad / ACP client integration is
  documented as a follow-on to the ACP server build").
- **Prerequisite:** v1.0 ships and Toad is configured per
  `docs/acp/USAGE.md`.
- **Shipping context:** standalone; ships when Toad integration
  is in scope (a separate test plan, not a feature plan).

### v1.5.8 — A2UI as ACP sessionUpdate payload carrier

- **Scope:** Investigate carrying Google A2UI payloads (declarative
  JSON UI markup; `github.com/google/A2UI` v0.2 schema) inside ACP
  `sessionUpdate` messages. The ACP server would emit A2UI-formatted
  chunks for ACP clients that opt in (e.g., Toad, a web frontend),
  while preserving plain-text chunks for clients that don't.
  Layered, not competing: ACP owns session lifecycle; A2UI owns
  rendering. The Mahavishnu A2A server (`mahavishnu/a2a/server.py`)
  places us adjacent to Google's protocol ecosystem, but A2A work
  does not transfer to A2UI — treat as a new surface.
- **Prerequisite:** v1.0 ships; an ACP client (Toad, a web
  frontend, or another consumer) expresses demand for rich-UI
  rendering. The A2UI spec is public at v0.2, so there is no
  upstream-stabilization blocker.
- **Shipping context:** reactive; ship a separate plan when a
  client wants to consume A2UI. Bundling with v1.5.2 (MCP-over-ACP)
  is not assumed — independent trigger.
- **Origin:** TUI planning relevance check 2026-08-03 (companion
  note: `docs/feature-tracking/tui.md` — Toad decision gate).

## Action

1. **Persistence bundle — shipped 2026-12-28.** v1.5.1, v1.5.4, and v1.5.5
   were implemented together and moved to Resolved Items.
2. **Reactive ship:** v1.5.2 (MCP-over-ACP), v1.5.3 (Remote
   ACP), and v1.5.8 (A2UI payload carrier) ship when their
   respective triggers fire — upstream-spec stabilization for
   v1.5.2 / v1.5.3, client demand for v1.5.8. Each gets its own
   plan file with a `blocks_on:` link to the trigger signal.
3. **Adoption-gated ship:** v1.5.7 is the gate for the TUI
   tracker's `adopted` state. It ships as a test plan, not a
   feature plan, and resolves the TUI's adoption criterion.

## Verification

A v1.5 release closes this followup by:

- Filing v1.5.0, v1.5.2, v1.5.3, v1.5.7, and v1.5.8 plan files
  (or equivalent) that each `blocks_on:` this followup
- Moving this file to `docs/followups/.archive/` per the
  followups lifecycle policy at
  `docs/followups/README.md` § "Closing and archiving" and
  `docs/decisions/followups-lifecycle.md`
- Updating `docs/followups/README.md` to remove the row and
  add the archive entry

## Related

- Source plan: `docs/plans/2026-07-26-mahavishnu-acp-server.md`
  §10 (the v1.5 follow-ups enumeration this file mirrors)
- Source design: `docs/specs/2026-07-15-mahavishnu-acp-server-design.md`
- TUI companion tracker: `docs/feature-tracking/tui.md` (the
  consumer of v1.5.7)
- License reconciliation (v1.5.6): see the **Resolved Items** section above
- Followups lifecycle policy:
  `docs/followups/README.md` § "Lifecycle" and
  `docs/decisions/followups-lifecycle.md`
