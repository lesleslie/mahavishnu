---
status: active
role: implementation
kind: plan
date: 2026-12-27
last_reviewed: 2026-12-28
superseded_by:
blocks_on: []
authorization: authorized
topic: mcp-traffic-debugging
title: "mcpsnoop integration for MCP traffic capture and surface checks"
related:
  - scripts/check_mcp_tool_surface.py
  - tests/unit/test_mcp_tool_surface.py
  - docs/plans/2026-12-27-splitrail-agent-cost-telemetry.md
review:
  - 2026-12-27: final two-agent review (implementation-readiness + adversarial technical/security) — findings propagated into phases/validation
  - 2026-12-27: second-round multi-agent review (sqlite-specialist, security-auditor, backend-developer, observability-incident-lead, mcp-integration-expert lenses + random data-retention-specialist generalist) — findings reconciled
  - 2026-12-27: independent structure/contract review — findings reconciled
  - 2026-12-27: independent technical/security review — findings reconciled
requirements:
  - id: REQ-MCPSNOOP-001
    title: "mahavishnu mcp snoop launches an mcpsnoop HTTP proxy in front of the local Mahavishnu MCP server with clear prerequisite and signal handling"
  - id: REQ-MCPSNOOP-002
    title: "A checked-in mcpsnoop baseline and check script let operators and the gate fail on MCP traffic/tool-definition drift offline"
  - id: REQ-MCPSNOOP-003
    title: "MCP debugging workflow, redaction flags, stdio wrapping, and OTLP export limits are documented with tests"
---

# mcpsnoop integration for MCP traffic capture and surface checks

## 1. Outcome

Operators can run `mahavishnu mcp snoop` to put the installed `mcpsnoop`
proxy in front of the local Mahavishnu MCP HTTP server, point an MCP
client at the printed URL, and inspect every JSON-RPC frame in the live
TUI or saved session logs. A checked-in baseline plus
`scripts/check_mcp_session.py` lets a captured session be verified with
`mcpsnoop check` (tool-definition drift, invalid frames, errors, repeated
calls, context budgets) offline and as part of quality checks.

Success signal: the CLI command starts/fails cleanly and forwards
signals; the check script passes on the checked-in fixture and fails on
a deliberately altered fixture; docs show both HTTP and stdio wrapping
recipes and what mcpsnoop redacts.

## 2. Goals

1. Add a first-class `mahavishnu mcp snoop` command that wraps
   `mcpsnoop http --target http://<host>:<port>/mcp` without modifying the
   MCP server or its clients.
2. Provide a reproducible, offline MCP session check (`mcpsnoop check`)
   with a checked-in baseline directory and unit/integration coverage.
3. Document local/CI usage, redaction flags, stdio usage (`mcpsnoop -- <server command>`), and OTLP export caveats (OTLP/HTTP JSON only).

## 3. Non-Goals

- No new MCP server tools or changes to `mahavishnu/mcp/server_core.py`,
  `mcp-common` request middleware, or tool definitions.
- No new mcpsnoop dependency in `pyproject.toml` runtime deps; mcpsnoop
  is an operator/dev binary (Homebrew `mcpsnoop`, installed 0.32.0 as of
  2026-12-27; docs record the version expectation).
- No mandatory mcpsnoop dependency in the merge gate or a new CI provider;
  the check script is runnable locally/optionally by Crackerjack hooks.
- No direct OTLP delivery to Akosha until Akosha accepts OTLP/HTTP JSON
  (tracked by the splitrail plan `REQ-SPLITRAIL-001`); this plan only
  documents mcpsnoop's `--otlp-endpoint` flag and local capture.

## 4. Current Findings

- Bodai is MCP-first (Mahavishnu serves 177 tools across 40 profile-gated
  groups; `scripts/check_mcp_tool_surface.py` guards tools/list via a
  checked-in fixture `tests/fixtures/mcp_surface/tools_list.json`; the
  fixture is used by `tests/unit/test_mcp_tool_surface.py` and
  `tests/unit/test_skill_tool_contract.py`).
- `mcp-common` attaches an OTel request-span middleware only when an OTLP
  endpoint is configured (`mcp_common/server/launcher.py:_attach_request_span_middleware`),
  and exposes no local wire capture or JSON-RPC inspection.
- Installed `mcpsnoop --version` is **0.32.0**. Its help provides: stdio
  shim `mcpsnoop -- <server command>`, `mcpsnoop http --target <url> --listen :7000` transparent HTTP proxy with `--label`,
  `--otlp-endpoint`, `--trace-file`, redaction flags
  (`--redact-secrets`, `--redact-key`, `--redact-value`, `--redact-path`),
  `open`/`inventory`/`diff`/`export`/`mock`/`prune`, `baseline --accept/--reset`, and `check` with signals/assertions (`--baseline`,
  `--max-tools`, `--max-tool-def-bytes`, `--max-round-trips`,
  `--expect-tool`, `--forbid-tool`, format text/junit/sarif/json;
  `--fail-on` accepts `error,invalid,warn,mismatch,pending,late-result, duplicate,drift,loosened,deprecated,incomplete,schema,annotations, instruction,injection,deadline,revision`).
- `--redact-secrets` only scrubs common secret JSON keys in saved trace
  payloads; it does not scrub arbitrary prompt/tool-argument text. The
  wrapper must also expose the repeatable `--redact-key`,
  `--redact-value`, and `--redact-path` pass-throughs and a private
  `--trace-file` option.
- Mahavishnu's MCP start command lives at `mahavishnu/_main_cli.py`
  (`@mcp_app.command("start")`, defaults `DEFAULT_MCP_HOST`/
  `DEFAULT_MCP_PORT`, server class `mahavishnu.mcp.server_core.FastMCPServer`).

## 4.5 Requirements

Mirror of frontmatter: `REQ-MCPSNOOP-001` (CLI wrapper),
`REQ-MCPSNOOP-002` (baseline + check script), `REQ-MCPSNOOP-003`
(documentation + coverage).

## 4.6 Second-round review corrections (binding)

- **Config injection:** `.mcpsnoop.toml` is auto-loaded from cwd. Invoke mcpsnoop from a clean Mahavishnu state dir, refuse launch if cwd/ancestors contain `.mcpsnoop.toml` (or force explicit flags), and test a hostile config trying `--otlp-endpoint`/trace path/redaction overrides.
- **Loopback parsing:** parse `host:port` (split last colon); accept only `localhost` or `ipaddress.is_loopback`; reject bare `:7000`, empty host, `0.0.0.0`, `::`, `127.0.0.1.evil` unless an explicit `--allow-non-loopback` flag is passed; normalize to `127.0.0.1:<port>`; test cases.
- **Trace privacy/retention:** wrapper creates parent 0700 and trace file 0600, refuses trace paths under repo/cwd, pins `MCPSNOOP_HOME` to a 0700 dir; pass default `--redact-value` regexes (Bearer, `sk-`, `ghp_`, `password=`, `Authorization:`) in addition to `--redact-secrets`; restrict `--otlp-endpoint` to loopback unless explicitly opted in; runbook includes concrete retention cadence `mcpsnoop prune --older-than 7d` and state-dir mode. Fix fixture privacy test to assert no prompt/tool-argument text, not just one sentinel.
- **Sessions/signals:** fix `--label fixture` for fixture/baseline; resolve session via `mcpsnoop inventory --format json` or explicit `--session`; account for all `check` signals (`duplicate`, `pending`, `late-result`, `deadline`, `instruction`, `injection`, `mismatch`) by printing counts; add opt-in `--live` mode; use `pytest.mark.skipif(shutil.which("mcpsnoop") is None)` not a new marker; pass through `--no-trace`/`--otlp-header` or mark out of scope.
- **OTLP caveat:** mcpsnoop OTLP JSON spans lack `service.namespace`, so Akosha rejects them unless mapped; keep OTLP pass-through disabled by default and document.

## 5. Implementation Phases

### Phase 1: `mahavishnu mcp snoop` command

**Goal:** launch the mcpsnoop HTTP proxy in front of the local Mahavishnu
MCP server with one command.

**Tasks:**

- Final-review propagation: refuse launch when cwd/ancestors contain `.mcpsnoop.toml`; parse `host:port` and reject `:7000`/empty/`0.0.0.0`/`::`/`127.0.0.1.evil` unless `--allow-non-loopback`; create trace parent 0700/file 0600, refuse paths under repo/cwd, pin `MCPSNOOP_HOME` 0700; default `--redact-value` regexes; restrict `--otlp-endpoint` to loopback; tests for all.
- Add `@mcp_app.command("snoop")` in `mahavishnu/_main_cli.py` (next to
  `mcp_start`) with options: `--host` (default `DEFAULT_MCP_HOST`),
  `--port` (default `DEFAULT_MCP_PORT`), `--listen` (default
  `127.0.0.1:7000`; reject non-loopback hosts unless
  `--allow-non-loopback` is explicitly passed, with a warning),
  `--label` (default `mahavishnu`), `--otlp-endpoint` and `--trace-file`
  (optional pass-throughs; trace-file should point at a private
  directory), wrapper `--redact-secrets/--no-redact-secrets` (default
  enabled; pass bare `--redact-secrets` to mcpsnoop only when enabled),
  and repeatable `--redact-key`, `--redact-value`, `--redact-path`
  pass-throughs.
- Resolve `mcpsnoop` on `PATH` via `shutil.which`; if absent, print the
  install hint (`brew install mcpsnoop`) and exit non-zero without
  starting anything. If present, normalize the listen address and print
  the proxy URL (e.g. `http://127.0.0.1:7000/mcp`) and target
  (`http://<host>:<port>/mcp`), then run
  `mcpsnoop http --target <target> --listen <listen> --label <label> ...`
  as a subprocess in the foreground with inherited stdin/stdout/stderr.
- Forward SIGINT/SIGTERM to the child and exit with its code; if the
  target MCP server is not running, pass through mcpsnoop's connection
  error (fail visibly; do not auto-start the server).
- Unit-test with a mocked subprocess/which: missing binary, argument
  construction for defaults/overrides, redact on/off and repeatable
  redaction flags, loopback rejection/override, signal forwarding,
  non-zero exit propagation; no real MCP server needed.

**Exit criteria:** `mahavishnu mcp snoop --help` documents options; unit
tests pass; the command does not import mcpsnoop as a Python dependency.

#### Integration Contract

- **Triggered from:** `mahavishnu mcp snoop` in
  `mahavishnu/_main_cli.py` (Typer `mcp_app`).
- **Returns to / updates:** an external `mcpsnoop http` process whose
  trace is written to mcpsnoop's session log/state directory; no
  Mahavishnu state is mutated.
- **Demonstrable by:** `uv run pytest tests/unit/test_mcp_snoop_cli.py -q`
  and `uv run mahavishnu mcp snoop --help` (or the installed CLI).
- **Rollback signal:** missing `mcpsnoop` exits non-zero with the
  install hint; child failure is propagated to the caller's exit code;
  no fallback silently passes traffic uninspected.
- **Observability added:** printed proxy URL/target and mcpsnoop session
  log path; optional `--otlp-endpoint` pass-through (local/collector).
- **Fulfils:** `REQ-MCPSNOOP-001`
- **Code markers:** `# req: REQ-MCPSNOOP-001` on the command and tests.

### Phase 2: Checked-in baseline and offline session check

**Goal:** `mcpsnoop check` can validate a captured session reproducibly
and fail on regressions.

**Tasks:**

- Final-review propagation: fix `--label fixture`; resolve session via `inventory --format json`/`--session`; print all `check` signal counts (`duplicate,pending,late-result,deadline,instruction,injection,mismatch`); opt-in `--live` mode; `pytest.mark.skipif(shutil.which("mcpsnoop") is None)`; check in `tests/fixtures/mcpsnoop/session.jsonl` with no prompt/secret text.
- Check in a small, redacted fixture capture under
  `tests/fixtures/mcpsnoop/` generated from a minimal fixed fixture MCP
  server through mcpsnoop (not the live 177-tool Mahavishnu surface, so
  ordinary tool-description churn does not break the check) plus a
  trusted baseline directory under `tests/fixtures/mcpsnoop/baseline/`
  created with `mcpsnoop baseline --accept --baseline <dir> <log>`. Assert
  the checked-in fixture contains no secret and no prompt/tool-argument text.
- Add `scripts/check_mcp_session.py` that takes a session log/directory
  (`--log`, default: explicit `--session` or resolved via `mcpsnoop inventory --format json` (label `fixture` for fixtures)) and a
  `--baseline tests/fixtures/mcpsnoop/baseline`, runs
  `mcpsnoop check --format json --baseline <dir> --fail-on error,invalid,warn,mismatch,drift,loosened,incomplete,injection,instruction <session>`
  (deliberately these signals; document why the others are not fatal),
  prints a concise summary, and exits non-zero on failure. Include
  `--update-baseline` which runs `mcpsnoop baseline --accept` (explicit,
  audited by git diff) and a `--print-command` mode for debugging.
- Document the baseline refresh workflow and add tests that run
  `scripts/check_mcp_session.py --log <fixture> --baseline <checked-in baseline>` against the fixture (must pass) and a mutated copy of the
  fixture (must fail), using `mcpsnoop` if available (use `pytest.mark.skipif(shutil.which("mcpsnoop") is None, reason=...)` when the binary is absent).
- Keep `scripts/check_mcp_tool_surface.py` unchanged; its fixture remains
  the authoritative tool-name/description check for the live surface.

**Exit criteria:** the fixture + baseline are checked in; the script
returns 0 on the fixture and non-zero on a corrupted/mutated log;
tests pass when mcpsnoop is installed (and skip explicitly otherwise).

#### Integration Contract

- **Triggered from:** operator/pipeline invocation
  `python scripts/check_mcp_session.py --log <session> --baseline tests/fixtures/mcpsnoop/baseline`,
  and the pytest suite (`tests/unit/test_mcp_snoop_check.py`).
- **Returns to / updates:** stdout summary + exit code; baseline directory
  only when `--update-baseline` is explicitly passed (checked into git
  for review).
- **Demonstrable by:** `uv run pytest tests/unit/test_mcp_snoop_check.py -q`
  and a direct run on the checked-in fixture.
- **Rollback signal:** non-zero `mcpsnoop check` result blocks the caller;
  corrupted/missing fixture or baseline is a hard error, not a skip.
- **Observability added:** JSON check summary (signals/assertions with
  counts) printed by the script; mcpsnoop session log files remain the
  raw evidence.
- **Fulfils:** `REQ-MCPSNOOP-002`
- **Code markers:** `# req: REQ-MCPSNOOP-002` on the script and tests.

### Phase 3: Documentation, stdio/redaction recipes, and OTLP boundary

**Goal:** operators know when and how to use mcpsnoop without mistaking
it for production telemetry.

**Tasks:**

- Final-review propagation: runbook includes `mcpsnoop prune --older-than 7d`, state-dir modes, default redact-value patterns, loopback-only OTLP caveat (no `service.namespace`).
- Add a new MCP traffic debugging runbook `docs/mcp/MCP_TRAFFIC_DEBUGGING.md`
  (link from `docs/CLI_REFERENCE.md` under `mcp`): HTTP proxy recipe
  (`mahavishnu mcp snoop`), stdio recipe (`mcpsnoop -- <server command>`
  for non-Mahavishnu stdio servers), live TUI/inventory/diff/export
  usage, redaction flags and `--trace-file` private directory/permission
  guidance, session-log location and `mcpsnoop prune` cadence, loopback
  warning, and the baseline/check workflow.
- State the OTLP boundary explicitly: mcpsnoop `--otlp-endpoint` sends
  OTLP/HTTP JSON; Akosha's current OTLP receiver accepts protobuf only, so
  direct Akosha export is deferred until `REQ-SPLITRAIL-001` lands
  (`docs/plans/2026-12-27-splitrail-agent-cost-telemetry.md`); use local
  logs/TUI or export json/html/text/har until then.
- Reference mcpsnoop only as optional dev tooling; do not add it to
  runtime dependency groups; record the installed/expected version
  (0.32.0) and upgrade note in docs.
- Add `tests/unit/test_mcp_snoop_docs.py` asserting the runbook exists and
  is linked from `docs/CLI_REFERENCE.md` (the concrete doc check below).

**Exit criteria:** docs exist and are linked from CLI/MCP docs; a reader
can start a proxy, capture a session, run check, and find/redact logs
using only the docs; no runtime dependencies changed.

#### Integration Contract

- **Triggered from:** operator following `docs/mcp/...` and
  `docs/CLI_REFERENCE.md`; documentation audit scripts in the merge gate.
- **Returns to / updates:** `docs/mcp/` (new section/runbook),
  `docs/CLI_REFERENCE.md`, and links from MCP docs.
- **Demonstrable by:** `uv run pytest tests/unit/test_mcp_snoop_docs.py -q`
  (plus the documented commands running against a local Mahavishnu MCP
  server).
- **Rollback signal:** doc-link/lint failures in the gate; no runtime
  code path depends on mcpsnoop.
- **Observability added:** documented session-log path, baseline
  directory, and JSON check output.
- **Fulfils:** `REQ-MCPSNOOP-003`
- **Code markers:** `# req: REQ-MCPSNOOP-003` on any doc test asserting
  the links/commands.

## 6. Required Code Changes

- [ ] `mahavishnu/_main_cli.py` — add `mcp snoop` command.
- [ ] `scripts/check_mcp_session.py` — offline check script.
- [ ] `tests/fixtures/mcpsnoop/` — redacted session fixture + baseline.
- [ ] `tests/unit/test_mcp_snoop_cli.py`,
  `tests/unit/test_mcp_snoop_check.py`, `tests/unit/test_mcp_snoop_docs.py` — new tests.
- [ ] `docs/mcp/MCP_TRAFFIC_DEBUGGING.md` + `docs/CLI_REFERENCE.md` link/entry.

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence |
|---|---|---|
| `uv run pytest tests/unit/test_mcp_snoop_cli.py tests/unit/test_mcp_snoop_check.py tests/unit/test_mcp_snoop_docs.py -q` | pass (or clear skip when mcpsnoop absent for binary-backed tests) | output |
| `uv run mahavishnu mcp snoop --help` | options shown; command registered | CLI output |
| `mcpsnoop check --baseline tests/fixtures/mcpsnoop/baseline <fixture log>` | exit 0 on fixture, non-zero on mutated copy | test + CLI |
| `rg -n 'mcpsnoop' pyproject.toml mahavishnu/` | no runtime dependency added; only CLI wrapper mention | rg output |
| `uv run python scripts/check_mcp_session.py --log tests/fixtures/mcpsnoop/session.jsonl --baseline tests/fixtures/mcpsnoop/baseline` | exit 0 on fixture; non-zero on mutated copy | test/CLI |
| `uv run pytest tests/unit/test_mcp_tool_surface.py -q` | unchanged and green | output |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| mcpsnoop not installed in some environments | Medium | CLI checks PATH and exits with install hint; binary-backed tests skip with explicit reason; no runtime dependency. |
| Captured session logs contain secrets/prompts | Medium | Default wrapper `--redact-secrets` plus pass-through `--redact-key/--redact-value/--redact-path`; document private `--trace-file` directory and `mcpsnoop prune`; only check in redacted fixture logs with a sentinel-secret assertion. |
| Version drift in mcpsnoop flags/output changes | Medium | Pin documented minimum version in docs; script parses JSON defensively and fails with a clear message on unsupported output. |
| Confusion with Akosha OTLP (JSON vs protobuf) | Low | Docs state boundary and defer direct export to the splitrail plan; no OTLP activation by default. |

## 9. Decision Rule

Done when `mahavishnu mcp snoop` works, the check script/baseline is
reproducible, and docs let an operator use them. If scope must be cut,
cut the baseline refresh convenience (`--update-baseline`) before the
CLI prerequisite handling, redaction defaults, or the check script's
non-zero failure behavior.
