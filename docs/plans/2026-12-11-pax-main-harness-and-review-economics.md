---
status: partial
role: implementation
kind: plan
date: 2026-12-11
last_reviewed: 2026-12-28
superseded_by:
blocks_on: []
authorization: authorized
topic: pax-adoption
title: "Pax as the main harness, and the review economics that pay for it"
related:
  - docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md
  - docs/plans/2026-11-21-merge-review-convergence.md
  - docs/decisions/2026-11-28-pax-and-bodai-memory.md
requirements:
  - id: REQ-PAXADOPT-001
    title: An agent file's frontmatter parses under a reader with no YAML library
  - id: REQ-PAXADOPT-003
    title: A skill's name is its directory's name, so Pax can load it
  - id: REQ-PAXADOPT-002
    title: A Pax run's events reach the Bodai event bus
  - id: REQ-REVECON-001
    title: A review dispatch's record carries its token usage, cost, duration and turn count
  - id: REQ-REVECON-002
    title: The generalist reviewer is chosen by a recorded rotation, not by chance
  - id: REQ-REVECON-004
    title: A hung reviewer costs one concurrency slot and a partial verdict, not the round
  - id: REQ-REVECON-003
    title: A branch carries a sweep list a reviewer can trust instead of re-deriving the diff
  - id: REQ-REVECON-005
    title: The execution index publishes no number that is not a measurement
---

# Pax as the main harness, and the review economics that pay for it

> **Status — 2026-12-28: all phases landed except the B5 live measurement.**
> A0–A4, B1–B4, B6 and the B5 code are in the tree; the only open item is
> the operator-run paired B5 measurement, whose 2026-12-27 attempt returned
> `verdict: incomplete` (roster check). No performance claim is recorded.

**Date:** 2026-12-11
**Status:** active. The operator directed this work on 2026-12-11 and
decided that **Phase C's paired pilot is not a precondition**: Pax is to
become the main harness without it. The decision is recorded in
`docs/decisions/2026-12-11-pax-main-harness-adoption.md` (Phase A0).

> **2026-12-21 — estate and version refresh.** The workspace now has
> `.agents/agents/` (58) and `.agents/skills/` (51) alongside legacy
> `.claude/agents/` (58) and `.claude/skills/` (44); Pax reads `.agents`
> ahead of `.claude` when both exist. A1/A1b landed against the `.claude`
> copies, so remaining work must verify or port the estate changes to
> `.agents` and keep both synchronized. Installed Pax and
> `pydantic-ai-harness` are `0.83.1.dev19+3bd97c5e34` at refresh; re-check
> version-sensitive anchors after each Pax upgrade.

## 1. Outcome

Pax can run this fleet's work as the main harness: it reads the agent
estate, its sessions reach the Bodai event bus, its file scope is the
workspace rather than the operator's home, and its memory is the Kit's
over MCP — the `bodai` server mounted for the run by Phase A3, per
rule 1 of `docs/decisions/2026-11-28-pax-and-bodai-memory.md`.
Alongside that, a merge review costs what the diff is worth:
its token, cost and wall-clock spend is recorded per dispatch, a hung
reviewer no longer silences a round, the generalist reviewer is chosen
rather than rolled, an unchanged tree is not re-reviewed, and the
execution index stops publishing two numbers that are not measurements.

**How we will know.** A Pax session in a repo worktree loads an agent
whose description is the description the file carries; the Bodai bus
carries that session's events; `repo_context` reads no instruction file
above the workspace. A review dispatch's record carries four measured
fields. A merge whose tree has not changed since the last passing review
dispatches no reviewer. `docs/plans/EXECUTION_INDEX.md` contains no
Score or Confidence column.

## 2. Goals

01. Make the fleet's agent estate readable by a frontmatter reader that
    has no YAML library, because that reader is now the main harness's.
02. Stop a Pax run's events bypassing the hook bridge's guards.
03. Bound Pax's read scope to the workspace and record the per-repo trust
    the operator grants.
04. Settle, as a decision, whether Oneiric adapters are exposed to Pax.
05. Record what each review dispatch actually cost, so every other
    efficiency claim becomes measurable instead of anecdotal.
06. Make a hung or failed reviewer cost one slot and a partial verdict.
07. Replace the random generalist pick with a recorded rotation, so the
    choice is auditable. Three draws on one diff spread 8.7x from the
    fastest to the slowest; a rotation over the same pool does not make
    that spread smaller, it makes it attributable.
08. Land Merge Review Convergence Phases 2 and 3: skip the review an
    unchanged tree does not need, and scope a re-review to the findings
    it answers.
09. Give a reviewer a sweep list it can trust instead of re-deriving the
    diff each round.
10. Publish no number in the execution index that is not a measurement.

## 3. Non-Goals

1. **Running Phase C's paired pilot.** The operator has decided against
   it. Phase A0 records what that leaves unmeasured.
2. **Phase R task 4** — collapsing the three copies of the tool-restriction
   list (Markdown frontmatter, the Python static catalog, the canonical
   schema) across five repos. It is real and it is still open; it is not
   a precondition for Pax reading an agent file.
3. **Converting the agent estate to `Agent.from_file` YAML/JSON specs.**
   That is Phase J3 of the adoption plan and still EVALUATE.
4. **Changing the ensemble's 2-of-3 pass rule** for the full review. Only
   the focused re-review path scales its threshold, as Phase 3 of the
   convergence plan already specifies.
5. **Replacing the merge gate.** `crackerjack run -v -f` stays the gate,
   and the push stays the operator's. The one exception to the
   ensemble-review workflow — the execution-index generator's direct
   commit to `main` — is recorded in
   `docs/decisions/2026-12-12-execution-index-generator-direct-commit.md`,
   not in this plan.
6. **The worker-side token work** — worker tool-output compaction
   (`docs/plans/2026-11-02-worker-tool-output-compaction.md`, still
   `draft`) and Phases S and T of the adoption plan. They are the next
   token lever after this plan's measurement lands.
7. **The concurrency-slot leak in `_enforce_concurrency_limit`.**
   `mahavishnu/mcp/tools/pool_tools.py:591` acquires a concurrency slot
   with `gate.try_acquire` (`:577`) and never calls the matching
   `gate.release`, so every slot it takes is leaked. A reviewer verified
   two things about it: it is dead in production — its only caller is
   `tests/integration/test_pool_concurrency_limit.py` — and it is the
   one acquire path in the tree with no matching release.
   (`_acquire_concurrency_slot` at `pool_tools.py:780` also calls
   `gate.try_acquire` at `:793`, but it has a matching release at
   `:826`, so it is not a leak.) Deferred here: the fix is to retire the
   function and its test, not to add a release.
8. **A per-reviewer deadline shorter than the stage budget.** Phase B2
   fixes the slot leak and the silence; it does not shorten the wall
   clock, and the round's return is still bounded by the earlier of
   `REVIEW_DISPATCH_TIMEOUT` (3600 s) and the stage budget
   `REVIEW_STAGE_TIMEOUT_SECONDS` (7200 s). The deadline itself is
   deferred: it should be shorter than the stage budget, chosen from
   the durations B1 measures, with the stage budget left as the outer
   guard. Choosing it before B1's numbers exist would be a guess; B1's
   record is what makes the choice a measurement.
9. **The scratch notebook of `2026-11-28-pax-and-bodai-memory.md` rule
   2.** The rule stands — Pydantic's `Memory` capability is adopted
   only as a per-agent scratch notebook, bounded to the session — but
   nothing in this plan schedules it, and rule 4, which used to close
   that gap by putting the notebook in the pilot's phase list, has no
   remaining edit site now that the pilot is superseded. Deferred here
   with its reason: the notebook is a capability of a *hosted* agent
   run, and this plan builds no hosted-agent surface; the fleet's own
   use of it is a Pydantic-hosted run that keeps scratch notes, which
   is a harness-side feature rather than a fleet change. The rule is
   recorded, so nothing is lost by leaving it unscheduled — until a
   hosted run exists, there is no place to schedule it.

## 4. Current Findings

Everything below was read on 2026-12-11, against `main` at `991eee8a7`
and against the `pydantic-ai-pax` 0.80.0 that was installed that day. The
harness and pax have since moved to 0.81.0 (installed 2026-12-12), and
every finding in §4.1 to §4.3 was re-checked against 0.81.0 on
2026-12-13: the verdicts are unchanged, and the two `config/__init__.py`
anchors below are re-anchored to 0.81.0's line numbers. At the
2026-12-21 refresh the installed Pax and `pydantic-ai-harness` are
`0.83.1.dev19+3bd97c5e34`; re-verify before relying on line anchors.

**How to read a line anchor in this plan.** An anchor in §4 names `main`
as it stood on 2026-12-11 — the tree the finding was read against. Where
a phase's own branch changes the code, that branch's line numbers differ,
so the phase text and §6 cite such a symbol by name and by file instead
of by line; a symbol that exists only on a branch that has not merged is
named as that branch's deliverable and carries no line number at all.

### 4.1 Pax's frontmatter reader has no YAML library, and folded blocks become the literal `>-`

`pydantic_ai_harness.sub_agents._disk:14-17` states it: *"The
frontmatter is parsed by a small, dependency-free reader limited to the
keys coding assistants write (`name`, `description`, `model`, `color`,
and `tools` or `allowed-tools`); `pyyaml` is not a runtime dependency of
harness."* `_parse_frontmatter` (`:77-108`) partitions each line on the
first `:` and stores the remainder as a scalar. For `description: >-` the
stored value is the two characters `>-`; the indented continuation lines
carry no `:` and are dropped, and a continuation line that happens to
contain a colon is stored as a **key of its own**.

56 of the 58 files in `.claude/agents/` use `description: >-`. Under
this reader their description is `>-`, which is the field an agent is
routed by. This is the mis-read recorded in the adoption plan's §4.4.2,
re-verified at 0.80.0, and again at 0.81.0, rather than assumed from
0.77.0.

The reader accepts a single-line scalar, a quoted scalar (quotes
stripped), and a block list of `- item` lines under a key with an empty
value. It reads `tools` **or** `allowed-tools`. It does not accept a
folded or literal block scalar anywhere.

### 4.2 The hook bridge does not know `pax`

`mahavishnu/bodai_hook_bridge.py` contains **zero** occurrences of
`pax`, and the `handle()` docstring at `:658` reads
`harness: "claude" | "qwen" | "git" | "codex"`. What happens to a Pax
event is not that it is dropped: `handle()` validates nothing,
`_normalize` sets `harness=harness` (`:173`), and `_publish` (`:685`)
is unconditional, so a Pax run's events **are** published, labelled
`harness="pax"`, on the channel `_channel_for` keys from the event name
(`:371`). Three gaps follow from that:

1. **The vocabulary.** Pax's four event names — `before_tool`,
   `after_tool`, `turn_start`, `turn_end` — are not in
   `_EVENT_HANDLERS` (`:617`), which is flat and harness-agnostic.
2. **The handlers.** With the name unregistered, a Pax event falls to
   `handle_unknown` (`:502`), which returns 0 and still publishes. The
   event is accepted and published, but the pre-tool guard that runs
   for `PreToolUse` never runs for `before_tool`, so a Pax turn's tool
   call is not gated by the bridge at all.
3. **The consumer.** The envelope carries `harness="pax"`, and no
   consumer recognises that value — the session is published and
   unread.

The decision record `docs/decisions/2026-11-28-pax-and-bodai-memory.md`
rule 3 already specifies the fix: the docstring plus the event-map entry
for whichever events Pax emits. Gaps 1 and 2 are that map's four
entries; gap 3 is the declared vocabulary — the docstring, which is the
bridge's published contract for the harness it accepts. Phase A2 closes
all three.

### 4.3 Pax's defaults are too wide, and the operator's settings are now in place

At the 2026-12-11 reading, `~/.config/pydantic-ai-pax/config.db` was a
SQLite database whose `settings`, `models`, `workspace_trust` and
`accounts` tables were all **empty**, so every value in force was a
default. **Re-read on 2026-12-13:** the same database now holds four
`settings` rows (`display.theme`, `model`, `repo_context.walk_up_roots`
and `run.decision_model`), two `models` rows
(`openai-codex:gpt-6-astra` and `openai:gpt-6-luna`), and a
`workspace_trust` row granting this repository; `accounts` is still
empty. The defaults below are therefore the defaults the 2026-12-11
reading found, and the operator's own Phase A3 settings are partly in
place already — Phase A3 verifies what is there rather than setting it
from scratch.

| Setting | Default (unchanged from 0.80.0 to 0.81.0) | Source | Verdict |
|---|---|---|---|
| `run.permissions` | `auto` | `pydantic_ai_pax.config:262-269` (0.81.0) | **Acceptable.** `auto` asks before commands that delete, push, install or reach the network. The adoption plan recorded `full` at 0.77.0; that is no longer what the default is. |
| `repo_context.walk_up` | `True` | `pydantic_ai_pax.builtin_plugins.repo_context:35-42` | **Too wide with the next row.** |
| `repo_context.walk_up_roots` | `['~']` | `pydantic_ai_pax.config:277-283` (0.81.0) | **Must be narrowed.** With `walk_up` on, Pax loads instruction files from every directory above the workspace up to the operator's home. |
| workspace trust | none granted | `workspace_trust` table | Each repo needs an operator accept. At the 2026-12-11 reading no workspace was trusted; the 2026-12-13 re-read finds this repository trusted. |
| models | none | `models` table | Pax has no model to run. At the 2026-12-11 reading the table was empty; the 2026-12-13 re-read finds two models, neither of them the fleet's MiniMax route. |

`auto` permissions means the plan's "tighten `full` to `auto` or
stricter" gate is already met by the default. What was **not** met at the
reading was the read scope: `walk_up_roots` was home-wide, and no
workspace was trusted. On the 2026-12-13 re-read both are already in
place for this repository (`repo_context.walk_up_roots` reads `[]`, and
this repository is trusted), so what remains for Phase A3 is the model
and the `bodai` mount.

### 4.4 The review path measures nothing

The reviewer runs `claude -p --verbose --output-format stream-json`
(`mahavishnu/workers/registry.py:295`). The pane capture keeps the
newest 64 KB (`mahavishnu/workers/contract/tmux_adapter.py:369-378`), so
the stream's final `{"type": "result"}` event is in hand.
`_last_result_event_text` (`mahavishnu/core/merge_review_dispatcher.py:557`)
reads that event and returns **only** its `result` field. The event's
usage, cost, duration and turn count are parsed past and discarded. A
grep for `input_tokens`, `output_tokens`, `total_tokens` or `usage`
across `merge_to_main.py`, `merge_review_dispatcher.py` and
`pools/manager.py` returns nothing.

### 4.6 The generalist slot is a dice roll, and the spread is 8.7x max-to-min

`mahavishnu/core/merge_to_main.py:878` is
`generalist = random.choice(generalist_pool)`. Measured on one branch
and one diff: 399.4s, 378.5s and 3277.2s across three draws. Sorted,
that is 378.5s, 399.4s and 3277.2s, so the median draw is 399.4s. The
spread is **8.7x from the fastest draw to the slowest** (3277.2 / 378.5)
and **8.2x from the median draw to the slowest** (3277.2 / 399.4). The
sample is three draws on one diff, so the figure describes that branch's
experience and not the fleet's. The review's cost is dominated by which
agent the dice land on, and a recorded rotation does not make that
spread smaller — it makes the choice attributable: the generalist is on
the record, so the spread can be read off it rather than re-measured.

### 4.7 The review always runs, and the index's numbers are not measurements

Stage 2 runs whenever `review_mode != "none"`; nothing on `main` writes
`.review-state.json` in production today — `write_review_state`
(`mahavishnu/core/merge_to_main.py:626`) and `make_review_state`
(`:492`) have no production caller, only tests write the file, and
`_write_sticky_failure_marker` (`:3225`) only updates a file that
already exists — so nothing is read to decide where to start either,
and the invocation after a stage-3 gate failure re-reviews a tree that
has not changed. That is Merge Review Convergence Phase 2, unlanded.

At `main` on 2026-12-11, `docs/plans/EXECUTION_INDEX.md` held 46 ranked
rows with **five** distinct Score values (0.875 on 25 rows, 0.924 on 9,
0.827 on 9, 0.972 on 2, 0.455 on 1) and Confidence `1.000` on 45 of 46.
This branch's own regenerated index holds **47** rows, the extra one
being this plan, so those figures describe `main` and not the index as
this branch renders it. The 2026-11-29 audit raised this as finding 4
and closed it **as a disclosure**: the legend says the score is a rule.
The consequence is concrete — the index ranks the adoption plan that
carried Phase C 24th of 47 and cannot say why.

### 4.8 Review cost grows with the branch

Each round's fixes enlarge the surface the next reviewer must re-derive.
`critical-audit-specialist` took 271s early in a review loop and 2369s
at round nine. The lever already identified is a recorded sweep list a
reviewer can trust.

### 4.9 Pax will not load a skill whose name is not its directory's name

Observed on 2026-12-11, starting Pax in this repo: **19 skills are
skipped**, every one of them a workflow playbook, with
`Invalid skill name 'workflows:monitoring:adoption-analytics' ... expected at most 64 lowercase Unicode letters or numbers and single hyphens`.

`pydantic_ai_harness.skills._loader:423-438` (`_validate_name`) rejects
any name that is not lowercase alphanumerics and single hyphens, at most
64 characters, without a leading or trailing hyphen or a `--`. Then
`parse_skill` (`:441-450`) adds a second rule: **when `name:` is present,
the normalised name must equal the normalised parent directory name**, or
the skill is an error. The directory names are almost all the hyphenated
slugs (`adoption-analytics`, `task-orchestration-review`), so the only
name a skill can carry and still load is its directory's — **except the
catalog's**, whose directory is `WORKFLOW-CATALOG`. An upper-case name
fails the first rule, so no `name:` value makes that directory loadable:
its own spelling is rejected, and the lower-case spelling is rejected by
the second rule. The directory itself has to be renamed, which is why
Phase A1b carries a rename and not only a `name:` change.

Two facts bound the fix:

- **The skills loader does use PyYAML** (`_loader.py:22`, `:268`). The
  8 folded `description: >-` blocks in `.claude/skills/` are therefore
  **not** a problem, unlike the agent estate's. Phase A1 stays about
  agents.
- **`.agents/skills/` is already clean**: 24 skills, none with a colon
  name. The 19 playbooks live only in `.claude/skills/`, so under Pax the
  fleet's entire workflow-playbook layer is invisible while the rest of
  the skill estate loads.

Every one of the 19 already carries a `category:` field
(`monitoring`, `deployment`, `maintenance`, `automation`, `workflow`),
so the namespace survives the rename in a field both harnesses ignore
rather than in the name.

The cost is a reference sweep: 25 tracked files name a playbook by its
namespaced name (76 occurrences of the 19 names), measured at base commit
`991eee8a7`;
`workflows:monitoring:task-orchestration-review` appears 12 times. Only
one non-Markdown file does —
`tests/unit/test_workflow_skills.py`, which pins the 19 names on purpose
and whose docstring says a rename "breaks every reference to it across
the fleet". That test is the guard, and it must be updated deliberately
rather than satisfied.

### 4.10 A hung reviewer costs the round, and a leaked slot outlives it

**Renumbered on 2026-12-11.** This finding was §4.5, which collided
with the `## 4.5 Requirements` section below and made every "§4.5"
reference in the plan ambiguous. The Requirements heading is the
template's and stays; this finding moves to the end of §4.

`run_review` blocks on `future.result()` for all three reviewers before
printing a verdict, so one hung reviewer makes the round silent rather
than partial. The slot the review dispatch holds does **not** live in the
dispatcher — `mahavishnu/core/merge_review_dispatcher.py` has no slot
acquire or release of its own. The slot is the server's:
`_acquire_concurrency_slot` (`mahavishnu/mcp/tools/pool_tools.py:847`,
`gate.try_acquire` at `:793`) takes it and the dispatch tool's
`finally:` (`:1925-1928`) releases it through `_release_concurrency_slot`
(`:813`). That `finally:` is not reached when a dispatch hangs, so the
slot stays taken for as long as the dispatch does: the worker execute
timeout reaches the pool as `task["timeout"]`
(`mahavishnu/mcp/tools/pool_tools.py:459`), so the slot usually comes
back when that timeout fires rather than being held for the life of the
process. Eight slots held at once saturated the bucket and every later
dispatch was refused in about 6.5 seconds. The counter the slot is
taken from is `mahavishnu/core/concurrency_gate.py` (`try_acquire` at
`:52`, `release` at `:68`) — per-process, with no lease, so a slot that
is never released is gone for the life of the process.

The round's wait is bounded by the earlier of the two budgets: the
wedged dispatch's own `REVIEW_DISPATCH_TIMEOUT` (3600 s) or the stage
budget `REVIEW_STAGE_TIMEOUT_SECONDS` (7200 s), and the capture's
one-second polling granularity (`_POLL_INTERVAL_SECONDS = 1.0`,
`mahavishnu/workers/shell_backend.py:60`) puts a one-second floor under
the join.

## 4.5 Requirements

> **Declared incrementally, one commit at a time.** The
> `requirements:` frontmatter key is authoritative, and
> `scripts/audit_requirements.py` exits **1** on an orphan (a declaration
> with no marker in code) and on a phantom (a marker with no
> declaration). So an ID is declared in the frontmatter by the commit
> that implements it, in the same commit that adds its `# req:` marker,
> and not before — the IDs below are RESERVED until their commit lands.
>
> **This plan therefore shipped with no `requirements:` block at all; it now
> carries the IDs whose markers have landed.** The block is added one ID at a
> time, by the commit that adds that ID's marker. Declaring all nine up front
> orphans the eight the first commit does not implement — the audit exempts
> a plan only while its whole table is unreferenced — so the audit would
> exit 1 from the first phase onwards, and a phase's own exit criterion
> ("the audit exits 0") could not be met on its branch. This is the pattern
> `docs/plans/2026-11-21-merge-review-convergence.md` §4.8 uses: the
> declaration is per phase, with the table of which commit declares
> which IDs.
>
> **The ordering: this plan lands first.** A phase's `# req:` marker
> is a declaration's counterpart only if the plan that declares it is
> on the branch that carries the marker. So this plan merges to
> `main` **before** the phase branches are cut, and a branch already
> cut is rebased onto that merge: every phase branch then carries
> this file, and the branch's merge-preparation commit adds the
> marker **and** the `requirements:` frontmatter declaration to this
> plan's file in the same commit. A branch cut from the pre-merge
> base would carry the marker without the declaration, the audit
> would read it as a phantom and exit 1, and the phase's own exit
> criterion ("the audit exits 0") could not be met.

One consequence was visible in the corpus while the block was absent: the
execution index's surface rule reads a plan with no `requirements:` block
as `analysis` (`mahavishnu/plan_execution_index/surfaces.py:153-157`), so
this plan's row in `docs/plans/EXECUTION_INDEX.md` rendered as `analysis`
instead of `single-repo implementation`. That rule is the index's
heuristic for "work that has not been decomposed yet", and a plan that has
not declared its IDs yet reads as undecomposed. The block is now present,
so this plan's row again renders as `single-repo implementation`;
correcting the heuristic is separate work.

| Commit | Declares | Marker added in the same commit |
|---|---|---|
| Phase A1 | `REQ-PAXADOPT-001` | `# req: REQ-PAXADOPT-001` |
| Phase A1b | `REQ-PAXADOPT-003` | `# req: REQ-PAXADOPT-003` on `tests/unit/test_workflow_skills.py`, with the declaration in this plan's frontmatter, in the A1b branch's merge-preparation commit (Phase A1b task 5) |
| Phase A2 | `REQ-PAXADOPT-002` | `# req: REQ-PAXADOPT-002` |
| Phase B1 | `REQ-REVECON-001` | `# req: REQ-REVECON-001` on `ReviewCost` and `parse_review_cost` in `mahavishnu/core/merge_review_dispatcher.py` |
| Phase B2 | `REQ-REVECON-004` | `# req: REQ-REVECON-004` on `ConcurrencyLease` in `mahavishnu/core/concurrency_gate.py` and `_abandoned_record` in `mahavishnu/core/merge_to_main.py` |
| Phase B3 | `REQ-REVECON-002` | `# req: REQ-REVECON-002` on `read_review_generalist` and `select_generalist` in `mahavishnu/core/merge_to_main.py` |
| Phase B5 | `REQ-REVECON-003` | `# req: REQ-REVECON-003` |
| Phase B6 | `REQ-REVECON-005` | `# req: REQ-REVECON-005` |
| Phase B4 | `REQ-MERGEREV-002`, `REQ-MERGEREV-003`, `REQ-MERGEREV-004` | declared in `docs/plans/2026-11-21-merge-review-convergence.md`'s frontmatter, not this plan's |

Every row's declaration lands in **this plan's** frontmatter, on that
phase's branch, in the merge-preparation commit that adds the marker —
which is why each phase branch carries this plan (see the ordering rule
above). The B4 row is the exception: its IDs belong to the convergence
plan's frontmatter, and that plan is what B4's branch must carry.

The table below is the human-readable mirror of that list: the IDs, what
each one requires, and the phase that implements it.

| ID | Requirement | Phase |
|---|---|---|
| `REQ-PAXADOPT-001` | An agent file's frontmatter parses under a reader with no YAML library | A1 |
| `REQ-PAXADOPT-002` | A Pax run's events reach the Bodai event bus | A2 |
| `REQ-PAXADOPT-003` | A skill's name is its directory's name, so Pax can load it | A1b |
| `REQ-REVECON-001` | A review dispatch's record carries its token usage, cost, duration and turn count | B1 |
| `REQ-REVECON-004` | A hung reviewer costs one concurrency slot and a partial verdict, not the round | B2 |
| `REQ-REVECON-002` | The generalist reviewer is chosen by a recorded rotation, not by chance | B3 |
| `REQ-MERGEREV-002` | The review state records the tree hash and base SHA that were reviewed | B4 (declared in the convergence plan's frontmatter when its commit lands) |
| `REQ-MERGEREV-003` | The ensemble review is skipped when the reviewed tree and the merge base are unchanged since the last passing review | B4 (same) |
| `REQ-MERGEREV-004` | A re-review after findings are addressed checks those findings rather than the whole diff | B4 (same) |
| `REQ-REVECON-003` | A branch carries a sweep list a reviewer can trust instead of re-deriving the diff | B5 |
| `REQ-REVECON-005` | The execution index publishes no number that is not a measurement | B6 |

Phase A0, A3 and A4 deliver documents and operator settings, not code,
and declare no requirement ID.

## 5. Implementation Phases

Each phase below is one branch and one worktree under
`~/.local/state/mahavishnu/worktrees/mahavishnu/`, merged to local `main`
by squash-merge after `crackerjack run -v -f`. **The push is the
operator's.** Phases in the same "wave" touch disjoint files and may run
in parallel; a phase names the wave it belongs to.

### Wave 1 (parallel)

**Current handoff (2026-12-14; updated 2026-12-24):** A0/A4, A1, A1b and
A2 are on local `main` (`b7a1815f`, `7a237706`, `df8deaab`, `a0dd4acc`),
and B1–B3 landed on local `main` at `292375181`. B4 (convergence
Phases 2 and 3) landed on local `main` at `9be988931`. Convergence Phase
4 landed on 2026-12-24: the steering request is a **file the reviewer
polls for**, not an in-flight channel, because the review pool's worker
is one-shot (`terminal-claude` today, `terminal-pax` forward) and the
dispatch holds no handle to the running worker — see
`docs/decisions/2026-12-24-review-steering-channel.md` and the
convergence plan's Phase 4. The worktree smoke verified the local operator model
and Kit recall for Vishnu, not fleet-wide trust or the service account
environment. Before B5's value is called measured, verify a readable
persisted record and a real captured review; fixture coverage is not
spend evidence. B5's sweep-list code and tests are merged on local main
at `69c5b16f1` (anchored review sweep list, `REQ-REVECON-003`); its live
acceptance measurement — the same diff reviewed with and without the list
over at least three rounds each, compared against B1's baseline — is
operator-run and still open. The measurement runbook is
`docs/runbooks/review-sweep-list-measurement.md`. B6's generator, rendering and
spec changes already landed on `main` via direct commit `0a239c065` and
merge record `360be9727`; its candidate branches
(`fix/execution-index-honest-ranking`, `integrate/honest-ranking`) are
stale and superseded — do not merge, reuse or delete them. Remaining
plan work is B5's live measurement; the pre-existing
missing frontmatter declarations and markers for `REQ-REVECON-001`,
`002` and `004` were added on 2026-12-24. The A1/A1b paths in the
table below are historical branch touches; the current Pax-preferred
estate to verify/sync is `.agents/agents/` and `.agents/skills/`.

| Phase | Branch | Touches |
|---|---|---|
| A0, A4 | `docs/pax-adoption-and-review-economics` | `docs/decisions/`, this plan |
| A1 | `fix/agent-frontmatter-yaml-less-reader` | `.claude/agents/` (historical branch path; verify/port to Pax-preferred `.agents/agents/`), `scripts/agent_metadata_audit.py` — and, on the A1 branch, the audit's scan is extended to `mahavishnu/mcp/agents/`: A1 adds `AGENT_DIRS` to `scripts/tool_frontmatter_validator.py`, so the audit reads one estate list, not two. Both are now on local `main` |
| A1b | `fix/skill-names-match-directories` | `.claude/skills/*/SKILL.md` (historical branch path; verify/port to Pax-preferred `.agents/skills/`), `tests/unit/test_workflow_skills.py`, and the ~5 documents that name a playbook |
| A2 | `feat/hook-bridge-pax` | `mahavishnu/bodai_hook_bridge.py`, its tests |
| B1, B2, B3, B4 | `feat/review-economics` | `mahavishnu/core/merge_review_dispatcher.py`, `mahavishnu/core/merge_to_main.py`, `mahavishnu/mcp/tools/pool_tools.py` and `mahavishnu/core/concurrency_gate.py` (B2's slot half), their tests, the convergence plan's frontmatter |

B1 to B4 share one branch deliberately: they edit the same two modules,
and four separate branches would buy four ensemble reviews of the same
files. One branch, sequential tasks, one review.

### Wave 2 (after B1 lands)

| Phase | Branch | Why it waits |
|---|---|---|
| B5 | `feat/review-sweep-list` | The sweep list's value is a measured claim; B1 is what makes it measurable. |

### Wave 3 (after this plan merges)

| Phase | Branch | Why it waits |
|---|---|---|
| B6 | a fresh branch, cut after the generator change has landed on `main` | A branch that changes the index generator cannot pass the pipeline's stage-3 check, and no single commit can satisfy it: the commit that changes the generator is the one the gate refuses. The operator's route, decided 2026-12-11, is stated in Phase B6's known blocker below. |

### Phase A0: Record the decision to adopt Pax without the pilot

**Goal:** the record says what was decided, what the pilot would have
measured, and what is accepted as unmeasured.

Write `docs/decisions/2026-12-11-pax-main-harness-adoption.md` with:
the operator's decision of 2026-12-11; the four paired task cases and
the decision rule Phase C would have applied; the risks that decision
accepts (agent routing, MCP profile fidelity, worktree isolation and
session-import fidelity are now unmeasured by a paired comparison); what
replaces the pilot's gates (Phases A1 to A3 of this plan, with the
`bodai`-over-MCP rule of `2026-11-28-pax-and-bodai-memory.md` carried by
Phase A3's mount task); and the
rollback signal (a required operator control that cannot be reproduced,
or a session that reads outside the workspace). Mark Phase C of the
adoption plan as **superseded by operator decision** in that plan's
phase table, and add this plan to its `related:` list.

**Integration Contract**

- **Triggered from**: the operator's decision of 2026-12-11.
- **Returns to / updates**: `docs/decisions/`, the adoption plan's
  Phase C row and `related:` list.
- **Demonstrable by**: the decision record names all four pilot cases
  and the rule, and the adoption plan no longer presents Phase C as
  ready work.
- **Rollback signal**: the operator reinstates the pilot; the record is
  then `superseded_by` a new one.
- **Observability added**: none (rationale: a decision record is its own
  evidence).
- **Fulfils**: n/a — documents only.

### Phase A1: An agent file's frontmatter parses under a reader with no YAML library

**Goal:** every agent file in the estate is readable by
`_parse_frontmatter` in `pydantic_ai_harness/sub_agents/_disk.py`, with
the description the file actually carries.

This is Phase R tasks 1, 2, 3 and 5 of the adoption plan, with task 4
out of scope, and with **task 2's spelling change deferred** (see the
ruling below). The folded-block question is **decided: option (a)**,
normalise to a single-line scalar. With Pax as the main harness the
reader is no longer hypothetical, so option (b)'s "require every reader
to use a YAML parser" is not available to us.

**Ruling: the `tools:` to `allowed-tools:` rename is deferred.** Two
reasons, and either alone is sufficient. First, it is not a Pax
requirement: `_parse_tools` in `pydantic_ai_harness/sub_agents/_disk.py`
reads `tools` **or** `allowed-tools`, so the bare-`tools:` agent files
load correctly today and the rename buys the fleet a convention, not a
capability. Second, rewriting tool-restriction frontmatter is a
change to agent permission configuration, and the permission classifier
declined it on 2026-12-11 as needing the operator's explicit
confirmation. The operator's grant of that day covers removing unserved
tool names from agent definitions, not renaming the key. When the
operator confirms the rename, it returns as its own small change with the
validator rule that makes bare `tools:` an error.

Tasks:

1. Convert the folded `description: >-` blocks in `.claude/agents/` to
   single-line scalars, joining the folded lines with a single space.
   There are 56 of them, in 58 files. The result must round-trip: a YAML
   parser must read the same string the harness reader reads. **Touch
   nothing but the `description:` value**: no `tools:` key, no body, no
   directory.
   `mahavishnu/mcp/agents/` is read by the same reader, and **extending
   the audit's scan to it is part of this phase's work on the A1 branch**:
   A1 adds `AGENT_DIRS` to `scripts/tool_frontmatter_validator.py` — the
   one list that names both agent directories — and
   `scripts/agent_metadata_audit.py` reads that list at call time through
   `default_agents_dirs()`. Both symbols are now on local `main`. The
   second directory had
   **nothing to convert**: its three files (`mahavishnu-specialist.md`,
   `pool-router-agent.md`, `workflow-monitor.md`) already carry
   single-line scalar descriptions.
2. Add the folded-scalar guard to the two readers of the agent estate,
   and to **no other scan** — no other script checks the fleet for the
   form. The guard's home is `scripts/tool_frontmatter_validator.py`,
   which owns the estate's list: A1 adds `AGENT_DIRS` to it, so the two
   agent directories are written down in one place, and
   `scripts/agent_metadata_audit.py` reads that list at call time
   through `default_agents_dirs()`. The validator checks the estate
   (`find_block_scalar_values`, `check_agent_frontmatter`) and the audit
   reports the same form over the files it loads
   (`find_block_scalar_frontmatter`, `check_block_scalars`), so both
   scans of the estate catch it — one estate, one guard.
   The validator's **skills** scan is untouched: its known commands
   still read `.claude/skills`, where 8 folded `description: >-` blocks
   are legitimate and the skills loader reads them with PyYAML, so a
   folded-scalar rule over the skills would fail the estate for no
   benefit. What is new in its `main()` is that with no arguments it
   checks the agent estate and exits on the estate's state, where
   before it printed its usage and exited 1.
3. Record the convention in
   `docs/decisions/frontmatter-tool-restriction-convention.md`: that both
   `tools` and `allowed-tools` are read by the harness and the fleet
   keeps the spelling it has until the rename is confirmed; the value
   vocabulary; the guard's home (the two readers of the agent estate);
   and the answer to the 47-unrestricted-agents question (which stays a
   **report**, not an error).
4. Add the mirror reader and its guard.
   `scripts/tool_frontmatter_validator.py` carries a mirror of the
   harness's own reader — `read_frontmatter_without_yaml`, a
   line-for-line port of `_parse_frontmatter`
   (`pydantic_ai_harness.sub_agents._disk:77-108`): partition each
   line on its first `:`, strip one layer of matching quotes, and read a
   block list of `- item` lines under a key whose value is empty. The
   mirror is what the estate's readers report the harness *would* read,
   so a folded description is shown as the literal `>-` rather than
   merely described.
   `tests/unit/scripts_tests/test_agent_frontmatter_readability.py`
   asserts the mirror against a committed fixture of expected outputs
   (`tests/fixtures/agent_frontmatter/reader_cases.json`), and the
   fixture is committed alongside the test, so the expectation is
   reviewable rather than recomputed at run time.

**Why the guard is a mirror and not an import.** `pydantic_ai_harness`
is not a dependency of this repository: `uv.lock` carries no such
package, and the `ai` group carries only `pydantic-ai-slim` (`~=2.79`).
It cannot be added as one either — the harness pins its matching
`pydantic-ai-slim` exactly (`==2.80.0` at harness 0.80.0, `==2.81.0`
at 0.81.0), so taking it as a dependency would make the fleet's own
pydantic-ai resolution a side effect of the harness's version. A test
that imported the harness's
`_parse_frontmatter` would therefore either fail collection for the
whole suite in CI, or be skip-guarded and prove nothing. The mirror and
its fixture always run; the cross-check against the real reader is an
`importorskip`, so it runs wherever the package happens to be
importable — the operator's machine, not CI.

**Exit criteria:** `python scripts/agent_metadata_audit.py` passes on
the converted agent estate and fails on a file carrying a folded
description; `python scripts/tool_frontmatter_validator.py` exits 0 on
the converted agent estate — on the A1 branch it checks the agent
estate, so it fails where the audit fails, and its skills scan is
unchanged; `pytest tests/unit/scripts_tests/test_agent_frontmatter_readability.py`
passes — the mirror reader parses the converted estate into the
committed fixture's expected outputs, and the `importorskip` cross-check
against the installed `pydantic_ai_harness` agrees with the mirror
wherever that package happens to be importable.

**Integration Contract**

- **Triggered from**: `scripts/agent_metadata_audit.py` and
  `scripts/tool_frontmatter_validator.py`, and any harness
  that reads the estate's Markdown agent files, which now includes Pax.
- **Returns to / updates**: `.claude/agents/*.md`,
  `scripts/agent_metadata_audit.py`, `scripts/tool_frontmatter_validator.py`,
  the mirror reader's guard test and
  its fixture, the new decision record.
- **Demonstrable by**: the audit script's exit code on the estate (0)
  and on a folded-description fixture (non-zero),
  `scripts/tool_frontmatter_validator.py` exiting 0 on the converted
  estate, and the mirror-reader guard test.
- **Rollback signal**: an agent's description changes meaning after the
  join, or the audit script's failure count on the estate stops being
  zero.
- **Observability added**: the audit script's count of unrestricted
  agents is reported, so "how many agents can touch the fleet" is
  answerable from the repo.
- **Fulfils**: `REQ-PAXADOPT-001`.

### Phase A1b: A skill's name is its directory's name

**Goal:** At the time A1b ran, Pax loaded the skills under
`.claude/skills/`; the rename below landed on that copy. At the 2026-12-21
refresh the Pax-preferred estate is `.agents/skills/` (51 skill
directories, with `.agents` ahead of `.claude`); verify the same directory/
name rule there and keep the legacy `.claude/skills/` copy synchronized if
it is retained. The original 43-skill count and `tools/` note describe the
historical `.claude/skills/` directory.

Set each of the 19 playbook `name:` values to its parent directory's name
(`workflows:monitoring:adoption-analytics` becomes `adoption-analytics`).
The `category:` field each already carries keeps the namespace, so nothing
structural is lost. Then sweep every reference: 25 tracked files name a
playbook by its namespaced name, measured at base commit `991eee8a7`, and
`tests/unit/test_workflow_skills.py` pins the 19 names deliberately.

Tasks:

1. Rename the 19 `name:` values to their directory names. Do **not** touch
   `description:`, `category:`, the body, or the directory layout — with
   one exception, below. The guard test pins the directory depth, and a
   playbook nested deeper than one level is invisible to Claude Code's
   loader.

   **The one exception is the catalog's directory.**
   `.claude/skills/WORKFLOW-CATALOG` becomes
   `.claude/skills/workflow-catalog`. The rename is not cosmetic: the
   loader rejects an upper-case name in either position.
   `_validate_name` (`pydantic_ai_harness.skills._loader:423-438`)
   refuses any name that is not lowercase alphanumerics and single
   hyphens, and `parse_skill` (`:441-450`) then requires `name:` to
   equal the parent directory's name. A directory called
   `WORKFLOW-CATALOG` therefore cannot load under any name: its own
   spelling fails the first rule, and the lower-case spelling fails the
   second. Only the directory's own rename makes it loadable, and the
   phase's task review verified that against the loader's source. It is
   the only upper-case directory among the 19 — the other 18 are already
   valid names — and no other directory moves.

2. Update `tests/unit/test_workflow_skills.py`'s pinned name list and its
   docstring, which currently says a rename "breaks every reference to it
   across the fleet". Two things change with the names, and the test has
   to change with them. The selector `_workflow_skill_files()` (around
   lines 95-107) finds the playbooks by `name.startswith("workflows:")`,
   and after the rename no name carries that prefix: the selector returns
   zero files, only the count assertion fails, and nothing selects the
   playbooks at all. So the selector is rewritten to select the
   playbooks without depending on the old prefix, and the pinned set of
   playbook directories it compares against is updated for the catalog's
   rename. And the test asserts the thing it does not assert today: that
   each playbook's `name:` equals its parent directory's name, that every
   playbook directory is a name the loader accepts (lowercase
   alphanumerics and single hyphens, at most 64 characters), that the
   pinned catalog directory is `workflow-catalog`, plus that a
   description is present. A test that simply accepts the new names
   without asserting the directory match is a weaker guard than the one
   it replaces.

3. Sweep the references in the other ~5 documents. A reference that still
   names `workflows:monitoring:task-orchestration-review` after the rename
   is a dangling invocation, which is the failure the guard test was
   written against.

4. Update the sentence in `.claude/CLAUDE.md` that defines the playbooks as
   "the skills whose `name:` starts with `workflows:`".

5. **The requirement marker and its declaration have a carrier.** This
   plan started without any requirement ID declared (§4.5 Requirements),
   and an ID is declared in the frontmatter by the commit that adds its
   `# req:` marker. So the rename commit itself adds neither — but the
   A1b branch's **merge-preparation commit** carries both: the
   `# req: REQ-PAXADOPT-003` marker on
   `tests/unit/test_workflow_skills.py`, and the `REQ-PAXADOPT-003`
   declaration in this plan's frontmatter, in the same commit. The
   marker and the declaration land together, so the audit never sees a
   declaration without a marker, nor a marker without a declaration.
   That commit needs this plan's file on the branch, so the A1b branch
   is cut from `main` **after this plan merges**, or rebased onto that
   merge (§4.5's ordering rule).

**Exit criteria:** `pytest tests/unit/test_workflow_skills.py` passes;
`grep -rn "^name: .*:" .claude/skills/*/SKILL.md` returns nothing; no file
in the repo names a playbook by a name that no longer exists; the
catalog lives in `.claude/skills/workflow-catalog/` and **every**
playbook directory is a name the loader accepts — lowercase
alphanumerics and single hyphens, at most 64 characters
(`_validate_name`, `pydantic_ai_harness.skills._loader:423-438`) —
so a Pax start skips no skill; and, after the merge-preparation commit,
`python scripts/audit_requirements.py` exits 0 — that commit adds
`REQ-PAXADOPT-003`'s marker and its declaration together, so the audit
reports neither an orphan nor a phantom.

**Integration Contract**

- **Triggered from**: any harness that reads `.claude/skills/`, which now
  includes Pax.
- **Returns to / updates**: the 19 `SKILL.md` files, the catalog's renamed
  directory, the guard test, and every document that names a playbook.
- **Demonstrable by**: a Pax start that skips no skill, and the guard test
  passing on the renamed estate.
- **Rollback signal**: a playbook invoked by its old name stops resolving,
  or a reference is left naming a name that no longer exists.
- **Observability added**: none beyond the guard test (rationale: the
  loader's own skip message is the signal).
- **Fulfils**: `REQ-PAXADOPT-003` — declared in this plan's frontmatter
  and marked on `tests/unit/test_workflow_skills.py` in the A1b
  branch's merge-preparation commit.

### Phase A2: The hook bridge knows `pax`

**Goal:** a Pax event reaches the handler that matches it instead of the
unknown fallback — so the pre-tool guard runs for a Pax tool call — and
`pax` is declared in the bridge's published harness vocabulary, which no
consumer recognises today.

Add `pax` to the harness vocabulary in `mahavishnu/bodai_hook_bridge.py`:
the `handle()` docstring at `:658`, and the event map for whichever
events Pax emits. Establish which events those are by reading the
installed `pydantic_ai_pax` source (0.81.0 as of 2026-12-13), not by
assuming they match Claude's. `handle()` must keep accepting an unknown
string — the
decision record's rule 3 is explicit that validation is not the fix, and
adding it would break existing callers.

**Exit criteria:** a test asserts that each of Pax's four event names
resolves to its counterpart handler — `before_tool` to the pre-tool
handler, `after_tool` to the post-tool handler, `turn_start` to the
user-prompt handler, `turn_end` to the stop handler — and that the
pre-tool guard runs for a Pax tool call, so a blocked call exits 2. The
test lives in `tests/unit/test_bodai_hook_bridge.py` on the A2 branch,
and it failed before A2 landed. The mapping is now on `main`. The
blocked-path test injects a guard verdict; the installed default
`license_guard` is permissive. Do not claim a live veto until the approved
project hook and a real policy are tested with denied and allowed calls.
A `harness="pax"` envelope alone proves neither mapping nor enforcement.

**Integration Contract**

- **Triggered from**: a Pax session's hook invocation.
- **Returns to / updates**: the Bodai event bus, via the bridge's
  existing publish path.
- **Demonstrable by**: the new test — each of Pax's four names reaches its
  counterpart handler, and a blocked Pax tool call exits 2 — and a
  published envelope carrying `harness: "pax"`.
- **Rollback signal**: an existing harness's events change shape, or the
  bridge starts rejecting a harness value it used to accept.
- **Observability added**: the `harness` dimension on bus events, which
  is what makes a Pax session visible at all.
- **Fulfils**: `REQ-PAXADOPT-002`.

### Phase A3: Operator settings — the read scope, the trust, the model

**Goal:** Pax's read scope is the workspace, each repo is trusted by the
operator, a model is configured, and the `bodai` server is mounted so a
Pax agent can reach the Kit's memory.

This phase is the **operator's to perform**; the agent prepares the exact
settings and verifies afterwards. Nothing here is a code change.

1. Set `repo_context.walk_up_roots` to `[]` (scan only the workspace) or
   turn `repo_context.walk_up` off. A Pax run in `~/Projects/mahavishnu`
   loads instruction files from every directory up to the operator's home
   until this is done. **On this machine it already reads `[]` (re-read
   2026-12-13), so this step is a verification.**
2. Grant workspace trust per repo. Trust is an operator accept in Pax and
   cannot be granted by writing a file. **This repository is trusted
   (re-read 2026-12-13); every other repo still needs the accept.**
3. Configure the model. At the 2026-12-11 reading `models` and `accounts`
   were empty, so Pax had nothing to run; at the 2026-12-13 re-read two
   models are configured and neither is the fleet's MiniMax route. The
   fleet's MiniMax key is in the environment and the native routing
   service is the intended gateway
   (`docs/decisions/2026-11-27-native-llm-routing-service.md`).
4. Leave `run.permissions` at its `auto` default unless the operator
   wants `read-only`.
5. **Mount the `bodai` MCP server for Pax, explicitly.** Pax reads
   neither `.mcp.json` nor Claude Code's marketplace manifests, so the
   server that carries the Kit's memory has to be declared in Pax's own
   configuration: the stdio server at
   `~/Library/Application Support/Kit Personal/bin/bodai-mcp.sh`
   (rule 1 of `docs/decisions/2026-11-28-pax-and-bodai-memory.md`).
   Until it is mounted, a Pax agent has no Kit memory tool at all —
   `recall`, `remember`, `commit`, `trace` and `about` are the Kit's own
   calls, and nothing re-implements them against the Kit's schema.

**Exit criteria:** a Pax run in a repo worktree reports no instruction
file above the workspace, and a model answers; and the same run's tool
list carries the `bodai` server, with a `recall` answered **from the
Kit**, not from a local cache.

**Integration Contract**

- **Triggered from**: the operator, in Pax.
- **Returns to / updates**: `~/.config/pydantic-ai-pax/config.db` and
  Pax's own MCP server configuration, both of which are outside every
  repository.
- **Demonstrable by**: the run's reported repo context, a model
  response, and a `recall` answered from the Kit.
- **Rollback signal**: a run cannot find the repo's own instruction
  files after the scope is narrowed.
- **Observability added**: none (rationale: operator settings, not
  fleet telemetry).
- **Fulfils**: n/a — no code.

### Phase A4: Settle the Oneiric-Pax bridge

**Goal:** a decision record says whether Oneiric adapters are exposed to
Pax, and if so how.

This phase is complete on local `main`. The decision is recorded in
`docs/decisions/2026-12-11-oneiric-pax-bridge.md`: no new plugin;
models use native routing and tools and governed memory use MCP. A bridge is a new surface with its own
trust and versioning questions; "no bridge" is a legitimate outcome and
must be recorded as one.

**Integration Contract**

- **Triggered from**: the absence of any record, found on 2026-12-11.
- **Returns to / updates**: `docs/decisions/`.
- **Demonstrable by**: the record names the options and one decision.
- **Rollback signal**: the operator chooses differently; the record is
  superseded.
- **Observability added**: none (rationale: a decision record).
- **Fulfils**: n/a — documents only.

### Phase B1: A review dispatch's record carries what it cost

**Goal:** every review dispatch records its token usage, cost, duration
and turn count, so the rest of this plan's claims become measurable.

The stream's final `{"type": "result"}` event is already in the captured
pane. Extend the dispatcher's parse to read that event's usage, cost,
duration and turn-count fields and carry them on the dispatch's record,
with `None` for a field the event does not carry. A capture that was cut
short, or a worker that is not Claude Code, must yield `None` rather
than a guess. The record is what a later phase and the operator read; it
must not change the verdict path.

**Exit criteria:** a test feeds a fixture built from the installed
Claude Agent SDK's wire parser, carrying a result event, and asserts
all four fields on the record; a test feeds a truncated capture and
asserts `None` for each; the verdict parser's existing tests still pass
unchanged. **A live recorded capture is not part of the criterion**:
no captured result line exists on this machine (the known gap below), so
the fixture is the criterion's input, and a real captured line closes
the gap rather than the criterion.

**Two known gaps, recorded in review on 2026-12-11.** First, nothing
persists the record: `make_review_state` has no production caller, so the
measurement lives in `run_review`'s return and a stderr block, and on the
MCP and hook path the operator sees nothing. Persistence lands with
Phases B3 and B4, which both write `.review-state.json`; until then the
record is read by later phases, not by the operator. Second, no live
captured result line exists on this machine, so the fixture is built from
the installed Claude Agent SDK's wire parser rather than from an emitted
event. One real captured line closes that.

**Integration Contract**

- **Triggered from**: every review dispatch, through
  `mahavishnu/core/merge_review_dispatcher.py`.
- **Returns to / updates**: the dispatch's record, and the merge
  pipeline's review-stage output.
- **Demonstrable by**: the two new tests, and a review record in a real
  merge carrying four measured fields.
- **Rollback signal**: a parse change alters a verdict, or a field reads
  as `0` where the event carried nothing.
- **Observability added**: per-dispatch usage, cost, duration and turns —
  the measurement this plan's other phases are judged by.
- **Fulfils**: `REQ-REVECON-001`.

### Phase B2: A hung reviewer costs one slot and a partial verdict

**Goal:** one wedged reviewer no longer silences a round or leaks a
concurrency slot for the life of the process.

Two defects, one phase: the concurrency gate's slot release must happen
on every exit path including a hang or a cancellation, and `run_review`
must return what the reviewers that did answer said, with the hung
reviewer named as a dispatch failure rather than as a verdict about the
code. A partial round must not aggregate to `pass` on the strength of
the reviewers that answered; the pipeline's existing fail-loud rule
applies. Note the interaction with Phase 1 of the convergence plan: a
dispatch failure is a retry, not a verdict, and a permanent failure
carries `DISPATCH_FAILED_PREFIX`.

**Exit criteria:** a test with one reviewer that never returns asserts
the round returns with the other two verdicts and the hung reviewer
named as a dispatch failure, and asserts the slot count returns to its
starting value; a test asserts a partial round does not aggregate to
`pass`.

**Where the slot assertion is tested, and what it covers.** The slot
count is a **gate-level** assertion: the test holds a real
`ConcurrencyGate` with a `CODE_GENERATION` limit and reads the counter
after the wedged dispatch, so what it proves is that the gate's
accounting is back where it started, not that the dispatcher's plumbing
is right. That fixture — and the lease it releases — are **B2's
deliverable on the `feat/review-economics` branch**: on `main` today
`tests/unit/test_merge_review_dispatcher.py` carries no gate-level
fixture, and `ConcurrencyGate` has no lease to release. The **production
path** is the release the dispatch tool's `finally:` performs,
`_release_concurrency_slot` in `mahavishnu/mcp/tools/pool_tools.py`, and
on that branch the same test file exercises that helper directly,
alongside the idempotent double-release and the reclaim of a slot whose
holder never releases.
`tests/integration/test_pool_concurrency_limit.py` covers the gate
itself and the dead `_enforce_concurrency_limit` path — it does **not**
cover the production dispatch path, and it is not the test that carries
this assertion.

**What B2 bounds, and what it does not.** B2 bounds the **slot** and the
**silence**: the concurrency slot is released on every exit path, so a
hung reviewer costs one slot and not the round, and the round's result
is partial with the hung reviewer named rather than absent. B2 does not
shorten the **wall clock**. The round waits until the wedged dispatch
gives up at `REVIEW_DISPATCH_TIMEOUT` (3600 s, in
`mahavishnu/core/merge_review_dispatcher.py`) or the stage budget
`REVIEW_STAGE_TIMEOUT_SECONDS` (7200 s, in
`mahavishnu/core/merge_to_main.py`) expires, whichever comes
first, and the capture's one-second polling granularity
(`_POLL_INTERVAL_SECONDS = 1.0`, `mahavishnu/workers/shell_backend.py:60`)
puts a one-second floor under the join. The shorter per-reviewer
deadline that would bound it is a deferred item (§3), because the number
to choose comes from B1's measured durations.

**Integration Contract**

- **Triggered from**: a review dispatch that hangs.
- **Returns to / updates**: the merge pipeline's stage-2 result, and the
  process's concurrency accounting.
- **Demonstrable by**: the two tests, and a review round that returns
  partial after one reviewer wedges.
- **Rollback signal**: a round that should block now passes on a partial
  answer, or a slot still leaks after a hang.
- **Observability added**: the hung reviewer's identity and elapsed time
  in the round's output.
- **Fulfils**: `REQ-REVECON-004`.

### Phase B3: The generalist reviewer is chosen, not rolled

**Goal:** the third reviewer slot stops being a dice roll: the generalist
is chosen by a recorded rotation, so the choice that carries the 8.7x
max-to-min spread is on the record and auditable.

Replace `random.choice(generalist_pool)` in
`mahavishnu/core/merge_to_main.py` with a **recorded rotation**: the
next generalist is the next entry in `AGENT_POOL` after the one used
last, and the choice is written into the review state so the next
invocation can read it. Keep `generalist_pool` as the parameter it
already is, so a caller can still pin it. A rotation is deterministic
and auditable; a pin by diff shape needs a classifier this plan does not
commission.

**What the rotation does and does not do.** It does not reduce the
spread: three draws on one diff measured 8.7x from the fastest to the
slowest, and a rotation over the same pool draws from the same range.
What it removes is the chance — the generalist is written to the review
state, so the cost a round paid is attributable to a named agent and the
spread can be read off the record instead of re-measured. The rotation's
scope is the worktree: the cursor is the `generalist` key in
`.review-state.json` at the worktree root, and stage 6 of the merge
pipeline removes that worktree, so the rotation advances across
consecutive review rounds **on one worktree** — a re-run after a rejected
review, a held-back push re-attempted, or a manual retry — and restarts
at the head of the pool in a fresh worktree.

**Exit criteria:** a test asserts two consecutive selections with the
same pool and the same state advance by one entry and wrap; a test
asserts an explicit `generalist_pool` of one entry still selects that
entry; the review state records the generalist used.

**Integration Contract**

- **Triggered from**: stage 2's reviewer selection.
- **Returns to / updates**: `.review-state.json`, and the review round's
  record.
- **Demonstrable by**: the rotation test, and two consecutive review
  rounds on the same worktree — a re-run after a rejected review, a
  held-back push re-attempted, or a manual retry — select different
  generalists, and the round after the pool's last entry wraps to the
  first. Across two merges in two worktrees the rotation restarts at the
  head of the pool **by design**. Cross-merge rotation requires the
  cursor to live somewhere that outlives the worktree; that is a
  separate phase.
- **Rollback signal**: the same generalist is selected twice in a row
  **on the same worktree** without the pool having one entry.
- **Observability added**: the generalist's identity per round, which
  with B1's duration makes the variance measurable.
- **Fulfils**: `REQ-REVECON-002`.

**What this phase activates.** Phase B3 makes `write_review_state` live
for the first time — until now it had no production caller at all, so
two previously-dormant mechanisms become reachable.

1. **The sticky-failure marker starts being written.**
   `_write_sticky_failure_marker` begins
   `if not state_path.exists(): return`, so it was a no-op in production
   because nothing ever created the file. Now, on a stage-4.5
   consolidation-gate hold-back, the marker is written. The marker sets
   `stage_failed` to `"stage_5_push_held_back_by_consolidation_gate"`,
   and `is_sticky_failed()` reads `stage_failed is not None` — so the
   SessionEnd hook starts skipping held-back worktrees until the user
   resolves one by hand. That is the decision doc's designed behaviour,
   but it has never actually happened before.

2. **A held-back sibling stops holding back other pushes.** The
   consolidation gate's sibling states (c) and (d) read the state file,
   and the marker is what reaches them.

The stage-2 write alone does **not** weaken the push hold-back: the
round's record carries `stage_failed=None` and an empty
`stages_completed`, so it satisfies neither (c) nor (d) and a sibling
falls through to the (a) checks exactly as it did with no state file at
all. It is the **marker** — written on the stage-4.5 hold-back path —
that reaches (c) and (d).

### Phase B4: Land Merge Review Convergence Phases 2 and 3

**Goal:** an unchanged tree is not re-reviewed, and a re-review answers
the findings it is answering.

**Ownership (2026-12-19):** `docs/plans/2026-11-21-merge-review-convergence.md`
is marked `partial` and defers Phases 2-3 to this phase; this is the single
owner of that work.

Implement Phase 2 and Phase 3 of
`docs/plans/2026-11-21-merge-review-convergence.md` as that plan
specifies them, including its exit criteria, its invalidation conditions
(tracked file changed, base moved, last verdict not a pass) and its
scaled threshold for a focused re-review. Add `REQ-MERGEREV-002`,
`REQ-MERGEREV-003` and `REQ-MERGEREV-004` to **that plan's** frontmatter
`requirements:` when the commit lands, and put one `# req:` marker per
ID in the code. The plan's Phase 2 task 2 is load-bearing: B3's
`record_review_round` writes `.review-state.json`, and this phase extends
that record with the tree hash, base SHA, verdict and open findings the
skip and focused re-review read.

**Exit criteria:** the convergence plan's own exit criteria for Phases 2
and 3; `python scripts/audit_requirements.py` reports no new
`REQ-MERGEREV` orphan or phantom (it still exits 1 on the two
pre-existing `REQ-MCP` orphans, `REQ-MCP-006` and `REQ-MCP-009`).

**Integration Contract**

- **Triggered from**: `run_pipeline`'s stage 2.
- **Returns to / updates**: `.review-state.json`, the merge pipeline's
  stage-2 decision, the convergence plan's frontmatter.
- **Demonstrable by**: a merge whose tree is unchanged since the last
  passing review dispatches zero reviewers; a re-review's prompt names
  the open findings as its primary question and still carries the diff
  as secondary context.
- **Rollback signal**: a needed review is skipped — the three
  invalidation conditions are the guard, and each needs its own test.
- **Observability added**: the reviewer-dispatch count per merge, which
  is Phase 3's own stated proxy.
- **Fulfils**: `REQ-MERGEREV-002`, `REQ-MERGEREV-003`,
  `REQ-MERGEREV-004`.

### Phase B5: A branch carries a sweep list a reviewer can trust

**Goal:** a reviewer stops re-deriving the diff each round.

A sweep list is a recorded, per-branch statement of what was already
examined and what was found, anchored to a commit, that a later reviewer
can trust instead of re-reading. It is the lever identified when
`critical-audit-specialist` went from 271s to 2369s across rounds.
Wave 2: B1's measurement is what tells us whether the list pays for
itself, so the list's shape is settled after B1 lands.

**Exit criteria:** the sweep list is written to the branch's review
artifacts and names its anchor commit and the files it covers; a test
asserts that a reviewer handed the list is given the list and does not
re-derive the diff, and that a reviewer handed no list derives it as
before; and a second round on the same branch reads the list the first
round wrote.

**Integration Contract**

- **Triggered from**: the review dispatcher's prompt builder.
- **Returns to / updates**: the branch's review artifacts, and the
  reviewer's prompt.
- **Demonstrable by**: the same diff reviewed with a list and without
  one, on the same branch, over **at least three rounds each**, with
  the elapsed time and token spend B1 measures compared against the
  baseline B1 recorded for that same branch before the list existed. A
  difference of one round is not a result.
- **Rollback signal**: a reviewer trusts the list and misses a defect
  the list claimed was examined.
- **Observability added**: the list's commit anchor and its age at each
  round.
- **Fulfils**: `REQ-REVECON-003`.

### Phase B6: The execution index publishes no number that is not a measurement

**Goal:** `docs/plans/EXECUTION_INDEX.md` stops publishing Score and
Confidence as numbers.

**Ruling.** Remove the **Score** and **Confidence** columns from the
rendered document and publish, in their place, the **Class** (the
priority class the plan's status maps to: critical, high, medium, low)
and the **Blockers** count (pending blockers). Update the legend so it
no longer explains a number that is not a measurement, and update the
two specs (`docs/specs/2026-11-23-execution-index-design.md`,
`docs/specs/2026-11-30-execution-index-consumable-surface-design.md`)
where they define the fields.

The MCP tool's output envelope is a **contract**: keep its `score` and
`confidence` fields, because removing a field from a served envelope is a
breaking change for every consumer, and add `priority_class` and
`pending_blockers` alongside them. Do not rename or drop an envelope
field in this phase.

The index stays advisory. Nothing in this phase makes it dispatch
anything.

**Exit criteria:** the regenerated `docs/plans/EXECUTION_INDEX.md`
carries no Score or Confidence column; `scripts/regenerate_execution_index.py --check`
exits 0; the MCP tool's envelope still carries `score` and `confidence`
and now also the two new fields; the tool-surface tests still pass.

**Interpretation, recorded 2026-12-11.** The Bundles table's Confidence
column is removed as well. The ruling named the ranked table's columns;
the exit criterion reads on the whole document, and the bundle values are
rule constants per signal (`0.90` / `0.80` / `0.70`), which is the defect
this phase exists to remove. `bundle.confidence` stays on the served
envelope, and the Shared-reasons cell still names the signal, so nothing
is lost. Re-adding the column is one line in `_bundles()`.

**Known blocker, found in review.** A branch that changes the index
generator cannot pass the merge pipeline's own stage-3 check.
`GENERATOR_INPUT_DIRS` (in `mahavishnu/core/merge_to_main.py`)
protects `mahavishnu/plan_execution_index/` and `mahavishnu/plan_index/`,
and `GENERATOR_INPUT_FILES` protects `scripts/regenerate_execution_index.py`
and `mahavishnu/core/task_ordering.py`. When a candidate's generator
inputs differ from the trusted checkout, stage 3 refuses and says "Land
the generator change on the target branch first, then rebase" — a
remediation no single commit can satisfy, because the commit that changes
the generator is the one the gate refuses. There is no bypass flag;
`--no-crackerjack` explicitly keeps this check.

**The route, decided by the operator on 2026-12-11.** The four generator
inputs the gate protects — `mahavishnu/plan_execution_index/`,
`mahavishnu/plan_index/`, `scripts/regenerate_execution_index.py` and
`mahavishnu/core/task_ordering.py` — and the regenerated
`docs/plans/EXECUTION_INDEX.md` are committed **directly to `main`** after
this plan's docs merge, so the trusted checkout carries the new generator
before any candidate branch is compared against it. A **fresh branch**
then carries the two specs
(`docs/specs/2026-11-23-execution-index-design.md`,
`docs/specs/2026-11-30-execution-index-consumable-surface-design.md`)
and the test files through the pipeline: no generator input differs from
the trusted checkout there, so stage 3 has nothing to refuse. The wave
table above carries B6 in Wave 3 for that reason.

**The route is a recorded exception, not a description that lives only
in this plan.** `docs/decisions/2026-12-12-execution-index-generator-direct-commit.md`
names it and amends the workflow decision
(`docs/decisions/2026-10-03-trunk-based-agent-review.md`, which points
at it): the scope is the generator and its inputs only, what verifies
the direct commit is the gate's static checks, the index's own tests
and the index check, and the SessionEnd hook and the
`mahavishnu_merge_to_main` MCP tool never take the path.

**Integration Contract**

- **Triggered from**: `scripts/regenerate_execution_index.py` and the
  `plan_execution` MCP tools.
- **Returns to / updates**: `docs/plans/EXECUTION_INDEX.md`, the two
  specs, the MCP envelope.
- **Demonstrable by**: the regenerated document, and an MCP response
  carrying both the old and the new fields.
- **Rollback signal**: a consumer of the envelope breaks, or the
  document's Order column stops being dependency-respecting.
- **Observability added**: the pending-blocker count per plan, which is
  the one number in the table that is a fact about the corpus.
- **Fulfils**: `REQ-REVECON-005`.

## 6. Required Code Changes

| File | Phase | Change |
|---|---|---|
| `.claude/agents/*.md` (56 of 58 files) | A1 | folded descriptions to single-line scalars; nothing else in those files |
| `mahavishnu/mcp/agents/*.md` (3 files) | A1 | **nothing to convert** — every description is already a single-line scalar; on the A1 branch A1 adds `AGENT_DIRS` to `scripts/tool_frontmatter_validator.py` and the audit scans this directory through it, so a fold there would be caught the same way |
| `scripts/agent_metadata_audit.py` | A1 | reject a folded or literal block scalar in an agent file's frontmatter (`find_block_scalar_frontmatter`, `check_block_scalars`); on the A1 branch it reads the agent directories from the shared `AGENT_DIRS` list at call time through `default_agents_dirs()`, a symbol that is not on `main` today |
| `scripts/tool_frontmatter_validator.py` | A1 | the estate's other reader: `AGENT_DIRS`, the mirror reader `read_frontmatter_without_yaml`, and the estate check (`find_block_scalar_values`, `check_agent_frontmatter`) that `main()` now runs when it is called with no arguments. Its **skills** scan is unchanged — folded descriptions are legitimate there, and the skills loader reads them with PyYAML |
| `tests/unit/scripts_tests/test_agent_frontmatter_readability.py` | A1 | the mirror reader's guard: the committed fixture, and the `importorskip` cross-check against the installed harness |
| `tests/fixtures/agent_frontmatter/reader_cases.json` | A1 | the expected outputs, derived from the harness reader's source and committed with the test |
| `.claude/skills/*/SKILL.md` (19 playbooks) | A1b | `name:` becomes the directory's name |
| `.claude/skills/WORKFLOW-CATALOG/` → `.claude/skills/workflow-catalog/` | A1b | the directory rename the loader's name rule forces: a skill's `name:` must equal its parent directory, and an upper-case directory name is rejected outright |
| `tests/unit/test_workflow_skills.py` | A1b | pinned names and the docstring's claim updated; the selector no longer depends on the `workflows:` prefix, the pinned directory set follows the catalog's rename, and the guard asserts `name:` equals the parent directory's name, that every directory is a name the loader accepts, and that the catalog is `workflow-catalog` |
| ~5 documents naming a playbook | A1b | reference sweep |
| `mahavishnu/bodai_hook_bridge.py` | A2 | the four Pax event names in `_EVENT_HANDLERS` (`before_tool`, `after_tool`, `turn_start`, `turn_end`), each reusing its counterpart handler, and `pax` in the `handle()` docstring's vocabulary |
| `mahavishnu/core/merge_review_dispatcher.py` | B1, B2, B4 | read the result event's usage, cost, duration, turns; scope a focused re-review's prompt. It holds no concurrency slot of its own |
| `tests/unit/test_merge_review_dispatcher.py` | B1, B2, B5 | the dispatcher's test home: B1's usage and truncated-capture cases, B2's hang and partial-round cases with the gate-level slot fixture, and B5's sweep-list cases |
| `mahavishnu/mcp/tools/pool_tools.py` | B2 | the slot the review dispatch holds: `_acquire_concurrency_slot`, which takes the slot through `gate.try_acquire`, and `_release_concurrency_slot`, and the dispatch tool's `finally:` that releases on every exit path — including a hang or a cancellation. §4.10 carries the anchors as `main` had them on 2026-12-11; the landed B2 code moved these lines, so they are cited here by name |
| `mahavishnu/core/concurrency_gate.py` | B2 | the counter the slot is taken from (`try_acquire`, `release`); it is per-process with no lease, so a slot that is never released is gone for the life of the process. With B2 on `main`, `ConcurrencyLease` and `try_acquire_lease` are the lease the release hands back: an idempotent release that a cancellation cannot interrupt (the gate's critical sections are synchronous), and a watchdog that reclaims a lease whose holder never releases |
| `mahavishnu/core/merge_to_main.py` | B2, B3, B4 | partial-round result; recorded rotation; tree-hash skip |
| `tests/unit/core/test_merge_to_main.py` | B3 | the generalist rotation's test home: two consecutive selections advance by one entry and wrap, and an explicit single-entry `generalist_pool` still selects that entry |
| `mahavishnu/plan_execution_index/` | B6 | Class and Blockers columns; envelope gains two fields |
| `scripts/regenerate_execution_index.py` | B6 | render the new columns |
| `docs/plans/2026-11-21-merge-review-convergence.md` | B4 | declare `REQ-MERGEREV-002/003/004` in frontmatter |
| `docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md` | A0 | Phase C marked superseded by operator decision |

## 7. Validation Matrix

| Phase | Command | Expected |
|---|---|---|
| A1 | `python scripts/agent_metadata_audit.py` | exit 0 on the converted agent estate, non-zero on a folded-description fixture |
| A1 | `python scripts/tool_frontmatter_validator.py` | exit 0 on the converted agent estate — on the A1 branch it checks the agent estate and fails where the audit fails; its skills scan is unchanged, where folded descriptions are legitimate |
| A1 | `pytest tests/unit/scripts_tests/test_agent_frontmatter_readability.py` (A1's guard test on that branch, with its fixture `tests/fixtures/agent_frontmatter/reader_cases.json`) | pass — the mirror reader matches the committed fixture; the `importorskip` cross-check against the installed harness runs wherever that package is importable |
| A1 | `pytest tests/unit/scripts_tests/test_agent_frontmatter_readability.py` **in an environment where `pydantic_ai_harness` is importable** | the cross-check runs and the mirror agrees with the installed reader. **Manual**, run by the operator after every Pax upgrade: nothing in CI runs it, so a changed reader can leave the mirror stale while the fixture still passes (§8 risk 8) |
| A1b | `pytest tests/unit/test_workflow_skills.py` | pass — including the assertions that each playbook's `name:` equals its parent directory, that every playbook directory is a name the loader accepts (lowercase alphanumerics and single hyphens), and that the catalog lives in the renamed `workflow-catalog` directory |
| A1b | `grep -rn "^name: .*:" .claude/skills/*/SKILL.md` | no output |
| A1b | `python scripts/audit_requirements.py` | exit 0 — the merge-preparation commit adds `REQ-PAXADOPT-003`'s marker and its declaration together, so the audit reports neither an orphan nor a phantom |
| A2 | `pytest tests/unit/test_bodai_hook_bridge.py` | pass — including the new `pax` cases: each of Pax's four names resolves to its counterpart handler, and a blocked Pax tool call exits 2. The row **fails on `main` unchanged**, where every Pax name falls to `handle_unknown` and returns 0 |
| A3 | a Pax run in a repo worktree, read for its repo context and its tool list | no instruction file above the workspace; the `bodai` server in the tool list; a `recall` answered from the Kit, not from a local cache; a model response |
| B1 | `pytest tests/unit/test_merge_review_dispatcher.py` | pass, including the usage and truncated-capture cases. This is the dispatcher's test home; `tests/unit/core` holds no dispatcher test, so a `-k` selector scoped to that directory selects nothing |
| B2 | `pytest tests/unit/test_merge_review_dispatcher.py` | pass, including the hang and the partial-round cases, and the gate-level slot assertion B2 added (a real `ConcurrencyGate` with a `CODE_GENERATION` limit, and the count back at its starting value) together with the release of the production helper `_release_concurrency_slot` from `mahavishnu/mcp/tools/pool_tools.py` |
| B2 | `pytest tests/unit/test_merge_review_isolation.py tests/unit/test_merge_review_dispatcher.py tests/unit/core/test_merge_to_main.py tests/unit/core/test_merge_to_main_gaps.py tests/unit/core/test_merge_to_main_dispatch_failure_round9.py` | pass — these are the five files that reference `dispatch_review`, `_default_dispatcher` or `DispatchReply`. `tests/unit/test_merge_review_isolation.py` is named explicitly because it calls `parse_verdict` on the dispatcher's reply, and three of its tests failed when B2 promoted the reply to a record |
| B3 | `pytest tests/unit/core/test_merge_to_main.py` | pass, including wrap and single-entry pool. The rotation lives in `mahavishnu/core/merge_to_main.py`, whose test home is this file; a `-k generalist` selector matches no test in the tree today |
| B4 | `python scripts/audit_requirements.py` | no new `REQ-MERGEREV` orphan or phantom (the two pre-existing `REQ-MCP` orphans, `REQ-MCP-006` and `REQ-MCP-009`, remain) |
| B5 | `pytest tests/unit/test_merge_review_dispatcher.py` | pass — the list is written to the branch's review artifacts, anchored to a commit, and read by the next round's reviewer. The sweep list is built by the dispatcher's prompt builder, whose test home is this file; `-k sweep` under `tests/unit/core` selects unrelated task-routing tests |
| B6 | `python scripts/regenerate_execution_index.py --check` | exit 0 |
| B6 | `python scripts/regenerate_plan_index.py --check` | exit 0 — the plan index renders the execution index's date stamp, so the two generated documents are coupled and both travel in the direct commit |
| B6 | a snapshot test over the changed files — `ruff format` and `mdformat --no-codeformatters --number` over copies, diffed against the originals — run against `main`'s tree **before** the direct commit | every file the gate will rewrite is known in advance, so the direct commit carries the gate's canonical output deliberately rather than by accident. The gate's fast hooks mutate the tree they validate, and this route has no stage 4 to absorb a dirty tree. Per `docs/decisions/2026-12-13-merge-execution-procedure.md` |
| B6 | `crackerjack run -v -f` run against `main`'s tree after the direct commit | the gate's **static** checks pass on the committed tree — the linters, the type check and the docs audits. The gate runs **zero tests**, so on its own it does not exercise the change. The gate also **mutates** the tree it validates, so the committed tree must carry what it rewrote |
| B6 | `pytest tests/unit/plan_execution_index` run against `main`'s tree after the direct commit | the test run that actually exercises the change: the execution-index tests pass. The generator change and the regenerated index go straight to `main` by the operator's route, so they get neither an ensemble review nor the pipeline's stage-3 check; **this test run, together with the gate above, is what stands in for the review** |
| all | `crackerjack run -v -f` | the merge gate |
| all | `python scripts/audit_orphans.py` | no recently-added symbol with zero callers |

## 8. Risks

1. **The pilot is skipped, so four things are unmeasured**: agent
   routing, MCP profile fidelity, worktree isolation and session-import
   fidelity. Phase A0 records this. The mitigation is that each is
   observable in ordinary use once Pax is the main harness, and the
   rollback signal is a control that cannot be reproduced.
2. **Pax is 0.x.** Its harness policy allows API changes between minors.
   Every finding in §4.1 to §4.3 was read against 0.80.0 and re-checked
   against 0.81.0 on 2026-12-13 — the verdicts did not change — and must
   be re-read again after the next upgrade.
3. **A 56-file frontmatter diff is a large review surface** for a
   mechanical change. The audit script's guard and the round-trip test
   are what make it safe to review quickly.
4. **One branch carries B1 to B4**, so its review is larger. That is the
   deliberate trade against four reviews of the same two modules.
5. **B4's skip is the riskiest change here**: a skip that fires when it
   should not is a review that never happened. Its three invalidation
   conditions each need a test, and the convergence plan already names
   them.
6. **A1b changes how a playbook is invoked in Claude Code too.** The
   namespaced name (`workflows:monitoring:task-orchestration-review`)
   becomes the directory slug (`task-orchestration-review`) in both
   harnesses, because a skill has one `name:` and Pax requires it to equal
   the directory. The `category:` field keeps the namespace. The operator's
   own invocations and any prompt that names a playbook by its old name
   must change with it.
7. **B6 changes a rendered document and an MCP envelope in one phase.**
   The envelope change is additive; the document change is not. A
   consumer that parses the Markdown table will need the new columns.
8. **The mirror reader can go stale while the guard keeps passing.**
   A1's cross-check against the real reader is an `importorskip`: it
   runs where `pydantic_ai_harness` is importable and nowhere else, so
   in CI it never runs, and nothing fires when a newer harness changes
   the reader. The mirror in `scripts/agent_metadata_audit.py` and its
   committed fixture would then pass while describing a reader the
   harness no longer has — the guard green and wrong. The mitigation is
   the manual cross-check in the Validation Matrix, run by the operator
   where the harness is importable after every Pax upgrade; the harness
   is not added as a dependency, because it pins its matching
   `pydantic-ai-slim` exactly and this repository resolves its own
   version of that package.

## 9. Decision Rule

A phase is done when its exit criteria hold, its Integration Contract's
"Demonstrable by" has been observed, `crackerjack run -v -f` passes on
its branch, and the squash-merge to local `main` has landed. The push is
the operator's and is not part of any phase.

If a phase's finding turns out to be wrong at the installed Pax version
(for A1 to A3) or against the current tree (for B1 to B6), the phase
stops and says so; it does not implement around a stale finding.

## Progress Notes

### 2026-12-23 — B5 sweep list code and tests

- **B4 landed.** B4 (convergence Phases 2 and 3) landed on local `main`
  at `9be988931`.
- **B5 code and tests.** `REQ-REVECON-003` is declared in this plan's
  frontmatter. The branch's sweep list lives inside `.review-state.json`
  under `sweep_list`: `build_review_prompt` writes a fresh list through
  the locked `update_review_state` seam, and `record_review_round` /
  `_record_reused_review` carry it through so the next round reads it.
  `build_sweep_list` anchors the list to the branch commit
  (`anchor_commit`), names the covered files bounded by `MAX_DIFF_FILES`
  with a truncation marker, records `created_at` and summarizes optional
  findings. `build_review_prompt` trusts an explicit or recorded list
  whose anchor matches the current commit and skips
  `collect_diff_context`; when no list exists or the branch commit moved
  it derives and persists a fresh list. A non-git worktree writes no
  artifact and keeps the existing fallback text.
- **Still open.** B5's live acceptance measurement — the same diff
  reviewed with and without the list, on the same branch, over at least
  three rounds each, compared against the baseline B1 recorded — is
  operator-run and is not claimed from fixtures. The plan is now `partial`.

### 2026-12-23 — B6 bookkeeping and test guard

- **B6 code already landed.** The generator, rendering and spec changes
  landed on local `main` via direct commit `0a239c065` and merge record
  `360be9727`. The candidate branches
  `fix/execution-index-honest-ranking` and `integrate/honest-ranking`
  are stale and superseded; leave them untouched.
- **Remaining B6 slice.** Declared `REQ-REVECON-005` in this plan's
  frontmatter with its `# req:` marker on the render test that pins the
  no-Score/no-Confidence columns, fixed the corpus-dependent blocked-plan
  guard in `tests/unit/plan_execution_index/test_corpus_e2e.py` to build
  a self-contained two-plan corpus, and regenerated
  `docs/plans/PLAN_INDEX.md` (the execution index was already current).
- **Decision lifecycle.**
  `docs/decisions/2026-12-12-execution-index-generator-direct-commit.md`
  is superseded now that B6 has landed: its own revisit trigger says the
  exception does not survive the plan.
- **Addressed since.** The pre-existing missing frontmatter
  declarations and markers for `REQ-REVECON-001`, `REQ-REVECON-002` and
  `REQ-REVECON-004` were added on 2026-12-24 (see below);
  `REQ-REVECON-003` was already declared and marked. **Still open:** B5
  and its live measurement. This plan is now `partial`.

### 2026-12-24 — REQ-REVECON-001/002/004 declared and marked

- **Bookkeeping slice.** Declared `REQ-REVECON-001`, `REQ-REVECON-002`
  and `REQ-REVECON-004` in this plan's frontmatter, with titles matching
  §4.5's table. `REQ-REVECON-003` and `REQ-REVECON-005` were already
  declared and marked.
- **Production markers.** `# req: REQ-REVECON-001` on `ReviewCost` and
  `parse_review_cost` in `mahavishnu/core/merge_review_dispatcher.py`;
  `# req: REQ-REVECON-002` on `read_review_generalist` and
  `select_generalist` in `mahavishnu/core/merge_to_main.py`;
  `# req: REQ-REVECON-004` on `ConcurrencyLease` in
  `mahavishnu/core/concurrency_gate.py` and `_abandoned_record` in
  `mahavishnu/core/merge_to_main.py`. `@pytest.mark.req` markers were
  added on the pinning test classes and rotation tests for traceability.
- **Plan corrections.** Filled the marker-home table for B1/B2/B3,
  corrected the pre-existing `REQ-MCP` orphan count to two
  (`REQ-MCP-006`, `REQ-MCP-009`), and updated the requirements-block and
  `feat/review-economics` wording to describe the current post-merge
  state.
- **Audit.** `python scripts/audit_requirements.py --json` reports
  Declared 347, Orphans 2 (the same `REQ-MCP` pair), Phantoms 0, exit 1;
  no new `REQ-REVECON` orphan or phantom.
- **Still open.** B5's live acceptance measurement remains operator-run.
  The plan is `partial`.

### 2026-12-27 — B5 merged locally; operator measurement runbook published

- **B5 code.** Merged `feat/review-econ-b5` to local main at `69c5b16f1`
  (sweep-list code and tests).
- **Runbook.** `docs/runbooks/review-sweep-list-measurement.md` records the
  paired with/without three-round procedure and the B1 cost fields to capture.
- **Still open.** The operator-run live measurement remains open; the plan is now `partial`.

### 2026-12-28 — B5 live measurement attempted; incomplete (roster rotation)

- **Attempted paired measurement.** Ran the three-round with/without review
  measurement on branch `chore/oneiric-floor-043` (commit
  `15dde4d5122db8f0898d86eb013690c84c438f4a`, base
  `c8621b8bf305441e8d1067965d8e04c890b4ac18`). The without-list arm was run at
  `388cce18a` (the true pre-B5 main commit; the runbook/script default
  `94c5cbc9d` already contains the sweep-list code).
- **Result: incomplete, not a verdict.** All six real rounds were captured,
  but `scripts/measure_review_sweep_list.py report` returned
  `verdict: incomplete` because `same_reviewer_roster` failed: B3's recorded
  generalist rotation advanced between rounds (without: performance-review,
  performance-review, test-coverage; with: performance-review,
  test-coverage, critical-audit). The two arms are therefore not a paired
  comparison and B5's live acceptance item remains open; the plan is now `partial` and no performance claim is recorded.
- **Evidence.** The generated report (`/tmp/b5-report.md`, `/tmp/b5-report.json`
  and the capture record `/tmp/b5-measurement.json`) is not committed because
  `docs/reports/` is gitignored. Per-round capture validation passed except
  the roster check; all rounds were measured and the sweep anchor was reused
  in the with-list arm.
- **Fixes for the next attempt.** Reset/pin the recorded `generalist` in the
  review state (or otherwise keep the same three-reviewer roster across all
  six rounds), preserve only the with-arm `sweep_list` when resetting reuse
  fields, correct the default without-list commit, and make the missing
  optional `findings` key and `build_sweep_list`/collector contract agree.

### 2026-12-28 — B5 measurement tooling fixes; live measurement still open

- **Default without-list commit fixed.** `scripts/measure_review_sweep_list.py`
  `DEFAULT_WITHOUT_COMMIT` and the runbook now use `388cce18a`, the first
  parent of the B5 merge `0d50ef630`, which is the pre-B5 main commit that
  predates the sweep list. The old default `94c5cbc9d` already contained
  `build_sweep_list`.
- **Findings contract fixed.** `_validate_sweep` and the signature
  comparison in the measurement script treat a missing `sweep_list.findings`
  key as `[]`, matching `build_sweep_list`, which only writes `findings`
  when the round had prior findings. A round-1 with-list capture without
  that key now collects; a regression test covers it.
- **Generalist pinning documented.** The runbook now records how to pin the
  generalist in both arms: reset the review state between rounds (keeping
  only the pinned `generalist` and, in the with arm, the unchanged
  `sweep_list`) and set `generalist` to the `AGENT_POOL` entry before the
  target, because `select_generalist` picks the next entry after the
  recorded one. The rotation logic and the roster invariant are unchanged.
- **Still open.** B5's live acceptance measurement has not been re-run; the
  plan remains `partial` and no performance claim is recorded.
