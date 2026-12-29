---
status: active
role: implementation
kind: plan
date: 2026-11-29
last_reviewed: 2026-11-29
superseded_by:
blocks_on: []
authorization: authorized
topic: dependency-management
title: "Fleet-wide Python 3.15 rollout -- 37 repos, the six-core dependency-aware sequence, venv rebuilds, dependency sweep"
related_plans:
  - docs/adr/016-phase-4-streaming-tar-evolution.md
  - docs/plans/2026-11-22-fleet-green-baseline-repair.md
requirements:
  - id: REQ-FLEETPY315-001
    title: "Every fleet repo declares requires-python >= 3.15 and pins .python-version 3.15"
    implementation_repo: oneiric, akosha, crackerjack, mcp-common, mahavishnu, session-buddy
  - id: REQ-FLEETPY315-002
    title: "Every fleet repo's tool-config targets Python 3.15"
    implementation_repo: oneiric, akosha, crackerjack, mcp-common, mahavishnu, session-buddy
  - id: REQ-FLEETPY315-003
    title: "Every fleet repo's venv is rebuilt on CPython 3.15 and reports 3.15"
    implementation_repo: oneiric, akosha, crackerjack, mcp-common, mahavishnu, session-buddy
  - id: REQ-FLEETPY315-004
    title: "Every fleet dependency resolves a CPython 3.15 distribution"
    implementation_repo: oneiric, akosha, crackerjack, mcp-common, mahavishnu, session-buddy
  - id: REQ-FLEETPY315-005
    title: "Every fleet repo's suite is green on 3.15"
    implementation_repo: oneiric, akosha, crackerjack, mcp-common, mahavishnu, session-buddy
  - id: REQ-FLEETPY315-006
    title: "Every launchd-managed MCP server runs on the rebuilt 3.15 venv and reports healthy"
    implementation_repo: mahavishnu
---

# Fleet-wide Python 3.15 rollout

## 1. Outcome

Every Python repo the Bodai fleet maintains runs on CPython 3.15: the
packaging metadata says so, the tool-config pins say so, every `.venv` is
rebuilt on a 3.15 interpreter, every dependency resolves a 3.15
distribution, every suite is green, and the 22 launchd-managed MCP servers
have been restarted onto their rebuilt venvs and report healthy.

**Success is measured**, not asserted: 37 of 37 repos report
`sys.version_info[:2] == (3, 15)` from their own venv, `uv lock --check`
passes in every repo, and `mcp-ctl health` is green for every server.

> **Operator decision 2026-12-24.** Authorization granted
> (`authorization: authorized`). The `zstandard`/`nanoarrow` strategy is
> **build from sdist** on 3.15 — record the strategy under Phase 3, after
> compile-verifying `llama-cpp-python` on 3.15. Start now with the four
> unaffected repos (`mcp-common` first, sequence per §4.13); the two
> holdouts proceed on the recorded source-build strategy.

## 2. Goals

1. Move all 37 fleet repos from 3.14 to 3.15, including the 31 outside the
   six core repos the existing core-repo plan covers.
2. Rebuild every `.venv` on the 3.15 interpreter — an interpreter bump that
   leaves stale 3.14 wheels in place is not a migration.
3. Move every dependency that has no 3.15 distribution onto a release that
   does, so the fleet does not depend on a local C toolchain for routine
   installs.
4. Restart the launchd-managed MCP servers onto their rebuilt venvs and
   verify health, so the fleet is not left running a 3.14 interpreter behind
   a 3.15 path.
5. Record per-repo outcomes in the upgrade watch, so the next reader does
   not re-measure what this plan already measured.

## 3. Non-Goals

- **Implementing any of this yet.** This plan is the record; the phases run
  in a later session.
- **Free-threaded (no-GIL) builds.** ADR 016 defers these to a Phase 5 ADR.
  Homebrew's `python@3.15` here has `Py_GIL_DISABLED=0`; do not let a
  python.org installer pull in `python3.15t`.
- **The six streaming-tar evolution candidates.** Gated on Phase 3
  monitoring telemetry, per ADR 016.
- **Python 3.16.** 3.16.0a2 is in alpha.
- **Re-doing the six core repos' suite migration.** That belongs to this
  plan now: `docs/plans/2026-11-22-python-315-migration.md` was folded into
  this one on 2026-11-29, and its dependency-aware sequence and its
  `zstandard` decision are §4.13 and Phase 3 here. The six core repos are
  the first six in the fleet-wide sweep, and the sweep applies to all 37.

## 4. Current Findings

### 4.1 Scope: the greater Bodai-maintained fleet is 37 repos, not 6

`settings/ecosystem.yaml` lists **37** repo entries; 34 are `status: active`
and have a `pyproject.toml` and a `uv.lock`. Two entries
(`jinja2-custom-delimiters`, `www-mcp-servers`) have no checkout on this
machine. Three further Python repos exist on disk but are **not** in the
manifest: `bodai-plugins`, `chat-bridge-mcp`, `mdinject-pypi-placeholder`.

> **2026-11-29 — `bifrost-mcp` left the scope.** The list above used to
> carry a fourth disk-only repo, `bifrost-mcp`. It is not an ecosystem
> member: the `*-mcp` repositories are standalone MCP servers rather than
> fleet members (`BODAI_REPO_REGISTRY.md` §"Bodai MCP servers (standalone)",
> a section separate from the "Core 6"), and the gateway this one fronts
> was shut down on 2026-11-27, so no launchd-managed MCP server is served
> from it.

> **2026-12-21 — `cmux-mcp` was archived and removed from the fleet.** The
> active manifest no longer lists it; it was one of the 37 repos above, so
> the current scope is 36. The measurements and counts in this plan are
> left as recorded on 2026-11-29; Phase 2's task 2 no longer includes it.

The working scope is therefore **37 repos**: 34 manifest-active plus the
3 disk-only ones. The manifest is the authority; the disk-only three are
included because they ship MCP servers the fleet operates, and
`bodai-plugins` is still on `requires-python = ">=3.13"`.

### 4.2 The six core repos' plan is this plan

`docs/plans/2026-11-22-python-315-migration.md` owned the six-repo
dependency-aware sequence — mcp-common → oneiric → session-buddy → akosha →
crackerjack → **mahavishnu** — plus the `zstandard` build-strategy
decision. It was folded into this plan on 2026-11-29 and deleted; its
requirement ids were re-stamped into the `REQ-FLEETPY315-*` namespace here.

The re-stamp is **not positional**, and the reason is worth stating:
`REQ-PY315-003` (the `zstandard` build strategy) became
`REQ-FLEETPY315-004` ("every fleet dependency resolves a CPython 3.15
distribution"), because `REQ-FLEETPY315-003` already meant "every fleet
repo's venv is rebuilt on CPython 3.15". Likewise `REQ-PY315-004` (the
green-suite gate) became `REQ-FLEETPY315-005`, because
`REQ-FLEETPY315-004` already meant the dependency distribution. A
positional rename would have silently overwritten two requirements with
different ones.

This plan now owns everything: the 31 repos outside the core six, the
explicit venv rebuild, the fleet-wide dependency-pin sweep, the launchd
restart, **and** the six-core dependency-aware sequence and the
`zstandard` decision.

### 4.3 Every locked dependency resolves on a real 3.15 interpreter

Measured on 2026-11-28 against CPython 3.15.2 (`/usr/local/bin/python3.15`,
the Homebrew build) by exporting each repo's frozen lock with
`uv export --frozen --all-groups --all-extras` and dry-running it into a
3.15 venv:

| Repo | Frozen pins | Result on 3.15 |
|---|---|---|
| `mcp-common` | 254 | resolved |
| `akosha` | 280 | resolved |
| `session-buddy` | 269 | resolved |
| `crackerjack` | 264 | resolved |
| `oneiric` | 317 | resolved |
| `mahavishnu` | 391 | resolved |

Zero resolution errors. The full locked set across the six core repos —
**495 distinct package versions** — classifies as:

| Class | Count | Meaning |
|---|---|---|
| pure-python | 419 | `py3-none-any` wheel; runs on any CPython |
| native cp315 wheel | 61 | prebuilt for 3.15 |
| source build required | 15 | five packages (§4.4) |

**Zero** locked versions declare a `requires_python` that excludes 3.15.

### 4.4 Five packages have no 3.15 wheel; three are already sdist-only

| Package | Locked version | Repos locking it | 3.15 story |
|---|---|---|---|
| `msgspec` | 0.21.1 | 15 repos | **0.22.0 ships cp315.** Mahavishnu's `msgspec>=0.21.1,<0.22` cap is the only thing holding it back — **and the cap is still there** (`pyproject.toml:81`, unchanged since `f103bcc40`, 2026-07-15). |
| `PyYAML` | 6.0.3 | 21 repos | **6.0.4 ships cp315.** Mahavishnu already locked it. |
| `tree-sitter` | 0.26.1 | 3 repos | **0.27.0 ships cp315.** |
| `zstandard` | 0.25.0 | 15 repos | **No newer release has cp315.** Sdist builds on 3.15; source is clean of 3.15's removed C APIs. Optional group in both repos that use it. |
| `nanoarrow` | 0.9.0 | 1 repo (`oneiric`) | **No newer release has cp315.** Sdist builds; source clean. Arrives via `azure-storage-blob` in the optional `storage-azure` group. |

Three more ship **no wheels at all** and are built from source today, on
3.14 as well as 3.15: `llama-cpp-python` (1,217 C/C++ files, upstream CI
tests only 3.9–3.12), `http-ece` and `linkcheckmd` (both pure Python).

`llama-cpp-python` is the highest-uncertainty item in the whole migration
and the one thing this plan could not settle by measurement — see §8.

### 4.5 Nothing in fleet source breaks on 3.15

The fleet source uses **zero** of the APIs removed in 3.15: no `sre_compile`
/ `sre_constants` / `sre_parse`, no `importlib` `Loader.load_module`, no
`pathlib.PurePath.is_reserved`, no `platform.java_ver`, no
`ctypes.SetPointerType`, no `glob.glob0`/`glob1`, no
`http.server.CGIHTTPRequestHandler`, no `codeobject.co_lnotab`, no
keyword-argument `NamedTuple`/`TypedDict` construction, no `RLock` positional
arguments, no `importlib.resources.files(package=...)`, no
`sysconfig.is_python_build(check_home=...)`.

There are also **no hardcoded 3.14 version guards**. Every version read in
fleet source is dynamic (`sys.version_info.major}.{sys.version_info.minor}`),
so the interpreter bump does not ripple into code.

**PEP 686 (UTF-8 as the default encoding) is a no-op on macOS**: 3.14 and
3.15 both already report `utf-8` from `sys.getdefaultencoding()` and
`locale.getpreferredencoding(False)`.

### 4.6 The tool-config sweep has 37 repos and four pins, and two are absent

Measured across all 37 repos (re-measured 2026-11-29, after `bifrost-mcp`
left the scope — see §4.1):

| Pin | Present | Values found | Action |
|---|---|---|---|
| Ruff `target-version` | 35 | `py314` ×34, `py313` ×1 (`fastblocks`) | bump to `py315` |
| Pyright `pythonVersion` | 11 | `3.14` ×10, `3.13` ×1 (`fastblocks`) | bump to `3.15` |
| Refurb `python_version` | 9 | `3.14` ×9 | bump to `3.15` |
| `Programming Language :: Python` classifier | 17 | `3.14` ×17, **absent in 20** | add `3.15` where absent; bump where present |
| `.python-version` | 34 | `3.14` ×34 | write `3.15` |
| `requires-python` | 37 | `>=3.14` ×36, `>=3.13` ×1 (`bodai-plugins`) | set `>=3.15` |

> **2026-11-29 — two numbers in this table changed with the scope.** The
> `requires-python` row lost the second `>=3.13` entry, which was
> `bifrost-mcp`; `bodai-plugins` is the remaining one. The
> `.python-version` row said **35** present and now says **34**: the
> measured count was 34 even before `bifrost-mcp` left, and the old figure
> was the one number in the plan that did not reconcile — Phase 2's task 2
> said "the 35 repos that have one" and then "create it in `cmux-mcp`,
> `bifrost-mcp`, `bodai-plugins` and `chat-bridge-mcp`", which sums to 39
> against a 38-repo scope. Measured per repo, exactly four lack the file —
> `cmux-mcp`, `bodai-plugins`, `chat-bridge-mcp` and (before it left the
> scope) `bifrost-mcp` — so 34 have it and 3 need it created.

**There is no mypy pin.** No repo has a `[tool.mypy]` block — the fleet
type-checks with `ty`, which reads the target version from the interpreter
it runs under, so the type-checker sweep is "run it on 3.15", not "change a
key". Three repos carry no `[tool.pyright]` block and three carry no Ruff
`target-version`; those get the keys *added* only where the key already
exists elsewhere in the fleet's convention, not invented.

`fastblocks` is still on 3.13 in both Ruff and Pyright — it is a straggler
that the core-six plan never touched.

### 4.7 The venv rebuild is the mechanic the core plan does not spell out

Every MCP server is launched by launchd from an absolute path into the
repo's venv:

```
mahavishnu/.venv/bin/python
cd penpot-api-mcp && exec .venv/bin/python -m penpot_api_mcp start --force
```

The paths are rendered root-relative, the form
`scripts/bodai_paths.py:render_repo_path` publishes: mahavishnu is a
public repository, so no tracked file may name an absolute home path.

**22 plists** are active under `~/Library/LaunchAgents/com.mcp.*.plist`,
managed by `mcp-ctl` (`generate` / `load` / `unload` / `install` /
`start` / `stop` / `restart` / `status` / `health`).

Two consequences the migration must respect:

1. **The path survives; the interpreter does not.** Rebuilding
   `<repo>/.venv` in place leaves every plist valid — but the *running*
   processes still hold the 3.14 interpreter in memory until they restart.
   A venv rebuild without a restart leaves the fleet half-migrated in the
   one place it is observable.
2. **`uv sync` alone is not a rebuild.** uv will reuse a venv whose
   interpreter still matches the request; the deterministic route is to
   remove the venv and let `uv sync` recreate it, so no 3.14 wheel is left
   behind.

`settings/local.yaml` is gitignored and lives in the repo directory, not
the venv — it survives a rebuild untouched. Editable installs stay valid
because the repo path does not move.

### 4.8 Homebrew's 3.15 setuptools is healthy now

The October blocker — Homebrew's `python@3.15` failing to import
`setuptools.build_meta`, which broke a libuv upgrade — is resolved:
`setuptools 84.2.1`, `setuptools.build_meta` imports cleanly, `pip 26.2.2`.
This matters because the five source-build packages in §4.4 need a working
PEP 517 backend.

### 4.9 The trigger is half-fired, and the half that fired is measured

ADR 016's trigger reads: *"When 3.15.0 final releases AND all tracked deps
have 3.15 wheels."* Measured on 2026-11-22:

| Trigger half | State | Evidence |
|---|---|---|
| 3.15.0 final releases | **fired** | 3.15.2 installed at `/usr/local/bin/python3.15`; 3.16.0a2 in alpha |
| all tracked deps have 3.15 wheels | **partly fired** | 5 of 6 tracked deps resolve cp315 wheels; `zstandard` does not |

The wheel test is `uv pip install --dry-run --python-version 3.15 --only-binary :all:` — `--only-binary` is what makes it discriminating.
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

### 4.10 `zstandard` is a wheel gap, not a compatibility gap

`zstandard` 0.25.0 publishes wheels for cp39 through cp314 and no cp315
wheel. Its **sdist resolves and builds on cp315** — the same
`uv pip install --python-version 3.15` that fails under `--only-binary :all:` succeeds without it.

So the migration is not blocked by an incompatibility. It is blocked by a
packaging choice: either the upstream wheel arrives, or the fleet builds
one C extension from source.

`zstandard` is the compression library under the Phase 3 streaming
`tar.zst` pipeline (52 files in mahavishnu reference the streaming stack;
3 in oneiric). It is the only C extension in the fleet without a 3.15
wheel, so it is the only one that forces the decision — and Phase 3 now
carries five such packages, not one.

### 4.11 Four repos are unaffected by the wheel question

`mcp-common`, `session-buddy`, `akosha` and `crackerjack` do not depend on
`zstandard` at all (0 references in each `pyproject.toml` and 0 files
matching the streaming stack). Only `oneiric` and `mahavishnu` carry the
question — and `oneiric` comes second in the sequence, `mahavishnu` last.

**Four of the six repos can move on 3.15 today.**

### 4.12 The ADR's sequence is off by one

ADR 016 lists **seven** PRs, with a separate step for "oneiric (curator
substrate)". There is no curator repo — the curator substrate was folded
into `oneiric`. `BODAI_UPGRADE_WATCH.md` lists six. The six-repo sequence
in §4.13 is the correct one.

### 4.13 The six core repos are one sequence, not six

The six core repos move as **one dependency-aware sequence**, and the
order is not a preference:

- **`mcp-common` is the leaf.** Every other repo depends on it
  transitively, so it moves first and everything else builds on it.
- **`oneiric` second** — it is where the `zstandard` wheel question lands.
- **`session-buddy` and `akosha` after oneiric**, for the same reason.
- **`crackerjack` and `mahavishnu` come last**, because they consume the
  whole fleet.

The sequence must not be reordered, and the green-suite gate holds
between repos: each repo's suite is green on 3.15 before the next repo
starts. Phase 1 can start immediately — the pre-flight and the first
repo's migration are independent.

### 4.14 The tool-config pins have moved since ADR 016 was written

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
  Phase 2 does not add one; that is a separate decision.
- **Three repos have no `Programming Language :: Python` classifier at
  all.** The classifier has to be *added* there, not bumped.

`ty` is the reason the mypy line went away: it does not need a pin, which
means the 3.15 sweep for the type checker is "run it on 3.15" rather than
"change a key".

## 5. Requirements

- **REQ-FLEETPY315-001** — Every fleet repo declares `requires-python = ">=3.15"` and pins `.python-version` to `3.15`.
- **REQ-FLEETPY315-002** — Every fleet repo's tool-config targets Python 3.15 (Ruff `target-version`, Pyright `pythonVersion`, Refurb `python_version`, and the `Programming Language :: Python :: 3.15` classifier where that key exists).
- **REQ-FLEETPY315-003** — Every fleet repo's `.venv` is rebuilt on CPython 3.15, with no 3.14-era wheel left in it, and `sys.version_info[:2]` reports `(3, 15)`.
- **REQ-FLEETPY315-004** — Every fleet dependency resolves a CPython 3.15 distribution, with the five §4.4 packages either on a 3.15-wheel release or on a recorded, working source-build strategy.
- **REQ-FLEETPY315-005** — Every fleet repo's suite is green on 3.15 before the next repo starts.
- **REQ-FLEETPY315-006** — Every launchd-managed MCP server is restarted onto its rebuilt 3.15 venv and reports healthy.

## 6. Implementation Phases

### Phase 0: Pre-flight — freeze the baseline

**Goal:** every repo has a recorded pre-migration state, so a later red test
is distinguishable from a red test that was already red.

**Tasks:**

1. For each of the 37 repos, record: current `.python-version`,
   `requires-python`, Ruff/Pyright/Refurb pins, classifier presence, and
   whether a `.venv` exists. (This plan's §4.6 table is that inventory;
   re-verify at execution time.)
2. For each repo with a suite, record the suite's green/red state **on
   3.14** — the baseline. A failure that reproduces on 3.14 is not a
   migration failure (`docs/plans/2026-11-22-fleet-green-baseline-repair.md`
   owns repairing the repos that are already red).
3. Record the running MCP server list and health, so Phase 5 has a "before"
   to compare against.

**Exit criteria:** a baseline table exists for all 37 repos, with the
already-red repos marked.

#### Integration Contract — pre-flight baseline

- **Triggered from**: the operator running this plan's Phase 0 sweep
  across `settings/ecosystem.yaml` plus the four disk-only repos.
- **Returns to / updates**: the baseline table in
  `BODAI_UPGRADE_WATCH.md`, which is the fleet's
  standing readiness tracker.
- **Demonstrable by**: `mcp-ctl health` output captured before any change,
  and one `pytest -q` run per repo recorded against 3.14.
- **Rollback signal**: not applicable — this phase writes a record, it
  changes no code.
- **Observability added**: none new. The upgrade watch *is* the record.
- **Fulfils**: `REQ-FLEETPY315-005`.

### Phase 1: Dependency pins — the wheel-backed three

**Goal:** every fleet repo is on a release that has a 3.15 wheel, so the
migration never depends on a local compiler for routine packages.

**Tasks:**

1. `msgspec` — **mahavishnu's cap is still in place**: `pyproject.toml:81`
   reads `"msgspec>=0.21.1,<0.22"` and `uv.lock` pins the same bound,
   unchanged since commit `f103bcc40` (2026-07-15). The cap has to be
   lifted *here*; until it is, `uv lock --upgrade-package msgspec` cannot
   cross the `<0.22` bound and this task is unreachable. The other 15 repos
   that lock 0.21.1 need `uv lock --upgrade-package msgspec` once the cap
   is gone.
2. `PyYAML` — the 21 repos locking 6.0.3 need 6.0.4.
3. `tree-sitter` — the 3 repos locking 0.26.1 need 0.27.0.
4. Verify with the discriminating pair (§7): the `--only-binary :all:`
   check must pass for each of the three.

**Exit criteria:** no repo locks a version of these three that lacks a
cp315 wheel; `uv lock --check` passes in all 37 repos.

#### Integration Contract — wheel-backed pin bumps

- **Triggered from**: `uv lock --upgrade-package <name>` in each affected
  repo, run from that repo's directory.
- **Returns to / updates**: each repo's `uv.lock`, and the
  `[[package]]` wheel list it records.
- **Demonstrable by**: `uv pip install --dry-run --python-version 3.15 --only-binary :all: msgspec pyyaml tree-sitter` resolves with no sdist fallback in every repo.
- **Rollback signal**: `--only-binary :all:` failing for one of the three
  names the package that still lacks a wheel.
- **Observability added**: the resolved wheel filename in the uv install
  log — a `cp315-` filename is the proof that no source build happened.
- **Fulfils**: `REQ-FLEETPY315-004`.

### Phase 2: Interpreter pin and venv rebuild

**Goal:** every repo runs on 3.15, with no 3.14 wheel left behind.

**Tasks:**

1. `requires-python = ">=3.15"` in all 37 `pyproject.toml` files. This is
   the hard floor: a consumer on 3.14 can no longer install the package.
2. `.python-version` → `3.15` in the 34 repos that have one; create it in
   `bodai-plugins` and `chat-bridge-mcp` (`cmux-mcp` was archived 2026-12-21).
3. Rebuild each venv: `rm -rf .venv && uv sync --all-groups`.
   `--all-groups` is required — the fleet's optional groups hold
   `zstandard`, `nanoarrow`, `tree-sitter`, `pydantic-ai-slim` and the
   content-ingest stack, and a sync without them leaves the groups
   uninstalled and untested.
4. Re-lock after the `requires-python` change, so the lock's own
   `requires-python` matches the package metadata.
5. Confirm `uv run python -c "import sys; print(sys.version_info[:2])"`
   prints `(3, 15)`.

**Exit criteria:** all 37 repos report `(3, 15)` from their own venv, and
`uv lock --check` passes in each.

#### Integration Contract — venv rebuild on 3.15

- **Triggered from**: `uv sync --all-groups` in each repo, run after that
  repo's `.python-version` and `requires-python` have been updated.
- **Returns to / updates**: `<repo>/.venv` — the interpreter, the installed
  wheel set, and the editable install of the repo itself. Also that repo's
  `uv.lock` (`requires-python` line and any re-resolved pins).
- **Demonstrable by**: `uv run python -c "import sys; print(sys.version_info[:2])"` prints `(3, 15)` and `uv pip list --python .venv/bin/python | grep -i 'cp314'` finds nothing.
- **Rollback signal**: the version one-liner printing anything but `(3, 15)`, or a leftover `cp314` wheel in the install set — both visible in the same two commands.
- **Observability added**: none new. The interpreter version is
  self-evident, and `uv sync` already prints the resolved interpreter path.
- **Fulfils**: `REQ-FLEETPY315-001, REQ-FLEETPY315-003`.

### Phase 3: The two source-build holdouts, and the three sdist-only packages

**Goal:** the packages with no 3.15 wheel are either moved or given a
recorded, working build strategy.

**Tasks:**

1. `zstandard` 0.25.0 — no newer release ships cp315. It builds from
   sdist on 3.15 (source verified clean of 3.15's removed C APIs). Record
   the strategy: build from sdist, or wait for the upstream wheel.
2. `nanoarrow` 0.9.0 — same situation, same answer. It reaches `oneiric`
   only through the optional `storage-azure` group.
3. `llama-cpp-python` — **the highest-uncertainty item.** It ships no
   wheels at all, so the fleet already builds it from source on 3.14. Its
   1,217 C/C++ files are clean of every C API removed in 3.15, but upstream's
   own CI matrix tests only 3.9–3.12 and has no 3.15 entry. **This is the
   one thing that must be compile-verified on 3.15 before Phase 4 claims
   green.**
4. `http-ece` and `linkcheckmd` — pure Python, sdist-only. Build-verified
   only; no compatibility risk.
5. Verify the streaming `tar.zst` round trip under 3.15 in `oneiric` and
   `mahavishnu`, since `zstandard` is that path's compression library.

**Exit criteria:** every one of the five builds on 3.15, and the
`tar.zst` round trip is byte-identical.

#### Integration Contract — source-build packages on 3.15

- **Triggered from**: `uv sync --all-groups` in a repo whose dependency
  set includes one of the five, and `StreamingCompressionAction`'s
  `save_stream` path for the `zstandard` round trip.
- **Returns to / updates**: the compiled extension modules inside
  `<repo>/.venv`, and the compressed bundle written to the storage backend
  on the round trip.
- **Demonstrable by**: `pytest -k streaming -q` green in `oneiric` and `mahavishnu` on 3.15, asserting a byte-identical round trip; and the import of each of the five succeeding in the 3.15 venv.
- **Rollback signal**: the round-trip assertion failing with a size or checksum mismatch, naming expected and actual — the same signal the Phase 3 streaming work already exposes via `bundle_integrity_failure_total`.
- **Observability added**: none new. The Phase 3 OTel surface
  (`streaming_op_total{op,backend,success}`, `bundle_bytes`,
  `bundle_integrity_failure_total`) already carries the signal, and
  `bundle_integrity_failure_total` climbing above zero is the fleet-wide
  rollback trigger.
- **Fulfils**: `REQ-FLEETPY315-004`.

### Phase 4: Tool-config sweep and per-repo suite verification

**Goal:** the linters, the type checker, and the classifiers all target
3.15, and every suite is green on it.

**Tasks:**

1. Sweep the pins per §4.6: Ruff `target-version = "py315"`, Pyright
   `pythonVersion = "3.15"`, Refurb `python_version = "3.15"`, and the
   `Programming Language :: Python :: 3.15` classifier — **added** in the
   21 repos that have none, bumped in the 17 that have `3.14`.
2. Fix `fastblocks`, which is still on `py313` / `3.13`.
3. Run each repo's suite on 3.15. Green required, repo by repo.
4. For the six core repos, this phase follows the dependency-aware
   sequence in §4.13 rather than sweeping them in parallel. `mcp-common`
   is the leaf and moves first; `oneiric` carries the `zstandard` wheel
   question and moves second; `crackerjack` and `mahavishnu` come last
   because they consume the whole fleet. The green-suite gate holds
   between repos. (This sequence was `docs/plans/2026-11-22-python-315-migration.md`'s
   Phase 1–6, folded into this plan on 2026-11-29.) The remaining
   the dependency-aware sequence and the per-repo soak. The sweep in (1)
   applies to them here; the suite evidence comes from there.
5. `crackerjack run` in `crackerjack` and `mahavishnu` — the fleet's own
   quality gate, run on 3.15.

**Exit criteria:** 37 of 37 suites green on 3.15; `crackerjack run` exits
zero in the two repos that run it.

#### Integration Contract — tool-config sweep and green suites

- **Triggered from**: the repo's own test entry point and `crackerjack run`,
  executed under the rebuilt 3.15 venv.
- **Returns to / updates**: each repo's `[tool.*]` blocks in `pyproject.toml`
  and its `Programming Language :: Python` classifier list.
- **Demonstrable by**: `pytest -q` green in each repo, and `crackerjack run` exiting zero in `crackerjack` and `mahavishnu`.
- **Rollback signal**: a suite that is green on 3.14 and red on 3.15 — the failing test names the incompatibility.
- **Observability added**: none new. Crackerjack's own report is the
  signal, and it is the fleet's merge gate.
- **Fulfils**: `REQ-FLEETPY315-002, REQ-FLEETPY315-005`.

### Phase 5: Restart the MCP servers onto the rebuilt venvs

**Goal:** no fleet process is still running a 3.14 interpreter behind a
3.15 path.

**Tasks:**

1. `mcp-ctl restart <name>` for each of the 22 active servers — or
   `mcp-ctl stop` / `mcp-ctl start` across the set, whichever the
   generator's plist set supports cleanly.
2. `mcp-ctl health` for every server; compare against the Phase 0 baseline.
3. Confirm the running interpreter is 3.15, not just that the path is
   right: the health payload or the server log should show the version.
4. Watch the launchd load race — `load -w` after `bootout` can hit `EIO`
   on this machine; retry the load once.

**Exit criteria:** all 22 servers healthy, each reporting a 3.15
interpreter, with no new failure against the Phase 0 baseline.

#### Integration Contract — MCP server restart onto 3.15

- **Triggered from**: `mcp-ctl restart <name>` per server, driven from
  `~/Library/LaunchAgents/com.mcp.*.plist`, each of which execs
  `<repo>/.venv/bin/python`.
- **Returns to / updates**: the running process behind each plist — the
  long-lived MCP server process serving the fleet's tool surface.
- **Demonstrable by**: `mcp-ctl health` green for all 22 servers, and `mcp-ctl status` showing each server's interpreter as 3.15 rather than 3.14.
- **Rollback signal**: a server that fails to become healthy within its
  launchd `KeepAlive` window, or a health probe that regresses from the
  Phase 0 baseline — visible as a non-zero exit from `mcp-ctl health` naming the server.
- **Observability added**: none new. The health feed already reports
  per-server state; this phase changes which interpreter answers it.
- **Fulfils**: `REQ-FLEETPY315-006`.

### Phase 6: Publish and roll the fleet's own packages

**Goal:** the six published fleet packages can be consumed by anything on
3.15, and their 3.14 consumers are not cut off without a decision.

**Tasks:**

1. Publish `mcp-common`, `oneiric`, `session-buddy`, `akosha`,
   `crackerjack` and `mahavishnu` with `requires-python = ">=3.15"`.
2. Note that this is a **hard floor change**: a consumer on 3.14 can no
   longer install these. Confirm the consumer set is 3.15-ready before
   publishing, or the packages will refuse to install for someone.
3. Record the published versions in the upgrade watch.

**Exit criteria:** all six packages published, and each installs cleanly
into a fresh 3.15 venv from PyPI.

#### Integration Contract — publishing the floor change

- **Triggered from**: the publish run for each of the six fleet packages,
  which reads `requires-python` out of the package's own `pyproject.toml`.
- **Returns to / updates**: the PyPI release for that package, and its
  `requires-python` metadata as seen by `pip`/`uv` resolving a consumer.
- **Demonstrable by**: `uv pip install --python 3.15 <package>` resolving from PyPI in a clean venv, and `pip index versions <package>` showing the new release.
- **Rollback signal**: a consumer install failing with a `requires-python` mismatch, naming the consumer's interpreter version — visible in that consumer's resolver error.
- **Observability added**: none new. The publish pipeline already records
  release metadata.
- **Fulfils**: `REQ-FLEETPY315-001`.

### Phase 7: Close the record

**Goal:** the fleet's standing tracker reflects reality, so the next
migration does not re-measure what this one measured.

**Tasks:**

1. Update `BODAI_UPGRADE_WATCH.md` with the per-repo
   outcome: interpreter, suite result, and the pin moves.
2. Update ADR 016's Phase 4 row to `complete` once all six core repos are
   green on 3.15 and their monitoring window is clean.
3. Update this plan's `status` to `complete`.

**Exit criteria:** the upgrade watch names 37 of 37 repos as migrated.

#### Integration Contract — closing the record

- **Triggered from**: the last repo's suite going green in Phase 4.
- **Returns to / updates**: `BODAI_UPGRADE_WATCH.md`
  and this plan's own frontmatter `status`.
- **Demonstrable by**: the upgrade watch's weekly checklist showing every repo's interpreter as 3.15.
- **Rollback signal**: not applicable — a record, not a behaviour.
- **Observability added**: none new.
- **Fulfils**: `REQ-FLEETPY315-001, REQ-FLEETPY315-002, REQ-FLEETPY315-003, REQ-FLEETPY315-004, REQ-FLEETPY315-005, REQ-FLEETPY315-006`.

## 7. Required Code Changes

Per repo, for all 37:

- [ ] `<repo>/pyproject.toml` — `requires-python = ">=3.15"`
- [ ] `<repo>/pyproject.toml` — Ruff `target-version = "py315"` where the key exists
- [ ] `<repo>/pyproject.toml` — Pyright `pythonVersion = "3.15"` where the key exists
- [ ] `<repo>/pyproject.toml` — Refurb `python_version = "3.15"` where the key exists
- [ ] `<repo>/pyproject.toml` — `Programming Language :: Python :: 3.15` classifier, added or bumped
- [ ] `<repo>/.python-version` — `3.15`, created where absent
- [ ] `<repo>/uv.lock` — re-locked against the new `requires-python`

Fleet-wide:

- [ ] `mahavishnu/pyproject.toml` — the `msgspec` upper cap (**still present**; lift it
  2026-11-28, already in the tree)
- [ ] `BODAI_UPGRADE_WATCH.md` — per-repo outcomes
- [ ] `docs/adr/016-phase-4-streaming-tar-evolution.md` — Phase 4 row

## 8. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `uv pip install --dry-run --python-version 3.15 --only-binary :all: <pkg>` | resolves, or names the package with no cp315 wheel | stdout |
| `uv pip install --dry-run --python <3.15 venv>/bin/python -r <exported lock>` | resolves; the strong form of the check, because it targets a real 3.15 interpreter rather than a minimum | stdout |
| `uv lock --check` in each repo | exit 0 | stdout |
| `uv run python -c "import sys; print(sys.version_info[:2])"` | `(3, 15)` | stdout |
| `uv pip list --python .venv/bin/python \| grep cp314` | empty — no 3.14-era wheel survived the rebuild | stdout |
| each repo's own test suite, on 3.15 | pass | pytest output |
| `crackerjack run` in `crackerjack` and `mahavishnu`, on 3.15 | exit 0 | crackerjack report |
| `pytest -k streaming -q` in `oneiric` and `mahavishnu`, on 3.15 | pass, byte-identical round trip | pytest output |
| `mcp-ctl health` | green for all 22 servers | mcp-ctl output |
| `mcp-ctl status` | each server's interpreter is 3.15 | mcp-ctl output |

## 9. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| `llama-cpp-python` fails to compile on 3.15 | medium | The one item this plan could not measure. It ships no wheels, so the fleet already builds it from source on 3.14; upstream CI tests only 3.9–3.12. Phase 3 compile-verifies it before Phase 4 claims green. If it fails, the fallback is to keep `mahavishnu` on 3.14 while the other 37 move — mahavishnu is last in the sequence for exactly this reason. |
| `zstandard` and `nanoarrow` never get a cp315 wheel | high | Both build from sdist on 3.15 with source verified clean. Phase 3 records the build strategy, as the core plan's Phase 0 already requires for `zstandard`. |
| Publishing `requires-python = ">=3.15"` cuts off a 3.14 consumer | medium | Phase 6 confirms the consumer set is 3.15-ready before publishing. If it is not, publish with `>=3.14` and move the floor separately. |
| The `requires-python` floor breaks a `uv sync` in a repo whose lock was not re-generated | medium | Phase 2 step 4 re-locks every repo, and `uv lock --check` is the gate. |
| The venv rebuild leaves a running 3.14 interpreter behind a 3.15 path | certain without Phase 5 | The plist path is unchanged by a rebuild, so the mismatch is invisible until the process restarts. Phase 5 restarts all 22 and `mcp-ctl status` proves the interpreter. |
| A repo's suite is red for an unrelated reason (network, service) | medium | Phase 0 records the 3.14 baseline. A failure that reproduces on 3.14 is not a migration failure. |
| The launchd `load -w` race fires during the restart | medium | Retry the load once; the `EIO` race is known on this machine. |
| A peer's uncommitted work in `uv.lock` or `PLAN_INDEX.md` gets swept into a commit | medium | Commit with explicit pathspecs, never a bare `git commit`. `uv.lock` and `PLAN_INDEX.md` are owned by another session's in-flight work in this repo as of 2026-11-28. |
| The upgrade-watch tracker loses its tracked home | **medium — not yet true** | The tracked `BODAI_UPGRADE_WATCH.md` is **at the repo root and tracked today** (`git ls-files` confirms it); the copy under `docs/archive/reports/` is an **untracked duplicate**, and `docs/archive/reports/` has 0 tracked files (`.gitignore` line 224 ignores `reports/`). The hazard is therefore the duplicate, not the root file: a commit that moves the root file into `docs/archive/reports/` would **remove it from the repository**, because nothing there is tracked. Phase 7 needs the tracker at a tracked path — either the repo root, or `docs/archive/reports/` with a `.gitignore` negation. Resolve this before Phase 7 records anything in it. |

## 10. Decision Rule

**Phases 0 and 1 first and alone.** They change no behaviour and no
interpreter. If a repo cannot even re-lock cleanly on 3.15, that is the
finding, and it is cheaper to find it before 37 venvs are rebuilt.

**Phase 2 is the hinge.** It is the first phase where anything running
changes, and it is the phase the operator asked for by name. Do not begin
it until Phase 1 is green everywhere, because rebuilding a venv onto a
lock that is about to change wastes the rebuild.

**Phase 3 gates Phase 4 for the repos that need it.** `oneiric` and
`mahavishnu` carry the source-build packages; the other 36 do not, and can
proceed through Phase 4 while Phase 3 is still open.

**Phase 5 is not optional.** A fleet that reports 3.15 on disk and runs 3.14
in memory is worse than one that has not migrated, because the report is
wrong.

**Phase 6 is the only irreversible phase.** Phases 0–5 are all revertible
by re-running `uv sync` against the previous `requires-python` and
`.python-version`. Phase 6 publishes a floor change that breaks 3.14
consumers, and it needs the operator's explicit go.

**If a phase is cut, cut from the end.** Phase 6, then 5, then 4. The
dependency-pin work in Phase 1 is worth doing even if nothing else
happens: it is the part that makes the migration cheap later.

**The six core repos move as one sequence, not six.** `mcp-common` is the
leaf and moves first; `oneiric` carries the `zstandard` wheel question and
moves second; `crackerjack` and `mahavishnu` come last because they consume
the whole fleet. The order is not a preference and the sequence must not be
reordered — see §4.13.

**The green-suite gate holds between repos.** Each repo's suite is green on
3.15 before the next repo starts (`REQ-FLEETPY315-005`). A red suite that
reproduces on 3.14 is not a migration failure; a red suite that does not is
the repo's gate.

**The `zstandard` strategy is recorded before it is implemented.** The
requirement is that the strategy is *recorded and workable*, not that a
particular strategy is chosen — so the requirement id belongs on the
decision, not on the code. **A third option is worth measuring** before the
other two are dismissed: keep the *streaming tar* path on 3.14 while the
rest of the repo moves to 3.15. `zstandard` is used in 52 files in
mahavishnu, so this is not cheap — measure the real surface before
dismissing it.

**The ADR's monitoring window is 7 days.** After the merge that carries the
streaming-tar change, Phase 4 is not declared complete until 7 days have
passed. `bundle_integrity_failure_total` is the metric to watch.

## Progress notes

> **2026-12-29 — Phase 1, task 1 (mahavishnu's `msgspec` cap).**
> The `msgspec>=0.21.1,<0.22` cap at `pyproject.toml:96` is lifted and
> `uv lock --upgrade-package msgspec` resolves **0.23.0**, whose lock carries
> cp315 wheels. `uv pip compile --python-version 3.15 --only-binary :all:`
> resolves `msgspec==0.23.0`, `pyyaml==6.0.5` and `tree-sitter==0.27.0`.
> The other five core repos already lock those versions, so Phase 1 is
> satisfied for the six core repos.
>
> **Re-verified 2026-12-29 (plan-review drift):** the manifest has 35
> `status: active` repos (38 entries, 3 excluded), not 37; the `msgspec` cap
> is at `pyproject.toml:96`, not `:81`; `zstandard` 0.26.0 already locks with
> cp315 wheels (its Phase 3 source-build premise is obsolete); `PyYAML`
> 6.0.5 and `tree-sitter` 0.27.0 ship cp315 wheels; outside the core six,
> 20 repos still lock `msgspec` 0.21.1 / `pyyaml` 6.0.3 / `tree-sitter`
> 0.26.0, 2 lock `msgspec` 0.22.0 and 1 locks `msgspec` 0.20.0, and 2 lock
> `pyyaml` 6.0.4 — those lock bumps are still to do; the `llama-cpp-python`
> sdist-only compile remains the real 3.15 gate.

## References

- `docs/plans/2026-11-22-python-315-migration.md` — the six-core-repo
  sequence and the `zstandard` decision, **folded into this plan on
  2026-11-29** and deleted; its requirement ids were re-stamped into
  `REQ-FLEETPY315-*`
- `docs/adr/016-phase-4-streaming-tar-evolution.md` — the decision that
  starts the migration
- `BODAI_UPGRADE_WATCH.md` — the standing readiness
  tracker
- `docs/plans/2026-11-22-fleet-green-baseline-repair.md` — the
  pre-migration green baseline
- `settings/ecosystem.yaml` — the repo manifest that defines fleet scope
- `docs/decisions/wire-up-contract.md` — the policy this plan implements
- Bodai `m#11834` — the dependency assessment this plan is built on
