---
status: active
role: implementation
kind: plan
date: 2026-11-22
last_reviewed: 2026-11-22
superseded_by:
blocks_on: []
topic: convergence-control-plane
related_plans:
  - docs/plans/2026-11-07-mcp-tool-disambiguation.md
requirements:
  # REQ-XSTAMP-001 is deliberately NOT declared yet, and this frontmatter is a
  # deliberate SUBSET of §4.5, which lists four requirement ids.
  #
  # REQ-XSTAMP-001 is this plan's Phase 1 goal — every requirement declared
  # with implementation_repo carries a marker in the named repo — and Phase 1
  # has not shipped: while any such declaration lacks a marker in its named
  # repo, the requirement cannot be honestly stamped. Per §4.4 and §8, a
  # marker that asserts nothing is worse than the gap it fixes.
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
title: "Cross-repo requirement stamping — ten declared requirements no repo carries"
---

# Cross-repo requirement stamping

## 1. Outcome

Every requirement this repo declares against a sibling repo carries a
marker in that repo, so the audit can confirm it. The requirements that
cannot carry a marker say so honestly, in a form the audit can check.

## 2. Goals

1. Close the 10-requirement gap between "declared here, implemented
   there" and "confirmed there".
2. Stop the audit from reporting two different conditions under one
   label.
3. Write the convention down, so the next declaration follows it.

## 3. Non-Goals

- Changing the requirement-ID grammar. The namespaced form
  (`REQ-<NAMESPACE>-<NNN>`) works and is not what is broken.
- Moving requirements between repos. A requirement belongs in the repo
  that *declares* it; `implementation_repo` says where the code lives.
- Restructuring the fleet's plan set.

## 4. Current Findings

### 4.1 Eleven requirements are declared here and confirmed nowhere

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
**unverified 0, unstamped 11** — and **10** after `REQ-GREENBASE-002` was
re-anchored (see §4.4).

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
| `REQ-MCPTD-001` | crackerjack | the one requirement the audit confirmed as external-and-verified |

So the mechanism is not broken and the convention is not new. **The 11
requirements simply never followed it.** Three of the four stamped
requirements come from
`docs/plans/2026-11-22-fleet-green-baseline-repair.md` — the plan that
wrote the convention — and its own `REQ-GREENBASE-002` did not follow
it. That is the shape of the gap: the convention was applied to the
requirements with an obvious code site and skipped on the one without.

### 4.3 Ten of the eleven have a code site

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
| **`REQ-GREENBASE-002`** | **5 repos** | **no — it is a process rule** — **resolved, see §4.4** |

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

> **Resolved 2026-11-22.** `REQ-GREENBASE-002`'s declaration in
> `docs/plans/2026-11-22-fleet-green-baseline-repair.md` no longer carries
> an `implementation_repo:` line, and the declaration says why — nothing in
> the five sibling repos implements "measure one repo at a time". That is
> Option C of Phase 2, arrived at independently and landed in the tree.
> The audit now reports **unstamped 10**, and `REQ-GREENBASE-002` is not
> among them: it no longer claims an implementation in a repo that has
> none.
>
> The consequence for this plan: **Phase 2 is done.** The remaining work is
> Phase 1 (ten markers across four sibling repos), Phase 3 (the gate) and
> Phase 4 (the contract, also landed).

## 4.5 Requirements

- **REQ-XSTAMP-001** — Every requirement declared with
  `implementation_repo` carries a marker in the named repo.
- **REQ-XSTAMP-002** — A process-shaped requirement names an anchor the
  audit can actually check.
- **REQ-XSTAMP-003** — The requirements audit distinguishes a missing
  clone from a missing marker.
- **REQ-XSTAMP-004** — The stamping convention is written down in the
  fleet's contract.

## 5. Implementation Phases

### Phase 1: Stamp the ten code-shaped requirements

**Goal:** every requirement with a code site carries its id in the repo
that owns the code.

**Tasks:**

1. For each of the 10, find the implementing symbol in the named repo
   and add a `# req: <ID> — <one-line statement>` comment at the site.
   Use the shape already in the fleet:
   - source: a comment on the function or constant that implements it;
   - test: a comment on the test that proves it.
     Prefer the **test** site where one exists, because the test is the
     evidence and the source comment is the claim.
2. `session-buddy` carries 5 of the 10. They belong together:
   - `REQ-TASKLINK-002..005` → the `tasks_link_workflow` implementation
     and its tests;
   - `REQ-FLEETHOOK-001`, `REQ-FLEETHOOK-005`, `REQ-FLEETHOOK-006` → the
     session-start hook and the memory-health tools.
3. `mcp-common` carries 1 (`REQ-MCPTD-004`) — the collapse of the
   `get_liveness` / `get_readiness` / `health_check_all` overlap between
   `baseline_tools.py` and `health/__init__.py`.
4. `akosha` carries 1 (`REQ-MCPTD-006`); `bodai` carries 1
   (`REQ-FLEETHOOK-004`).
5. Stamp `REQ-XSTAMP-001` on the marker comments themselves.
6. Re-run `python scripts/audit_requirements.py` and confirm the
   `unstamped` bucket no longer lists any of the 10.

**Exit criteria:** the audit's `unstamped` bucket holds only
`REQ-GREENBASE-002`; the other 10 are reported as `external` (verified).

#### Integration Contract — the marker comments

- **Triggered from**: the marker comment itself — the audit's
  `extract_references` scans sibling source files for the id string, so
  any comment, docstring or pytest marker carrying the id satisfies it.
- **Returns to / updates**: the audit's `external_referenced` map, and
  the `unstamped` / `external` split in
  `scripts/audit_requirements.py`'s report.
- **Demonstrable by**: `python scripts/audit_requirements.py` reports
  `Unstamped: 1` (only `REQ-GREENBASE-002`), and the 10 ids appear under
  `## External Requirements`.
- **Rollback signal**: the `unstamped` count climbs back above 1 — the
  report names the id and the repo, so the failing entry is the signal.
- **Observability added**: none new. The audit report is the signal.
- **Fulfils**: n/a — the phase stamps markers for requirements owned by other plans and for a requirement the frontmatter deliberately withholds until its own markers land (see the frontmatter comment); it delivers no declared requirement of this plan.

### Phase 2: Give the process-shaped requirement a real anchor

**Goal:** `REQ-GREENBASE-002` names something the audit can check.

> **Landed 2026-11-22 — Option C.** The declaration in
> `docs/plans/2026-11-22-fleet-green-baseline-repair.md` dropped its
> `implementation_repo:` line and recorded why. The requirement is now a
> documented process rule owned by that plan, with the runbook as its
> evidence, and the audit no longer waits for a marker that will never
> come. The tasks below are kept as the record of the decision that was
> available; the chosen one is Option C.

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
3. Stamp `REQ-XSTAMP-002` on the chosen anchor's declaration.

**Exit criteria:** `REQ-GREENBASE-002` is no longer in the `unstamped`
bucket, and the reason it left is a real verification, not a marker that
asserts nothing.

#### Integration Contract — the process requirement's anchor

- **Triggered from**: whatever the chosen anchor is — a runbook's CI
  check, a script, or the declaration's own `verification:` field.
- **Returns to / updates**: the declaration of `REQ-GREENBASE-002`, and
  whichever artifact the anchor names.
- **Demonstrable by**: `python scripts/audit_requirements.py` reports
  `Unstamped: 0`; and the anchor's own check fails when the rule is
  violated (for Option B: two repos started concurrently).
- **Rollback signal**: the anchor's check stops firing while a
  concurrent fleet run is actually happening — visible as the
  concurrency counter staying at zero across a run that did overlap.
- **Observability added**: for Option B, the number of repos under test
  at once — visible in the runner's own log line, which is the thing
  that failed before.
- **Fulfils**: `REQ-XSTAMP-002`.

### Phase 3: Make the gap a gate

**Goal:** the eleven do not come back.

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
a marker in the named repo fails the gate.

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

> **The deliverable landed on 2026-11-22**, alongside this plan:
> `docs/decisions/wire-up-contract.md` §5 now states the marker shape, the
> "marker on the test where one exists" rule, the "no code site, no
> `implementation_repo`" rule, and the two-bucket distinction. What remains
> for this phase is the second task below — pointing
> `scripts/audit_requirements.py`'s module docstring at that section.

**Tasks:**

1. Add a section to `docs/decisions/wire-up-contract.md` — the contract
   the plan index and the audit already reference — describing:
   - the `implementation_repo` field and what it asserts;
   - the marker shape (`# req: REQ-<NAMESPACE>-<NNN> — statement`);
   - the rule that a marker goes on the **test** where one exists;
   - the rule that a requirement with no code site must not be declared
     with `implementation_repo` at all.
2. Reference the section from `scripts/audit_requirements.py`'s module
   docstring, so the script and the contract point at each other.
3. Stamp `REQ-XSTAMP-004` on the contract section.

**Exit criteria:** a reader of `wire-up-contract.md` can answer "what do
I write so this requirement is verifiable?" without opening the script.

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

- [ ] `session-buddy` — 5 markers (`REQ-TASKLINK-002..005`,
  `REQ-FLEETHOOK-001`, `-005`, `-006`)
- [ ] `mcp-common` — 1 marker (`REQ-MCPTD-004`)
- [ ] `akosha` — 1 marker (`REQ-MCPTD-006`)
- [ ] `bodai` — 1 marker (`REQ-FLEETHOOK-004`)
- [ ] `mahavishnu` — the `REQ-GREENBASE-002` declaration (Phase 2)
- [ ] `tests/integration/test_ci_gates.py` — the unstamped gate
- [ ] `docs/decisions/wire-up-contract.md` — the convention section

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `python scripts/audit_requirements.py` | `Unstamped: 0` | stdout |
| `python scripts/audit_requirements.py --json` | `unstamped_count` is 0 | stdout JSON |
| `pytest tests/integration/test_ci_gates.py -q` | pass | pytest output |
| `grep -rn 'REQ-TASKLINK-002' ../session-buddy/` | a marker | stdout |
| `grep -rn 'REQ-GREENBASE-002' ../oneiric/ ../akosha/ ../crackerjack/ ../mcp-common/ ../session-buddy/` | no marker, by design — see Phase 2 | stdout |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| A marker is added to satisfy the audit without implementing anything | medium | The marker goes on the test where one exists (Phase 1 task 1), so the test is the evidence. Phase 2 exists because the one requirement with no code site must *not* get a marker |
| Stamping 7 ids into one sibling repo (`session-buddy`) couples that repo to mahavishnu's plan vocabulary | medium | The convention is fleet-wide already (`REQ-GREENBASE-*` is stamped in two sibling repos). If it proves unwelcome, the alternative is a namespace per declaring repo — a larger change, deferred to a decision of its own |
| The gate fires on a developer whose clone is missing | low | The gate reads the `unstamped` bucket, which by definition means the clone was present when the audit ran. A missing clone lands in `unverified`, which the gate ignores |
| Phase 2 turns into a tooling project | medium | Option C (reclassify and drop `implementation_repo`) is a one-line declaration change and is a legitimate outcome. The plan does not require Option B |
| A marker in a sibling repo goes stale when the code moves | medium | The same staleness the fleet already has elsewhere; the audit's report is what surfaces it — the requirement leaves `external` and returns to `unstamped` |

## 9. Decision Rule

**Phase 1 ships first and alone.** It is ten comments across four repos,
it is independently correct, and it clears all ten.

**Phase 2 ships second and alone.** It is a decision about one
requirement, and it does not depend on Phase 1.

**Phase 3 ships with Phase 2**, never before: the gate would fail on
arrival while `REQ-GREENBASE-002` is still unstamped. If Phase 2 is
cut, the gate ships with that one id named as a known exception — the
same shape the MCP surface guard uses for oneiric's pending renames.

**Phase 4 ships any time.** It is documentation and cannot fail.

## References

- `scripts/audit_requirements.py` — the audit and the split buckets
- `docs/decisions/wire-up-contract.md` — the contract Phase 4 amends
- `docs/plans/2026-11-22-fleet-green-baseline-repair.md` — the plan
  whose requirements established the convention
- `docs/plans/2026-11-07-mcp-tool-disambiguation.md` — the plan that
  declares `REQ-MCPTD-001` (the one confirmed external requirement)
