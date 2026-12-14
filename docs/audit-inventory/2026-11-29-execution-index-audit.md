---
status: complete
role: canonical
kind: audit
topic: execution-index
title: "Execution Index audit — five-reviewer sweep of the index, its plans, and its execution layer"
date: 2026-11-29
last_reviewed: 2026-11-30
superseded_by:
---

# Execution Index audit — 2026-11-29

> **Update (2026-12-11).** The namespaced skill names this audit measures
> were retired: a skill's `name:` is now its directory's name, and the
> namespace lives in `category:`. The findings below are as recorded on
> 2026-11-29; the naming references have been updated to the current
> form, and the commands the audit ran are kept as it ran them.

A five-reviewer audit of the Execution Index subsystem: the tracked
`docs/plans/EXECUTION_INDEX.md`, the generator and package behind it, the
32 plans it ranks, and the execution layer (workflows, scripts, MCP tools)
those plans point at.

**Method.** Five read-only reviewers, each in its own git worktree at
`b633f576d`: one on the package's logic, one on index-versus-corpus accuracy
and gate enforcement, one on the 32 plans against the repo's own contract
(`docs/plans/TEMPLATE.md`, `docs/decisions/wire-up-contract.md`,
`docs/schemas/document-frontmatter-v1.md`), one on the workflow and task
layer, and one unbriefed generalist for blind spots. Every finding marked
**verified** below was reproduced by the parent session against the source,
not merely reported. Nothing was modified during the audit.

## Bottom line

The subsystem works as designed and is nonetheless not trustworthy, for one
reason: **the protection the plan claims to have shipped is not on the merge
path.** The gate test exists, is genuine, and is failing right now — and
`crackerjack run -v -f` never runs it, because Crackerjack's test phase is
opt-in behind `-t`.

Everything else in this document is a consequence of that, or an independent
defect in the generator's arithmetic.

| # | Finding | Severity | Status |
|---|---|---|---|
| 1 | The index's gate is not on the merge path — a stale index does not block a merge | **critical** | **fixed** — `check_execution_index_current()` runs the *trusted* generator against the candidate tree before the crackerjack gate; not bypassed by `--no-crackerjack` |
| 2 | `implementation_repo` comma lists are never split, so a composite string becomes one "repository" | **major** | **fixed** — `bundles.implementation_repos()` is the single canonical splitter |
| 3 | Confidence is a constant `1.00`, including for plans that cannot start | **major** | **fixed** — `confidence_for(pending_blockers, surface_named)`: 1.0 × 0.5 per unmet precondition. No pending-blocker plan publishes 1.00 |
| 4 | Score is a six-value lookup over (status class, blocker count), not a measurement | **major** | **fixed as a disclosure** — the score remains a rule; the legend now says so explicitly rather than implying a measurement |
| 5 | The one-line Reason omits blocked-ness and leads with a hard-coded constant | **major** | **fixed** — the reason names the plans it waits on; the constant factors (`blocker_risk`, `duration`) are dropped |
| 6 | `mdformat` is a second writer to the tracked file, and it turns `--check` red | **major** | **fixed** — `superseded_by:` spelling, one contiguous summary list; the document is byte-stable under mdformat, pinned by a test |
| 7 | A dangling `blocks_on` resolves `MISSING`, not `BROKEN` — a typo silently unblocks the dependent | **major** | **fixed** — `scripts/verify_plan_blocks.py` reuses the canonical `resolve_blocker`; BROKEN fails, MISSING is disclosed |
| 8 | The Surface column names no concrete surface; the live registry is read and discarded | **major** | **fixed** — a Detail column carries the surface's whole answer, including the reason when no entry matches |
| 9 | The tracked document is machine-dependent (skills scan + untracked corpus files) | **major** | **fixed** — git-tracked corpus, repo-pinned project root, global skills root dropped (0 rows changed) |
| 10 | A plan with no frontmatter, or with the unfilled `status:` placeholder, is dropped silently | **major** | **fixed** — `scope_or_raise` → exit 2, naming the document |
| 11 | The `Fulfils` audit cannot see bold-form contract blocks, so a repair plan's exit criterion overstates | **major** | **fixed**; census corrected |
| 12 | Bundle ids are membership hashes, so any membership change re-mints the bundle | **minor** | **fixed** — the id hashes the bundle's shared signals, not its membership |
| 13 | The plan's "Implementation status" block is a second stale document | **major** | **fixed** — it now describes the merge gate and points at the decision record |
| 14 | 55 sibling-repo citations in the #1-ranked plan do not resolve | **major** | **fixed** — the citations this work broke were re-pointed; the pre-existing debt is recorded in the baseline |
| 15 | The Surface column is wrong for three indexed plans | **major** | **fixed** with #8 |
| 16 | Every pool row resolves to `eval` — a **disabled** pool — via an alphabetical fallback | **critical** | **fixed** — the alphabetical fallback is gone; the column names the reason instead of a wrong pool |
| 17 | `task-orchestration-review` names 11 MCP tools that do not exist, and both MCP-reference guards are blind to it | **critical** | **fixed** — all tool names corrected; all fourteen roster roles now resolve to real files |
| 18 | The task→workflow back-link writes `workflow_id` at dispatch and never writes the outcome back | **major** | **fixed** — `write_back_workflow_outcome()` plus a registered completion hook |
| 19 | No workflow playbook contains a phase-boundary review gate, though `CLAUDE.md` and the wire-up contract both say one exists | **major** | **fixed** — the feature-delivery-lifecycle phase table carries the gate |
| 20 | The plan-pair sweep left no surviving duplicate — the earlier cleanup held | **positive** | unchanged |
| 21 | The task→workflow client calls session-buddy tools by **bare** names the server does not serve — the edge never worked in production | **critical** | **fixed** — two-layer guard: an offline allowlist, then the response envelope's `is_error`/`isError` |

### Findings added during the remediation

| # | Finding | Severity | Status |
|---|---|---|---|
| 22 | The plan-index generator's store discovery promoted `.claude/agents/` to a **plan store**, so the tracked index depended on untracked agent files | **major** | **fixed** — two predicates instead of a file-count threshold: plan-shaped frontmatter (both `status:` and `role:`), and hidden directories are never stores |
| 23 | `regenerate_plan_index.py --check` went red every midnight on the date stamp alone, with no corpus change | **major** | **fixed** — `_normalize_dates()`, as the sibling generator already had |
| 24 | `PlanRecord.role` was a closed `Literal`: one document with an unmapped role raised `ValueError` out of `discover_records` and **lost the whole corpus** | **major** | **fixed** — `role` is a plain `str`; the scope table excludes an unknown role and names the reason |
| 25 | The orphan audit could not see a call dispatched through a name lookup, so two genuinely-wired symbols read as dead code | **minor** | **fixed** — the call site uses a direct attribute access; the shared gate was not modified |
| 26 | 18 agent definitions linked to 7 `AGENTS.md` anchors that do not exist in this repository — links that look real and resolve to nothing | **minor** | **fixed** — the seven sections were written |
| 27 | The agent publisher followed symlinks when copying definitions into the user scope, where every file is loaded as an agent in every later session | **major** | **fixed** — `O_NOFOLLOW` + `fstat` + containment, with skipped files disclosed |
| 28 | The agent publisher printed the raw git remote, which can embed a credential | **medium** | **fixed** — sanitised to scheme/host/port/path, inside `git_context()` so the raw value never reaches a print |

## 1. The enforcement gap — the root cause

**verified.** The plan's §8 risk table (`docs/plans/2026-11-23-execution-index.md:399`)
names the mitigation for "The index goes stale and nobody notices" as *"Task 8's
CI gate, plus `--check` in the validation matrix"*. Neither is on the merge
path.

- The merge gate is a hard-coded constant, `mahavishnu/core/merge_to_main.py:140`:
  `CRACKERJACK_INVOCATION: str = "crackerjack run -v -f "`. There is no `-t`.
- `grep -n "pytest" mahavishnu/core/merge_to_main.py` returns **no match**.
  The merge pipeline never invokes the test suite.
- In Crackerjack the test suite is a separate, opt-in phase:
  `crackerjack/core/phase_coordinator.py:609-616` — `run_testing_phase()`
  returns `True` immediately unless `options.test` or `options.run_tests` is
  set; `crackerjack/cli/options.py:148` — `run_tests: bool = False`, bound to
  `-t`/`--run-tests` at line 33.
- There is no CI. `.github/workflows/` does not exist; the only tracked file
  under `.github/` is `.github/FUNDING.yml`. `AGENTS.md:56` says so plainly.
- The 63-line pre-commit hook does not reference the index. The pre-push hook
  is not installed.
- `settings/crackerjack.yaml:52` sets `auto_plan_index_sync_on_publish: false`,
  and the file's own header notes that Crackerjack's `plan_index_sync` phase
  *"carries a stale fork of the plan index renderer"*. Neither generated index
  is refreshed by the gate.

The gate test itself is genuine: `tests/integration/test_ci_gates.py:186-209`
runs the real generator with `--check` and asserts exit 0. It is not skipped
and carries no `slow` marker. It simply never runs during a merge.

**Consequence.** Regenerating the index fixes the symptom. Nothing prevents
the next corpus commit from re-breaking it, because the corpus moves on
every plan edit and the check is not consulted.

**The fix is one line** — either add `-t` to `CRACKERJACK_INVOCATION`, or add
a fast hook that runs `scripts/regenerate_execution_index.py --check`. The
test already exists and already fails correctly.

## 2. The document is stale, and by more than one plan

**verified.** `python scripts/regenerate_execution_index.py --check` exits 1.

| What | Tracked | Regenerated |
|---|---|---|
| `docs/plans/EXECUTION_INDEX.md:19` "Ranked plans" | 31 | 32 |
| Ranked rows | 31 | 32 |
| Largest bundle id | `bundle-e5b5602f95a2` | `bundle-d7aa0e36ea3e` |
| Largest bundle size | "11 plans" | "12 plans" |

Seventeen lines differ. Eleven rows differ **only** by bundle id. One row
(`docs/plans/EXECUTION_INDEX.md:28`) reports the Fleet SessionStart spec as
`draft` when its frontmatter says `active`. One row is entirely missing:
`docs/plans/2026-11-29-contract-requirement-linkage.md`, added at HEAD in
`b633f576d` — the plan that repairs the corpus's biggest documented gap.

The document contradicts itself: every `bundle-e5b5602f95a2` reference in the
Bundle column points at an id that no longer appears in the Bundles table.

**Three CI gates are red at HEAD** (parent session, `pytest tests/integration/test_ci_gates.py`):
`test_execution_index_is_current`, `test_archive_index_is_current`,
`test_audit_doc_drift_gate` — *3 failed, 4 passed*. The other session's
independent status names the same three, minus the execution-index one.

## 3. The generator's arithmetic does not mean what the document implies

### 3.1 Confidence is a constant — **major, verified**

`mahavishnu/plan_execution_index/ranking.py:97` — `_RULE_CONFIDENCE: Final[float] = 1.0`.
The only adjustment is at `index.py:186-190`: `min(confidence, 1.0)` when the
surface resolved, `min(confidence, 0.5)` when it did not. The column can
therefore read only `1.00` or `0.50`.

The design spec defines confidence as *"the probability that the recommendation
is actionable, not a quality score of the plan"*
(`docs/specs/2026-11-23-execution-index-design.md:362-364`). The code does not
compute that. `docs/plans/EXECUTION_INDEX.md:56` publishes `Confidence: 1.00 (rule)` for the plan blocked by **two** pending plans and ranked last.

The same word carries a different scale in the Bundles table (`0.90`, from
`bundles.py:62-67`), with no legend.

### 3.2 Score is a six-value lookup — **major, verified**

31 rows, six distinct scores: `0.972, 0.924, 0.875, 0.827, 0.689, 0.455`.
The mapping is total and exact over (priority class, blocker count). The
denominator omits the deadline factor; `duration` is uniformly 8h and
`blocker_probability` uniformly 0, because `ranking.py:151-154` calls
`TaskOrderer().order_tasks()` without a `predictions` argument.

Priority itself is a hard-coded policy (`ranking.py:100-118`): blocks > 0 →
CRITICAL, `partial` → HIGH, `active` → MEDIUM, else LOW. Nothing in the
document, the spec, or the plan says what "Score" is.

### 3.3 The Reason omits blocked-ness — **major, verified**

`ranking.py:184` uses the ranker's string verbatim.
`mahavishnu/core/task_ordering.py:629-653` sorts factor reasons by
**unmultiplied** score and drops anything at or below 0.1. For the
most-blocked plan the only clause that survives is
`[dependency-respecting] Blocker probability: 0%` — a hard-coded zero,
attached to the *wrong factor* (predicted probability that the plan blocks
others, not the plan's own blockers). The phrase appears in **31 of 31** rows.

The plan's own test asserts only that the reason is truthy and under 400
characters — a shape assertion, not a content contract.

### 3.4 `implementation_repo` is never split — **major, verified**

`mahavishnu/plan_execution_index/bundles.py:425-432` — `_implementation_repos()`
adds `repo.strip()` whole; the identical helper is duplicated at
`surfaces.py:302-313`. The corpus spells the field as a comma list in **nine**
requirements — `oneiric, akosha, crackerjack, mcp-common, mahavishnu, session-buddy`
(×8) and `crackerjack, mahavishnu` (×1).

Three consequences:

1. A 70-character string becomes one "repository" key. The published reason
   reads `sharing a sibling implementation repo: akosha, crackerjack, mcp-common, oneiric, oneiric, akosha, crackerjack, mcp-common, mahavishnu, session-buddy, session-buddy (verified)` — a reader cannot parse it, and
   the code verified something the sentence does not say.
2. The own-repo exclusion at `bundles.py:231` (`if repo == fact.repo`) can
   never match a composite, so a plan's **own** repository rides in inside the
   composite and is published as a *"sibling"*. This is exactly the false claim
   the plan's own note D25 was written to close
   (`docs/plans/2026-11-23-execution-index.md:94-107`).
3. `surfaces.py:220-228` counts `len(repos) >= 2` to decide "cross-repo
   execution", so the same work gets a different surface depending on whether
   the frontmatter spelled one requirement or two.

Every test fixture uses a single repo name; the corpus's actual spelling is
untested.

### 3.5 The Surface column names no concrete surface — **major, verified**

`surfaces.py:143-156` computes a `detail` naming a live pool type or skill,
but `render.py:124` renders only the enum. The catalogue reads 6 pool types,
98 skill names and 180 MCP tool names on every run; **none of the names
reaches the document**. The index contains no workflow and no skill name —
`grep -cE 'workflows:|skills/'` → 0. (The `workflows:` pattern matched the
namespaced names of the day; with those retired, the equivalent probe is
`grep -cE 'adoption-analytics|skills/'` → 0.)

This also makes the document contradict the plan's Goal 3 ("Recommend an
execution surface drawn from the live registries") and Goal 4 ("Explain every
recommendation in one line a human can repeat").

**Reported separately:** `surfaces.py:211` maps "no declared requirements" to
SKILL, but three indexed plans declare no requirements and are plainly repo
code work — `2026-10-12-ruff-cleanup-post-regrowth.md`,
`2026-10-15-ble001-triage-and-refactor.md`, and
`2026-10-12-mcp-common-test-backfill.md`. No plan in the corpus declares a
surface at all, so the column cannot be checked against any plan's intent.

### 3.6 A dangling `blocks_on` resolves `MISSING`, not `BROKEN` — **major, verified**

`mahavishnu/plan_execution_index/dependencies.py:176-196` returns BROKEN only
for an empty target, an absolute path, or a path containing whitespace. **Any**
non-existent relative path returns MISSING — *"target is not in the corpus —
absent, archived, or not indexed"*.

The design spec's blocker table distinguishes the two explicitly: missing means
superseded, broken means *"a typo or dangling reference — escalate as a
defect"* (`docs/specs/2026-11-23-execution-index-design.md:266-272`). A MISSING
blocker creates no graph edge, so the dependent is ranked as unblocked and the
reader is told a deletion happened when a typo did.

### 3.7 A malformed or unmapped plan is dropped silently — **major, verified**

A plan with **no frontmatter**, or with the unfilled template placeholder
`status: <built|wired|adopted>`, is dropped: exit 0, a smaller "Ranked plans"
count, and nothing in the document says a document was omitted. The design
spec says the placeholder case *"should fail until fixed"*
(`docs/specs/2026-11-23-execution-index-design.md:243-247`); it does not.

Note the asymmetry: the *misconfiguration* paths fail loudly and correctly
(missing manifest → exit 2; unknown repo → exit 2). Only the *corpus* paths
fail silently.

### 3.8 The tracked document is machine-dependent — **major, verified**

- `surfaces.py:338-366` reads the skills catalogue by scanning `~/.claude/skills`
  and the repo's `.claude/skills`; `surfaces.py:388-398` resolves the project
  root from the *installed package's* location unless `MAHAVISHNU_PROJECT_ROOT`
  overrides it. A machine with no resolvable skills directory renders every row
  as `pool` with `Confidence 0.50` — a different tracked document, and `--check`
  would report staleness no corpus change caused.
- `mahavishnu/plan_index/cron_core.py:752` walks the filesystem with no
  git-tracked filter, so untracked local drafts enter the corpus. The
  2026-11-28 contradiction audit already recorded this
  (`docs/audit-inventory/2026-11-28-doc-contradiction-audit.md:602`: *"The
  tracked artifact is machine-dependent"*), and it is still unfixed.
- `settings/ecosystem.yaml` is gitignored (`.gitignore:379`) and untracked, so
  the fleet view (`--all-repos`) cannot run in a clean clone at all — the
  plan's Task 11 deliverable is a local-only artifact.

### 3.9 Bundle ids are membership hashes — **minor, verified**

`bundles.py:354-361` — `bundle_id = "bundle-" + sha256("|".join(sorted(plan_ids)))[:12]`.
Adding one unrelated plan renamed `bundle-e5b5602f95a2` → `bundle-d7aa0e36ea3e`
and churned 11 rows. Nothing in the repo references a real bundle id today, so
the cost is churn; the durable cost is that a bundle has no identity that
survives a membership change.

## 4. `mdformat` is a second writer, and it breaks the gate

**major, verified.** The generator's docstring asserts *"The generator is the
only thing that writes the file"* (`scripts/regenerate_execution_index.py:10`).

Crackerjack's mdformat wrapper runs
`mdformat --no-codeformatters --number`
(`~/Projects/crackerjack/crackerjack/tools/mdformat_wrapper.py:203`).
Applied to a copy of the tracked index with mdformat 1.0.0 and
mdformat-frontmatter 2.2.0:

```
7c7
< superseded_by: null
---
> superseded_by:
```

The YAML value is unchanged — both parse to `None` — but `--check` compares
bytes (`scripts/regenerate_execution_index.py:257`), so the gate goes red:

```
$ python scripts/regenerate_execution_index.py --check --out <mdformat'd file>
/tmp/.../EXECUTION_INDEX.md is stale. Regenerate it with: python scripts/regenerate_execution_index.py
check exit=1
```

The loop: regenerate restores `null` → the format hook strips it again → the
gate is red again. The repo has already hit this exact conflict on a plan
file — `docs/plans/2026-11-21-merge-review-convergence.md:955` records the
identical rewrite and explains that *"the gate insists on the spelling"*.

**Precedent for the fix:** the sibling generated index `docs/archive-index.md`
*looked* like it already emitted the mdformat-compatible `superseded_by:`. That
was the **tracked file**, which the format hook had rewritten — its generator
emitted `superseded_by: null` too, and escaped nothing else: the hook also
rewrote an underscore and an asterisk in two archived plans' titles. The
sibling had the same latent defect, masked by a tracked file that had already
been through the hook. The generator's `render.py:79` hard-codes
`superseded_by: null`. One line.

## 5. The corpus the index ranks

### 5.1 The `Fulfils` audit had two blind spots — **major, verified — FIXED**

`scripts/audit_contract_requirements.py:69` matched contract blocks only as
markdown headings: `^#{2,4}\s+.*Integration Contract.*$`. Three indexed plans
use the bold form, so their blocks were invisible to the gate:

- `docs/plans/2026-11-02-worker-tool-output-compaction.md:811,932,1001,1052` —
  4 blocks, none citing a REQ id, while the plan declares `REQ-COMP-01`…`06`
  in frontmatter.
- `docs/plans/2026-10-15-ble001-triage-and-refactor.md:281,344,384,418`
- `docs/plans/2026-08-31-zsh-modernization.md` — 13 blocks.

Separately, `scripts/audit_contract_requirements.py:130` skipped any block
missing one of the five fields, so a *malformed* contract block was reported by
nothing.

**Remediated.** The matcher now accepts heading-form and bold-form blocks in
one pass, with the bold branch requiring a standalone label so a sentence
about the discipline is not mistaken for a block. A block now ends at the
earlier of the next heading and the next contract label — necessary because a
bold label is not a heading, and without it a bold block would swallow the
one after it.

The two blind spots are closed, and the findings are now separated into four
kinds — `unlinked`, `exempt`, `label-drift`, `missing-field` — with the
**baseline key carrying the kind**. Repairing a block's structure therefore
does not silently retire its linkage debt, and vice versa. Both families fail
the gate.

**The corrected census** (162 blocks, was 120) — *as of 2026-11-29*:

> These numbers are what this audit found on the day it ran. The corpus
> has grown since: the live census is 109 findings. The numbers below
> are the audit's record, not the current state, and are left as they
> were found rather than restated to look current.

| bucket | blocks | plans |
|---|---|---|
| contract blocks found | 162 | 30 |
| linked (canonical `- **Fulfils**:`) | 35 | 9 |
| label-drift | 20 | 5 |
| unlinked | 62 | 16 |
| exempt | 45 | 4 |
| missing-field | 0 | 0 |
| **total findings** | **127** | **23** |

**The plan's scope number was wrong by four blocks.**
`docs/plans/2026-11-29-contract-requirement-linkage.md` scopes Phase 2 as one
`**Fulfils**:` bullet per unlinked contract block — *"58 blocks across 16
plans"*. The figure is now **62 blocks across 16 plans**, or **82 across 19
plans** if `label-drift` (a label rename rather than a missing bullet) is in
scope. The `exempt` bucket is 45 blocks across 4 plans, not 11.

`missing-field` is 0 in the live corpus — checked against a stricter
labelled-bullet rule, where exactly one block fails; it is a *table* form
(`docs/plans/2026-11-23-private-product-doc-relocation.md`), which carries all
five fields as columns. The loose rule is correct there.

The plan committed at HEAD therefore overstates its own success signal. The
audit cannot see the 4 worker-compaction blocks, so they will never be
enumerated, and the exit criterion will be met while they remain unlinked.

### 5.2 The citation audit skips every draft plan — **major, reported**

`scripts/audit_plan_citations.py:78` — `OPEN_STATUSES = {"active", "partial"}`.
Seven indexed plans are `draft` and are never citation-audited. Separately, the
path patterns recognise only `path::symbol`, `` `symbol` at `path:line` ``, and
`path:line`; a bare backticked path with no line number is never resolved.

Against the recorded baseline the audit reports **63 new violations**, 55 of
them in the #1-ranked plan `docs/plans/2026-11-19-fleet-standardisation.md`,
which cites sibling-repo paths without the sibling prefix — `memory/embedding_dim.py`
at line 138 is really `session-buddy/session_buddy/memory/embedding_dim.py`,
and `adapters/embedding/openai.py:98-106` is really oneiric's.

### 5.3 Plan-level defects — **reported**

- `docs/plans/2026-10-30-task-workflow-backlink.md:87,208,293` names the MCP
  tool `mcp__mahavishnu__tasks_handoff_to_workflow`; the served name is
  `mcp__mahavishnu__mahavishnu_tasks_handoff_to_workflow`. The "Triggered
  from" field — the one that makes "wired" unambiguous — points at nothing
  callable.
- `docs/plans/2026-11-07-mcp-tool-disambiguation.md:327` says
  `mcp__mahavishnu__plan_list` has *"no such tool"*. It exists:
  `mahavishnu_plan_list` is registered at
  `mahavishnu/mcp/tools/plan_tools.py:84` and is in the 180 served names.
- `docs/plans/2026-11-21-task-orphan-sweeper-group-hygiene.md:303` — Phase 4
  ships with no Integration Contract block.
- 31 of 32 indexed plans have no feature-tracking entry. The one that does,
  `docs/feature-tracking/2026-11-05-external-skill-pattern-port.md:3`, carries
  `status: partial` — a plan-lifecycle value in a store whose vocabulary is
  `built | wired | adopted | deferred`.
- `docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md` is
  `status: active`, `role: implementation`, but `kind: audit`, so
  `scope.py:57` excludes it. A live implementation plan is invisible to the
  advisory ranking.
- `docs/specs/2026-10-30-task-workflow-backlink-design.md` is `status: active`
  and blocks its own implementation plan permanently: a design document has no
  path to `shipped`, so `dependencies.py` resolves it as PENDING forever.

## 6. The execution layer behind the index

The index's job is to tell a reader where to run each plan. The layer it
points at is **structurally present but not executable as advertised**.

### 6.1 Every pool row names a disabled pool — **critical, verified**

`mahavishnu/plan_execution_index/surfaces.py:261` —
`detail = _match_entry(entries, topic) or entries[0]`. The fallback is
*arbitrary*, and `mahavishnu/pools/_registry.py:63-68` returns
`tuple(sorted(_POOL_FACTORIES))`, so `entries[0]` is always `'eval'`:

```
$ .venv/bin/python -c "from mahavishnu.pools._registry import list_pool_types; print(sorted(list_pool_types()))"
['eval', 'mahavishnu', 'pi', 'runpod', 'runpod_public', 'session-buddy']
entries[0] = 'eval'
```

`settings/mahavishnu.yaml:140-141` sets `eval: enabled: false`.

**All 21 pool rows therefore resolve to `eval`** — 30 of 31 rows use the
fallback, the 31st is an accidental substring match (below) — and the
fallback still returns `confident=True`, so the index publishes a disabled
pool at `Confidence 1.00 (rule)`.

A reader following the index literally gets `EvalEngineError` on spawn.

The one genuine topic match is an accident: `surfaces.py:106`
(`_MIN_SUBSTRING_LENGTH = 4`) and `:294` reject only entries *shorter* than 4
characters, so `'fleet-memory-retrieval'` matches `'eval'` at offset 18 —
inside `trieval`.

### 6.2 The one workflow with a real procedure contract is the broken one — **critical, reported**

`.claude/skills/task-orchestration-review/SKILL.md:25-29` strips the component
prefix from the tool half of its table, naming 11 MCP tools that do not exist
(`mcp__mahavishnu__pool_route_execute` for `mahavishnu_pool_route_execute`,
`mcp__akosha__search_all_systems`, `mcp__session-buddy__quick_search`, and
`mcp__crackerjack__smart_error_analysis`, which has no analogue at all).

**Both of the repo's MCP-reference guards are blind to it**: the table escapes
every underscore, so the literal `mcp__` never appears, and both
`mahavishnu/core/skill_mcp_validator.py:177` and
`tests/unit/test_skill_tool_contract.py:50` require a literal `mcp__`. The
guard written for exactly this defect reports green on the one file that has
it.

Its three "Related Documentation" targets — "Parallel Execution Plan",
"Master Plan V3", "Phase 0 Action Plan" — were **deleted**
(`0d769ccca`, `c9d7e1300`); verified with `git check-ignore -v` and
`git ls-files`, so these are real deletions, not isolation artifacts.

### 6.3 The phase-boundary review gate does not exist — **major, reported**

Root `CLAUDE.md` states that the `feature-delivery-lifecycle` workflow
"contains a dedicated **Wiring** phase between Design and Validate", and
`docs/decisions/wire-up-contract.md:51-52` repeats it. Across all 19 workflow
files the only gate-like constructs are an Approval block, a Wiring Checklist
with no reviewer, and a reference to `security-finding-gate` (which resolves).
No playbook contains a phase-boundary review gate.

`task-orchestration-review` is the skill that would supply one — and its
`name:` did not carry the namespace prefix the other playbooks had, so it
was absent from the catalog, excluded from
`tests/unit/test_workflow_skills.py:94`, and
`grep -rn "task-orchestration-review"` returned hits **only inside its own
file**. It declared itself the gate and nothing invoked it.

### 6.4 The task→workflow channel writes the link but never the outcome — **major, reported**

The dispatch edge is real and verified: `mahavishnu/mcp/tools/tasks_handoff.py:647`
(lookup), `:676` (dispatch), `:696` (`link_workflow` — the only writer of
`Task.workflow_id` in mahavishnu). The shape gate genuinely compares field
names, requiredness **and** defaults, and a mismatch skips registration with
a warning rather than crashing the server
(`mahavishnu/mcp/tools/tasks_handoff_gate.py:48-75`,
`mahavishnu/mcp/server_core.py:1716-1725`).

What is missing is the other half: there is **no `tasks_update` /
`tasks_complete` caller anywhere in mahavishnu's MCP layer**.
`mahavishnu/mcp/tools/workflow_tools.py:19-45` reads
`workflow-results/{id}/` and returns; it never writes to a task. A task handed
off stays `open` with a `workflow_id` and no result — and the plan and spec
never promised a write-back, so nothing flags the gap.

Two live-state confirmations: the only task carrying a `workflow_id`
(`t-01a18c72210770c68880dfb24a13975b`) points at `wf_verify1a2b3c4d_ai_task`,
which `mahavishnu_get_workflow_status` returns `not_found` for; and the live
workflow store holds 20 workflows, all test artifacts, none reachable from any
task.

Its e2e test asserts no non-empty results
(`tests/integration/test_tasks_handoff_e2e.py:43` counts tool names; `:33-34`
skips when the gate is closed) — which
`docs/decisions/mcp-backend-wiring-discipline.md` §4 requires, and which has
no enforcement point, because there is no CI.

### 6.5 The playbooks are disconnected from the index — **minor, reported**

All 18 workflow playbooks exist, are git-tracked, frontmatter-valid and
`status: active`, with a real passing guard in
`tests/unit/test_workflow_skills.py`. But:

- **Only 1 of 31** indexed plans names a workflow playbook
  (`2026-10-15-ble001-triage-and-refactor.md` → `feature-delivery-lifecycle`).
- **15 of the 18** reference zero scripts, tools, agents, skills or docs —
  they are prose.
- `workflow-catalog` routes to only 8 of its 17 siblings, and its own
  `category:` is `workflow` while the four it gestures at carry
  `category: deployment`, so the pointer does not resolve as written.
- `docs/specs/2026-08-31-zsh-modernization-design.md` names nothing at all.
  Two other skill rows name the right handle — `superpowers:test-driven-development`
  and `superpowers:executing-plans` — but the index suppresses them, because
  the catalogue scans only `.claude/skills` and the repo's `~/.claude/skills`.

## 7. What is clean

Verified by the parent session or by two or more independent reviewers:

- **The plan-pair sweep held.** No surviving duplicate or superseded pair. All
  three merges landed (`88ab8d84c`, `0e194e05f`, `052957515`); the four
  remaining spec↔plan pairs are legitimate design→implementation pairs.
- **`blocks_on` resolution:** `python scripts/verify_plan_blocks.py --fleet` →
  *"12 entries checked across 9 documents, 6 stores, 4 repo roots"*, 0 findings,
  exit 0.
- **`scripts/audit_plan_index.py`** → "OK: 322 paths consistent" — the *other*
  index is clean.
- **`scripts/audit_requirements.py`** → Phantoms 0, Orphans 0, Unnamespaced 0.
- **`scripts/audit_orphans.py --baseline`** → exit 0.
- **Frontmatter legality: 32/32** indexed plans have a legal `status`, `role`
  and `kind`.
- **Blocker resolution has five states with correct precedence**, and shipped
  plans stay in the corpus so a shipped blocker resolves RESOLVED, not MISSING.
- **Cross-repo blocker resolution works** for `<repo>/<path>` targets.
- **Determinism:** two consecutive renders are byte-identical; ties break on
  `(repo, path)`, not filesystem walk order.
- **The renderer escapes `|`** in table cells, and all 55 links in the tracked
  document resolve.
- **The index does not index itself** — `cron_core.py:109-111` excludes it.
- **Requirement traceability holds:** 13/13 referenced, no orphans.
- **The `--all-repos` tracked-path refusal works** and its message is
  actionable.
- **The task→workflow dispatch edge is registered, and its shape gate is
  genuine** — but the edge itself did not work. The live server serves 180
  tools including `mahavishnu_tasks_handoff_to_workflow`;
  `mahavishnu/mcp/tool_versions.py` holds exactly 180 names, matching the live
  surface. The shape gate genuinely compares field names, requiredness **and**
  defaults, and a mismatch skips registration with a warning rather than
  crashing the server (`mahavishnu/mcp/server_core.py:1716-1725`).
  **Correction (2026-11-29, during remediation):** the audit's own claim here
  was too generous. It rested on the code path existing and the tool being
  registered — not on the client being able to *call* session-buddy.
  `mahavishnu/mcp/tools/tasks_session_buddy_client.py:104,117` called
  `"tasks_get"` and `"tasks_link_workflow"`; the live server serves neither
  bare spelling (226 tools, all prefixed `session_buddy_`). `_call` returns
  `{}` for an unknown name rather than raising, so `tasks_handoff.py:653`
  raised `ValueError("task content is empty")` and **no workflow was ever
  dispatched through this edge in production**. The probe task's populated
  `workflow_id` had been written by a *manual* `tasks_link_workflow` call,
  which is why the store looked wired. A silent falsy return from a
  wrong-name call is the defect class: "wrong tool name" must not be
  indistinguishable from "the task does not exist".
- **`tasks_link_workflow` is the sole writer of `Task.workflow_id`**, and the
  caller-metadata bag provably cannot reach it — confirmed live: a forged
  `{"workflow_id": "wf_forged"}` did not move the field.
- **All 18 workflow playbooks exist, are git-tracked, frontmatter-valid and
  `status: active`**, and `tests/unit/test_workflow_skills.py` is a real
  passing guard over them.
- **The index renderer is faithful** — every rendered Surface value equals the
  live computed surface. The surface defect is upstream of the renderer.
- **PEP 758 `except A, B:` without parentheses** at
  `scripts/regenerate_execution_index.py:284` is valid on this repo's Python
  3.14 and is the declared house style. It is not a defect.

## 8. Remediation order

Ranked by reader impact ÷ fix cost.

01. **Put the check on the merge path.** Add `-t` to `CRACKERJACK_INVOCATION`
    (`mahavishnu/core/merge_to_main.py:140`), or add a fast hook running
    `scripts/regenerate_execution_index.py --check`. Without this, everything
    below decays again on the next plan commit. *One line.*
02. **Stop the `entries[0]` fallback masquerading as a recommendation**
    (`surfaces.py:261`). Return `confident=False` with `detail=""` when
    `_match_entry` finds nothing. One change, and it would have surfaced all
    30 unconfident rows instead of naming a disabled pool at `Confidence 1.00`.
03. **Regenerate the index** — `python scripts/regenerate_execution_index.py`.
    Restores 32 plans / 3 bundles, adds the missing row, restores the banner
    spec's `active` status, and clears 4 failing tests at once.
04. **Change `render.py:79` to emit `superseded_by:`**, matching
    `docs/archive-index.md` and mdformat's canonical spelling. Closes the
    regenerate/format loop. *One line.*
05. **Carry `detail` and the surface's `reason` on `PlanRecommendation`**
    (`ranking.py:70-91`, dropped at `index.py:192-197`), render both
    (`render.py:124`), and add the Detail column the plan's own Task 6 table
    specifies. Today the reader is told "pool" and must re-derive the
    recommendation by hand.
06. **Split `implementation_repo` on commas** in `bundles.py:425-432` and
    `surfaces.py:302-313`, then re-check the own-repo exclusion. Fixes a
    published false statement and defeats D25.
07. **Give Confidence and Reason meaning.** A confidence that falls when a
    blocker is PENDING, and a reason that says the plan is blocked. These are
    what the document is read for.
08. **Repair `task-orchestration-review`**: fix the 11 MCP tool names, restore
    or delete the 3 documentation targets, re-point the phase schedule, and
    either give it the naming convention the other playbooks have plus a
    catalog entry, or retire it.
    Un-escape the underscores so the two MCP-reference guards can see it.
09. **Add a phase-boundary review gate** to the playbooks, or amend root
    `CLAUDE.md` and `docs/decisions/wire-up-contract.md:51-52` to stop
    claiming one exists.
10. **Add the outcome write-back** for the task→workflow channel, or amend the
    plan and spec to say the outcome is polled rather than written back. The
    current contract is silent and the reader is misled.
11. **Give the wiring-discipline §4 rule an enforcement point** — a script
    asserting every registered tool has a non-empty-asserting
    `tests/integration/test_<tool>_e2e.py`, wired into the merge gate.
12. **Fix the bundle key** so a membership change does not re-mint the id.
13. **Decide the corpus scope.** Either widen it to `docs/feature-tracking/`
    and include `kind: audit` plans, or state the exclusion in the document —
    today a reader cannot distinguish "all the open work" from "a filtered
    subset"; 62 of 94 records are excluded and the document says nothing.
14. **Make the tracked document a pure function of the corpus** — pin the
    skills scan to the repo, not `~/.claude/skills`, and filter the corpus walk
    to git-tracked files. Then the `--check` failure means what it says.
15. **Distinguish MISSING from BROKEN** for a dangling `blocks_on`, and fail
    loudly on an unmapped status.
16. **Widen the `Fulfils` audit** to the bold form and to blocks missing a
    field; add the 4 worker-compaction blocks to the baseline so the repair
    plan's exit criterion is honest.
17. **Refresh the plan's "Implementation status" block** — the counts, the
    "CI gate" framing, the node id, and the D25 figures. It is currently a
    second stale document.
18. **Plan-level fixes**: the two wrong tool names, the missing Phase 4
    contract block, the feature-tracking vocabulary, the `kind: audit`
    exclusion.

## 9. Claims refuted or refined during this audit

Recorded because the corrections are as useful as the findings.

- **"A malformed YAML frontmatter silently drops the plan."** *Refuted as
  stated.* The parent session's own reproduction shows the plan **survives**
  (`Ranked plans: 2`, "Broken plan" present): the frontmatter parser falls
  back to a scalar parser and recovers the status. The real silent drop is
  narrower — no frontmatter, or an unmapped `status` value.
- **"The fleet path uses the checkout's directory name."** *Refuted.* `root`
  is a `RepoRoot`, and `RepoRoot.name` is the manifest's `name:` field
  (`repos.py:117-133`). The namespace split does not exist.
- **"The index's `Bundles: 3` count is wrong."** *Refuted.* The bundle
  **count** is correct; only one bundle's **id** is wrong.
- **"The task-system and workflow layer has dangling references."** *Refuted
  for the bulk of it.* Every workflow playbook, agent, script and MCP tool the
  plans invoke resolves, except the specific names listed in §5.3.
- **"The plan and its spec are absent from the corpus."** *Refuted.* Both are
  present and excluded by the documented scope table — the intended behaviour.
- **"The sibling index already emits the mdformat-compatible spelling."**
  *Refined.* `docs/archive-index.md` is a *tracked file*, and the format hook
  had already rewritten it; its generator emitted `superseded_by: null` and
  escaped nothing. The defect was latent in both generators and masked in the
  sibling by a file that had been through the hook.

## 10. Remediation status (2026-11-30)

The findings above were remediated. This section records **how to verify** the
result and **what was deliberately not changed**, because a gate that nobody
re-runs is the same gap the audit found.

### Verify

```bash
cd ~/Projects/mahavishnu
.venv/bin/python scripts/regenerate_execution_index.py --check   # exit 0
.venv/bin/python scripts/regenerate_archive_index.py --check    # exit 0
.venv/bin/python scripts/audit_plan_index.py                     # exit 0
.venv/bin/python scripts/audit_orphans.py \
  --baseline docs/audit-inventory/orphan-baseline.json           # exit 0
.venv/bin/python scripts/audit_contract_requirements.py \
  --baseline docs/audit-inventory/contract-requirements-baseline.json
.venv/bin/python scripts/audit_mcp_tool_e2e.py \
  --baseline docs/audit-inventory/mcp-tool-e2e-baseline.json
.venv/bin/python -m pytest tests/integration/test_ci_gates.py \
  -q --no-cov -p no:cacheprovider
```

**The baseline form is the gate.** A baseline-then-tighten script run *without*
`--baseline` reports every known finding as new — `audit_plan_citations.py`
bare reports 303; with `--baseline` it reports the un-baselined remainder. The
number that means something is the second one.

### The shape of the remediation

Three principles, applied consistently:

1. **One source of truth per fact, and it owns its vocabulary.** The corpus
   feed reports what it read; the scope table decides what a status or a role
   may say. That is why `status` and `role` became plain `str` — a `Literal`
   in the record type turned one unmapped document into a whole-corpus crash.
2. **Disclose what was left out.** The index now prints its scope, its
   exclusions and their reasons. A reader can see what the ranking did not
   consider instead of inferring it from a shorter table.
3. **A gate must fail on what it is about.** Where a check could not run, it
   fails loudly rather than skipping: a missing trusted generator is a
   misconfiguration, not a pass.

### Deliberately not changed

- **The Score column is still a rule, not a measurement.** It was made
  *honest* — the legend says so — rather than replaced with something that
  pretends to measure importance.
- **The Surface column names a reason more often than it names a surface.** A
  plan's `topic` is a workstream slug and the catalogue holds surface names;
  there is no lexical relationship between the two vocabularies. The honest
  fix is to match on something that names a surface, which changes what the
  column means and needs its own decision.
- **Two ~2.8 s of import cost remain on the merge path.** `workers/manager.py`
  → `capabilities/_observability.py` → `websocket.server` → `fastmcp`. The
  eager import is deliberate — its comment reads *"Resolve the websocket
  broadcast helper at import time so wiring bugs surface"* — and trading a
  startup-time diagnostic for speed is the wrong trade in a repo whose whole
  remediation was about failing early.
- **The remaining ~0.6k of headroom under the 15,000-token agent-catalog
  limit.** The next addition to the catalogue has to be justified against the
  limit, not against the old ~1.2k cushion. See
  `docs/decisions/agent-curation-strategy.md`.

### Corrections found while remediating

- **The baseline is not line-keyed.** `audit_plan_citations.py`'s matching
  identity is `(document, category, reference)`; the line is payload only, and
  the docstring says why — *"a gate that cries wolf gets regenerated
  reflexively until it stops gating anything."* Editing a plan therefore does
  not invalidate its baseline entries.
- **The `role` failure was total, not partial.** One unmapped role lost all
  94 documents, not one.
- **A "referenced but not local" agent is not necessarily missing.** Five
  fastblocks-stack agents were named in this repository's decision records
  *in order to record that they had been moved elsewhere*. A mention is not a
  dependency; `docs/decisions/2026-08-24-bodai-mcp-routing-pattern.md` §3
  ("agents are scoped to the project that uses them") is the rule that
  decided it.
- **Two gates were passing for the wrong reason.** `audit_orphans.py` could
  not see a call dispatched through a name lookup, and the publisher's
  `--check` reported a sanitised remote correctly only after the fix. Both
  were found by re-running the gate rather than by reading it.
- **The archive index carried the same latent defect as the execution index.**
  Its generator emitted `superseded_by: null` and escaped nothing, so the
  formatter rewrote the file it wrote — an underscore and an asterisk in two
  archived plans' titles besides the frontmatter. The tracked file looked
  right only because the hook had rewritten it. The generator now runs the
  formatter over its own output, so the two agree by construction and
  `--check` is green.
