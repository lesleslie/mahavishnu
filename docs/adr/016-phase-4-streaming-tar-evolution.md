---
status: active
role: canonical
kind: decision
date: 2026-08-23
last_reviewed: 2026-11-22
topic: streaming-tar-evolution
supersedes: []
blocks_on:
  - "docs/adr/015-worktree-and-cache-storage-v4.md"
related:
  - "015-worktree-and-cache-storage-v4"
  - "015-multi-agent-review"
---

# ADR 016: Phase 4 — Python 3.15 ecosystem migration + streaming tar evolution

## Status

**Accepted** (2026-11-22). Filed 2026-08-23 alongside the Phase 3 rollout
closure; accepted on re-assessment, 91 days later.

The `blocks_on` blocker is satisfied: ADR 015 is `status: complete`
(`last_reviewed: 2026-10-13`). This ADR no longer waits on Phase 3.

**The Phase 4 trigger is half-fired, and the half that fired is measured:**

| Trigger half | State | Evidence (2026-11-22) |
|---|---|---|
| "3.15.0 final releases" | **fired** | Python 3.15.2 installed at `/usr/local/bin/python3.15`; 3.16.0a2 in alpha |
| "all tracked deps have 3.15 wheels" | **partly fired** | `llama-index-core`, `pydantic-ai-slim`, `selectolax`, `pydantic-core`, `httpx` all resolve `--only-binary :all:` on cp315. **`zstandard` 0.25.0 ships cp39–cp314 only** |

The one gap is `zstandard` — the compression library the Phase 3 streaming
`tar.zst` pipeline is built on, and a hard dependency of both
`mahavishnu/pyproject.toml:317` (`zstandard>=0.25.0`) and
`oneiric/pyproject.toml:555` (`zstandard>=0.23.0`).

**This is a wheel-availability gap, not a compatibility gap.** `zstandard`
0.25.0 resolves and builds on cp315 from its sdist. The migration needs a
compiler in CI for that one package, or it waits for an upstream wheel.

The Phase 4 execution plan is
`docs/plans/2026-11-28-fleet-python-3.15-rollout.md`.

Phase 4 has two parallel tracks:

- **Primary track: Python 3.15 ecosystem migration.** Tracked via `BODAI_UPGRADE_WATCH.md`. Triggers when 3.15.0 final releases AND all critical Bodai dependencies have published 3.15 wheels. Sequence: mcp-common → oneiric (adapter framework) → oneiric (curator substrate) → session-buddy → akosha → crackerjack → mahavishnu. 2-week soak between each merge; total window ~3 months from 3.15.0 GA to mahavishnu on 3.15.

- **Secondary track: streaming tar evolution.** The Phase 3 placeholder captured six plausible follow-on work items (chunk-size auto-tuning, bundle dedup, cross-region re-streaming, codec portability, tail validation, multipart-abort observability). All six are **gated on Phase 3 monitoring telemetry** and not in the initial Phase 4 scope.

This ADR accepts the primary track. The secondary track items remain "proposed extensions" pending telemetry.

## Context

### What Phase 3 delivered

Phase 3 (ADR 015 v4) shipped the streaming `tar.zst` pipeline end-to-end across oneiric + mahavishnu:

- `serialize_worktree_tar` is a `@contextmanager` yielding `(temp_path, byte_count, sha256)` so the storage adapter can atomic-promote after a successful multipart upload.
- `deserialize_worktree_tar` consumes a `chunk_reader` and atomic-renames a staging directory onto the target.
- Remote + Local providers route through a bounded `queue.Queue(maxsize=4)` producer/consumer handoff.
- `LocalStorageAdapter` / `S3StorageAdapter` / `GCSStorageAdapter` / `AzureBlobStorageAdapter` all expose `save_stream` / `load_stream`.
- OTel surface: `streaming_op_total{op,backend,success}`, `streaming_op_duration_seconds{op,backend}`, `bundle_bytes`, `bundle_integrity_failure_total`, `s3_multipart_abort_total{backend,principal_short}`.
- MHV error codes 209–223 give operators precise per-failure-mode routing.
- 22 sibling repos + mahavishnu all pin `requires-python = ">=3.14"`.

### What 3.14 didn't fix (deferred Phase 4 candidates)

- **Fastblocks `snob-lib` maturin Rust build fails under 3.14** — upstream pyo3 / maturin / snob-lib update still pending. Blocks fastblocks from running on 3.14 even with network access. Will re-block Phase 4 unless upstream ships a 3.15-ready release in parallel.
  > **Resolved 2026-11-07.** Fastblocks dropped `pytest-snob` and `snob-lib` from its lock in `bd82e6b` (2026-09-28) and now declares `requires-python = ">=3.14"` — it adopted 3.14 without the dependency that could not be built. The upstream pyo3 / maturin question never had to be answered. Crackerjack has since replaced its own `pytest-snob` integration with `pytest-testmon`.
- **Tool-config pins still 3.13 in 21 of 22 sibling repos** — Ruff `target-version = "py313"`, Pyright `pythonVersion = "3.13"`, mypy `python_version = "3.13"`, Refurb `python_version = "3.13"`. Phase 3 bumped `requires-python` but did not propagate to tool-config (only mahavishnu addressed these in commit `c1f3c18`). Phase 4 must update all tool-config pins atomically with the runtime bump.
  > **Resolved 2026-11-22 — this paragraph was stale.** The 2026-08-24
  > status entry below records the tool-config pin sweep landing across 26
  > sibling repos; measured today, all six core repos sit at Ruff `py314`
  > and Pyright `3.14`. Phase 3's hygiene gap is closed. Phase 4's sweep is
  > a `py314` → `py315` bump, not a repair.
  >
  > Two details changed underneath the sweep, and Phase 4's sweep list must
  > follow the tree rather than this paragraph:
  >
  > - **There is no `mypy` config left.** None of the six core repos has a
  >   `[tool.mypy]` block; all six use `ty` (`[tool.ty]`). "mypy
  >   `python_version = 3.15`" is not a line any of them can change.
  > - **The `Programming Language :: Python :: 3.x` classifier is missing
  >   entirely from three repos.** `session-buddy`, `crackerjack` and
  >   `mcp-common` carry `3.14`; `mahavishnu`, `oneiric` and `akosha` carry
  >   **no** `Programming Language :: Python` classifier at all. Phase 4 adds
  >   the classifier to those three and bumps it in the other three.
  > - **`mahavishnu`'s `[tool.refurb]` has no `python_version` key** — it
  >   carries only `ignore`. The other three repos that have Refurb do
  >   carry `python_version = "3.14"`.

### What 3.15 is expected to bring

Per CPython 3.15 release notes (pre-release, monitoring required):

- **PEP 709 (inlined comprehensions)** — material perf wins; risk to introspection-heavy code.
- **PEP 750 (t-strings)** — new string-prefix family. Likely affects template engines (fastblocks, jinja2-async-environment).
- **Removal of deprecated stdlib members** — `imp`, `binhex`, `macpath`, `formatter`, etc. Mostly already removed by Bodai deps; sweep during Phase 4 for direct callers.
- **Free-threaded (no-GIL) builds becoming default** — affects adapter code that holds C extensions. Not yet adopted by Bodai; tracked but out of scope for Phase 4.
- **Improved error messages** — minor; no action required.

### Streaming tar evolution candidates (secondary track, gated)

From the Phase 3 placeholder, six follow-on items. None accepted into initial Phase 4 — all require Phase 3 telemetry to make data-driven decisions:

1. **Streaming chunk-size auto-tuning** — today chunk size is constant. Adaptive policy requires `streaming_op_duration_seconds{op="compress"}` data per bundle size.
2. **Bundle deduplication** — content-addressed layer. Gates on measured duplicate rate across the cache.
3. **Cross-region re-streaming** — passthrough op kind. Gates on observed multi-region peer-fetch volume.
4. **Compression-codec portability** — `lz4` alternative to `zstandard`. Gates on operational demand; not a 3.15 driver.
5. **Streaming-tail validation** — emit `MHV-208` mid-stream. Gates on S3 multipart abort rate in Phase 3 monitoring.
6. **Multipart abort observability** — wire `streaming_multipart_abort_total{backend,reason}` counter. Implementation effort low; can land in Phase 4 cleanup wave if telemetry confirms.

## Decision

### Primary track (accepted)

**Bodai ecosystem migrates from Python 3.14 to Python 3.15 in the same dependency-aware 7-PR sequence as Phase 3.** Specifically:

1. **mcp-common** (leaf; no Bodai deps) — bump `requires-python = ">=3.15"`, propagate tool-config pins (Ruff `py315`, Pyright `3.15`, mypy `3.15`, Refurb `3.15`), run `crackerjack run` to surface dependency incompatibilities. No streaming-tar coupling. 2-week soak.

2. **oneiric** (adapter framework) — depends on mcp-common. Bump `requires-python` + tool-config + `StreamingCompressionAction` smoke test under 3.15.

   > **Amended 2026-11-22.** The original text read "(zstandard 0.25+ already
   > 3.15-ready)". That was **false**: `zstandard` 0.25.0 publishes wheels for
   > cp39–cp314 only, with no cp315 wheel. The smoke test is still required —
   > it is now required *because* the wheel is missing, and the PR must
   > either wait for an upstream cp315 wheel or build `zstandard` from its
   > sdist (which resolves and builds on 3.15) with a compiler in CI. The
   > Phase 4 plan records which.

3. **oneiric** (curator) — depends on mcp-common. Bump + smoke test. 2-week soak.

4. **session-buddy** (builder) — depends on mcp-common, oneiric. Bump + smoke test. 2-week soak.

5. **akosha** (seer) — depends on mcp-common, oneiric. Bump + smoke test. 2-week soak.

6. **crackerjack** (inspector) — depends on all of the above. Bump + smoke test (crackerjack uses itself for quality gates). 2-week soak.

7. **mahavishnu** (orchestrator; last; consumes everything) — bump + tool-config + integration smoke test of the Phase 3 streaming tar path under 3.15. **2-week soak + 7-day monitoring window** before declaring Phase 4 complete (mirrors Phase 3's monitoring contract).

**Tool-config pin sweep.** Every PR must atomically update:

- Ruff `target-version = "py315"`
- Pyright `pythonVersion = "3.15"`
- `Programming Language :: Python :: 3.15` classifier
- Refurb `python_version = "3.15"` — **only in the repos that carry one.**
  `mahavishnu`'s `[tool.refurb]` has no `python_version` key.
- ~~mypy `python_version = "3.15"`~~ — **removed 2026-11-22.** No core repo
  has a `[tool.mypy]` block; all six type-check with `ty` (`[tool.ty]`),
  which reads the target version from the interpreter it runs under rather
  than from a pinned key.

Tool-config drift between repos was the single largest Phase 3 hygiene issue (only mahavishnu addressed it in commit `c1f3c18`; the other 21 repos have stale `py313` pins). Phase 4 sweep is non-negotiable; tracked as an ADR-level invariant.

**Per-Bodai-pre-1.0 merge policy:** direct to `main`, no PRs. Branch + squash/ff-merge into main is the expected flow. Cross-repo consistency via this ADR, not via gatekeeping.

### Secondary track (deferred)

All six streaming-tar evolution candidates remain **proposed extensions**, not accepted scope. Each one requires Phase 3 monitoring telemetry (bundle size distribution, abort rate, dedup rate) to make a defensible decision. The BODAI_UPGRADE_WATCH weekly checklist does NOT track these — they are tracked via a separate telemetry dashboard (TBD: see Open Question 4).

If Phase 3 7-day monitoring surfaces any of:

- `streaming_op_duration_seconds` P99 > 5s for bundles under the 256 MiB stopgap → consider chunk-size auto-tuning.
- `s3_multipart_abort_total` > 0.1% of fetches → consider streaming-tail validation.
- Storage tier showing > 30% identical-content rate → consider content-addressed dedup.

…then a Phase 4.x sub-ADR opens for that specific item.

### Out of scope (deferred to Phase 5 or later)

- Free-threaded (no-GIL) build adoption — separate ADR needed; risks are too high for Phase 4.
- PEP 750 (t-strings) adoption — depends on jinja2/fastblocks readiness, not on Phase 4 driver.
- Phase 2 streaming-tar → Phase 4 streaming-tar evolution items above — gated on telemetry.

## Consequences

### Positive

- **Single coordinated migration** (not 22 ad-hoc bumps). Phase 3's serialized 7-PR sequence with 2-week soaks produced no cascading failures; reusing it for Phase 4 minimizes risk.
- **Tool-config pin sweep** closes the Phase 3 hygiene gap (only 1 of 22 repos updated tool-config in Phase 3).
- **Two-track separation** (primary 3.15 + secondary streaming-tar evolution) prevents scope creep and makes the Phase 4 deliverables tractable.
- **Telemetry-gated secondary** items ensure the Phase 4 streaming-tar decisions are data-driven, not speculative.

### Negative / risks

- **Fastblocks `snob-lib` 3.14 blocker already pending.** If upstream snob-lib / maturin / pyo3 hasn't shipped a 3.15-compatible release by Phase 4 start, fastblocks will block Phase 4 just as it blocks Phase 3.15. Mitigation: open an upstream issue + ask user to investigate before Phase 4 PR #6.
  > **Resolved 2026-11-07.** The risk did not materialise: fastblocks removed the dependency entirely (`bd82e6b`, 2026-09-28) rather than waiting for an upstream wheel, and now declares `requires-python = ">=3.14"`. No upstream issue was filed, and Phase 4 PR #6 is not blocked by this.
- **Tool-config pin sweep touches every repo's pyproject.toml.** Risk of formatter drift across 22 repos. Mitigation: scripted edit + crackerjack dry-run per repo before commit.
- **Streaming-tar evolution items may never trigger.** If Phase 3 monitoring shows the current fixed-config performs well, all six deferred items may stay deferred indefinitely. That's a feature, not a bug — the ADR explicitly gates them on telemetry.
- **Phase 4 has its own 7-day monitoring window per Phase 3's contract.** Total elapsed: 3.15.0 GA + 7-PR × 2 weeks soak + 7-day monitoring = ~3.5 months from GA to Phase 4 verified.
- **No automatic rollback path** if 3.15 surfaces a critical incompatibility mid-rollout. Mitigation: per Bodai pre-1.0 policy, any repo can be reverted on main; Phase 4 can pause + reassess between PRs.

## Open Questions

1. **When is 3.15.0 GA expected?** Drives the Phase 4 start date. CPython release schedule (typically October) suggests 2027-Q4, but 3.15's release manager may shift. Track via BODAI_UPGRADE_WATCH weekly.
   > **Answered 2026-11-22: the GA estimate was a year late.** 3.15.0
   > final released on schedule in **October 2026**; the current patch is
   > **3.15.2**, installed locally at `/usr/local/bin/python3.15`. 3.16.0a2
   > is already in alpha. The trigger's first half has fired.
2. **Will upstream snob-lib / maturin / pyo3 ship 3.15-compatible wheels in time?** If not, fastblocks PR #6 in Phase 4 will block. Owner action: file upstream issue + follow up monthly.
   > **Answered 2026-11-07: moot.** The question was whether upstream would ship wheels fast enough. Fastblocks removed `pytest-snob` and `snob-lib` instead (`bd82e6b`, 2026-09-28) and adopted `requires-python = ">=3.14"`, so there is no wheel to ship. Crackerjack, the last `pytest-snob` consumer in the fleet, replaced it with `pytest-testmon` on 2026-11-07. No upstream issue was needed.
3. **Will `zstandard` publish a cp315 wheel?** This is now the binding question for the primary track, replacing snob-lib. Measured 2026-11-22: `zstandard` 0.25.0 publishes cp39–cp314 wheels and no cp315 wheel; its sdist does resolve and build on cp315. Owner action: track upstream releases; decide between "wait for the wheel" and "build from sdist in CI" in the Phase 4 plan.
4. **Is the streaming-tail-validation MHV-208 actually worth shipping?** Gated on Phase 3 abort-rate telemetry. Need a decision criterion (e.g. "abort rate > 0.1% of fetches → ship").
5. **Where does the streaming-tar telemetry dashboard live?** Currently metrics are emitted to OTel but not visualized. Need a Grafana dashboard spec (or skip — the OTel exporter in the durable KV store already collects them).
6. **PEP 750 (t-strings) readiness in fastblocks + jinja2?** Out of scope for the 3.15 bump itself, but if 3.15 GA lands before jinja2 ships t-string support, our template engine migration is delayed.
7. **Free-threaded (no-GIL) build?** CPython 3.15 may make this default. Currently out of scope, but a Phase 5 ADR should track the readiness of `zstandard`, `pydantic-core`, and `httpx` for free-threaded builds.

## Status (update weekly)

- **2026-08-23**: Phase 3 streaming tar.zst merged. 3.14 is baseline. 3.15 still beta. Phase 4 ADR proposed.
- **2026-08-24** (this session): Tool-config pin sweep closed the Phase 3 hygiene gap
  across 26 sibling repos (Ruff target-version, Pyright pythonVersion, mypy
  python_version, Programming Language :: Python classifier). Akosha and
  peanutbutterpub already had 3.14 pins and were skipped. Phase 4 trigger
  unchanged: see BODAI_UPGRADE_WATCH.md.
- **2026-11-22** (re-assessment, 91 days stale): ADR 016 accepted. The
  `blocks_on` blocker (ADR 015) is `complete`. The trigger's first half
  fired — 3.15.0 GA'd October 2026 and 3.15.2 is installed locally. The
  second half is *partly* fired: every tracked dependency resolves a cp315
  wheel except **`zstandard`**, which publishes cp39–cp314 only (its sdist
  does build on cp315). Four claims in this ADR were corrected on the way:
  the "zstandard 0.25+ already 3.15-ready" premise (§ Decision), the
  "3.15 GA suggests 2027-Q4" estimate (§ Open Questions), the "21 of 22
  repos still on py313" hygiene gap (§ Context — closed by the 2026-08-24
  sweep), and the `mypy` line in the tool-config sweep list (no core repo
  has a `[tool.mypy]` block any more). Phase 4 plan:
  `docs/plans/2026-11-28-fleet-python-3.15-rollout.md`.
- Phase 4 trigger: see BODAI_UPGRADE_WATCH.md.

## References

- `BODAI_UPGRADE_WATCH.md` (this repo, root) — 3.15 readiness tracker
- `docs/runbooks/STREAMING_TAR_ROLLOUT.md` — Phase 3 operator runbook (template for Phase 4)
- `docs/runbooks/COORDINATOR_ERROR_SEVERITY.md` — MHV-200..223 severity table
- `docs/adr/015-worktree-and-cache-storage-v4.md` — Phase 3 design
- the Phase 3 plan — archived and untracked, at
  `docs/plans/.archive/2026-08-23-phase3-streaming-tar-plan.md` and indexed by
  `docs/archive-index.md` — the template for the Phase 4 plan when 3.15.0 GA
  approaches
