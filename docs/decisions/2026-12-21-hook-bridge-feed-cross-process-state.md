---
status: active
role: canonical
kind: decision
date: 2026-12-21
last_reviewed: 2026-12-21
topic: hook-bridge-feed
title: "Hook-bridge feed totals persist cross-process with delta writes"
related:
  - docs/plans/2026-11-19-fleet-standardisation.md
  - docs/decisions/mcp-backend-wiring-discipline.md
---

# Hook-bridge feed totals persist cross-process with delta writes

## Context

The hook bridge's `/health` feed (`checks.hook_bridge`) lives in
`mahavishnu/mcp/hook_bridge_feed.py` with a module-level
`HookBridgeFeedState` singleton installed by the MCP lifespan. Hook
commands run in short-lived subprocesses that call
`bodai_hook_bridge.handle()` and `_publish()`, never the server lifespan.
Their cycles and publish failures were recorded in a module-local state
the server process never sees, and before a singleton existed the
recording path was a no-op. The fleet plan recorded this as a known
limitation with "cross-process persistence is a follow-up design
decision".

## Decision

The feed state persists cumulative totals to a JSON state file and every
record atomically adds a delta to it:

- **Path.** The file is `hook_bridge_feed.json` under the app state
  directory, using the same directory layout as
  `mahavishnu/core/paths.py` `STATE_DIR`
  (`PlatformDirs(appname="mahavishnu", version="0.3.0").user_state_dir`,
  with `XDG_STATE_HOME` honoured first). The path is computed with
  stdlib only so hook processes stay import-light; importing
  `platformdirs` or `core.paths` would pull that dependency into every
  hook start-up. `MAHAVISHNU_HOOK_BRIDGE_FEED_STATE_PATH` overrides the
  file path for tests.
- **Delta writes, not snapshots.** Each `record_cycle` /
  `record_publish_failure` writes only the increment it represents. The
  write is a read-merge-write under a thread lock and an advisory
  `fcntl.flock` lock on a sibling `hook_bridge_feed.json.lock` file, then
  an atomic `os.replace` of a same-directory temp file. A snapshot write
  from two processes would lose one of the increments; a delta add
  preserves both. The re-entrant thread lock is held across the local
  increment and the flush/clear, so concurrent calls on one shared
  instance cannot interleave their snapshots or lose increments.
- **No double counting.** In-memory counters are a process-local view,
  never added to file totals. `as_dict()` reads the shared file totals
  and adds only deltas this instance has not yet successfully written
  (unsynced deltas from a failed write). The same thread lock guards
  that file read and unsynced snapshot, so a record in flight cannot be
  seen in both places. A fresh instance therefore reads totals
  persisted by other processes, and a server increment is counted once
  whether it is observed in memory or in the file.
- **Short-lived hook processes.** When no singleton is installed,
  `record_hook_bridge_feed_cycle` / `record_hook_bridge_feed_publish_failure`
  apply the delta directly to the state file, so subprocess activity
  reaches the server's `/health` without initialising a server feed.
- **Silent degradation.** Every persistence operation catches `OSError`
  and parse failures. An unwritable or corrupt path degrades to
  in-memory behaviour and never raises into the hook hot path. A corrupt
  file is ignored on read and replaced on the next write.
- **Contract unchanged.** `is_ok()` is always `True` (telemetry, not a
  gate), `warm` stays `False` until a successful cycle (a persisted
  failure does not warm the feed), and the public API of
  `hook_bridge_feed` is preserved with additive helpers.

## Consequences

- The server's `/health` shows subprocess publish cycles and failures,
  including those from before the server started, because normalised
  totals are read from disk at `as_dict()` time.
- The state file is shared by all processes on the machine; counters are
  cumulative, not per-server-lifetime. `generation` remains per-process
  and is not persisted. An operator clears the cumulative counters by
  deleting `hook_bridge_feed.json`; the next record recreates it.
- The advisory lock uses a persistent sibling file,
  `hook_bridge_feed.json.lock`, created next to the state file on a write
  attempt once the directory is writable. It is not removed on unlock
  (removing a lock file another process holds open would break mutual
  exclusion) and is harmless to leave in place.
- A file lock is POSIX-only (`fcntl`); on platforms without it the
  in-process lock still serialises threads and cross-process races
  degrade to best effort.
- Tests must isolate the path via the override env var; direct
  `HookBridgeFeedState()` construction stays purely in-memory. Both the
  main `tests/` tree and the legacy `mahavishnu/tests/` tree (via its
  `conftest.py`) redirect the path so no test writes the real state file.
