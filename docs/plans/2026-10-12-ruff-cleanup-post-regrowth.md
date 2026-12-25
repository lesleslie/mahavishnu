---
status: complete
role: implementation
kind: plan
date: 2026-10-12
last_reviewed: 2026-12-25
superseded_by:
blocks_on: []
authorization: authorized
# `replaces:` is a project-local convention: the predecessor plan
# (`docs/plans/2026-07-29-ruff-cleanup-waves.md`) is the referent this
# plan supersedes for the 8 in-scope rules. The PLAN_INDEX sync script
# tolerates the field but does not currently emit it; the field is
# documentation-only.
replaces: docs/plans/.archive/2026-07-29-ruff-cleanup-waves.md
related_plans:
  - docs/plans/2026-10-15-ble001-triage-and-refactor.md
topic: ruff-cleanup-post-regrowth
title: "Ruff Cleanup Post-Regrowth (2026-10-12)"
---

# Ruff Cleanup Post-Regrowth (2026-10-12)

> **For agentic workers:** Triage document + per-rule rollup. Each phase
> is one rule, one PR, one independent commit. Do not begin work until
> the prior plan (`docs/plans/2026-07-29-ruff-cleanup-waves.md`) is
> archived to `.archive/` and this plan is the active referent.

> **Status update 2026-12-19:** Phases 0 and 2-8 are complete; Phase 1
> (BLE001) remains open and is owned by
> `docs/plans/2026-10-15-ble001-triage-and-refactor.md` — that is why this
> plan stays `status: partial`. Phases 3, 4, 7 and 8 closed with the last
> four in-package findings on 2026-12-19: ASYNC230
> `akosha/api/middleware.py` (`AuditLogger.log` now writes via
> `asyncio.to_thread`), DTZ005 `akosha/ingestion/worker.py` (missing
> timestamp default is now `datetime.now(UTC)`), PYI036
> `akosha/mcp/tools/ecosystem_skills.py` (`__aexit__(*args: object)`), and
> S110 `crackerjack/mcp/state.py` (the broad `except` logs at debug with
> `exc_info=True`). Phase 2 RUF012 landed in all six repos on 2026-12-19.
>
> A package-scoped re-measurement on 2026-12-19 —
> `ruff check <package> --select "RUF012,S110,DTZ001,PLW1510,ASYNC221,ASYNC230,PYI036,DTZ005"`
> in each repo's package directory (mahavishnu, akosha, oneiric,
> session-buddy, mcp-common, crackerjack) — reports **0 findings** for
> Phases 2-8. Findings remain in dirs that command does not scope:
> `.agents/`, `.claude/`, `.pax/`, `monitoring/` and `scripts/`.
> The phase-specific test files named for Phases 4-6
> (`tests/unit/test_ingesters_dt.py`,
> `tests/integration/test_subprocess_callers.py`,
> `tests/unit/test_async_event_loop.py`) do not exist; Phases 4-6 had
> zero findings before this closeout. Regression tests for the last two
> fixes are in `akosha/tests/unit/test_ingestion_worker.py` and
> `crackerjack/tests/unit/mcp/test_state.py`.
>
> The 2026-10-17 note's figures (427 findings; Phases 2-8 then open) are
> history. Phase 0 was a config no-op — the 9 in-scope rule codes were
> already present in `[tool.ruff.lint] extend-select` — and the 8 rules
> ARE checked on main; the "Phantom baseline" paragraph below is stale
> for that reason.
>
> **Status update 2026-12-22:** Phase 1 (BLE001) closed on mahavishnu —
> the final six Refactor rows landed and `docs/ble001-triage.md` now
> reads **210 sites / 210 Keep / 0 Refactor** (see
> `docs/plans/2026-10-15-ble001-triage-and-refactor.md`). That plan
> measures `mahavishnu/` only; the cross-cutting acceptance command above
> still reports **184 BLE001 findings** across the six roots (akosha 118,
> session-buddy 40, mahavishnu `.pax/home-assets` 14, oneiric 9,
> mcp-common 3, crackerjack 0), so the plan stays `status: partial`.
> The out-of-scope-dir findings named above (`.agents/`, `.claude/`,
> `.pax/`, `monitoring/`, `scripts/`) are the mahavishnu 14.
>
> **Status update 2026-12-24:** Phase 7 closed its remaining mahavishnu
> sites. `monitoring/backup_system.py` (5 ASYNC230 — file reads/writes now
> run via `asyncio.to_thread`), `tests/production/test_websocket_deployment.py`
> (1 ASYNC230), and `tests/unit/test_cli_pool_spawn_dispatch.py` (2 PYI036,
> sync `__exit__` star-args annotated `object`) now lint clean for
> ASYNC230/PYI036 across the repo tree. Regression coverage for the
> offloaded backup I/O is in `tests/unit/test_backup_system_async_io.py`.
> The plan stays `status: partial`: Phase 1 BLE001 cross-repo findings
> remain (2026-12-22 note).
>
> **Status update 2026-12-25:** Cleared all 48 repo-root PLW1510
> findings (`tests/`, `.pax/`, `.claude/`, `.agents/`, `.pax/home-assets/`):
> every `subprocess.run` now passes explicit `check=False` where the
> call already inspects output or tolerates non-zero exit; behaviour is
> unchanged. Repo-root out-of-package counts are now ASYNC221 77,
> BLE001 17, DTZ001 15, S110 15, DTZ005 1 (125 total); PLW1510 is 0.
> The 2026-12-24 note's per-dir split (tests/ 40, .pax/ 4, .claude/ 3,
> .agents/ 1) is closed. The remaining root rules and the Phase 1
> cross-repo BLE001 findings were cleared later the same day — see the
> completion note below.
>
> **Status update 2026-12-25 (completion):** All **307** remaining
> findings across the six roots are cleared; the Cross-cutting Acceptance
> command (`ruff check mahavishnu/ oneiric/ session-buddy/ akosha/
> crackerjack/ mcp-common/ --select ...`) exits 0 with `All checks passed!`.
> - **mahavishnu 125 → 0:** ASYNC221 77 wrapped via
>   `asyncio.to_thread(subprocess.run, ...)` in six async test files;
>   DTZ001 15 + DTZ005 1 line-level justified test noqa (naive timestamps
>   are the behavior under test); S110 15 + BLE001 17 cleared with
>   `contextlib.suppress` or justified line noqa, including the tracked
>   `.pax` copies.
> - **akosha 118 BLE001 → 0:** 11 catches narrowed to concrete exception
>   types; 107 boundary handlers carry `# noqa: BLE001, RUF100 - <contract>:
>   <reason>` (RUF100-aware because akosha does not enable BLE001).
> - **session-buddy 51 → 0:** BLE001 40, PLW1510 8, S110 3.
> - **oneiric 10 → 0** (BLE001 9, PLW1510 1); **mcp-common 3 → 0**
>   (BLE001 3); **crackerjack 0**.
> - Validation: acceptance command exit 0; changed files format-clean;
>   focused tests per repo — mahavishnu 154 passed/6 skipped plus 18 clone
>   serial and 25 integration passed/8 skipped; akosha 1,659 passed across
>   three batches (one timing test passed on isolated rerun); session-buddy
>   59 passed; oneiric 127 passed; mcp-common 32 passed. Environmental
>   Prefect ephemeral-server timeouts and coverage floors were noted.
> - Drift recorded: five sibling repos do not enable all nine rules in
>   their own pyproject; the acceptance command is the enforcement here.
>   Plan status: `complete`.

## Why this plan exists

The previous wave-plan (`2026-07-29-ruff-cleanup-waves.md`) drove a
**86.6 % absolute reduction** (1 351 → 181 in-scope errors) and was last
touched on 2026-10-04. Since then, two things happened:

1. **New code added `# noqa` markers without re-running `--fix`** —
   `RUF100` (unused-noqa) went from 239 → 912 markers (mostly stale).
2. **New code added `subprocess.run(...)` calls without async wrapping or
   `check=` handling** — `PLW1510` regressed 32 → 42, `ASYNC221`
   regressed 23 → 69. The biggest hot-spot is
   `mahavishnu/workers/capabilities/_probes.py`
   (`mahavishnu/automation/` was the second, but it was removed
   2026-11-08). The `2026-10-12-ulid-surface-elimination.md`
   uncommitted work introduced additional regressions before Phase 8
   merge stabilisation.

The current state is **181 in-scope errors across 8 rules**, smaller
than the original 1 351 errors across 25 rules — every phase here is
narrower than the wave-plan's waves. RUF100 (912 stale markers) is
mechanical enough that it gets its own plan
(`docs/plans/2026-10-12-stale-noqa-cleanup.md`) and is intentionally
**out of scope** for this one.

## Goals

1. Bring the post-regrowth ruff state to **zero findings** for the 8
   in-scope rules below.
2. Replace `2026-07-29-ruff-cleanup-waves.md` as the active referent.
3. Keep each phase independent so a regression in one rule does not
   block any other rule.

## Non-Goals

- **RUF100 (912 stale `# noqa` markers)** — addressed in
  `docs/plans/2026-10-12-stale-noqa-cleanup.md`.
- **Out-of-scope rules** beyond the 8 listed below (`EXE001`, `RUF059`,
  `I001`, etc.) — already covered in retired wave-plan §Scope; revisit
  only on demand.
- **Performance / readability rewrites** — these are correctness fixes.
  `docs/plans/2026-09-26-pyscn-complexity-reduction.md` is the
  complementary complexity work and stays separate.
- **Crackerjack gate relaxation** — `[tool.ruff.lint]` config in
  `pyproject.toml` is not touched; every phase ends with the gate
  green for the targeted rule.

## Current Findings (snapshot: 2026-11-22, cross-package — re-measured)

Re-measured 2026-11-22 with the plan's own command, unchanged:

```
cd ~/Projects && ~/Projects/mahavishnu/.venv/bin/ruff check \
  mahavishnu/ oneiric/ session-buddy/ akosha/ crackerjack/ mcp-common/ \
  --select "BLE001,RUF012,S110,DTZ001,PLW1510,ASYNC221,ASYNC230,PYI036,DTZ005" \
  --statistics
```

The 9 rule codes were already present in `extend-select` before this plan's
execution — Phase 0's config-only step was a no-op. The rule codes now live
at `pyproject.toml:412-429` (the plan cites `pyproject.toml:281-299`, which
is stale).

| Rule | Count (2026-10-17) | Count (2026-11-22) | Δ | Status | Hot-spots (initial) |
|------|------:|------:|--:|--------|-----------------------------------------------------------|
| BLE001 | 170 | **192** | +22 | New | `mahavishnu/ingesters/*`, `mahavishnu/cli/*`, scattered |
| RUF012 | 36 | **31** | −5 | New | scattered — `Class.field: list = []` declarations |
| S110 | 39 | **38** | −1 | New | scattered — `try: ... except: pass` patterns |
| DTZ001 | 26 | **33** | +7 | New | ingestion paths, capability probes |
| PLW1510 | 54 | **54** | 0 | New | `mahavishnu/workers/capabilities/_probes.py` |
| ASYNC221 | 80 | **80** | 0 | New | same hot-spots as PLW1510 |
| ASYNC230 | 7 | **7** | 0 | New | scattered |
| PYI036 | 9 | **9** | 0 | New | `oneiric/**/types.py` stubs |
| DTZ005 | 6 | **6** | 0 | New | `session-buddy/storage/migrations.py` |
| **Total** | **427** | **450** | **+23** | | |

**The rule set is not converging.** Two rules grew — BLE001 by 22 and DTZ001
by 7 — while two shrank slightly. BLE001 regressed after Phase 1 was
recorded as shipped in `745cb61d` ("1 file fix in `mahavishnu`"), so
"Phase 1 shipped" is no longer a stable claim about the current count.

Per-repository split of the 450: mahavishnu 173, akosha 161, oneiric 57,
session-buddy 55, mcp-common 3, crackerjack 1. Four of the six repositories
are outside this repo's reach, so this plan cannot close from mahavishnu
alone.

> The RUF100 backlog sits **outside** this table — see the companion plan.
> The 912 figure from the original 2026-10-12 snapshot is stale; RUF100 has
> been actively reduced by recent merges (e.g. `OneiricSettings.substrate`
> adoption). The companion plan's 2026-10-13 snapshot is the source of
> truth.
>
> NOTE: the original 2026-10-12 table claimed 181 in-scope errors; the
> 2026-10-13 re-measurement showed 427; the 2026-11-22 re-measurement shows
> 450\. The 181 figure was an estimate that undercounted by 2.4x. The 8
> phases still cover the same 8 rules in the same order; the per-phase
> deltas are larger.
>
> **The companion plan this section sequences against no longer exists.**
> `docs/plans/2026-10-12-stale-noqa-cleanup.md` is not in `docs/plans/` and
> has no archive location. The "Sequencing with companion plans" section
> below recommends an order against a document that is gone; that ordering
> needs to be re-derived before it can be followed.

## Sequencing with companion plans

This plan and `docs/plans/2026-10-12-stale-noqa-cleanup.md` (RUF100
companion) are intentionally decoupled — they touch different rules —
but they share an ordering constraint: **this plan's Phase 1 (BLE001)
should land before the RUF100 companion.** Reason: Phase 1 narrows
`except Exception:` patterns (removes some BLE001 violations, makes
the related `# noqa: BLE001` markers stale) while explicitly KEEPING
boundary handlers with `# noqa: BLE001 <reason>` markers. If RUF100
lands first, those boundary markers get deleted (RUF100 only spares
markers whose rule is actively firing — and the existing
unjustified markers aren't firing). If this plan's Phase 1 lands first,
the boundary markers get re-added with justification, then RUF100
sweeps the remaining stale ones. Either way, the just-added justified
markers survive a follow-up RUF100 sweep because the rule IS firing
on them.

Recommended execution order: **Phase 1 (BLE001) → Phases 2-8
(mechanical) → companion RUF100 plan → cross-cutting acceptance.**
Phases 2-8 are independent of the RUF100 ordering.

## Ruff version pin

The mechanical `--fix` and `default_factory` rewrites are stable
across ruff 0.6.x. The actual ruff version is pinned in
`pyproject.toml:124` as `"ruff>=0.16.0"`. Local re-runs that drift
across minor versions may see whitespace-handling changes in `--fix`
output. The Verification Phase rejects PRs that include unrelated
whitespace churn (`git diff --stat` should show deletions-only on the
per-rule commits).

> **NOTE (2026-10-12 re-review):** the earlier draft of this plan
> referenced `requirements/lint-constraints.txt` with `ruff==0.6.0` —
> neither the file nor that pin exists. The actual constraint is the
> pyproject pin above.

## Phantom baseline — Phase 0 prerequisite

Verified 2026-10-12 via `pyproject.toml:277-286`: the 8 in-scope rules
(BLE001, RUF012, S110, DTZ001, PLW1510, ASYNC221, ASYNC230, PYI036,
DTZ005) and the RUF100 companion's RUF family are **NOT active** in
`[tool.ruff.lint] extend-select` (which is currently
`["I", "N", "UP", "B", "C4", "SIM", "TCH"]`). The reported "181 in-scope
errors across 8 rules" baseline in the current-findings section above
is therefore aspirational — the rules aren't being checked on `main`,
so the actual baseline today is 0. Without Phase 0 below, the cleanup
phases have no work to do (the exit-criteria `ruff check --select <rule>`
returns 0 findings because the rule isn't enabled).

> **This paragraph is false as of 2026-11-22 and is retained only as the
> record of what Phase 0 checked.** The 9 rule codes ARE active in
> `[tool.ruff.lint] extend-select` — they are at `pyproject.toml:412-429`,
> not the `pyproject.toml:277-286` this paragraph cites — and the real
> baseline is **450 findings**, not 0. Phase 0 was a confirmed no-op, and
> the cleanup phases have 450 findings of work, not none. The status note
> at the top of this plan flags this paragraph as stale; that flag is
> accurate, and this paragraph is the thing it flags.

## Implementation Phases

### Phase 0 — Enable the 8 in-scope rules + RUF in `extend-select`

- [ ] Read `pyproject.toml:277-286` and confirm the current `extend-select` doesn't already include the 9 rule codes: `BLE001, RUF012, S110, DTZ001, PLW1510, ASYNC221, ASYNC230, PYI036, DTZ005, RUF`. (The `R`/`RUF` family also enables RUF100 for the companion plan.)
- [ ] Add the 9 codes to `extend-select` in `pyproject.toml`. Order alphabetically within the existing list.
- [ ] Run `ruff check mahavishnu/ oneiric/ session-buddy/ akosha/ crackerjack/ mcp-common/ --select "BLE001,RUF012,S110,DTZ001,PLW1510,ASYNC221,ASYNC230,PYI036,DTZ005,RUF" --statistics` to establish the actual baseline counts. Update the "Current Findings" table in this plan with the new counts (the table is the source of truth; the rewrite was an estimate).
- [ ] Confirm `pytest -m "not slow"` is still green (the rule enablement must not regress existing tests).
- [ ] This is a **config-only** commit (one-line pyproject change + the baseline-update commit). No code is touched.

#### Integration Contract ← REQUIRED

- **Triggered from**: developer / agent running `ruff check --select <rule>` and seeing 0 findings (the phantom-baseline signal).
- **Returns to / updates**: `pyproject.toml [tool.ruff.lint] extend-select` gains 9 rule codes; the 8 cleanup phases now have a non-zero baseline to converge from.
- **Demonstrable by**: `ruff check --select "BLE001"` returns non-zero findings; the "Current Findings" table is updated to match.
- **Rollback signal**: `pytest -m "not slow"` fails after the rule enablement (a previously-suppressed rule now flags a true violation). Roll back via `git revert <phase-0-commit>` and re-plan the offending violations.
- **Observability added**: `ruff_8_rules_enabled` (info) at config-change time (via the commit message; the project doesn't log config changes at runtime).
- **Fulfils**: n/a — the plan declares no requirements in its frontmatter; this phase's rule-enablement settings change is shared setup for the cleanup.

### Phase 1 — BLE001 (11): narrow bare `except Exception`

Each phase is one rule, one commit, one PR. Every deliverable's
Integration Contract is included below for completeness (some are
trivial enough that the contract collapses to "ruff is green").

______________________________________________________________________

### Phase 1 — BLE001: narrow bare `except Exception`

> **BLE001 is owned by `docs/plans/2026-10-15-ble001-triage-and-refactor.md`.**
> That plan is `role: canonical` for this subject and carries the triage
> contract, the per-site rationale format, the five-word contract vocabulary
> and the `TICKET-` regression gate. This phase is retained only so the
> phase-by-phase history of the 8 rules stays in one document; **the
> checklist and the acceptance criteria live in the BLE001 plan**, which
> measures the `mahavishnu/` `# noqa: BLE001` count (720 as of 2026-11-22)
> while this plan measures the 6-package ruff finding count (BLE001 192 of
> the 450). Two baselines for one rule was the defect; the two numbers are
> now side by side in the BLE001 plan's §4.
>
> The remainder of this plan — Phases 2 through 8, covering RUF012, S110,
> DTZ001, PLW1510, ASYNC221, ASYNC230, PYI036 and DTZ005 — is unaffected and
> stays here.

**Goal:** convert 11 `except Exception:` to specific exception types, or
document an irreducible boundary handler with an inline `# noqa: BLE001`
justification per project convention
(`feedback-boundary-handlers-ble001-justification`, if present).

**Tasks:**

- For each finding, choose:
  - **(a)** Narrow to a specific type (`subprocess.CalledProcessError`,
    `httpx.HTTPError`, `KeyError`, etc.) when the call site knows what
    it catches, OR
  - **(b)** Add an inline `# noqa: BLE001 <one-line rationale>` if the
    handler is a true boundary (worker entry, top-level supervisor,
    daemon signal handler). Each rationale must reference the
    invariant: *what state would be lost if this raised?*
- Run `ruff check --select BLE001` until 0 findings.

**Exit criteria:**

- `ruff check mahavishnu/ oneiric/ session-buddy/ akosha/ crackerjack/ mcp-common/ --select BLE001`
  returns exit code 0 with no findings.
- Every `# noqa: BLE001 <reason>` includes a concrete invocation site
  identifier (function name or one-line rationale).

#### Integration Contract

- **Triggered from**: developer running `ruff check --select BLE001`
  during the Phase 1 PR pre-commit hook.
- **Returns to / updates**: no state change; the BLE001 row in the
  ruff report (`10.6 %-of-total → 0` for this rule).
- **Demonstrable by**: the command above prints `All checks passed!`.
- **Rollback signal**: `git revert <phase-1-commit>` — single commit,
  no schema changes, no observability surface touched.
- **Observability added**: none — this is a static-analysis cleanup.
- **Fulfils**: n/a — the plan declares no requirements; BLE001 cleanup is owned by `docs/plans/2026-10-15-ble001-triage-and-refactor.md` instead.

______________________________________________________________________

### Phase 2 — RUF012 (17): mutable class attributes

**Goal:** convert `Class.field: list = []` (or `dict`, `set`) to
`Class.field: list = field(default_factory=list)` from `dataclasses`,
or annotate with `ClassVar[...]` if the value is genuinely class-level.

**Tasks:**

- For each of the 17 findings, inspect whether the class is a
  `@dataclass`, a regular class, or a Pydantic model.
  - **dataclass** → use `field(default_factory=list)` (and import
    `from dataclasses import field` if missing).
  - **regular class** → wrap with `ClassVar[list[...]] = []` (and
    `from typing import ClassVar`).
  - **Pydantic model** → use `Field(default_factory=list)`.
- Verify `from __future__ import annotations` is the first non-docstring
  line of each touched file (project convention).

**Exit criteria:**

- `ruff check ... --select RUF012` returns 0.
- `pytest -m "not slow"` still green (default_factory changes can
  silently break reference identity).

#### Integration Contract

- **Triggered from**: developer running `ruff check --select RUF012`.
- **Returns to / updates**: `mahavishnu/**/models.py`,
  `session-buddy/**/models.py`, etc. (file paths to be enumerated in
  the PR description before merge).
- **Demonstrable by**: the ruff command above + `pytest tests/unit/test_*models*.py -q`.
- **Rollback signal**: `git revert <phase-2-commit>`.
- **Observability added**: none.
- **Fulfils**: n/a — the plan declares no requirements in its frontmatter; this phase clears the RUF012 mutable-class-attribute rule.

______________________________________________________________________

### Phase 3 — S110 (18): silent exception swallow

**Goal:** convert 18 `try: ... except: pass` (or `except Exception: pass`)
patterns to either:

- **(a)** a logger line (`logger.debug("…", exc_info=True)`) so the
  exception is recorded but not propagated, OR
- **(b)** an inline `# noqa: S110 <justification>` if the swallow is
  deliberate (e.g. best-effort cleanup of an optional feature).

**Tasks:**

- For each finding, decide (a) vs (b).
- When (a): use `oneiric.core.logging.get_logger(__name__)` per project
  convention (`from oneiric.core.logging import get_logger`).
- When (b): justification must explain what *behavioural* signal the
  caller relies on (typically: "subprocess is best-effort, the caller
  checks the return code explicitly").

**Exit criteria:**

- `ruff check ... --select S110` returns 0.
- No new logger calls land without matching test coverage when the
  swallowed error becomes a recoverable failure path.

#### Integration Contract

- **Triggered from**: developer running `ruff check --select S110`.
- **Returns to / updates**: `crackerjack/mcp/state.py` (the last S110
  site; the 2026-10-17 sweep covered scattered files in
  `mahavishnu/automation/`, `mahavishnu/workers/` and `oneiric/`).
- **Demonstrable by**: ruff exit 0 + `pytest -q tests/integration/test_*workers*.py`.
- **Rollback signal**: `git revert <phase-3-commit>`.
- **Observability added**: new `logger.debug(...)` lines are
  OTel-correlated via Oneiric's logging handler; visible in
  `~/.mahavishnu/logs/mcp.log` for swallowed exceptions.
- **Fulfils**: n/a — the plan declares no requirements in its frontmatter; this phase clears the S110 silent-exception-swallow rule.

______________________________________________________________________

### Phase 4 — DTZ001 (15): naive `datetime` in production

**Goal:** replace `datetime(...)` / `datetime.now()` / `datetime.utcnow()`
in production code with `datetime(..., tzinfo=UTC)` (using
`from datetime import UTC`).

**Tasks:**

- For each of 15 findings, prepend `tzinfo=UTC`.
- `datetime.utcnow()` → `datetime.now(UTC)`.
- Verify no callers downstream expect a *naive* datetime — if any do,
  fix the caller (lazily: `.replace(tzinfo=UTC)` on the receive side
  while the call site is migrated).
- All times stored to the MCP substrate (DuckDB / PG) must carry timezone.

**Exit criteria:**

- `ruff check ... --select DTZ001` returns 0.
- Round-trip property test: `datetime.now(UTC).isoformat()` parses
  back without losing the tz in the affected ingesters.

#### Integration Contract

- **Triggered from**: developer running `ruff check --select DTZ001`.
- **Returns to / updates**: `mahavishnu/ingesters/content_ingester.py`,
  `mahavishnu/ingesters/otel_ingester.py`,
  `mahavishnu/workers/capabilities/_probes.py`,
  scattered ingestion helpers.
- **Demonstrable by**: ruff exit 0 + `pytest -q tests/unit/test_ingesters_dt.py`
  (a tiny property test added in this phase pinning TZ round-trip).
- **Rollback signal**: `git revert <phase-4-commit>`.
- **Observability added**: timestamp fields in OTel spans now carry
  `tz=UTC` suffixes in the structured log lines
  (`mahavishnu.log`, `~/.mahavishnu/logs/ingester.log`).
- **Fulfils**: n/a — the plan declares no requirements in its frontmatter; this phase clears the DTZ001 naive-datetime-in-production rule.

______________________________________________________________________

### Phase 5 — PLW1510 (42): `subprocess.run(..., check=False)` pattern

**Goal:** when `subprocess.run(..., check=True)` is intended but missing,
either pass `check=True` explicitly, or use `subprocess.check_call(...)`
/ `subprocess.check_output(...)` which raise
`subprocess.CalledProcessError` automatically.

> **Investigation note**: the inventory shows **42 instances** but some
> are inside `subprocess.run(...)` whose return value is then
> inspected via `.returncode` (e.g. probe code that tolerates non-zero
> exit on purpose). For those, the fix is an inline `# noqa: PLW1510 <we intentionally read returncode>` per the boundary-handler
> convention from Phase 1.

**Tasks:**

- For each finding, classify:
  - **(a) check needed** → switch to `subprocess.check_call(...)` or
    add `check=True` and `try/except subprocess.CalledProcessError`.
  - **(b) check deliberately absent** → add `# noqa: PLW1510 <returncode-is-inspected-below>` immediately above the call.
- Standardise the message format used in `logger.exception(...)`.

**Exit criteria:**

- `ruff check ... --select PLW1510` returns 0.
- `tests/integration/test_subprocess_callers.py` (added this phase)
  exhaustively covers each rewrite to assert the new exception path.

#### Integration Contract

- **Triggered from**: developer running `ruff check --select PLW1510`.
- **Returns to / updates**: `mahavishnu/workers/capabilities/_probes.py`
  (dominant source), `mahavishnu/automation/*.py`,
  `mahavishnu/cli/*.py`.
- **Demonstrable by**: ruff exit 0 + `pytest -q tests/integration/test_subprocess_callers.py`.
- **Rollback signal**: `git revert <phase-5-commit>`.
- **Observability added**: callers now emit `subprocess.CalledProcessError`
  with explicit command + returncode in the log; previously these
  silently dropped into `.returncode` checks and never surfaced.
- **Fulfils**: n/a — the plan declares no requirements in its frontmatter; this phase clears the PLW1510 subprocess `check=False` rule.

______________________________________________________________________

### Phase 6 — ASYNC221 (69): sync calls inside async functions

**Goal:** wrap `subprocess.run`, `time.sleep`, `open().read()`, and
similar blocking calls inside `asyncio.to_thread(...)` (or replace with
their async equivalents — `asyncio.sleep`, `aiofiles`, etc.).

> **Hot-spots**: `mahavishnu/workers/capabilities/_probes.py` and
> `mahavishnu/automation/`. Each probe has 5-10 `subprocess.run`
> calls; the largest single contributor.

**Tasks:**

- For each finding, choose the lowest-friction wrapping:
  - `subprocess.run(...)` → `await asyncio.to_thread(subprocess.run, ...)`
    (or move the call to a worker pool entirely — per
    `crackerjack-compliant-code` "All I/O in the orchestration layer
    is async").
  - `time.sleep(N)` → `await asyncio.sleep(N)`.
  - `open(...).read()` → `await aiofiles.open(...).read()` or
    `await asyncio.to_thread(open(...).read)`.
- For files that contain many findings, plan to spawn a follow-up
  subagent (the `feature-dev:code-explorer` style inventory) to keep
  per-PR diffs ≤ ~400 lines.

**Exit criteria:**

- `ruff check ... --select ASYNC221` returns 0.
- `pytest -m "not slow"` green (event-loop leak regression tests in
  `tests/unit/test_async_event_loop.py` — these are sensitive to
  leftover blocking calls).

#### Integration Contract

- **Triggered from**: developer running `ruff check --select ASYNC221`.
- **Returns to / updates**: `mahavishnu/workers/capabilities/_probes.py`
  (dominant), `mahavishnu/automation/`, scattered CLI entry-points.
- **Demonstrable by**: ruff exit 0 + `pytest -q tests/unit/test_async_event_loop.py`
  - `pytest -q -m "not slow"` (must stay green — the project has the
    `asyncio_mode = "auto"` pytest config per `CLAUDE.md`).
- **Rollback signal**: `git revert <phase-6-commit>` per file-block;
  given the size of this phase, the commit may be split into 2-3
  smaller commits with independent revert safety.
- **Observability added**: wrapper call sites now show up as
  `asyncio.to_thread` OTel spans rather than blurring the event loop
  in the parent span — visible in `mahavishnu.otel.traces` dashboard.
- **Fulfils**: n/a — the plan declares no requirements in its frontmatter; this phase clears the ASYNC221 sync-call-in-async rule.

______________________________________________________________________

### Phase 7 — ASYNC230 (6) + PYI036 (2): trivial fixes

**Goal:** ASYNC230 = a blocking `open()` call inside an async function
(run it through `asyncio.to_thread` or an async file API). PYI036 =
star-args in `__aexit__`/`__exit__` annotated as `Any` instead of `object`.

**Tasks:**

- ASYNC230: move the blocking open/write off the event loop, e.g.
  `await asyncio.to_thread(_append_audit_line, ...)`.
- PYI036: annotate `__aexit__(self, *args: object)`.

**Exit criteria:**

- `ruff check ... --select ASYNC230,PYI036` returns 0.

#### Integration Contract

- **Triggered from**: developer running `ruff check --select ASYNC230,PYI036`.
- **Returns to / updates**: `akosha/api/middleware.py` (ASYNC230),
  `akosha/mcp/tools/ecosystem_skills.py` (PYI036); mahavishnu slice:
  `monitoring/backup_system.py` (ASYNC230),
  `tests/production/test_websocket_deployment.py` (ASYNC230),
  `tests/unit/test_cli_pool_spawn_dispatch.py` (PYI036).
- **Demonstrable by**: ruff exit 0.
- **Rollback signal**: `git revert <phase-7-commit>`.
- **Observability added**: none.
- **Fulfils**: n/a — the plan declares no requirements in its frontmatter; this phase clears the ASYNC230 and PYI036 rules.

______________________________________________________________________

### Phase 8 — DTZ005 (1): `datetime.now(tz=...)` correction

**Goal:** the remaining DTZ005 hit is `akosha/ingestion/worker.py`, where
the missing-timestamp default `datetime.now()` should be
`datetime.now(UTC)`. Trivial fix.

**Exit criteria:**

- `ruff check ... --select DTZ005` returns 0.

#### Integration Contract

- **Triggered from**: developer running `ruff check --select DTZ005`.
- **Returns to / updates**: `akosha/ingestion/worker.py`.
- **Demonstrable by**: ruff exit 0 + `pytest -q tests/unit/test_ingestion_worker.py`.
- **Rollback signal**: `git revert <phase-8-commit>`.
- **Observability added**: one tz flag in a logging line — negligible.
- **Fulfils**: n/a — the plan declares no requirements in its frontmatter; this phase clears the DTZ005 `datetime.now(tz=...)` rule.

______________________________________________________________________

## Cross-cutting Acceptance

After all 8 phases merge, the following command must return 0 findings:

```bash
ruff check mahavishnu/ oneiric/ session-buddy/ akosha/ crackerjack/ mcp-common/ \
  --select "BLE001,RUF012,S110,DTZ001,PLW1510,ASYNC221,ASYNC230,PYI036,DTZ005"
```

The `crackerjack run -v` gate must remain green for all 6 packages
(this plan does not add or relax any rule; the gate reads the same
`pyproject.toml` it did before).

## Required Code Changes (file paths will be enumerated per-phase)

Each phase will list its concrete files in the PR description before
merging. The pre-flight enumeration is intentionally deferred so each
PR is small and reviewable.

## Validation Matrix

| Command | Expected | Evidence |
|---------|----------|----------|
| `ruff --version` | `ruff 0.16.10` (installed; the pin is `"ruff>=0.16.0"` at `pyproject.toml:221`). There is no `requirements/` directory in this repo and no `requirements/lint-constraints.txt` — the plan's earlier reference to that file described a constraint that does not exist. | shell |
| `ruff check … --select "BLE001,RUF012,S110,DTZ001,PLW1510,ASYNC221,ASYNC230,PYI036,DTZ005"` | 0 findings | CI log |
| `ruff check … --select RUF100` | 912 findings (unchanged) | companion plan |
| `pytest -m "not slow"` | green | CI log |
| `crackerjack run -v` | gate green | CI log |
| `git log --grep='Phase [1-8]'` | 8 commits, each independently revertible | `git log` |
| `git diff --stat` on per-phase PRs | deletions-only (or near-only — whitespace churn from `--fix` is accepted) | PR description |

### Phase-specific tests (added alongside the migration)

| Phase | Rule | New test file | Test |
|---|---|---|---|
| 4 | DTZ001 | `tests/unit/test_ingesters_dt.py` | Round-trip: `datetime.now(UTC).isoformat()` parses back without losing the tz; covers the substrate column-type gate (TZ-aware `datetime` to `TIMESTAMP WITHOUT TIME ZONE` is the riskiest case — must NOT silently coerce). |
| 5 | PLW1510 | `tests/integration/test_subprocess_callers.py` | For each rewrite, `assert_called_with` on the new `subprocess.check_call` / `check=True` form. |
| 6 | ASYNC221 | `tests/unit/test_async_event_loop.py` | Assert no leftover blocking calls (`asyncio_mode = "auto"` per `CLAUDE.md` is sensitive). |

## Risks

| Risk | Likelihood | Mitigation |
|------|------------|------------|
| ASYNC221 phase too large (>1000-line PR) | High | Split into 2-3 commits per hot-spot; subagent inventory first |
| PLW1510 re-classification churn | Med | Phase 5 lays down the (a)/(b) rubric; reuse from Phase 1 |
| `# noqa` justifications rot on future readers | Med | Convention block in `docs/decisions/noqa-justification-rules.md` (deferred) |
| Deterministic-derivation tests for DTZ round-trip missing | Low | Phase 4 lands the tests alongside the migration |

## References

- `docs/plans/2026-07-29-ruff-cleanup-waves.md` — predecessor; to be
  moved to `docs/plans/.archive/` on Phase-1 merge of this plan
  (status will become `complete`).
- `docs/plans/2026-09-26-pyscn-complexity-reduction.md` (draft) —
  complementary complexity work. Do not bundle.
- `docs/plans/2026-10-12-ulid-surface-elimination.md` (uncommitted, in
  working tree) — introduced some of the PLW1510/ASYNC221 regressions
  this plan now retires. Land ULID-elimination *first* so this plan's
  baseline matches its post-merge state.
- `docs/plans/2026-10-12-stale-noqa-cleanup.md` — companion plan
  for the 912 RUF100 markers. Do not bundle (separate PR, separate
  commit, separate review surface).
- `CLAUDE.md` § Crackerjack-Compliant Code — the rule conventions
  (use of `from __future__ import annotations`, Oneiric logger,
  per-phase rollback precedence).
