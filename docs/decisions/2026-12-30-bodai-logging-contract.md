---
status: active
role: canonical
kind: decision
date: 2026-12-30
last_reviewed: 2027-01-01
superseded_by:
topic: observability
---

# Bodai logging contract

**Date:** 2026-12-30 (operator decisions recorded 2027-01-01)

## Context

The fleet had two logging APIs per repository and no rule for who may
configure logging. Three process-global hazards made that expensive:

- `logging.basicConfig(force=True)` wiped a host's root handlers.
  `oneiric.core.logging.configure_logging` called it, so any handler a
  host had installed first -- a file handler, Pax's `pax.log` handler,
  a test's capture handler -- was removed. That is fixed: it replaces
  only the handlers it installed (Task 2 of
  `docs/plans/2026-12-30-bodai-logging-standardization.md`).
- A library mutated logging at import time. `crackerjack/__init__.py`
  called `structlog.configure(...)` with a WARNING floor when `--debug`
  was absent, so every INFO/DEBUG line in a consumer that merely
  imported it was dropped for the life of the process. That block is
  gone (Tasks 4 and 5 of
  `docs/plans/2026-12-30-bodai-logging-standardization.md`).
- structlog's default sink is stdout. `oneiric.core.logging.get_logger`
  configures nothing, so a library or a hook that logs before any
  `configure_logging` call writes to stdout -- and for a hook stdout is
  a protocol channel
  (`docs/decisions/2026-11-14-hooks-log-to-stderr.md`). An entry point
  that has already chosen a sink keeps it (rule 4); the hazard was the
  *default*, not the choice.

Oneiric owns the implementation (`oneiric.core.logging`); this record
owns the contract the whole fleet follows.

## Decision rule

1. **Call spelling is the module's existing API.**
   `logging.getLogger(__name__)` or
   `oneiric.core.logging.get_logger(__name__)`; never a second logger in
   one file; never a repo-local wrapper or re-export of either.

1. **One renderer, one shape.** After
   `oneiric.core.logging.configure_logging`, both APIs traverse one
   processor chain and produce: timestamp (ISO-8601), level, logger
   name, message/event, service metadata (`service.name`, optional
   `deployment.environment`, `service.version`), `trace_id`/`span_id`
   when a span is valid, and the `oneiric.*` tags. JSON when
   `emit_json=True`; console otherwise.

1. **Only an entry point configures logging.** Libraries, hooks, plugins
   and tests never call `configure_logging`, `logging.basicConfig`,
   `logging.config.dictConfig`, `structlog.configure`, never add a root
   handler, and never change another package's logger level or
   `propagate`. A test may call the entry point it exercises or simulate
   a third-party import (restoring the prior state, or in a subprocess),
   but not from a library module at import time. A hook whose stdout is a
   protocol channel pins its sink to stderr before anything logs
   (`docs/decisions/2026-11-14-hooks-log-to-stderr.md`). A host that
   already owns root handlers keeps them: `configure_logging` replaces
   only the handlers it installed, and `replace_root_handlers=False` is
   the default. A handler a host keeps, or adds after
   `configure_logging`, is not rendered by oneiric's formatter, so
   structlog events reach it as the event dict unless the host uses the
   same `ProcessorFormatter`.

1. **Sink and level.** Default sink stderr; a library, hook or plugin
   never writes logs to stdout; an entry point keeps the
   operator-visible sink it already chose (mahavishnu's MCP server
   keeps its stdout sink, which its launcher captures to the operator
   log); file sinks rotate under the state/log directory; level comes
   from operator config (`log_level` / `ONEIRIC_LOG_LEVEL`), default
   INFO.

1. **Telemetry is opt-in and span-first.** Logs stay local unless an
   operator configures an exporter; a library never configures one; OTel
   trace/span ids are correlated into the record; no OTel log export in
   this pass.

1. **Pax/Penny.** A plugin or launcher configures no logging, imports no
   structlog, writes no bare `print`/`sys.stderr`, and logs via stdlib
   `getLogger(__name__)` at DEBUG; Pax's `runtime_log` routes it to
   `pax.log`.

## Operator decisions (2027-01-01)

- The contract record lives here, in mahavishnu. Oneiric's and
  mcp-common's `AGENTS.md` point at this file.
- `LoggingConfig.emit_json` keeps its `True` default. Akosha and
  Session-Buddy pass `emit_json=False` at their entry points.
- `configure_logging(..., replace_root_handlers: bool = False)` is the
  opt-in to replace a host's root handlers. The default is `False`: only
  the handlers `configure_logging` installed are replaced.
- Pax is unchanged. Task 10 of
  `docs/plans/2026-12-30-bodai-logging-standardization.md` adds a Penny
  guard test that will enforce the plugin rule in rule 6.
- OTel log export is deferred to a separate plan.

## Consequences

- `oneiric.core.logging.configure_logging` is the single implementation
  of the contract. A repository that needs a different shape extends
  Oneiric rather than wrapping it.
- A library import can no longer silence a consumer's logs, and a
  `configure_logging` call can no longer remove a host's root handlers.
- `mahavishnu/core/bootstrap.py` keeps its defensive level re-assert for
  the next third-party import that does the same thing.
- `mahavishnu/core/bootstrap.py` is the known entry-point exception to
  rule 4's stdout prohibition: it is the helper the entry-point paths
  call (`mahavishnu/core/app.py` and `mahavishnu/mcp/lifecycle.py`) and
  keeps its stdout sink for structlog lines only, which the launcher
  captures to the operator log.
  `docs/decisions/2026-11-14-hooks-log-to-stderr.md` records the same
  carve-out for the server.
- `configure_logging` still sets the root level to `cfg.level`: a host
  keeps its handlers, not its root level.

### Release notes

- `LoggingSinkConfig.level` is now `str | None` (default `None`,
  inherited from `LoggingConfig.level`).
- The HTTP sink posts `message=<rendered line>` only.
- `configure_logging` no longer closes foreign root handlers by default;
  `replace_root_handlers=True` opts in.
- Non-formatter host handlers receive structlog events as the event dict.
- Akosha and Session-Buddy stdlib lines now carry timestamp, level,
  logger and `service.name`.
- Crackerjack's CLI logs move from stdout to stderr, and a non-debug run
  configures at WARNING.

## Related

- `docs/decisions/2026-11-14-hooks-log-to-stderr.md` -- a hook pins its
  sink to stderr before anything logs.
- `docs/adr/001-use-oneiric.md` -- Oneiric is the fleet's configuration
  and logging substrate.
- `docs/plans/2026-12-30-bodai-logging-standardization.md` -- the plan
  this record implements; its section 7 states the six rules.
