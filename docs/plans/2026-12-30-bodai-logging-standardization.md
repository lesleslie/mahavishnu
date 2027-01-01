---
status: active
role: implementation
kind: plan
date: 2026-12-30
last_reviewed: 2027-01-01
superseded_by:
blocks_on: []
topic: observability
authorization: authorized
title: "Bodai logging standardization Implementation Plan"
related:
  - docs/specs/2026-12-30-pax-log-viewer-design.md
  - docs/plans/2026-12-30-pax-log-viewer.md
  - docs/decisions/2026-11-14-hooks-log-to-stderr.md
  - docs/decisions/bodai-observability-pattern.md
  - docs/adr/001-use-oneiric.md
  - docs/plans/2026-11-19-fleet-standardisation.md
  - docs/plans/2026-12-27-splitrail-agent-cost-telemetry.md
requirements:
  - id: REQ-LOGSTD-001
    title: "One renderer: stdlib records and structlog events in oneiric's process both traverse one processor chain and produce the same fields in JSON and console mode"
    implementation_repo: oneiric
  - id: REQ-LOGSTD-002
    title: "oneiric.core.logging.configure_logging replaces only the root handlers it installed; replacing a host's handlers requires an explicit opt-in"
    implementation_repo: oneiric
  - id: REQ-LOGSTD-003
    title: "oneiric's shipped config YAML logging blocks declare only LoggingConfig keys (emit_json, sinks)"
    implementation_repo: oneiric
  - id: REQ-LOGSTD-004
    title: "importing crackerjack mutates no structlog or stdlib logging state; configuration happens only in CLI entry points"
    implementation_repo: crackerjack
  - id: REQ-LOGSTD-005
    title: "crackerjack's logging shim never configures structlog itself (get_logger is configure-free); setup_structured_logging is the single configuration route for its entry points"
    implementation_repo: crackerjack
  - id: REQ-LOGSTD-006
    title: "Every repo declaring structlog pins >=26.1.0; mcp-common declares none; no repo adds a second logging API"
  - id: REQ-LOGSTD-007
    title: "Mahavishnu's bootstrap logging helper stays as a defensive level re-assert with test coverage and cites the contract"
  - id: REQ-LOGSTD-008
    title: "A decision record states the fleet logging contract and oneiric's AGENTS logging guidance points at it"
  - id: REQ-LOGSTD-009
    title: "Pax/Penny plugins configure no logging; plugin loggers are stdlib getLogger(__name__) and a guard test enforces it"
  - id: REQ-LOGSTD-010
    title: "A LoggingSinkConfig without a level inherits LoggingConfig.level, so LoggingConfig(level='DEBUG') emits DEBUG through the default sink"
    implementation_repo: oneiric
---

# Bodai logging standardization Implementation Plan

**Goal:** Remove the process-global logging hazards in the Bodai fleet (a root-handler wipe, import-time structlog mutation, a stdout default) and make the stdout-vs-JSON gap between stdlib `logging` and oneiric's `structlog` go away through one small contract and three localized edits in `oneiric.core.logging`, with crackerjack, mahavishnu, akosha, session-buddy, mcp-common and Pax/Penny aligned to it.

**Architecture:** `oneiric.core.logging` is already the fleet's logging owner (dependency: `oneiric>=0.43.0` in mahavishnu/crackerjack/mcp-common, `>=0.44.0` in akosha/session-buddy). Keep it, and change three things inside it: render stdlib records through the same `structlog` processor chain (`ProcessorFormatter`), stop `basicConfig(force=True)` wiping a host's root handlers by default, and fix its own dead config keys. Then delete crackerjack's import-time `structlog.configure`, keep mahavishnu's workaround as a defensive re-assert, align structlog floors, and state the rules for Pax plugins (which never configure logging). No new logging framework, no mass call-site rewrite.

**Scope:** oneiric, mahavishnu, akosha, session-buddy, crackerjack, mcp-common, and pax (via Penny's plugin/launcher rules only; no upstream Pax change).

**Owning repo:** mahavishnu is the owning repo for cross-repo plans (precedent: `docs/plans/2026-11-19-fleet-standardisation.md`); the plan is entered in `docs/plans/PLAN_INDEX.md`.

**Planning-only note:** this plan was produced on 2026-12-30 from the source trees and the installed Pax package. Nothing in it was implemented on that date.

## 1. Outcome

When this plan ships:

- A stdlib `logging.getLogger(__name__).info(...)` record and a `oneiric.core.logging.get_logger(...).info(...)` event written in the same process, after `oneiric.core.logging.configure_logging`, look the same: timestamp, level, logger name, message/event, service metadata, and OTel trace/span ids when a span is active — JSON when `emit_json` is on, console otherwise. Today the stdlib record prints as a bare message through the `%(message)s` formatter (`oneiric/oneiric/core/logging.py:165`).
- `configure_logging` installed into a host that already owns its root handlers (Pax, a test harness, a hook wrapper) does not delete those handlers. Today `logging.basicConfig(..., force=True)` does (`oneiric/oneiric/core/logging.py:291-295`).
- `import crackerjack` has no process-global logging side effect. Today it sets eight stdlib loggers to WARNING with `propagate=False` and configures structlog to WARNING (`crackerjack/crackerjack/__init__.py:11-59`).
- A decision record states the contract in one place, and the Pax/Penny plugin rule is enforced by a test.

Success is measured by the guard tests below passing in each repo and by `crackerjack run -v -f` staying green in the six repos that carry a gate.

## 2. Goals

1. One renderer for the six repos: every record emitted after `configure_logging` goes through one processor chain and carries the contract fields (REQ-LOGSTD-001).
1. No process-global logging side effect from a library import or from configuring into a host that already has handlers (REQ-LOGSTD-002, REQ-LOGSTD-004).
1. Shipped config says what the code reads (REQ-LOGSTD-003).
1. One version floor for `structlog`, and no second logger API added anywhere (REQ-LOGSTD-006).
1. Explicit rules for Pax/Penny: no plugin or launcher configures logging; the live-display suppression Pax already has is not defeated (REQ-LOGSTD-009).
1. The rules are written down once (decision record), not in seven code comments (REQ-LOGSTD-008).

## 3. Non-Goals

1. Not migrating stdlib `logging.getLogger` call sites to `oneiric.core.logging.get_logger`, or the reverse. There are ~241 mahavishnu, ~158 crackerjack, ~118 session-buddy, ~69 akosha, ~24 mcp-common, ~21 oneiric stdlib files against 102/65/17/11/1/0 oneiric-`get_logger` files; both APIs stay legal (see §5 Axis 1).
1. Not stripping `structlog` out of oneiric, and not writing a shared logging library or module outside `oneiric.core.logging`.
1. Not adding `loguru`, a new log exporter, or OTel log export. None of the six repos has a `LoggingHandler` or `LoggerProvider` today; this plan keeps that.
1. Not changing Pax upstream (and, per the operator's direction for Penny work, any Pax-side change stays in a plugin or the launcher unless a real Pax bug or feature request is found; none is needed here).
1. Not changing the pax-log-viewer's pager, row rendering, or `pax.log`/`telemetry.log`/`asyncio.log` file names or rotation (`docs/specs/2026-12-30-pax-log-viewer-design.md` reads those files as-is).
1. Not changing hook stdout semantics beyond restating the existing rule (`docs/decisions/2026-11-14-hooks-log-to-stderr.md`).

Anti-goal: a new wrapper `get_logger` re-exported per repo, or a lint rule implemented as a new ruff plugin; a repo-local test is the enforcement vehicle.

## 4. Current Findings (verified 2026-12-30, file:line)

File counts are over each repo's Python package directory, excluding tests/examples/scripts/build. Installed `structlog` is `26.1.0` in all six venvs (`*.dist-info` in `.venv`).

### 4.1 Two logging APIs per repo

| Repo | Source files | `oneiric.core.logging` import files | `structlog.get_logger` files | stdlib `logging.getLogger` files | structlog floor |
|---|---|---|---|---|---|
| oneiric | 259 | 102 (`get_logger`) | 1 (inside `core/logging.py:340` only) | 21 | `>=26.1.0` (`pyproject.toml:33`) |
| mahavishnu | 660 | 65 | 2 (`ingesters/content_ingester.py:39,75`; `cli/ingestion_cli.py:15,28`) | 241 | `>=26.1.0` (`pyproject.toml:129`) |
| akosha | 114 | 0 (3 files call `configure_logging` only) | 0 | 69 | `>=24.0.0` (`pyproject.toml:25`) |
| session-buddy | 353 | 17 | 3 (`mcp/tools/code_analysis/tools.py:7,12`; `doctor.py:48,62`; `services/git_maintenance.py:31,52`) | 118 | `>=25.5.0` (`pyproject.toml:51`) |
| crackerjack | 463 | 11 | 1 (`services/logging.py:8,101`) | 158 | `>=26.1.0` (`pyproject.toml:170`) |
| mcp-common | 109 | 1 (`mcp_common/tools/dispatch.py:31`) | 0 | 24 | none declared |
| pax (installed) | 22 modules with `import logging` | n/a | 0 | 48 `getLogger` calls | no structlog dist |

The prompt's rough counts were close; the table is the measured set. `oneiric` is a declared dependency of all five other repos (`mahavishnu/pyproject.toml:62`, `akosha:21`, `session-buddy:103`, `crackerjack:116`, `mcp-common:35`).

### 4.2 Oneiric owns the stack

`oneiric/oneiric/core/logging.py`:

- `LoggingSinkConfig` (:30-55): target default `stderr` (:31-40), level default `INFO` (:41), file rotation defaults 5 MB x 5 (:24, :43-50), optional HTTP sink (:51-55).
- `LoggingConfig` (:58-98): `level` (:59-66, env alias `ONEIRIC_LOG_LEVEL`), `emit_json: bool = True` (:67-70), `service_name` (:71-74), `environment`/`release` (:75-82), `include_trace_context: bool = True` (:91-94), `sinks` default one stderr sink (:95-98). Bound as `OneiricSettings.logging` (`oneiric/oneiric/core/config.py:407`).
- Processors: contextvars (:265), `filter_by_level` (:266), `add_logger_name` (:267), `add_log_level` (:268), ISO timestamper (:263, :269), `_add_service_metadata` (:119-132, :270), `_normalize_oneiric_tags` (:135-154, :271; maps `domain`, `key`, `provider`, `workflow`, `run_id`, `node`, `event_topic`, `event_handler`, `operation`, `adapter`, `category` to `oneiric.*`), `PositionalArgumentsFormatter` (:272), `StackInfoRenderer` (:273), `format_exc_info` (:274), `_otel_context_processor` (:101-107, :281; `trace_id`/`span_id` when a span is valid), then `JSONRenderer` or `ConsoleRenderer` (:285-288).
- Handlers: `_build_handlers` (:157-159), `_create_handler` sets `logging.Formatter("%(message)s")` (:162-166).
- `configure_logging` (:250-304): calls `logging.basicConfig(level=..., handlers=handlers, force=True)` (:291-295) then `structlog.configure(processors=..., logger_factory=structlog.stdlib.LoggerFactory(), wrapper_class=structlog.make_filtering_bound_logger(level), cache_logger_on_first_use=True)` (:297-304).
- `get_logger(name=None, **initial_values)` is a thin `structlog.get_logger(...)` wrapper that configures nothing (:339-343).
- Context helpers: `bind_log_context` (:307-310), `clear_log_context` (:313-317), `scoped_log_context` (:320-331); `configure_early_logging` (:334-336) is a flag setter only.
- Callers of `configure_logging`: `oneiric/oneiric/cli/__init__.py:784` and `oneiric/main.py:42` only.
- Tests: `oneiric/tests/core/test_logging.py` (75 lines), `test_logging_comprehensive.py` (819), `test_logging_extended.py` (246), `test_logging_branches.py` (117).

Consequence today: a stdlib record reaching oneiric's handler is formatted by `%(message)s` — no timestamp, no level, no logger name, and not JSON even when `emit_json=True` (the default). Only structlog events traverse the processor chain.

### 4.3 Verified process-global hazards

1. **`force=True` wipes the host's root handlers.** `oneiric/core/logging.py:291-295` calls `logging.basicConfig(..., force=True)`. Any handler already on the root logger — a host's file handler, Pax's `_LogFile` on root, a test's capture handler — is removed. The stdlib root level is also replaced by `cfg.level`.
1. **`cache_logger_on_first_use=True` freezes previously created loggers.** `oneiric/core/logging.py:303` (and crackerjack's two `structlog.configure` calls). Crackerjack's own comment explains the consequence: module-level `get_logger()` results cached before a later `configure` keep the old `wrapper_class`, so a later configure cannot unsilence them (`crackerjack/crackerjack/__init__.py:41-49`).
1. **Crackerjack mutates logging on import.** `crackerjack/crackerjack/__init__.py:11-59`: when `--debug`/`-d`/`--ai-debug` is absent from `sys.argv`, it sets `crackerjack` to WARNING (:12-13), forces eight loggers (`uvicorn`, `fastapi`, `httpx`, `httpcore`, `oneiric`, `Oneiric`, `oneiric.core`, `oneiric.runtime`) to WARNING with `propagate=False` (:15-27), and calls `structlog.configure(wrapper_class=make_filtering_bound_logger(WARNING), cache_logger_on_first_use=True)` (:56-59). It is import-time behaviour in a library.
1. **Mahavishnu works around it.** `mahavishnu/core/bootstrap.py:33-123` documents the incident (:36-72) and re-asserts the structlog level (:94-97) and installs a stdlib root handler if there is none (:104-120), called from `mahavishnu/core/app.py:317` (after imports that pull in crackerjack) and `mahavishnu/mcp/lifecycle.py:479`. It deliberately does not call oneiric's `configure_logging` (:74-80). Covered by `tests/unit/test_logging_configuration.py` (103 lines).
1. **structlog's default sink is stdout.** `oneiric.core.logging.get_logger` configures nothing, so before any `configure_logging` the structlog default `PrintLoggerFactory` writes to stdout. The Claude Code hook incident and its rule are recorded in `docs/decisions/2026-11-14-hooks-log-to-stderr.md`; the helper `mahavishnu/hooks/logging_to_stderr.py:55-66` pins structlog to stderr via `PrintLoggerFactory(file=_StderrStream())` (a proxy resolving `sys.stderr` at write time, :29-52). It is called at the top of `.claude/hooks/jot-*.py` and `.pax/hooks/jot-*.py`.
1. **The other repos configure from entry points only.** `akosha/akosha/cli.py:298-306` and `:388-396` (`emit_json=False`), `akosha/akosha/main.py:629-636` (`if __name__ == "__main__"` demo), `session-buddy/session_buddy/server_optimized.py:1517-1524` (`emit_json=False`), `crackerjack/crackerjack/runtime/oneiric_workflow.py:148`, `crackerjack/crackerjack/cli/handlers/changelog.py:233` (`emit_json=True`), `crackerjack/crackerjack/__main__.py:310` -> `_configure_logging` (:550). mcp-common configures nothing (no `basicConfig`/`addHandler`/`setLevel` in `mcp_common/`).

### 4.4 Pax interactive display (installed `pydantic_ai_pax-1.1.1.dev62+ef5b3405d6`, 22 modules log, 48 `getLogger`, stdlib only)

- `ui/telemetry_log.py`: `_LogFile` (:37-72) is a `RotatingFileHandler` (cap 1 MB, backup 1, owner-only `0600`, `delay=True`) whose `filter` (:60-72) writes a record only when no other handler on the propagation chain writes it (`_propagation_chain` :75-87, `_writes` :90-105, `_shown` :108-116).
- `telemetry_log(path, console)` (:119-128) redirects `logfire`/`opentelemetry` WARNING+ to `telemetry.log`.
- `unhandled_log(path, names, notice, console, catch_last_resort=False)` (:131-175) adds the `_LogFile` to the named loggers that are not already shown (:153-155); with `catch_last_resort=True` it swaps `logging.lastResort` for the same handler (:156-161) and restores it on exit (:164-169). It prints `notice ... See <path>` on exit only if something was written (:170-175).
- `_runtime_hooks` (:178-227) routes warnings, unraisable errors and uncaught thread tracebacks through `logging` and suppresses `pydantic_ai`'s banner for the session.
- `runtime_log` (:311-325) is the whole bundle for `pax.log` with `names=('',)` (the root logger) and `catch_last_resort=True`, plus the FastMCP stderr-handler detacher (:247-308).
- `app.py:246-256` wraps each interactive session with `telemetry_log(...telemetry.log)`, `unhandled_log(...asyncio.log, ('asyncio',))`, `runtime_log(...pax.log)`, and `relay_stderr() if console.is_terminal`.
- `__main__.py:17-33` adds a `NullHandler` to `logfire`/`opentelemetry` while the CLI runs (:59) so the SDK fallback never prints to stderr; `ui/stderr_relay.py:78` copies fd 2 to the terminal (so a genuine stderr handler's lines land over the live display).
- `builtin_plugins/logfire.py:171-195` calls `logfire.configure(..., console=False, inspect_arguments=False, scrubbing=logfire.ScrubbingOptions(callback=telemetry.keep_names, ...))`; `ui/telemetry.py:315` is `keep_names`. Logfire does not attach a stdlib `LoggingHandler` automatically (its shipped `logfire/.agents/skills/logfire-instrumentation/references/python/logging-patterns.md` documents the explicit `getLogger().addHandler(logfire.LogfireLoggingHandler())`), and Pax does not add one.
- **Why a plugin or library that configures logging tears the display:** `oneiric.core.logging.configure_logging` installs a `StreamHandler(sys.stderr)` on root and removes Pax's `_LogFile` root handler (`force=True`). From then on WARNING+ records go to stderr, which `relay_stderr` copies to the terminal over the live UI (and `_shown()`/`_LogFile.filter` can no longer redirect them because a root writer now exists). Before that call, `runtime_log` holds every unhandled root record in `pax.log`.
- Penny plugins today do not configure logging: `continuity_knowledge.py:46`, `continuity_lifecycle.py:53`, `iterm2.py:214`, `kit_inbox.py:70`, `penny.py:46` take a stdlib module logger and log at DEBUG only; `penny-pax-launch.py` has no logging calls. None writes to `sys.stderr` or calls bare `print` (they print through the Pax console in `penny.py`/`run_summary.py`).

### 4.5 Telemetry / Logfire / OTel

- No repo exports logs over OTel: no `LoggingHandler`/`LoggerProvider` anywhere in the six package trees.
- OTel trace correlation exists only in oneiric's processor (`oneiric/core/logging.py:101-107`), so only structlog events carry `trace_id`/`span_id` today.
- Mahavishnu adds a **span** exporter for Logfire to the active tracer provider (`mahavishnu/core/observability.py:59-78, 273-305, 603`) — no log path.
- Oneiric's optional `LogfireMonitoringAdapter` (`oneiric/oneiric/adapters/monitoring/logfire.py:1-50`, extra `monitoring-logfire` in `oneiric/pyproject.toml:452-460`) is an adapter, not configured by logging.
- Redaction is separate and stays so: `mahavishnu/core/secure_logging.py` (credential patterns), Pax's `keep_names` scrub callback.

### 4.6 Drift and incidental bugs found

- **Dead config keys (oneiric):** `oneiric/config/lite.yaml:47-55` and `oneiric/config/standard.yaml:60-68` declare `logging: {format: "json", handlers: [...]}`. `LoggingConfig` has neither key (it reads `emit_json` and `sinks`), and pydantic's default `extra="ignore"` drops them silently — the same dead-knob class as `docs/plans/2026-11-05-config-that-nobody-reads.md`.
- **crackerjack shim never marks itself configured:** `crackerjack/services/logging.py:75-92` assigns `_configured = True` at :92 without a `global _configured` (only `get_logger` at :96 declares it), so the module flag stays `False` and the first `get_logger` call re-runs `_configure_structlog_correlation`. `_logger_cache` (:20) is never used; `json_output` is passed at :90 and unused in `_configure_structlog_correlation` (:50-72).
- **Duplicate `_SUPPRESS_EVENTS = False`** at `oneiric/core/logging.py:27` and `:241` (cosmetic).

## 5. Brainstorm: options and trade-offs

### Axis 1 — What "standardized" means

| Option | What it solves | Cost / risk | Owner | Verdict |
|---|---|---|---|---|
| A. One call style: ban stdlib `getLogger`, move every file to `oneiric.core.logging.get_logger` | One API | ~630 stdlib files rewritten across six repos, `%`-style logging rewritten to kwargs, structlog forced into mcp-common; no user-visible payoff beyond what D gives | every repo | Rejected |
| B. One shared config helper: every repo calls `oneiric.core.logging.configure_logging` at its entry points | One config path | Leaves the stdlib/structlog shape gap (4.2); imports the `force=True` hazard into every host | oneiric | Insufficient alone |
| C. One canonical library everywhere (import `oneiric.core.logging`), including in mcp-common and Pax plugins | One owner | mcp-common would take structlog; a Pax plugin importing oneiric drags the config call into the live TUI process (4.4) | oneiric | Rejected for mcp-common/Pax |
| **D. One minimal shared contract**: call spelling is free, output fields/levels are fixed, one renderer (oneiric), entry points own configuration, forbidden patterns named | The actual hazards (4.3, 4.4) plus the shape gap | Three small edits in oneiric + one in crackerjack + docs/guard test | oneiric owns the contract; mahavishnu owns the cross-repo rule record | **Recommended** |

### Axis 2 — Backend

- **stdlib logging only** (strip structlog from oneiric): would rewrite 102 + 65 + 17 + 11 `get_logger` files, discard `LoggingConfig`/contextvars helpers/OTel processor; a big change that trades a working stack for a smaller dependency list. Rejected.
- **structlog only** (Option A above). Rejected.
- **Bridge — `structlog.stdlib.LoggerFactory` + `ProcessorFormatter`** (recommended): oneiric already routes structlog events through stdlib handlers via `LoggerFactory` (:299) and a stdlib handler (:162-166). Moving the final renderer into a `ProcessorFormatter` on the handler lets stdlib records enter the same chain (`foreign_pre_chain`), producing the same fields and JSON for both APIs. Cost: rework the chain in `oneiric/core/logging.py:263-304`, one handler formatter change, new tests; risk of double rendering if the chain is split wrong — the structlog side must end with `ProcessorFormatter.wrap_for_formatter`, the handler owns the renderer. Fallback (smaller, not preferred): keep structlog JSON and give the stdlib handler a plain `%(asctime)s %(levelname)s %(name)s: %(message)s` formatter — useful console output, but stdlib records still are not JSON in `emit_json=True` mode.
- **`extra=` flat-in-record vs structlog kwargs**: leave as-is per API (`extra={...}` for stdlib loggers is the stdlib spelling; structlog kwargs for `get_logger`). The contract fixes field names (`trace_id`, `span_id`, `service.name`, the `oneiric.*` tags), not call syntax. No bridge code.
- **Who owns `get_logger`, import boundary**: `oneiric.core.logging.get_logger` stays the only structured API. Repos that already depend on oneiric and use it keep it; repos and modules that use stdlib keep stdlib; mcp-common does not declare structlog and does not add a wrapper; Pax plugins stay stdlib-only and never import oneiric.

### Axis 3 — Process-global config hazards

- `force=True` in `configure_logging`: replace with *replace-only-what-I-installed* (module-level set of installed handlers), plus `replace_root_handlers: bool = False` (operator-approved name, 2027-01-01) for a process owner that wants a clean root. Solves the host-handler wipe for Pax, hooks, tests, embedders. Cost: small edit + tests; migration risk: a caller relying on two configure calls replacing each other still works because the installed set is ours.
- `cache_logger_on_first_use=True`: keep (it is what makes logger creation cheap) but the contract's rule "only entry points configure" plus crackerjack's import-time removal is what removes the freeze hazard. Do not add a per-logger opt-out.
- **Library vs application ownership**: the rule is "libraries never configure; entry points configure." Enforced by tests (crackerjack import-time guard; the plugin AST guard), not by lint.
- `propagate=False` on another package's logger (crackerjack's 8 names): removed with the rest of the import-time block; if the CLI entry wants the same quieting, it sets it after configuring.
- Multiple libraries configuring in one process: with the rule plus handler-identity replacement, a second `configure_logging` (e.g. mahavishnu's re-assert path) no longer destroys the first one's handlers unless asked.

### Axis 4 — Sinks, output, environments

- Default sink: **stderr** for every library and handler (oneiric's default already is, :31-40; hooks pin stderr explicitly, `docs/decisions/2026-11-14-hooks-log-to-stderr.md`); **a library, hook or plugin never writes logs to stdout**. Entry points keep whatever operator-visible sink they already choose (the mahavishnu `~/.local/state/mcp/logs/mahavishnu.log` path noted at `bootstrap.py:69-72`).
- Console vs JSON: `emit_json` stays the switch; default stays `True` in the model, with akosha and session-buddy passing `emit_json=False` explicitly at their entry points (current behaviour preserved).
- Rotation and directories: reuse `LoggingSinkConfig` file sink (5 MB x 5, :24, :43-50) and Pax's `_LogFile` (1 MB x 1) unchanged. Pax log files keep their names (`pax.log`, `telemetry.log`, `asyncio.log`, `app.py:248-255`) — the log-viewer plan reads them.
- Pax TUI: no stderr writer; if a plugin wants to tell the operator something, it uses the Pax console/host surface (as `penny.py`/`run_summary.py` do), not logging configuration.

### Axis 5 — Telemetry

- Keep logs local by default; keep span-only Logfire/OTel (mahavishnu `observability.py:273-305`). Do not add OTel log export or a Logfire log handler in this pass: it doubles the export surface and would need scrubbing decisions per repo.
- Keep OTel trace/span id correlation in the shared processor — it comes for free for stdlib records once Phase 1 lands.
- Scrubbing stays where it is (Logfire `keep_names`, mahavishnu `secure_logging`); the contract forbids configuring an exporter from a library.

### Axis 6 — Pax and plugins

- Pax needs **no code change**. Its `runtime_log` already captures unhandled root WARNING+ records into `pax.log` (`ui/telemetry_log.py:131-175, 311-325`) and leaves any logger that already has an application handler alone (`_shown`, :108-116). The only way a plugin breaks this is by configuring logging itself.
- Rule: a Pax plugin or the launcher never calls `logging.basicConfig`, `logging.config.dictConfig`, `structlog.configure`, any `.addHandler(...)`, `.setLevel(...)`, never sets `propagate = False`, never imports `structlog`, never writes bare `print(...)`/`sys.stderr`; it takes `logging.getLogger(__name__)` and logs at DEBUG. Enforced by an AST guard test over `.pax/home-assets/pax/plugins/*.py` and `penny-pax-launch.py` (all of which pass it today — §4.4).
- Where a Penny need looks like a Pax-side logging limitation: record it as an open question for the operator, not a plugin workaround. The existing `log_viewer.py` work (pax-log-viewer plan) is compatible: it renders files, it does not configure logging.

### Axis 7 — Governance and migration

- Owner of the shared code: **oneiric** (`oneiric.core.logging`). Owner of the cross-repo rule record: **mahavishnu** `docs/decisions/` (precedent: `2026-11-14-hooks-log-to-stderr.md`).
- Order: oneiric (renderer + handler safety + config) -> crackerjack (import-time removal + shim bug) -> mahavishnu (keep the defensive re-assert, test the import-time invariant) -> akosha, session-buddy (floors + dedupe; no call-site churn) -> mcp-common (doc + no-new-structlog) -> Pax/Penny (rule + guard test, no upstream change).
- Version floors: declare `structlog>=26.1.0` wherever declared at all (akosha, session-buddy bump; oneiric/mahavishnu/crackerjack already); mcp-common declares none.
- Enforcement: repo-local tests (no GitHub Actions, no new lint plugin), each running under the repo's own `crackerjack run -v -f` gate and the 88% coverage floor.

### Recommendation

Adopt **Option D** on the **ProcessorFormatter bridge**, owned by oneiric, with the entry-point-only configuration rule, the handler-identity change to `configure_logging`, the dead-key fix, crackerjack's import-time removal, and the Pax/Penny guard. Do **not** migrate call sites, do **not** add a framework, do **not** touch Pax upstream, do **not** add OTel log export.

**Operator decision (2027-01-01): Option D accepted and authorised for implementation, subagent-driven.** All four open questions were answered on 2027-01-01 (see §14): the contract decision record lives in mahavishnu `docs/decisions/`; `LoggingConfig.emit_json` keeps its `True` default; the new keyword is `replace_root_handlers: bool = False`; Pax stays unchanged with the Penny guard test; OTel log export is deferred to a separate plan.

## 6. Overlap analysis (PLAN_INDEX.md · EXECUTION_INDEX.md · decisions · branches)

Checked 2026-12-30: `docs/plans/PLAN_INDEX.md` (686 lines), `docs/plans/EXECUTION_INDEX.md` (25 ranked rows), `docs/specs/2026-12-30-pax-log-viewer-design.md`, `docs/plans/2026-12-30-pax-log-viewer.md`, `docs/adr/001-use-oneiric.md`, `docs/decisions/2026-11-14-hooks-log-to-stderr.md`, `docs/decisions/bodai-observability-pattern.md`, and logging/observability filenames and `grep` hits in the seven repos' plan/decision stores and worktrees/branches.

| Existing item | Where | Relation | Note |
|---|---|---|---|
| `docs/plans/2026-12-30-pax-log-viewer.md` + `docs/specs/2026-12-30-pax-log-viewer-design.md` | PLAN_INDEX rows 357, 427; EXECUTION_INDEX rank 21/25; draft, `operator_required`, topic `pax-adoption` | **Avoids / independent** | It renders a shell tool call's raw `output.log` in a Termflow pager and adds a drop-in plugin `log_viewer.py`. It configures no logging, keeps log files byte-identical and does not touch `pax.log`. This plan's Phase 4 plugin guard covers `log_viewer.py` when it lands. Not a dependency in either direction. |
| `docs/plans/2026-12-27-splitrail-agent-cost-telemetry.md` | PLAN_INDEX row 364; EXECUTION_INDEX rank 11; active, authorized | Independent | Cost/token telemetry via Akosha OTel spans — no logging format, no logger configuration. §5 Axis 5 does not change its signals. |
| `docs/plans/2026-11-19-fleet-standardisation.md` | PLAN_INDEX row 403; EXECUTION_INDEX rank 1; partial, authorized | Independent; same floor-alignment habit | Contains no logging standard (its only "logger" hit is a phrase at line 1231). No REQ-FLEETSTD overlaps this plan. |
| `docs/plans/2026-11-05-config-that-nobody-reads.md` | complete | **Precedent only** | The same dead-knob pattern as the oneiric `logging:` YAML keys; §4.6 cites it, does not reopen it. |
| `docs/specs/2026-10-19-bodai-substrate-otel-v7.md`, `docs/specs/2026-10-20-bodai-otel-substrate-read-path.md` | PLAN_INDEX rows 51, 88 | Independent | OTel traces/metrics substrate only; no log record export named. |
| `docs/decisions/2026-11-14-hooks-log-to-stderr.md` | active decision | **Extends / depends on** | Its rule (a hook pins the sink to stderr before anything logs) is kept verbatim; this plan generalises "the entry point owns the sink". `pin_logging_to_stderr` stays where it is. |
| `docs/decisions/bodai-observability-pattern.md` | active decision | No conflict | EventBridge subscriber pattern; logs are not the event bus. |
| `docs/adr/001-use-oneiric.md` | ADR, complete | **Extends** | "Use Oneiric for configuration and logging" — this plan puts the fleet-level rules beside it and reconciles mahavishnu's deliberate non-use of oneiric's configure (`bootstrap.py:74-80`). |
| `docs/plans/2026-12-20-pax-constellation-layout.md` | active, EXECUTION_INDEX rank 7 | No conflict | Mentions "conversion logging" only as suppressed during scans. |
| Branches / worktrees | across the seven repos | None | No branch name matches logging/structlog/observability besides unrelated `exec-index/*`, `annotations-health`, `refactor/ble001-core-observability`; no worktree carries a logging change. |

Duplication statement: no existing plan is superseded or contradicted. This plan creates the logging standard that PLAN_INDEX does not yet hold and defers to pax-log-viewer for anything about displaying log files.

## 7. Contract (what the decision record in Phase 3 will state)

1. **Call spelling is the module's existing API.** `logging.getLogger(__name__)` or `oneiric.core.logging.get_logger(__name__)`; never a second logger in one file; never a repo-local wrapper/re-export of either.
1. **One renderer, one shape.** After `oneiric.core.logging.configure_logging`, both APIs traverse one processor chain and produce: timestamp (ISO-8601), level, logger name, message/event, service metadata (`service.name`, optional `deployment.environment`, `service.version`), `trace_id`/`span_id` when a span is valid, and the `oneiric.*` tags. JSON when `emit_json=True`; console otherwise.
1. **Only an entry point configures logging.** Libraries, hooks, plugins and tests never call `configure_logging`, `logging.basicConfig`, `logging.config.dictConfig`, `structlog.configure`, never add a root handler, and never change another package's logger level or `propagate`. A test may call the entry point it exercises or simulate a third-party import (restoring the prior state, or in a subprocess), but not from a library module at import time. A hook whose stdout is a protocol channel pins its sink to stderr before anything logs (`docs/decisions/2026-11-14-hooks-log-to-stderr.md`). A host that already owns root handlers keeps them: `configure_logging` replaces only handlers it installed. A handler a host keeps, or adds after `configure_logging`, is not rendered by oneiric's formatter, so structlog events reach it as the event dict unless the host uses the same `ProcessorFormatter`.
1. **Sink and level.** Default sink stderr; a library, hook or plugin never writes logs to stdout; an entry point keeps the operator-visible sink it already chose (mahavishnu's MCP server keeps its stdout sink, which its launcher captures to the operator log); file sinks rotate under the state/log directory; level comes from operator config (`log_level` / `ONEIRIC_LOG_LEVEL`), default INFO.
1. **Telemetry is opt-in and span-first.** Logs stay local unless an operator configures an exporter; a library never configures one; OTel trace/span ids are correlated into the record; no OTel log export in this pass.
1. **Pax/Penny.** A plugin or launcher configures no logging, imports no structlog, writes no bare `print`/`sys.stderr`, and logs via stdlib `getLogger(__name__)` at DEBUG; Pax's `runtime_log` routes it to `pax.log`.

## 8. Implementation Phases

Tasks are numbered 1 to 10 for the subagent-driven executor (each `### Task N` heading is one implementer brief). Phases group the tasks; every task carries its own Integration Contract. Execute in order: Tasks 1 to 3 (oneiric) first, then Tasks 4 to 7, then Task 8, Task 9, Task 10.

### Task 1: Oneiric — stdlib records and structlog events through one processor chain

**Phase 1. Fulfils REQ-LOGSTD-001.**

**Files:**

- Modify: `oneiric/oneiric/core/logging.py` (processor chain :263-288; `_create_handler` :162-166; `configure_logging` :250-304)
- Test: `oneiric/tests/core/test_logging.py`

**What to change:**

1. Split the processor chain into a stdlib-safe part and a renderer. `foreign_pre_chain` holds the stdlib-safe processors: `merge_contextvars`, `add_logger_name`, `add_log_level`, the timestamper, `_add_service_metadata(cfg)`, `_normalize_oneiric_tags`, `_otel_context_processor` when `include_trace_context`, `format_exc_info`, `PositionalArgumentsFormatter` (plus the `suppress_events` `_filter_event_logs` insert :277-278).
1. Structlog's `configure(processors=...)` ends with `structlog.stdlib.ProcessorFormatter.wrap_for_formatter` instead of `JSONRenderer`/`ConsoleRenderer`.
1. Handlers built by `_create_handler` (:162-166) get `structlog.stdlib.ProcessorFormatter(processor=JSONRenderer() if cfg.emit_json else ConsoleRenderer(), foreign_pre_chain=foreign_pre_chain)` instead of `logging.Formatter("%(message)s")`.
1. Keep `logger_factory=structlog.stdlib.LoggerFactory()`, `wrapper_class=structlog.make_filtering_bound_logger(level)`, `cache_logger_on_first_use=True` (:297-304). Keep the public signature `configure_logging(config=None, suppress_events=None)` unchanged in this task.
1. Remove the duplicate `_SUPPRESS_EVENTS = False` at :241 (keep :27).

**Tests to add in `oneiric/tests/core/test_logging.py`:**

- `test_stdlib_record_and_structlog_event_carry_the_same_fields_json` — with `emit_json=True` and a file sink, `logging.getLogger("demo").info("stdlib-line")` and `get_logger("demo").info("structlog-line")` both land in the file as JSON with `timestamp`, `level`, `logger`, `event`/`message`, and `service.name` present.
- `test_console_mode_keeps_level_and_logger_name_for_stdlib_records`.

**Exit criteria:** the two new tests and the existing four oneiric logging test files (`tests/core/test_logging.py`, `test_logging_comprehensive.py`, `test_logging_extended.py`, `test_logging_branches.py`) pass; `ruff check` and `ty check oneiric` clean; `oneiric/core/logging.py` coverage stays at or above the repo floor (88%).

#### Integration Contract

- **Triggered from**: `oneiric.core.logging.configure_logging` (`oneiric/oneiric/core/logging.py:250`), reached from `oneiric/oneiric/cli/__init__.py:784` and `oneiric/main.py:42`; and `get_logger` (`:339`) as imported by the five sibling repos.
- **Returns to / updates**: the process's root logger handlers and structlog configuration; file sinks named in `LoggingConfig.sinks`.
- **Demonstrable by**: `pytest tests/core/test_logging.py -v` in `oneiric`, showing a stdlib record and a structlog event as identical JSON in a file sink.
- **Rollback signal**: a structlog event rendered twice, or a JSON line missing `level`/`logger` (test failure).
- **Observability added**: the stdlib-vs-structlog rendering gap disappears itself; `oneiric.tests.core.test_logging` pins it.
- **Fulfils**: REQ-LOGSTD-001.

### Task 2: Oneiric — host-safe `configure_logging` (handler identity and `replace_root_handlers`)

**Phase 1. Fulfils REQ-LOGSTD-002. Run after Task 1 (same function).**

**Files:**

- Modify: `oneiric/oneiric/core/logging.py` (`configure_logging` :250-304)
- Test: `oneiric/tests/core/test_logging.py`

**What to change:**

1. Replace `logging.basicConfig(level=..., handlers=handlers, force=True)` (:291-295) with root-logger manipulation that tracks the handlers this module installed (a module-level set): remove only those previously installed handlers, add the new ones, set the root logger level. A second call replaces the module's own handlers, never a foreign host handler.
1. Add keyword argument `replace_root_handlers: bool = False` to `configure_logging` (operator-approved name, 2027-01-01). When `True`, also remove any other root handlers (the old `force=True` full-replace behaviour). When `False`, foreign root handlers are preserved.
1. Keep `suppress_events` behaviour intact.

**Tests to add in `oneiric/tests/core/test_logging.py`:**

- `test_configure_logging_preserves_a_foreign_root_handler` — add a `StreamHandler` to the root logger before calling; it survives and receives records.
- `test_configure_logging_replaces_its_own_handlers` — call twice; the first call's handlers are gone, no duplicates.
- `test_replace_root_handlers_replaces_everything` — with `replace_root_handlers=True` the foreign handler is removed.

**Exit criteria:** the three new tests and the existing four oneiric logging test files pass; ruff and ty clean; coverage on `core/logging.py` at or above 88%.

#### Integration Contract

- **Triggered from**: `oneiric.core.logging.configure_logging` (`oneiric/oneiric/core/logging.py:250`) from the CLI entry points (`oneiric/oneiric/cli/__init__.py:784`, `oneiric/main.py:42`) and from the sibling repos' entry points (akosha, session-buddy, crackerjack).
- **Returns to / updates**: the process's root logger handler list and level; the module's installed-handler set.
- **Demonstrable by**: `pytest tests/core/test_logging.py::test_configure_logging_preserves_a_foreign_root_handler -v` passes.
- **Rollback signal**: a root handler installed by a host before `configure_logging` is missing afterwards (test failure).
- **Observability added**: none at runtime; the tests pin the invariant.
- **Fulfils**: REQ-LOGSTD-002.

### Task 3: Oneiric — fix the shipped config logging blocks

**Phase 1. Fulfils REQ-LOGSTD-003.**

**Files:**

- Modify: `oneiric/config/lite.yaml` (:47-55), `oneiric/config/standard.yaml` (:60-68)
- Test: `oneiric/tests/core/test_logging.py`

**What to change:** rewrite the `logging:` blocks to `LoggingConfig` keys (`emit_json`, `sinks` entries with `target`/`level`), or delete the block where the defaults are intended. The old `format` and `handlers` keys are not read by `LoggingConfig` (pydantic ignores them) and must not remain.

**Test to add in `oneiric/tests/core/test_logging.py`:**

- `test_shipped_config_yaml_logging_blocks_validate` — load `config/lite.yaml` and `config/standard.yaml`, assert each `logging:` mapping's keys are a subset of `LoggingConfig.model_fields`, and that the block validates into `LoggingConfig`.

**Exit criteria:** the test passes; both YAML files still parse; the remaining config in them is untouched.

#### Integration Contract

- **Triggered from**: `oneiric` config loading (`oneiric/oneiric/core/config.py:407` `OneiricSettings.logging`), read by `oneiric/oneiric/cli/__init__.py:784` and `oneiric/main.py:42`.
- **Returns to / updates**: `oneiric/config/lite.yaml`, `oneiric/config/standard.yaml`.
- **Demonstrable by**: `pytest tests/core/test_logging.py::test_shipped_config_yaml_logging_blocks_validate -v` passes.
- **Rollback signal**: a YAML parse/validation error on the shipped configs; the test failing.
- **Observability added**: none (configuration truth).
- **Fulfils**: REQ-LOGSTD-003.

### Task 4: Crackerjack — remove the import-time logging mutation, move quieting to the CLI entry

**Phase 2. Fulfils REQ-LOGSTD-004.**

**Files:**

- Modify: `crackerjack/crackerjack/__init__.py` (:11-59 removed; lazy-export machinery at :61+ stays)
- Modify: `crackerjack/crackerjack/__main__.py` (`_configure_logging` :550, called at :310)

**What to change:**

1. Delete the import-time block in `crackerjack/crackerjack/__init__.py:11-59`: the `_EARLY_DEBUG_MODE` argv sniff, the stdlib logger level loop (`crackerjack` at WARNING; `uvicorn`, `fastapi`, `httpx`, `httpcore`, `oneiric`, `Oneiric`, `oneiric.core`, `oneiric.runtime` at WARNING with `propagate=False`), and the `structlog.configure(wrapper_class=make_filtering_bound_logger(WARNING), cache_logger_on_first_use=True)` call. No module-level logger mutation may remain in `crackerjack/__init__.py`.
1. Move that non-debug quieting into `crackerjack/__main__.py:_configure_logging(debug)`: when `debug` is false, set the same stdlib logger levels and `propagate=False` on the four `oneiric*` names; when `debug` is true, apply none of it (debug keeps the current env-var side effects at :559-567). Configure the CLI's logging once in `_configure_logging` through crackerjack's own route (`crackerjack.services.logging.setup_structured_logging`) before applying the quieting.
1. Call `_configure_logging(debug)` before `load_settings(CrackerjackSettings)` at `crackerjack/__main__.py:299` (today the call is at :310, after `load_settings`; `load_settings` emits oneiric config-load log events which must not print before logging is configured).

**Exit criteria:** no logger configuration at import time; `crackerjack --help` and a default CLI run print no oneiric config-load events; a run with `--debug` still emits DEBUG; the existing logging tests pass.

#### Integration Contract

- **Triggered from**: `import crackerjack` (any consumer, e.g. mahavishnu's adapter imports at `mahavishnu/core/app.py:307-317` and `mahavishnu/mcp/lifecycle.py:477-479`); `crackerjack/__main__.py:310`.
- **Returns to / updates**: process logging state (stdlib logger levels and propagation, structlog configuration) - now only from the CLI entry point; no persistent state.
- **Demonstrable by**: a fresh `python -c "import crackerjack"` leaves `structlog.get_config()` and stdlib logger levels untouched (pinned by Task 6's `tests/test_import_logging.py`).
- **Rollback signal**: an INFO line lost in the mahavishnu MCP server after a crackerjack import (`tests/unit/test_logging_configuration.py` failing); a stray oneiric config-load INFO log in crackerjack's CLI output.
- **Observability added**: none to runtime; the guard test pins the invariant.
- **Fulfils**: REQ-LOGSTD-004.

### Task 5: Crackerjack — remove the logging shim's self-configuration and dead state

**Phase 2. Fulfils REQ-LOGSTD-005. Run after Task 4. Reworded 2027-01-01 by controller ruling after the `get_logger` auto-configuration branch was removed.**

**Files:**

- Modify: `crackerjack/crackerjack/services/logging.py` (`_configured`, `_processors`, `_logger_cache`, the `json_output` parameter of `_configure_structlog_correlation`, `get_logger`)
- Test: `crackerjack/tests/test_structured_logging.py`

**What to change:**

1. Remove the dead module state and parameters: `_logger_cache` (never read), `_processors` (assigned, never read), the unused `json_output` parameter on `_configure_structlog_correlation`, and the `_configured` flag (after step 2 nothing in `crackerjack/` reads it). Delete them; do not leave dead parameters or variables behind.
1. `get_logger(name)` returns `structlog.get_logger(name)` directly - it never calls `_configure_structlog_correlation` or `structlog.configure` (plan §7 rule 3: only an entry point configures logging).
1. Keep the public signature `setup_structured_logging(*, level="INFO", json_output=False, log_file=None)` unchanged; it stays the single configuration route for the entry points (`configure_cli_logging`).

**Test to add in `crackerjack/tests/test_structured_logging.py`:**

- `test_get_logger_does_not_configure_structlog` - with `structlog.configure` monkeypatched to a recorder, calling `get_logger("test.module")` does not call it and returns a logger. Hermetic: no global logging state is changed by the test.

**Exit criteria:** the new test and `tests/test_structured_logging.py` plus `tests/services/test_logging.py` pass.

#### Integration Contract

- **Triggered from**: `crackerjack.services.logging.get_logger` (`crackerjack/crackerjack/services/logging.py:95-101`); `setup_structured_logging` (:75) via `configure_cli_logging`.
- **Returns to / updates**: the module's logger factory; no process logging state mutated by `get_logger`.
- **Demonstrable by**: `pytest tests/test_structured_logging.py::test_get_logger_does_not_configure_structlog -v` passes.
- **Rollback signal**: a `structlog.configure` call reachable from importing or calling `get_logger` (test failure).
- **Observability added**: none at runtime; the test pins it.
- **Fulfils**: REQ-LOGSTD-005.

### Task 6: Crackerjack — import-time logging guard test

**Phase 2. Fulfils REQ-LOGSTD-004.**

**Files:**

- Create: `crackerjack/tests/test_import_logging.py`

**What to write:** a fresh-subprocess test (`subprocess.run([sys.executable, "-c", ...])`) that imports `crackerjack` and prints `structlog.get_config()["wrapper_class"].__name__`, `logging.getLogger("oneiric").level`, `logging.getLogger("oneiric").propagate`, `len(logging.getLogger().handlers)`; assert the wrapper is structlog's default (not a filtering-at-warning class), the `oneiric` logger level is `NOTSET` (0), `propagate` is `True`, and the root logger has no handler added by the import. Add a second fresh-subprocess case that imports `crackerjack.services.logging` (not just `crackerjack`) and asserts the same: importing the module must not call `structlog.configure` (its module-level `get_logger` calls are configure-free after Task 5).

**Exit criteria:** the test passes on the Task 4 tree; it would fail against the old `crackerjack/__init__.py` import-time block.

#### Integration Contract

- **Triggered from**: `pytest tests/test_import_logging.py -v` in crackerjack's gate (`crackerjack run -v -f`).
- **Returns to / updates**: no runtime state; runs a fresh Python subprocess.
- **Demonstrable by**: `uv run pytest tests/test_import_logging.py -v` passes.
- **Rollback signal**: the test failing after an import-time logging change.
- **Observability added**: none at runtime; the test is the guard.
- **Fulfils**: REQ-LOGSTD-004.

### Task 7: Mahavishnu — cite the contract in bootstrap and pin import-time silence

**Phase 2. Fulfils REQ-LOGSTD-007.**

**Files:**

- Modify: `mahavishnu/mahavishnu/core/bootstrap.py` (:33-80 docstring only; behaviour at :94-97 and :104-120 unchanged)
- Test: `mahavishnu/tests/unit/test_logging_configuration.py`

**What to change:**

1. Update the `configure_logging` docstring (`mahavishnu/mahavishnu/core/bootstrap.py:33-80`) to cite the contract (`docs/decisions/2026-12-30-bodai-logging-contract.md`, written by Task 9) and the crackerjack import-time fix (Task 4). No behavioural change.
1. Add a fresh-subprocess test to `mahavishnu/tests/unit/test_logging_configuration.py`: `import mahavishnu.core.bootstrap` leaves the root handler list empty and `structlog.get_config()` at its default wrapper class.

**Exit criteria:** the new test and the four existing tests in `tests/unit/test_logging_configuration.py` pass.

#### Integration Contract

- **Triggered from**: `mahavishnu.core.bootstrap.configure_logging` called at `mahavishnu/core/app.py:317` and `mahavishnu/mcp/lifecycle.py:479`.
- **Returns to / updates**: documentation and a test; process logging behaviour unchanged.
- **Demonstrable by**: `uv run pytest tests/unit/test_logging_configuration.py -v` in mahavishnu passes.
- **Rollback signal**: a test failure in `test_logging_configuration.py`.
- **Observability added**: none at runtime; the test pins import-time silence.
- **Fulfils**: REQ-LOGSTD-007.

### Task 8: Akosha and Session-Buddy — align the structlog floor and collapse Akosha's duplicate configure call

**Phase 3. Fulfils REQ-LOGSTD-006.**

**Files:**

- Modify: `akosha/pyproject.toml:25` (`structlog>=24.0.0` -> `>=26.1.0`); lockfile in `akosha/` if it changes (`uv lock`)
- Modify: `session-buddy/pyproject.toml:51` (`structlog>=25.5.0` -> `>=26.1.0`); lockfile in `session-buddy/` if it changes (`uv lock`)
- Modify: `akosha/akosha/cli.py` (:298-306 and :388-396)

**What to change:**

1. Bump the two floors; run `uv lock --dry-run` then `uv lock` in each repo if the lock changes (both already resolve 26.1.0, so the lock may be a no-op). Confirm oneiric/mahavishnu/crackerjack stay at `>=26.1.0`.
1. In `akosha/akosha/cli.py`, keep `_configure_logging(verbose)` (:388-396) and call it from the admin-shell path (:298-306) instead of the second inline `configure_logging` call. One call site only.
1. session-buddy keeps `session_buddy/server_optimized.py:1517-1524` as its only configure call; no code change.

**Exit criteria:** `uv lock --check` clean in akosha and session-buddy; akosha's CLI tests pass; the two floors read `>=26.1.0`.

#### Integration Contract

- **Triggered from**: `akosha/akosha/cli.py:_configure_logging` (admin-shell path); `session-buddy/session_buddy/server_optimized.py:1517`.
- **Returns to / updates**: `akosha/pyproject.toml`, `session-buddy/pyproject.toml` and their lock files; `akosha/akosha/cli.py`.
- **Demonstrable by**: `uv lock --check` exits 0 in akosha and session-buddy, and `grep -n 'structlog' pyproject.toml` shows `>=26.1.0` in both.
- **Rollback signal**: a dependency resolution error in akosha or session-buddy after the bump; an akosha CLI test failing.
- **Observability added**: none (dependency floors and one call-site collapse).
- **Fulfils**: REQ-LOGSTD-006.

### Task 9: Record the contract (mahavishnu decision, oneiric AGENTS, mcp-common AGENTS)

**Phase 3. Fulfils REQ-LOGSTD-008 (and the documentation half of REQ-LOGSTD-006).**

**Files:**

- Create: `mahavishnu/docs/decisions/2026-12-30-bodai-logging-contract.md` (lite frontmatter: `status: active`, `role: canonical`, `date`/`last_reviewed` set to the day it is written, `topic: observability`)
- Modify: `mahavishnu/docs/decisions/README.md` (add a row for the decision)
- Modify: `oneiric/AGENTS.md` Structured Logging section (:481-486) to point at the contract
- Modify: `mcp-common/AGENTS.md` (one line: configures no logging, keeps stdlib loggers, no structlog dependency)

**What to write:**

1. The decision record states the contract, one rule per numbered item, copied from §7 of the plan: (1) call spelling is the module's existing API, never a repo-local wrapper; (2) one renderer, one shape (timestamp, level, logger, message/event, service metadata, trace_id/span_id, oneiric.\* tags; JSON when `emit_json=True`); (3) only an entry point configures logging - libraries, hooks, plugins and tests never call `configure_logging`, `basicConfig`, `dictConfig`, `structlog.configure`, never add a root handler, never change another package's logger level or `propagate`; hooks pin stderr; a host's root handlers are preserved (`configure_logging` replaces only what it installed, `replace_root_handlers=False` by default); (4) sink and level defaults (stderr by default; libraries never write to stdout; an entry point keeps the sink it already chose; level from operator config); (5) telemetry opt-in and span-first, no OTel log export; (6) Pax/Penny plugins configure no logging and log via stdlib `getLogger(__name__)` at DEBUG.
1. Add the README row in the same style as the existing rows in `mahavishnu/docs/decisions/README.md`.
1. `oneiric/AGENTS.md` § Structured Logging cites the contract.
1. `mcp-common/AGENTS.md`: configures no logging; keeps stdlib loggers; no structlog dependency.

**Exit criteria:** `uv run python scripts/audit_doc_frontmatter.py` reports OK including the new decision; the contract decision file is tracked by the repo.

#### Integration Contract

- **Triggered from**: `uv run python scripts/audit_doc_frontmatter.py` in mahavishnu (the audit reads `docs/decisions/`); humans read the record.
- **Returns to / updates**: `mahavishnu/docs/decisions/2026-12-30-bodai-logging-contract.md`, `mahavishnu/docs/decisions/README.md`, `oneiric/AGENTS.md`, `mcp-common/AGENTS.md`.
- **Demonstrable by**: `uv run python scripts/audit_doc_frontmatter.py` passes and the new decision path exists.
- **Rollback signal**: a frontmatter audit error naming the new decision; a README table that no longer matches the file list.
- **Observability added**: none (documentation).
- **Fulfils**: REQ-LOGSTD-008.

### Task 10: Pax / Penny — plugin logging rule and guard test, no upstream change

**Phase 4. Fulfils REQ-LOGSTD-009.**

**Files:**

- Modify: `.pax/home-assets/pax/README.md` (a "Logging in plugins" rule paragraph)
- Create: `mahavishnu/tests/unit/scripts_tests/test_pax_plugin_logging_guard.py`

**What to change:**

1. Write the rule into `.pax/home-assets/pax/README.md`: a plugin and the launcher configure no logging; stdlib `getLogger(__name__)` at DEBUG; no `basicConfig`/`dictConfig`/`structlog.configure`/`addHandler`/`setLevel`/`propagate = False`/`import structlog`; no bare `print`/`sys.stderr`; the operator-facing route is the Pax console/host surface.
1. Write the guard test: AST-parse every `.pax/home-assets/pax/plugins/*.py` and `.pax/home-assets/pax/penny-pax-launch.py`; fail when a `Call` resolves to `basicConfig`, `dictConfig`, `addHandler`, `setLevel`, `configure` (when the receiver is `structlog`), when an `Assign` sets `.propagate`, when `structlog` is imported, when a bare `print(...)` or `sys.stderr` is referenced in a plugin module. Follow `tests/unit/scripts_tests/test_pax_penny_pax_assets.py` for file discovery (`_PAX_DIR = Path(__file__).resolve().parents[3] / ".pax" / "home-assets" / "pax"`).
1. Include a `tmp_path`-written test case proving a forbidden call (e.g. `logging.basicConfig()`) is rejected, so the guard is shown to fail when it should (never edit a real plugin to prove it).
1. Add a positive assertion that each plugin module's logger is `logging.getLogger(__name__)` (the five files in §4.4) - or simply that the AST guard returns an empty violation list for the current tree.
1. Interactive stderr suppression: this guard test is that check for this repo. Pax's own suppression (`ui/telemetry_log.py:131-175, 311-325`; `app.py:246-256`) is upstream code with its own tests, and Pax is not installed in this repo's venv (tests stub it, as `tests/unit/scripts_tests/test_pax_run_summary_plugin.py` does), so a runtime test here would only exercise a stub. The guard prevents the one plugin-side way to defeat Pax's suppression (a configured stderr root handler).
1. No Pax package change; no upstream feature request (operator decision, 2027-01-01).

**Exit criteria:** the guard test passes on the current tree; the `tmp_path` case fails as designed; `tests/unit/scripts_tests/test_pax_plugin_logging_guard.py` passes under `crackerjack run -v -f`.

#### Integration Contract

- **Triggered from**: `pytest tests/unit/scripts_tests/test_pax_plugin_logging_guard.py` in mahavishnu's gate (`crackerjack run -v -f`).
- **Returns to / updates**: no runtime state; reads `.pax/home-assets/pax/plugins/` and `penny-pax-launch.py`.
- **Demonstrable by**: the guard test passing, and a `tmp_path` fixture showing a forbidden call is rejected.
- **Rollback signal**: the guard failing on an existing, unmodified plugin (over-broad rule) - narrow the rule, do not delete the test.
- **Observability added**: none at runtime; the guard is the signal.
- **Fulfils**: REQ-LOGSTD-009.

### Task 11: Oneiric — a sink without a level inherits `LoggingConfig.level`

**Phase 1 follow-up (added 2027-01-01 from the Task 4 finding). Fulfils REQ-LOGSTD-010. Run after Task 2.**

**Files:**

- Modify: `oneiric/oneiric/core/logging.py` (`LoggingSinkConfig.level` at :46; handler level in `_create_handler`)
- Test: `oneiric/tests/core/test_logging.py`

**What to change:**

1. `LoggingSinkConfig.level` currently defaults to `"INFO"`, so `LoggingConfig(level="DEBUG")` (and crackerjack's `setup_structured_logging(level="DEBUG")`) builds handlers at INFO and DEBUG records are dropped. Change the sink `level` default to `None` (optional) and make `_create_handler` use `sink.level or cfg.level`: an explicitly-levelled sink overrides, an unset sink follows the config level. Update the field description accordingly.
1. `LoggingConfig.level` keeps its `"INFO"` default, so a default config's sink remains INFO. Do not change the renderer bridge from Tasks 1-2 or the handler-identity replacement.
1. Adjust any existing test that asserts a sink's default level is `"INFO"`.

**Tests to add in `oneiric/tests/core/test_logging.py`:**

- `test_sink_without_level_inherits_config_level` — `LoggingConfig(level="DEBUG", emit_json=True)` with the default sink lets a DEBUG structlog event and a DEBUG stdlib record reach a captured stream/file; with `level="INFO"` a DEBUG record does not.
- `test_sink_explicit_level_overrides_config_level` — a sink at WARNING under config level DEBUG drops INFO.

**Exit criteria:** the new tests and the four logging test files pass; ruff and ty clean on the module; coverage on `core/logging.py` at or above 88%.

#### Integration Contract

- **Triggered from**: `oneiric.core.logging.configure_logging` (:250) and `LoggingConfig.sinks`; used by crackerjack's `setup_structured_logging(level=...)` and the oneiric CLI.
- **Returns to / updates**: handler levels built by `_create_handler`.
- **Demonstrable by**: `pytest tests/core/test_logging.py::test_sink_without_level_inherits_config_level -v` passes.
- **Rollback signal**: a default sink still filtering at INFO when config level is DEBUG (test failure).
- **Observability added**: `LoggingConfig(level="DEBUG")` now actually emits DEBUG.
- **Fulfils**: REQ-LOGSTD-010.

## 9. Required Code Changes

- [ ] `oneiric/oneiric/core/logging.py` — ProcessorFormatter bridge (chain split, handler formatter), handler-identity replacement instead of `basicConfig(force=True)`, opt-in replace
- [ ] `oneiric/config/lite.yaml`, `oneiric/config/standard.yaml` — `logging:` block to `emit_json`/`sinks` (or removed)
- [ ] `oneiric/oneiric/core/logging.py` — sink without a level inherits `LoggingConfig.level` (Task 11, REQ-LOGSTD-010)
- [ ] `oneiric/tests/core/test_logging.py` — six new tests (Phase 1 list) plus Task 11's two tests
- [ ] `crackerjack/crackerjack/__init__.py` — remove import-time logging block
- [ ] `crackerjack/crackerjack/__main__.py` — quieting moves to the entry point
- [ ] `crackerjack/crackerjack/services/logging.py` — remove dead `_configured`/`_processors`/`_logger_cache` and the unused `json_output` param; `get_logger` configure-free
- [ ] `crackerjack/tests/test_import_logging.py` — new import-time guard
- [ ] `crackerjack/tests/test_structured_logging.py` — `test_get_logger_does_not_configure_structlog`
- [ ] `mahavishnu/mahavishnu/core/bootstrap.py` — docstring cites the contract; behaviour unchanged
- [ ] `mahavishnu/tests/unit/test_logging_configuration.py` — import-time-subprocess test
- [ ] `akosha/pyproject.toml`, `session-buddy/pyproject.toml` — structlog floor `>=26.1.0` (+ lock)
- [ ] `akosha/akosha/cli.py` — one `configure_logging` call site
- [ ] `mcp-common/AGENTS.md` — configures-nothing rule
- [ ] `mahavishnu/docs/decisions/2026-12-30-bodai-logging-contract.md` + `docs/decisions/README.md` row
- [ ] `oneiric/AGENTS.md` — Structured Logging section points at the contract
- [ ] `mahavishnu/.pax/home-assets/pax/README.md` — plugin logging rule
- [ ] `mahavishnu/tests/unit/scripts_tests/test_pax_plugin_logging_guard.py` — new AST guard

## 10. Validation Matrix

| Check | Where | Expected |
|---|---|---|
| `uv run pytest tests/core/test_logging.py tests/core/test_logging_comprehensive.py tests/core/test_logging_extended.py tests/core/test_logging_branches.py -v` | oneiric | pass; new tests included |
| `uv run ruff check oneiric` / `uv run ty check oneiric` | oneiric | clean (ty diagnostic budget unchanged) |
| `uv run pytest tests/test_import_logging.py tests/test_structured_logging.py tests/services/test_logging.py -v` | crackerjack | pass |
| `uv run pytest tests/unit/test_logging_configuration.py -v` | mahavishnu | pass, including the new subprocess test |
| `uv run pytest tests/unit/scripts_tests/test_pax_plugin_logging_guard.py -v` | mahavishnu | pass; a `tmp_path` forbidden-call case fails as designed |
| `uv run python scripts/audit_doc_frontmatter.py` | mahavishnu | new decision accepted |
| `uv run python scripts/regenerate_plan_index.py --check` and `scripts/regenerate_execution_index.py --check` | mahavishnu | current after the index regeneration |
| `crackerjack run -v -f` (never `-p`) in oneiric, mahavishnu, akosha, session-buddy, crackerjack, mcp-common | each repo | green, coverage >= 88% (`--cov-fail-under=88`) |
| `git diff --check` on each touched repo | each repo | no trailing whitespace / missing final newline |

No GitHub Actions are added or relied on; every gate is local.

Invariant coverage:

- **Config invariants** — `oneiric/tests/core/test_logging.py`: `test_configure_logging_preserves_a_foreign_root_handler`, `test_configure_logging_replaces_its_own_handlers`, `test_replace_root_handlers_replaces_everything`, `test_shipped_config_yaml_logging_blocks_validate`, `test_stdlib_record_and_structlog_event_carry_the_same_fields_json`, `test_console_mode_keeps_level_and_logger_name_for_stdlib_records` (Phase 1).
- **Import-time behaviour** — `crackerjack/tests/test_import_logging.py` (fresh subprocess) and the new fresh-subprocess test in `mahavishnu/tests/unit/test_logging_configuration.py` (Phase 2); `crackerjack/tests/test_structured_logging.py::test_get_logger_does_not_configure_structlog`.
- **Interactive stderr suppression** — `mahavishnu/tests/unit/scripts_tests/test_pax_plugin_logging_guard.py` (Phase 4; the AST guard over Penny plugins and the launcher, the only plugin-side way to defeat Pax's `runtime_log`).

## 11. Rollback and per-repo landmarks

Per-repo landmarks (each is independently revertible, in this order):

1. **oneiric** — `core/logging.py` renderer + handler replacement; `config/{lite,standard}.yaml` logging blocks. Revert by restoring `basicConfig(force=True)` and `Formatter("%(message)s")`; nothing depends on the new keyword except the new tests.
1. **crackerjack** — `__init__.py` block removed; quieting in `__main__.py`; shim fix. If the CLI's quieting regresses, restore the level settings inside `_configure_logging`, never in `__init__.py`.
1. **mahavishnu** — docstring only; workaround unchanged.
1. **akosha, session-buddy** — floors; akosha's duplicate call removal.
1. **mcp-common, decisions, oneiric/AGENTS.md** — docs.
1. **Pax/Penny** — README paragraph + guard test.

Rollback signal for the whole: any repo whose `crackerjack run -v -f` fails on a log-related test after its landmark; or an INFO line lost from a long-running MCP server's log; or (Pax) any plugin-produced WARNING+ line appearing on the terminal instead of `pax.log`.

Rollback action: revert the last landmark by `git revert`/restore of the named files; if a decision record has already been added, mark it `superseded_by` the revert rather than deleting it.

## 12. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| `ProcessorFormatter` re-renders structlog events twice or drops kwargs | medium | Follow structlog's documented stdlib bridge: chain ends with `ProcessorFormatter.wrap_for_formatter`, renderer only on the handler; test the JSON file-sink output for both APIs before touching anything else (Phase 1 test 1) |
| A caller relied on `configure_logging`'s `force=True` to clear a previous handler | low | The module keeps an installed-handler set and replaces those; the opt-in keyword restores full replace; grep found no external reliance (§4.3 item 6) |
| Removing crackerjack's import-time silencing makes oneiric config-load events appear in crackerjack's output | medium | The quieting moves to `__main__.py:_configure_logging` before the first command runs; the CLI test asserts clean default output |
| Akosha/session-buddy lockfile changes pull a different structlog | low | They already resolve 26.1.0; `uv lock` and `crackerjack run -v -f` verify |
| Pax plugin guard flags a legitimate current pattern | low | Tested against the current tree first; `console.print` is allowed, bare `print` is not; narrow the rule rather than delete the test |
| Overlap with pax-log-viewer work landing `log_viewer.py` | low | The guard reads the folder at test time, so a new plugin is checked automatically; the plan allows only file rendering there |
| Scope creep into mass call-site migration | medium | Non-goals §3; the contract explicitly keeps both call APIs legal |

## 13. Decision Rule

Done enough when: the three oneiric edits (renderer, handler replacement, config keys) and the crackerjack import-time removal are merged, each with its named guard test; the structlog floors are aligned; the decision record exists; the Pax/Penny guard test passes; and every touched repo's `crackerjack run -v -f` is green. If scope pressure forces a cut, keep Phase 1 tasks 1 and 2 and the crackerjack import-time removal (the three actual hazards), and defer Phase 3's documentation and Phase 4's guard to a follow-up plan or decision rather than weaken them.

## 14. Open Questions for the operator

**Resolved by the operator, 2027-01-01 (all four):**

1. **Decision record location — yes.** The contract decision record goes in `mahavishnu/docs/decisions/2026-12-30-bodai-logging-contract.md` (as the plan assumes; precedent `2026-11-14-hooks-log-to-stderr.md`). No separate record in oneiric.
1. **`emit_json` default — keep `True`.** `LoggingConfig.emit_json` stays `True` (`oneiric/core/logging.py:67-70`); akosha and session-buddy keep passing `emit_json=False` at their entry points. No default flip.
1. **Keyword — `replace_root_handlers: bool = False`.** Option A: the Keyword names what it changes; default `False` preserves a host's root handlers; calling `configure_logging` twice still replaces oneiric's own handlers by identity. No `force` spelling.
1. **Pax-side check — Option A: no Pax change.** Pax stays untouched; a Penny guard test in `mahavishnu/tests/unit/scripts_tests/test_pax_plugin_logging_guard.py` enforces that plugins and the launcher configure no logging. Revisit an upstream Pax feature request only if a real breach happens.
1. **Log collection beyond local files — deferred to a separate plan.** This plan adds no OTel log export; fleet-wide log collection, if wanted, is its own plan and needs scrubbing decisions first.
