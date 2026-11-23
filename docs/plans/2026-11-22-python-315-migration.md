---
status: draft
role: implementation
kind: plan
date: 2026-11-22
last_reviewed: 2026-11-22
superseded_by:
blocks_on: []
topic: dependency-management
related_plans:
  - docs/adr/016-phase-4-streaming-tar-evolution.md
requirements:
  - id: REQ-PY315-001
    title: "Every core repo declares requires-python >=3.15 and pins .python-version 3.15"
  - id: REQ-PY315-002
    title: "Every core repo's tool-config targets Python 3.15"
  - id: REQ-PY315-003
    title: "The streaming tar.zst path runs under 3.15 with a recorded zstandard build strategy"
  - id: REQ-PY315-004
    title: "Each repo's suite is green on 3.15 before the next repo starts"
title: "Python 3.15 migration — six repos, one sequence, one open dependency"
---

# Python 3.15 migration

## 1. Outcome

The six core Bodai repos run on Python 3.15: `requires-python` and
`.python-version` say so, the tool-config pins say so, the suites are green
on 3.15, and the streaming `tar.zst` path — the one thing in the fleet that
depends on a C extension without a 3.15 wheel — has a recorded, working
build strategy.

## 2. Goals

1. Move the fleet from 3.14 to 3.15 in the dependency-aware order ADR 016
   specifies, with each repo green before the next one starts.
2. Settle the one dependency that has no 3.15 wheel, before the repo that
   needs it starts.
3. Sweep the tool-config pins atomically with the runtime bump, as ADR 016
   requires.

## 3. Non-Goals

- The **secondary track** of ADR 016 — the six streaming-tar evolution
  candidates. All six are gated on Phase 3 monitoring telemetry, and
  ADR 016 keeps them as proposed extensions.
- **Free-threaded (no-GIL) builds.** ADR 016 defers these to a Phase 5 ADR.
- **PEP 750 (t-strings) adoption.** Deferred by ADR 016.
- **Python 3.16.** 3.16.0a2 is in alpha; this plan does not chase it.

## 4. Current Findings

### 4.1 The trigger is half-fired, and the half that fired is measured

ADR 016's trigger reads: *"When 3.15.0 final releases AND all tracked deps
have 3.15 wheels."* Measured on 2026-11-22:

| Trigger half | State | Evidence |
|---|---|---|
| 3.15.0 final releases | **fired** | 3.15.2 installed at `/usr/local/bin/python3.15`; 3.16.0a2 in alpha |
| all tracked deps have 3.15 wheels | **partly fired** | 5 of 6 tracked deps resolve cp315 wheels; `zstandard` does not |

The wheel test is `uv pip install --dry-run --python-version 3.15
--only-binary :all:` — `--only-binary` is what makes it discriminating.
Without it, uv happily falls back to an sdist and the check passes whether
or not a wheel exists.

| Dependency | cp315 wheel | Repos that depend on it |
|---|---|---|
| `llama-index-core` | yes | mahavishnu |
| `pydantic-ai-slim` | yes | mahavishnu (optional `ai` group) |
| `selectolax` | yes | mahavishnu (optional `content-ingest` group) |
| `pydantic-core` | yes | fleet-wide |
| `httpx` | yes | fleet-wide |
| **`zstandard` 0.25.0** | **no** — cp39–cp314 only | **mahavishnu, oneiric** |

### 4.2 `zstandard` is a wheel gap, not a compatibility gap

`zstandard` 0.25.0 publishes wheels for cp39 through cp314 and no cp315
wheel. Its **sdist resolves and builds on cp315** — the same
`uv pip install --python-version 3.15` that fails under `--only-binary
:all:` succeeds without it.

So the migration is not blocked by an incompatibility. It is blocked by a
packaging choice: either the upstream wheel arrives, or the fleet builds
one C extension from source.

`zstandard` is the compression library under the Phase 3 streaming
`tar.zst` pipeline (52 files in mahavishnu reference the streaming stack;
3 in oneiric). It is the only C extension in the fleet without a 3.15
wheel, so it is the only one that forces the decision.

### 4.3 Four repos are unaffected by the wheel question

`mcp-common`, `session-buddy`, `akosha` and `crackerjack` do not depend on
`zstandard` at all (0 references in each `pyproject.toml` and 0 files
matching the streaming stack). Only `oneiric` and `mahavishnu` carry the
question — and `oneiric` comes second in the sequence, `mahavishnu` last.

**Four of the six repos can move on 3.15 today.**

### 4.4 The ADR's sequence is off by one

ADR 016 lists **seven** PRs, with a separate step for "oneiric (curator
substrate)". There is no curator repo — the curator substrate was folded
into `oneiric`. `BODAI_UPGRADE_WATCH.md` lists six. The six-repo sequence
in §5 is the correct one.

### 4.5 The tool-config pins have moved since ADR 016 was written

ADR 016's sweep list names four pins. Measured across the six core repos
on 2026-11-22:

| Pin | mahavishnu | oneiric | session-buddy | akosha | crackerjack | mcp-common |
|---|---|---|---|---|---|---|
| Ruff `target-version` | `py314` | `py314` | `py314` | `py314` | `py314` | `py314` |
| Pyright `pythonVersion` | `3.14` | — | `3.14` | `3.14` | `3.14` | `3.14` |
| Refurb `python_version` | — | — | `3.14` | `3.14` | `3.14` | `3.14` |
| `Programming Language :: Python` classifier | **absent** | **absent** | `3.14` | **absent** | `3.14` | `3.14` |

Three things follow, and each one is a place where following ADR 016
literally would fail:

- **There is no `mypy` pin.** None of the six repos has a `[tool.mypy]`
  block; all six type-check with `ty` (`[tool.ty]`), which reads the
  target version from the interpreter it runs under. ADR 016's "mypy
  `python_version = 3.15`" line names a key that does not exist.
- **Oneiric has no `[tool.pyright]` block** — only Ruff's `target-version`.
- **Three repos have no `Programming Language :: Python` classifier at
  all.** The classifier has to be *added* there, not bumped.

`ty` is the reason the mypy line went away: it does not need a pin, which
means the 3.15 sweep for the type checker is "run it on 3.15" rather than
"change a key".

## 4.6 Requirements

- **REQ-PY315-001** — Every core repo declares `requires-python =
  ">=3.15"` and pins `.python-version` to `3.15`.
- **REQ-PY315-002** — Every core repo's tool-config targets Python 3.15.
- **REQ-PY315-003** — The streaming `tar.zst` path runs under 3.15 with a
  recorded `zstandard` build strategy.
- **REQ-PY315-004** — Each repo's suite is green on 3.15 before the next
  repo starts.

## 5. Implementation Phases

### Phase 0: Settle the `zstandard` question

**Goal:** the one open technical decision is made before the repo that
needs it starts.

**Tasks:**

1. Decide, in writing, between the two options:
   - **Wait for the wheel.** `zstandard` ships cp315 wheels when upstream
     publishes them. The migration waits at the oneiric PR. Cost: an
     unbounded wait on a date nobody controls.
   - **Build from sdist.** The fleet's CI installs a C toolchain for this
     one package. Cost: a compiler in the image, and a build step that
     only this package needs.
   - **A third option worth measuring:** keep the *streaming tar* path on
     3.14 while the rest of the repo moves to 3.15. `zstandard` is used
     in 52 files in mahavishnu, so this is not cheap — measure the real
     surface before dismissing it.
2. Record the decision in this plan and in ADR 016's Open Questions.
3. Stamp `REQ-PY315-003` on the decision, not on the code — the
   requirement is that the strategy is *recorded and workable*.

**Exit criteria:** the decision is written down, with the evidence that
made it (the wheel inventory in §4.1, the sdist build result in §4.2).

#### Integration Contract — the `zstandard` build strategy

- **Triggered from**: the CI image build for whichever repo installs
  `zstandard` under 3.15 — currently `oneiric/pyproject.toml:555` and
  `mahavishnu/pyproject.toml:317`.
- **Returns to / updates**: the dependency install for that repo, and
  `BODAI_UPGRADE_WATCH.md`'s weekly checklist, which records the outcome
  so the next reader does not re-measure it.
- **Demonstrable by**: `uv pip install --dry-run --python-version 3.15
  --only-binary :all: zstandard` fails **and** `uv pip install
  --dry-run --python-version 3.15 zstandard` succeeds — the two together
  are the discriminating pair that proves the build path works.
- **Rollback signal**: the `zstandard` install step fails in CI on a
  runner that has the toolchain — visible as a non-zero exit in that
  step's log, naming the build failure.
- **Observability added**: the resolved `zstandard` version and whether it
  came from a wheel or an sdist build, in the CI install log line.

### Phase 1: `mcp-common` — the leaf

**Goal:** the leaf dependency moves to 3.15 with nothing downstream
waiting on it.

**Tasks:**

1. `requires-python = ">=3.15"`; `.python-version` → `3.15`.
2. Ruff `target-version = "py315"`; Pyright `pythonVersion = "3.15"`;
   classifier `Programming Language :: Python :: 3.15`.
3. Run the suite on 3.15 (`uv sync --python 3.15` then the repo's test
   command). Green required.
4. Stamp `REQ-PY315-001` and `REQ-PY315-002`.

**Exit criteria:** mcp-common's suite is green on 3.15; its
`requires-python`, `.python-version`, Ruff pin, Pyright pin and classifier
all name 3.15.

#### Integration Contract — `mcp-common` on 3.15

- **Triggered from**: `uv sync` in `mcp-common`, which resolves the
  interpreter from the repo's `.python-version`.
- **Returns to / updates**: the repo's own `pyproject.toml` metadata, the
  `.python-version` file, and the installed venv.
- **Demonstrable by**: `mcp-common`'s own test suite passes on
  `python3.15`; and `uv run python -c "import sys; print(sys.version_info[:2])"`
  prints `(3, 15)`.
- **Rollback signal**: the venv's interpreter version is not 3.15 after
  `uv sync` — visible in that same one-liner's output.
- **Observability added**: none new. The interpreter version is
  self-evident.

### Phase 2: `oneiric` — where the wheel question lands

**Goal:** oneiric moves to 3.15 with the `zstandard` strategy from Phase 0
in force.

**Tasks:**

1. `requires-python`, `.python-version`, Ruff pin, classifier (oneiric has
   no `[tool.pyright]` block — do not add one; that is a separate decision).
2. Apply the Phase 0 decision to oneiric's `zstandard>=0.23.0`.
3. Smoke test `StreamingCompressionAction` under 3.15 — compress and
   decompress a real bundle, and assert the round trip.
4. Run oneiric's suite on 3.15. Green required.
5. Stamp `REQ-PY315-001`, `REQ-PY315-002`, and `REQ-PY315-003` (the
   round-trip assertion is the evidence for 003).

**Exit criteria:** oneiric's suite is green on 3.15; a `tar.zst` bundle
round-trips under 3.15.

#### Integration Contract — oneiric's streaming compression on 3.15

- **Triggered from**: oneiric's `StreamingCompressionAction`, reached from
  the storage adapter's `save_stream` path.
- **Returns to / updates**: the compressed bundle written to the storage
  backend, and the decompressed staging directory on the way back.
- **Demonstrable by**: oneiric's streaming-compression test passes on
  3.15, asserting a byte-identical round trip; and `pytest -k
  streaming -q` in oneiric is green.
- **Rollback signal**: the round-trip test fails with a byte-count or
  checksum mismatch — visible as the assertion's diff, naming the
  expected and actual size.
- **Observability added**: none new. The Phase 3 OTel counters
  (`streaming_op_total`, `bundle_integrity_failure_total`) already carry
  the signal, and `bundle_integrity_failure_total` climbing above zero is
  the rollback signal to watch fleet-wide.

### Phase 3: `session-buddy`

**Goal:** the builder moves to 3.15.

**Tasks:** the standard sweep — `requires-python`, `.python-version`, Ruff
`py315`, Pyright `3.15`, Refurb `python_version = "3.15"`, classifier
`3.15` — then the suite on 3.15.

**Exit criteria:** the suite is green on 3.15.

#### Integration Contract — `session-buddy` on 3.15

- **Triggered from**: `uv sync` in `session-buddy`; the repo's own test
  entry point.
- **Returns to / updates**: the repo's `pyproject.toml`, `.python-version`,
  and venv.
- **Demonstrable by**: session-buddy's suite passes on `python3.15`.
- **Rollback signal**: the suite fails on 3.15 while green on 3.14 — the
  failing test names the incompatibility.
- **Observability added**: none new.

### Phase 4: `akosha`

**Goal:** the seer moves to 3.15.

**Tasks:** the standard sweep, then the suite on 3.15.

**Exit criteria:** the suite is green on 3.15.

#### Integration Contract — `akosha` on 3.15

- **Triggered from**: `uv sync` in `akosha`; the repo's own test entry
  point.
- **Returns to / updates**: the repo's `pyproject.toml`, `.python-version`,
  and venv.
- **Demonstrable by**: akosha's suite passes on `python3.15`.
- **Rollback signal**: the suite fails on 3.15 while green on 3.14.
- **Observability added**: none new.

### Phase 5: `crackerjack`

**Goal:** the inspector moves to 3.15 — and it runs the fleet's own quality
gate, so it is the repo most likely to surface a tool-config problem.

**Tasks:** the standard sweep, then `crackerjack run` on 3.15. Crackerjack
uses itself for its quality gates, so its own suite must pass before its
gate can be trusted.

**Exit criteria:** `crackerjack run` passes on 3.15.

#### Integration Contract — `crackerjack` on 3.15

- **Triggered from**: `crackerjack run` under the 3.15 venv.
- **Returns to / updates**: the repo's `pyproject.toml`, `.python-version`,
  venv, and the quality gate's own report.
- **Demonstrable by**: `crackerjack run` exits zero on 3.15.
- **Rollback signal**: `crackerjack run` exits non-zero on 3.15 while
  green on 3.14 — the failing stage names itself in the report.
- **Observability added**: none new. Crackerjack's own report is the
  signal.

### Phase 6: `mahavishnu`

**Goal:** the orchestrator moves to 3.15, last, with the fleet's
streaming-tar integration path exercised end to end.

**Tasks:**

1. The standard sweep — including the **classifier, which mahavishnu
   does not currently carry at all** (§4.5).
2. Integration smoke test of the Phase 3 streaming `tar.zst` path under
   3.15: serialize a worktree, upload through the storage adapter, and
   restore it.
3. Mahavishnu's own suite on 3.15, plus its `crackerjack run`.
4. The ADR 016 monitoring contract: **7-day monitoring window** after the
   merge before Phase 4 is declared complete.
5. Stamp all four `REQ-PY315-*` requirements.

**Exit criteria:** mahavishnu's suite and `crackerjack run` are green on
3.15; the streaming tar round trip works end to end; the 7-day monitoring
window is clean.

#### Integration Contract — mahavishnu's streaming tar on 3.15

- **Triggered from**: `serialize_worktree_tar` /
  `deserialize_worktree_tar`, reached from the worktree storage path in
  the MCP server.
- **Returns to / updates**: the stored bundle in the storage backend, and
  the restored worktree directory on the way back.
- **Demonstrable by**: mahavishnu's streaming-tar integration test passes
  on 3.15; and `crackerjack run` is green.
- **Rollback signal**: `bundle_integrity_failure_total` climbs above zero
  on 3.15 while it is zero on 3.14 — visible in the OTel counter and in
  the health surface's feed state.
- **Observability added**: none new. The Phase 3 OTel surface
  (`streaming_op_total{op,backend,success}`,
  `streaming_op_duration_seconds{op,backend}`, `bundle_bytes`,
  `bundle_integrity_failure_total`) already carries it, and the ADR 016
  monitoring contract already names the rollback thresholds.

## 6. Required Code Changes

- [ ] `mcp-common/pyproject.toml`, `.python-version`
- [ ] `oneiric/pyproject.toml`, `.python-version`
- [ ] `session-buddy/pyproject.toml`, `.python-version`
- [ ] `akosha/pyproject.toml`, `.python-version`
- [ ] `crackerjack/pyproject.toml`, `.python-version`
- [ ] `mahavishnu/pyproject.toml`, `.python-version`
- [ ] the CI image, if Phase 0 lands on "build from sdist"
- [ ] `BODAI_UPGRADE_WATCH.md` — the outcome of each step

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `uv pip install --dry-run --python-version 3.15 --only-binary :all: <dep>` | resolves, or names the dep with no cp315 wheel | stdout |
| `uv pip install --dry-run --python-version 3.15 <dep>` | resolves even for the sdist-only case | stdout |
| `uv run python -c "import sys; print(sys.version_info[:2])"` | `(3, 15)` | stdout |
| each repo's own test suite, on 3.15 | pass | pytest output |
| `crackerjack run` in crackerjack and mahavishnu, on 3.15 | exit 0 | crackerjack report |
| `pytest -k streaming -q` in oneiric and mahavishnu, on 3.15 | pass | pytest output |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| A dependency beyond `zstandard` lacks a cp315 wheel at the time its repo starts | medium | The Phase 0 wheel check is re-run per repo, not once. The check is one command; the trigger is "all tracked deps", and the list grows as repos are added |
| The 2-week soak serializes six repos into a ~3-month window | certain | This is ADR 016's stated design, not an accident. The plan is written to allow a repo to be paused without blocking the ones that do not depend on it |
| A 3.15 incompatibility surfaces mid-rollout with no rollback path | medium | ADR 016 records the mitigation: per pre-1.0 policy any repo can be reverted on `main`, and Phase 4 pauses between repos |
| Building `zstandard` from sdist adds a compiler to the CI image | medium | Phase 0's decision; the alternative is waiting on an upstream wheel. Decide before oneiric starts, not during |
| The `ty` type checker behaves differently on 3.15 | low | `ty` reads the target version from the interpreter, so the sweep needs no key change — but its *output* can change on a new Python. Run the suite on 3.15 per repo, which Phase 1–6 all require |
| A repo's suite is red on 3.15 for an unrelated reason (network, service) | medium | Phase 1–6 require a *green* suite, and the green-baseline work in `docs/plans/2026-11-22-fleet-green-baseline-repair.md` establishes the pre-migration baseline. A failure that reproduces on 3.14 is not a migration failure |

## 9. Decision Rule

**Phase 0 first and alone.** It is a decision, it blocks only one repo, and
it can be made without touching any code.

**Phases 1–6 are one sequence and must not be reordered.** mcp-common is
the leaf; every other repo depends on it transitively. Crackerjack and
mahavishnu come last because they consume the whole fleet.

**Phase 1 can start immediately.** mcp-common does not depend on
`zstandard`, so the four unaffected repos are not waiting on the wheel
question. Phase 0 and Phase 1 can proceed in parallel.

**REQ-PY315-004 is the gate between repos.** A repo's suite is green on
3.15 before the next repo starts. This is ADR 016's soak contract, and it
is the only thing preventing six simultaneous migrations from producing
six simultaneous, indistinguishable failures.

**If a phase is cut, cut from the end.** Phase 6 last, then 5, then 4. The
first three repos are the ones everything else depends on.

## References

- `docs/adr/016-phase-4-streaming-tar-evolution.md` — the decision this
  plan executes
- `BODAI_UPGRADE_WATCH.md` — the readiness tracker
- `docs/plans/2026-11-22-fleet-green-baseline-repair.md` — the
  pre-migration green baseline
- `docs/runbooks/STREAMING_TAR_ROLLOUT.md` — the Phase 3 operator runbook
