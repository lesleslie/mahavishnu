---
status: adopted
role: canonical
date: 2026-09-10
last_reviewed: 2026-09-10
superseded_by:
topic: plan-index-metadata
---

# Feature: Plan Index MCP-canonical metadata layer

Status: **adopted**

## What this tracks

The lifecycle of the plan_index MCP-canonical layer per
`docs/feature-tracking/plan-index-metadata.md`.

## State transitions

- **built** (this file) — code shipped, integration tests pass, but
  not yet deployed to production instances.
- **wired** — registered with the MCP server, available in FULL
  profile, smoke tests green.
- **adopted** — bodai-status / mahavishnu-status skills migrated;
  step 8 of the migration plan may execute.

## State — pick one

- [ ] **built** (code merged, no callers wired)
- [ ] **wired** (entry-point exists; integration contract executed end-to-end)
- [x] **adopted** (in active use by ≥1 user/workflow/agent)

`adopted` is the state this entry records — the frontmatter `status:` is
`adopted`, the Body says "Status: **adopted**", and the Blocker below
says "None at the adoption gate". `built` and `wired` are earlier
milestones on the way to it, not co-equal states; `built` and `wired`
were unticked here because ticking more than one of the three breaks
the state machine in `docs/decisions/wire-up-contract.md` § 4.

## Built (yes/no)

yes — `mahavishnu/plan_index/` ships `record.py`, `store.py`, `rebuild.py`,
`render.py`, `writer.py`, `health.py` with unit coverage under
`tests/unit/plan_index/`.

## Wired (yes/no)

yes — the MCP tools exposing the MCP-canonical index are registered
in the FULL profile; smoke tests green; `docs/plans/PLAN_INDEX.md` is
produced by `mahavishnu/plan_index/render.py` from the durable key-value records.

## Trigger path

`PlanIndexRebuilder` (`mahavishnu.plan_index.rebuild`) scans the
filesystem and upserts through `PlanIndexStore`
(`mahavishnu.plan_index.store`); `mahavishnu.plan_index.render.render`
turns the stored records back into `docs/plans/PLAN_INDEX.md`.

## Integration point

Durable key-value namespace `plan_index/*` (primary + status/topic secondary
indexes, 24h TTL) and the rendered artifact at `docs/plans/PLAN_INDEX.md`.

## End-to-end check

```bash
python scripts/audit_plan_index.py --repo-root .
```

Exits 0 when `PLAN_INDEX.md`, the filesystem, and — when
`--mcp-records` is supplied — the durable key-value records agree.

## Drift detection

`scripts/audit_plan_index.py` performs the three-way consistency check.
Failures:

1. a path in `PLAN_INDEX.md` with no file on disk;
2. a frontmatter-bearing `.md` file missing from `PLAN_INDEX.md`;
3. a durable key-value record missing from `PLAN_INDEX.md`.

Indexed paths with no durable key-value record are reported as a warning, not a
failure — records carry a 24h TTL and the rendered artifact is allowed
to lag an expiry.

## Blocker

None at the adoption gate. Step 8 (full decommission of the legacy
filesystem-scanned index) is gated by `scripts/check_step8_ready.py`
and remains conditional on the cut-over + 14 day grace period.

## Next action

Step 8 (legacy index decommission) — gated by `scripts/check_step8_ready.py`,
which returns `ready: yes` only after cut-over + 14d grace AND this file's
status is `adopted`.

## Step 8 gate

`scripts/check_step8_ready.py` prints `ready: yes` only when the cut-over
date plus 14 days has passed (and, when supplied, the jot sub-plan 3 ship
date plus 14 days) *and* this file's `status` is `adopted`.

> **Corrected 2026-11-28 — the gate points at a file that does not
> exist.** `scripts/check_step8_ready.py:107` defaults `--feature-tracking`
> to `docs/feature-tracking/plan-index-mcp.md`, which exists nowhere in the
> repo. Run with the default arguments the script therefore always reports
> "feature-tracking docs/feature-tracking/plan-index-mcp.md status != adopted"
> and prints `ready: no` — the gate can never pass, no matter what this
> file's status is. The check must be pointed at this tracker:
>
> ```bash
> python scripts/check_step8_ready.py \
>   --feature-tracking docs/feature-tracking/plan-index-metadata.md
> ```
>
> With that argument the remaining blocker is only the cut-over date
> ("cutover date unknown (set --cutover-date or PLAN_INDEX_CUTOVER_DATE)"),
> which is an operator input, not a documentation defect. Fixing the
> script's default is a change to `scripts/check_step8_ready.py`, outside
> this tracker's scope.

## Related

- Plan: `docs/feature-tracking/plan-index-metadata.md`
- Audit evidence: `scripts/audit_plan_index.py`
- Gate: `scripts/check_step8_ready.py`
