---
status: draft
role: canonical
kind: decision
date: 2026-12-27
last_reviewed: 2026-12-27
superseded_by:
blocks_on: []
topic: llm-routing
title: "Native gateway launchd, token, and harness configuration proposal"
related:
  - docs/plans/2026-11-28-native-llm-routing-service-implementation.md
---

# Native gateway launchd, token, and harness configuration proposal

## Context

Plan #9 Tasks 20–23 landed the native Oneiric gateway on local main and
verified it in an isolated acceptance run:

- the gateway listens on `127.0.0.1:8473` (`oneiric gateway serve`);
- `/anthropic` and `/v1` surfaces are implemented;
- static bearer auth reads `ONEIRIC_GATEWAY_TOKEN` from the environment or
  `~/.config/secrets.env`;
- the Task 23 acceptance run returned `pong` through Pax
  (`openai-chat:DeepSeek-Flash`) and through the direct-provider rollback.

It is **not installed or running persistently**. No `ai.bodai.gateway`
LaunchAgent exists, no `ONEIRIC_GATEWAY_TOKEN` is in the operator credential
store, and no personal harness configuration was modified. This proposal is
for operator review only; nothing here has been applied.

## Proposed token and configuration

1. Add one generated secret to `~/.config/secrets.env` (keep file mode `0600`),
   using a 32+ byte random value under `ONEIRIC_GATEWAY_TOKEN`. The gateway
   auth module reads this file directly when the variable is not exported;
   the token should not be placed in the plist.

2. Install a per-user LaunchAgent with label `ai.bodai.gateway` at
   `~/Library/LaunchAgents/ai.bodai.gateway.plist`.

3. Proposed command:

   ```text
   /Users/les/Projects/oneiric/.venv/bin/oneiric gateway serve \
     --host 127.0.0.1 --port 8473
   ```

   `WorkingDirectory`: `/Users/les/Projects/oneiric`.

   For local-main testing before the next Oneiric release, either use a
   staging editable install or set `PYTHONPATH=/Users/les/Projects/oneiric`
   in the plist; after the release, remove the source override.

4. Environment: `HOME`, `LANG=en_US.UTF-8`, `PYTHONUNBUFFERED=1`, `PATH` with
   the Oneiric venv first, and `PYTHONPATH=/Users/les/Projects/oneiric` only
   for the pre-release local-main run.

5. Standard log paths:
   `~/.local/state/oneiric/logs/gateway.log` and `gateway.err.log` (create
   the directory before loading the plist).

6. `RunAtLoad = true`; `KeepAlive` with `SuccessfulExit = false` and
   `Crashed = true`; `ThrottleInterval = 30`; `ProcessType = Standard`.

### Provider credential under launchd — operator choice needed

The gateway resolves provider credentials in `oneiric.routing.resolver` by
reading the provider's `api_key_env` from the **process environment**
(`MINIMAX_API_KEY` for `minimax-openai`/`minimax-anthropic`). Unlike the
gateway token, it does not read `~/.config/secrets.env` itself.

Choose one:

- **A (recommended):** add a small launch wrapper that parses
  `~/.config/secrets.env` (never echoes it), exports the needed provider key
  into the process environment, and then `exec`s the gateway command; or
- **B:** put `MINIMAX_API_KEY` directly in the plist's
  `EnvironmentVariables` (simplest, but secret material then lives in the
  LaunchAgent plist); or
- **C:** defer persistence until a Oneiric release teaches the gateway an
  environment-file loader, and keep running the gateway manually for ad-hoc
  acceptance.

### Harness cutover proposal (not applied)

When the operator wants the persistent cutover:

- Pax launch directory `.env` / launcher env:
  `OPENAI_BASE_URL=http://127.0.0.1:8473/v1`,
  `OPENAI_API_KEY=<ONEIRIC_GATEWAY_TOKEN>`;
- transitional Claude Code `~/.claude/settings.json` env:
  `ANTHROPIC_BASE_URL=http://127.0.0.1:8473/anthropic`,
  `ANTHROPIC_AUTH_TOKEN=<ONEIRIC_GATEWAY_TOKEN>`;
- rollback is the one-line base-URL change back to the direct provider
  (`https://api.minimax.io/v1` for OpenAI surface; `https://api.minimax.io/anthropic`
  for Anthropic surface), restoring the direct-provider profile.

The harness descriptor tests already cover both the gateway URLs and the
direct-provider rollback URL.

## Verification after operator approval

1. `plutil -lint ~/Library/LaunchAgents/ai.bodai.gateway.plist`.
2. `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/ai.bodai.gateway.plist`.
3. `curl -fsS http://127.0.0.1:8473/health` and confirm 401 without a bearer
   token and 200 with `Authorization: Bearer <ONEIRIC_GATEWAY_TOKEN>`.
4. Run one fresh-worktree Pax request through the gateway and confirm the
   correlation with the gateway routing log/record; then verify the
   direct-provider rollback profile still answers.
5. Rollback: `launchctl bootout gui/$(id -u) ai.bodai.gateway` and restore
   the prior harness settings file from its backup.

## Status

**Proposed — not installed.** Requires operator approval for the token,
launchd plist installation, provider-key delivery choice (A/B/C), and any
personal harness configuration changes.
