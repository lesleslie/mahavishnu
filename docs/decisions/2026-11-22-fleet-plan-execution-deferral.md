---
status: complete
role: canonical
kind: decision
date: 2026-11-22
last_reviewed: 2026-11-29
topic: plan-execution-deferral
title: "Fleet plan execution stays deferred until the green baseline is genuinely green, measured sequentially"
---

## Context

The fleet-standardisation spine (`docs/plans/2026-11-19-fleet-standardisation.md`)
and the memory-retrieval plan that blocks on it
(`docs/plans/2026-11-20-fleet-memory-retrieval-quality.md`) are the largest
open plans in the fleet. Both are `draft` and neither has started.

On 2026-11-20 the operator decided to publish a patch baseline before
starting the breaking fleet embedding plan: independent test and
documentation drift gets repaired first; plan-dependent width, model and
chain documentation waits for the later minor release so it is not rewritten
twice. The baseline target is **genuinely green per repository, measured
sequentially** rather than through parallel runs that manufacture
load-related failures.

That decision lived only in Bodai's memory. Nothing in the repository
recorded it, so no session reading the repo could see that the spine was
deferred, nor why, nor what would lift it.

## Decision rule

1. **The fleet-standardisation spine and everything that blocks on it stay
   deferred** until the green baseline is measured green. This covers
   `docs/plans/2026-11-19-fleet-standardisation.md` and
   `docs/plans/2026-11-20-fleet-memory-retrieval-quality.md`.

2. **"Green" means a sequential per-repository run with zero failures and
   zero errors.** Concurrent per-repository suites manufacture false
   failures — an MCP startup exceeding a test's own subprocess timeout
   reads as a failure under load and passes when re-run alone — and a
   suite can be OOM-killed mid-run. A baseline measured under concurrency
   is not a baseline.

3. **The work that repairs the baseline is not deferred.** Repairing
   independent test and documentation drift is exactly what the deferral
   was made to enable. See `docs/plans/2026-11-22-fleet-green-baseline-repair.md`.

4. **The deferral lifts when, and only when, the baseline is green.** The
   person lifting it records the measurement — per repository, sequential,
   with the commit the tree was at — in this file, and flips `status` to
   `complete`.

## Current state — the precondition was never met

As of 2026-11-22 the precondition was **not** met, and it was still not
met when the deferral was lifted on 2026-11-29. These are the
measurements the lift was taken against — the ones in
`docs/plans/2026-11-22-fleet-green-baseline-repair.md` §4:

| Repo | Result | Warnings |
|---|---|---|
| mcp-common | 2041 passed, 20 skipped | 1421 |
| crackerjack | 11772 passed, 127 skipped | 128 |
| oneiric | **1 failed**, 4759 passed, 16 skipped | 69 |
| akosha | **1 failed**, 3383 passed, 10 skipped | 123 |
| mahavishnu | **17 failed, 2 errors**, 20062 passed, 103 skipped | 431 |
| session-buddy | measured separately; many failures | measured separately |

**A fleet-wide patch release is not a green baseline.** All six
repositories took a patch release on 2026-11-21 (oneiric 0.39.1,
mcp-common 0.37.1, crackerjack 0.96.1, session-buddy 0.39.1, akosha
0.28.1/0.28.2, mahavishnu 0.40.1, then 0.40.2 on 11-22), and the local
versions match the published ones. That satisfies a release-ordering
concern, not this one. The condition that matters is the test-suite
measurement above, and it is not green.

## Lifted — 2026-11-29

**This deferral is lifted, by operator decision rather than by a green
measurement.** The operator reviewed the outstanding failures and decided
they are acceptable, and the fleet-standardisation spine
(`docs/plans/2026-11-19-fleet-standardisation.md`) is promoted from
`draft` to `active`, with its `blocks_on` emptied.

That waives rule 4's condition — "the deferral lifts when, and only when,
the baseline is green" — so the record has to say so plainly rather than
imply a green baseline that does not exist. The measurement at the time of
the lift is the one in **Current state** above, and it is still not green:
mahavishnu 17 failed and 2 errors, oneiric 1, akosha 1, session-buddy
many. Nothing in this file claims otherwise.

| Repo | Result at lift (2026-11-22 measurement) |
|---|---|
| mcp-common | 2041 passed, 20 skipped |
| crackerjack | 11772 passed, 127 skipped |
| oneiric | 1 failed, 4759 passed, 16 skipped |
| akosha | 1 failed, 3383 passed, 10 skipped |
| mahavishnu | 17 failed, 2 errors, 20062 passed, 103 skipped |
| session-buddy | measured separately; many failures |

What the lift does **not** change:

- `docs/plans/2026-11-22-fleet-green-baseline-repair.md` stays `active`
  and keeps repairing the independent drift. It no longer blocks the
  spine; the spine does not block it.
- The deferral was never about the spine's technical content, which the
  2026-11-22 review found accurate. It was about *ordering*: publish a
  green baseline first so the breaking embedding work is not confounded
  by unrelated failures. The operator has accepted that confounding.
- `docs/plans/2026-11-20-fleet-memory-retrieval-quality.md` still
  `blocks_on` the spine and starts when the spine does. *(Pre-activation
  state; see the 2026-12-21 update below.)*

## Consequences

- The spine's `last_reviewed` (2026-11-19) is stale relative to ten
  substantive commits on 2026-11-20 that settled the fleet width at 1024,
  switched the model to `text-embedding-3-large`, and added the rerank
  stage. The plan's own technical content is accurate; only its review
  date and its silence about the deferral were wrong.
- The spine declares no `blocks_on:` entry, so the dependency was invisible
  to the machine-readable layer. This decision is the record.
- `docs/plans/2026-11-20-fleet-memory-retrieval-quality.md` declares
  `blocks_on: docs/plans/2026-11-19-fleet-standardisation.md`, which is
  consistent with this rule, even though that plan's own Phase 1 describes
  itself as running in parallel with the spine. That internal tension is
  recorded in the spine's sibling and is worth resolving separately; it
  does not lift this deferral.

**2026-12-21 update.** The operator activated
`docs/plans/2026-11-20-fleet-memory-retrieval-quality.md` on 2026-12-21 and
approved Phase 1 parallel sequencing. Its frontmatter `blocks_on` is now
empty; the historical deferral record above still explains the 2026-11-29
lift that preceded this activation.

## References

- `docs/plans/2026-11-22-fleet-green-baseline-repair.md` — the repair plan
- `docs/plans/2026-11-19-fleet-standardisation.md` — the deferred spine
- `docs/plans/2026-11-20-fleet-memory-retrieval-quality.md` — the dependent plan
- `docs/decisions/2026-10-18-archive-completed-plans.md` — sibling release-ordering policy
