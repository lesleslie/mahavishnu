# Bodai Python Upgrade Watch

Tracks Python 3.15 readiness across the Bodai ecosystem. Filed 2026-08-23
during Phase 3 rollout (3.14 migration).

## Weekly checklist

- [x] 3.15 beta releases (cpython devguide.python.org) — **superseded: 3.15.0
      final released October 2026; 3.15.2 is the current patch and is
      installed locally. 3.16.0a2 is in alpha.**
- [x] llama-index-core 3.15 wheel status — **cp315 wheel resolves**
      (`uv pip install --only-binary :all: --python-version 3.15`)
- [x] pydantic-ai-slim 3.15 wheel status — **cp315 wheel resolves**
- [x] selectolax 3.15 wheel status — **cp315 wheel resolves**
- [x] Other deps with no 3.15 wheel yet — **`zstandard` 0.25.0: cp39–cp314
      only, no cp315 wheel.** Its sdist *does* resolve and build on cp315.
      `pydantic-core` and `httpx` resolve cp315 wheels.
- [x] Bodai CI matrix (each repo) currently on 3.14, ready to bump to 3.15 —
      **all six core repos still pin `.python-version = 3.14`**

## Phase 4 trigger

When 3.15.0 final releases AND all tracked deps have 3.15 wheels:

- Open Phase 4 ADR update (move from Proposed to Accepted) — **DONE
  2026-11-22**; see `docs/adr/016-phase-4-streaming-tar-evolution.md`
- Begin the 6-PR sequence: mcp-common → oneiric → session-buddy → akosha →
  crackerjack → mahavishnu
- 2-week soak between each merge
- Total window: ~3 months from 3.15.0 GA to mahavishnu on 3.15

> **Trigger state, measured 2026-11-22: half-fired.** The GA half fired
> (3.15.0 shipped October 2026). The wheels half fired for every tracked
> dependency **except `zstandard`**, which has no cp315 wheel. Phase 4 can
> start at `mcp-common` — the leaf, which does not depend on `zstandard` —
> while the `zstandard` question is settled for the oneiric PR.
> Execution plan: `docs/plans/2026-11-22-python-315-migration.md`.
>
> The sequence is **6 PRs, not 7**. ADR 016 lists a separate "oneiric
> (curator substrate)" step; there is no curator repo — the curator
> substrate was folded into `oneiric`. The ADR's list needs that step
> removed.

## Rollout order (dependency-aware)

Same as Phase 0 (3.14 migration):

1. **mcp-common** — leaf dependency
2. **oneiric** — adapter framework
3. **session-buddy** — builder
4. **akosha** — seer
5. **crackerjack** — inspector
6. **mahavishnu** — orchestrator (last; consumes all of the above)

Per Bodai pre-1.0 policy: merge directly to `main`, no PRs. Branch + squash/ff-merge into main is the expected flow.

## Rollback signals (per Phase E contract)

- integrity failure rate > 0.01% sustained
- stopgap path OOM (MAX_BUNDLE_BYTES_STOPGAP exceeded in prod)
- migration sweep finds > 100 legacy `.tar.gz` keys still in storage after 7 days

## Status (update weekly)

- **2026-08-23**: Phase 3 merged. 3.14 is baseline. 3.15 still beta.
  - Phase A (oneiric streaming tar core): DONE
  - Phase B (GCS/Azure streaming): DONE
  - Phase C (mahavishnu integration): DONE
  - Phase D (runbook + docs): DONE
  - Phase E (monitoring + Phase 4 ADR): IN PROGRESS
  - Fastblocks `snob-lib` maturin Rust build fails under 3.14 — real blocker for that repo's 3.14 adoption; needs upstream snob-lib or maturin/pyo3 update.
    > **Resolved 2026-11-07.** Fastblocks dropped `pytest-snob` and `snob-lib` from its lock in `bd82e6b` (2026-09-28) and now declares `requires-python = ">=3.14"`. The blocker no longer exists: the dependency that could not be built is gone, and fastblocks adopted 3.14 without it. Crackerjack has since replaced its own `pytest-snob` integration with `pytest-testmon` (2026-11-07).
  - 22 sibling repos have `.python-version = 3.14` on disk; user must run `uv sync` from network-enabled shell to populate venvs (sandbox DNS unreachable).
- **2026-08-24** (this session): Tool-config pin sweep across 26 sibling repos
  (Ruff target-version py313→py314, Pyright pythonVersion 3.13→3.14, mypy
  python_version 3.13→3.14, Programming Language :: Python classifier
  3.13→3.14). Each repo got a single `chore(<repo>): bump tool-config pins from 3.13 to 3.14` commit on main. Closes the largest Phase 3
  hygiene gap (only mahavishnu had updated these in commit c1f3c18).
  - Akosha and peanutbutterpub already had 3.14 pins; no commit needed.
  - Sibling repo venvs still empty under 3.14 — user must run `uv sync`
    from network-enabled shell. Same operational prerequisite as 2026-08-23.
- **2026-11-22**: Trigger re-assessment. 3.15.0 GA'd October 2026 (3.15.2
  installed locally at `/usr/local/bin/python3.15`; 3.16.0a2 in alpha).
  Wheel check on cp315 via `uv pip install --only-binary :all:
  --python-version 3.15`: `llama-index-core`, `pydantic-ai-slim`,
  `selectolax`, `pydantic-core`, `httpx` all resolve; **`zstandard` 0.25.0
  does not** (cp39–cp314 wheels only), though its sdist builds on cp315.
  ADR 016 accepted; its `blocks_on` blocker (ADR 015) is `complete`.
  All six core repos still pin `.python-version = 3.14` and
  `requires-python = ">=3.14"`. Phase 4 plan filed:
  `docs/plans/2026-11-22-python-315-migration.md`.
