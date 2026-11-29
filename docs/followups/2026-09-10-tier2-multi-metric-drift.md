---
status: active
role: canonical
date: 2026-09-10
last_reviewed: 2026-10-28
superseded_by:
blocks_on: []
kind: followup
origin_plan: docs/plans/.archive/2026-09-10-bodai-math-initiatives-tier1.md
topic: tier2-multi-metric-drift
---

# Tier 2 Follow-up: Multi-Metric Drift Detection

**Created**: 2026-09-10
**Status**: Active — **deferred work, NOT a defect**
**Originating plan**: \[`docs/plans/.archive/2026-09-10-bodai-math-initiatives-tier1.md`\] (Tier 1 Phase 9 — operational follow-on trigger)

## Why deferred

Phase 6's change-point detector is single-metric by design — one
`target_metric` is monitored at a time (default `pool_queue_depth`).
This is the right v1 cut: it reuses Phase 2's per-pool arrival
instrumentation and the cost model is bounded.

The gap: operators will hit the single-metric wall within weeks of
Phase 8 promotion. Different incident classes trigger on different
metrics (latency p99 vs error rate vs queue depth), and switching
`changepoint.target_metric` per-incident means re-warming the
detector each time.

## Re-evaluation trigger (machine-checked)

`scripts/feature_eligibility.py` checks:

```
multi_metric_drift: state=<below|above|unknown>
    threshold: >= 3 distinct metrics requested by operators in 30-day window
```

The distinct-metric count is read from
`~/.mahavishnu/metric_requests.json` (a JSON-lines file written by
the `discover_tools` flow when an operator queries for a metric).
The 30-day window guards against false positives from a one-off
investigation.

> **Corrected 2026-11-28 — the trigger is not on a schedule.** The
> `Makefile:18` comment claims the check is "Wired into monthly CI",
> but the recipe (`Makefile:19-21`) is a bare
> `uv run python scripts/feature_eligibility.py` and the repository has
> **no CI at all** (`.github/` holds only `FUNDING.yml`; there is no
> `workflows/` directory, no `.gitlab-ci.yml`, no `.circleci/`, no
> `.buildkite/`, no `azure-pipelines.yml`). Nothing runs this check
> monthly, so the trigger is only evaluated when an operator runs
> `make tier2-eligibility` by hand. See
> `docs/feature-tracking/2026-09-10-tier2-math-deferred.md` § "Next
> action".

## Activation criteria for the Tier 2 plan

When the trigger fires, open `docs/plans/YYYY-MM-DD-tier2-multi-metric-drift.md` with:

1. **Volume**: confirm `>= 3` distinct metrics in the 30-day
   request log. The Tier 1 design point — "single-metric is right
   v1" — has been operationally superseded.
2. **Cost model**: extending the CUSUM/PH detector to N metrics is
   O(N) memory and O(1) compute per tick at canonical settings;
   the cost is bounded.
3. **Config schema**: extend `changepoint:` block to a list of
   `target_metrics: [{name, slack, threshold}, ...]` instead of a
   single `target_metric`.
4. **Rollback path**: operators can fall back to a single metric by
   collapsing the list to one entry; no state migration needed.
5. **Test coverage**: extend
   `tests/integration/observability/test_changepoint_detection.py`
   to drive 2-3 metrics concurrently and assert independent
   detection.

## Out-of-scope for this followup

- This file does NOT draft the Tier 2 plan; it documents the trigger
  and the activation criteria.
- The single-metric Tier 1 detector is NOT replaced — multi-metric
  is additive.

## Related

- Tier 1 plan Phase 6 single-metric gate:
  \[`docs/plans/.archive/2026-09-10-bodai-math-initiatives-tier1.md`\] §6 Phase 6
- Tier 1 v3.1 changelog (this trigger added):
  \[`docs/plans/.archive/2026-09-10-bodai-math-initiatives-tier1.md`\] top of file
- Eligibility script: [`scripts/feature_eligibility.py`](../../scripts/feature_eligibility.py)
- Feature tracking: [`docs/feature-tracking/2026-09-10-tier2-math-deferred.md`](../feature-tracking/2026-09-10-tier2-math-deferred.md)
