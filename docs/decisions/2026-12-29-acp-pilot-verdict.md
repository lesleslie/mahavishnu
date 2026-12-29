---
status: active
role: canonical
kind: decision
date: 2026-12-29
last_reviewed: 2026-12-29
superseded_by:
blocks_on: []
topic: acp-surface
title: "Phase Q ACP pilot: the harness ACP shell works; the fleet's server fails at initialize"
related:
  - docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md
  - docs/decisions/2026-12-19-pydantic-ai-pax-only-focus.md
  - docs/decisions/2026-12-06-pydantic-ai-posture.md
  - docs/decisions/2026-12-25-a2a-sdk-and-pax-sidecar.md
---

# Phase Q ACP pilot: the harness ACP shell works; the fleet's server fails at initialize

## Context

Phase Q of `docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md`
(§4.15) asks whether the fleet should invest in ACP at all, and whose wire it
should use. §4.15 established that `mahavishnu/acp/` is **not** ACP v1 on the
wire (it rejects Zed's first three messages, cannot cancel a prompt, and its
EventBridge synthesizer is unwired), while `pydantic-ai-harness`'s
`experimental/acp` is built on the official `agent-client-protocol` SDK.

The Phase Q pilot (~30 minutes, no fleet code changes) ran:

- the **positive arm** — a throwaway script outside every repo building a
  minimal Pydantic AI `Agent` and serving it with
  `pydantic_ai_harness.experimental.acp.run_acp_stdio_sync(agent, session_config=...)`, wiring one fleet MCP tool through `session_config`;
- the **control arm** — the fleet's own `mahavishnu acp serve`, sent Zed's
  `initialize` frame;
- an **evaluation of Pax's own ACP entry point** (`pax acp`) as the forward
  candidate under the Pax-only focus (`2026-12-19-pydantic-ai-pax-only-focus.md`).

## Decision — verdict: outcome 1

*Pilot works, fleet arm fails at `initialize`.*

Adopt pydantic-ai-harness's ACP module (`run_acp_stdio_sync` /
`ACPSessionConfig`) as the editor-facing shell; port the fleet's bearer gate,
error table, input hardening, concurrency cap and OTel session span into it;
re-home the EventBridge synthesizer as a `tool_presenter`/event bridge; retire
the bespoke dispatcher and its non-spec wire models. Phase P's dispatcher work
is expected to be discarded when the shell is replaced (§ Phase P).

**Re-open trigger:** re-open the moment a real client (Zed or Toad) is
configured for the fleet. Until then pydantic-ai's ACP module stays **DEFER** —
it is the sole remaining experimental capability upstream and may be removed
without deprecation — and no `acp` extra is added to `pyproject.toml` by this
record. Also re-open if upstream graduates ACP out of `experimental` (the import
path and pin change) or removes it.

## Evidence

### Environment

All pilot artefacts live in `/tmp/phase-q-acp/` (a scratch venv and scripts,
outside every repo, not committed).

- Scratch venv: Python 3.14.6; `agent-client-protocol==0.11.1`
  (`python -c "import acp; print(acp.PROTOCOL_VERSION)"` → `1`);
  `pydantic-ai==2.81.0`; `pydantic-ai-harness==0.81.0` — the harness version
  that resolves against the plan's `agent-client-protocol>=0.11,<0.12` pin.
  The installed Pax dev build ships harness `1.1.1.dev39` with
  `agent-client-protocol==1.2.0` (whose `acp` extra is
  `agent-client-protocol<1.3,>=1.2.0rc1`), so adopting means choosing a
  harness/SDK pair deliberately.
- Fleet MCP server healthy at `http://localhost:8680/mcp` (131 tools listed).
  The pilot wired exactly one tool:
  `MCPToolset("http://localhost:8680/mcp", id="mahavishnu").filtered(lambda _c, d: d.name == "mahavishnu_pool_health").prefixed("mcp__mahavishnu_")`
  → `mcp__mahavishnu__mahavishnu_pool_health` (`PrefixedToolset` joins with
  `_`, so the prefix ends in a single underscore).
- `session_config` returns `ACPSessionConfig(deps=None, toolsets=[fleet_toolset])`;
  `run_acp_stdio_sync` was given `session_store=InMemorySessionStore()` so
  `session/load` could be exercised.

### Positive arm — pydantic-ai harness over ACP v1 (headless)

The protocol was driven headlessly: the driver spawned the pilot agent and
spoke raw ACP JSON-RPC 2.0 frames (`initialize`, `session/new`,
`session/prompt`, `session/cancel`, `session/load`, and replies to
`session/request_permission`) over its stdio. Five cases, plus a real-model
run:

1. **Handshake.** `initialize` (protocolVersion 1) →
   `{"protocolVersion":1,"agentCapabilities":{"loadSession":true,"promptCapabilities":{},"mcpCapabilities":{},"sessionCapabilities":{"close":{}}},"agentInfo":{"name":"phase-q-pilot","version":"0.1.0"}}`.
   `session/new` (`cwd`, `mcpServers: []`) → `{"sessionId":"..."}`.
2. **Plain prompt — streams text.** `session/prompt` with `"plain"` produced a
   `session/update` `agent_message_chunk` carrying
   `"Hello from the Phase Q ACP pilot."` and a response with
   `"stopReason":"end_turn"`.
3. **Fleet tool invoked.** `session/prompt` with `"fleet"` produced
   `tool_call` (`title: "mcp__mahavishnu__mahavishnu_pool_health"`,
   `status: in_progress`), `tool_call_update` (`status: completed`, content =
   the fleet's real `mahavishnu_pool_health` body: `"status": "healthy"`,
   `"version": "0.42.0"`), then an `agent_message_chunk` starting
   `Fleet tool returned: {...}`; `stopReason: end_turn`.
4. **Approval honoured.** `session/prompt` with `"approve"` paused on a
   `session/request_permission` request:
   `toolCall: {"toolCallId":"call_approve_1","kind":"execute","title":"pilot_write_note","rawInput":{"text":"phase-q"}}`
   with the four options `allow_once` / `allow_always` / `reject_once` /
   `reject_always`. After the client replied
   `{"outcome":{"outcome":"selected","optionId":"allow_once"}}` the run
   continued: `tool_call_update` completed (`"note saved: phase-q"`), then
   text `"Approval honoured; the note tool said: note saved: phase-q"`;
   `stopReason: end_turn`.
5. **Cancel prompt.** `session/cancel` sent after the first chunk of a slow
   streaming turn; the `session/prompt` response was
   `{"stopReason":"cancelled"}` 0.009 s after the cancel notification.
6. **Session reopen.** `session/load` (`sessionId`, `cwd`, `mcpServers: []`)
   returned `{}` and replayed 11 `session/update` notifications
   (`user_message_chunk`, `agent_message_chunk`, `tool_call`,
   `tool_call_update`, …); a `session/prompt` after the load worked normally.

**Real model arm.** With `PILOT_MODEL=minimax` (OpenAI-compatible
`OpenAIChatModel("MiniMax-M4", provider=OpenAIProvider(base_url="https://api.minimax.io/v1", ...))`)
the prompt *"Call the tool mcp\_\_mahavishnu\_\_mahavishnu_pool_health, then reply
with the pool status it returned."* streamed `agent_thought_chunk` and
`agent_message_chunk` updates, emitted `tool_call` / `tool_call_update` for
`mcp__mahavishnu__mahavishnu_pool_health`, and returned a text answer
reporting `healthy` and the three running pools; `stopReason: end_turn`,
`usage.totalTokens: 4215`. Transcripts:
`/tmp/phase-q-acp/pilot-transcript.jsonl` (fixture) and
`/tmp/phase-q-acp/pilot-real-transcript.jsonl` (MiniMax).

### Control arm — fleet `mahavishnu acp serve` rejects Zed's `initialize`

Server: `PYTHONPATH=<worktree> .venv/bin/python -m mahavishnu acp serve --bearer-token <scratch token>`, cwd = repo worktree, with
`MAHAVISHNU_ACP_STUB_EXECUTE_FN=1` (outside a repo the default `execute_fn`
fails to construct `MahavishnuApp` for want of `settings/ecosystem.yaml`).
Frame sent:

```json
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":1,"clientCapabilities":{"fs":{"readTextFile":true,"writeTextFile":true},"terminal":true},"clientInfo":{"name":"Zed","version":"0.214.5"}}}
```

Reply, verbatim:

```json
{"jsonrpc": "2.0", "id": 1, "error": {"code": -32602, "message": "invalid initialize params: 2 validation errors for InitializeRequest\nprotocolVersion\n  Input should be a valid string [type=string_type, input_value=1, input_type=int]\n    For further information visit https://errors.pydantic.dev/2.14/v/string_type\nclientCapabilities\n  Extra inputs are not permitted [type=extra_forbidden, input_value={'fs': {'readTextFile': T...True}, 'terminal': True}, input_type=dict]\n    For further information visit https://errors.pydantic.dev/2.14/v/extra_forbidden", "data": null}}
```

This confirms §4.15.1: the fleet's own ACP server is not ACP v1 and fails at
`initialize` with `-32602`.

### Pax's own ACP entry point (`pax acp`) — suitable shell, not a drop-in for the fleet's MCP path

Installed Pax: `pax 1.1.1.dev39+57814cd773`; implementation
`pydantic_ai_pax/cli/acp.py` (977 lines) on
`pydantic_ai_harness.experimental.acp` and `agent-client-protocol` 1.2.0;
docs "Serving it over ACP" at `_docs/reference.md:5961-6039`.

- **Wire: it is real ACP v1/v2.** It negotiates ACP v1 or v2 on one endpoint
  (`AgentProtocolRouter`). A live headless probe (`initialize` +
  `session/new`) returned
  `{"protocolVersion":1,"agentCapabilities":{"loadSession":false,"promptCapabilities":{"embeddedContext":true},"mcpCapabilities":{},"sessionCapabilities":{"close":{}}},"agentInfo":{"name":"pax","version":"1.1.1.dev39+57814cd773"}}`
  and a `sessionId` with a `model` config option listing the saved models.
- **What it serves:** Pax's coding agent with its plugins (`coder`,
  `repo_context`, `compaction`, builtin `mcp`, drop-ins); file writes, shell
  and IPython execution ask the client via `session/request_permission`; each
  session's tools are rooted at the client's `cwd` with the saved folder trust;
  sessions are **not saved** (no `session_store`, `loadSession: false`) so
  `session/load` is unsupported; `acp.sub_agents` is off by default.
- **Why it is not a drop-in for the fleet's MCP/orchestration path today:**
  - MCP servers the ACP **client** offers in `session/new` (`mcpServers`) are
    not connected — `_docs/reference.md:6026`; `cli/acp.py:521-526` prints
    `"The MCP servers the client offered are not connected: <names>"` to
    stderr. An editor cannot hand `pax acp` the fleet's `mcp__mahavishnu__*`
    tools over ACP's standard MCP channel.
  - Pax's own builtin `mcp` plugin (`config/builtins.py:37`, loaded per
    session by `SessionPlugins` at `cli/acp.py:611-634`) reads
    `~/.config/pydantic-ai-pax/mcp.json` and trusted project `.mcp.json`
    files (mahavishnu's `.mcp.json` is in Pax's `trusted_projects`), so a
    Pax-configured `mahavishnu` MCP server is reachable — but as Pax's
    on-demand capability (`mcp_<name>`), not as the fleet's
    `mcp__mahavishnu__*` tool namespace, and only where Pax's own config
    trusts the server and folder.
  - It serves Pax's agent, not Mahavishnu's orchestration entry points; a
    fleet-owned shell still needs a `session_config` that wires fleet toolsets
    (as the pilot script did: `ACPSessionConfig(toolsets=[...])`).
- **What it does show:** the harness module the verdict adopts is already
  production-wired behind a real product entry point (v1+v2 router, Terminal
  Auth, per-session plugin config, permission policy) — this supports adopting
  that module rather than building a new bespoke shell.
- **Probe caveats (environment, not ACP wire defects):** against the operator's
  live Pax settings the installed Pax dev build refuses to start on
  `theme: Unknown theme: penny` (the `penny` theme from
  `2026-12-28-penny-theme-palette.md` is not known to this build) and rejects
  its drop-in plugins (`minimax`, `penny`, …) as "not as you approved it". The
  probe copied `config.db` to `/tmp/phase-q-acp/config.db` and patched
  `display.theme` to `default`; `initialize` and `session/new` then succeeded,
  and `session/prompt` returned `-32603 Unknown model: minimax:DeepSeek-Flash`
  because the `minimax` provider plugin could not load. **`pax acp`'s prompt
  path was therefore not exercised end-to-end.**

### Not exercised

- **No GUI ACP client.** Zed is not installed (`which zed` is empty,
  `/Applications/Zed.app` is absent). `toad` 0.6.20 is installed (`toad acp` is
  an ACP client command) but its TUI was not driven. All five cases above were
  exercised by driving the agent's stdio with raw ACP JSON-RPC frames, not
  through an editor.
- `pax acp`'s prompt/tool path (blocked by the plugin approval / model provider
  mismatch above).
- Client-offered MCP servers in `session/new` (the pilot sent `mcpServers: []`;
  the fleet toolset was wired in `session_config`).
- Remote ACP/HTTP, durable `session/load` persistence beyond
  `InMemorySessionStore`, and any fleet code change: none made.

## Consequences

- Under outcome 1, Phase P's bespoke ACP dispatcher work is expected to be
  discarded when the shell is replaced (§ Phase P).
- Adopting the harness module adds `pydantic-ai-harness[acp]` and transitively
  `agent-client-protocol` to `pyproject.toml`; nothing is declared there today.
  The pin depends on the harness version chosen (`<0.12,>=0.11` for harness
  0.81.0; `<1.3,>=1.2.0rc1` for harness 1.1.x).
- Until a real client is configured for the fleet, the module stays DEFER and
  the `acp` extra is not added.

## Status

Active — 2026-12-29. Verdict recorded from the Phase Q pilot of
`docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md`; no fleet
code changed in this commit.
