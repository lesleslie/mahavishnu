---
status: draft
role: canonical
kind: spec
date: 2026-12-20
last_reviewed: 2026-12-20
superseded_by:
blocks_on: []
topic: oneiric-runtime-registry
title: "Oneiric runtime registry, store writers, and truthful substrate feeds"
related:
  - docs/plans/2026-11-19-fleet-standardisation.md
  - docs/adr/017-oneiric-shared-persistence-substrate.md
review: []
---

# Oneiric runtime registry, store writers, and truthful substrate feeds

## 1. Intent and why

Four independent Bodai components — Mahavishnu, Akosha, Session-Buddy and
Crackerjack — boot-push runtime facts to Oneiric through the MCP tool
`oneiric_report_runtime`. None of those pushes has ever succeeded, and
none of Oneiric's four substrate feeds has ever been populated.

On 2026-12-20 the failure was traced to a four-gate chain that masks
itself, plus a payload mismatch:

1. **Transport.** All four callers POST raw JSON-RPC `tools/call` to
   `http://127.0.0.1:8681/mcp` without the MCP streamable-HTTP handshake
   (`initialize` → `notifications/initialized`, `Mcp-Session-Id`,
   `Accept: application/json, text/event-stream`). Oneiric returns 400.
2. **Auth.** `oneiric_report_runtime`
   (`oneiric/oneiric/mcp/server.py:759-848`) is decorated
   `@require_auth(permission=WRITE, allow_anonymous=False)`, but Oneiric
   ships `auth.enabled: false`, no providers, and no
   `BearerTokenMiddleware` (`server.py:1145`); `require_auth` therefore
   raises `AuthenticationRequiredError` (401) once the handshake is
   fixed. `mcp-common` ships only `AnthropicIdentityProvider`; no local
   token provider exists.
3. **Catalog.** `set_runtime_facts_async`
   (`oneiric/oneiric/mcp/adapter_registry.py:547`) raises `KeyError`
   unless the `domain:key:provider` entry already exists. Only
   `store_adapter_async` (`:299`) and `set_runtime_facts_async` write the
   registry; `register_builtin_adapters()`
   (`oneiric/oneiric/adapters/bootstrap.py:169`) registers into the
   in-memory `Resolver` only. `~/.oneiric/adapter_registry.json` does not
   exist, and `oneiric_list_adapters` reports 0 despite 59 builtin
   adapters (len(builtin_adapter_metadata()) on 2026-12-20; Bodai m#10984).
4. **Observability.** `oneiric_report_runtime` never calls
   `_record_feed_success(feeds["runtime_registry"])`, so the feed has no
   update path at all. Meanwhile `scripts/launch_mcp.py:_build_warm_feeds()`
   pre-labels all four feeds (`settings`, `context`, `progress`,
   `runtime_registry`) as success with `entities_count=0`, so `/health`
   reports `warming_up_empty_feed` regardless of whether anything was
   written, failed, or never had a producer.

Additional verified facts that shape the design:

- FastMCP **rejects unknown tool arguments**. Akosha and Mahavishnu send
  the five expected arguments plus an extra `envelope`; Crackerjack sends
  only the envelope as `arguments`; only Session-Buddy sends the exact
  five arguments, and its `domain/key/provider` (`session_buddy` /
  `__main__` / `__main__`) is not a meaningful identity.
- `mcp-common` **already ships `CommonMCPClient`**
  (`mcp_common/clients/common_mcp_client.py`), which performs the correct
  streamable-HTTP handshake via the MCP SDK and attaches
  `Authorization: Bearer <token>` when given a token. All four consumer
  repos already depend on `mcp-common>=0.36.0`.
- `BearerTokenMiddleware` does **not** reject anonymous requests; it
  passes them through and lets each tool's `allow_anonymous` decide.
  Because every other Oneiric tool passes
  `allow_anonymous=not auth_enabled`, enabling auth would force a token
  on all 16 tools — including reads used interactively.
- Builtin adapter metadata maps to `Candidate(domain="adapter", key=category, provider=provider)` (`oneiric/adapters/metadata.py:39-61`),
  so seeding builtins alone does **not** satisfy the consumer ids
  (`engine:*`, `agent:*`).
- The launchd health wrapper
  (`~/.local/state/mcp/scripts/launch_with_healthcheck.sh`) treats any
  HTTP response as "up", so making `/health` truthful (503 while
  degraded) will not cause restart loops.
- Oneiric's `auth:` YAML block is currently **stripped** from every
  settings source (`oneiric/core/_sources.py:strip_auth`; the live file
  is `~/.config/oneiric/local.yaml` and the committed file is
  `settings/oneiric.yaml`; `~/.oneiric/settings.yaml` is retired).
  `settings.auth` therefore always stays at its default and only
  `ONEIRIC_AUTH_*` env vars reach `OneiricMCPAuthConfig.from_env()`. The
  auth block in `~/.config/oneiric/local.yaml` is presently ignored.
- FastMCP's streamable-HTTP transport returns **HTTP 200** for
  `@require_auth` rejections; the failure is in the body (`isError: true`
  or a JSON-RPC `error` envelope). Existing tests
  (`tests/mcp/test_auth_integration.py`) pin this contract.
- The bucket `oneiric_read_*` tools also call `_record_feed_success`, so
  a single read would currently make a never-written bucket feed look
  populated/cycled.

## 2. Goals, non-goals, anti-goals

**Goals**

- All four components successfully report runtime facts to Oneiric over
  the public MCP surface with real credentials.
- Oneiric's adapter registry is populated and useful: builtin adapters
  are materialized, consumer reports are stored with provenance, and
  `oneiric_list_adapters` reflects them.
- `/health` is truthful: `runtime_registry` advances only when a report
  succeeds; the three caller-driven substrate buckets read as idle, not
  warming up; no success-at-zero prewarm remains.
- Auth is fail-closed and no longer in a half-state: the server refuses
  to start when a tool requires a principal and no auth provider is wired.
- The report path gets per-component identity with revocation, without
  breaking anonymous reads or existing clients of the read tools.

**Non-goals**

- No heartbeat/staleness policy for runtime facts (a follow-up; see
  §9).
- No change to the legacy `list_adapters` wire shape (Bodai m#4200).
- No producer is invented for `settings`, `context` or `progress`.
- No change to other components' MCP servers' auth.
- No edits to the Fleet Standardisation plan itself; this plan is
  standalone and references O2.

**Anti-goals**

- `stateless_http=True` or any server-side loosening that lets
  un-initialized `tools/call` POSTs through.
- Auto-provisioning a producer or fake data so a health feed goes green.
- A token scheme that requires the four components to share one static
  secret with no per-component attribution.

## 3. Constraints

- Use the public MCP/HTTP surface; consumers do not import Oneiric
  internals (Bodai m#4200).
- The runtime push destination stays the fixed loopback endpoint
  `http://127.0.0.1:8681/mcp`.
- Secrets are never hardcoded, logged, or sent in URLs. They live in
  `~/.oneiric/auth/` at mode 0600 (files) / 0700 (directory), owner-checked
  with no symlinks, or in a component-scoped
  `ONEIRIC_MCP_TOKEN_<COMPONENT_UPPER_SNAKE>` env var (blank = unset; never
  one shared token env var across components). Broad exception logging must
  not leak settings or headers (Bodai m#7002).
- `oneiric_list_adapters` response keys must stay compatible with
  existing consumers (m#4200).
- Oneiric remains bound to `127.0.0.1` (launchd passes `--host 127.0.0.1`).

## 4. Approaches considered

**Approach A — loopback trust only.** Make `report_runtime` follow
`allow_anonymous=not auth_enabled` like the other tools; fix handshake,
catalog, payloads and feeds; defer identity.

- Cheapest, but leaves a write tool that can poison the fleet view to
  any local process and keeps `caller_component` spoofable.

**Approach B — local token identity now (chosen).** Approach A plus a
real local identity provider in `mcp-common`, per-component tokens
minted by an Oneiric CLI, auth enabled on Oneiric, and a reworked
`allow_anonymous` convention so every tool except
`oneiric_report_runtime` stays anonymous and only the report write
requires `WRITE`.

- Chosen by the operator on 2026-12-20.

**Rejected alternatives** (from the architecture council and specialists):
`stateless_http=True` (hides non-conformant clients and leaves auth
broken); a plain REST ingest endpoint (second contract, bypasses MCP
auth); per-repo hand-rolled clients (four copies of the same bug
again); auto-vivifying an entire catalog without provenance (typos
become silent phantom entries).

**Sub-decisions accepted by the operator**

- **Catalog:** auto-register unknown reported ids with provenance,
  **plus** seed builtin adapters at boot. Consumers do not have to call
  `oneiric_store_adapter`.
- **Bucket tools:** keep the six `oneiric_read_*` / `oneiric_write_*`
  settings/context/progress tools, but make `/health` report the three
  never-written feeds as idle/caller-driven rather than warming up.
- **Plan location:** standalone plan document; do not fold into Fleet
  Standardisation.

## 5. The design

### 5.1 Identity: `LocalTokenIdentityProvider` in `mcp-common`

A new provider in `mcp_common/auth/providers/local_token.py`:

- **Token registry file** `~/.oneiric/auth/tokens.json` (0600, owned by
  the current uid; refuse to load if permissions are wider or owner
  differs). Schema:

  ```json
  {
    "version": 1,
    "tokens": {
      "<sha256 hex of token>": {
        "component": "akosha",
        "token_id": "a1b2c3d4e5f60718",
        "permissions": ["read", "write"],
        "created_at": "2026-12-20T…Z",
        "expires_at": "2027-06-18T…Z",
        "revoked_at": null
      }
    }
  }
  ```

- **Token format and lifecycle:** plaintext tokens are
  `onr_<token_id>_<secrets.token_urlsafe(32)>`; only SHA-256 hashes are
  stored. `issue_local_token` validates the component against
  `^[a-z0-9][a-z0-9-]*$` and permissions against the `Permission` enum
  (default `("read", "write")`, non-empty; any non-empty subset is valid
  including write-only), creates
  `tokens.d/<component>.token` via `O_EXCL` 0600 + atomic replace,
  revokes prior active entries for the component unless `keep_existing`
  is set, and records `expires_at` (ISO UTC, inclusive expiry;
  `ttl_days=None` means `expires_at: null`, mapped to a fixed
  non-expiring sentinel). `revoke_local_token` revokes by component (all
  active) or by `token_id` and returns the count; `list_local_tokens`
  returns token_id/component/permissions/timestamps and never the hash
  or token.

- **Provider:** `LocalTokenIdentityProvider(name="local_token", tokens_file)` implementing the existing `IdentityProvider` protocol
  (constructor does no file I/O). `verify_token` accepts and ignores
  `expected_audience` (the middleware always passes
  `service_name="oneiric"`; local tokens carry no audience claim),
  re-stats the file with `os.lstat` and re-validates owner/mode/symlink
  on every call (offloading the synchronous stat/read work via
  `asyncio.to_thread`; cache key includes `st_ino, st_mode, st_uid, st_ctime_ns, st_mtime_ns, st_size`), treats missing/empty/corrupt/unsafe
  files as auth failures (never `JSONDecodeError`), rejects
  revoked/expired/unknown/unknown-permission entries with
  `TokenInvalidError` (permission faults with
  `LocalTokenFilePermissionError`), and returns
  `Principal(issuer="oneiric-local", subject=<component>, permissions=frozenset(Permission(v)), expires_at=…, raw_claims={"component": …, "token_id": …, "auth_provider": "local_token"})` with no token or hash in claims/errors/logs. It has
  no provider-level `trusted_issuers` parameter; the middleware's
  `AuthConfig.trusted_issuers` is the single enforcement point.

- **Issuer check:** the middleware's service-level
  `_enforce_trusted_issuers` runs on every Principal, so Oneiric's
  `trusted_issuers` must include `"oneiric-local"`.

- **Config plumbing:** extend `IdentityProviderSpec.type` (and
  `IdentityProviderConfig.type` if still used) with `"local_token"`;
  `validate_auth_config` accepts it (no shared secret required).
  `oneiric/mcp/config.py:load_auth_config` currently hardcodes
  `IdentityProviderSpec(type="jwt")` for every factory; change it to
  require and pass through the configured provider type from
  `auth.providers.<name>.type` (no silent default), rejecting unknown
  provider names/types or extra provider-block keys.

- **Token resolution for callers:**
  `mcp_common/auth/local_token.py:resolve_service_token(component, *, env_var=None, token_dir=None)` checks the component-scoped env var
  `ONEIRIC_MCP_TOKEN_<COMPONENT_UPPER_SNAKE>` (blank treated as unset),
  then `<token_dir>/<component>.token` after validating component
  syntax, rejecting symlinks, and requiring owner + 0600 file / 0700
  directory. It raises an actionable error naming
  `oneiric auth issue-token --component <component>` when missing and
  never logs the value. `resolve_service_token` resolves `Path.home()`
  lazily and defaults `token_dir` to `~/.oneiric/auth/tokens.d`; async
  callers resolve it via `asyncio.to_thread`. `CommonMCPClient` accepts
  `token=…`, attaches the Bearer header, refuses to attach a token to a
  non-loopback URL, enforces the per-call `call_tool(..., timeout=…)`
  (separate from the constructor timeout while `timeout=None` disables
  it), always constructs the HTTP client with its timeout and response
  hooks (even tokenless), and translates connection/transport failures
  (including the streamable-HTTP SDK's connect-failure
  `CancelledError`/cancel-scope path) as
  `MCPClientConnectionError(MCPClientError)` without swallowing a genuine
  caller cancellation; it is exported with
  `MCPClientHTTPError`/`MCPClientTimeoutError` from both the module and
  `mcp_common.clients` so consumers do not import httpx.
  `mcp_common.clients.common_mcp_client.tool_result_payload(result)`
  decodes `CallToolResult` into `(ok, payload)` for all consumers and
  tolerates empty content/non-dict JSON (never raises `IndexError`/
  `AttributeError`).

- **Principal resolution:** `mcp_common.auth.context` exposes public
  `async resolve_principal() -> Principal | None` using the same
  resolution order as `@require_auth` (contextvar, then FastMCP
  session-state fallback), and the decorator reuses it. Oneiric's
  `oneiric_report_runtime` awaits it for its defensive check; a
  contextvar-only read would miss principals in FastMCP's session-state
  fallback path.

### 5.2 Oneiric auth enabling and tool classification

- **Make the `auth:` block load (design call).** The YAML `auth:` block
  is stripped today because `OneiricMCPAuthConfig` is a stdlib dataclass
  that pydantic-settings cannot bind. Convert
  `OneiricMCPAuthConfig` to a Pydantic `BaseModel` with fields
  `enabled`, `service_name` (default `"oneiric"`), `default_provider`,
  `trusted_issuers`, `providers` and `extra="ignore"`, and stop
  stripping `auth:` from the YAML sources in
  `oneiric/core/_sources.py` (keep the `profile:` strip everywhere and
  keep the env/dotenv sources excluding `auth:`, including nested
  `ONEIRIC_AUTH__*`, so `ONEIRIC_AUTH_*` remains handled only by
  `from_env()`).
  Precedence stays env var > YAML layer > default, and `from_env()`
  remains the env overlay. `~/.oneiric/settings.yaml` is retired and is
  not edited; the live YAML file is `~/.config/oneiric/local.yaml`, and
  the committed project file is `settings/oneiric.yaml`.

- **Settings content.** Committed `settings/oneiric.yaml` and live
  `~/.config/oneiric/local.yaml` gain:

  ```yaml
  auth:
    enabled: true
    service_name: oneiric
    default_provider: local_token
    trusted_issuers: [oneiric-local]
    providers:
      local_token:
        type: local_token
        tokens_file: ~/.oneiric/auth/tokens.json
  ```

  The committed project config enables auth with the local provider; a
  fresh checkout or CI run is expected to start the server with an
  empty or absent token registry (all token calls rejected until tokens
  are minted; anonymous reads still work). Tests that exercise
  `report_runtime` mint/seed a token in an isolated registry root.

- **Provider wiring.** Both boot paths must wire the same factories:
  `oneiric/scripts/launch_mcp.py` currently passes
  `provider_factories={}`; move the factory builder to
  `oneiric/mcp/config.py:build_provider_factories()` (avoiding a CLI
  import cycle) and have both launch paths use it; it returns
  `{"local_token": lambda raw: LocalTokenIdentityProvider(...)}` using
  the provider config block (tokens_file expanded). The provider
  tolerates a missing/empty `tokens.json` at startup (it verifies
  every token as unknown until one is minted).

- **Fail-fast invariant.** `build_mcp_server` always registers
  `oneiric_report_runtime`, which requires a principal. If
  `auth_config.enabled` is false or no providers are supplied, it must
  raise at startup instead of serving unconditional authentication
  errors. This removes the current half-state; tests that build a
  server without auth must seed a principal or pass an explicit
  auth-enabled config.

- **`allow_anonymous` convention (replaces
  `allow_anonymous=not auth_enabled`).** Per the approved scope, **only
  `oneiric_report_runtime` requires a principal**:

  - `oneiric_report_runtime`: `allow_anonymous=False` (requires a
    `WRITE` Principal).
  - Every other Oneiric tool — all reads (list/get/validate/health/
    contract-info/read\_\*) **and** the other write tools
    (`oneiric_write_settings|context|progress`,
    `oneiric_schedule_task`, `oneiric_store_adapter`) — is set
    explicitly to `allow_anonymous=True` so existing interactive and
    agent MCP clients keep working unchanged, exactly as they do today
    with auth disabled. Tightening the other write tools is out of
    scope.
  - A tool not covered by the list follows `allow_anonymous=True`; the
    single fail-closed tool is the report path.

- **CLI.** New `oneiric auth` sub-app:

  - `issue-token --component <name> [--permission write ...] [--ttl-days N] [--tokens-file ...] [--out-dir ...]` — generates
    `secrets.token_urlsafe(32)`, records its SHA-256 in `tokens.json`
    and writes the plaintext to `tokens.d/<component>.token` (0600;
    `tokens.d` 0700, `tokens.json` 0600). The default granted
    permissions are `["read", "write"]` (because `Principal`
    permission checks are exact membership, a write-only token would
    get a permission error from any read tool that inspects an existing
    Principal); `--permission` overrides the list. Prints paths/counts,
    never the token value.
  - `list-tokens` (component, permissions, expiry, revoked; never
    hashes/tokens).
  - `revoke-token --component <name>` (sets `revoked_at`).

- **Caller identity check:** `oneiric_report_runtime` requires a
  Principal (`None` raises `AuthenticationRequiredError`) with
  `principal.subject == caller_component`; a mismatch returns a failure,
  does not write, and is logged in the runtime audit log. In addition,
  the `(domain, key, provider)` tuple must match the component's canonical
  namespace (Mahavishnu `engine` with `provider==key`; Akosha `agent`/
  `provider="akosha"`; Session-Buddy and Crackerjack `component` with
  `key==provider==component`; unknown components must use
  `domain="component"` with `key==provider==caller_component`). A mismatch
  returns `report_identity_mismatch`. All tokens still live under the
  same user's `~/.oneiric/auth/`, and that user can already edit
  `adapter_registry.json` directly; this is a same-UID trust boundary.

### 5.3 Catalog population

- **`AdapterRecord`** gains three fields with backward-compatible load
  defaults:
  - `origin: str = "unknown"` — `"builtin"`, `"stored"`, or
    `"reported"`; `"unknown"` for an id in the builtin catalog is
    normalized to `"builtin"` on sync.
  - `runtime_reported_at: str | None = None` — server-stamped ISO time
    of the last successful report (for future staleness checks; not
    enforced here).
  - `reported_by: str | None = None` — the `caller_component` that last
    reported facts (preserved on re-seed and re-report when non-empty).
- **Corrupt registry:** `OneiricAdapterRegistry._load` raises
  `AdapterRegistryCorruptError(ValueError)` on invalid JSON or a non-dict
  **top-level** document instead of silently returning `{}` (individual
  malformed entries still skip with a warning); `__init__` catches it
  and stores the corrupt state so construction/boot still succeeds,
  seeding catches/logs without writing, while
  `record_runtime_facts_async` propagates it so the report tool returns
  `persist_failed` and records a feed error. `build_mcp_server` must
  start around a corrupt registry file.
- **Builtin seeding.** A new idempotent sync runs at server boot (from
  `build_mcp_server` after resolving `adapter_registry`, disabled via a
  parameter for isolated tests) over `builtin_adapter_metadata()`:
  - map each `AdapterMetadata` to `domain="adapter"`,
    `key=category`, `provider=provider`,
    `version=version or "unknown"`,
    `factory_path=` dotted form of `factory` via `split_import_path()`
    (trimming whitespace; real metadata uses `module: Class` with a space
    and must normalize to `module.Class`; callable →
    `module.qualname`), `capabilities=list(capabilities)`, and
    `metadata={description, owner, requires_secrets, category=category,
    settings_model=settings_model_path(settings_model)}` with
    `settings_model` dotted and no callable/class objects (JSON primitives
    only). `list_adapters_async(category=...)` must find seeded builtins.
  - upsert only: never delete non-builtin entries; preserves `config`,
    `env`, `version_history`, `runtime_facts`, `runtime_reported_at`,
    `reported_by`, `health_status`, `last_health_check`, and `created_at`;
    merges `metadata` as `{**existing.metadata, **declared_metadata}` so
    user extras survive; updates only the declared fields
    (`version, factory_path, capabilities, metadata, dependencies`). New
    entries get `origin="builtin"`; existing `origin` in `("", "unknown")`
    for a builtin id is normalized to `"builtin"`, while existing
    `"stored"`/`"reported"` origins are preserved. Load-modify-save
    happens under one lock on `self._adapters` (re-read from disk first)
    and saves only when changed. Entries whose factory path cannot be
    derived are skipped with a warning (boot does not fail).
  - This fixes `oneiric_list_adapters` returning zero (m#10984) and
    preserves the existing list wire shape.
- **Auto-register on report.** `oneiric_report_runtime` uses a new
  registry method returning `(adapter_id, created, entities_count)` from
  one locked critical section; when the id is unknown it creates a full
  `AdapterRecord` (all legacy keys at defaults) with `origin="reported"`,
  `reported_by=caller_component`, then stores the sanitized
  `runtime_facts` and stamps `runtime_reported_at`. The tool uses that
  returned count for `_record_feed_success`. `store_adapter_async` sets
  `origin="stored"` for newly created records and `store_adapter` has no
  `runtime_facts` parameter; update_version preserves runtime fields
  (regression-tested). Existing `set_runtime_facts_async` strict
  semantics remain available for callers/tests that rely on `KeyError`.
- **Canonical ids for the four consumers:**
  - Mahavishnu: `domain="engine"`, `key=<adapter>` , `provider=<adapter>`
    (unchanged).
  - Akosha: `domain="agent"`, `key=<agent>`, `provider="akosha"`
    (unchanged).
  - Session-Buddy: `domain="component"`, `key="session-buddy"`,
    `provider="session-buddy"` (replaces `session_buddy/__main__/__main__`).
  - Crackerjack: `domain="component"`, `key="crackerjack"`,
    `provider="crackerjack"` (previously sent no valid id at all).
    No existing registry file exists, so there is nothing to migrate; a
    pre-existing entry under an old id is untouched.

### 5.4 Feed truthfulness

- **Remove the fake prewarm.** `scripts/launch_mcp.py:_build_warm_feeds`
  must stop calling `_record_feed_success(feed, entities_count=0)` for
  all four feeds. Feeds start with `cycles_total=0`;
  `runtime_registry` has `ingester_running=True`, while caller-driven
  `settings`/`context`/`progress` have `ingester_running=False` in both
  `_build_warm_feeds` and `_resolve_feeds(None)`.
- **`runtime_registry` feed:**
  - Pass `feeds` into `_register_report_runtime_tool`.
  - On a successful report: `record_runtime_facts_async` returns
    `(adapter_id, created, entities_count)` where `entities_count` is the
    number of registry entries with non-empty `runtime_facts`, computed
    in the same lock; call
    `_record_feed_success(feeds["runtime_registry"], entities_count=count)`.
    Return the count in the tool result.
  - On a failure after reaching the tool (`OSError`, registry error,
    etc.): `_record_feed_error(feeds["runtime_registry"])`.
  - Consequence: with `cycles_total=0` before the first report,
    mcp-common's `is_healthy` reports `DEGRADED` /
    `FEED_NEVER_POPULATED` (503) — the truthful state for "no report has
    ever succeeded". After the first success the feed is healthy with
    entities > 0. The launcher accepts any HTTP status, so there is no
    restart loop; dashboards may show degraded until the first report.
- **`settings` / `context` / `progress` feeds (caller-driven, no
  producer):**
  - The three `oneiric_read_*` tools stop calling
    `_record_feed_success` / `_record_feed_error`; a read must not make a
    never-written bucket look cycled or populated. Only the corresponding
    `oneiric_write_*` tools update feed state.
  - In Oneiric's `/health` aggregation, exclude any of these three feeds
    that are never written (`cycles_total == 0 and
    last_updated_timestamp is None`; `_record_feed_error` bumps
    `cycles_total`) from the aggregate status calculation and
    report its checks entry with the full `FeedSnapshot` field set and
    local values: `status: "idle"`, `healthy: false`,
    `reason_codes: ["no_producer_caller_driven"]`, `entities_count: 0`.
    This is an Oneiric-local extension to the `/health` and
    `oneiric_get_health` body — do **not** add `idle` or
    `no_producer_caller_driven` to `mcp-common`'s shared `StatusValue` /
    `ReasonCode` enums.
  - Once a write tool populates a bucket (`cycles_total > 0`), that feed
    participates normally in the aggregate.
  - `/health` JSON stays additive: existing keys and values for other
    feeds are unchanged; only the never-written bucket feeds now read
    `idle` instead of `warming_up`. Before changing the body, confirm no
    consumer parses check `status` values strictly (dashboards, Penny
    startup panel, tests).
  - `oneiric_get_health` uses the same aggregator, so the tool and HTTP
    route stay identical.

### 5.5 Consumer changes

All four replace their hand-built JSON-RPC POST with:

```python
from mcp_common.clients.common_mcp_client import CommonMCPClient
from mcp_common.auth.local_token import resolve_service_token

token = await asyncio.to_thread(resolve_service_token, "<component>")   # env or 0600 file
async with CommonMCPClient(url, timeout=…, token=token) as client:
    result = await client.call_tool("oneiric_report_runtime", {
        "domain": …,
        "key": …,
        "provider": …,
        "runtime_facts": facts,
        "caller_component": "<component>",
    })
```

`CommonMCPClient` is constructed with `token=token` inside the try so
the Bearer header travels on every request and the loopback-URL guard's
`ValueError` is caught; the client is entered as an async context manager
so the streamable-HTTP session is closed. Result handling uses
`tool_result_payload` and catches every failure channel: auth/token
errors, `MCPError` (from `mcp.shared.exceptions`), `MCPClientError`
(includes timeout, HTTP 5xx, connection), `ValueError`, and session-open
failures. Failures stay fail-soft and keep each repo's existing log line
(`runtime-push component=… status=ok|fail` with a short reason, never a
token, header, or payload dump).

Per repo:

- **mahavishnu** `mahavishnu/core/app.py` (`report_runtime_facts`,
  `_push` ~1454-1520): swap transport; drop the extra `envelope` field;
  keep the circuit breaker, the 5 s watcher, and `list_adapters` wire
  shape untouched.
- **akosha** `akosha/mcp/oneiric_runtime.py:111-150`: swap transport;
  drop the extra `envelope`; keep iterating agents with
  `domain="agent"`, `provider="akosha"`; call site
  `akosha/mcp/server.py:2468` unchanged.
- **session-buddy** `session_buddy/mcp/oneiric_runtime.py:111-128`: swap
  transport; use the canonical component id; callers
  `server_optimized.py:383` and `cli/base.py:167` unchanged.
- **crackerjack** `crackerjack/mcp/oneiric_runtime.py`: swap transport;
  remove `_build_envelope`/`_build_jsonrpc_payload`; send the five
  arguments with the canonical component id; keep the sync
  daemon-thread wrapper and its signature (`cli/facade.py:108/127`,
  `mcp/server_core.py:764` unchanged).

## 6. Ordering and rollout

Each step is independently mergeable:

1. **mcp-common** — `LocalTokenIdentityProvider`, spec/validation
   support for `local_token`, `resolve_service_token`, tests; minor
   version bump and release.
2. **oneiric** — auth settings loading (`auth:` block now binds from the
   layer chain), provider wiring + fail-fast, CLI token commands,
   `allow_anonymous` convention, catalog seeding + auto-register + new
   fields, report feed recording, truthful health, docs and committed
   `settings/oneiric.yaml`. Provision tokens for all four components and
   update `~/.config/oneiric/local.yaml`, then restart Oneiric.
3. **consumers** (independent, each pinned to the new mcp-common):
   Akosha → Session-Buddy → Crackerjack → Mahavishnu. After each
   restart, confirm the runtime-push log flips to `status=ok`.
4. **verify live:** `~/.oneiric/adapter_registry.json` exists with
   `len(builtin_catalog_entries())` builtin `adapter:*` entries (59 on
   2026-12-20) plus the reported entries;
   `oneiric_list_adapters` returns them; `GET /health` shows
   `runtime_registry` healthy with `entities_count > 0` and the three
   buckets `idle`; `settings/context/progress` have no producer.

Rollback: revert the affected repo commits and repin the previous
`mcp-common`. Note that disabling auth alone on the new Oneiric is
refused by the fail-fast invariant (by design); restoring the old
Oneiric commit restores the old broken-but-serving state. The
consumers' Bearer header is harmless to an unauthenticated server.

## 7. Testing and acceptance criteria

- **mcp-common unit:** provider accepts a valid hashed token, rejects
  unknown/revoked/expired tokens, refuses a tokens file with unsafe
  permissions/owner, reloads on mtime change; `resolve_service_token`
  env-over-file precedence and missing-token error; `validate_auth_config`
  accepts `local_token` without a shared secret; existing JWT/anthropic
  paths unchanged; default token permissions include both `read` and
  `write`.
- **oneiric auth settings unit:** the YAML `auth:` block binds from the
  layer chain (`settings/oneiric.yaml`, `~/.config/oneiric/local.yaml`)
  with env-var overlay still winning; `OneiricMCPAuthConfig.from_env`
  unchanged; `profile:` still stripped.
- **oneiric unit:** seeding idempotent over two boots (same entries,
  `runtime_facts` preserved, non-builtin entries untouched); unknown id
  report auto-creates an `origin="reported"` entry; existing strict
  `set_runtime_facts_async` still raises `KeyError`; report success
  updates the `runtime_registry` feed with observed count, failure
  records an error; `/health` shows the three buckets `idle` (oneiric-
  local status) and excludes them from the aggregate until written; the
  three read tools do not bump `cycles_total`; `runtime_registry` reads
  `DEGRADED/FEED_NEVER_POPULATED` before the first report and `HEALTHY`
  after; read and non-report write tools allow anonymous, report
  requires a WRITE principal; principal subject mismatch is rejected;
  startup refuses auth-disabled configuration.
- **oneiric wire contract:** hermetic e2e test (isolated
  HOME/registry root) drives the real `CommonMCPClient` against the real
  server: initialize → initialized → `tools/call` with a minted token
  succeeds; no handshake → HTTP 400; anonymous `report_runtime` and
  read-only token → rejected as an MCP error in the HTTP 200 body
  (`isError: true` or JSON-RPC `error`, matching
  `tests/mcp/test_auth_integration.py`; not an HTTP 401/403); the
  `oneiric_list_adapters` response keys snapshot unchanged.
- **consumer tests:** each repo's runtime-push tests assert the exact
  five arguments (no `envelope`), the canonical `domain/key/provider`,
  the token resolution path, and fail-soft behavior when Oneiric is
  down or the token is missing; a guard test asserts no raw
  `httpx.post(..., "tools/call")` push remains.
- **live smoke:** after rollout, each component's boot logs
  `status=ok`, the registry JSON contains its entry with runtime facts,
  `/health` reports `runtime_registry` healthy, and `oneiric_list_adapters`
  lists builtins + reported entries.

## 8. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Changing the `auth:` YAML loader could affect other settings binding | Convert only `OneiricMCPAuthConfig`; keep `profile:` stripping; add unit tests for layer precedence and env overlay; run the settings test suite |
| Auth rejections are HTTP 200 with `isError`, not 401/403 | Consumers decode `CallToolResult.isError` and JSON-RPC errors; wire tests pin the existing FastMCP contract instead of asserting HTTP status codes |
| Anonymous non-report write tools are still reachable on loopback | Accepted in scope (only the report path is fail-closed); documented as a follow-up for tighter writes |
| Token leakage into logs/traces | `resolve_service_token` and providers redact; callers log only status/reason; no header/payload dumps (m#7002) |
| `/health` 503 at boot until the first report | Expected truthful state; kernel launch wrapper accepts any HTTP status; documented in the runbook/docs |
| Multiple processes writing `adapter_registry.json` | Single MCP server writer plus atomic write and in-process lock; documented assumption; CLI token commands never touch the registry |
| Auto-registered ids can be typos | `origin="reported"` provenance, server-stamped timestamp, audit log line |
| Registry seed clobbers facts | Upsert-only preserving `runtime_facts` and user fields; tested across restart |
| Session leakage from CommonMCPClient | Use the async context manager per push so the session closes; boot pushes are one-shot (+ watcher on change for Mahavishnu) |
| mcp-common pin lockstep across five repos | Release mcp-common first, pin new version in each consumer as it lands |
| Middleware principal contextvar regression | Pin a fixed mcp-common; HTTP e2e test covers the real middleware path |

## 9. Out of scope / follow-ups

- Runtime-facts heartbeat and a staleness threshold for
  `runtime_registry` (boot-only reporting can go green and stay green
  after a component dies).
- Applying local-token auth to other Bodai MCP servers.
- Removing or adding producers for the caller-driven substrate buckets
  after a reader audit.
- Cross-referencing these changes in the Fleet Standardisation plan
  (standalone plan only).

## 10. Left to the builder

- Exact `AdapterRecord` JSON field names and backwards-compatible load
  defaults; whether auto-register is a new registry method or a
  parameter on `set_runtime_facts_async`.
- How to bind `auth:` from the YAML layers: convert
  `OneiricMCPAuthConfig` to a Pydantic model vs. add a typed reader; keep
  `ONEIRIC_AUTH_*` env precedence and the `profile:` strip.
- `factory_path` derivation edge cases for builtin metadata (callables,
  partials, lambdas, strings); skip-with-warning policy details.
- Concrete `load_auth_config` signature change to carry provider spec
  types, and the exact YAML schema for `auth.providers.local_token`.
- Hermetic HTTP e2e harness details (in-process ASGI vs subprocess with
  isolated HOME / registry root).
- Exact CLI sub-command layout and file paths under `~/.oneiric/auth/`.
- Whether `CommonMCPClient` needs a small `CallToolResult` helper for
  decoding the tool's `{"success": bool, …}` payload and MCP errors;
  keep payload shapes per repo.
- Confirming no strict parser of `/health` check `status` values breaks
  on the new Oneiric-local `idle` string.

## 11. Evidence index

- `oneiric/oneiric/mcp/server.py:311-510` — bucket tools; `:759-848`
  `oneiric_report_runtime`; `:1109-1205` `build_mcp_server` and middleware
  mount; `_resolve_feeds`, `_record_feed_success/error`,
  `_aggregate_health_status`.
- `oneiric/oneiric/mcp/adapter_registry.py:209-591` —
  `OneiricAdapterRegistry`, `store_adapter_async`, `set_runtime_facts_async`.
- `oneiric/oneiric/adapters/bootstrap.py:17,169` —
  `builtin_adapter_metadata()`, `register_builtin_adapters()`.
- `oneiric/oneiric/adapters/metadata.py:39-61` — `to_candidate()` mapping
  (`domain="adapter"`, `key=category`).
- `oneiric/scripts/launch_mcp.py` — `_build_warm_feeds`,
  `_load_auth_from_settings`, `build_server`.
- `oneiric/oneiric/cli/mcp.py:120-170` — `_build_provider_factories`.
- `oneiric/oneiric/mcp/config.py:1-153` — `OneiricMCPAuthConfig`,
  `load_auth_config`.
- `oneiric/oneiric/core/_sources.py:54-146` — `strip_auth` and the
  `_AuthExcluding*` sources that currently drop the YAML `auth:` block;
  `~/.config/oneiric/local.yaml` (live) and `settings/oneiric.yaml`
  (committed) are the real layer files (`~/.oneiric/settings.yaml` is
  retired).
- `oneiric/tests/mcp/test_auth_integration.py` — pins the HTTP 200 +
  `isError: true` / JSON-RPC error contract for auth rejections.
- `oneiric/docs/operations/oneiric-auth.md` — current auth guide (contains
  stale statements to correct).
- `mcp-common/mcp_common/auth/{decorator,middleware,config,identity,core,principal}.py`
  — `require_auth`, `BearerTokenMiddleware`, `AuthConfig`,
  `validate_auth_config`, `JWTIdentityProvider`, `Principal`.
- `mcp-common/mcp_common/clients/common_mcp_client.py` — existing
  streamable-HTTP client with token support.
- `mcp-common/mcp_common/health/feed.py` — `is_healthy` ordering and
  reason codes.
- `mahavishnu/mahavishnu/core/app.py:1384,1454-1520`,
  `akosha/akosha/mcp/oneiric_runtime.py:111-150`,
  `session-buddy/session_buddy/mcp/oneiric_runtime.py:111-128`,
  `crackerjack/crackerjack/mcp/oneiric_runtime.py:39-130` — the four
  callers and their payload shapes.
- `~/.local/state/mcp/scripts/launch_with_healthcheck.sh` — any HTTP
  response counts as up.
- Bodai memories: m#10984 (registry never written), m#18765
  (warming_up by design on empty feeds), m#18788 (four independent
  causes), m#18789 (live store state), m#4200 (legacy wire shape), m#4199
  (Phase 2 landed, no push verified), m#7002 (fixed localhost
  destination, logging redaction).
