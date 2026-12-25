---
status: complete
role: implementation
kind: plan
date: 2026-11-22
last_reviewed: 2026-12-25
superseded_by:
blocks_on: []
authorization: authorized
topic: convergence-control-plane
related_plans:
  - docs/plans/2026-11-07-mcp-tool-disambiguation.md
requirements:
  # REQ-XSTAMP-001 is deliberately NOT declared yet, and this frontmatter is a
  # deliberate SUBSET of §4.5, which lists four requirement ids.
  #
  # REQ-XSTAMP-001 is this plan's Phase 1 goal — every requirement declared
  # with implementation_repo carries a marker in the named repo. Its condition
  # is global, not scoped to this plan's original ten ids: on 2026-12-24 the
  # audit's global unstamped_count was 28, all from other active plans
  # (REQ-FLEETSTD, REQ-FLEETMEM, REQ-FLEETPY315, REQ-HOSTINT, REQ-PYAI and
  # peers), so the requirement is still false and cannot be honestly stamped.
  # Per §4.4 and §8, a marker that asserts nothing is worse than the gap it
  # fixes. See §4.6 for the reconciliation.
  #
  # The declaration is withheld, and it must be RE-ADDED IN THE SAME CHANGE
  # as the marker that implements it. Both couplings are load-bearing:
  #   - a marker for REQ-XSTAMP-001 in a LOCAL .py file with no declaration
  #     is a PHANTOM (referenced, never declared) and takes the audit's exit
  #     code to 1 — the marker and the re-declaration land together, or not
  #     at all;
  #   - a marker in a SIBLING repo is invisible to the audit unless the
  #     declaration names that repo in implementation_repo, because the
  #     external scan only looks for ids that declare one.
  # The requirement stays in the body (§4.5, Phase 1 task 5).
  - id: REQ-XSTAMP-002
    title: "A process-shaped requirement names an anchor the audit can actually check"
  - id: REQ-XSTAMP-003
    title: "The requirements audit distinguishes a missing clone from a missing marker"
  - id: REQ-XSTAMP-004
    title: "The stamping convention is written down in the fleet's contract"
title: "Cross-repo requirement stamping — reconcile declared requirements against sibling evidence"
---

# Cross-repo requirement stamping

## 1. Outcome

Every requirement this repo declares against a sibling repo carries a
marker in that repo, so the audit can confirm it. The requirements that
cannot carry a marker say so honestly, in a form the audit can check.

> **Reconciled 2026-12-24.** The original ten-id premise is stale. Two of the
> ten were stamped on 2026-12-23 (`REQ-MCPTD-004`, `REQ-MCPTD-006`), eight
> were found to be historical declarations in `.archive/` shipped plans and
> are not stamped under this plan (Option A), and the audit's global
> `unstamped_count` is 28 from other active plans. See §4.6 for the evidence
> and the decisions this reconciliation records.

> **Operator decision 2026-12-24.** Authorization granted
> (`authorization: authorized`). The eight historical ids stay under Option A
> (not stamped; no sibling commits). Phase 3's gate uses a **baseline**: the
> 28 unstamped declarations measured 2026-12-24 are the snapshot, and the
> gate fails only when the count rises above it. `REQ-XSTAMP-001` stays
> withheld while the global condition is false.

## 2. Goals

1. Close the original 10-requirement gap between "declared here,
   implemented there" and "confirmed there" — **reconciled 2026-12-24**:
   two are stamped, eight are historical under Option A (§4.6).
2. Stop the audit from reporting two different conditions under one
   label.
3. Write the convention down, so the next declaration follows it.
4. Reconcile this plan with the current evidence and record why the
   global gate is deferred (§4.6).

## 3. Non-Goals

- Changing the requirement-ID grammar. The namespaced form
  (`REQ-<NAMESPACE>-<NNN>`) works and is not what is broken.
- Moving requirements between repos. A requirement belongs in the repo
  that *declares* it; `implementation_repo` says where the code lives.
- Restructuring the fleet's plan set.
- Stamping a requirement whose only declaration is in an untracked
  `.archive/` plan, or declaring one in an active plan solely so a sibling
  marker becomes auditable, without an operator decision (Option B, §4.6).

## 4. Current Findings

### 4.1 Eleven requirements are declared here and confirmed nowhere (2026-11-22 baseline)

`scripts/audit_requirements.py` reported 11 requirements in a bucket
headed *"Unverified External Requirements (sibling repo not available)"*.

**The heading was wrong.** All six repos those requirements name are
cloned on this machine: `session-buddy`, `mcp-common`, `akosha`,
`oneiric`, `crackerjack`, and `bodai`. The condition was never "the
clone is missing" — it was "the clone is there and does not carry the
requirement id".

The audit's own code said so, in a comment nobody read:

> `implementation_repo` is the operator's assertion that the
> implementation lives in a sibling repo. The audit confirms it when it
> finds a marker there; a missing marker is a missing MARKER, not a
> missing implementation.

Two different conditions shared one bucket and one label, so the report
pointed at the wrong fix for every entry in it. The bucket is now split
(`REQ-XSTAMP-003`, shipped with this plan): **`unverified`** is "the named
clone is missing" and **`unstamped`** is "the clone is present and does
not carry the id". Measured on 2026-11-22 after the split:
**unverified 0, unstamped 11** for this plan's scope — and **10** after
`REQ-GREENBASE-002` was re-anchored (see §4.4). Those counts were never the
global baseline; see §4.6 for the 2026-12-24 measurement.

### 4.2 The convention already exists, and it works

The fleet stamps a requirement in the implementing repo with a comment
carrying the id:

```python
# req: REQ-GREENBASE-004 — the deprecation sentinel and the
mcp_common/config/base.py:25
```

Live examples across two sibling repos:

| Requirement | Stamped in | Site |
|---|---|---|
| `REQ-GREENBASE-003` | mcp-common, crackerjack | `mcp-common/tests/cli/test_cli_factory.py:29`, `crackerjack/tests/test_mcp_workflow_executor.py:28` |
| `REQ-GREENBASE-004` | mcp-common | `mcp_common/config/base.py:25` |
| `REQ-GREENBASE-005` | mcp-common, crackerjack | `mcp_common/websocket/auth.py:24` |
| `REQ-MCPTD-001` | crackerjack | confirmed external-and-verified |
| `REQ-MCPTD-004` | mcp-common | stamped 2026-12-23 (commit `9275ddc`) — `mcp_common/baseline_tools.py:209`, `mcp_common/health/__init__.py:747`, `tests/test_tool_registration_overlap.py:29` |
| `REQ-MCPTD-006` | akosha | stamped 2026-12-23 (commit `9307c8d`) — `akosha/mcp/tools/akosha_tools.py:713,1125` |

So the mechanism is not broken and the convention is not new. At the
2026-11-22 baseline **the 11 requirements simply never followed it.**
Three of the four stamped requirements came from
`docs/plans/2026-11-22-fleet-green-baseline-repair.md` — the plan that
wrote the convention — and its own `REQ-GREENBASE-002` did not follow
it. That is the shape of the gap: the convention was applied to the
requirements with an obvious code site and skipped on the one without.
`REQ-MCPTD-004` and `REQ-MCPTD-006` have since been stamped (§4.6).

### 4.3 Ten of the eleven have a code site

**Reconciled 2026-12-24:** only `REQ-MCPTD-004` and `REQ-MCPTD-006` were
stamped under this plan. The eight `REQ-TASKLINK-*` / `REQ-FLEETHOOK-*` ids
are historical under Option A (§4.6).

| Requirement | Named repo | Code-shaped? |
|---|---|---|
| `REQ-TASKLINK-002` | session-buddy | yes — `tasks_link_workflow` |
| `REQ-TASKLINK-003` | session-buddy | yes — the link's provenance record |
| `REQ-TASKLINK-004` | session-buddy | yes — the `workflow_id` validator |
| `REQ-TASKLINK-005` | session-buddy | yes — the server-set field boundary |
| `REQ-MCPTD-004` | mcp-common | yes — `baseline_tools.py` vs `health/__init__.py` |
| `REQ-MCPTD-006` | akosha | yes — the component-scoped naming |
| `REQ-FLEETHOOK-001` | session-buddy | yes — the session-start announcement |
| `REQ-FLEETHOOK-004` | bodai | yes — the hook-surface registry |
| `REQ-FLEETHOOK-005` | session-buddy | yes — the lifecycle hooks |
| `REQ-FLEETHOOK-006` | session-buddy | yes — the memory-health tools |
| **`REQ-GREENBASE-002`** | **mahavishnu (anchor)** | **no — it is a process rule** — **resolved, see §4.4** |

`REQ-TASKLINK-004` is the sharpest case. The requirement says
"`workflow_id` is validated against the fleet's canonical pattern" — that
is a single validator function in session-buddy, and a `# req:` comment
on it settles the question permanently.

### 4.4 One requirement is a process rule and cannot be stamped

`REQ-GREENBASE-002` — *"The green baseline is measured one repo at a time,
never concurrently across repos."*

There is no line of code that implements "one repo at a time". The
implementation is a **runbook**: `docs/plans/2026-11-22-fleet-green-baseline-repair.md`
Phase 1, which says to run each repo's suite sequentially, and the fleet
memory `feedback-fleet-suites-must-run-sequentially.md`, which records
the failure mode that motivated it (concurrent per-repo suites cause
load-induced false failures and can get a suite OOM-killed mid-run).

Asking five repos to carry a `# req: REQ-GREENBASE-002` comment would
make the audit green and the requirement unverifiable. That is worse than
the gap it fixes: a marker asserts "this code implements the
requirement", and no code does.

> **Resolved 2026-11-22; anchor confirmed 2026-12-24.** `REQ-GREENBASE-002`'s
> declaration in `docs/plans/2026-11-22-fleet-green-baseline-repair.md`
> names `implementation_repo: mahavishnu` and `anchor: scripts/fleet_baseline_verify.py` — the runner that enforces one suite at
> a time with an exclusive whole-run lock, carrying `# Implements: REQ-GREENBASE-002`. No sibling repo carries a marker, by design: those
> repos are the rule's subject, not its implementation. The existing audit
> confirms the marker because the anchor is a scanned `.py` source file in
> the named implementation repo; it does not parse the `anchor` field itself.
> `tests/unit/test_requirements_traceability.py` pins the declaration, the
> anchor path, and the lock (REQ-XSTAMP-002).
>
> The consequence for this plan: **Phase 2 is done.** Phase 4 is also done;
> Phase 1 is closed by reconciliation (§4.6); Phase 3 is deferred.

## 4.5 Requirements

- **REQ-XSTAMP-001** — Every requirement declared with
  `implementation_repo` carries a marker in the named repo.
- **REQ-XSTAMP-002** — A process-shaped requirement names an anchor the
  audit can actually check.
- **REQ-XSTAMP-003** — The requirements audit distinguishes a missing
  clone from a missing marker.
- **REQ-XSTAMP-004** — The stamping convention is written down in the
  fleet's contract.

`REQ-XSTAMP-001` remains undeclared in frontmatter (see the frontmatter
comment): its condition is global and currently false, with 28 unstamped
declarations from other active plans.

### 4.6 Reconciliation to current evidence (2026-12-24)

Reviews found this plan NOT-READY for blind stamping of the original ten ids
and recommended a local-only reconciliation slice (Option A). The evidence,
measured 2026-12-24:

- **Phase 2 is done.** `REQ-GREENBASE-002` declares `implementation_repo: mahavishnu` and `anchor: scripts/fleet_baseline_verify.py` in
  `docs/plans/2026-11-22-fleet-green-baseline-repair.md`; the anchor carries
  the id, so the existing audit confirms the marker against
  `implementation_repo`. The audit does not parse `anchor` itself;
  `tests/unit/test_requirements_traceability.py` pins the declaration, the
  anchor path, and the lock (REQ-XSTAMP-002). It is not in the unstamped
  bucket.
- **Phase 4 is done.** `docs/decisions/wire-up-contract.md` §5 holds the
  convention, `scripts/audit_requirements.py`'s module docstring cites that
  section, and `REQ-XSTAMP-004` is pinned in
  `tests/unit/test_requirements_traceability.py`.
- **`REQ-MCPTD-004` and `REQ-MCPTD-006` are stamped.** `REQ-MCPTD-004` in
  mcp-common commit `9275ddc` (markers at
  `mcp_common/baseline_tools.py:209`, `mcp_common/health/__init__.py:747`,
  `tests/test_tool_registration_overlap.py:29`); `REQ-MCPTD-006` in akosha
  commit `9307c8d` (markers at `akosha/mcp/tools/akosha_tools.py:713,1125`),
  as recorded in `docs/plans/2026-11-07-mcp-tool-disambiguation.md` Phase 7
  (2026-12-23). The audit reports both under External Requirements.
- **The remaining eight are historical, not stamped (Option A).**
  `REQ-TASKLINK-002..005` and `REQ-FLEETHOOK-001`, `-004`, `-005`, `-006`
  were declared only in `.archive/` shipped plans. The audit deliberately
  skips `.archive/` (`_collect_plan_paths`), so markers in sibling repos
  would not be audited unless the ids were redeclared in an active plan.
  This slice treats them as historical/shipped and adds no markers.
  `REQ-FLEETHOOK-001` already carries markers in session-buddy
  (`plugins/session-buddy/scripts/session_start_status.py:412` and
  `session-buddy/tests/unit/test_session_start_status.py:373,390,405,425`),
  which are equally invisible to this audit until redeclared. Option B —
  redeclare them in an active plan and add the sibling markers — needs an operator
  decision and sibling commits in session-buddy and bodai; it is out of
  scope for this local-only slice.
- **The corrected global audit baseline is 28 unstamped, not 1 or 10.**
  Measured against the sibling clones with `scripts/audit_requirements.py --include-tests --json`: `unstamped_count` is 28, all from other active
  plans (`REQ-FLEETSTD-*`, `REQ-FLEETMEM-*`, `REQ-ADAPTERNAME-*`,
  `REQ-FLEETPY315-*`, `REQ-PYAI-*`, `REQ-HOSTINT-*`). Original Phase 1 exit
  criteria ("only `REQ-GREENBASE-002` remains" / `Unstamped: 1` or `0`) are
  obsolete and cannot be met in this slice. A worktree checkout without
  sibling clones beside it reports those as `unverified` instead.
- **`REQ-XSTAMP-001` stays withheld.** Its condition is global — every
  requirement declared with `implementation_repo` carries a marker in the
  named repo — and 28 declarations elsewhere fail it. It is not declared or
  stamped here.
- **Phase 3 is deferred, and no gate was added.** With `unstamped_count` 28
  from unrelated plans, an unstamped gate would fail on arrival. Deferred
  pending an operator decision on the baseline, allowlist or narrowing of
  the condition. The marker-placement issue found in review is fixed
  locally: `REQ-XSTAMP-003`'s only marker sat in an unrelated archive-index
  test docstring (`tests/integration/test_ci_gates.py`), and is replaced by
  a real unstamped-bucket test in `tests/unit/test_audit_requirements.py`,
  with the scanned marker in `tests/unit/test_requirements_traceability.py`.

## 5. Implementation Phases

### Phase 1: Stamp the ten code-shaped requirements

**Goal:** every requirement with a code site carries its id in the repo
that owns the code.

> **Reconciled 2026-12-24 — scope closed.** `REQ-MCPTD-004` and
> `REQ-MCPTD-006` are stamped (commit evidence in §4.6); the eight
> session-buddy/bodai ids are historical under Option A and are not stamped
> under this plan. `REQ-XSTAMP-001` stays withheld because its global
> condition is false (28 unstamped elsewhere), and task 6's original exit
> criteria are obsolete.

**Tasks:**

1. For each of the 10, find the implementing symbol in the named repo
   and add a `# req: <ID> — <one-line statement>` comment at the site.
   Use the shape already in the fleet:
   - source: a comment on the function or constant that implements it;
   - test: a comment on the test that proves it.
     Prefer the **test** site where one exists, because the test is the
     evidence and the source comment is the claim.
     **Done for `REQ-MCPTD-004` and `REQ-MCPTD-006`; not done for the other
     eight (historical, Option A).**
2. `session-buddy` carries 7 of the 10. They belong together:
   - `REQ-TASKLINK-002..005` → the `tasks_link_workflow` implementation
     and its tests;
   - `REQ-FLEETHOOK-001`, `REQ-FLEETHOOK-005`, `REQ-FLEETHOOK-006` → the
     session-start hook and the memory-health tools.
     **Not stamped — Option A.** `REQ-FLEETHOOK-001` already has
     session-buddy markers that this audit cannot see while its declaration
     lives only in `.archive/`.
3. `mcp-common` carries 1 (`REQ-MCPTD-004`) — the collapse of the
   `get_liveness` / `get_readiness` / `health_check_all` overlap between
   `baseline_tools.py` and `health/__init__.py`. **Done 2026-12-23
   (`9275ddc`).**
4. `akosha` carries 1 (`REQ-MCPTD-006`); `bodai` carries 1
   (`REQ-FLEETHOOK-004`). **Done for akosha 2026-12-23 (`9307c8d`); bodai
   not stamped (Option A).**
5. Stamp `REQ-XSTAMP-001` on the marker comments themselves. **Withheld —
   global condition false (§4.6).**
6. Re-run `python scripts/audit_requirements.py` and confirm the
   `unstamped` bucket no longer lists any of the 10. **Done 2026-12-24;
   the unstamped bucket is 28 from other active plans.**

**Exit criteria (original, obsolete):** the audit's `unstamped` bucket holds
only `REQ-GREENBASE-002`; the other 10 are reported as `external`
(verified). **Current state 2026-12-24:** `REQ-MCPTD-004` and
`REQ-MCPTD-006` appear under External Requirements; `unstamped_count` is 28
from other active plans; the eight historical ids are not audited.

#### Integration Contract — the marker comments

- **Triggered from**: the marker comment itself — the audit's
  `extract_references` scans sibling source files for the id string, so
  any comment, docstring or pytest marker carrying the id satisfies it.
- **Returns to / updates**: the audit's `external_referenced` map, and
  the `unstamped` / `external` split in
  `scripts/audit_requirements.py`'s report.
- **Demonstrable by**: `python scripts/audit_requirements.py --json`
  reports `REQ-MCPTD-004` and `REQ-MCPTD-006` under `external`, and does
  not list any `REQ-XSTAMP-*` id as an orphan or phantom. The global
  `unstamped_count` baseline on 2026-12-24 is 28 from other active plans.
- **Rollback signal**: the unstamped count climbs above the 28 baseline,
  or one of the two stamped ids leaves `external` — the report names the
  id and the repo, so the failing entry is the signal.
- **Observability added**: none new. The audit report is the signal.
- **Fulfils**: n/a — the phase stamps markers for requirements owned by other plans and for a requirement the frontmatter deliberately withholds until its own markers land (see the frontmatter comment); it delivers no declared requirement of this plan.

### Phase 2: Give the process-shaped requirement a real anchor

**Goal:** `REQ-GREENBASE-002` names an executable anchor whose marker the
audit can confirm, with the anchor metadata pinned by tests.

> **Landed 2026-11-22; anchor confirmed 2026-12-24.** The declaration in
> `docs/plans/2026-11-22-fleet-green-baseline-repair.md` names
> `implementation_repo: mahavishnu` and
> `anchor: scripts/fleet_baseline_verify.py`. The runner carries
> `# Implements: REQ-GREENBASE-002` and refuses a concurrent run with an
> exclusive whole-run lock; no sibling repo carries a marker, by design.
> The audit confirms it because the anchor is a scanned `.py` source in
> `implementation_repo: mahavishnu`; it does not parse `anchor` itself.
> `tests/unit/test_requirements_traceability.py` pins the declaration, the
> anchor path, and the lock (REQ-XSTAMP-002). The tasks below are kept as
> the record of the decision that was available; the chosen one is Option C
> plus the anchor.

**Tasks:**

1. Decide the anchor, and write it into the declaration:
   - **Option A — a runbook reference.** The requirement's
     `implementation_repo` becomes the repos, and the declaration gains
     a `verification:` field naming the runbook section and the fleet
     memory that record the rule. The audit then checks that the
     referenced document exists and mentions the requirement id.
   - **Option B — a machine-checkable proxy.** The requirement becomes
     checkable in code: a script that asserts the fleet's suite runner
     takes one repo at a time. This is the strongest option and the
     largest change; it turns a convention into a tool.
   - **Option C — reclassify.** Drop `implementation_repo` and treat the
     requirement as a documented process rule owned by this repo, with
     the runbook as its evidence. The requirement is then *not* external,
     and the audit stops waiting for a marker that will never come.
2. Choose one. Option B is worth estimating first: the fleet already
   runs each repo's suite separately, and the rule the requirement
   states ("never concurrently") might already be enforced by the
   runner's shape.
3. **Done** — stamp `REQ-XSTAMP-002` on the chosen anchor's declaration.
   The marker is in `tests/unit/test_requirements_traceability.py`.

**Exit criteria:** `REQ-GREENBASE-002` is no longer in the `unstamped`
bucket, and the reason it left is a real verification, not a marker that
asserts nothing. **Met 2026-12-24** — the audit does not list it in
`unstamped`.

#### Integration Contract — the process requirement's anchor

- **Triggered from**: whatever the chosen anchor is — a runbook's CI
  check, a script, or the declaration's own `verification:` field.
- **Returns to / updates**: the declaration of `REQ-GREENBASE-002`, and
  whichever artifact the anchor names.
- **Demonstrable by**: `python scripts/audit_requirements.py --json` does
  not list `REQ-GREENBASE-002` in `unstamped`; and the anchor's own check
  fails when the rule is violated (`tests/unit/test_requirements_traceability.py`
  drives `acquire_lock()` twice).
- **Rollback signal**: the anchor's check stops firing while a
  concurrent fleet run is actually happening — visible as the
  concurrency counter staying at zero across a run that did overlap.
- **Observability added**: for Option B, the number of repos under test
  at once — visible in the runner's own log line, which is the thing
  that failed before.
- **Fulfils**: `REQ-XSTAMP-002`.

### Phase 3: Make the gap a gate

**Goal:** the eleven do not come back.

> **Complete 2026-12-25 — baseline gate added.** With `unstamped_count` 28
> from unrelated active plans (§4.6), the gate asserts the count stays at
> or below the 28-declaration baseline measured 2026-12-24; it fails when
> the count rises and names the count and offending ids. A missing clone
> stays in `unverified` and does not trip the gate. `REQ-XSTAMP-003` is
> the audit's two-bucket distinction (shipped 2026-11-22); its marker is
> now on a real unstamped-bucket test rather than an unrelated
> archive-index test docstring.

**Tasks:**

1. Add a check to `tests/integration/test_ci_gates.py` that runs
   `scripts/audit_requirements.py` and fails when the `unstamped` bucket
   is non-empty **and** the named clone is present. The `unstamped`
   bucket already means exactly that, so the gate is a direct read of
   the report.
2. The gate must not fire when a clone is missing — that is the
   `unverified` bucket, and a missing clone is the operator's
   environment, not a defect in the repo.
3. Add the JSON summary's `unstamped_count` to the gate's assertion, so
   the failure message names the count.

**Exit criteria:** adding a new `implementation_repo` declaration without
a marker in the named repo fails the gate. **Met 2026-12-25** —
`tests/integration/test_ci_gates.py::TestCIGates::test_unstamped_requirements_do_not_rise_above_baseline`
fails when the count exceeds the 28-declaration baseline.

#### Integration Contract — the unstamped gate

- **Triggered from**: `tests/integration/test_ci_gates.py` (subprocess
  against the live tree).
- **Returns to / updates**: nothing persistent — the assertion is the
  deliverable.
- **Demonstrable by**: `pytest tests/integration/test_ci_gates.py -q`
  passes on a clean tree and fails when a declaration names a repo that
  does not carry its id.
- **Rollback signal**: non-zero exit from the gate test in the pytest
  run, naming the `unstamped` count.
- **Observability added**: none. A test-only deliverable — its failure
  message is the signal.
- **Fulfils**: `REQ-XSTAMP-003`.

### Phase 4: Write the convention down

**Goal:** the next declaration follows the convention without having to
rediscover it.

> **Complete 2026-12-24.** The deliverable landed on 2026-11-22:
> `docs/decisions/wire-up-contract.md` §5 states the marker shape, the
> "marker on the test where one exists" rule, the "no code site, no
> `implementation_repo`" rule, and the two-bucket distinction.
> `scripts/audit_requirements.py`'s module docstring now cites §5, and
> `REQ-XSTAMP-004` is pinned in
> `tests/unit/test_requirements_traceability.py`. All tasks below are done.

**Tasks:**

1. **Done** — add a section to `docs/decisions/wire-up-contract.md` — the
   contract the plan index and the audit already reference — describing:
   - the `implementation_repo` field and what it asserts;
   - the marker shape (`# req: REQ-<NAMESPACE>-<NNN> — statement`);
   - the rule that a marker goes on the **test** where one exists;
   - the rule that a requirement with no code site must not be declared
     with `implementation_repo` at all.
2. **Done** — reference the section from `scripts/audit_requirements.py`'s
   module docstring, so the script and the contract point at each other.
3. **Done** — stamp `REQ-XSTAMP-004` on the contract section (pinned in
   `tests/unit/test_requirements_traceability.py`).

**Exit criteria:** a reader of `wire-up-contract.md` can answer "what do
I write so this requirement is verifiable?" without opening the script.
**Met 2026-12-24.**

#### Integration Contract — the contract section

- **Triggered from**: `docs/decisions/wire-up-contract.md` — read by
  every plan author and by the plan-index tooling.
- **Returns to / updates**: the contract document, and the module
  docstring of `scripts/audit_requirements.py` that cites it.
- **Demonstrable by**: `grep -n 'implementation_repo' docs/decisions/wire-up-contract.md` returns the new section.
- **Rollback signal**: none. A documentation-only deliverable — the
  absence of the section is the signal, and the audit's `unstamped`
  bucket is what it prevents.
- **Observability added**: none new.
- **Fulfils**: `REQ-XSTAMP-004`.

## 6. Required Code Changes

- [x] `docs/decisions/wire-up-contract.md` — the convention section
  (Phase 4)
- [x] `scripts/audit_requirements.py` — module docstring cites contract §5
  (Phase 4); the `--out` markdown report carries the external /
  unverified / unstamped buckets like the JSON and stdout reports
  (REQ-XSTAMP-003)
- [x] `mcp-common` — 1 marker (`REQ-MCPTD-004`, commit `9275ddc`,
  2026-12-23)
- [x] `akosha` — 1 marker (`REQ-MCPTD-006`, commit `9307c8d`, 2026-12-23)
- [x] `mahavishnu` — the `REQ-GREENBASE-002` anchor
  (`scripts/fleet_baseline_verify.py`, Phase 2)
- [x] `tests/unit/test_audit_requirements.py` — unstamped-bucket test and
  `--out` markdown-report bucket test; the scanned `# req: REQ-XSTAMP-003`
  marker is in `tests/unit/test_requirements_traceability.py`
- [ ] `session-buddy` — 7 markers (`REQ-TASKLINK-002..005`,
  `REQ-FLEETHOOK-001`, `-005`, `-006`) — not stamped under Option A
  (historical; `REQ-FLEETHOOK-001` already has session-buddy markers the
  audit cannot see until redeclared)
- [ ] `bodai` — 1 marker (`REQ-FLEETHOOK-004`) — not stamped under Option A
  (historical)
- [x] `tests/integration/test_ci_gates.py` — the unstamped baseline gate
  (`UNSTAMPED_BASELINE = 28`, Phase 3, 2026-12-25)
- [ ] `REQ-XSTAMP-001` declaration and marker — withheld (global condition
  false; 28 unstamped elsewhere)

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `python scripts/audit_requirements.py --include-tests --json` (sibling clones present) | `REQ-XSTAMP-003` declared and referenced; 0 phantoms; 2 pre-existing `REQ-MCP-*` orphans (`REQ-MCP-006`, `REQ-MCP-009`); `unstamped_count` 28 from other active plans (unchanged baseline); exit 1 from the pre-existing orphans | stdout JSON |
| `python scripts/audit_requirements.py --json` | same declarations; `tests/` already lives under the scanned root, so local test markers are scanned with or without `--include-tests`, and `--include-tests` no longer double-counts them; 2 pre-existing orphans remain | stdout JSON |
| `pytest tests/unit/test_audit_requirements.py tests/unit/test_requirements_traceability.py tests/integration/test_ci_gates.py` | pass; the unstamped baseline gate asserts `unstamped_count` ≤ 28 | pytest output |
| `grep -rn 'REQ-MCPTD-004' ../mcp-common/` | markers (commit `9275ddc`) | stdout |
| `grep -rn 'REQ-MCPTD-006' ../akosha/` | markers (commit `9307c8d`) | stdout |
| `grep -rn 'REQ-TASKLINK-002' ../session-buddy/` | no marker — Option A historical, not stamped | stdout |
| `grep -rn 'REQ-GREENBASE-002' ../oneiric/ ../akosha/ ../crackerjack/ ../mcp-common/ ../session-buddy/` | no marker, by design — anchor is `scripts/fleet_baseline_verify.py` (Phase 2) | stdout |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| A marker is added to satisfy the audit without implementing anything | medium | The marker goes on the test where one exists (Phase 1 task 1), so the test is the evidence. Phase 2 exists because the one requirement with no code site must *not* get a marker |
| Stamping historical `.archive/` ids under an active plan manufactures traceability | medium | Option A treats them as historical and adds no markers; Option B (redeclare plus sibling markers) requires an operator decision and sibling commits (§4.6) |
| An unstamped gate fails on arrival because unrelated active plans hold 28 unstamped declarations | high | Phase 3 is deferred pending an operator decision on a baseline, allowlist or narrowing (§4.6); no gate was added |
| Stamping 7 ids into one sibling repo (`session-buddy`) couples that repo to mahavishnu's plan vocabulary | medium | Not pursued under Option A; the convention is fleet-wide already (`REQ-GREENBASE-*` is stamped in two sibling repos). If Option B is chosen, the alternative is a namespace per declaring repo — a larger change, deferred to a decision of its own |
| The gate fires on a developer whose clone is missing | low | The gate reads the `unstamped` bucket, which by definition means the clone was present when the audit ran. A missing clone lands in `unverified`, which the gate ignores |
| Phase 2 turns into a tooling project | medium | Option C/anchor (reclassify with an anchor) is a one-line declaration change and is a legitimate outcome. The plan does not require Option B |
| A marker in a sibling repo goes stale when the code moves | medium | The same staleness the fleet already has elsewhere; the audit's report is what surfaces it — the requirement leaves `external` and returns to `unstamped` |

## 9. Decision Rule

**Phase 1 is closed by reconciliation (2026-12-24).** Two ids stamped
(`REQ-MCPTD-004`, `REQ-MCPTD-006`); eight historical under Option A;
`REQ-XSTAMP-001` stays withheld (§4.6).

**Phase 2 is done.** `REQ-GREENBASE-002`'s executable anchor carries the
marker the audit confirms, and its anchor metadata is pinned by tests.

**Phase 3 is done (2026-12-25).** `tests/integration/test_ci_gates.py`
asserts `summary.unstamped_count <= 28`, the 28-declaration baseline
measured 2026-12-24, and names the count and offending requirement ids on
failure. A missing clone lands in `unverified` and does not trip it.

**Phase 4 is done.** The convention and its citation are in the tree.

**Option B is an operator decision.** Redeclaring the eight historical ids
in an active plan and adding sibling markers in session-buddy/bodai needs
operator approval and commits in those repos; it was not chosen — the
2026-12-24 operator decision retained Option A.

**Plan complete 2026-12-25.** Phases 1–4 are closed under Option A.
`REQ-XSTAMP-001` stays withheld while the global `unstamped_count` is
non-zero.

## References

- `scripts/audit_requirements.py` — the audit and the split buckets
- `docs/decisions/wire-up-contract.md` — the contract Phase 4 amends
- `docs/plans/2026-11-22-fleet-green-baseline-repair.md` — the plan
  whose requirements established the convention and whose
  `REQ-GREENBASE-002` names the anchor
- `docs/plans/2026-11-07-mcp-tool-disambiguation.md` — the plan that
  declares `REQ-MCPTD-001`, `REQ-MCPTD-004` and `REQ-MCPTD-006` (the last
  two stamped 2026-12-23, Phase 7)

## Progress Notes

### 2026-12-24 — Reconciled to current evidence (local-only slice)

- Phase 2 and Phase 4 recorded as done with evidence: the
  `REQ-GREENBASE-002` anchor (`scripts/fleet_baseline_verify.py`) and the
  `wire-up-contract.md` §5 convention plus audit docstring citation.
- `REQ-MCPTD-004` (mcp-common `9275ddc`) and `REQ-MCPTD-006` (akosha
  `9307c8d`) confirmed stamped 2026-12-23 per the MCP tool disambiguation
  plan; both appear under External Requirements.
- The other eight (`REQ-TASKLINK-002..005`, `REQ-FLEETHOOK-001/004/005/006`)
  were declared only in `.archive/` shipped plans, which the audit skips.
  Chose Option A: treat them as historical/shipped, add no markers. Option B
  needs an operator decision and sibling commits. `REQ-FLEETHOOK-001`
  already has session-buddy markers.
- Corrected the audit baseline to `unstamped_count` 28 from other active
  plans (not 1/10); original Phase 1 exit criteria are obsolete and cannot
  be met here. `REQ-XSTAMP-001` stays withheld in frontmatter; not declared
  or stamped.
- Phase 3 gate not added: it would fail on arrival with 28 unstamped
  declarations; deferred pending an operator decision on baseline,
  allowlist or narrowing.
- Local traceability fix: removed the misplaced `REQ-XSTAMP-003` marker
  from `tests/integration/test_ci_gates.py::test_archive_index_is_current`;
  added an unstamped-bucket test in
  `tests/unit/test_audit_requirements.py` and a scanned marker test in
  `tests/unit/test_requirements_traceability.py`.
- REQ-XSTAMP-003 follow-through (2026-12-24): the audit's `--out` markdown
  report now prints the external / unverified / unstamped buckets, with a
  section for each, matching the JSON and stdout reports; a unit test
  pins the distinct sections and `tests/integration/test_audit_requirements.py`
  expects the `unstamped` JSON key. Validation-matrix orphan baseline
  corrected from 4 to 2 (`REQ-MCP-006`, `REQ-MCP-009`); the main-checkout
  audit confirms `unstamped_count` 28, `external_count` 4,
  `unverified_count` 3, `phantom_count` 0. No operator-gated item
  (Option B, Phase 3 gate, REQ-XSTAMP-001) was changed.
- `--include-tests` de-duplicated (2026-12-24): `tests/` already lives
  under `--root`, so the flag was appending the tests tree a second time
  and doubling every test reference (referenced_count 778 → 1266 in a
  worktree). The scan now keeps one entry per path, with a unit test that
  `referenced_count` is identical with and without the flag; §7 row 2
  corrected (local test markers are scanned regardless of the flag).
- Plan remains `active` for the operator decisions on Option B and Phase 3.

### 2026-12-25 — Phase 3 baseline gate added

- Added `UNSTAMPED_BASELINE = 28` and
  `TestCIGates.test_unstamped_requirements_do_not_rise_above_baseline` in
  `tests/integration/test_ci_gates.py`. The gate runs
  `scripts/audit_requirements.py --include-tests --json`, reads
  `summary.unstamped_count`, and fails when the count exceeds the baseline,
  naming the count and offending requirement ids. A missing clone lands in
  `unverified`, so the gate does not fire for an absent sibling clone.
- Verified with `uv run pytest tests/integration/test_ci_gates.py -q --no-cov -k 'unstamped or audit_requirements_includes'` (2 passed), `uv run ruff check`, and `uv run ruff format --check` (clean).
- Phases 1–4 are closed; Option A retained and `REQ-XSTAMP-001` stays
  withheld while the global `unstamped_count` is non-zero. Plan marked
  complete.
