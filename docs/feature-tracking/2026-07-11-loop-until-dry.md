---
name: loop-until-dry
status: wired
date: 2026-07-11
last_reviewed: 2026-11-22
owner: mahavishnu core
role: canonical
plan: docs/plans/.archive/2026-07-11-ultracode-integration-wiring.md
scope: "Shipped and wired. The archived source plan is retained for history only; no open plan owns this feature."
---

# Feature: loop-until-dry

**Owner:** mahavishnu core
**Created:** 2026-07-11
**Last updated:** 2026-11-22
**Repo(s):** ~/Projects/mahavishnu

> **Corrected 2026-11-22.** This entry said "Built: no", "Wired: no" and
> "implementation pending Phase 2 of `docs/plans/2026-07-11-ultracode-integration-wiring.md`".
> All three were stale: the feature shipped and is wired.
> `mahavishnu/core/loop_helpers.py` exists and exports
> `detect_until_dry` (`:98`); `mahavishnu/mcp/tools/clone_tools.py:303` calls
> it via the local `_detect_until_dry` wrapper. The source plan was archived
> on 2026-07-11's cluster consolidation (`fe13b23e9`), which is what made the
> "pending Phase 2" pointer look live — the pointer named a phase of a plan
> that had already moved to `.archive/`.

## State — pick one

- [ ] **built** (code merged, no callers wired)
- [x] **wired** (entry-point exists; integration contract executed end-to-end)
- [ ] **adopted** (in active use by ≥1 user/workflow/agent)

## Wiring checklist

- [ ] Entry point registered (CLI command / MCP tool / FastAPI route / handler)
- [ ] Trigger path identified (who calls this, and from where)
- [ ] Returns / state updates land in expected destination
- [ ] End-to-end smoke check documented (one command that proves it works)
- [ ] Observability hook in place (log/metric/trace)
- [ ] Rollback signal defined

## Built (yes/no)

yes — `mahavishnu/core/loop_helpers.py` exports `detect_until_dry` (`:98`)

## Wired (yes/no)

yes — `mahavishnu/mcp/tools/clone_tools.py:303` calls it via
`_detect_until_dry`; `mahavishnu/mcp/tools/git_analytics.py:301` calls it via
`_run_detect_until_dry`

## Trigger path

`mcp__mahavishnu__mahavishnu_clone_detect_ecosystem(detect_until_dry=True, ..., max_iterations=5)` (line 29 in `clone_tools.py`) and `mcp__mahavishnu__mahavishnu_get_cross_project_patterns(detect_until_dry=True, ..., max_iterations=5)`. Default is `detect_until_dry=False`; opt-in only.

## Integration point

New `mahavishnu/core/loop_helpers.py` exporting `detect_until_dry(scan_fn, k_empty_rounds, max_iterations, dedup_key)`. Wraps `PatternDetector.analyze_tasks` and the underlying scanner for the two MCP tools. The helper is testable independently of the stubbed scan functions.

## End-to-end check

`pytest tests/unit/test_loop_helpers.py::test_detect_until_dry_stops_after_k_empty -v` — a mock scanner that returns `[1]` first round, `[]` twice — wrapper returns after 3 iterations with `stopped_reason == "converged"`.

Plus integration: `mahavishnu mcp call clone_detect_ecosystem detect_until_dry=true max_iterations=3` returns a response with `run_metadata.iterations == 3` and `stopped_reason == "max_iterations"` on a synthetic non-converging scan.

## Blocker

None — resolved 2026-11-22. The implementation this entry was waiting for
landed; the entry was simply never updated.

## Next action

**Adoption trigger (the `wired` → `adopted` criterion)**: this entry
moves to `adopted` when at least one production caller invokes
`mahavishnu_clone_detect_ecosystem` or
`mahavishnu_get_cross_project_patterns` with `detect_until_dry=True`.
The flag is opt-in — `detect_until_dry: bool = False` at
`mahavishnu/mcp/tools/clone_tools.py:244` and
`mahavishnu/mcp/tools/git_analytics.py:202` — so the path is reachable
but is not exercised unless a caller asks for it.

Owner: mahavishnu core. Target: 2026-12-12 — record the first
production invocation of the opt-in flag and flip this entry to
`adopted`.

The previous next action ("Execute Phase 2, Tasks 2.1–2.4 of the source
plan", target 2026-07-25) was stale: the source plan
(`docs/plans/.archive/2026-07-11-ultracode-integration-wiring.md`) is
`status: shipped`, and Phase 2 shipped with it.

## Related

- Plan: `docs/plans/2026-07-11-ultracode-integration-wiring.md` (Phase 2)
- Parking lot: `docs/feature-tracking/2026-07-11-ultracode-tier2-parking-lot.md` (entry 2.4 — adapter race — is conceptually adjacent)
- `mahavishnu/core/pattern_detection.py::PatternDetector.analyze_tasks` (the wrapped implementation)

## Session-Buddy

- Reflection ID: <to be filled>
- Saved at: <ISO timestamp>
