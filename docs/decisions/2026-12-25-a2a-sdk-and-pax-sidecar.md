---
status: active
role: canonical
kind: decision
date: 2026-12-25
last_reviewed: 2026-12-25
superseded_by:
blocks_on: []
topic: a2a-protocol
title: "A2A moves to the official SDK, with Pax reachable through its sidecar"
related:
  - docs/decisions/2026-11-27-pydantic-ai-fleet-adoption.md
---

# A2A: official SDK and the Pax sidecar

## Context

Mahavishnu carried the fleet's only A2A implementation: a disabled,
inbound-only, pre-0.3 hand-rolled server (`mahavishnu/a2a/server.py`) whose
`a2a.agents` registry had no consumer. The Pax harness had no A2A surface,
and penny-pax now owns a sidecar (`penny_pax/a2a/`, `python -m penny_pax a2a serve`) that wraps Pax's stock coding agent on `127.0.0.1:8695`.

## Decision

- **Adopt the reference SDK** (`a2a-sdk>=1.4.1`, the `a2a` dependency group) for
  both halves. It implements spec 1.0 with 0.3 compatibility and ships the
  server and client in one package (chosen over fasta2a, which is server-only
  and was donated to Datalayer after Pydantic AI 2 removed `agent.to_a2a()`).
- **Inbound server:** `build_a2a_router` builds the agent card from
  `a2a.card` and mounts the SDK's JSON-RPC routes (`message/send`,
  `message/stream`, `tasks/get`, `tasks/cancel`, `tasks/resubscribe`) plus the
  public card at `/.well-known/agent-card.json`. Tasks are dispatched through
  the existing `execute_fn` (the first available worker), stored in the SDK's
  in-memory task store, and bounded by `a2a.task_timeout_seconds`. Push
  notification configs use the SDK's in-memory store + sender with a
  loopback-or-public URL validator; the shipped card advertises
  `pushNotifications`. The bearer middleware stays as pure ASGI with
  constant-time comparison; the card is public per spec. `a2a.base_url`
  (default `http://localhost:8680`) sets the interface URL advertised on the
  card.
- **Outbound client:** `mahavishnu/a2a/client.py::A2AClient` resolves the
  remote agent card (`A2ACardResolver`), sends `message/send`, and returns
  `A2AResult(agent, task_id, context_id, state, text)`. Its bearer token comes
  from the entry's `api_key_env`. Unknown names raise `MHV-310`
  (`A2A_AGENT_NOT_FOUND`); unreachable agents, failed tasks and failed streams
  raise `MHV-311` (`A2A_AGENT_ERROR`).
- **Operator surface:** `mahavishnu a2a agents` lists the registry and
  `mahavishnu a2a send <agent> <prompt> [--context-id] [--timeout]` sends a
  task. The shipped `a2a.agents` entry `pax` points at the sidecar
  (`http://127.0.0.1:8695`, `api_key_env: PAX_A2A_TOKEN`).
- **Enabled live (2026-12-26):** the shipped `settings/mahavishnu.yaml` sets
  `a2a.enabled: true` on the loopback MCP listener with `require_auth: false`
  (global auth is off, so no shared secret exists). The model default for
  `a2a.enabled` remains `false`. The sidecar runs under launchd as
  `com.bodai.penny-pax-a2a` on `127.0.0.1:8695` with a `PAX_A2A_TOKEN` bearer
  token; `mahavishnu a2a send pax "..."` was verified end-to-end.
- **Untouched:** MCP and ACP surfaces and the sidecar's own protocol surface.

## Status

Active — 2026-12-25. Implemented in `mahavishnu/a2a/server.py`,
`mahavishnu/a2a/client.py`, `mahavishnu/cli/a2a_cli.py`; tests in
`tests/unit/a2a/` and `tests/unit/cli/test_a2a_cli.py`.
