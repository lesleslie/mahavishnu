---
status: complete
role: implementation
kind: plan
date: 2026-12-20
last_reviewed: 2026-12-27
superseded_by:
blocks_on: []
authorization: authorized
topic: oneiric-runtime-registry
title: "Oneiric runtime registry, store writers, and truthful substrate feeds"
related:
  - docs/specs/2026-12-20-oneiric-runtime-registry-and-feeds-design.md
  - docs/plans/2026-11-19-fleet-standardisation.md
---

# Oneiric runtime registry, store writers, and truthful substrate feeds Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** All four Bodai components report runtime facts to Oneiric over authenticated MCP, Oneiric's adapter registry is populated with builtins and reported entries, and `/health` tells the truth about every substrate feed.

**Architecture:** `mcp-common` gains a hashed local-token provider, token-resolution helper and result decoder; Oneiric binds its YAML `auth:` block, mints per-component tokens, seeds builtin adapters synchronously at boot, auto-registers reports with provenance, and records feed health only on real successes. All four consumers replace their hand-rolled JSON-RPC POSTs with the existing `CommonMCPClient`, sending exactly the five report arguments with a per-component bearer token.

**Tech Stack:** Python 3.14, FastMCP / MCP streamable-HTTP, `mcp-common` (auth, health feeds, `CommonMCPClient`), Pydantic, Typer, pytest, uvicorn, uv.

**Spec:** `docs/specs/2026-12-20-oneiric-runtime-registry-and-feeds-design.md`

## Global Constraints

- Runtime push destination is fixed loopback `http://127.0.0.1:8681/mcp`; Oneiric stays bound to `127.0.0.1`. `CommonMCPClient` must refuse to attach a bearer token to a non-loopback URL.
- Token files live under `~/.oneiric/auth/` (directories 0700, files 0600, owner-checked, no symlinks) or in the **component-scoped** env var `ONEIRIC_MCP_TOKEN_<COMPONENT_UPPER_SNAKE>` (e.g. `ONEIRIC_MCP_TOKEN_SESSION_BUDDY`); blank env is unset. Never use one shared token env var across components; never hardcode, log, or put tokens in URLs (Bodai m#7002).
- Tokens are `onr_<token_id>_<secrets.token_urlsafe(32)>`; only SHA-256 hashes are stored in `tokens.json`; re-issuing for a component revokes prior active entries unless `--keep-old`; `revoke-token` accepts `--component` (all active) or `--token-id`.
- Consumers use the public MCP/HTTP surface only, never import Oneiric internals, and the legacy `list_adapters` response shape stays compatible (m#4200). Decode every `CallToolResult` with the shared `tool_result_payload` helper and catch auth, `MCPError`, timeout, 5xx and connection errors (fail-soft).
- Only `oneiric_report_runtime` is fail-closed (`allow_anonymous=False`); every other Oneiric tool is explicitly `allow_anonymous=True`. When a principal is present its exact `Permission` is still enforced.
- The report tool takes exactly five arguments: `domain`, `key`, `provider`, `runtime_facts`, `caller_component` — no `envelope`.
- Canonical ids: Mahavishnu `engine/<adapter>/<adapter>`; Akosha `agent/<agent>/akosha`; Session-Buddy and Crackerjack `component/<component>/<component>`. Builtin catalog ids are `adapter/<category>/<provider>` (a separate namespace; documented). Registry storage `adapter_id` is `f"{domain}:{key}:{provider}"` (colon form); the slash form is the report argument decomposition.
- Auth rejections surface as MCP errors in an HTTP 200 body (`isError: true` or JSON-RPC `error`), not HTTP 401/403.
- Do not add `idle` / `no_producer_caller_driven` to `mcp-common`'s shared `StatusValue` / `ReasonCode` enums; idle is Oneiric-local output appended **after** metric emission.
- `mcp-common 0.38.0` must be published (operator-approved) or locally sourced before Oneiric/consumers pin it; no task assumes an unpublished version resolves from PyPI.
- Live `~/.config/oneiric/local.yaml` must be backed up and migrated in Task 14 Step 1 immediately before the new Oneiric code is restarted; fail-fast plus launchd KeepAlive would otherwise restart-loop. Do not restart Oneiric while implementing Tasks 3–13.
- Follow each repo's conventions (`uv run pytest`, `uv run ruff check`, `uv run ruff format`, `uv run ty check`); do not push or publish without operator approval.

## Review Focus

- A tokens file, component token file, or token directory with permissive mode (group/other bits), wrong owner, or symlink must fail closed — including after a chmod, unlink, or replace of an already-loaded file — tests in Tasks 1 and 4.
- Permission checks are exact membership and cannot be bypassed by `allow_anonymous=True` when a token is presented: a write-only token calling a READ tool is rejected, and `oneiric_report_runtime` rejects a missing principal defensively — tests in Tasks 5 and 7.
- A fresh server with auth enabled and a missing/empty/corrupt `tokens.json` must still start; anonymous reads work and every token is rejected until minted — tests in Tasks 1, 5, and 9.
- Restart or re-seed must preserve existing `runtime_facts`, `runtime_reported_at`, `origin`, and non-builtin entries; seeding runs under one lock and never fails boot — tests in Task 6.
- Rapid or concurrent real reports (Mahavishnu's 5 s watcher) must complete without registry loss or session leakage — real-server test in Task 9 plus consumer mocks in Task 13.

______________________________________________________________________

### Task 1: mcp-common local token store, provider, resolver, and client helpers

**Files:**

- Create: `mcp-common/mcp_common/auth/local_token.py`
- Create: `mcp-common/mcp_common/auth/providers/local_token.py`
- Modify: `mcp-common/mcp_common/auth/exceptions.py` (add `LocalTokenNotFoundError`, `LocalTokenFilePermissionError`, both subclass `AuthError`)
- Modify: `mcp-common/mcp_common/auth/context.py` and `mcp-common/mcp_common/auth/decorator.py` (public `async resolve_principal()` using contextvar + FastMCP session-state fallback; decorator calls it)
- Modify: `mcp-common/mcp_common/clients/common_mcp_client.py` (add `tool_result_payload`; loopback guard when `token` is set; add and export `MCPClientConnectionError(MCPClientError)`; enforce per-call timeout; always configure HTTP client timeout/hooks)
- Modify: `mcp-common/mcp_common/clients/__init__.py` (export `MCPClientConnectionError` alongside the other client errors)
- Test: `mcp-common/tests/auth/test_local_token.py`, create `mcp-common/tests/clients/test_common_mcp_client_helpers.py`

**Interfaces:**

- Consumes: `mcp_common.auth.provider.IdentityProvider`, `ProviderHealth`; `mcp_common.auth.principal.Principal`; `mcp_common.auth.permissions.Permission`; `mcp_common.auth.exceptions.{AuthError, TokenInvalidError}`.

- Produces:

  - `local_token.py`: `LOCAL_ISSUER = "oneiric-local"`, `DEFAULT_PERMISSIONS = ("read", "write")`, `COMPONENT_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")`, `IssuedLocalToken(token_id: str, token_file: Path)`, `hash_token(token: str) -> str`, `issue_local_token(*, component: str, tokens_file: Path | None = None, token_dir: Path | None = None, permissions: Sequence[str] = DEFAULT_PERMISSIONS, ttl_days: int | None = 180, keep_existing: bool = False) -> IssuedLocalToken`, `revoke_local_token(*, tokens_file: Path | None = None, component: str | None = None, token_id: str | None = None) -> int`, `list_local_tokens(tokens_file: Path | None = None) -> list[dict[str, Any]]`, `resolve_service_token(component: str, *, env_var: str | None = None, token_dir: Path | None = None) -> str`. `resolve_service_token` resolves `Path.home()` lazily inside itself when `token_dir` is `None` (explicit default `Path.home() / ".oneiric/auth/tokens.d"`, since it has no `tokens_file` argument); `issue_local_token`'s `token_dir` defaults to `tokens_file.parent / "tokens.d"`; `env_var` defaults to `f"ONEIRIC_MCP_TOKEN_{component.upper().replace('-', '_')}"`. Add a monkeypatched-HOME test for `resolve_service_token`'s default `token_dir`. `issue_local_token` accepts any int `ttl_days` (negative/zero produce an already-expired entry; the CLI rejects `< 0`); `revoke_local_token` with neither or both identifiers raises `ValueError`.
  - `LocalTokenIdentityProvider(*, name: str = "local_token", tokens_file: Path)` with `async verify_token(token: str, *, expected_audience: str | None = None) -> Principal` (ignores `expected_audience`) and `async health() -> ProviderHealth` returning `ProviderHealth(name="local_token", state="healthy"|"dead", last_check_at=..., last_error=...)` (`ProviderHealth` fields: `name`, `state` Literal healthy/degraded/dead, `last_check_at`, `last_error`); constructor performs **no I/O**.
  - `mcp_common.auth.context.resolve_principal() -> Principal | None` (async; same resolution order as `@require_auth`: contextvar then FastMCP `Context.get_state("principal")` fallback; decorator reuses it).
  - `mcp_common.clients.common_mcp_client.tool_result_payload(result: Any) -> tuple[bool, dict[str, Any]]` — returns `(ok, payload)`: use dict `result.structuredContent` if present; else if `result.content` is non-empty and a text block exists, try JSON parsing it (`dict` uses parsed value; list/scalar/non-JSON becomes `{"text": text}`); empty content or no text block yields `{}`; never raises `IndexError`/`AttributeError`; `ok` is `False` when `result.isError` or `payload.get("success") is False`.
  - `CommonMCPClient(base_url, timeout=30.0, token=None)` raises `ValueError` when `token` is set and the URL host is not in `{"127.0.0.1", "::1", "localhost"}`; wraps transport/connection failures as `MCPClientConnectionError(MCPClientError)` exported from both `mcp_common.clients.common_mcp_client` and `mcp_common.clients.__init__` alongside `MCPClientHTTPError`/`MCPClientTimeoutError`. The MCP streamable-HTTP SDK raises `CancelledError` (and may surface a cancel-scope `RuntimeError`) from its task group on a failed connect: establish the session across a child-task boundary so a connect failure translates to `MCPClientConnectionError` while a genuine caller cancellation still propagates (`CancelledError`), and test with a real closed loopback port plus an external `task.cancel()`. `call_tool(name, arguments, *, timeout=5.0)` **enforces** the per-call timeout (e.g. `asyncio.wait_for` around `session.call_tool`, `timeout=None` disables it), and `_ensure_session` always constructs `httpx.AsyncClient(timeout=self.timeout, event_hooks=...)` even when `token` is `None`.

- [x] **Step 1: Write the failing tests**

```python
# tests/auth/test_local_token.py
def test_issue_token_format_hashes_at_rest_and_sets_modes(tmp_path) -> None:
    issued = issue_local_token(component="akosha", tokens_file=tmp_path / "tokens.json")
    token = issued.token_file.read_text().strip()
    assert token.startswith("onr_") and len(token.split("_", 2)[2]) >= 40
    assert issued.token_file == tmp_path / "tokens.d" / "akosha.token"
    registry = json.loads((tmp_path / "tokens.json").read_text())
    entry = registry["tokens"][hash_token(token)]
    assert entry["component"] == "akosha" and entry["token_id"] == issued.token_id
    assert token not in (tmp_path / "tokens.json").read_text()
    assert issued.token_file.stat().st_mode & 0o777 == 0o600
    assert (tmp_path / "tokens.d").stat().st_mode & 0o777 == 0o700
    # Path.home() is resolved lazily: monkeypatching HOME redirects defaults


def test_issue_negative_ttl_is_expired_and_cli_rejects_it(tmp_path) -> None:
    ...  # issue_local_token(ttl_days=-1) verifies as expired; CLI --ttl-days -1 exits non-zero

def test_rotation_preserves_other_component_tokens(tmp_path) -> None:
    ...  # issue for akosha and mahavishnu; rotate akosha; mahavishnu token still verifies; akosha old rejected, new accepted

def test_issue_defaults_to_read_write_and_rejects_invalid_permissions(tmp_path) -> None:
    # default permissions == ["read", "write"]; permissions=() and unknown permission names raise ValueError, write nothing;
    # permissions=("write",) is VALID and yields a principal with only WRITE (used by Tasks 4/5/9)
    ...

def test_reissue_rotates_unless_keep_existing_and_revoke_modes(tmp_path) -> None:
    # issue twice: old token rejected, new accepted; keep_existing=True keeps both;
    # revoke token_id revokes one; revoke component revokes all; both return counts; unknown -> 0

def test_component_validation_rejects_traversal(tmp_path) -> None:
    for bad in ("../x", "a/b", ".hidden", ""):
        with pytest.raises(ValueError):
            issue_local_token(component=bad, tokens_file=tmp_path / "tokens.json")
        with pytest.raises(ValueError):
            resolve_service_token(bad, token_dir=tmp_path)

def test_resolve_service_token_component_env_wins_and_blank_is_unset(tmp_path, monkeypatch) -> None:
    issued = issue_local_token(component="session-buddy", tokens_file=tmp_path / "tokens.json")
    monkeypatch.setenv("ONEIRIC_MCP_TOKEN_SESSION_BUDDY", "from-env")
    assert resolve_service_token("session-buddy", token_dir=tmp_path / "tokens.d") == "from-env"
    monkeypatch.setenv("ONEIRIC_MCP_TOKEN_SESSION_BUDDY", "")
    assert resolve_service_token("session-buddy", token_dir=tmp_path / "tokens.d") == issued.token_file.read_text().strip()

def test_resolve_service_token_default_token_dir_uses_home_lazily(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("ONEIRIC_MCP_TOKEN_AKOSHA", raising=False)
    with pytest.raises(LocalTokenNotFoundError):
        resolve_service_token("akosha")
    issued = issue_local_token(component="akosha")
    assert resolve_service_token("akosha") == issued.token_file.read_text().strip()

def test_resolve_rejects_permissive_owner_wrong_symlink_and_dir(tmp_path, monkeypatch) -> None:
    # chmod token 0644 -> LocalTokenFilePermissionError; symlink -> error;
    # monkeypatched os.getuid != st_uid -> LocalTokenFilePermissionError;
    # token_dir chmod 0755, wrong owner, or symlinked dir -> LocalTokenFilePermissionError
    # missing/empty/corrupt tokens file: list/revoke edge cases; revoke with neither arg raises ValueError

def test_provider_verifies_principal_and_ignores_expected_audience(tmp_path) -> None:
    token = issue_local_token(component="akosha", tokens_file=tmp_path / "tokens.json").token_file.read_text().strip()
    provider = LocalTokenIdentityProvider(tokens_file=tmp_path / "tokens.json")
    p = asyncio.run(provider.verify_token(token, expected_audience="oneiric"))
    assert p.subject == "akosha" and p.issuer == "oneiric-local"
    assert {x.value for x in p.permissions} == {"read", "write"}
    claims = json.dumps(p.raw_claims)
    secret = token.split("_", 2)[2]
    assert secret not in claims and hash_token(token) not in claims and "onr_" not in claims

def test_provider_rejects_missing_empty_corrupt_unknown_revoked_expired_and_bad_permission(tmp_path) -> None:
    # missing file, empty file, invalid JSON, unknown token, revoked, ttl_days=-1,
    # manually edited unknown permission string -> TokenInvalidError (or LocalTokenFilePermissionError for perms)

def test_provider_rechecks_on_every_verify_detects_chmod_unlink_replace_symlink_and_owner(tmp_path, monkeypatch) -> None:
    # verify ok; chmod 0644 -> raises; restore; unlink -> raises; symlink replacement -> raises;
    # forged os.getuid -> raises; os.replace with new token set -> old rejected, new accepted; same-second mtime handled
    # provider health(): healthy with valid file, dead with generic last_error (no path/token/hash) when missing/corrupt
    # constructor does no I/O (tokens_file missing is fine until verify/health)

def test_expires_at_null_uses_fixed_nonexpiring_sentinel(tmp_path) -> None:
    # manually set expires_at null -> verify returns Principal with expires_at == datetime(9999,12,31,tzinfo=UTC)

def test_list_local_tokens_omits_hash_and_token(tmp_path) -> None:
    # entries have token_id/component/permissions/created_at/expires_at/revoked_at; no 64-hex, no onr_

def test_errors_and_logs_never_contain_token_or_hash(tmp_path, caplog) -> None:
    # sentinel token; failure paths (permissive file, unknown token, revoked) log/raise without sentinel or hash

# tests/clients/test_common_mcp_client_helpers.py
def test_tool_result_payload_decodes_structured_and_json_text_and_is_error() -> None:
    # structuredContent dict; content[0].text JSON dict; JSON list/scalar -> {"text": ...}; non-JSON -> {"text": ...};
    # empty content -> (ok, {}); block without .text; isError True -> ok False; payload {"success": False} -> ok False

def test_common_mcp_client_with_token_rejects_non_loopback_url() -> None:
    with pytest.raises(ValueError):
        CommonMCPClient("http://example.com/mcp", token="x")
    for bad in ("http://127.0.0.1.evil.com/mcp", "http://10.0.0.1/mcp"):
        with pytest.raises(ValueError):
            CommonMCPClient(bad, token="x")
    for good in ("http://127.0.0.1:8681/mcp", "http://[::1]:8681/mcp", "http://localhost:8681/mcp"):
        CommonMCPClient(good, token="x")

def test_common_mcp_client_wraps_connection_errors() -> None:
    # closed loopback port raises MCPClientConnectionError (NOT CancelledError) from __aenter__ and call_tool;
    # an external task.cancel() during connect still propagates CancelledError

def test_common_mcp_client_enforces_per_call_timeout_and_configures_http_without_token(monkeypatch) -> None:
    # fake session.call_tool that sleeps: call_tool(timeout=0.05) raises MCPClientTimeoutError quickly;
    # timeout=None waits; tokenless _ensure_session still passes timeout and response event_hooks to httpx.AsyncClient

def test_resolve_principal_supports_fastmcp_session_state_fallback(monkeypatch) -> None:
    # no contextvar set; fake FastMCP context get_state("principal") returns Principal.to_dict() -> resolve_principal() returns Principal
    # contextvar-seeded principal wins; both missing -> None
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `cd mcp-common && uv run pytest tests/auth/test_local_token.py tests/clients/test_common_mcp_client_helpers.py -v`
Expected: FAIL (`ImportError` / missing module).

- [x] **Step 3: Implement the token store, provider, resolver, and helpers**

`local_token.py`: JSON schema `{"version": 1, "tokens": {<sha256>: {"component","token_id","permissions","created_at","expires_at","revoked_at"}}}`; atomic temp + fsync + `os.replace`; refuse files/dirs with group/other bits or wrong owner; `os.lstat` and reject symlinks/non-regular; plaintext token created with `os.open(..., O_CREAT|O_EXCL|O_WRONLY, 0o600)` then atomic replace for rotation; `component` validated by `COMPONENT_RE`; permissions validated against `Permission` values, non-empty, deduped (any non-empty subset valid, including write-only); `expires_at` ISO UTC, inclusive expiry (`now >= expires_at`); `ttl_days=None` writes `expires_at: null`, provider maps it to fixed `datetime(9999,12,31,tzinfo=UTC)`. Provider re-stats and validates permissions/owner/symlink on every `verify_token` and offloads the synchronous `lstat`/read/cache-key work via `asyncio.to_thread` (same for `health()`), caches parsed JSON on `(st_ino, st_mode, st_uid, st_ctime_ns, st_mtime_ns, st_size)`, treats missing/empty/corrupt/unsafe as auth failures (never JSONDecodeError), rejects unknown permission strings with `TokenInvalidError`, returns `Principal(issuer="oneiric-local", subject=component, permissions=frozenset(...), expires_at=..., raw_claims={"component":..., "token_id":..., "auth_provider":"local_token"})`, never logs token/hash. `health()` returns `ProviderHealth(name="local_token", state="healthy", ...)` if registry readable/valid, or `state="dead"` with generic `last_error` otherwise (no path/token/hash). Add public `async resolve_principal()` (shared with decorator), `tool_result_payload` (empty/non-dict safe), loopback guard in `CommonMCPClient.__init__`, `MCPClientConnectionError` (including the SDK connect-failure `CancelledError`/cancel-scope path while re-raising genuine external cancellation), per-call timeout enforcement, and client HTTP timeout/event hooks regardless of token. Resolve service tokens from async callers with `await asyncio.to_thread(resolve_service_token, ...)`.

- [x] **Step 4: Run the tests to verify they pass**

Run: `cd mcp-common && uv run pytest tests/auth/test_local_token.py tests/clients/test_common_mcp_client_helpers.py -v`
Expected: PASS; `uv run ruff check mcp_common tests` clean.

- [x] **Step 5: Commit**

```bash
cd mcp-common
git add mcp_common/auth/local_token.py mcp_common/auth/providers/local_token.py mcp_common/auth/exceptions.py mcp_common/auth/context.py mcp_common/clients/common_mcp_client.py tests/auth/test_local_token.py tests/clients/test_common_mcp_client_helpers.py
git commit -m "feat(auth): add local token provider, resolver, and MCP result helper"
```

**Landed (2026-12-27):** `mcp-common` local `main` carries Task 1 as squash-merge `54bdbcf` (`merge: feat/plan16-task1-local-token -> main`); its tree is identical to branch tip `eb46d65` ("validate local token registry directory"), which sits on `2522a02`. Steps 1–5 are done. The release that would carry this work is still gated — see Task 2.

______________________________________________________________________

### Task 2: mcp-common config validation + release 0.38.0 (operator-gated publish)

**Files:**

- Modify: `mcp-common/mcp_common/auth/identity.py` (`IdentityProviderSpec.type` Literal adds `"local_token"`)
- Modify: `mcp-common/mcp_common/auth/config.py` (`IdentityProviderConfig.type` Literal adds `"local_token"`)
- Modify: `mcp-common/pyproject.toml` (version `0.37.4` → `0.38.0`)
- Modify: `mcp-common/CHANGELOG.md`
- Test: `mcp-common/tests/auth/test_identity.py`, `mcp-common/tests/auth/test_config.py`

**Interfaces:**

- Consumes: Task 1 types; existing `AuthConfig` / `IdentityProviderSpec` / `validate_auth_config`.

- Produces: `validate_auth_config` accepts enabled auth with `identity_providers={"local_token": IdentityProviderSpec(type="local_token")}` and no secret; `validate_auth_config` does not require the `tokens_file` to exist.

- [x] **Step 1: Write the failing tests**

```python
def test_validate_auth_config_accepts_local_token_without_secret() -> None:
    cfg = AuthConfig(service_name="oneiric", enabled=True, default_provider="local_token",
                     trusted_issuers=["oneiric-local"],
                     identity_providers={"local_token": IdentityProviderSpec(type="local_token")})
    validate_auth_config(cfg)  # does not raise

def test_identity_provider_config_accepts_local_token_type() -> None:
    IdentityProviderConfig(name="local_token", type="local_token")
```

- [x] **Step 2: Run to verify failure**

Run: `cd mcp-common && uv run pytest tests/auth/test_identity.py tests/auth/test_config.py -k local_token -v`
Expected: FAIL with `ValidationError` / validator rejection.

- [x] **Step 3: Implement the Literal additions, bump version, update CHANGELOG**

Add `"local_token"` in both Literals; bump to `0.38.0`; CHANGELOG bullet names `LocalTokenIdentityProvider`, `resolve_service_token`, `tool_result_payload`, and the loopback guard. `validate_auth_config` needs no secret for `local_token` (it already only requires one for `jwt`).

- [x] **Step 4: Run the full auth tests and build**

Run: `cd mcp-common && uv run pytest tests/auth/ -q && uv run ruff check mcp_common tests && uv build`
Expected: PASS and a built 0.38.0 artifact.

- [x] **Step 5: Commit**

```bash
cd mcp-common
git add mcp_common/auth/identity.py mcp_common/auth/config.py pyproject.toml CHANGELOG.md tests/auth/test_identity.py tests/auth/test_config.py
git commit -m "feat(auth): validate local_token provider type and release 0.38.0"
```

- [x] **Step 6: Publish gate (stop for operator approval)**

Ask the operator for approval to publish `mcp-common 0.38.0` (`uv publish` / the repo's release flow). Do not publish without approval. If the operator prefers local development instead, they may authorize adding `[tool.uv.sources] mcp-common = { path = "../mcp-common", editable = true }` in the five repos; record that choice before continuing. Tasks 3–13 are blocked until 0.38.0 resolves from the index or a local source.

**Published (2026-12-27):** the operator published `mcp-common 0.40.0`, the first release carrying `local_token`; it is installed and locked in Oneiric, and Oneiric now requires `mcp-common>=0.40.0` (merge `32af65e`).

**Landed (2026-12-27):** `mcp-common` local `main` carries the code half as squash-merge `74c2fa3` (`merge: feat/plan16-task2-local-token-type -> main`, branch tip `05a0e50`): `local_token` is an accepted type in `IdentityProviderSpec` and `IdentityProviderConfig`, with validation tests, and the CHANGELOG entry sits under `## [Unreleased]`. Review verification: 41 focused auth/client tests passed, and ruff, format and ty were clean on the changed files.

**Version and publish semantics:** Steps 3 and 4 are checked for the literals, tests and changelog only. No version bump was made — `mcp-common/pyproject.toml` already declares `0.39.0` — and no version carrying `local_token` has been published: the released `0.39.0` predates this work and the changelog entry is still under `## [Unreleased]`. Step 6 stays open for the operator.

______________________________________________________________________

### Task 3: Oneiric binds the YAML `auth:` block and pins mcp-common 0.38.0

**Files:**

- Modify: `oneiric/oneiric/mcp/config.py` (`OneiricMCPAuthConfig` becomes Pydantic `BaseModel` with `service_name`; keep `from_env(raw: dict[str, Any])`)
- Modify: `oneiric/oneiric/core/_sources.py` (YAML sources strip `profile:` only; env/dotenv sources strip both `auth:` and `profile:`)
- Modify: `oneiric/oneiric/core/config.py` (comments/model_config only)
- Modify: `oneiric/oneiric/cli/mcp.py` (`_load_auth_from_settings` uses `settings.auth.model_dump()`)
- Modify: `oneiric/settings/oneiric.yaml` (auth block from the spec §5.2: `enabled: true`, `service_name: oneiric`, `default_provider: local_token`, `trusted_issuers: [oneiric-local]`, `providers.local_token: {type: local_token, tokens_file: ~/.oneiric/auth/tokens.json}`)
- Modify: `oneiric/pyproject.toml` (`mcp-common>=0.38.0`) and `oneiric/uv.lock` (`uv lock`)
- Test: `oneiric/tests/unit/test_auth_yaml_binding.py` (new), modify `oneiric/tests/unit/test_auth_field_exclusion.py`, `tests/unit/test_oneiric_manifest_source.py`, `tests/unit/test_cli_xdg_loader.py`, `tests/unit/test_load_settings_xdg.py`, `tests/unit/test_core_config.py`, `tests/unit/test_core_config_branches.py`

**Interfaces:**

- Consumes: `load_settings(project_name="oneiric", project_root=...)` layer chain; `OneiricMCPAuthConfig.from_env`.

- Produces: `OneiricMCPAuthConfig(BaseModel)` fields `enabled: bool = False`, `service_name: str = "oneiric"`, `default_provider: str | None = None`, `trusted_issuers: list[str] = []`, `providers: dict[str, dict[str, Any]] = {}`, `model_config = ConfigDict(extra="ignore")`. YAML layers bind `auth:`; env/dotenv sources exclude `auth:` (including nested `ONEIRIC_AUTH__*`), so only `from_env()` applies `ONEIRIC_AUTH_*`.

- [x] **Step 1: Write the failing tests**

```python
def test_yaml_auth_block_binds_from_project_layer(tmp_path) -> None:
    # fixture copies the committed settings/oneiric.yaml into tmp_path/settings/oneiric.yaml
    (tmp_path / "settings").mkdir(parents=True)
    shutil.copy(Path(__file__).resolve().parents[2] / "settings/oneiric.yaml", tmp_path / "settings/oneiric.yaml")
    settings = load_settings(project_name="oneiric", project_root=tmp_path)
    assert settings.auth.enabled is True
    assert settings.auth.service_name == "oneiric"
    assert settings.auth.default_provider == "local_token"
    assert settings.auth.trusted_issuers == ["oneiric-local"]
    assert settings.auth.providers["local_token"]["type"] == "local_token"

def test_committed_settings_file_loads_and_live_shape_validates(tmp_path, monkeypatch) -> None:
    # load the actual settings/oneiric.yaml; also validate the live shape
    # {auth: {enabled: false, service_name: oneiric, providers: {}}} with no ValidationError

def test_xdg_local_auth_overrides_enabled_but_preserves_project_providers(tmp_path, monkeypatch) -> None:
    # XDG local.yaml has only `auth: {enabled: false, providers: {}}`;
    # assert settings.auth.enabled is False and settings.auth.providers["local_token"]["type"] == "local_token"

def test_env_auth_is_excluded_from_sources_including_nested(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("ONEIRIC_AUTH_ENABLED", "true")
    assert load_settings(project_name="oneiric", project_root=tmp_path).auth.enabled is False
    assert OneiricMCPAuthConfig.from_env({"enabled": False}).enabled is True  # single-underscore applies only in from_env
    monkeypatch.delenv("ONEIRIC_AUTH_ENABLED")
    monkeypatch.setenv("ONEIRIC_AUTH__ENABLED", "true")
    settings = load_settings(project_name="oneiric", project_root=tmp_path)
    assert settings.auth.enabled is False
    assert OneiricMCPAuthConfig.from_env(settings.auth.model_dump()).enabled is False  # nested form never binds

def test_profile_is_still_stripped_from_yaml_and_env(tmp_path, monkeypatch) -> None:
    ...  # ONEIRIC_PROFILE=serverless and profile YAML do not raise
```

Update existing tests: `test_auth_field_exclusion.py` (env exclusion still holds), `test_oneiric_manifest_source.py` (strip_auth env helper still removes auth+profile; YAML wrapper now removes only profile), `test_cli_xdg_loader.py` (expect XDG auth block to bind now; update the provider_configs test to `extra="ignore"` behavior and `_load_auth_from_settings` to `model_dump`), `test_load_settings_xdg.py` / `test_core_config*.py` for the Pydantic model.

- [x] **Step 2: Run to verify failure**

Run: `cd oneiric && uv run pytest tests/unit/test_auth_yaml_binding.py tests/unit/test_auth_field_exclusion.py tests/unit/test_oneiric_manifest_source.py tests/unit/test_cli_xdg_loader.py -v`
Expected: FAIL (YAML auth not bound / old expectations).

- [x] **Step 3: Implement the Pydantic model, source split, and pin bump**

Model fields and config above. Split `_sources.py` helpers: YAML wrappers (`_AuthExcludingYamlSource`) pop only `profile`; env/dotenv wrappers continue to pop `auth` and `profile`; keep `strip_auth` for the env helper and update its docstring/tests. `_load_auth_from_settings` uses `settings.auth.model_dump()`. Add the auth block to committed `settings/oneiric.yaml`. Bump `mcp-common>=0.38.0` in `oneiric/pyproject.toml` and regenerate `uv.lock`. Do **not** restart the live Oneiric service while implementing Tasks 3–13; it is restarted only in Task 14 after the live YAML backup and migration.

- [x] **Step 4: Run to verify pass**

Run: `cd oneiric && uv run pytest tests/unit/test_auth_yaml_binding.py tests/unit/test_auth_field_exclusion.py tests/unit/test_oneiric_manifest_source.py tests/unit/test_cli_xdg_loader.py tests/unit/test_load_settings_xdg.py tests/unit/test_core_config.py tests/unit/test_core_config_branches.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
cd oneiric
git add oneiric/mcp/config.py oneiric/core/_sources.py oneiric/core/config.py oneiric/cli/mcp.py settings/oneiric.yaml pyproject.toml uv.lock tests/unit/test_auth_yaml_binding.py tests/unit/test_auth_field_exclusion.py tests/unit/test_oneiric_manifest_source.py tests/unit/test_cli_xdg_loader.py tests/unit/test_load_settings_xdg.py tests/unit/test_core_config.py tests/unit/test_core_config_branches.py
git commit -m "feat(config): bind auth block from YAML layers and pin mcp-common 0.38.0"
```

**Landed (2026-12-27):** `oneiric` local `main` carries Task 3 as squash-merge `a110d94` (`merge: feat/plan16-task3-auth-yaml -> main`); its tree is identical to branch tip `94c0fc7` ("bind the auth block from the YAML layers"). YAML `auth:` now binds through the Pydantic `OneiricMCPAuthConfig`, the source split strips only `profile` from YAML while env and dotenv sources still strip `auth` and `profile`, the committed `settings/oneiric.yaml` carries the auth block, and `_load_auth_from_settings` reads `settings.auth.model_dump()`. Review verification: 35 focused tests passed after the rebase.

**Pin deviation:** the `mcp-common` floor was left at `>=0.39.0` — already above this plan's `0.38.0`, so lowering it would regress the floor — and `oneiric/uv.lock` was not touched. No live `~/.config/oneiric/local.yaml` edit and no Oneiric restart; the running process predates the merge.

**Floor follow-up (2026-12-27):** after `mcp-common 0.40.0` published `local_token` and Task 5 wired it, Oneiric's floor was raised to `mcp-common>=0.40.0` in merge `32af65e` (`pyproject.toml` and `uv.lock`); this supersedes the `>=0.39.0` pin deviation above.

______________________________________________________________________

### Task 4: Oneiric `auth` CLI, auth docs, and token provisioning

**Files:**

- Create: `oneiric/oneiric/cli/auth.py`
- Modify: `oneiric/oneiric/cli/__init__.py` (register `auth_app` under `"auth"`)
- Modify: `oneiric/docs/operations/oneiric-auth.md` (local tokens, CLI, rotation/revocation, permissions, single-underscore env contract, auth can no longer be disabled, loopback trust boundary, anonymous other write tools + tamperable declared fields, single-user assumption)
- Test: `oneiric/tests/cli/test_auth_cli.py`

**Interfaces:**

- Consumes: Task 1 `mcp_common.auth.local_token.{issue_local_token, revoke_local_token, list_local_tokens}`.

- Produces: `oneiric auth issue-token --component <name> [--permission <p> ...] [--ttl-days N] [--keep-old] [--tokens-file PATH] [--out-dir PATH]`; `list-tokens [--tokens-file PATH]`; `revoke-token [--component <name>] [--token-id <id>] [--tokens-file PATH]`. Defaults expand `~`; `--out-dir` defaults to `<tokens-file parent>/tokens.d`.

- [x] **Step 1: Write the failing tests**

```python
def test_issue_token_defaults_validate_permissions_and_hide_secret(tmp_path) -> None:
    # exit 0; output contains token_id + token file path; no onr_ token or 64-hex hash in stdout
    # default permissions read+write; token file mode 0600, tokens dir 0700
    # --permission admin -> non-zero exit, no token file written
    # --ttl-days -1 -> non-zero exit, no token file written
    # --component ../escape -> non-zero exit

def test_issue_token_rotates_unless_keep_old_and_list_omits_hash(tmp_path) -> None:
    # issue, capture old; issue again (default) -> old provider verify rejected, new accepted
    # keep-old -> both accepted; list-tokens shows token ids/metadata, no hashes/tokens

def test_revoke_token_by_component_and_token_id(tmp_path) -> None:
    # revoke --token-id revokes one; revoke --component revokes all active; unknown exits non-zero

def test_issue_token_refuses_permissive_tokens_file_or_dir(tmp_path) -> None:
    # precreate tokens.json 0644, tokens.d 0755, wrong-owner file/dir, or symlinked --tokens-file/--out-dir
    # -> non-zero exit with permission error; parent ~/.oneiric/auth must be 0700 (or tightened)
```

- [x] **Step 2: Run to verify failure**

Run: `cd oneiric && uv run pytest tests/cli/test_auth_cli.py -v`
Expected: FAIL (no `auth` command).

- [x] **Step 3: Implement the Typer sub-app and update docs**

Use `.expanduser()` on every Path option; validate components, permissions, and non-negative `--ttl-days` via Task 1 helpers; output token id, component, permissions, expiry, and path only. Update the auth guide (state that `auth.enabled=false` now refuses to start and why; rotation/revocation; env-var contract; the auth block must be replaced wholesale with only `type`/`tokens_file` under `providers.local_token`; anonymous store_adapter can still alter declared fields of any record but never `runtime_facts` — see the Task 6 regression test; tokens are same-user files).

- [x] **Step 4: Run to verify pass**

Run: `cd oneiric && uv run pytest tests/cli/test_auth_cli.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
cd oneiric
git add oneiric/cli/auth.py oneiric/cli/__init__.py tests/cli/test_auth_cli.py docs/operations/oneiric-auth.md
git commit -m "feat(cli): add oneiric auth token issue/list/revoke commands"
```

- [x] **Step 6: Provision live tokens (do not edit local.yaml or restart Oneiric yet)**

Run from `~/Projects/oneiric` as the same user that runs Oneiric, after `uv sync` (needed after the Task 3 pin bump):

```bash
uv sync
for c in mahavishnu akosha session-buddy crackerjack; do
  .venv/bin/oneiric auth issue-token --component "$c"
done
.venv/bin/oneiric auth list-tokens
```

Expected: four files under `~/.oneiric/auth/tokens.d/` (0600), `tokens.json` (0600). Do **not** edit `~/.config/oneiric/local.yaml` or restart Oneiric here: the live YAML backup and migration happen in Task 14 Step 1 immediately before the restart (editing earlier puts `type: local_token` in front of pre-Task-5 code, where any restart can fail or restart-loop). Remove any stale `ONEIRIC_MCP_TOKEN*` variables from the four launchd plists/environment now.

**Landed (2026-12-27):** `oneiric` local `main` carries Task 4 as merge `4a5591b` (`merge: feat/plan16-task4-auth-cli -> main`), from commit `b0089e0` ("feat(cli): add oneiric auth token issue/list/revoke commands") plus style commit `e4c7cb3` ("style: format oneiric auth guide"). `oneiric/cli/auth.py` adds `issue-token`, `list-tokens` and `revoke-token`, `auth_app` is registered under `"auth"` in `oneiric/cli/__init__.py`, and `docs/operations/oneiric-auth.md` is updated. Review verification: `tests/cli/test_auth_cli.py` — 8 tests passed; ruff and ty clean on the changed files.

**Step 6 run (2026-12-27):** live local-token credentials were provisioned for `mahavishnu`, `akosha`, `session-buddy`, and `crackerjack` under `~/.oneiric/auth/tokens.d/` (0600), with `~/.oneiric/auth/tokens.json` (0600) and the local-token provider configured in `~/.config/oneiric/local.yaml` (backup at `~/.config/oneiric/local.yaml.bak`). Task 6 had already landed, so the auth guide's `store_adapter`/`runtime_facts` behaviour is live.

______________________________________________________________________

### Task 5: Oneiric provider wiring, tool classification, and fail-fast startup

**Files:**

- Modify: `oneiric/oneiric/mcp/config.py` (move provider factory builder here from `cli/mcp.py`; `load_auth_config` uses `cfg.service_name`, requires a configured provider `type`, rejects unknown provider config/factory names, constructs `LocalTokenIdentityProvider` without `trusted_issuers`, rejects unknown keys in the provider block, expands `tokens_file`)
- Modify: `oneiric/oneiric/cli/mcp.py` (`start` uses the factories from `oneiric.mcp.config`; `_load_auth_from_settings` unchanged interface)
- Modify: `oneiric/scripts/launch_mcp.py` (`build_server` uses the same factories)
- Modify: `oneiric/oneiric/mcp/server.py` (all `@require_auth` decorators: `oneiric_report_runtime` keeps `allow_anonymous=False`; every other tool gets literal `allow_anonymous=True`; `build_mcp_server` raises `RuntimeError` naming `~/.config/oneiric/local.yaml` / `settings/oneiric.yaml` when disabled or no providers)
- Test: `oneiric/tests/mcp/test_server.py`, `oneiric/tests/mcp/test_auth_integration.py`, `oneiric/tests/cli/test_mcp_cli.py`, create `oneiric/tests/unit/test_auth_wiring.py`, modify `oneiric/tests/integration/test_oneiric_mcp_e2e.py`, `oneiric/tests/integration/test_health_e2e.py`

**Interfaces:**

- Consumes: Tasks 1–4; `LocalTokenIdentityProvider`; existing `build_mcp_server` signature (kept sync).

- Produces: `oneiric.mcp.config.build_provider_factories() -> dict[str, Callable[[dict[str, Any]], IdentityProvider]]`; `load_auth_config(cfg, *, provider_factories) -> tuple[AuthConfig, dict[str, IdentityProvider]]`; `build_mcp_server(...)` raises on disabled auth or empty providers.

- [x] **Step 1: Write the failing tests**

```python
def test_build_mcp_server_refuses_auth_disabled_and_empty_providers_separately() -> None:
    # enabled=False -> RuntimeError mentioning auth and config path;
    # enabled=True, providers={} -> RuntimeError mentioning providers/config path

def test_load_auth_config_requires_configured_type_and_rejects_unknowns() -> None:
    # providers.local_token without type -> ValueError;
    # providers.typo not in factories -> ValueError;
    # default_provider not in providers -> ValueError

def test_load_auth_config_uses_local_token_provider_and_expands_tokens_file(tmp_path) -> None:
    cfg = OneiricMCPAuthConfig(enabled=True, service_name="oneiric", default_provider="local_token",
                               trusted_issuers=["oneiric-local"],
                               providers={"local_token": {"type": "local_token", "tokens_file": "~/t.json"}})
    auth_cfg, providers = load_auth_config(cfg, provider_factories=build_provider_factories())
    assert auth_cfg.identity_providers["local_token"].type == "local_token"
    provider = providers["local_token"]
    assert isinstance(provider, LocalTokenIdentityProvider)
    assert provider.tokens_file == Path("~/t.json").expanduser()
    bad = OneiricMCPAuthConfig(enabled=True, service_name="oneiric", default_provider="local_token",
                               trusted_issuers=["oneiric-local"],
                               providers={"local_token": {"type": "local_token", "token_file": "~/t.json"}})
    with pytest.raises(ValueError):
        load_auth_config(bad, provider_factories=build_provider_factories())

def test_launch_build_server_uses_factories_and_env_override() -> None:
    # launch_mcp.build_server() uses build_provider_factories; ONEIRIC_AUTH_ENABLED=false -> startup RuntimeError

def test_server_starts_with_missing_tokens_file_and_rejects_unknown_token(tmp_path) -> None:
    # provider ctor does no I/O; build_mcp_server succeeds with tokens_file pointing at missing path

def test_tool_classification_snapshot(monkeypatch) -> None:
    # monkeypatch oneiric.mcp.server.require_auth to record (func_name, permission, allow_anonymous) during build;
    # assert only oneiric_report_runtime has allow_anonymous=False; assert every recorded permission too:
    # read tools READ; write tools WRITE (a mis-declared permission must fail the snapshot)

def test_read_and_write_tools_allow_anonymous_but_enforce_present_principal_permissions() -> None:
    # anonymous read + non-report write succeed; write-only principal on READ tool raises InsufficientPermissionError;
    # anonymous report raises AuthenticationRequiredError; read-only principal on report fails
```

- [x] **Step 2: Run to verify failure**

Run: `cd oneiric && uv run pytest tests/unit/test_auth_wiring.py tests/mcp/test_server.py tests/cli/test_mcp_cli.py -v`
Expected: FAIL (no fail-fast, old decorators, hardcoded jwt type).

- [x] **Step 3: Implement wiring, validation, and classification**

`build_provider_factories` returns `{"local_token": lambda raw: LocalTokenIdentityProvider(name="local_token", tokens_file=Path(raw.get("tokens_file", "~/.oneiric/auth/tokens.json")).expanduser())}`; reject keys other than `type`/`tokens_file`; `load_auth_config` requires `type` on each provider block, validates it against `IdentityProviderSpec` Literal, rejects extra provider names in `cfg.providers` or missing factory config, uses `cfg.service_name`. `build_mcp_server` raises with both config file paths in the message when `not auth_config.enabled or not providers`. Replace every `allow_anonymous=not auth_enabled` with `allow_anonymous=True`, leaving `oneiric_report_runtime` at `False`. Grep all `build_mcp_server(`/`_load_auth_from_settings(` callers to confirm the enumerated test/caller list is complete (no other entry point bypasses fail-fast). Update all server-building tests to pass an explicit auth-enabled config/provider (or a seeded local token) rather than relying on disabled auth. Note: tools registered through `mcp_common.agents_tools` carry no `@require_auth` decorators and therefore remain anonymous; document that in the auth guide and keep the classification snapshot scoped to decorated Oneiric substrate/adapter tools.

- [x] **Step 4: Run to verify pass**

Run: `cd oneiric && uv run pytest tests/unit/test_auth_wiring.py tests/mcp/test_server.py tests/mcp/test_auth_integration.py tests/cli/test_mcp_cli.py tests/integration/test_oneiric_mcp_e2e.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
cd oneiric
git add oneiric/mcp/config.py oneiric/cli/mcp.py scripts/launch_mcp.py oneiric/mcp/server.py tests/unit/test_auth_wiring.py tests/mcp/test_server.py tests/mcp/test_auth_integration.py tests/cli/test_mcp_cli.py tests/integration/test_oneiric_mcp_e2e.py tests/integration/test_health_e2e.py
git commit -m "feat(auth): wire local token provider and classify tool auth explicitly"
```

**Landed (2026-12-27):** `oneiric` local `main` carries Task 5 as merge `5c72701` (`merge: feat/plan16-task5-provider-wiring -> main`), from commit `15bd18b` ("feat(auth): wire local token provider and classify tool auth explicitly") plus style/lint commit `9bcce71` ("style: clean touched auth wiring test lint and formatting"). `oneiric/mcp/config.py` now exposes `build_provider_factories()` and wires the `local_token` provider, `load_auth_config` uses `cfg.service_name` and validates provider blocks explicitly, and `build_mcp_server` fails fast on disabled auth or empty providers. Every `@require_auth` decorator in `oneiric/mcp/server.py` carries a literal `allow_anonymous=True` except `oneiric_report_runtime`, which stays `False`; `oneiric/cli/mcp.py` and `scripts/launch_mcp.py` both build through the shared factories. Tests were added and updated: new `tests/unit/test_auth_wiring.py`, plus `tests/mcp/test_server.py`, `tests/mcp/test_auth_integration.py`, `tests/cli/test_mcp_cli.py` and the integration suites (`test_oneiric_mcp_e2e.py`, `test_health_e2e.py`, `test_oneiric_mcp_starts_via_xdg.py`, `test_oneiric_report_runtime_e2e.py`); `docs/operations/oneiric-auth.md` was updated again. Review verification: 48 focused tests passed (auth wiring, server, MCP CLI, auth CLI) and ruff/format clean on the changed files. A wider subagent run reported 109 focused tests with 3 pre-existing FastMCP masking failures and full-suite baseline failures; those are not fixed by this task. The merge preflight emitted a non-fatal warning because the mirrored environment lacked the `mcp-common` `local_token` import; the merge completed as `5c72701`. No version bump, publish, push, restart, or live config edit.

______________________________________________________________________

### Task 6: Adapter record provenance, builtin catalog seeding, runtime auto-register

**Files:**

- Modify: `oneiric/oneiric/mcp/adapter_registry.py`
- Create: `oneiric/oneiric/mcp/catalog_sync.py`
- Modify: `oneiric/oneiric/mcp/server.py` (`build_mcp_server(..., seed_builtin_catalog: bool = True)` calls the sync seeder best-effort)
- Modify: `oneiric/docs/substrate.md` (builtin seeding, two namespaces, `origin`, `reported_by`, auto-register, `runtime_reported_at`, corrupt-registry behavior, single-writer assumption, catalog-only not resolution)
- Test: `oneiric/tests/unit/test_adapter_registry_runtime_facts.py`, create `oneiric/tests/unit/test_catalog_sync.py`, add an autouse `oneiric/tests/conftest.py` fixture redirecting the default registry root to `tmp_path`, modify existing server-building tests to inject tmp registry or `seed_builtin_catalog=False`

**Interfaces:**

- Consumes: `oneiric.adapters.bootstrap.builtin_adapter_metadata()`; existing `OneiricAdapterRegistry` (`threading.Lock`, atomic_write_text).

- Produces:

  - `AdapterRegistryCorruptError(ValueError)` (in `adapter_registry.py`); `_load` raises it on invalid JSON or a non-dict **top-level** document instead of returning `{}` (individual malformed entries still skip with a warning). `__init__` catches it, stores `self._corrupt_error = exc` and sets `self._adapters = {}` so the server still boots; `sync_declared`/`_record_runtime_locked` re-raise the stored/reloaded corrupt error without writing, and reports return `persist_failed`.
  - `AdapterRecord.origin: str = "unknown"`, `AdapterRecord.runtime_reported_at: str | None = None`, `AdapterRecord.reported_by: str | None = None` (serialized in `_save`/`to_dict`; `_load` defaults preserve old files). Legacy `to_dict()` keys before this task: `schema_version, domain, key, provider, version, factory_path, config, dependencies, capabilities, metadata, env, adapter_id, created_at, updated_at, health_status, last_health_check, runtime_facts`.
  - `OneiricAdapterRegistry.sync_declared(entries: Sequence[dict[str, Any]]) -> tuple[int, int]` — **synchronous**; starts with `self._adapters = self._load()` under one `with self._lock:` critical section and ends with `self._save()`; returns `(created, updated)` counting only real changes across `version, factory_path, capabilities, metadata, dependencies` (plus `origin` normalization); never deletes; preserves `config`, `env`, `version_history`, `runtime_facts`, `runtime_reported_at`, `reported_by`, `health_status`, `last_health_check`, `created_at`; merges `metadata` as `{**existing.metadata, **declared_metadata}` (declared keys update, user extras preserved); existing `origin` in `("", "unknown")` for an id present in the builtin catalog is normalized to `"builtin"` (counted as updated); non-empty existing origin (`"stored"`, `"reported"`) is preserved; new entries get `origin="builtin"`; saves only when changed.
  - `store_adapter_async` sets `origin="stored"` for newly created records and preserves existing origin/runtime fields on update; add a regression test.
  - `async sync_declared_async(...) -> tuple[int, int]` = single `asyncio.to_thread(self.sync_declared, entries)`.
  - `async record_runtime_facts_async(*, domain, key, provider, runtime_facts, caller_component) -> tuple[str, bool, int]` — sync `_record_runtime_locked` under one lock (also starts with `self._adapters = self._load()` and ends with `_save()`); returns `(adapter_id, created, entities_count)` where `entities_count` is computed in the same critical section; auto-creates a full record with all legacy keys at defaults plus `origin="reported"`, `reported_by=caller_component`, `runtime_reported_at = _now_iso()`, `runtime_facts` sanitized via `_sanitize_runtime_facts`; preserves existing origin/reported_by on existing records (only sets `reported_by` when previously empty); `caller_component` is persisted as `reported_by`.
  - `async count_with_runtime_facts_async() -> int` — counts records whose `runtime_facts` dict is non-empty (regardless of origin); kept for tests/reporting; the tool uses the atomic count from `record_runtime_facts_async`.
  - `catalog_sync.py`: `builtin_catalog_entries() -> list[dict[str, Any]]` (domain `"adapter"`, key `category`, provider `provider`; `factory_path` uses `split_import_path()` to strip whitespace and normalize `module: Class`/dotted strings to dotted `module.Class`, callables to `module.qualname`; `metadata` is JSON primitives only — `description`, `owner`, `requires_secrets`, `category=category`, `settings_model=settings_model_path(settings_model)` (dotted, no spaces) — excludes `factory`/`health` callables and class objects; skips underivable entries with a warning; ids unique by `(domain,key,provider)`). `sync_builtin_catalog(registry)` is **synchronous** and on `AdapterRegistryCorruptError` logs a warning and returns `(0, 0)` without writing; `record_runtime_facts_async` propagates the corrupt error. Ensure `list_adapters_async(category=...)` finds seeded builtins via `metadata["category"]` (optionally fall back to `key` when `domain=="adapter"`).

- [x] **Step 1: Write the failing tests**

```python
async def test_sync_builtin_catalog_is_idempotent_and_uses_dynamic_count(tmp_path) -> None:
    registry = OneiricAdapterRegistry(root=tmp_path)
    entries = builtin_catalog_entries()
    expected = len(entries)
    assert expected >= 59  # 59 on 2026-12-20; unique (domain,key,provider) ids
    first = sync_builtin_catalog(registry)
    second = sync_builtin_catalog(registry)
    assert first == (expected, 0) and second == (0, 0)
    data = json.loads((tmp_path / "adapter_registry.json").read_text())
    assert len(data) == expected and all(v["origin"] == "builtin" for v in data.values())
    sample = next(iter(data.values()))
    assert "." in sample["factory_path"] and ":" not in sample["factory_path"] and " " not in sample["factory_path"]
    assert sample["metadata"]["category"] == sample["key"]
    assert json.loads(json.dumps(sample["metadata"])) == sample["metadata"]  # JSON primitives only

def test_builtin_factory_path_strips_space_after_colon() -> None:
    # metadata for storage/local has factory 'oneiric.adapters.storage.local: LocalStorageAdapter';
    # builtin_catalog_entries() yields 'oneiric.adapters.storage.local.LocalStorageAdapter',
    # importable by split_import_path and _import_factory; settings_model is dotted without spaces

def test_list_adapters_category_filter_finds_seeded_builtins(tmp_path) -> None:
    # seed; list_adapters_async(category="cache") returns only cache builtins (len > 0)

async def test_reseed_after_restart_preserves_facts_origin_reported_by_and_user_entries(tmp_path) -> None:
    # seed; record_runtime_facts on one existing builtin id (adapter:<cat>:<prov>); store_adapter a custom record;
    # construct a NEW registry instance on same root; re-seed;
    # assert builtin id still origin builtin + runtime_facts/runtime_reported_at/reported_by + health_status/last_health_check preserved;
    # custom entry and engine:prefect:prefect reported entry survive sync

async def test_legacy_record_without_origin_becomes_builtin_on_sync(tmp_path) -> None:
    # write a pre-task record (no origin field) whose id is a builtin catalog id; seed -> origin == "builtin", updated >= 1

async def test_record_runtime_facts_auto_registers_full_record(tmp_path) -> None:
    adapter_id, created, count = await registry.record_runtime_facts_async(
        domain="component", key="crackerjack", provider="crackerjack", runtime_facts={"tools": 3}, caller_component="crackerjack")
    assert adapter_id == "component:crackerjack:crackerjack" and created is True and count == 1
    record = json.loads((tmp_path / "adapter_registry.json").read_text())[adapter_id]
    assert record["origin"] == "reported" and record["reported_by"] == "crackerjack" and record["runtime_reported_at"]
    full = await registry.get_adapter_async(domain="component", key="crackerjack", provider="crackerjack")
    assert {"schema_version", "adapter_id", "domain", "key", "provider", "version", "factory_path", "config",
            "dependencies", "capabilities", "metadata", "env", "created_at", "updated_at", "health_status",
            "last_health_check", "runtime_facts"}.issubset(full)  # raw file omits schema_version/adapter_id; API includes them

def test_store_adapter_sets_origin_stored_and_update_preserves_runtime_fields(tmp_path) -> None:
    # new store_adapter record -> origin "stored"; after a runtime report on it, store_adapter update keeps origin/runtime_facts

def test_corrupt_registry_starts_but_never_overwrites_and_report_fails(tmp_path) -> None:
    # invalid JSON: constructing OneiricAdapterRegistry(root=tmp_path) succeeds; sync_builtin_catalog logs and
    # leaves file bytes unchanged; record_runtime_facts_async raises AdapterRegistryCorruptError;
    # build_mcp_server(adapter_registry=...) still returns; one malformed entry among valid entries is skipped with warning

def test_build_mcp_server_with_corrupt_registry_starts_and_reports_persist_failed(tmp_path) -> None:
    # corrupt adapter_registry.json; build_mcp_server succeeds; report tool returns persist_failed

async def test_set_runtime_facts_still_raises_and_store_adapter_cannot_touch_runtime_facts(tmp_path) -> None:
    with pytest.raises(KeyError):
        await OneiricAdapterRegistry(root=tmp_path).set_runtime_facts_async(domain="c", key="x", provider="x", runtime_facts={})
    # store_adapter_async has no runtime_facts parameter; a record's runtime_facts/runtime_reported_at/origin survive update_version

async def test_count_with_runtime_facts_counts_non_empty_facts(tmp_path) -> None:
    # seeded builtins count 0; after one report count 1; empty facts record counts 0

async def test_concurrent_record_runtime_facts_do_not_lose_entries(tmp_path) -> None:
    results = await asyncio.wait_for(asyncio.gather(*[registry.record_runtime_facts_async(
        domain="component", key=f"c{i}", provider=f"c{i}", runtime_facts={"i": i}, caller_component="x") for i in range(20)]), timeout=10)
    assert await registry.count_with_runtime_facts_async() == 20
    assert sorted(r[2] for r in results) == list(range(1, 21))  # counts computed inside the lock

async def test_seed_then_report_same_instance_reloads_and_keeps_builtins(tmp_path) -> None:
    # seed via registry; record via SAME instance; reload JSON -> expected builtins + reported entry

async def test_concurrent_seed_and_report_do_not_lose_entries(tmp_path) -> None:
    # await asyncio.gather(asyncio.to_thread(sync_builtin_catalog, registry), registry.record_runtime_facts_async(...))
    # both survive on disk

async def test_sync_declared_does_not_overwrite_corrupt_registry(tmp_path) -> None:
    # write invalid JSON; sync_builtin_catalog logs and does not overwrite; record_runtime_facts_async raises AdapterRegistryCorruptError

async def test_underivable_builtin_entries_skipped_with_warning(monkeypatch, tmp_path) -> None:
    # monkeypatch builtin_adapter_metadata to include a bad entry; builtin_catalog_entries skips it; sync still succeeds

def test_sync_builtin_catalog_failure_does_not_break_build_mcp_server(monkeypatch, tmp_path) -> None:
    # monkeypatch sync_builtin_catalog to raise; build_mcp_server still returns a server (warning logged)
```

- [x] **Step 2: Run to verify failure**

Run: `cd oneiric && uv run pytest tests/unit/test_catalog_sync.py tests/unit/test_adapter_registry_runtime_facts.py -v`
Expected: FAIL (missing methods/fields/module).

- [x] **Step 3: Implement sync registry methods, catalog sync, and boot hook**

Keep load-modify-save inside one synchronous function under `with self._lock:` and call it via one `asyncio.to_thread`; both `sync_declared` and `_record_runtime_locked` must begin with `self._adapters = self._load()` and end with `self._save()` so the in-memory map never diverges from disk. `_load` raises `AdapterRegistryCorruptError` only on invalid JSON/non-dict top-level (malformed individual entries skip with a warning); `__init__` catches and records the corrupt state so boot/construction succeeds, `sync_builtin_catalog` catches it and logs without writing, while `record_runtime_facts_async` propagates it and the tool returns `persist_failed`. `build_mcp_server` calls `sync_builtin_catalog(resolved_registry)` synchronously inside `try/except Exception` (log warning; never fail boot) when `seed_builtin_catalog` is true; corrupt resolution is also inside that guard, and `build_mcp_server(adapter_registry=...)` must start around a corrupt file. Normalize builtin `factory_path` via `split_import_path()` (strip whitespace, colon/dotted → dotted) and `settings_model_path()`; include `metadata["category"]`; preserve user `metadata` extras/config/env/version_history while updating declared fields; set `origin="stored"` on new `store_adapter_async` records; preserve `reported_by` alongside `origin`/`runtime_reported_at`; add the `store_adapter` cannot-set-runtime-facts regression test. Update existing `build_mcp_server` test callers (`tests/mcp/*`, `tests/integration/*`) to inject a tmp-rooted registry or pass `seed_builtin_catalog=False`, and add an autouse conftest fixture guarding the default registry root so tests never write `~/.oneiric/adapter_registry.json`. Update `docs/substrate.md` including the two namespaces, cardinality change, corrupt-registry behavior, and single-writer assumption.

- [x] **Step 4: Run to verify pass**

Run: `cd oneiric && uv run pytest tests/unit/test_catalog_sync.py tests/unit/test_adapter_registry_runtime_facts.py tests/mcp/test_server.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
cd oneiric
git add oneiric/mcp/adapter_registry.py oneiric/mcp/catalog_sync.py oneiric/mcp/server.py docs/substrate.md tests/conftest.py tests/unit/test_catalog_sync.py tests/unit/test_adapter_registry_runtime_facts.py tests/mcp/test_server.py
git commit -m "feat(registry): seed builtin adapters synchronously and auto-register reported facts"
```

______________________________________________________________________

### Task 7: `oneiric_report_runtime` principal check and feed recording

**Files:**

- Modify: `oneiric/oneiric/mcp/server.py` (`_register_report_runtime_tool` takes `feeds`; uses `record_runtime_facts_async`; awaits public `resolve_principal()` and checks it is not None and subject matches; validates the component's allowed `(domain,key,provider)` namespace; records feed success/error with `.get`; returns `entities_count`, `created`; safe error codes)
- Test: `oneiric/tests/integration/test_oneiric_report_runtime_e2e.py`, `oneiric/tests/unit/test_adapter_registry_runtime_facts.py`

**Interfaces:**

- Consumes: Task 6 methods; `mcp_common.auth.context.resolve_principal` (async, same fallback path as `@require_auth`); `_record_feed_success(state, entities_count)` / `_record_feed_error(state)`.

- Produces: success `{"success": True, "adapter_id": str, "fact_count": int, "payload_sha256": str, "created": bool, "entities_count": int}` where `fact_count = len(runtime_facts)` and `payload_sha256 = sha256(json.dumps(runtime_facts, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())[:12]` (canonical caller payload); missing principal raises `AuthenticationRequiredError`; subject mismatch returns `{"success": False, "error": "caller_component_mismatch: principal=<sub> caller_component=<arg>"}` and logs a warning; namespace mismatch returns `{"success": False, "error": "report_identity_mismatch"}` and logs a warning (no write, no feed success); persist failure returns `{"success": False, "error": "persist_failed"}` and records a feed error. Allowed namespaces: `mahavishnu → domain="engine" (provider==key)`, `akosha → domain="agent", provider="akosha"`, `session-buddy → domain="component", key=provider="session-buddy"`, `crackerjack → domain="component", key=provider="crackerjack"`; unknown components must use `domain="component"` with `key==provider==caller_component`.

- [x] **Step 1: Write the failing tests**

```python
def test_report_runtime_requires_principal_even_when_called_directly(tmp_path) -> None:
    # no principal seeded; call the undecorated body via getattr(tool.fn, "__wrapped__", tool.fn)
    # so the defensive `await resolve_principal()` check itself raises AuthenticationRequiredError and writes nothing

def test_report_runtime_rejects_caller_component_mismatch(tmp_path, caplog) -> None:
    # principal subject "akosha", caller_component "mahavishnu"
    # -> success False, error includes both subjects, no entry written, warning logged

def test_report_runtime_enforces_component_namespace(tmp_path, caplog) -> None:
    # akosha principal posting domain="engine", key="prefect" -> report_identity_mismatch, no write;
    # unknown component must use domain=component/key==provider==caller_component

def test_report_runtime_records_feed_success_and_returns_count(tmp_path) -> None:
    # feeds = {"runtime_registry": HealthFeedState(ingester_running=True)};
    # success; entities_count == 1, cycles_total == 1, result["entities_count"] == 1
    # second report same id -> created False, entities_count stays 1, cycles_total == 2
    # payload_sha256 recomputes from canonical json of the request runtime_facts

def test_report_runtime_handles_corrupt_registry_and_records_feed_error(tmp_path, caplog) -> None:
    # corrupt adapter_registry.json -> record raises AdapterRegistryCorruptError -> returns
    # {"success": False, "error": "persist_failed"}, feed error recorded, sentinel secret absent from logs/result

def test_report_runtime_without_runtime_feed_key_does_not_crash(tmp_path) -> None:
    # feeds={} -> report succeeds without KeyError
```

- [x] **Step 2: Run to verify failure**

Run: `cd oneiric && uv run pytest tests/integration/test_oneiric_report_runtime_e2e.py tests/unit/test_adapter_registry_runtime_facts.py -v`
Expected: FAIL (no feed updates / no subject check / missing guard).

- [x] **Step 3: Implement report changes**

Use `principal = await resolve_principal()` (not a contextvar-only read, so the FastMCP session-state fallback works and Task 9's HTTP test proves it); if None raise `AuthenticationRequiredError`; if `principal.subject != caller_component` log warning with both and return the mismatch error without writing; validate `(domain, key, provider)` against the component allowlist and return `report_identity_mismatch` on violation. Call `record_runtime_facts_async`; it returns `(adapter_id, created, entities_count)` from one lock; on success get `state = feeds.get("runtime_registry")` and if state call `_record_feed_success(state, entities_count=entities_count)`; catch `Exception` (re-raise `asyncio.CancelledError`), log a safe message without `runtime_facts`/settings/token, call `_record_feed_error(state)` if present, return `persist_failed`. Update audit fields/docstrings; compute `payload_sha256`/`fact_count` as defined above and add a recompute assertion in tests.

- [x] **Step 4: Run to verify pass**

Run: `cd oneiric && uv run pytest tests/integration/test_oneiric_report_runtime_e2e.py tests/unit/test_adapter_registry_runtime_facts.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
cd oneiric
git add oneiric/mcp/server.py tests/integration/test_oneiric_report_runtime_e2e.py tests/unit/test_adapter_registry_runtime_facts.py
git commit -m "feat(mcp): bind report identity and record runtime_registry feed health"
```

**Landed (2026-12-27):** `oneiric` local `main` carries Task 7 as merge `441b5d4` (`merge: exec-index/plan16-task7-report-identity -> main`), from commit `e5c4ae1` ("feat(mcp): bind report identity and record runtime_registry feed health"). The report body re-resolves the principal, enforces `principal.subject == caller_component` and component namespace ownership, returns `created`/`entities_count`/`fact_count`/canonical `payload_sha256`, records the `runtime_registry` feed success or error, and returns `persist_failed` for a corrupt registry. Focused verification: 71 tests passed; ruff, format and ty clean on the three touched files; no docs change in this task.

______________________________________________________________________

### Task 8: Truthful `/health` feeds

**Files:**

- Modify: `oneiric/scripts/launch_mcp.py` (`_build_warm_feeds` returns `runtime_registry: HealthFeedState(ingester_running=True)` and `settings`/`context`/`progress`: `HealthFeedState(ingester_running=False)`; no prewarm success)
- Modify: `oneiric/oneiric/mcp/server.py` (`_resolve_feeds(None)` uses `ingester_running=False` for caller-driven feeds and `True` for `runtime_registry`, matching `_build_warm_feeds`; read_settings/read_context/read_progress stop calling `_record_feed_success`/`_record_feed_error`; `_aggregate_health_status` excludes never-written caller-driven feeds from aggregate+metrics, emits metrics first, then splices Oneiric-local idle entries into a copy of checks)
- Modify: `oneiric/docs/substrate.md` (feed semantics: idle, runtime_registry process-local report state, read failures not recorded, metric behavior)
- Test: `oneiric/tests/unit/test_launch_mcp_warm_feeds.py`, `oneiric/tests/integration/test_health_e2e.py`, `oneiric/tests/integration/test_oneiric_mcp_e2e.py`

**Interfaces:**

- Consumes: `mcp_common.health.feed.{HealthFeedState, is_healthy, StatusValue}`; existing `aggregate_feed_states` (plain dict snapshot).

- Produces: `CALLER_DRIVEN_FEEDS = frozenset({"settings", "context", "progress"})`; a caller-driven feed is idle only when never written (`cycles_total == 0 and last_updated_timestamp is None`; `_record_feed_error` bumps `cycles_total`, so error-only feeds participate); idle entries `{"status":"idle","healthy":False,"reason_codes":["no_producer_caller_driven"],"entities_count":0,"last_updated_timestamp":None,"cycles_total":0,"errors_total":0}` spliced after metrics/HTTP mapping; overall status computed without them while never written.

- [x] **Step 1: Write the failing tests**

```python
def test_fresh_feeds_start_without_prewarmed_success() -> None:
    feeds = _build_warm_feeds()
    assert feeds["runtime_registry"].cycles_total == 0 and feeds["runtime_registry"].entities_count == 0
    assert feeds["runtime_registry"].ingester_running is True
    assert all(feeds[n].ingester_running is False and feeds[n].cycles_total == 0 for n in ("settings", "context", "progress"))

def test_bucket_feeds_report_idle_after_metrics_and_without_raising(monkeypatch) -> None:
    captured = {}
    monkeypatch.setattr(server, "update_health_metrics", lambda **kw: captured.update(kw["snap"]))
    code, body = _aggregate_health_status(_resolve_feeds())
    for name in ("settings", "context", "progress"):
        entry = body["checks"][name]
        assert entry["status"] == "idle" and entry["reason_codes"] == ["no_producer_caller_driven"]
        assert entry["last_updated_timestamp"] is None and entry["errors_total"] == 0
        assert captured["checks"].get(name) is None  # typed snapshot passed to metrics had no idle entry
    assert isinstance(code, int)

def test_bucket_read_tools_do_not_change_feed_cycles() -> None:
    ...  # call read_settings/read_context/read_progress; feed cycles_total stays 0

def test_bucket_write_makes_feed_participate_and_uses_same_instances() -> None:
    ...  # write_context updates the same feed instance; aggregate includes it (not idle) and cycles_total == 1

def test_runtime_registry_feed_degraded_until_first_report_then_healthy() -> None:
    ...  # fresh runtime_registry -> degraded/feed_never_populated; after report -> healthy with entities_count > 0

def test_idle_caller_driven_feeds_do_not_degrade_overall_health_or_metrics(monkeypatch) -> None:
    # runtime_registry healthy + populated, skills_signer healthy, three bucket feeds idle/never-written:
    # aggregate returns HEALTHY/200; captured typed snapshot passed to update_health_metrics contains no "idle" status

def test_resolve_feeds_none_uses_false_for_caller_driven_feeds() -> None:
    feeds = _resolve_feeds(None)
    assert feeds["runtime_registry"].ingester_running is True
    assert all(feeds[n].ingester_running is False for n in ("settings", "context", "progress"))

def test_error_only_caller_driven_feed_participates_instead_of_idle() -> None:
    # call _record_feed_error on a bucket feed -> cycles_total == 1 -> not excluded, degraded reason present

def test_no_strict_health_parser_breaks_on_idle() -> None:
    # audit consumers in mahavishnu/akosha/session-buddy/crackerjack for StatusValue(...)/ReasonCode(...)/
    # "warming_up"/"healthy" comparisons against oneiric /health; update strict parsers here if found
```

Note: downstream `/health` consumer auditing (grep for `StatusValue(...)`, `ReasonCode(...)`, string-literal `"warming_up"`/`"healthy"` checks, and `["healthy"]` aggregation over Oneiric checks) is performed **at the start of Task 8 before implementation**; update any strict parser found here and document in `docs/substrate.md`. Task 14 preflight re-checks and also verifies `ONEIRIC_AUTH_*` env vars in launchd/secrets.env.

- [x] **Step 2: Run to verify failure**

Run: `cd oneiric && uv run pytest tests/unit/test_launch_mcp_warm_feeds.py tests/integration/test_health_e2e.py -v`
Expected: FAIL (prewarmed success; no idle overlay; read cycles).

- [x] **Step 3: Implement feed truthfulness**

Remove the prewarm success loop. In `_aggregate_health_status`: build `aggregate_states` excluding caller-driven feeds that are never written (`cycles_total == 0 and last_updated_timestamp is None`); `snapshot = aggregate_feed_states(aggregate_states, halflife_seconds=halflife)`; compute `status`/`http_code`; call `update_health_metrics` (keyword `snap=`) on this typed snapshot; then build `checks = dict(snapshot["checks"])`, add the idle entries for excluded feeds, and return `(http_code, {**snapshot, "checks": checks})`. `_resolve_feeds(None)` uses `ingester_running=False` for caller-driven feeds and `True` for `runtime_registry` (matching `_build_warm_feeds`) so error-only/halflife behavior agrees across launch paths. `skills_signer` stays projected and participates normally. Remove feed calls from the three read tools only. Update docs, including that `runtime_registry` reflects reports since process start (degraded after restart until a component re-pushes; Task 14 restarts components) and that `healthy: false` on idle entries is intentional.

- [x] **Step 4: Run to verify pass**

Run: `cd oneiric && uv run pytest tests/unit/test_launch_mcp_warm_feeds.py tests/integration/test_health_e2e.py tests/integration/test_oneiric_mcp_e2e.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
cd oneiric
git add scripts/launch_mcp.py oneiric/mcp/server.py docs/substrate.md tests/unit/test_launch_mcp_warm_feeds.py tests/integration/test_health_e2e.py tests/integration/test_oneiric_mcp_e2e.py
git commit -m "fix(health): report caller-driven feeds as idle after metrics and remove fake prewarm"
```

**Landed (2026-12-27):** `oneiric` local `main` carries Task 8 as merge `acce96c` (`merge: exec-index/plan16-task8-truthful-health -> main`), from commit `9c1edde` ("fix(health): report caller-driven feeds as idle after metrics and remove fake prewarm") plus the docs-format commit `f4a7a3f`; 7 files. Nothing is pre-warmed: `_build_warm_feeds` and `_resolve_feeds(None)` both build `runtime_registry` with `ingester_running=True` — degraded / `feed_never_populated` (HTTP 503) until the first report since process start — and the `CALLER_DRIVEN_FEEDS` trio with `ingester_running=False`. A never-written caller-driven feed is excluded from the aggregate and from the typed metrics snapshot, then spliced into a copy of `checks` as `idle` / `no_producer_caller_driven` after metrics are emitted, and the three read tools no longer record feed cycles. Focused verification: 47 passed, 1 xfailed, 8 xpassed; ruff and format clean; the consumer audit found no strict parser needing an update and `docs/substrate.md` records it.

______________________________________________________________________

### Task 9: Oneiric hermetic HTTP wire-contract e2e

**Files:**

- Create: `oneiric/tests/integration/test_oneiric_runtime_http_e2e.py`

**Interfaces:**

- Consumes: Tasks 1–8; `CommonMCPClient` + `tool_result_payload`; `LocalTokenIdentityProvider`; `OneiricAdapterRegistry(root=tmp_path)`; `_build_warm_feeds()`; FastMCP app served by uvicorn on `127.0.0.1` ephemeral port in a background thread with isolated tmp registry/feeds.

- Produces: the cross-repo wire contract test (handshake, auth error surface, report round-trip, catalog shape, concurrency, token rotation, CLI-to-client loop).

- [x] **Step 1: Write the failing tests**

```python
LEGACY_ADAPTER_KEYS = frozenset({"schema_version","domain","key","provider","version","factory_path","config",
    "dependencies","capabilities","metadata","env","adapter_id","created_at","updated_at",
    "health_status","last_health_check","runtime_facts"})

# Fixtures are function-scoped: each test gets its own tmp tokens file/server and a fresh token set.

async def test_handshake_report_roundtrip_and_health_body(e2e_server) -> None:
    # CommonMCPClient(base_url, token=token, timeout=...) -> call_tool("oneiric_report_runtime", five args);
    # ok, payload = tool_result_payload(result); assert ok; registry JSON entry has runtime_facts;
    # GET /health body: checks["runtime_registry"]["status"] == "healthy", entities_count > 0

def test_raw_post_without_handshake_is_rejected(e2e_server) -> None:
    # raw httpx POST tools/call (Content-Type json; Accept both) -> documented SDK status (observe and pin; 400/406/4xx);
    # assert no tool executed and registry unchanged; do not hardcode blindly

async def test_auth_negative_cases_are_mcp_errors_and_anonymous_reads_work(e2e_server, tmp_path) -> None:
    # anonymous report, read-only token, unknown token, revoked token, expired token (ttl_days=-1 or edited expires_at),
    # malformed Authorization header, chmod 0644 tokens.json:
    # each -> HTTP 200 + isError/JSON-RPC error per existing contract (record exact observed surface) and no registry write;
    # oneiric_list_adapters without token still succeeds; restore chmod in finally

async def test_missing_empty_or_corrupt_tokens_file_starts_and_rejects_all_tokens(tmp_path) -> None:
    # fresh server with absent/empty/invalid tokens.json: /health answers, anonymous list succeeds,
    # any bearer report is an MCP error, registry unchanged

async def test_write_only_token_rejected_on_read_tool_but_allowed_for_report(e2e_server) -> None:
    # issue a permissions=("write",) token for akosha; oneiric_list_adapters returns MCP InsufficientPermission error;
    # oneiric_report_runtime with that token succeeds

async def test_token_rotation_reloads_over_http_without_restart(e2e_server) -> None:
    # issue new token for same component (keep_existing=True for the old one if needed);
    # new accepted, old rejected (after default rotation) without server restart

async def test_cli_issued_token_roundtrips_to_common_mcp_client(tmp_path, e2e_server_factory) -> None:
    # run `oneiric auth issue-token ...` CLI against tmp files; start server with that tokens_file;
    # client resolves the token via token_dir=... (or component env var) and succeeds

async def test_parallel_and_sequential_reports_and_registry_integrity(e2e_server, tmp_path) -> None:
    # 20 sequential + 5 concurrent report launches with distinct keys via real CommonMCPClient contexts;
    # all succeed; registry contains all 25 entries; runtime_registry entities_count == 25;
    # each client context exits cleanly and a follow-up call succeeds (assert no leaked sessions where observable)

async def test_list_adapters_legacy_keys_snapshot(e2e_server) -> None:
    # top-level payload has success/count/adapters and count == len(adapters);
    # every listed adapter dict contains all LEGACY_ADAPTER_KEYS; additive origin/runtime_reported_at/reported_by allowed
```

- [x] **Step 2: Run to verify failure**

Run: `cd oneiric && uv run pytest tests/integration/test_oneiric_runtime_http_e2e.py -v`
Expected: FAIL (server harness missing).

- [x] **Step 3: Implement the hermetic harness**

Build the FastMCP app in-process with injected `adapter_registry=OneiricAdapterRegistry(root=tmp_path)`, `health_feeds=_build_warm_feeds()`, auth config + `LocalTokenIdentityProvider(tokens_file=tmp_tokens)`; obtain the ASGI app via FastMCP's HTTP app (e.g. `mcp.http_app()` / streamable-HTTP app), serve it with uvicorn on `127.0.0.1:0` in a background thread with `lifespan="on"` (required for the session manager), capture the actual bound port, and wait for any HTTP response from `/health` (fresh server may return 503 until first report — do not wait for 200). Use function-scoped tokens/server fixtures and restore file modes in `finally`; decode everything with `tool_result_payload`; poll `/health` body for feed assertions. Verify raw-POST/malformed-header statuses against the pinned SDK and assert no session acquired/no registry write.

- [x] **Step 4: Run to verify pass**

Run: `cd oneiric && uv run pytest tests/integration/test_oneiric_runtime_http_e2e.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
cd oneiric
git add tests/integration/test_oneiric_runtime_http_e2e.py
git commit -m "test(mcp): add hermetic HTTP wire-contract e2e for runtime reports"
```

**Landed (2026-12-27):** `oneiric` local `main` carries Task 9 as merge `d99d2f1` (`merge: exec-index/plan16-task9-http-e2e -> main`), from commit `b071bd3` ("test(mcp): add hermetic HTTP wire-contract e2e for runtime reports"); one file created, `tests/integration/test_oneiric_runtime_http_e2e.py` (872 lines, force-added past the repo's `/tests/` ignore rule), and no production code changed. Steps 1–5 are done. The nine tests cover the handshake/report/`/health` body, raw POST without handshake rejected (400 / `-32600`), the auth negative cases, a missing, empty or corrupt tokens file, write-only permissions, token rotation over HTTP without restart, the CLI-issued token round-trip, 25-report registry integrity, and the legacy adapter keys. Focused verification: the new file's 9 tests passed twice; neighbouring suites 53 passed, 1 xfailed, 8 xpassed; ruff check and format clean. No version bump, push, publish, live config edit or restart.

______________________________________________________________________

### Task 10: Akosha runtime push via CommonMCPClient

**Files:**

- Modify: `akosha/akosha/mcp/oneiric_runtime.py`
- Modify: `akosha/pyproject.toml` (`mcp-common>=0.38.0`) and `uv.lock`
- Test: `akosha/tests/test_runtime_facts.py`, `akosha/tests/integration/test_oneiric_transport_roundtrip.py`, `akosha/tests/unit/test_mcp_akosha_tools_runtime.py`, create `akosha/tests/unit/test_oneiric_runtime_client.py`

**Interfaces:**

- Consumes: Task 1 `CommonMCPClient`, `resolve_service_token("akosha")`, `tool_result_payload`; `LocalTokenNotFoundError`, `LocalTokenFilePermissionError`, `MCPClientConnectionError`, `MCPClientError`, `MCPClientTimeoutError`, `MCPClientHTTPError`, `MCPError` (imported from `mcp.shared.exceptions`), and `ValueError` (loopback guard at client construction).

- Produces: `report_runtime_to_oneiric(app: FastMCP) -> None` with one `CommonMCPClient` session for the boot loop; per-call `call_tool(..., timeout=timeout_seconds)`; arguments exactly `{"domain":"agent","key":name,"provider":"akosha","runtime_facts":runtime_facts,"caller_component":"akosha"}`; all failures fail-soft with existing `runtime-push ... status=fail` log; token/headers never logged.

- [x] **Step 1: Write the failing tests**

```python
def test_report_uses_akosha_token_five_arguments_and_timeout(monkeypatch) -> None:
    # fake CommonMCPClient records token, call args, timeout; assert five keys, no envelope, timeout passed

def test_report_fails_soft_on_all_error_channels(monkeypatch, caplog) -> None:
    # LocalTokenNotFoundError, LocalTokenFilePermissionError, CallToolResult(isError=True), payload success False,
    # MCPError, MCPClientTimeoutError, MCPClientHTTPError, MCPClientConnectionError, ValueError (non-loopback URL),
    # session-open failure -> status=fail logged, no raise; sentinel token absent from every log record

def test_operations_use_common_mcp_client_no_raw_httpx() -> None:
    # use AST: no import of httpx/httpx2 in akosha/mcp/oneiric_runtime.py and no "tools/call" string constant;
    # module has no _build_jsonrpc_payload/_build_envelope helpers
```

- [x] **Step 2: Run to verify failure**

Run: `cd akosha && uv run pytest tests/unit/test_oneiric_runtime_client.py tests/test_runtime_facts.py -v`
Expected: FAIL (old raw POST, envelope, no token).

- [x] **Step 3: Implement the swap**

Resolve token inside the try/except via `await asyncio.to_thread(resolve_service_token, "akosha")`; construct and open one `async with CommonMCPClient(oneiric_url, timeout=timeout_seconds, token=token) as client:` inside the try; inside the loop call `_push_one_agent(client, ...)` with five args and `timeout=timeout_seconds`; decode with `tool_result_payload`; catch `LocalTokenNotFoundError`, `LocalTokenFilePermissionError`, `MCPError`, `MCPClientError` (including timeout/HTTP/connection) and `ValueError`, logging fail-soft per agent and continuing; never log token/headers. Update pins/lock.

- [x] **Step 4: Run to verify pass**

Run: `cd akosha && uv run pytest tests/unit/test_oneiric_runtime_client.py tests/test_runtime_facts.py tests/unit/test_mcp_akosha_tools_runtime.py tests/integration/test_oneiric_transport_roundtrip.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
cd akosha
git add akosha/mcp/oneiric_runtime.py pyproject.toml uv.lock tests/unit/test_oneiric_runtime_client.py tests/test_runtime_facts.py tests/unit/test_mcp_akosha_tools_runtime.py tests/integration/test_oneiric_transport_roundtrip.py
git commit -m "feat(mcp): push runtime facts through CommonMCPClient with a service token"
```

______________________________________________________________________

### Task 11: Session-Buddy runtime push via CommonMCPClient

**Files:**

- Modify: `session-buddy/session_buddy/mcp/oneiric_runtime.py`
- Modify: `session-buddy/pyproject.toml` (`mcp-common>=0.38.0`) and `uv.lock`
- Test: `session-buddy/tests/integration/test_session_buddy_pushes_runtime_to_oneiric.py`, `session-buddy/tests/unit/mcp/test_lifespan_task_sidecar.py`, create `session-buddy/tests/unit/mcp/test_oneiric_runtime_client.py`

**Interfaces:**

- Consumes: Task 1 APIs (`CommonMCPClient` is pre-existing; `resolve_service_token`, `tool_result_payload` are new); error channels `LocalTokenNotFoundError`, `LocalTokenFilePermissionError`, `MCPClientConnectionError`, `MCPClientError`/`MCPClientTimeoutError`/`MCPClientHTTPError`, `MCPError` (`mcp.shared.exceptions`), `ValueError` (loopback guard).

- Produces: `report_runtime_to_oneiric() -> None` (signature unchanged); arguments exactly `{"domain":"component","key":"session-buddy","provider":"session-buddy","runtime_facts":runtime_facts,"caller_component":"session-buddy"}`; token component `"session-buddy"`; per-call timeout; fail-soft on all error channels; never logs token.

- [x] **Step 1: Write the failing tests**

```python
def test_report_uses_component_identity_and_five_arguments(monkeypatch) -> None:
    ...  # fake client records args; assert domain/key/provider component/session-buddy and five keys

def test_report_uses_service_token_closes_session_and_passes_timeout(monkeypatch) -> None:
    ...  # resolve_service_token("session-buddy") called; context __aexit__ ran; timeout passed to call_tool

def test_report_fail_soft_on_all_error_channels(monkeypatch, caplog) -> None:
    # missing token, permission error, isError, success False, MCPError, timeout, HTTP 5xx,
    # MCPClientConnectionError/connect refused, ValueError loopback guard, session-open failure -> log, no raise;
    # sentinel token absent from logs
```

- [x] **Step 2: Run to verify failure**

Run: `cd session-buddy && uv run pytest tests/unit/mcp/test_oneiric_runtime_client.py -v`
Expected: FAIL (current `session_buddy/mcp/oneiric_runtime.py` raw JSON-RPC POST using `domain="session_buddy"`, `key=provider="__main__"`).

- [x] **Step 3: Implement the swap**

Replace payload/POST in `session_buddy/mcp/oneiric_runtime.py` with `CommonMCPClient` (constructed/opened inside the try) + `await asyncio.to_thread(resolve_service_token, "session-buddy")`, canonical component id, five arguments, `tool_result_payload`, per-call timeout, fail-soft log line on all consumed error channels; update/remove `DOMAIN`/`FACT_KEY` constants with callers updated; never log token. Update pins/lock.

- [x] **Step 4: Run to verify pass**

Run: `cd session-buddy && uv run pytest tests/unit/mcp/test_oneiric_runtime_client.py tests/integration/test_session_buddy_pushes_runtime_to_oneiric.py tests/unit/mcp/test_lifespan_task_sidecar.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
cd session-buddy
git add session_buddy/mcp/oneiric_runtime.py pyproject.toml uv.lock tests/unit/mcp/test_oneiric_runtime_client.py tests/integration/test_session_buddy_pushes_runtime_to_oneiric.py tests/unit/mcp/test_lifespan_task_sidecar.py
git commit -m "feat(mcp): report runtime facts via CommonMCPClient with service token"
```

______________________________________________________________________

### Task 12: Crackerjack runtime push via CommonMCPClient

**Files:**

- Modify: `crackerjack/crackerjack/mcp/oneiric_runtime.py`
- Modify: `crackerjack/pyproject.toml` (`mcp-common>=0.38.0`) and `uv.lock`
- Test: `crackerjack/crackerjack/tests/test_runtime_facts.py` (from repo root `cd crackerjack`: `crackerjack/tests/test_runtime_facts.py`), `crackerjack/tests/integration/test_oneiric_transport_roundtrip.py`, create `crackerjack/tests/unit/test_oneiric_runtime_push.py`

**Interfaces:**

- Consumes: Task 1 APIs; `crackerjack.core.runtime_facts.RuntimeFactsBuilder(app).build_all()`; error channels including `MCPClientConnectionError`, `MCPClientHTTPError`, `ValueError` (loopback guard), `MCPError` (`mcp.shared.exceptions`).

- Produces: `report_runtime_to_oneiric(app: FastMCP, *, url: str = ONEIRIC_DEFAULT_URL, tool_name: str = ONEIRIC_DEFAULT_TOOL) -> None` (signature unchanged, daemon-thread sync wrapper kept); arguments exactly `{"domain":"component","key":"crackerjack","provider":"crackerjack","runtime_facts":facts,"caller_component":"crackerjack"}`; per-call timeout; `_push_async` may raise for the thread boundary while `_run_in_thread`/the sync wrapper catches and logs fail-soft; never logs token.

- [x] **Step 1: Write the failing tests**

```python
def test_push_async_calls_common_mcp_client_with_exact_arguments_and_timeout(monkeypatch) -> None:
    ...  # fake client; five keys, no envelope; token component crackerjack; timeout passed

def test_report_runtime_to_oneiric_signature_and_thread_fail_soft(monkeypatch) -> None:
    # inspect.signature matches (app, *, url, tool_name); missing token, permission error, MCPError, timeout,
    # HTTP 5xx, connection error, loopback ValueError, session-open failure -> no exception escapes the wrapper;
    # sentinel token absent from logs

def test_envelope_builders_removed() -> None:
    import crackerjack.mcp.oneiric_runtime as mod
    assert not hasattr(mod, "_build_envelope") and not hasattr(mod, "_build_jsonrpc_payload")
```

- [x] **Step 2: Run to verify failure**

Run: `cd crackerjack && uv run pytest tests/unit/test_oneiric_runtime_push.py -v`
Expected: FAIL (envelope-shaped arguments, raw POST).

- [x] **Step 3: Implement the swap**

Delete `_build_envelope`/`_build_jsonrpc_payload`; `_push_async(app, url, tool_name)` resolves token via `await asyncio.to_thread(resolve_service_token, "crackerjack")` and constructs/opens `CommonMCPClient(url, timeout=PUSH_TIMEOUT_SECONDS, token=token)` inside its try, calls `tool_name` with five arguments and `timeout=PUSH_TIMEOUT_SECONDS`, decodes with `tool_result_payload`; `_run_in_thread`/the sync wrapper catches `LocalTokenNotFoundError`, permission errors, `MCPError`, `MCPClientError` (timeout/HTTP/connection), `ValueError`, session-open failures and logs fail-soft; keep the daemon-thread wrapper and sync API; never log token. Update pins/lock.

- [x] **Step 4: Run to verify pass**

Run: `cd crackerjack && uv run pytest tests/unit/test_oneiric_runtime_push.py crackerjack/tests/test_runtime_facts.py tests/integration/test_oneiric_transport_roundtrip.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
cd crackerjack
git add crackerjack/mcp/oneiric_runtime.py pyproject.toml uv.lock tests/unit/test_oneiric_runtime_push.py crackerjack/tests/test_runtime_facts.py tests/integration/test_oneiric_transport_roundtrip.py
git commit -m "feat(mcp): send runtime facts as five arguments through CommonMCPClient"
```

______________________________________________________________________

### Task 13: Mahavishnu runtime push via CommonMCPClient

**Files:**

- Modify: `mahavishnu/mahavishnu/core/app.py` (`report_runtime_facts` resolves token / opens one `CommonMCPClient` session for the batch; `_push` takes the client and sends five args; remove envelope)
- Modify: `mahavishnu/pyproject.toml` (`mcp-common>=0.38.0`) and `uv.lock`
- Test: `mahavishnu/tests/integration/test_mahavishnu_pushes_runtime_to_oneiric.py`, create `mahavishnu/tests/unit/test_runtime_facts_client.py`

**Interfaces:**

- Consumes: Task 1 APIs (`CommonMCPClient`, `resolve_service_token("mahavishnu")`, `tool_result_payload`); `RuntimeFactsBuilder.build_all()` legacy shape (unchanged); existing circuit breaker/watcher; error channels `LocalTokenNotFoundError`, `LocalTokenFilePermissionError`, `MCPClientConnectionError`, `MCPClientError`/timeout/HTTP, `MCPError` (`mcp.shared.exceptions`), `ValueError` (loopback guard).

- Produces: `report_runtime_facts` opens one client per batch and `_push(client, key, provider, legacy_entry, runtime_meta)` sends exactly `{"domain":"engine","key":key,"provider":provider,"runtime_facts":...,"caller_component":"mahavishnu"}` with per-call timeout; a failed adapter logs `status=fail` for that adapter and continues the remaining adapters while recording a circuit-breaker failure; missing token/client errors are breaker failures logged once per open circuit (not every 5 s), never logging token/headers.

- [x] **Step 1: Write the failing tests**

```python
def test_push_sends_five_arguments_with_token_and_timeout(monkeypatch) -> None:
    ...  # fake client records args; five keys, no envelope; token component mahavishnu; per-call timeout

def test_missing_token_and_client_errors_trip_circuit_breaker_without_log_spam(monkeypatch, caplog) -> None:
    # LocalTokenNotFoundError, MCPError, timeout, HTTP 5xx, MCPClientConnectionError, ValueError, isError -> failure recorded;
    # 3 watcher ticks while circuit open produce exactly one warning (assert exact record count); token sentinel absent

def test_partial_adapter_failure_continues_remaining_adapters(monkeypatch) -> None:
    # first adapter raises MCPError; second still pushed and succeeds; breaker records the failure

def test_runtime_facts_builder_legacy_shape_unchanged() -> None:
    ...  # existing assertion build_all keys {"adapters","count","available_names"}

def test_rapid_repeated_pushes_open_and_close_client_sessions(monkeypatch) -> None:
    # two consecutive report_runtime_facts calls each enter and exit a CommonMCPClient context

def test_report_push_region_has_no_raw_jsonrpc_post() -> None:
    # AST-extract report_runtime_facts and nested _push from app.py; assert no "tools/call" literal or httpx use
```

Note: other raw `tools/call` POSTs for `oneiric_get_health` at app.py ~386-455 are pre-existing and out of scope; assert only the report function region (or use AST). This includes Mahavishnu's 5 s watcher: after rollout its raw un-handshaken probe can receive HTTP 400 and disable the `runtime_facts_watcher`, and it does not read `cycles_total` from `structuredContent`; record as a follow-up and do not expect reconfigure-triggered pushes in Task 14 (boot pushes only). Remove `tests/integration/test_auth_short_circuit_preserved.py` from the file list (it covers substrate auth defaults, unaffected by this change).

- [x] **Step 2: Run to verify failure**

Run: `cd mahavishnu && uv run pytest tests/unit/test_runtime_facts_client.py tests/integration/test_mahavishnu_pushes_runtime_to_oneiric.py -v`
Expected: FAIL (extra `envelope`, raw httpx POST, no token).

- [x] **Step 3: Implement the swap**

Resolve token once in `report_runtime_facts` via `await asyncio.to_thread(resolve_service_token, "mahavishnu")`; wrap the batch (token resolution + client construction/context + pushes) so errors hit the existing circuit breaker; construct/open one `CommonMCPClient(oneiric_url, timeout=timeout_seconds, token=token)` context inside the try and pass `client` into `_push`; call the tool with five args and `timeout=timeout_seconds`; decode with `tool_result_payload`; treat not-ok as raised failure for the breaker; catch/store-breaker failures for missing token, `MCPError`, `MCPClientError` (timeout/HTTP/connection), `ValueError`, and session-open errors; per-adapter `_push` failure logs fail-soft and continues the loop; never log token/headers. Keep `RuntimeFactsBuilder.build_all()` untouched; update pins/lock.

- [x] **Step 4: Run to verify pass**

Run: `cd mahavishnu && uv run pytest tests/unit/test_runtime_facts_client.py tests/integration/test_mahavishnu_pushes_runtime_to_oneiric.py -v`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
cd mahavishnu
git add mahavishnu/core/app.py pyproject.toml uv.lock tests/unit/test_runtime_facts_client.py tests/integration/test_mahavishnu_pushes_runtime_to_oneiric.py
git commit -m "feat(runtime): push runtime facts through CommonMCPClient with service token"
```

______________________________________________________________________

### Task 14: Live rollout, verification, and rollback

**Files:**

- No source edits. Runtime state: `~/.oneiric/auth/tokens.json`, `~/.oneiric/auth/tokens.d/*.token`, `~/.oneiric/adapter_registry.json`, `~/.config/oneiric/local.yaml` (all backed up before rollout).

**Interfaces:**

- Consumes: Tasks 1–13 merged/published; Task 4 minted tokens; `tool_result_payload`.

- [x] **Step 1: Preflight, backups, and live YAML migration**

Confirm `mcp-common 0.38.0` is resolvable/published; tokens exist for all four components (files 0600); remove any stale `ONEIRIC_MCP_TOKEN*` and `ONEIRIC_AUTH_*` env vars from the four launchd plists/shell/secrets.env; confirm all components and Oneiric run as the same OS user; verify the launchd label with `launchctl list | grep oneiric`; record each component's literal `runtime-push` log line. Audit downstream consumers for strict Oneiric `/health` parsing (`rg -n "StatusValue|ReasonCode|warming_up|\[\"healthy\"\]"` in repos that actually parse `/health`; fix tolerance if found) and confirm `skills_signer` and probes (launchd wrapper accepts any HTTP status; 503-before-first-report window is expected).

Back up **first**:

```bash
cp ~/.config/oneiric/local.yaml ~/.config/oneiric/local.yaml.bak
[ -f ~/.oneiric/adapter_registry.json ] && cp ~/.oneiric/adapter_registry.json ~/.oneiric/adapter_registry.json.bak
```

Then replace the `auth:` block in `~/.config/oneiric/local.yaml` **wholesale** (no leftover `providers.jwt`/`auth.jwt_secret`; provider block has only `type`/`tokens_file`, which Task 5 validates strictly):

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

Print the loaded block to verify before restarting. Do not restart Oneiric until this migration and backup are complete.

- [x] **Step 2: Restart Oneiric and verify its health/registry shape**

Restart Oneiric (`launchctl kickstart -k gui/$(id -u)/com.mcp.oneiric`, confirming the label; wait until bound). If it fails to start, capture the error and confirm the auth block matches Task 3 (`service_name` accepted; model ignores extra keys, provider block does not).

```bash
curl -s http://127.0.0.1:8681/health | python3 -m json.tool
python3 - <<'EOF'
import json, pathlib
d = json.loads((pathlib.Path.home() / ".oneiric/adapter_registry.json").read_text())
origins = {}
for v in d.values():
    origins[v.get("origin")] = origins.get(v.get("origin"), 0) + 1
print(len(d), origins)
EOF
```

Expected: registry has builtin count matching `len(builtin_catalog_entries())` (59 on 2026-12-20; pre-existing entries without `origin` are normalized to `builtin` on sync, so print `origins` and assert `builtins >= len(builtin_catalog_entries())`) and includes both namespaces; `/health` checks include `runtime_registry` healthy with `entities_count > 0` after reports (degraded/503 until first report is expected; Akosha/Session-Buddy/Crackerjack push at boot only, so restart components promptly), `settings`/`context`/`progress` are `idle` with `no_producer_caller_driven`, and `skills_signer` is checked — report the actual overall status rather than assuming healthy.

- [x] **Step 3: Restart the four components and verify pushes**

Restart Akosha, Session-Buddy, Crackerjack, Mahavishnu (boot pushes only; Mahavishnu's watcher is out of scope and may stay inert). Expected in each component's log: `runtime-push component=<name> ... status=ok`. Re-check `/health` and the registry: reported entries now exist for `engine:*` (Mahavishnu), `agent:*` (Akosha), `component:session-buddy:*`, `component:crackerjack:*`; `runtime_registry` entities_count > 0.

- [x] **Step 4: Verify `oneiric_list_adapters` and fail-closed report over MCP using the shared helper**

```bash
cd ~/Projects/oneiric && .venv/bin/python - <<'EOF'
import asyncio
from mcp_common.auth.local_token import resolve_service_token
from mcp_common.clients.common_mcp_client import CommonMCPClient, tool_result_payload

async def main():
    async with CommonMCPClient("http://127.0.0.1:8681/mcp", timeout=10.0,
                               token=await asyncio.to_thread(resolve_service_token, "akosha")) as c:
        ok, payload = tool_result_payload(await c.call_tool("oneiric_list_adapters", {}, timeout=10.0))
        assert ok and payload.get("count") == len(payload.get("adapters") or [])
        print(payload.get("count"), [a.get("adapter_id") for a in (payload.get("adapters") or [])[:5]])
    async with CommonMCPClient("http://127.0.0.1:8681/mcp", timeout=10.0) as anon:
        ok, payload = tool_result_payload(await anon.call_tool("oneiric_report_runtime", {
            "domain": "component", "key": "session-buddy", "provider": "session-buddy",
            "runtime_facts": {}, "caller_component": "session-buddy"}, timeout=10.0))
        assert not ok  # deployed process must reject anonymous report writes
        print("anonymous report rejected:", payload)
asyncio.run(main())
EOF
```

Expected: list `ok True`, top-level keys `success`/`count`/`adapters` present, count includes builtins + reported entries; anonymous report is an MCP error (`ok False`) with no write.

- [x] **Step 5: Rollback procedure (document and be ready)**

While the new Oneiric CLI is still installed, **first** revoke/remove credentials: `oneiric auth revoke-token --component <each>` (or delete `~/.oneiric/auth/tokens.d/*.token` and `tokens.json`). Then stop the four components and Oneiric, revert the Oneiric and consumer code commits together (code, not just pins — they import the new `mcp-common` symbols), repin the previous `mcp-common` (0.38.0 stays published), restore `~/.config/oneiric/local.yaml` and `adapter_registry.json` from backups, and restart the old Oneiric then components. New consumers against old Oneiric fail: old `oneiric_report_runtime` keeps `allow_anonymous=False` with no provider/middleware, so it raises `AuthenticationRequiredError`; old Oneiric also cannot load the new registry fields (`origin` etc. are ignored, and its next save drops them, so treat registry backup as the rollback source). The old Oneiric commit restores its prior broken-but-serving state without fail-fast.

- [x] **Step 6: Record the rollout result**

Report token issuance, health body, registry counts by origin, each component's `status=ok` confirmation, and any follow-up (e.g. components that did not push because they were not restarted).

## Progress Notes

### 2026-12-27 — Tasks 1–3 landed

- **Task 1** is on `mcp-common` local `main` (`54bdbcf`); **Task 2**'s literals, tests and changelog are on `mcp-common` local `main` (`74c2fa3`); **Task 3** is on `oneiric` local `main` (`a110d94`). Each landed as a squash merge of its `feat/plan16-task*` branch.
- **No release carries `local_token` yet.** `mcp-common` declares `0.39.0`, the released `0.39.0` predates this work, and the changelog entry is still under `## [Unreleased]`. Task 2 Step 6 (publish gate) is open for the operator.
- **Task 5 depends on that release.** Oneiric's provider wiring needs an `mcp-common` that actually contains `local_token`, published or locally sourced.
- **Still open:** Tasks 4–14, including token provisioning, the live `~/.config/oneiric/local.yaml` migration and the Oneiric restart, which stay in Task 14.

### 2026-12-27 — Tasks 4–5 landed

- **Task 4** is on `oneiric` local `main` (`4a5591b`, from `b0089e0` + `e4c7cb3`); **Task 5** is on `oneiric` local `main` (`5c72701`, from `15bd18b` + `9bcce71`). Each landed as a merge of its `feat/plan16-task*` branch.
- **`mcp-common 0.40.0` is published** (2026-12-27), carrying `local_token`; Task 2 Step 6 is satisfied and Task 5 landed against it. Oneiric's floor was raised to `mcp-common>=0.40.0` in `32af65e` (`pyproject.toml` and `uv.lock`), superseding the earlier `>=0.39.0` pin deviation.
- **Task 4 Step 6 (live token provisioning) was not run** and stays operator-gated: `~/.oneiric/auth` does not exist, `~/.config/oneiric/local.yaml` is unchanged, and Oneiric was not restarted.
- **Task 6 is still open**, and the auth guide written in Task 4 already describes behaviour that Task 6 owns (anonymous `store_adapter` can alter declared fields but never `runtime_facts`).
- **Still open:** Task 4 Step 6 and Tasks 6–14, including the live `~/.config/oneiric/local.yaml` migration and the Oneiric restart, which stay in Task 14.

### 2026-12-27 — Tasks 6 and 10–13 landed

- **Task 6** is on `oneiric` local `main` (`1335f10`, squash merge of `exec-index/plan16-task6-registry` from `a795455`, `0bf6a1b`, `130109d`, `ab86d64`); 12 files. `build_mcp_server` seeds the builtin catalog best-effort inside one guard, `oneiric_report_runtime` auto-registers reported entries, and a corrupt registry never blocks boot but fails reports closed with `persist_failed`. `builtin_catalog_entries()` now yields 58 unique ids (59 before bifrost removal). Focused suite re-run at `1335f10`: 47 passed. The implementing session's wider targeted run reported 105 passed, 1 xfailed, 8 xpassed and 3 pre-existing `TestTokenValidation` failures; not re-run here.
- **Task 10** is on `akosha` local `main` (`614663b`, squash merge of `exec-index/plan16-task10-runtime-client` from `c57979c`, `955423c`); 5 files, `mcp-common>=0.40.0` in `pyproject.toml` and `uv.lock`. Focused suite re-run: 13 passed, with no live Oneiric round-trip. The implementing session also reported 39 pre-existing order-dependent unit failures in Akosha's wider unit suite, untouched by this task; not re-run here.
- **Task 11** is on `session-buddy` local `main` (`13245866`, squash merge of `exec-index/plan16-task11-runtime-client` from `ce4b577c`, `8b9d4d8c`, `4ab769e4`, `c9410aaa`); 11 files, `mcp-common>=0.40.0`. The pre-existing missing `websocket_port` is fixed by a `DEFAULT_WEBSOCKET_PORT = 8677` `getattr` fallback, and the last-resort `BLE001` `background_task` guard is retained. Focused suite re-run: 10 passed, 1 skipped (live Oneiric endpoint unreachable), so the live push is still unverified.
- **Task 12** is on `crackerjack` local `main` (`6422d646`, squash merge of `exec-index/plan16-task12-runtime-client` from `ab858ad1`, `449a7665`, `ee2ef596`); 8 files, `mcp-common>=0.40.0`. `crackerjack/core/runtime_facts.py` changed docstrings only, and `crackerjack/tests/test_runtime_facts.py` also picked up ruff-format normalisation. `report_runtime_to_oneiric` keeps its two pre-existing callers in `crackerjack/mcp/server_core.py` and `crackerjack/cli/facade.py`; this task added none. Focused suite re-run: 16 passed, 2 subtests passed.
- **Task 13** is on `mahavishnu` local `main` (`d30ac8553`, squash merge of `exec-index/plan16-task13-runtime-client` from `8868864f`, rebased as `104825d69`); 5 files, `mcp-common>=0.40.0`. The batch resolves the token once and opens one `CommonMCPClient`, and an open circuit logs once per episode. `start_runtime_facts_watcher`'s raw `tools/call` POST is unchanged and stays a follow-up. Focused suite re-run: 18 passed, 2 skipped (mahavishnu service token unavailable).
- **The floors are `mcp-common>=0.40.0`, not the `0.38.0` this plan names** — 0.40.0 is the first release carrying `local_token`. The `akosha`, `session-buddy` and `mahavishnu` virtualenvs in these checkouts still hold 0.39.0 while their locks pin 0.40.0, so the re-runs above used a 0.40.0 overlay and `uv sync` is needed before they run unaided.
- **Nothing was pushed, published, version-bumped, or applied live:** every local `main` is ahead of its `origin/main`, `~/.oneiric/auth` still does not exist, `~/.config/oneiric/local.yaml` is unchanged, and the Oneiric process has not restarted.
- **Task 7** is on `oneiric` local `main` (`441b5d4`, squash merge of `exec-index/plan16-task7-report-identity` from `e5c4ae1`); 3 files. `oneiric_report_runtime` re-checks the principal, enforces subject/namespace ownership, and records `runtime_registry` feed success/error; 71 focused tests passed. No docs change in Task 7.
- **Task 8** is on `oneiric` local `main` (`acce96c`, squash merge of `exec-index/plan16-task8-truthful-health` from `9c1edde` + docs-format `f4a7a3f`); 7 files. No prewarm: `runtime_registry` is `ingester_running=True` and degraded / `feed_never_populated` (503) until the first report since process start, and the caller-driven `settings`/`context`/`progress` feeds are `idle` / `no_producer_caller_driven` while never written, spliced after metrics; the read tools record no cycles. Focused suite re-run at `acce96c` (the four Task 8 test files plus `test_oneiric_report_runtime_e2e.py`): 47 passed, 1 xfailed, 8 xpassed; ruff and format clean. The Task 8 consumer audit found no strict parser needing an update.
- **Task 9** is on `oneiric` local `main` (`d99d2f1`, squash merge of `exec-index/plan16-task9-http-e2e` from `b071bd3`); one file created, `tests/integration/test_oneiric_runtime_http_e2e.py` (872 lines, force-added past the `/tests/` ignore rule), no production code changed. The nine hermetic HTTP tests cover the handshake/report/`/health` body, raw POST rejection (400 / `-32600`), the auth negative cases, a missing, empty or corrupt tokens file, write-only permissions, token rotation without restart, the CLI-issued token round-trip, 25-report registry integrity and the legacy adapter keys. Focused verification: the new file's 9 tests passed twice; neighbouring suites 53 passed, 1 xfailed, 8 xpassed; ruff check and format clean.
- **Still open:** only the operator-gated work — Task 4 Step 6 (live token provisioning) and Task 14 (live rollout, including the `~/.config/oneiric/local.yaml` migration and the Oneiric restart). Plan #16 implementation Tasks 1–13 are landed.

### 2026-12-27 — Task 4 Step 6 and Task 14 live rollout

- **Tokens provisioned:** four component tokens (`mahavishnu`, `akosha`, `session-buddy`, `crackerjack`), each 0600 under `~/.oneiric/auth/tokens.d/`; `~/.oneiric/auth/tokens.json` is 0600. All four are read+write tokens expiring 2027-06-25.
- **Live config migrated:** `~/.config/oneiric/local.yaml` auth block replaced wholesale with the local-token provider; pre-rollout backup `~/.config/oneiric/local.yaml.bak` matches the original (`0eb03f4610533d8f9d015ce48806481be49c47b120180cd0c7417beb3f341838`). No `adapter_registry.json` existed before rollout, so there was no registry backup to restore. Stale `ONEIRIC_MCP_TOKEN*`/`ONEIRIC_AUTH_*` env vars were absent from the four launchd plists, shell rc files, and session-buddy wrapper; all five services run as user `les`; the health wrapper accepts any HTTP status.
- **Oneiric restart:** `com.mcp.oneiric` restarted; initial `/health` was HTTP 503 degraded with `runtime_registry: feed_never_populated` (expected before first report), then HTTP 200 healthy after component reports. Final `/health`: overall `healthy`; `runtime_registry` `healthy` with `entities_count: 10`; `skills_signer` `healthy` with `entities_count: 1`; `settings`/`context`/`progress` are `idle` with `no_producer_caller_driven`.
- **Component pushes:** `akosha` logged `status=ok` for `akosha-specialist`, `search-agent`, `pattern-agent`; `crackerjack` registered `component:crackerjack:crackerjack`; `session-buddy` registered `component:session-buddy:session-buddy`; `mahavishnu` logged `status=ok` for `agno`, `hatchet`, `llamaindex`, `prefect`, and `worker` (the first boot push exposed two wiring bugs — the missing lifespan caller and `AdapterCapabilities` non-iterable — fixed in `bb27d3e3c` and `353165f7b` before the successful push). Session-Buddy and Crackerjack success is recorded by their registry entry timestamps; their service log level did not emit the literal info line.
- **Registry after rollout:** 68 entries — `origins: {'builtin': 58, 'reported': 10}`; `domains: {'adapter': 58, 'agent': 3, 'component': 2, 'engine': 5}`; reported ids include `agent:akosha-specialist:akosha`, `agent:search-agent:akosha`, `agent:pattern-agent:akosha`, `component:session-buddy:session-buddy`, `component:crackerjack:crackerjack`, and the five `engine:*` entries.
- **MCP verification:** using the shared helper, `oneiric_list_adapters` returned `ok True` with keys `success`, `count`, `adapters`, `filters`, and `count == len(adapters) == 68`; an anonymous `oneiric_report_runtime` call returned `ok False` with `Authentication required for oneiric_report_runtime`.
- **Rollback ready:** credentials revoke with `oneiric auth revoke-token --component …`; `~/.config/oneiric/local.yaml.bak` holds the pre-rollout config; the pre-rollout registry was absent. The rollback sequence in Task 14 Step 5 remains the documented procedure; it was not exercised.
- **Follow-up:** Mahavishnu's `start_runtime_facts_watcher` raw `tools/call` POST remains unchanged and inert (boot push is wired); component venvs were synced to `mcp-common 0.40.0` before restart. All seven operator-gated checkboxes are now complete.
