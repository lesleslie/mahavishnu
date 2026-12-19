# LLM routing — Bifrost + oneiric

Every Bodai LLM call site routes through the oneiric
[`BifrostLLMRouter`][oneiric-router], which is a thin URL-rewriter
sitting in front of the local Bifrost gateway at
`http://127.0.0.1:8471/v1` (the OpenAI-compatible endpoint).
Anthropic-compatible calls route to `/anthropic`. The router is
the single source of truth for the gateway URL, the auth env var,
and the per-route enable flags.

This page documents the wiring so anyone changing an LLM call
site can do it without rediscovering the contract.

## The one-liner

```python
from oneiric.adapters.llm.bifrost import get_router, LLMProvider

base_url = get_router().resolve(LLMProvider.OPENAI)  # → "http://127.0.0.1:8471/v1"
anthropic_url = get_router().resolve(
    LLMProvider.ANTHROPIC
)  # → "http://127.0.0.1:8471/anthropic"
```

`resolve()` returns `str(settings.base_url)` (or the
anthropic_base_url) when the router is enabled and the matching
route is in `settings.routes`. It returns `None` when disabled —
the caller surfaces a clear `RuntimeError` rather than blocking
on a misconfigured gateway.

## Operator configuration

| Env var (oneiric) | Effect |
|---|---|
| `ONEIRIC_BIFROST_ENABLED=true` | Master switch (default: false → all resolve() calls return None → fall back to direct cloud) |
| `ONEIRIC_BIFROST_ROUTES=qwen_route` | Comma-separated set: `claude_route`, `qwen_route`. OPENAI maps to `qwen_route`; ANTHROPIC maps to `claude_route`. |
| `ONEIRIC_BIFROST_BASE_URL=http://127.0.0.1:8471/v1` | Override the default gateway URL (the default already includes `/v1` since oneiric 0.32.1) |
| `ONEIRIC_BIFROST_ANTHROPIC_BASE_URL=http://127.0.0.1:8471/anthropic` | Override the anthropic endpoint |
| `ONEIRIC_BIFROST_AUTH_TOKEN=…` | Bearer token for the gateway (the env-var **name** is the secret; the value is logged only at DEBUG) |
| `BIFROST_ALLOW_REMOTE=1` | Opt-in to non-loopback URLs (blocks AWS/GCP/Azure IMDS + RFC1918 even when set) |

The legacy `MAHAVISHNU_BIFROST__*` prefix is still accepted (with
a `DeprecationWarning` + structured `legacy_env_prefix_in_use` log
line); the canonical prefix is `ONEIRIC_BIFROST_`.

## Call sites (4 in-scope repos)

### mahavishnu

| File | Provider | What it does |
|---|---|---|
| `mahavishnu/terminal/manager.py:66` | Anthropic | Injects `ANTHROPIC_BASE_URL=<gateway>/anthropic` into spawned `terminal-claude` workers |
| `mahavishnu/workers/cloud_worker.py:93` | OpenAI | Resolves the base URL for the MiniMax OpenAI-compatible worker (replaces the legacy `BifrostClient` literal) |
| `mahavishnu/core/health.py:1314, 1334, 1337` | n/a | `_probe_bifrost_state` + `_probe_local_provider_state` — read `get_router()._settings.{base_url, local_provider_enabled, local_provider_url}` |

The `OPENAI_BASE_URL` injection for `terminal-qwen` / `terminal-codex` workers
was removed with those registry rows in the row review of 2026-12-15; no
terminal worker takes the OpenAI route now.

### session-buddy

| File | Provider | What it does |
|---|---|---|
| `session_buddy/llm_providers.py:524` | OpenAI | Resolves the OpenAI base URL for the `LLMManager._build_chain()` provider list (minimax + llama_server fallback) |
| `session_buddy/memory/entity_extractor.py:147` | OpenAI | Resolves the base URL for the entity-extraction LLM call (AsyncOpenAI client) |
| `session_buddy/worker.py:127` | OpenAI | `_resolve_bifrost_base_url()` helper used by `LLMBackend.execute` |

### crackerjack

| File | Provider | What it does |
|---|---|---|
| `crackerjack/adapters/ai/unified.py:68` | OpenAI | Resolves the base URL for `FallbackChainCodeFixer._build_llm_settings()` (minimax + llama_server fallback) |

### oneiric

The `mcp_common/llm/` package no longer exists — it moved to
`oneiric/adapters/llm/`.

| File | Provider | What it does |
|---|---|---|
| `oneiric/adapters/llm/provider.py:46, 137, 146` | config-driven | `OpenAICompatibleProvider` reads `config.base_url` from the `ProviderConfig` that `LLMSettings.providers["minimax"]` resolves to (which is itself populated by the 3 consumer repos above) |

The `LLMSettings` model in `oneiric/adapters/llm/config.py:158` defines
`bifrost` as a reserved key in its YAML schema (`config.py:190-196`) — this is
metadata about what config keys are recognized, not a runtime call site.

## Opt-in Pax workers

An explicitly selected `terminal-pax` worker without a model classifies the
prompt and reads the Oneiric routing catalogue. The automatic route currently
uses the Pax MiniMax plugin (`minimax:<model>`), over the `minimax-openai`
provider. Enable that plugin in the worker's Pax profile and provide
`MINIMAX_API_KEY` in the service and worker environments. A custom
`MINIMAX_BASE_URL` must agree with the Oneiric provider URL. Unusable or
incompatible routes fail before launch; the worker never falls back to Pax's
saved default model. An explicitly supplied model still takes precedence.

Shepherd remains the default. To provision an opt-in Pax worker, initialise
an isolated, operator-owned Pax profile and set `MAHAVISHNU_PAX_DATABASE`
in the service environment to its absolute database path, plus
`MAHAVISHNU_PAX_HOME` to the profile root. The database must sit inside that
root, and the worker runs under it as its `XDG_CONFIG_HOME`: `--database` alone
moves the settings database and the drop-in plugins folder beside it, but the
MCP server mounts and the logs still come from the operator's Pax folder. Use
Pax 0.81.0 or a version verified against the same headless hook contract:

```
$MAHAVISHNU_PAX_HOME/                     <- XDG_CONFIG_HOME for the worker
├── pydantic-ai-pax/                      <- Pax's own config dir
│   ├── config.db                         <- MAHAVISHNU_PAX_DATABASE
│   ├── plugins/                          <- drop-in plugins (db.parent/'plugins')
│   │   ├── mahavishnu_worker_policy.py
│   │   └── minimax.py
│   ├── mcp.json                          <- the profile's MCP servers
│   ├── mcp_logs/
│   └── sessions.db                       <- one transcript per worker run
```

The profile's `mcp.json` uses Pax's own `{"servers": {...}}` shape, not the
`.mcp.json` `mcpServers` shape, and Pax rejects the latter:

```json
{"servers": {"session-buddy": {"type": "http", "url": "http://localhost:8678/mcp"}}}
```

**The worker shares the operator's Session-Buddy.** There is one Session-Buddy
instance on the machine -- the operator's, on `:8678`, running profile `full`
against the operator's own store -- and the operator decided on 2026-12-18 that
the fleet worker uses it: full two-way memory sharing, so the worker reads *and*
writes the operator's reflections. A second, restricted instance cannot give
both directions: DuckDB takes an exclusive file lock, so only the operator's own
server can write the store. Sharing also means the worker reaches the operator's
Session-Buddy tool surface with the operator's authority unless the policy plugin
narrows it: `mahavishnu_worker_policy` installs a `ToolGuardrail` that permits
only `WORKER_SESSION_BUDDY_TOOLS` (memory search and analytics,
`store_reflection`, `extract_and_store_memory_tool`, and `record_fix_success`)
and raises `ToolBlocked` -- failing the run before the tool executes -- for every
other Session-Buddy tool, including the unprefixed generic ones. It recognises
Session-Buddy tools through the profile's `mcp.json` server prefixes and the
`session_buddy_` marker. (The tool count is not a context cost: Pax defers an MCP
server's tool schemas until the model loads the capability.)

A launch (both paths) reads the profile's `mcp.json` and is refused when a
server named `session-buddy`, or any server on port 8678, is not the
operator's endpoint, `http://localhost:8678/mcp` (`127.0.0.1`, `::1` and a
trailing slash are the same endpoint). So a mount on some other port or host
that nobody vetted is refused, and so is a Session-Buddy server with no URL or
an `mcp.json` that cannot be read. A profile with no Session-Buddy mount passes.

1. Copy `scripts/pax/mahavishnu_worker_policy.py` into the profile's `plugins/`
   folder. Put the trusted MiniMax provider plugin there too if using the
   automatic route. The worker refuses to launch without the policy plugin
   there, because a profile whose plugins folder is elsewhere would load no
   policy at all and fail open.
2. Set `run.permissions` to `read-only` in that database (`pydantic-ai-pax --database "$MAHAVISHNU_PAX_DATABASE" config set run.permissions read-only`).
3. Run the worker under its own OS isolation with only the required filesystem
   access and model egress. Pax permissions do not enforce either boundary.

The worker's profile needs a `workspace_trust` row for the repository it works
in: a worktree's trust scope resolves to the repository's main checkout, so one
row covers every worktree. Without it the repository's instruction files carry
no authority in the worker. Project MCP files stay untrusted in the fleet
profile, so a repository cannot choose the worker's MCP servers.

Both launch paths use `--minimal` and name the plugins the worker needs, so no
other enabled plugin joins it. They load `repo_context`, so the repository's
`AGENTS.md` and the operator's global instruction files are in the worker's
context, and `mcp`, so the profile's own MCP servers are on offer rather than
the operator's set. An unconfigured profile, a missing policy plugin, or a
non-read-only permission mode fails the launch. A tool denial fails the task
even if the model subsequently answers normally. The worker profile is not
installed or enabled automatically.

Two limits worth stating plainly. `run.permissions=read-only` covers the
filesystem, the shell and the code-mode cell; an MCP server's tools are outside
it, so a mounted server runs with the operator's authority -- Session-Buddy's
included, since the worker shares the operator's instance. The policy plugin
restricts which Session-Buddy tools the worker may call; it does not change the
server's own authority, so a server outside the profile check or a bypass of the
plugin would still run as the operator. And the durable launch path
(`mahavishnu_launch_worker`) has no working directory of its own, so
`repo_context` gives that worker the server's repository rather than the task's.

**The denial contract across Pax versions.** `TurnEnd` became a frozen dataclass in
Pax 0.82, so the policy plugin could no longer mark a finished turn failed: it
raised, the plugin loader reported the end-hook exception and carried on, and a
denied tool call was reported as a successful task. The plugin now fails the
turn either way -- by marking the event where Pax still lets it, and by raising
`SystemExit`, which the loader does not swallow, where it does not -- and
`tests/integration/workers/test_pax_worker_policy.py` passes against both
0.81.0 and 0.82.0. The plugin compiles on Python 3.9 and later, so the
interpreter the tool lands on does not decide whether the policy loads.

## Call site #10 — PiPool (model-agnostic agent bridge)

`mahavishnu/pools/pi_pool.py` is a per-task spawner against
`npx @earendil-works/pi-coding-agent`. Each `execute_task`
call runs one `npx ... pi <prompt>` subprocess and reaps it. The default
`pi_pool.npx_command` is `("npx", "-y", "@earendil-works/pi-coding-agent")` —
unpinned; pin a version by overriding
`MAHAVISHNU_PI_POOL__NPX_COMMAND` (e.g. `npx,-y,@earendil-works/pi-coding-agent@1.3.0`). The
agent is a third-party tool that reads the standard
`OPENAI_API_KEY` / `OPENAI_BASE_URL` /
`ANTHROPIC_API_KEY` / `ANTHROPIC_BASE_URL` env vars to call an
upstream. The pool's `env_allowlist` (see `pi_pool.py:_env_allowlist`
default) forwards these vars from the parent shell into the
per-task subprocess.

To route PiPool through Bifrost, the operator exports the standard
env vars pointed at the gateway:

```bash
export OPENAI_BASE_URL=http://127.0.0.1:8471/v1
export OPENAI_API_KEY=...                 # any non-empty value
```

The pi-coding-agent treats `OPENAI_BASE_URL` as its upstream; with
the gateway URL above, every prompt routes through Bifrost to the
configured MiniMax / Anthropic provider.

The `mahavishnu demo pool-pi` precondition check
(`_check_pool_pi_preconditions` in `cli/demo_cli.py`) fails fast
with a clear hint if no LLM credential is exported, so the
"subprocess starts, upstream returns 401" failure mode surfaces
as a visible error rather than a silent empty result.

## Local providers that bypass Bifrost

The `llama_server` provider (and any future local-only provider)
intentionally bypasses Bifrost. Its `base_url` is sourced from
the `LLAMA_SERVER_URL` env var (default `http://localhost:8081`).
No Bifrost routing is applied — the local server is the target.

```
crackerjack:  base_url = os.environ.get("LLAMA_SERVER_URL", "http://localhost:8081")
session-buddy: same pattern in LLMManager._build_chain()
```

The `audit_bifrost_callers.py` script maintains the
`LOCAL_PROVIDER_ALLOWLIST` that pins these URLs.

## `/health.bifrost.config` projection

The mahavishnu `/health` route exposes a public `bifrost` block
(the operator-visible Bifrost settings, with `auth_env` redacted
to avoid leaking the env-var name). The projection is sourced
from `oneiric.BifrostLLMSettings.model_dump()`, which excludes
every field in `_SENSITIVE_FIELDS = frozenset({"auth_env"})` by
default. This is a centralized Pydantic-level enforcement — the
three call sites that previously spelled out
`model_dump(exclude={"auth_env"})` explicitly were collapsed to
`model_dump()` in Phase 7.

```bash
$ mahavishnu config validate
Bifrost settings (settings.bifrost, auth_env redacted):
  enabled: False
  base_url: http://127.0.0.1:8471/v1
  anthropic_base_url: http://127.0.0.1:8471/anthropic
  …
```

## SSRF defense

`BifrostLLMSettings` validates the configured `base_url` /
`anthropic_base_url` / `local_provider_url` against a loopback +
IMDS denylist at construction time (the `_check_loopback_and_imds`
validator). Non-loopback URLs raise `ValueError` on settings load
unless `BIFROST_ALLOW_REMOTE=1` is set; even with the opt-in,
AWS/GCP/Azure IMDS IPs and RFC1918 ranges remain blocked. This
is the SSRF defense called out in REQ-BIFROST-016.

## Cross-repo audit

`scripts/audit_bifrost_callers.py` (this repo) walks the 4
in-scope repos and asserts that no LLM-client construction
hardcodes an upstream cloud URL. Run it as part of the merge
gate; a failure means a regression snuck a literal base URL
back into a call site.

## What about a future Phase 9 (if any)?

The plan is structurally complete after Phase 8. A hypothetical
Phase 9 would be:

- Removing the legacy `MAHAVISHNU_BIFROST__*` env-var prefix
  (post-1.0 deprecation window; per `feedback-no-backwards-compat-pre-1.0.md`,
  the deprecation window is not opened pre-1.0)
- Adding non-loopback URL redaction to `_SENSITIVE_FIELDS` for
  unauthenticated `/health` callers (the F-07 fix; pending
  oneiric-side model_dump support)
- Replacing the per-call `_resolve_bifrost_base_url()` helper in
  session-buddy with direct `get_router().resolve()` calls (cosmetic)

None of these block the plan's exit criteria.

[oneiric-router]: https://github.com/lesleslie/oneiric/blob/main/oneiric/adapters/llm/bifrost.py
