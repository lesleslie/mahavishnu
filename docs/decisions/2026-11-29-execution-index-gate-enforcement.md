---
status: active
role: canonical
kind: decision
date: 2026-11-29
last_reviewed: 2026-12-07
superseded_by:
topic: merge-gate
title: "The tracked execution index is checked by a merge stage, and §4 is enforced by a baselined audit"
---

# Execution Index Gate Enforcement

## Context

`docs/plans/EXECUTION_INDEX.md` is a tracked document that ranks the
plan corpus and names a surface for each plan. It is advisory: nothing
breaks when it drifts. That is exactly why it needs a gate — a stale
advisory index is worse than no index, because a reader trusts it.

The gate test already existed and was already failing:
`tests/integration/test_ci_gates.py::TestCIGates::test_execution_index_is_current`
runs the real generator with `--check` and asserts exit 0. It is not
skipped and carries no `slow` marker.

**Nothing ran it.** The 2026-11-29 Execution Index audit
(`docs/audit-inventory/2026-11-29-execution-index-audit.md` §1) traced
why:

- The merge gate is the constant `CRACKERJACK_INVOCATION = "crackerjack run -v -f "` (`mahavishnu/core/merge_to_main.py`). There
  is no `-t`.
- `grep -n "pytest" mahavishnu/core/merge_to_main.py` returns no match.
  The merge pipeline never invokes the test suite.
- In Crackerjack the test suite is an opt-in phase:
  `crackerjack/core/phase_coordinator.py:609-616` returns immediately
  unless `options.test` or `options.run_tests` is set, and
  `crackerjack/cli/options.py:148` defaults `run_tests` to `False`.
- There is no CI: `.github/workflows/` does not exist (`AGENTS.md:56`).
- `settings/crackerjack.yaml:52` sets
  `auto_plan_index_sync_on_publish: false`, and that file's own header
  notes that Crackerjack's `plan_index_sync` phase "carries a stale fork
  of the plan index renderer" — so neither generated index is refreshed
  by the gate.

The consequence was seven corpus commits of silent drift.

The same audit recorded a second rule with no enforcement point.
`docs/decisions/mcp-backend-wiring-discipline.md` §4 says:

> For every MCP tool registration, a corresponding integration test at
> `tests/integration/test_<tool>_e2e.py` MUST exist and assert non-empty
> results within the smoke-test window. CI fails if a tool is registered
> without an integration test.

§4 says *CI fails*. There is no CI. So §4 was prose: 175 of the 180
registered tools had no e2e test, and nothing was going to say so.

## Decision rule

### 1. The index check is a merge stage, not a `-t` on the crackerjack invocation

`mahavishnu/core/merge_to_main.py` stage 3 now runs
`scripts/regenerate_execution_index.py --check` over the tree being
merged, before the crackerjack gate. A non-zero exit maps to
`EXIT_CRACKERJACK_FAILURE = 2`, exactly like the crackerjack gate.

**Do not add `-t` to `CRACKERJACK_INVOCATION`.** The test suite takes
five-plus minutes. The merge gate is deliberately fast — it is paid on
every squash-merge — and the suite is still expected to pass via the
SessionEnd hook's pre-merge check (or CI). What the merge path needs is
a check on the artifact the merge is about to publish, not the whole
suite. `-t` would also have made the index check *conditional* on an
opt-in flag that the pipeline does not set, which is the shape of the
original defect: a rule that is only enforced when somebody remembers to
ask for it.

#### 1a. The trust boundary: the trusted generator referees the candidate tree

**The generator that runs is the trusted one** — the copy in the checkout
that is running the pipeline — with the candidate tree handed to it as
**data**:

```
python -I <trusted root>/scripts/regenerate_execution_index.py \
    --check --repo-root <candidate tree> --out <candidate tree>/docs/plans/EXECUTION_INDEX.md
```

with the working directory set to the trusted root.

This is not a stylistic choice. The merge pipeline takes an
agent-authored branch and merges it, so the candidate tree is untrusted
code. Running the candidate's own generator during the gate would give
that branch the operator's full privileges — secrets, credentials,
network, write access — at exactly the moment the pipeline is deciding
whether to trust it. It would also make the check self-defeating: a
referee the contestant can rewrite is not a referee.

The candidate tree is therefore only ever **read**. The corpus walker
(`mahavishnu/plan_index/cron_core.py`) parses frontmatter with
`yaml.safe_load` and shells out to `git` with a fixed argv and no shell;
nothing in the render path executes candidate code.

Two details make the import path trusted rather than merely intended:

- The generator puts its own root at the front of `sys.path`
  (`sys.path.insert(0, str(REPO_ROOT))`, with `REPO_ROOT` derived from
  `__file__`), so the *trusted* `mahavishnu` package is what gets
  imported — not the candidate's, and not whatever an editable install
  happens to point at.
- `-I` (isolated mode) drops the script's own directory and `PYTHONPATH`
  from `sys.path`, so nothing else can shadow it. The generator's own
  `sys.path.insert` still puts the trusted root first.

**Never fall back to the candidate's copy of the generator.** A missing
trusted generator is a misconfiguration and is reported as one.

#### 1b. When the candidate changes the generator, the check refuses to referee

The trusted generator and the candidate's generator are not necessarily
the same program. If the branch changes `scripts/regenerate_execution_index.py`
or the packages it renders from (`mahavishnu/plan_execution_index/`,
`mahavishnu/plan_index/`, `mahavishnu/core/task_ordering.py`,
`mahavishnu/mcp/tool_versions.py`), the trusted generator renders the
candidate's corpus under *different* rules than the candidate used to
render its tracked file. The comparison would then be between two
different questions, and a difference would be called "staleness" when
it is not.

So the gate compares those inputs byte-wise between the trusted tree and
the candidate tree, and **fails the merge** when they differ, with a
message that names the differing files and the remedy: land the generator
change on the target branch first, then rebase.

**Why fail rather than skip.** A skip would be friendlier to legitimate
generator work, but it reopens the gap this whole arrangement exists to
close: a branch that changes the generator *and* ships a wrong index
would land with nothing having checked the index, and the notice would
be the only defence. Failing closed matches the merge pipeline's own
posture — `_check_mcp_tool_surface` states it directly: "A gate that
quietly passes when its check cannot run is not a gate." The cost is one
extra landing step for a branch that changes the generator, and the cost
of the alternative is the defect returning unnoticed.

**Known limitation.** The pool registry and the skills catalogue are
*content* the rules read, not rules, and the trusted generator reads the
trusted checkout's copies of both. A branch that adds a pool type or a
skill can therefore produce a stale verdict that no corpus change
caused. That is the machine-dependence the 2026-11-29 audit records as
finding #9; fixing it means pinning the render to the repository, not
widening this set.

#### 1c. The rest of the placement

Three more properties the placement is responsible for:

- **It judges the tree being merged, not the main checkout.**
  `--repo-root` selects the corpus to walk and `--out` selects the
  tracked file to compare against; both point at the candidate tree.
- **It is read-only.** `--check` never writes, so the merge path cannot
  mutate the tree it is judging.
- **It runs before the crackerjack gate.** Crackerjack's mdformat hook
  reaches frontmatter'd files and rewrites generated indexes. A check
  that ran second would judge the gate's own output rather than the
  committed bytes. (The mdformat conflict itself — the generator emits
  `superseded_by: null`, mdformat rewrites it to `superseded_by:` — is
  a separate defect, recorded as audit finding #4. Until it is fixed,
  the order matters.)

`--no-crackerjack` does **not** bypass the index check. That flag is
about the code-quality gate tier (`2026-10-14-fast-hooks-vs-comprehensive.md`);
the index check is a read-only document-drift check that costs one
generator subprocess plus a few read-only git probes, and a stale
tracked document is what stage 3 exists to prevent.

Inside a git checkout whose **merge target tracks an execution index**,
the check **fails closed**: a missing or divergent generator is
reported, not skipped. `.git` is created by `git worktree add` and is
not a tracked file, so a branch cannot delete it to slip past the gate.
Outside a checkout there is no tracked index and no corpus, so the
check is skipped.

**Amendment (2026-12-06).** The rule above originally read "inside a
git checkout the check fails closed", with the skip reserved for a tree
that is not a checkout at all. That was wrong for a repository that
*is* a checkout but tracks no index: five of the six core repos
(akosha, crackerjack, session-buddy, oneiric, mcp-common) carry plan
corpora and no tracked index, so for them the check failed on a
missing trusted generator that no such repository is expected to have,
and they could not be merged through the pipeline at all. The rule is
now that a repository whose merge target tracks no index has **nothing
to judge** — there is no document there whose drift the check could
detect — and the check skips, saying so on stderr so the skip is never
mistaken for a pass. A repository whose target *does* track an index is
judged, and fails closed. The skip is a definite answer about the
repository, not a "could not tell": it is asked of the merge target's
own ref, which the candidate's ephemeral branch cannot move, so a
branch cannot make the check skip by deleting its own tracked index.

**Neither side tracking it is what makes the skip reachable.** The
skip needs the merge target to track no index *and* the candidate to
track none either, and the candidate is consulted for exactly that: a
branch that introduces the first execution index into a repository that
has none is **judged**, not skipped, because introducing an index
means vendoring the generator that renders it. So "the repository
tracks no index" is not by itself a licence to skip — it is a licence
to skip once the candidate has been asked and has nothing either.
(Amendment, 2026-12-09: the paragraph above originally stated the skip
as the merge target's alone, which re-opened the gap §1b exists to
close — a branch introducing the first index into an index-free
repository would have been skipped, and the index would have landed
unchecked.)

**Which ref is asked.** The merge target is the branch the squash
lands on, resolved from the operator's `--from` override (and the merge
MCP tool's `base` parameter), not a hardcoded `main`: a merge into a
trunk named something else is judged against that trunk. The ref is
read from the candidate's own repository, never from the trusted root,
which may be a different repository entirely.

**A base that does not name a branch is refused.** Stage 4 checks the
merge target out **by name**, so the base has to name a branch. `git checkout` on a full ref that is not a local branch — a tag, or another
remote's tracking ref — leaves HEAD detached, and the squash would then
land on a floating ref that `git gc` reclaims: `main` would never move,
the push would ship a `main` without the work, and the pipeline would
report success. So the probe **refuses** a spelling the landing cannot
use — it answers "cannot tell", which fails the merge rather than
skipping it — and the landing **verifies** that its own checkout left
HEAD attached. Two consumers of one spelling have to agree about what
it means; a spelling one of them accepts and the other does not is how
a loud failure becomes a silent bad landing.

**Measured cost.** The check is one generator subprocess plus, since
2026-12-06, up to three read-only git probes that decide whether the
generator runs at all: a `git worktree list` lookup for the trusted
root, and up to two `git ls-tree` applicability probes reading one path
each (roughly 17 ms). The
merge costs two more read-only probes of its own, outside the check:
stage 4 asks `git symbolic-ref` before and after the checkout into the
shared main checkout, to confirm that the checkout left HEAD attached to
a branch rather than detaching it onto a floating ref. The
generator is what costs: on this machine it takes roughly 10–15
seconds, not the ~1 second a quick estimate suggests. The cost is not
in the check: it is in the generator's import graph —
`mahavishnu/plan_execution_index/surfaces.py` imports
`mahavishnu.pools`, which pulls in `mahavishnu/core/eval/_registry.py`
and `oneiric.plugins` — about 7 of those seconds. Reducing it means
changing that import chain, which is outside the scope of this decision.
Fifteen seconds is still well under the five minutes of the suite it
replaces on the merge path.

The probes carry their own, much tighter, ceiling: they read one path,
so 30 seconds is generous, and giving them the generator's 300-second
ceiling would have turned a 300-second wedge into a 900-second one —
twice over, since the check runs once before the rebase and once
after it. Stage 4's attachment probes carry the same 30-second ceiling,
for the same reason. A probe that cannot answer is treated as a
refusal to proceed, never as a reason to carry on.

### 2. §4 is enforced by a baselined audit script, not by a hard gate

`scripts/audit_mcp_tool_e2e.py` lists the tools this repository
registers, finds the ones with no `tests/integration/test_<tool>_e2e.py`
that asserts anything, and compares them against
`docs/audit-inventory/mcp-tool-e2e-baseline.json`.

- Exit 0 while the baseline holds.
- Exit 1 on a **new** gap.
- Exit 2 when misconfigured.

A hard gate cannot close this gap. 175 pre-existing gaps would block
every merge, so the gate would be switched off within a week and §4
would still be unenforced — the rule would keep its prose and lose its
script. The repository's established pattern for drift rules is
**baseline, then tighten**, and this is that pattern:

- `scripts/audit_doc_drift.py --baseline`
- `scripts/audit_orphans.py --baseline`
- `scripts/audit_plan_citations.py --baseline`

`scripts/audit_mcp_tool_e2e.py` follows `audit_plan_citations.py`'s CLI
shape exactly (`--baseline`, `--write-baseline`, `--json`, `--out`).
Pre-existing debt stays visible in the baseline without blocking, and the
baseline is ratcheted down as the debt is paid — an explicit, reviewable
act, never a side effect of running the audit.

The audit's enforcement point is `tests/integration/test_ci_gates.py`,
next to the doc-drift gate and the orphan gate. pytest *is* run — by
`crackerjack run -t`, by the SessionEnd hook's pre-merge check, and by
developers — so the rule has somewhere to live even though CI does not
exist.

**What the check does and does not prove.** A tool is covered when the
repository holds `tests/integration/test_<tool>_e2e.py` (or the same file
named after the bare tool name, without the `mahavishnu_` component
prefix, which is how the existing tests are named) *and* that file makes
at least one assertion that is not the literal `True`. That is a **shape**
check: it proves the file asserts something, not that the assertion is a
non-emptiness check. Whether a given assertion really tests for
non-emptiness is a human judgement, and the baseline is where that
judgement is recorded.

**Scope.** The tools audited are the ones *this* repository registers —
the `TOOL_VERSIONS` registry in `mahavishnu/mcp/tool_versions.py`, which
holds exactly the 180 names the mahavishnu MCP server serves. §4 is a
fleet-wide rule, but the e2e convention names files in *this*
repository's test tree, so a sibling repository's tool cannot be covered
by a file here. Widening the audit to the whole fleet is the monthly
sweep of §5, not this script.

## Status

Active. The merge stage and the baselined audit both shipped on
2026-11-29.

Amended on 2026-12-06: §1c now distinguishes a repository whose merge
target tracks no execution index (skipped — nothing to judge) from one
whose target does (judged, failing closed), and records that the target
is the resolved merge base rather than a hardcoded `main`. That change
landed on 2026-12-07 as the squash `00ca4038f` of
`fix/execution-index-cross-repo`, and is what unblocks the five core
repos that track no index.

Amended on 2026-12-07: a merge base that does not name a branch is
refused by the probe and verified by the landing. The earlier amendment
made the probe accept any full-ref spelling, while the landing
understood only `refs/heads/*` and `refs/remotes/origin/*` — so a base
spelled `refs/remotes/<other-remote>/<name>` or `refs/tags/<tag>` was
answered by the probe but landed as a detached HEAD, which is the silent
bad landing this decision exists to prevent. The probe now refuses a
spelling the landing cannot use, and the landing verifies that its own
checkout left HEAD attached. Carried by `fix/execution-index-followups`.

Amended on 2026-12-09: the skip rule now reads as §1c states it — the
skip needs the merge target to track no index *and* the candidate to
track none either, so a branch introducing the first index into an
index-free repository is judged rather than skipped — and the landing
verifies that its checkout left HEAD attached **to the base**, not
merely attached to some branch. The stage-3 failure's reason now
travels with the pipeline outcome, so the MCP surface can say *why* a
merge was refused and not only which stage refused it. The stash
restore now reports what it actually did, and keeps the stash entry
when the operator's staged work could not be restored rather than
dropping the only copy of it — including when the check that asks
cannot answer, which is not the same answer as "there was nothing to
lose". Carried by `fix/execution-index-followups`.

The index itself was stale when this decision was taken — audit finding
#2 records 31 ranked plans against a corpus of 32, and a missing row for
`docs/plans/2026-11-29-contract-requirement-linkage.md`. Regenerating it
is a separate change and is not part of this decision.

## Cross-references

- `docs/audit-inventory/2026-11-29-execution-index-audit.md` — the
  audit that found the gap, §1 (the enforcement gap) and §8 (the
  remediation order).
- `docs/decisions/2026-10-03-mainautopush.md` — the merge pipeline's
  authority, including the pinned crackerjack invocation.
- `docs/decisions/2026-10-14-fast-hooks-vs-comprehensive.md` — why the
  merge gate is fast, and what `--no-crackerjack` is for.
- `docs/decisions/mcp-backend-wiring-discipline.md` §4 — the rule the
  baselined audit enforces.
- `docs/decisions/wire-up-contract.md` — the sibling decision at
  plan time.
- `scripts/regenerate_execution_index.py` — the generator the merge
  stage consults.
- `scripts/audit_mcp_tool_e2e.py` — the §4 audit.
- `docs/audit-inventory/mcp-tool-e2e-baseline.json` — the recorded
  pre-existing gaps.
- `tests/unit/core/test_merge_to_main_execution_index.py` — the merge
  stage's tests, including the trust-boundary ones.
- `tests/unit/scripts_tests/test_audit_mcp_tool_e2e.py` — the §4
  audit's tests.
