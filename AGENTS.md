# Repository Guidelines

## Decisions

Repo-local decisions and policy live in [`docs/decisions/`](docs/decisions/README.md).
Add a new file there when a non-trivial choice needs to be recorded for future
contributors. Architectural choices that affect system structure belong in
[`docs/adr/`](docs/adr/) instead.

## Before Implementing an Existing Plan

Read the [Plan Index](docs/plans/PLAN_INDEX.md), [Execution Index](docs/plans/EXECUTION_INDEX.md), and owning plan. The ranking is advisory, not authorization or proof of readiness.

Run a quick, read-only review with at least two independent subagents before writing implementation code. Have one check lifecycle status, supersession, blockers, and overlapping worktrees; have another verify the planned interfaces and acceptance checks against the current code, tests, and landed commits. Use `plan-review` when available. Ask for evidence and the smallest remaining slice, not a second implementation plan.

Reconcile the findings before proceeding: skip completed or superseded work, correct material drift, and resolve or surface blockers. If the configured permissions prevent delegation, report that the independent review is pending; do not widen permissions to obtain it. This is a plan-readiness check, not a substitute for the merge review or quality gate.

## Harness and Branch Workflow

- [Pax is the primary development harness](docs/decisions/2026-12-11-pax-main-harness-adoption.md). Start `pydantic-ai-pax` in the external branch worktree, not with Pax's repo-local worktree option. On macOS, a bare `pax` can resolve to the system archiver.
- Use Bodai for operator memory and the owning MCP service for live state. Check what the current session actually exposes. Claude Code hooks, slash commands, plugin tools, and permission settings do not automatically carry over. Hook translation is not a live enforcement policy, and a Git worktree is not a sandbox.
- Before landing, check branch and worktree identity, formatter changes, and both generated indexes. Follow the [merge procedure](docs/decisions/2026-12-13-merge-execution-procedure.md) from the branch's own worktree, with ensemble review and Crackerjack. Do not push or publish without operator approval.

## Project Structure & Module Organization

- `mahavishnu/` contains the application package: core orchestration logic in `core/`, MCP server code in `mcp/`, WebSocket support in `websocket/`, content ingestion in `ingestion/`, and the CLI entrypoint in `_main_cli.py` (`mahavishnu/cli/` holds the Typer sub-command modules).
- MCP tools live under `mahavishnu/mcp/tools/`; keep tool modules narrowly scoped by domain and register new tools through the FastMCP server wiring in `mahavishnu/mcp/server_core.py`.
- Configuration lives in `settings/`, with committed defaults in `settings/mahavishnu.yaml` and developer overrides in `settings/local.yaml` when needed.
- Tests live in `tests/` and include unit, integration, and property coverage; mirror package paths when adding new tests and keep generated artifacts such as `htmlcov/`, `.coverage`, and local SQLite files out of review.

## Build, Test, and Development Commands

- `uv sync --group dev` installs runtime and development dependencies for local work.
- `uv run pytest` runs the full test suite; use `uv run pytest tests/unit/test_config.py` or `-k <pattern>` for targeted iteration.
- `uv run pytest --cov=mahavishnu --cov-report=html` generates a local coverage report in `htmlcov/`.
- `uv run ruff check mahavishnu tests` and `uv run ruff format mahavishnu tests` cover linting and formatting.
- `uv run ty check mahavishnu` or `uv run pyright mahavishnu` performs static type checks depending on the issue at hand. `ty` is the fleet's type checker; mypy was removed fleet-wide.
- `uv run mahavishnu mcp start`, `uv run mahavishnu mcp status`, and `uv run mahavishnu mcp health` are the primary local MCP server smoke-test commands.

## CLI Installation

- `uv tool install --editable .` puts `mahavishnu` on `PATH` (symlinked into `~/.local/bin/`) so you can run it from any directory without `uv run`. This is what makes the auto-installed git hooks (see below) and shell commands like `mahavishnu start` work portably across machines.
- The optional TUI (`textual`) lives in the `tui` dependency group and is **not** required for the CLI to start — `mahavishnu/cli/monitoring_cli.py` already lazily imports the TUI under the `TUI_AVAILABLE` flag. Install only if you want the command-palette / monitor app: `uv tool install --editable --with "textual>=8.2.8" .`.
- Re-run `uv tool install --editable --reinstall .` after pulling new changes if the installed console script's import paths go stale.

## Coding Style & Naming Conventions

- Target modern Python with explicit type hints, small composable functions, and Pydantic models for configuration, request validation, and structured tool inputs.
- Follow the existing package split: orchestration concerns in `core/`, transport concerns in `mcp/` or `websocket/`, and cross-cutting helpers in focused support modules rather than monolith files.
- Keep module names snake_case, classes PascalCase, and CLI or MCP entrypoints explicit about side effects and async boundaries.
- Prefer extending existing adapter, settings, and exception patterns instead of introducing parallel abstractions.

## Testing Guidelines

- Add tests alongside every substantive change, mirroring package structure under `tests/unit/`, `tests/integration/`, or `tests/property/` as appropriate.
- For MCP features, cover both tool behavior and server registration paths when possible; integration tests should verify realistic inputs and error handling, not just happy paths.
- Reuse existing fixtures and factories before creating new ones, and prefer deterministic inputs for orchestration, routing, and workflow tests.
- Review `htmlcov/index.html` after larger changes to catch untested branches in orchestration code, MCP tools, and adapters.

## Testing & Quality

The gates and the measurements. Where tests live and how to write them is under [Testing Guidelines](#testing-guidelines); this section is about what "done" means and how the numbers are produced.

### Pytest

- `pytest` is the runner, and `pyproject.toml` `[tool.pytest]` is the configuration: `testpaths = ["tests"]`, `asyncio_mode = "auto"` (async tests need no `@pytest.mark.asyncio`), `-n auto` (xdist), `timeout = 300` (thread method), `--strict-markers`.
- Markers must be declared before use — `--strict-markers` fails an undeclared one. The declared set is `unit`, `integration`, `e2e`, `property`, `slow`, `timeout`, `ci`, `crackerjack`, `req`, plus the adapter markers `prefect`, `llamaindex`, `agno`, `hatchet`, `mcp`, `acp`, `acp_stdio`, `chaos`, `requires_network`, `requires_auth`.
- `pytest tests/security/ -v --no-cov` runs the security suite on its own, without the coverage overhead.

### Coverage

- The floor is `--cov-fail-under=88` in `[tool.pytest] addopts`; one run writes term-missing, HTML, XML, and JSON reports.
- `htmlcov/index.html` is the review artifact for untested branches. It is generated output, not source.
- Ruff exempts `tests/property/**` entirely (`[tool.ruff.lint.per-file-ignores]`), so a clean lint there is not evidence of anything.

### Performance

- Performance is measured, not asserted: `mahavishnu/core/routing_metrics.py` registers latency and cost histograms on the shared `prometheus_client` registry that the server's `/metrics` route renders.
- Keep the orchestration layer free of blocking I/O — `time.sleep`, `requests`, and synchronous file I/O inside an async function are a defect, not a style preference. Use `httpx`, `aiofiles`, or `loop.run_in_executor` (`CLAUDE.md`).

### Strategy

- The definition of done is the Crackerjack gate plus the coverage floor. The merge-gate invocation is `crackerjack run -v -f` (`CRACKERJACK_INVOCATION` in `mahavishnu/core/merge_to_main.py`); add `-t` when the same pass should also run the test suite (`crackerjack run -v -t`).
- Never pass `-p` / `--publish` to `crackerjack run` outside the release flow — those bump the version and publish to PyPI (`docs/runbooks/DEPLOYMENT.md`).
- Every registered MCP tool needs a working data feed and an end-to-end test asserting non-empty results (`docs/decisions/mcp-backend-wiring-discipline.md`).

### Vitest

- There is no JavaScript test suite in this repository. `package.json` declares one dev dependency (`jsdom`) for the mermaid diagram validator's Node harness; the mermaid CLI itself is a homebrew install, and the guard policy is `required` (`[tool.mermaid_guard]`).
- Setting up Vitest here means starting a new frontend surface — there is no existing suite to migrate.

## Commit & Pull Request Guidelines

- Use focused commits with conventional or clearly scoped subjects such as `feat(mcp): add workflow status tool` or `fix(routing): tighten fallback selection`.
- PRs should describe the user-visible behavior change, affected adapters or MCP tools, commands run for validation, and any follow-up work or known gaps.
- Include CLI transcripts, MCP examples, or screenshots when changing operator-facing output, dashboards, or live monitoring flows.

## MCP & Ecosystem Notes

- Mahavishnu is the orchestrator for the Bodai ecosystem and commonly integrates with Session-Buddy, Akosha, Crackerjack, Oneiric, and related MCP services. (The retired standalone MCP server component was decommissioned on 2026-09-20; its persistence and adapter-registry concerns now live behind Oneiric's MCP server and Mahavishnu's own MCP tools — see `BODAI_REPO_REGISTRY.md`.)
- Treat Mahavishnu as an ecosystem-internal control plane first. When editing docs, features, or examples, prefer language that reflects Bodai-owned repos and services as the primary operating scope unless the work is explicitly about external productization.
- This repository does not use GitHub Actions for active CI or quality gating. Use Crackerjack-based validation and repository-local test commands instead of adding or relying on `.github/workflows/*` for enforcement.
- Treat external service ports, URLs, and auth settings as configuration, not constants embedded in new code.
- New orchestration features should fit the existing adapter model and preserve the MCP-first design: expose reusable capabilities through tools or well-defined service layers rather than repo-local scripts only.
- When dispatching parallel-fanout workflows across repos, ensure the parent session is in a clean main checkout (not inside any Claude-Code worktree) and let each agent create its own worktree under `$XDG_RUNTIME_DIR/...` or `/tmp/<branch>` via raw `git worktree add`; subagents inherit the parent CWD and `EnterWorktree` will refuse. See `docs/decisions/2026-08-28-cross-repo-fanout-cwd-isolation.md`.

## Backend & API

Mahavishnu's public surface is MCP tools and a CLI — not a web API.

- The MCP server is the product surface: the FastMCP server is assembled in `mahavishnu/mcp/server_core.py`, with one tool module per domain under `mahavishnu/mcp/tools/`. The version registry holds 176 tool names (`mahavishnu/mcp/tool_versions.py`); `scripts/check_mcp_tool_surface.py` is the authority on whether that set matches what the server actually serves.
- The server exposes `/mcp` and three HTTP routes on the same listener (`mahavishnu/mcp/bootstrap.py`): `GET /health`, `GET /healthz`, `GET /metrics`. The default endpoint is `http://localhost:8680/mcp` (`DEFAULT_SUBSTRATE_MCP_URL` in `mahavishnu/core/mcp_adapter.py`); start it with `mahavishnu mcp start --port 8680`.
- Tool availability is profile-gated by `MAHAVISHNU_TOOL_PROFILE` (`full`, `standard`, `minimal`), mapped in `mahavishnu/mcp/tools/profiles.py`. `discover_tools` is always registered, so a tool outside the active profile can still be found.
- The CLI is a Typer app (`mahavishnu/_main_cli.py`) whose sub-apps live in their own modules — `pool`, `workflow`, `worktree`, `terminal`, `monitor`, `metrics`, `backup`, `production`, `ingest`, `coord`, `quality`, `launchd`, `eval`, `settle`. `docs/CLI_REFERENCE.md` is the per-command reference, and it lists the commands that do *not* exist as explicitly as the ones that do.
- Two sibling JSON-RPC protocols sit beside MCP: `mahavishnu/a2a/` (agent card and server) and `mahavishnu/acp/` (protocol, auth, events, server).

### gRPC

- gRPC is not a service surface here. The only gRPC in the tree is the OTLP exporter (`mahavishnu/core/observability.py`), and it is off by default: `opentelemetry.exporter.otlp.proto.grpc` loads grpcio, whose threads make every `fork()` in this process unsafe on macOS. The default transport is `http/protobuf`; `docs/decisions/2026-11-16-no-grpc-in-forking-processes.md` has the reasoning.
- Adding a gRPC server would be a new substrate, not a configuration change.

## Git Hooks

- The `post-commit`, `post-merge`, and `post-rewrite` hooks generated by `mahavishnu index install-hooks <repo-path>` invoke `mahavishnu index repo --trigger git-event "$(pwd)" &` (background) to keep mahavishnu's repo index current. They assume `mahavishnu` is on `PATH` — see **CLI Installation** above. Without it, every commit logs `mahavishnu: command not found` (non-fatal, but noisy).
- Never edit `.git/hooks/*` by hand to hardcode paths; the install-hooks template already uses bare `mahavishnu` so the hook is portable across machines. Use `mahavishnu index uninstall-hooks <path>` to remove hooks from a repo, and `mahavishnu index install-hooks --force <path>` to regenerate them after a template change.

## DevOps & Infrastructure

Local-first: there is no remote CI, and no container image build is tracked here.

- The gate runs on the operator's machine through Crackerjack rather than on a CI provider — see **MCP & Ecosystem Notes** above for why there is no `.github/workflows/`.
- Docker: `docker/docker-compose.buildpacks.yml` builds and runs the stack with buildpacks (no Dockerfile is tracked); `monitoring/docker-compose.yml` brings up the local observability stack (Prometheus, Grafana, Loki, Jaeger, the OTel collector); `config/clients/docker-compose.otlp.yml` is an OTLP client stack and `tests/integration/docker-compose.yml` is a Prefect fixture — none of them is a deployment.
- macOS service management: `mahavishnu launchd prefect install|uninstall|status` manages the per-service plist in `~/Library/LaunchAgents/`. The plist text comes from a template in `mahavishnu/cli/launchd_cli.py` — change the template, not an installed plist.
- The scaling substrate is the pool layer (`mahavishnu/pools/`): `mahavishnu`, `session-buddy`, `pi`, `runpod`. `mahavishnu pool health` must report `degraded`, not `ok`, for a pool that has registered tools but no live workers (`docs/decisions/mcp-backend-wiring-discipline.md`).

### Docker

- `docker/docker-compose.buildpacks.yml` is the only compose file that runs Mahavishnu itself, and it builds from the project root with buildpacks — no `Dockerfile` is tracked, so the image definition is the `pyproject.toml` build backend plus the platform's buildpack.
- The other compose files (`monitoring/`, `config/clients/`, `tests/integration/`) run supporting services or fixtures; none of them is a deployment.

### Helm

- This repository ships no Helm chart and tracks no `Chart.yaml`. There is no Kubernetes deployment surface here to chart — if you are asked to chart this repo, you are starting a new artifact, and deciding where it belongs comes first.

### Terraform

- This repository ships no Terraform module, no `.tf` files, and no state. Mahavishnu's own runtime configuration is layered YAML under `settings/` plus `MAHAVISHNU_*` environment variables; nothing in this repository provisions infrastructure.

## Observability & Operations

One health body, one metrics registry, one state directory.

- Traces and metrics export over OTLP. The default transport is `http/protobuf` on `:4318` — the substrate's OTLP/HTTP port, not the gRPC `:4317` port (see **Backend & API** → gRPC, and `docs/decisions/2026-11-16-no-grpc-in-forking-processes.md`).
- Prometheus metrics are served by the MCP server's own listener at `http://localhost:8680/metrics`; the routing collectors register in the shared `prometheus_client` registry (`mahavishnu/core/routing_metrics.py`). The dedicated `monitoring.routing_metrics_port` (9091) is deprecated — nothing listens on it.
- Health is one body: `GET /health` and the MCP `get_health` tool both return `build_mahavishnu_health_body()` (`mahavishnu/core/health_aggregator.py`), so the HTTP route and the tool cannot report different verdicts. `/healthz` is the liveness-only route.
- Logs and the audit trail live under `LOG_DIR` and `AUDIT_DIR` in `mahavishnu/core/paths.py`, which are `STATE_DIR / "logs"` and `STATE_DIR / "audit"`. `STATE_DIR` comes from platformdirs: `~/Library/Application Support/mahavishnu/0.3.0/` on macOS, `~/.local/state/mahavishnu/0.3.0/` on Linux.
- Operator commands: `mahavishnu health`, `mahavishnu monitor get-dashboard|get-alerts|acknowledge-alert|trigger-test-alert`, `mahavishnu metrics collect|report|status|dashboard|engines`, `mahavishnu production check|test|benchmark|suite`, `mahavishnu backup create|list|restore|info|check|procedures`.
- Grafana reads Prometheus at `:9090` and serves at `:3000`; the checked-in dashboards are in `monitoring/dashboards/` and `docs/grafana/`.

### Troubleshooting

- Start from the health body — it names the failing feed and its reason code (`docs/runbooks/health_reason_codes.md`).
- `mahavishnu pool health` for worker capacity; `mahavishnu metrics bodai --scope 24h` for cross-component activity.
- The runbooks are in `docs/runbooks/` — `DEPLOYMENT.md`, `on_call_handbook.md`, `disaster_recovery.md`, `SECURITY.md`.

### Incident Response

- The `incident-response` workflow (`.claude/skills/incident-response/`) is the operator path: assign an incident commander and confirm severity, triage and contain, fix or roll back, communicate, then capture prevention actions.
- On-call responsibilities, response times, escalation levels, and per-alert responses are written down in `docs/runbooks/on_call_handbook.md`.

## Databases & Storage

Five storage backends, each behind a declared dependency group.

- PostgreSQL via `asyncpg`: pooled connections, transactions, and health checks in `mahavishnu/core/database.py`; the task event store runs on the same pool (`mahavishnu/core/event_store.py`), and `mahavishnu/core/migrations.py` applies the schema migrations.
- Redis via `coredis`: the Bodai event bus and its consumer groups (`mahavishnu/core/events/redis_stream_group.py`). The client lives in the `cache` dependency group.
- SQLite: the local migration target and eval store (`mahavishnu/core/migrations.py` adapts PostgreSQL DDL for SQLite; `mahavishnu/core/eval/storage_backends/sqlite.py` is the eval backend), plus `mahavishnu/storage/encrypted_sqlite.py` for AES-256-GCM application-level encryption of sensitive local stores.
- DuckDB: zero-dependency OTel trace storage for development and small datasets (`mahavishnu/ingesters/otel_ingester.py`); PostgreSQL + pgvector is the production path.
- Optional groups: `pgvector` (`storage-pg`), `coredis` (`cache`), `aiosqlite` (dev). `uv sync --all-groups` installs them; a lean `uv sync` does not.

### PostgreSQL

- asyncpg cannot bind identifiers in DDL, so `mahavishnu/core/vector_search.py` restricts caller-supplied index and table names to `^[A-Za-z_][A-Za-z0-9_]*$` before interpolating them. Keep that guard when you add DDL.
- `mahavishnu/core/database.py` is the module that opens the PostgreSQL pool — go through it rather than opening your own.

### Redis

- coredis 6.x answers `XREADGROUP` with bytes keys and bytes field names; `mahavishnu/core/events/redis_stream_group.py` documents the comparison bug that silently discarded every entry a consumer was handed.
- Redis does not trim a consumer group's pending list when the stream is trimmed — `XAUTOCLAIM` is what reclaims those entries and removes the orphaned ones.
- A consumer registered under a fresh name per process start is never removed by Redis, so the consumer table grows without bound; `XGROUP DELCONSUMER` releases one, and only when it owns no pending messages.

### SQLite

- `sqlite3` is stdlib and `aiosqlite` is a dev dependency; the migration path, the eval storage backend, and the local adapter-health store (`data/health.db`, `mahavishnu/core/health_integration.py`) all use it.
- Local SQLite files are runtime artifacts — keep them out of review.

### Vector

- Vector search is PostgreSQL + pgvector, not a separate vector database: `mahavishnu/core/vector_search.py` (hybrid vector + full-text search) and `mahavishnu/adapters/pgvector_adapter.py` (HNSW and IVFFlat index types).
- The `vector` dependency group (`turbovec[llama-index]`) is the LlamaIndex adapter's store — it is not the store the core vector search uses.

### Operations

- `mahavishnu backup create --type full|incremental` is the operator's rollback point, and `mahavishnu backup check` verifies the set.
- Injection and traversal coverage lives in `tests/security/`; the database properties live in `tests/property/test_database_properties.py`.

## Programming Languages

Python is the implementation language; no other language has a toolchain here.

- The package requires Python `>=3.14` (`pyproject.toml`), and the tools agree: Ruff `target-version = "py314"`, Pyright `pythonVersion = "3.14"`, `ty` scoped to `mahavishnu/**/*.py`.
- No Rust, Go, TypeScript, or Java sources are tracked. `package.json` exists only for the mermaid diagram validator's Node harness (one dev dependency, `jsdom`).
- `ty` is the type checker, not mypy — mypy was removed fleet-wide and this repo has no `[tool.mypy]` table. Suppress with `# ty: ignore[<code>]`.

### Rust

- No Rust source, no `Cargo.toml`, and no Rust toolchain configuration is tracked here. The build backend is hatchling and the wheel is pure Python (`[tool.hatch.build.targets.wheel]`), so there is no native-extension or FFI boundary to hang Rust off.
- Rust work belongs to a repository that owns a Rust toolchain. Adding one to Mahavishnu is a decision, not an implementation detail — record it in `docs/decisions/` first.

## Security & Configuration Tips

- Never hard-code secrets, bearer tokens, or local machine paths; load them from environment variables or layered settings.
- Preserve path validation and repository safety checks when touching worktree, filesystem, or cross-repo coordination features.
- When adding new MCP tools, validate inputs strictly and keep shell execution isolated from user-controlled strings.

## Security & Compliance

The controls, the scanners, and the governance behind the configuration rules in [Security & Configuration Tips](#security--configuration-tips).

- Secrets stay in the environment: `MAHAVISHNU_AUTH_SECRET` (JWT signing — `mahavishnu/core/auth.py` refuses a secret shorter than 32 characters) and `MAHAVISHNU_WEBHOOK_SECRET` (HMAC webhook signatures). Never write them into `settings/` or a committed file.
- Webhook authenticity: `mahavishnu/core/webhook_auth.py` verifies HMAC-SHA256 signatures with a constant-time comparison and rejects replays using the webhook id plus a timestamp.
- Input handling: `mahavishnu/core/task_models.py` strips null bytes and control characters, validates lengths, whitelists repository names, and blocks dangerous full-text-search patterns.
- Redaction: `mahavishnu/core/task_audit.py` redacts sensitive task fields and any key matching api_key/password/secret/token/credential; `mahavishnu/core/secure_logging.py` redacts credentials out of log output.
- Scanning: `.betterleaks.toml` (Crackerjack's betterleaks hook scans the working tree but deliberately does not auto-load target-repo config, so run the full gate with `BETTERLEAKS_CONFIG="$PWD/.betterleaks.toml" crackerjack run -v` — `.envrc` exports it for direnv shells, and `mahavishnu quality check` defaults it from the nearest `.betterleaks.toml`. The file extends the default rules with path/regex allowlists for docs, tests, runtime state and placeholder credentials), `bandit -r mahavishnu/`, and `pip-audit` (project-local ignore list in `pyproject.toml`). Bandit's B608 is deliberately not skipped — a hard-coded SQL string still needs a manual read.
- The security suite is `tests/security/` (191 tests collected): SQL injection, path traversal, XSS, auth bypass, webhook signatures, input validation, audit logging.

### Privacy

- Sensitivity is a typed classification, not a convention: ADR 020 defines it as "the approved privacy/scope classification carried by the mcp-common profile and enforced by every consumer".
- Correction and deletion are first-class (`docs/adr/020-bodai-ecosystem-memory-architecture.md`, section 8): the owner emits an authenticated tombstone carrying source identity, content hash, reason/scope, and the supersession or deletion relation; projections acknowledge `applied`, `already_absent`, `deferred`, or `rejected`, and a deferred target keeps the operation open.
- Backups and legal-retention exceptions are reported explicitly — no component may report global deletion while a required target is still pending.

<!-- atlas:start -->

## Test on screen with Atlas

This Mac has Atlas: a hidden second macOS login (the helper) where you can run
and test apps without touching my desktop, windows, keyboard or mouse.

- When a change affects anything on screen (a window, dialog, menu, the menu
  bar, how an app behaves), test it in the helper before saying it works.
- If the atlas skill is loaded, follow it. Otherwise run `atlas agent-guide`
  once per session and follow it; `atlas agent-guide --commands` lists every
  command. Start with `atlas doctor && atlas windows`; if it is not ready, run
  the Atlas commands it suggests, and tell me only what needs me.
- Build, then `atlas open path/to/App.app` and `atlas wait --app NAME`. Check
  the change with `atlas elements --app NAME` and
  `atlas screenshot --app NAME`, show me the screenshots, and
  `atlas close --app NAME` for each app you opened when you are done.
- If the app needs my settings or files, copy only those into the helper
  yourself with `atlas environment`. When you are done, run `atlas cleanup`,
  then `atlas cleanup --apply`, to roll the copies back. Never ask me to copy
  anything.
- Never test on my own desktop and never change privacy permissions. If an
  action's outcome is unknown, never repeat it: take a screenshot, run
  `atlas restart` only if that action was yours, look again, and tell me.

<!-- atlas:end -->
