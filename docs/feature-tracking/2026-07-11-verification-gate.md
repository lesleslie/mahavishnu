---
name: verification-gate
status: wired
date: 2026-07-11
last_reviewed: 2026-11-22
owner: mahavishnu core
role: canonical
plan: docs/plans/.archive/2026-07-11-ultracode-integration-wiring.md
scope: "Shipped and wired. The archived source plan is retained for history only; no open plan owns this feature."
---

# Feature: verification-gate

**Owner:** mahavishnu core
**Created:** 2026-07-11
**Last updated:** 2026-11-22
**Repo(s):** ~/Projects/mahavishnu

> **Corrected 2026-11-22.** This entry said "Built: no", "Wired: no" and
> "implementation pending Phase 1 of `docs/plans/2026-07-11-ultracode-integration-wiring.md`".
> All three were stale: the feature shipped and is wired.
> `mahavishnu/core/verification.py` exists and exports `verify_proposal`
> (alongside `RefuterStrategy` at `:146` and `VerificationResult`); the gate
> runs at entry to **both** methods this entry named —
> `mahavishnu/mcp/tools/clone_tools.py:185` and
> `mahavishnu/mcp/tools/self_improvement_tools.py:576` — before the job id is
> generated, exactly as specified. The source plan was archived on the
> 2026-07-11 cluster consolidation (`fe13b23e9`), which is what made the
> "pending Phase 1" pointer look live.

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

yes — `mahavishnu/core/verification.py` exports `verify_proposal`,
`RefuterStrategy` (`:146`), `RefuterVerdict` and `VerificationResult`

## Wired (yes/no)

yes — `mahavishnu/mcp/tools/clone_tools.py:185` and
`mahavishnu/mcp/tools/self_improvement_tools.py:576` both call
`await verify_proposal(proposal)` at entry, before the job id is generated

## Trigger path

`mcp__mahavishnu__mahavishnu_clone_refactor_group(cluster_id=...)` (line 60 in `clone_tools.py`) and `mcp__mahavishnu__mahavishnu_self_improvement_generate(fingerprint=...)` (line 463 in `self_improvement_tools.py`). Verification runs at entry to both methods, before the job-id is generated.

## Integration point

New `mahavishnu/core/verification.py` exporting `RefuterStrategy`, `RefuterVerdict`, `VerificationResult`, and `verify_proposal`. New durable key-value prefix `verification/{proposal_id}/`. The MCP response dict gains a `verification` field with the serialized result.

## End-to-end check

`pytest tests/unit/test_verification.py::test_three_refuters_disagree_on_bad_proposal -v` — feeds a known-bad proposal through `verify_proposal` and confirms at least one refuter returns `verdict == "reject"`.

Plus integration: `mahavishnu mcp call clone_refactor_group cluster_id=test-cluster` returns a dict with `"verification": {"consensus": "...", "verdicts": [...]}`.

## Blocker

None — resolved 2026-11-22. The implementation this entry was waiting for
landed; the entry was simply never updated.

## Next action

**Adoption trigger (the `wired` → `adopted` criterion)**: this entry
moves to `adopted` when the gate has been exercised on live
`clone_refactor_group` / `self_improvement_generate` traffic and the
resulting `VerificationResult` has been acted on in production. The
gate is unconditional on that path today —
`mahavishnu/mcp/tools/clone_tools.py:185` and
`mahavishnu/mcp/tools/self_improvement_tools.py:576` both call
`await verify_proposal(proposal)` before the job id is generated — so
the remaining evidence is a production run, not more code.

Owner: mahavishnu core. Target: 2026-12-12 — capture one production
verification decision and flip this entry to `adopted`.

The previous next action ("Execute Phase 1, Tasks 1.1–1.6 of the source
plan", target 2026-07-18) was stale: the source plan
(`docs/plans/.archive/2026-07-11-ultracode-integration-wiring.md`) is
`status: shipped`, and Phase 1 shipped with it.

## Related

- Plan: `docs/plans/2026-07-11-ultracode-integration-wiring.md` (Phase 1)
- Parking lot: `docs/feature-tracking/2026-07-11-ultracode-tier2-parking-lot.md`
- ADR M-NEW-5: cross-repo extractions are PROPOSE_APPROVE
- ADR-014: caller-side authorization for pool selection

## Session-Buddy

- Reflection ID: <to be filled>
- Saved at: <ISO timestamp>
