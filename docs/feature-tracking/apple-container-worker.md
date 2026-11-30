---
name: apple-container-worker
status: wired
date: 2026-07-26
last_reviewed: 2026-11-29
owner: mahavishnu
role: historical
superseded_by: docs/decisions/2026-09-24-legacy-worker-deprecation.md
scope: "Historical record of the retired apple-container isolated-worker backend. The module was deleted 2026-09-25 per Plan v3 Phase 4.5b; shepherd_backend is the only live isolated-worker backend. The status records the state the backend reached before it was retired: built and wired (it was the fallback tier in WorkerManager._create_isolated_worker from 2026-07-27), never adopted."
---

# Apple Container Worker (microVM per task) — **RETIRED 2026-09-25**

> **This worker has been removed from the codebase.** `mahavishnu/workers/apple_container.py`
> was deleted 2026-09-25 per Plan v3 Phase 4.5b — see
> `docs/decisions/2026-09-24-legacy-worker-deprecation.md` for the rationale
> (legacy isolated-worker surface, no backwards-compat support). The only
> remaining isolated-worker backend is `mahavishnu/workers/shepherd_backend.py`
> (OS-level syscall-jail, fail-closed).
>
> The history below is preserved as an audit trail. All `built` / `wired`
> status rows describe the pre-Phase-4.5b state of the repo.

## State

| State | Status | Date | Notes |
|-------|--------|------|-------|
| built | ✅ | 2026-07-26 | Authored on Intel hardware; mock-only tests pass (25 tests) |
| wired | ✅ | 2026-07-27 | Tier fallback live: `WorkerManager._create_isolated_worker` routes CONTAINER category → Apple tier → E2B tier; Docker/OrbStack `ContainerWorker` removed |
| adopted | ❌ | — | Blocked on Apple silicon hardware for verification |
| **retired** | ✅ | **2026-09-25** | **File deleted per Plan v3 Phase 4.5b. Replaced by `shepherd_backend` (only live isolated-worker backend).** |

## Built (yes/no)

**yes** — merged 2026-07-26; mock-only tests passed (25 tests). The
module was deleted on 2026-09-25 per Plan v3 Phase 4.5b, so the
symbol no longer exists; this file is its historical record.

## Wired (yes/no)

**yes, then retired** — it was the fallback tier in
`WorkerManager._create_isolated_worker` (CONTAINER category → Apple
tier → E2B tier) from 2026-07-27. It was never adopted: verification
on Apple silicon hardware never happened. `shepherd_backend` is the
only live isolated-worker backend.

## Blocker

Not applicable — the backend was retired, not blocked. The rationale
is in `docs/decisions/2026-09-24-legacy-worker-deprecation.md`.

## Next action

None. The record is closed.

## What it is

`mahavishnu/workers/apple_container.py` — `AppleContainerWorker`, a
`BaseWorker` that executes tasks in per-task microVMs via Apple's
open-source `container` CLI (Apple silicon + macOS 26 only). Replaces the
Docker/OrbStack shared-kernel path as the local isolation tier.

Supporting pieces:

- `mahavishnu/workers/_exec_guard.py` — command allowlist/deny-pattern
  validation shared by isolation runtimes (extracted from `ContainerWorker`
  so adapters need not import the Docker-era worker).
- `AppleContainerUnsupported` in `mahavishnu/core/errors.py` — typed
  "wrong hardware" signal. **Semantics: skip to the next isolation tier**
  (cloud sandbox pool), unlike `ContainerDaemonUnavailable` which means
  "right hardware, runtime broken — fail loud."
- Registry: `RuntimeKind.APPLE_CONTAINER` + `"apple-container"` worker
  config; manager creates `AppleContainerWorker` for that worker type.

## Integration Contract

- **Triggered from:** `WorkerManager._create_worker(worker_type="apple-container")`.
- **Returns to / updates:** `WorkerResult` to callers; results stored in
  Session-Buddy via `store_memory` when a client is configured.
- **Demonstrable by:** `pytest tests/unit/workers/test_apple_container.py`
  (mock-only); on Apple silicon: spawn `apple-container` worker and run
  `{"command": "echo hello"}`.
- **Rollback signal:** `AppleContainerUnsupported` on unsupported hosts →
  caller routes to next tier; construction failure leaves no state behind.
- **Observability added:** structured log lines on start/stop/exec failure
  (`apple-container` runtime tag in `WorkerResult.metadata`).

## Open wiring work

1. ~~Tier-fallback consumption~~ ✅ 2026-07-27: `_create_isolated_worker`
   in `workers/manager.py` catches `AppleContainerUnsupported` and falls
   through to `E2BSandboxWorker` (see
   `docs/feature-tracking/e2b-sandbox-worker.md`).
2. **Hardware verification** (authored on Intel; cannot run here) — verify
   on an Apple silicon Mac with macOS 26+ and `container` 1.0+:
   - [ ] `container system status` is the right liveness probe (and its
     exit code semantics); adjust `_probe_runtime` if the subcommand
     differs. May need `container system start` first.
   - [ ] `container run --detach --rm [--cpus N] [--memory X] IMAGE sleep infinity` — flag spellings and that stdout is the container ID.
   - [ ] `container exec ID sh -c ...` works against a `--detach` VM and
     the image auto-pulls on first `run`.
   - [ ] `container inspect ID` JSON schema — `_inspect_reports_running`
     tolerates list/object forms and `status`/`state` keys; pin the real
     schema once observed and tighten the parser.
   - [ ] `container stop` on a `--rm` container fully removes the VM.
3. **Docker-path deprecation**: once verified, decide the removal schedule
   for `ContainerWorker` (Docker/Podman/OrbStack) per the
   containers-to-microVMs plan discussion (2026-07-26 session).

## References

- Apple container: <https://github.com/apple/container> (1.0.0, 2026-06-09)
- Research session: microVM isolation tiers (Apple container local /
  E2B cloud sandbox / Cloud Run services), 2026-07-26.
