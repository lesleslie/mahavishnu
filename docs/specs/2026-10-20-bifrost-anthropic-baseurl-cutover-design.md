---
status: complete
role: superseded
kind: spec
date: 2026-10-20
last_reviewed: 2026-11-28
superseded_by: docs/decisions/2026-11-27-native-llm-routing-service.md
topic: bifrost-anthropic-baseurl-cutover
revision: v0.1
owner: platform-team
scope: the operational path from "Bifrost paused, Claude Code on direct MiniMax" to "Claude Code routed through Bifrost" and back, given the current macOS Gatekeeper blocker on `@maximhq/bifrost`'s native binary.
related:
  - docs/specs/2026-10-15-bifrost-gateway-wiring-design.md
  - docs/plans/2026-10-17-bifrost-oneiric-gateway-adapter.md
  - docs/plans/2026-10-19-bifrost-mcp-skills-aggregation.md
  - config/bifrost/README.md
  - mahavishnu/cli/bifrost_cli.py
  - scripts/audit_bifrost_callers.py
title: "Bifrost ↔ Claude Code ANTHROPIC_BASE_URL cutover — Spec v0.1"
---

# Bifrost ↔ Claude Code ANTHROPIC_BASE_URL cutover — Spec v0.1

> **Script surface retired 2026-10-22.** The standalone `scripts/bifrost-ctl`,
> `scripts/bifrost-toggle-claude-url`, `scripts/bifrost-toggle-qwen-url`,
> `scripts/bifrost-gateway.py`, `scripts/bifrost_anthropic_url_cutover_smoke.py`,
> `scripts/bifrost_qwen_url_cutover_smoke.py` and
> `scripts/verify_qwen_bifrost_gate.sh` were deleted in commit `473690142`
> ("feat(bifrost): retire the standalone scripts, complete CLI consolidation")
> and replaced by the `mahavishnu bifrost` CLI
> (`mahavishnu/cli/bifrost_cli.py`). The operator commands below are written
> against that CLI. `scripts/audit_bifrost_callers.py` and
> `scripts/bifrost_perf_compare.py` still exist.

> **Retired 2026-11-28.** The Bifrost gateway was shut down on 2026-11-27 and
> is no longer used by the fleet. The cutover this spec described — "Bifrost
> paused, Claude Code on direct MiniMax" — is now the **only** state, so the
> forward direction it planned is retired with the gateway. The recovery
> direction it protected is what happened: Claude Code was repointed at
> `https://api.minimax.io/anthropic` with its model slots restored, and the
> `x-bf-vk` / `x-bf-route` headers were dropped. The requirement that survives
> — a harness-facing module that writes the base URL and the three model slots
> — is re-homed into
> `docs/specs/2026-11-27-native-llm-routing-service-design.md`.

> **Config record retired 2026-12-05.** `config/bifrost/README.md` was deleted
> in commit `60b7ba010` ("refactor(redis): the fleet's Redis runs plain Redis
> under Homebrew, not a Bifrost-named job") — its `redis-stack-ctl` section
> was dead, and the rest of `config/bifrost/` goes with the gateway. The
> source-column anchors below point into that file's last state; read them at
> `git show 60b7ba010^:config/bifrost/README.md`.

> **TL;DR** — Today (2026-10-20) the Bifrost gateway on this Mac is **paused** because `@maximhq/bifrost`'s native binary is rejected by macOS Gatekeeper (`LC_VERSION_MIN_MACOSX sdk 10.4`, no `LC_BUILD_VERSION`). The cutover plumbing — `scripts/bifrost-ctl`, `scripts/bifrost-toggle-claude-url`, the LaunchAgent plist at `~/Library/LaunchAgents/ai.bifrost.gateway.plist`, and the config template at `config/bifrost/config.template.json` — is in place. Until the upstream `@maximhq/bifrost` ships a build that modern macOS accepts, the *plumbing exists* but the *gateway cannot bind* `127.0.0.1:8471`. Flipping `ANTHROPIC_BASE_URL` is therefore safe in one direction only: **toward Bifrost is a no-op** (the gateway is down, so Claude Code's first API call returns "connection refused" — Claude Code surfaces that to the user rather than silently falling back); the recovery direction back to direct is what we want to keep clean.

## 1. Outcome

After this spec lands:

1. The question *"is it safe to point Claude Code's `ANTHROPIC_BASE_URL` at Bifrost today?"* has a documented, runnable answer.
2. A runnable pre-flight exists that verifies the cutover *plumbing* without requiring the gateway to be live. Empty-PASS + zero FAILs = go; any FAIL = blocked, see logs. **The pre-flight is owned by `REQ-BIFROST-031` in `docs/plans/2026-10-21-bifrost-cli-consolidation.md`, not by this spec** — the standalone script this criterion originally named was deleted by the CLI consolidation, and the intended replacement was the harness-parameterised `mahavishnu bifrost smoke` command. That command never landed: `mahavishnu/bifrost/` has no `smoke.py` and `bifrost_cli.py` registers no `smoke` command (the consolidation plan records this as still outstanding at `:61-66`). This criterion is unmet by design rather than by oversight.
3. The forward path is phased. Even after the gateway comes back, three stop-points separate "ready" from "Claude Code routed through it."

## 2. Current-state audit (2026-10-20)

| Component | State today | Source |
|---|---|---|
| Bifrost gateway runtime | **paused** (no listener on `:8471`) | `config/bifrost/README.md:7-13` |
| LaunchAgent plist | present in `~/Library/LaunchAgents/ai.bifrost.gateway.plist`, booted out 2026-06-26 | `config/bifrost/README.md:17` |
| Config store | `~/.config/bifrost/config.{json,db}` | `mahavishnu/bifrost/paths.py` |
| Mahavishnu LLM callers | direct to `https://api.minimax.io/{v1,anthropic}` | `CLAUDE.md` § "LLM Provider Configuration" |
| Claude Code (host) | direct to `https://api.minimax.io/anthropic` via `minimax-coding-plan-mcp` MCP server | `CLAUDE.md` § "Tool Preferences" |
| `mahavishnu bifrost start` | ready; the transport runs (the Gatekeeper blocker of 2026-10-20 is resolved) | `mahavishnu/bifrost/lifecycle.py` |
| `mahavishnu bifrost cc-url bifrost` | ready; would mutate `~/.claude/settings.json` if invoked | `mahavishnu/bifrost/toggles.py` |
| Routing rules in config | 6 rules (anthropic-native, think, long-context, web-search, background, classify) | `config/bifrost/config.template.json:16-147` |
| Provider model set | `MiniMax-M3` primary, `MiniMax-M3.1-Flash` fallback, `qwen3-8b-q4_k_m` local | `config/bifrost/config.template.json:169-268`, `settings/models.yaml:29-56` |
| `audit_bifrost_callers.py` | ready; exits 0 today (every LLM caller is oneiric-routed or local-allowlisted per the v1.5 spec) | `scripts/audit_bifrost_callers.py` |
| Qwen routing gate | superseded by `mahavishnu bifrost verify-gate` | `mahavishnu/cli/bifrost_cli.py` |
| `TestRoutingCoverage` guard | green; the operator config names every `TaskCategory` (the in-code `DEFAULT_*_ROUTING` tables are the built-in fallback) | `tests/unit/test_task_router.py::TestRoutingCoverage` per `CLAUDE.md` |

## 3. Today's safety answer

**Yes — pointing Claude Code's `ANTHROPIC_BASE_URL` at Bifrost today cannot disable Claude Code's LLM access.** Reasoning:

- The gateway is paused. `127.0.0.1:8471` doesn't accept connections.
- `ANTHROPIC_BASE_URL` is read by Claude Code **once at session start**. With the URL pointed at a non-listening port, Claude Code's first API call will return `Connection refused` from the OS — Claude Code surfaces that to the user; it does **not** silently fall back to `https://api.anthropic.com`.
- `mahavishnu bifrost cc-url bifrost` saves the prior `ANTHROPIC_BASE_URL` (if any) to `~/.config/bifrost/claude-url-backup.txt` *before* overwriting `~/.claude/settings.json` (per `mahavishnu/bifrost/toggles.py`). Recovery is one command: `mahavishnu bifrost cc-url direct`.
- Restarting Claude Code *without* the env var restores the default Anthropic endpoint. There is no global, persistent loss of model access from this env var.

The one tool we'd run to convince ourselves was `python scripts/bifrost_anthropic_url_cutover_smoke.py`. It did not mutate `~/.claude/settings.json` — it dry-ran the toggle in both directions and reported the gateway port's bind state. **Retired 2026-10-22** — the script was deleted in `473690142` and no merged replacement shipped, so there is no runnable form today.

## 4. Reactivation gate (when `@maximhq/bifrost` becomes usable again)

To flip the gateway from paused to live on this Mac, ALL of these must hold:

1. **Upstream fix landed** — `@maximhq/bifrost` ships a native binary whose `LC_BUILD_VERSION` (or `LC_VERSION_MIN_MACOSX >= 11.0`) is acceptable to modern macOS Gatekeeper. Until this is true, every other gate below is moot.
2. **Optional ad-hoc codesign workaround** — if the upstream fix is delayed and the operator accepts the friction: `codesign --force --sign - ~/Library/Caches/bifrost/<version>/bin/bifrost-http-0` (per `config/bifrost/README.md:236`). Unblocks manual launches but does not survive `mahavishnu bifrost rebootstrap` (which re-extracts the cache).
3. **Ready file written** — `~/.local/state/mcp/ready/bifrost.ready` exists. The gateway wrapper writes this only after the port bind is confirmed (per `mahavishnu/bifrost/gateway.py:492` `wait_for_ready`; the ready path is `mahavishnu/bifrost/paths.py:55-59`).
4. **Port bound** — `lsof -tiTCP:8471 -sTCP:LISTEN` returns a PID.
5. **Health endpoint live** — `curl -fsS http://127.0.0.1:8471/health` returns `{"status":"ok",...}` JSON. The v1.5 spec records `{"components":{"db_pings":"ok"},"status":"ok"}` from 2026-10-15.
6. **`bifrost.log` structurally sane** — emits JSON lines. The launcher wraps with `stdbuf -oL -eL` (per `mahavishnu/bifrost/gateway.py`); macOS without `coreutils` falls back to block-buffered output. The e2e tests already absorb the 15s window per `docs/specs/2026-10-15-bifrost-gateway-wiring-design.md:518`.

When all six hold, `mahavishnu bifrost start` brings the gateway up and (after the ready file is written, within a 60s window) calls `mahavishnu bifrost cc-url bifrost` to flip CC's base URL. Restart Claude Code for the new URL to take effect.

## 5. Forward cutover phases (after Bifrost is live)

Three independent stop-points. Each failure rolls back without disturbing the next.

### Phase A — pre-flight (no env change)

- Run `python scripts/bifrost_anthropic_url_cutover_smoke.py` → exit 0, zero FAILs. **Retired 2026-10-22** — the script was deleted in `473690142`; the intended `mahavishnu bifrost smoke` replacement never landed.
- Run `python scripts/audit_bifrost_callers.py` → exit 0.
- Confirm `MINIMAX_API_KEY` is exported per `feedback-credentials-source-secrets-env`.

### Phase B — sandboxed Claude Code pilot

- `mahavishnu bifrost cc-url bifrost` to flip CC's URL.
- Launch a fresh Claude Code instance inside `/tmp/claude-bifrost-smoke/` (a scratch cwd, no real work).
- Run three task types:
  1. Single file `Read` against a real file in the scratch dir.
  2. A small `Edit` followed by a `Bash` invocation.
  3. A single-tool subagent dispatch via `mcp__mahavishnu__dispatch_to_pool` with `caller_kind=claude_code`.
- Watch for: tool-dispatch latency spikes (>3× direct), tool-result truncation, hang-on-first-tool. Any of these = roll back (see §6).
- Confirm `caller_id` lines appear in `~/.local/state/mcp/logs/bifrost.log` via `grep '"caller_id":"claude-code"'`.

### Phase C — production CC over Bifrost (only if Phase B passes)

- `mahavishnu bifrost rebootstrap` to refresh `~/.config/bifrost/config.db` against the latest `config/bifrost/config.template.json`.
- Re-run the Phase A smoke (`rebootstrap` resets routing rules; per `config/bifrost/README.md:154-160`, after `config_store` is enabled, edits to `config.json` no longer take effect).
- Promote CC out of `/tmp` and back to real work.

Each Phase is independent. Do not collapse them.

## 5a. Qwen CLI cutover

Shape mirrors the CC cutover. Same three-phase structure (pre-flight, sandboxed Qwen pilot, production), same gate discipline.

**Toggle helper**: `mahavishnu bifrost qwen-url bifrost` writes `env.OPENAI_BASE_URL=http://127.0.0.1:8471/v1` into `~/.qwen/settings.json` (per-tool backup at `~/.config/bifrost/qwen-url-backup.txt`). Qwen reads its env vars at session start; restart any running Qwen CLI for the change to take effect.

**Default env-var name**: `OPENAI_BASE_URL` (per the v1.5 spec's `qwen_env_var` field). Override via `--env-var` or `BIFROST_QWEN_ENV_VAR`.

**Smoke**: `python scripts/bifrost_qwen_url_cutover_smoke.py` — mirrored the CC smoke shape, with `~/.qwen/settings.json` as the target. **Retired 2026-10-22** — deleted in `473690142` along with its CC counterpart; no merged replacement shipped.

**Verification gate**: this is where the v1.5 spec's `route_qwen_code: false` default lands. The shipped flag stays `false` until `test_qwen_actual_dispatch_emits_caller_id` passes. For an ad-hoc Qwen CLI dispatch, run `mahavishnu bifrost verify-gate` (a real Qwen spawn through `mahavishnu pool route --worker-type terminal-qwen`); the operator action flips `route_qwen_code: false → true` only once that gate passes.

Per-vendor independence: flipping Qwen does not affect CC and vice versa. Each toggle has its own backup file (`claude-url-backup.txt` vs `qwen-url-backup.txt`).

## 5b. Codex CLI cutover — deferred

`~/.codex/config.toml` (4880 bytes, last edited 2026-09-13) has **no `base_url` knob**. Routing Codex through Bifrost would require either:

- An undocumented Codex env var (`OPENAI_BASE_URL`, `CODEX_API_BASE`, …) — needs an empirical probe against the CLI binary.
- Modifying the `model` field — needs research into Codex's `provider/model` override format.
- Adding a new TOML key Codex doesn't currently understand — won't work.

Until that's explored, no Codex toggle helper ships in this round. Codex remains on its direct-to-ChatGPT.app config; the `terminal-codex` Mahavishnu worker (also reverted per `config/bifrost/README.md:97-98`) stays in its prior state. Future round: a Codex toggle is "implement if desired" per the operator's instruction.

## 5c. Performance comparison

`scripts/bifrost_perf_compare.py` A/B's one streaming chat completion across two base URLs and reports per-endpoint TTFT, total ms, completion tokens (rough), tokens/sec, and HTTP status. Aggregate stats: median across N runs.

**Workflow**:

1. Capture baseline: `python scripts/bifrost_perf_compare.py --label-a direct --base-a https://api.minimax.io/v1 --allow-remote-base --model MiniMax-M3 --runs 5 > perf-baseline.json`.
2. Flip CC's `ANTHROPIC_BASE_URL` onto Bifrost via `mahavishnu bifrost cc-url bifrost`; restart CC; wait a few minutes for cache warmup.
3. Capture Bifrost: `python scripts/bifrost_perf_compare.py --label-a bifrost --base-a http://127.0.0.1:8471/v1 --model MiniMax-M3 --runs 5 > perf-bifrost.json`.
4. Diff: `diff perf-baseline.json perf-bifrost.json` — focus on the `aggregate` block (median TTFT, total ms, tokens/sec).

**Credential-safety guard**: by default only loopback bases are accepted. To compare against a remote upstream (`api.minimax.io` etc.), the operator must pass `--allow-remote-base`; the script emits a clear `WARNING: sending API key to non-loopback endpoint(s)` on stderr. This prevents accidental credential exfiltration if the base URL is mistyped.

This is **not** a load test — single concurrency, ~64 max-tokens, simple prompt. For richer sweeps, run multiple `--prompt` invocations and aggregate the JSON files with `jq`.

## 6. Rollback (kill switch)

Three independent revert paths. Pick whichever is fastest:

**a) Via the toggle helper** (preserves backup):

```bash
mahavishnu bifrost cc-url direct
# Restores the saved ANTHROPIC_BASE_URL from ~/.config/bifrost/claude-url-backup.txt
# Then restart Claude Code
```

**b) Via `mahavishnu bifrost stop`** (also tears down the gateway):

```bash
mahavishnu bifrost stop
# Same direct action, then bootouts the launchd job and kill the listener
```

**c) By hand** (always works):

```bash
unset ANTHROPIC_BASE_URL          # if exported in the parent shell
# OR
$EDITOR ~/.claude/settings.json    # remove env.ANTHROPIC_BASE_URL
# Then restart Claude Code
```

**Kill-switch property**: every path ends with "restart Claude Code." Claude Code never silently falls back; the operator sees the URL state at session start and can intervene.

## 7. Integration Contract

**Triggered from**: operator command — `mahavishnu bifrost {start,stop,restart,rebootstrap}` or `mahavishnu bifrost cc-url {bifrost,direct,status}`.

**Returns to**: the gateway lifecycle (running or stopped) and the `~/.claude/settings.json:env.ANTHROPIC_BASE_URL` value.

**Demonstrable by**:

- `python scripts/bifrost_anthropic_url_cutover_smoke.py` → exit 0 + zero FAILs. **Retired 2026-10-22**: the script was deleted in `473690142` and the intended CLI replacement (`mahavishnu bifrost smoke`) never landed — the command does not exist.
- `python scripts/audit_bifrost_callers.py` → exit 0.
- `curl -fsS http://127.0.0.1:8471/health` (gateway up) → `{"status":"ok",...}`.
- `grep '"caller_id":"claude-code"' ~/.local/state/mcp/logs/bifrost.log | tail -1` returns a recent line within a Phase B pilot's run.

**Rollback signal**: any Phase B failure → invoke §6 path (a). Per `mcp-backend-wiring-discipline.md`, gateway `/health` returning non-200 in steady state is a degraded feed and propagates to `mahavishnu_health_feed_status{feed="bifrost",status="degraded"}`.

**Observability added**: the smoke script's per-check report lines are the dashboardable signal in this session. Long-term, the v1.5 spec's Phase E deliverable (`mahavishnu metrics bifrost`) becomes the live surface.

## 8. Related work not affected by this spec

- **In-repo LLM callers** (`mahavishnu/engines/agno_adapter_impl.py`, `mahavishnu/workers/cloud_worker.py`, `mahavishnu/workers/capabilities/_probes.py`) route through oneiric per the v1.5 spec / 2026-10-17 plan. They flow through Bifrost when `bifrost.enabled: true` (currently `false`). **None of this moves when Claude Code's own `ANTHROPIC_BASE_URL` flips** — host CC vs. spawned workers are independent surfaces per `docs/specs/2026-10-15-bifrost-gateway-wiring-design.md:39`.
- **`MAHAVISHNU_BIFROST__*` env-var back-compat shim** (planned) and the deleted **`BIFROST_BASE_URL` env var** (per the v1.5 spec, Phase F cleanup) are separate from CC's session-level `ANTHROPIC_BASE_URL`.
- **PiPool** env-allowlist strips `MAHAVISHNU_*` / `BIFROST_*` keys per `mahavishnu/pools/pi_pool.py` so Pi subprocesses cannot leak Bifrost creds — unaffected by CC's base URL.

## 9. References

- `docs/specs/2026-10-15-bifrost-gateway-wiring-design.md` — the upstream design spec (v1.5, Phase G)
- `docs/plans/2026-10-17-bifrost-oneiric-gateway-adapter.md` — the oneiric-router consolidation
- `config/bifrost/README.md` — canonical "current state: paused" record (`LC_VERSION_MIN_MACOSX sdk 10.4` Gatekeeper rejection)
- `mahavishnu bifrost` — the live CLI (install/start/stop/restart/rebootstrap/status/cc-url/qwen-url/policy/credential-source/verify-gate/complexity-report); it replaced the retired `scripts/bifrost-ctl` and friends (see the note at the top of this spec)
- `mahavishnu/bifrost/lifecycle.py` — gateway lifecycle, ready-file handling
- `mahavishnu/bifrost/gateway.py` — launcher resolving Oneiric secrets before spawning `@maximhq/bifrost`
- `mahavishnu/bifrost/toggles.py` — CC/Qwen URL rewriters (bifrost/direct/status + idempotent backup)
- `scripts/audit_bifrost_callers.py` — cross-repo caller audit (REQ-BIFROST-013)
- `mahavishnu/CLAUDE.md` § "Tool Preferences" — the Claude-Code-default direct-to-MiniMax contract
- `~/.claude/settings.json`, `~/.config/bifrost/config.{json,db}`, `~/.config/bifrost/claude-url-backup.txt` — runtime state files
- `feedback-bodai-push-is-user-controlled.md` — push is user-controlled; the operator runs `git push` from their shell
- `feedback-credentials-source-secrets-env.md` — credentials live in `~/.config/secrets.env`, sourced at use-time
