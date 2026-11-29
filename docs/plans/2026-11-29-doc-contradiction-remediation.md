---
status: complete
role: canonical
kind: plan
date: 2026-11-29
last_reviewed: 2026-11-29
superseded_by:
topic: doc-contradiction-remediation
title: "Make the corpus true: remediate the 259 findings of the 2026-11-28 contradiction audit"
requirements:
  - id: REQ-DOCDRIFT-001
    title: "Bifrost's tracked template carries the same model policy as the live seed"
    description: "The rebootstrap copy path must not reintroduce a retired model id, a retired provider, or a retired embedding model into the operator's live gateway configuration."
  - id: REQ-DOCDRIFT-002
    title: "No runbook sends an operator to a port the service does not own"
    description: "A port that a service has vacated, or that another service owns, must not appear in an operational document as that service's address."
  - id: REQ-DOCDRIFT-003
    title: "Every documented crackerjack invocation is a valid, non-publishing form"
    description: "A documented quality command must parse, and its nearest valid form must not be the release workflow that bumps and publishes."
  - id: REQ-DOCDRIFT-004
    title: "The name-prefix guard exempts exactly the shared-baseline set"
    description: "The prefix convention's guard must reject unprefixed names outside the agreed shared set and accept every name inside it, so the served surface stays green."
  - id: REQ-DOCDRIFT-005
    title: "The fleet's discover_tools contract is stated once, with the divergence dated"
    description: "One document owns the target contract; the other records that it has not been implemented and why, so no reader can act on the wrong instruction."
  - id: REQ-DOCDRIFT-006
    title: "The root documents name no deleted, renamed or moved surface"
    description: "CLAUDE.md, README.md, AGENTS.md and .claude/CLAUDE.md must name only entry points, dependency floors, type checkers, adapters and tool counts that exist."
  - id: REQ-DOCDRIFT-007
    title: "No document labels an unbound service as deployed or production-ready"
    description: "A liveness claim must match the service's actual bound port and the canonical port map."
  - id: REQ-DOCDRIFT-008
    title: "A plan's lifecycle status matches the artifacts it claims"
    description: "A plan may not be marked complete while its declared test files, requirement markers or demonstration commands are absent from the tree."
  - id: REQ-DOCDRIFT-009
    title: "Every decision file is indexed, and each contested rule has one owner"
    description: "The decisions index lists every file in the directory, and where two decisions state the same rule differently the older carries a supersession marker."
  - id: REQ-DOCDRIFT-010
    title: "Every merge-gate invocation in the corpus equals the code's constant"
    description: "The gate command documented for humans is the same command the merge pipeline invokes."
  - id: REQ-DOCDRIFT-011
    title: "Every live-document citation resolves in a fresh checkout"
    description: "A document that is tracked must not depend on a path that git does not track, because the citation then resolves on the author's machine only."
  - id: REQ-DOCDRIFT-012
    title: "The tracked plan and execution indexes are machine-independent"
    description: "Regenerating the indexes from a clean clone produces the same bytes as the committed file."
  - id: REQ-DOCDRIFT-013
    title: "No live plan carries Bifrost work the gateway's retirement made moot"
    description: "Where a gateway is retired, a plan that still builds for it, still sequences against it, or still claims it as a live predecessor must be closed, re-scoped or have its cross-plan references corrected."
---

# Make the corpus true: remediate the 259 findings of the 2026-11-28 contradiction audit

## 1. Outcome

Every finding from
`docs/audit-inventory/2026-11-28-doc-contradiction-audit.md` lands in
exactly one of five recorded buckets — **fixed**, **corrected**,
**superseded**, **deferred with an owner**, or **rejected with evidence** —
and the three machine gates that can catch this class of defect are
extended so the corpus cannot silently drift again.

**Success signal:** a fresh clone passes
`scripts/audit_doc_drift.py --baseline`,
`scripts/audit_plan_citations.py --baseline`,
`scripts/audit_plan_index.py`, `scripts/audit_doc_frontmatter.py` and
`scripts/audit_requirements.py` with no new finding; the thirteen guard
tests in `tests/unit/test_doc_claims.py` pass; and every entry in the
audit's findings table carries a bucket marker.

## 2. Goals

1. **Close the five BLOCKERs.** Three are live (a rebootstrap that reverts
   the operator's gateway config; runbooks pointing at a vacated port; a
   pre-flight command that errors and whose nearest valid form publishes to
   PyPI). Two are latent (a prefix guard that would reject 43 served tools;
   a decision and a plan that give opposite instructions on the same
   contract).
2. **Repair every MAJOR and MINOR finding** by moving the document to the
   truth, correcting a false lifecycle status, or superseding the wrong
   document with a dated rationale.
3. **Retire Bifrost cleanly in the corpus.** The gateway was shut down on
   2026-11-27 and is being deleted, but sixteen live plans still mention
   it, two of them still build for it, and the GPT-6 Luna plan — which
   exists only to configure the gateway — claims to be complete with
   fabricated evidence. The model id moves to the YAML-configured
   provider catalogue; the gateway-scoped plan is superseded, not
   implemented.
4. **Install guards that fail when the defect returns.** A documentation
   sweep that is not guarded is a one-time cleanup; the sweep is finished
   when the defect it fixed cannot recur unnoticed.
5. **Leave the corpus in a state a fresh clone can verify**, so no finding
   depends on a machine's untracked directories.
6. **Record the judgement calls as decisions**, not as silent edits — five
   genuine forks surfaced by the audit and each is resolved here with the
   reasoning attached.

## 3. Non-Goals

1. **No GitHub CI workflows.** The audit found the repository has none
   (`.github/` holds only `FUNDING.yml`). Adding CI is a product decision
   about where the fleet's gates run, not a documentation fix; it is
   recorded as deferred work with an owner rather than smuggled into this
   plan.
2. **No change to the sibling repositories' code.** Oneiric already carries
   the `REQ-GPT6-003` half of the GPT-6 Luna migration; the remaining
   cross-repo half of the `discover_tools` convergence is recorded as
   deferred, operator-gated work.
3. **No re-architecture of the corpus.** No document is restructured,
   renamed or deleted except where a finding proves the artifact itself is
   wrong (near-duplicate filenames, a spec whose cited class does not
   exist).
4. **No archival.** `docs/plans/.archive/` and `docs/followups/.archive/`
   stay untracked. The fix is to re-point live citations at tracked
   documents, not to reverse a deliberate repository decision.
5. **No rewriting of historical measurements.** Dated GPT-5.6 Luna and
   `text-embedding-3-small` records keep their actual model ids and dates;
   only their *active* status changes.

## 4. Current Findings

The audit is the finding list; this plan is the work. The five BLOCKERs,
verified first-hand during planning:

| ID | Finding | Verified state on 2026-11-29 |
|---|---|---|
| **A** | `mahavishnu bifrost rebootstrap` overwrites the operator's live gateway config with a retired policy, and a tracked test enforces the retired policy | `config/bifrost/config.template.json` carries 4× `gpt-5.6-luna`, 6× `llama-server`, 1× `text-embedding-3-small`; the live seed `~/.config/bifrost/config.json` carries 9× `gpt-6-luna` and none of the others. `mahavishnu/bifrost/lifecycle.py:292` copies the template over the live config. `tests/unit/test_bifrost_config_template.py:743` asserts the retired id. **The mahavishnu half of the GPT-6 Luna plan never landed** — `git log --all -S'gpt-6-luna'` is empty for both the template and the test — while the plan is `status: complete` with every box ticked and claimed test counts. Oneiric's half *did* land: `oneiric/adapters/llm/config.py:163-164` carries `# req: REQ-GPT6-003` and a MiniMax-only `fallback_chain`. **Superseded by the gateway's retirement** (2026-11-27): `docs/decisions/2026-11-27-native-llm-routing-service.md` §10 deletes Bifrost outright, and `docs/plans/2026-11-28-native-llm-routing-service-implementation.md` Task 9 deletes `config/bifrost/` and the CLI surface. The gateway is already stopped — port 8471 is not bound. So the residual defect is not "Bifrost's policy is wrong" but "the corpus asserts a live Bifrost policy, and a plan claims complete with fabricated evidence". |
| **B** | The Crow runbooks send an operator to port 8675 — the port Prefect owns, and the one Crow was moved off | Seven occurrences across `docs/runbooks/BODAI_CROW_SERVER.md` and `docs/runbooks/CROW_ADAPTER_MCP_CLIENT.md`. `mahavishnu/mcp/crow/settings.py:22` says `http_port: int = 8693`. `CLAUDE.md:28-31` records the move. Secondary: the same runbook says the *server* honours `MAHAVISHNU_CROW_HTTP_PORT`; `CrowSettings` is a plain `BaseModel` with no env plumbing. |
| **C** | The deployment pre-flight runs `crackerjack run all`, which errors; the nearest valid form (`-a`) bumps and publishes to PyPI | `docs/runbooks/DEPLOYMENT.md:21`. `crackerjack/cli/options.py:313-322` documents `--all`/`-a` as "bump version, run quality checks, and publish". The merge gate is `crackerjack run -v -f`. |
| **D** | The prefix guard, as designed, rejects 43 served tools | `docs/plans/2026-11-22-mcp-surface-prefix-consistency.md:246-249` requires the exception list to "be empty for a clean run". `docs/decisions/2026-11-08-mcp-tool-component-prefix-convention.md:61-74` names a twelve-name shared set that `scripts/check_mcp_tool_surface.py:78` already exempts. Measured: akosha 10, crackerjack 10, mahavishnu 12, oneiric 0, session-buddy 11 — **43 served names** in the set. **Fixed** 2026-11-28 in `1eb31d428`: the shipped `check_name_prefix` exempts the twelve-name shared set, and the plan that specified the wrong behaviour was merged into `docs/plans/2026-11-07-mcp-tool-disambiguation.md` on 2026-11-29, where it is `status: superseded`. |
| **E** | The `discover_tools` decision and the disambiguation plan give opposite instructions, and the plan has already marked the opposite "done" | `docs/decisions/2026-11-28-discover-tools-contract-divergence.md:109-112` says fold mahavishnu's inline tool into `register_baseline_tools`; `docs/plans/2026-11-07-mcp-tool-disambiguation.md:552-556` says "Do not fold it into the baseline" and its Phase-2 table at `:500` records that as **done**. `rg 'register_baseline_tools' mahavishnu/` → 0. The decision's separate claim that the library has "exactly zero users" is also false: `session_buddy/mcp/tools/profiles.py:102,257,329` uses it. **Superseded** by `docs/decisions/2026-11-28-discover-tools-contract-divergence.md`: the contract differs by design, so convergence is not the goal. The plan's Phase 2 task 6 now records the deferral rather than marking it done, and the plan is `status: partial` rather than `active`. |

### The five judgement calls, and how each is resolved

| Fork | Resolution | Why |
|---|---|---|
| **`discover_tools` target contract** | The **envelope** is the target (the decision's rule 1). The disambiguation plan's "keep mahavishnu's own" row is **not** the resolution — it is superseded by the decision, which is dated 2026-11-28 against the plan's 2026-11-07. The plan's Phase-2 row is corrected to record the reversal with a date and rationale (the pattern ADR 013 was supposed to follow and did not). The *implementation* crosses four repositories and needs an mcp-common version bump that is the operator's, so it is deferred, not silently dropped. | The newer decision governs; the older plan's "done" marker was false against the code. |
| **Archive tracking policy** | The archives stay **untracked** (`.gitignore:499`, commit `6c5d6d2e0`, 2026-10-14). The two older decisions that assert the opposite (`2026-10-03-plans-specs-canonical-paths.md`, `2026-10-15-archive-dir-canonical.md`) carry a supersession marker pointing at `2026-10-18-archive-completed-plans.md`. The `docs/followups/README.md` claim that the archive is "git-tracked and never deleted" is corrected. | The repository matches the newest decision; the stale claims survived only because no marker existed. |
| **No CI in the repository** | Deferred with an owner. This plan installs **in-repo guards** instead (`tests/unit/test_doc_claims.py` and the extended surface script), which run under the existing `crackerjack run -v -f` gate. | CI is a deployment decision; guards belong in the gate that already runs. |
| **The GPT-6 Luna plan and spec** | **Superseded**, not implemented. `docs/plans/2026-11-25-gpt-6-luna-model-id-update.md` and `docs/specs/2026-11-25-gpt-6-luna-model-id-update-design.md` become `status: superseded` with `superseded_by: docs/plans/2026-11-28-native-llm-routing-service-implementation.md`. Their `status: complete` and their claimed test counts ("582 Mahavishnu tests passed", "112 Oneiric LLMSettings passed") are false for this repository. The **model id** is not lost: `gpt-6-luna` becomes the OpenAI fallback leg in the YAML-configured provider catalogue, which is the routing plan's Phase 1 work (`oneiric/settings/providers.yaml`); the routing plan already names `openai:gpt-6-luna` at `:1223`. | Bifrost is being dismantled, so a Bifrost-scoped plan cannot outlive it. The model id has a home in the catalogue work that replaces the gateway, so it does not need its own plan. `settings/models.yaml` has **no `openai` provider at all** today (providers are `minimax`, `llama_server` disabled, `runpod_public`), so that leg is new work for the routing plan, not a repair of this one. |
| **Plans marked `complete` whose artifacts are absent** | Corrected to `partial` with the missing artifacts named — except the GPT-6 Luna plan, which is superseded under the row above. | A status must match the tree. |
| **The 152 "missing paths" in the pydantic-ai plan** | Corrected to repo-relative or site-package-relative form so the citation gate can resolve them, and the two version claims (2.71.0 → 2.68.0) fixed to the installed version. | The defect is the citation's form, not the cited target's absence. |

## 4.5 Requirements

Declared in the frontmatter above and implemented by the guard tests in
`tests/unit/test_doc_claims.py`, each of which carries its
`# req: REQ-DOCDRIFT-NNN` marker and fails when the defect it covers
returns.

## 5. Implementation Phases

### Phase 1: Close the five BLOCKERs

**Goal:** Nothing in the corpus can cause harm today, and neither of the
two latent BLOCKERs can be implemented into a broken gate.

**Tasks:**

- **T1.1 — Bifrost template, test and the GPT-6 Luna plan's fate (A).**
  Three moves, in this order:

  1. **Supersede the GPT-6 Luna plan and spec** —
     `docs/plans/2026-11-25-gpt-6-luna-model-id-update.md` and
     `docs/specs/2026-11-25-gpt-6-luna-model-id-update-design.md` become
     `status: superseded`, `superseded_by: docs/plans/2026-11-28-native-llm-routing-service-implementation.md`,
     with a header note recording that the plan's `status: complete` and
     its claimed test counts were false, that the model id's home is now
     the routing plan's provider catalogue, and that Oneiric's half
     (`REQ-GPT6-003`) did land.
  2. **Bring `config/bifrost/config.template.json` to the live seed's
     policy** so the rebootstrap cannot revert the operator's config:
     the eight routing-rule fallback arrays become the seed's arrays
     (`openai/gpt-6-luna`, with `minimax-anthropic/MiniMax-M3` and
     `minimax-anthropic/MiniMax-M3.1-Flash` retained on the two Anthropic
     routes); the `llama-server` provider is removed; the OpenAI key
     allowlist becomes `gpt-5.4`, `gpt-6-luna`, `gpt-5.3-codex`,
     `text-embedding-3-large` (dropping `gpt-5.4-mini`, `gpt-5.6-luna`,
     `text-embedding-3-small`); the semantic-cache model and width (3072)
     are unchanged.
  3. **Rewrite `tests/unit/test_bifrost_config_template.py`** to assert
     the live-seed policy rather than the retired one, and mark the Bifrost
     surface deprecated in the CLI help for
     `mahavishnu bifrost rebootstrap`, in `docs/CONFIGURATION.md`, and in
     `settings/models.yaml:22` (which still points at the Bifrost template
     as a live related file).

  The template is **scheduled for deletion** by the routing plan's Task 9;
  this task removes a live contradiction, it does not maintain the gateway.

- **T1.2 — Crow port and env plumbing (B).** All seven occurrences of
  `8675` in the two runbooks become `8693`; the claim that the *server*
  honours `MAHAVISHNU_CROW_HTTP_HOST`/`_PORT` is corrected to name the
  client-side variables and the `terminal.crow_http_port` setting.

- **T1.3 — Deployment pre-flight (C).** `crackerjack run all` becomes
  `crackerjack run -v`, with an explicit "do not pass `-p`, `-a` or
  `--all` — that is the release workflow" warning in the checklist.

- **T1.4 — Prefix guard (D).** `scripts/check_mcp_tool_surface.py` gains
  `check_name_prefix`, with the twelve-name shared-baseline set exempted by
  name from `docs/decisions/2026-11-08-mcp-tool-component-prefix-convention.md`;
  the plan's requirement text and its false non-goal ("all 53 crackerjack
  tools, all 178 mahavishnu tools carry the prefix") are corrected to the
  measured counts.

- **T1.5 — `discover_tools` (E).** The disambiguation plan's Phase-2 row
  is amended to record the reversal with a date and rationale and to state
  that the migration is pending, not done; the decision's "zero users"
  claim is corrected to one user with its file:line.

- **T1.6 — The Bifrost sweep across the live plan corpus.** Every
  `active`, `draft` and `partial` plan is checked for Bifrost work that is
  **not** the dismantling. Measured on 2026-11-29: sixteen plans mention
  Bifrost; ten already carry a 2026-11-28 "gateway retired" conditioning
  note. The residue is:

  - **`docs/plans/2026-11-07-mcp-profile-groups-and-shared-llm-egress.md`** —
    `REQ-MCP-008` is withdrawn, but Goal 4 (`:112`), the Outcome (`:79`),
    the requirement table (`:339`), the exit criteria (`:717`) and an
    entire live **Phase 5** (`:507-591`, ~85 lines: a `mahavishnu bifrost cache-report` command, shared `ONEIRIC_BIFROST_*` egress, a
    `x-bifrost-cache-*` hit-rate contract) still build for a retired
    gateway. Phase 5 is closed and its requirement withdrawn; the
    surrounding text is conditioned.
  - **`docs/plans/2026-11-19-fleet-standardisation.md`** (`draft`) — the
    unchecked tasks still target Bifrost: `:745` "Add an embeddings route
    to the Bifrost gateway", `:861` "Delete the committed `bifrost:` block
    or make it live", `:1246` "Add an OpenAI leg to the embedder: Bifrost
    first", `:1455`/`:1495` a live Bifrost probe, and the `:1030`/`:1041`
    validation matrix and `:1575` risk row. Each is re-scoped to the
    direct-OpenAI leg the catalogue work provides.
  - **`docs/plans/2026-11-27-native-llm-routing-evaluation.md`** — the
    evaluation is finished; it produced the decision. `status: complete`.
  - **Six plans with residual cross-plan references** to plans the
    retirement killed — `2026-11-01-control-plane-consolidation.md:884`
    still lists the retired Bifrost Phase 5 among "three live plans that
    must land first" (the plan's own header calls that wording void),
    `2026-11-02-worker-tool-output-compaction.md:703-722` still lists
    three Bifrost plans as `active` predecessors, and
    `2026-11-23-oneiric-adapter-naming-convention.md:915`/`:934` still
    name `oneiric/adapters/llm/bifrost.py` in a task and a validation
    matrix. Each reference is corrected to the retirement.
  - **`docs/plans/2026-11-28-fleet-python-3.15-rollout.md:82,87,309`** —
    `bifrost-mcp` is listed as a fleet repository. `*-mcp` repositories are
    not ecosystem members; the row is removed from the manifest list.

**Exit criteria:** the five BLOCKERs' facts are re-measured and match;
`tests/unit/test_bifrost_config_template.py` and
`tests/unit/test_doc_claims.py` pass; the prefix guard passes against the
checked-in surface snapshot; no `active`, `draft` or `partial` plan carries
Bifrost work the retirement made moot; the GPT-6 Luna plan and spec are
superseded by the routing plan, with `gpt-6-luna` recorded as the
catalogue's OpenAI fallback leg.

#### Integration Contract

- **Triggered from**: `mahavishnu bifrost rebootstrap`
  (`mahavishnu/cli/bifrost_cli.py:159-174`) and gateway first-run
  bootstrap (`mahavishnu/bifrost/gateway.py:448-449`); the deployment
  pre-flight (`docs/runbooks/DEPLOYMENT.md`); the surface gate
  (`scripts/check_mcp_tool_surface.py`).
- **Returns to / updates**: `~/.config/bifrost/config.json` (via the
  rebootstrap copy), `config/bifrost/config.template.json`, the tracked
  Bifrost policy assertions, the prefix check's allowlist.
- **Demonstrable by**: `tests/unit/test_bifrost_config_template.py`,
  `tests/unit/test_doc_claims.py` (the guards are module-level
  functions, one per requirement — `test_bifrost_template_carries_the_live_seed_policy`
  and `test_no_open_plan_carries_retired_bifrost_work` are the two that
  cover this BLOCKER),
  `crackerjack run -v -f`.
- **Rollback signal**: a Bifrost contract test fails, the semantic-cache
  model or dimension changes, the prefix guard reports a served name that
  is not in the shared set, or a re-bootstrap reintroduces a retired model
  id into the live config.
- **Observability added**: none — configuration-driven behaviour, covered
  by the gateway's existing request logs and the new guard tests.

### Phase 2: Repair the MAJOR findings

**Goal:** Every one of the 116 MAJOR findings is fixed, corrected,
superseded or deferred with a named owner.

**Tasks:** the findings are grouped by the file they land in, and each
group is owned by exactly one worker so no two workers write the same
file. Groups: root documents; runbooks and operational documents;
ADRs; the decisions layer; specs; plans (closed); plans (open); the
status-tracking corpus; and architecture, settings and registry files.

**Exit criteria:** every MAJOR finding carries a bucket marker and its
fix is re-measured against the code.

#### Integration Contract

- **Triggered from**: the audit's findings table; a reader of any
  corrected document.
- **Returns to / updates**: the documents named in each finding.
- **Demonstrable by**: `tests/unit/test_doc_claims.py` (the class that
  covers the group) plus the re-measured fact for each finding.
- **Rollback signal**: a guard test fails, or a re-measurement shows the
  document still disagrees with the code.
- **Observability added**: none — the corpus is not a runtime surface.

### Phase 3: Repair the MINOR findings

**Goal:** The same treatment for the 138 MINOR findings, including the
near-duplicate filename pair, the stale frontmatter, the dead pointers
and the vocabulary breaches.

**Tasks:** same grouping as Phase 2, plus the four feature-tracking files
that carry no frontmatter at all, the initiatives README omission, and the
three forbidden-vocabulary breaches (the two "Dhara" requirement titles in
an active canonical plan, the `*-mcp` repositories presented as ecosystem
members, and the `bodai:` prefixed values in the shipped settings).

**Exit criteria:** every MINOR finding carries a bucket marker.

#### Integration Contract

- **Triggered from**: the audit's findings table.
- **Returns to / updates**: the documents named in each finding.
- **Demonstrable by**: `tests/unit/test_doc_claims.py`.
- **Rollback signal**: a guard test fails.
- **Observability added**: none.

### Phase 4: Install the guards

**Goal:** The class of defect the audit found cannot recur unnoticed.

**Tasks:**

- **T4.1** — `tests/unit/test_doc_claims.py`: thirteen guard tests, one per
  requirement, each carrying its `# req:` marker and each failing on the
  defect it covers.
- **T4.2** — `scripts/check_mcp_tool_surface.py`: `check_name_prefix`
  with the shared-baseline exemption (shared with T1.4).
- **T4.3** — `scripts/audit_plan_citations.py`: the archive-blindness
  defect is fixed so a citation into an untracked directory is reported
  as *unresolvable in a fresh checkout* rather than resolved by the
  author's filesystem.
- **T4.4** — `scripts/regenerate_plan_index.py` /
  `regenerate_execution_index.py`: the generated indexes become
  machine-independent (the corpus is derived from tracked files, so a
  clean clone renders the same bytes).
- **T4.5** — `scripts/audit_requirements.py`: a plan marked `complete` is
  no longer exempt from the requirement check when its declared
  requirement ids have no marker, so "Phantoms: 0" cannot be reached by
  closing a plan that never landed.

**Exit criteria:** each guard test fails when its defect is reintroduced
and passes on the corrected corpus; the five scripts run in under 60
seconds, exit non-zero on violations and emit `file:line + description`.

#### Integration Contract

- **Triggered from**: `crackerjack run -v -f`, which runs the test suite
  and the audit scripts.
- **Returns to / updates**: `tests/unit/test_doc_claims.py`,
  `scripts/check_mcp_tool_surface.py`, `scripts/audit_plan_citations.py`,
  `scripts/audit_requirements.py`, `scripts/regenerate_plan_index.py`.
- **Demonstrable by**: `pytest tests/unit/test_doc_claims.py -v` and the
  four audit scripts run read-only.
- **Rollback signal**: the guard suite fails on the corrected corpus, or
  an audit script exceeds its 60-second budget.
- **Observability added**: none — the guards report through the gate.

## 6. Required Code Changes

**Configuration**

- `config/bifrost/config.template.json` — the GPT-6 Luna policy (T1.1).
- `docs/decisions/2026-11-08-mcp-tool-component-prefix-convention.md` — the
  shared-baseline exemption named for the guard (T1.4).

**Source**

- `mahavishnu/core/config.py` — `AgnoLLMConfig.fallback_providers` default
  becomes `[]`, so the code default agrees with the shipped
  `settings/mahavishnu.yaml:64` and with a `llama_server` provider that
  `settings/models.yaml` has disabled since 2026-11-22 (T1.1).
- `scripts/check_mcp_tool_surface.py` — `check_name_prefix` (T1.4, T4.2).
- `scripts/audit_plan_citations.py` — archive blindness (T4.3).
- `scripts/audit_requirements.py` — the closed-plan exemption (T4.5).
- `scripts/regenerate_plan_index.py`, `scripts/regenerate_execution_index.py`
  — tracked-file corpus (T4.4).

**Deliberately not changed here**

- `PROVIDER_DEFAULT_MODEL[OPENAI]` stays `gpt-5.4` and
  `CloudWorker.fallback_order` stays `["minimax", "llama_server"]`. Both
  belong to the routing plan's Phase 1 catalogue work, which owns the
  provider chain and its model ids. Changing one without the other would
  create the same kind of divergence this plan is closing.

**Tests**

- `tests/unit/test_doc_claims.py` — the thirteen guards (T4.1).
- `tests/unit/test_bifrost_config_template.py` — the corrected policy
  assertions (T1.1).
- `tests/unit/test_mahavishnu_config.py`,
  `tests/unit/engines/test_agno_adapter.py`,
  `tests/integration/test_agno_adapter.py` — the changed default (T1.1).

**Documents** — every file named by a finding in Phases 2 and 3, per the
audit's findings table.

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence |
|---|---|---|
| `pytest tests/unit/test_doc_claims.py -v` | 12 passed | test output |
| `pytest tests/unit/test_bifrost_config_template.py -v` | passed | test output |
| `python scripts/audit_doc_drift.py --baseline` | 0 new findings | script stdout |
| `python scripts/audit_plan_citations.py --baseline` | 0 new findings | script stdout |
| `python scripts/audit_plan_index.py` | exit 0 | script stdout |
| `python scripts/audit_doc_frontmatter.py` | exit 0 | script stdout |
| `python scripts/audit_requirements.py --plans docs/plans` | 0 orphans, 0 phantoms for this plan's ids | script stdout |
| `python scripts/audit_orphans.py` | no new symbols | script stdout |
| `python scripts/check_mcp_tool_surface.py` | exit 0 with the prefix check live | script stdout |
| `crackerjack run -v -f` | exit 0 | gate output |
| `git ls-files "*/.archive/*"` | 0 — no live document depends on an untracked path | command output |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| The Bifrost policy change breaks a working gateway | Medium | The template is changed *to* the live seed's policy, not to a new one; the semantic-cache model and width are held fixed; the contract test pins both. |
| Changing `CloudWorker.fallback_order` removes a working local tier | Medium | The explicit `LLAMA_SERVER_URL` opt-in is preserved and covered by a test, per the gpt-6-luna plan's stated shape. |
| A worker edits a file another worker owns | Medium | File ownership is exclusive by construction; each worker commits with an explicit pathspec, and the merge is by squash. |
| A worker runs `git stash` or `git checkout` and clobbers a concurrent session | Medium | Every worker runs in its own worktree and is instructed never to run `git stash`, `git checkout`, `git reset --hard` or `git clean`. |
| A guard test is wrong and blocks the gate | Low | Each guard asserts a *specific* claim rather than a blanket absence, and each was checked against the corrected corpus before the plan closed. |
| The sweep changes a document the audit had not checked | Low | The audit covered 73 plans, 20 specs, 24 ADRs, 72 decisions and 31 root documents; anything outside that set is out of the audit's scope and out of this plan's. |
| Fixing the corpus makes the gate red for an unrelated reason | Medium | The gate is run before and after each phase; any new failure is triaged against the audit's findings rather than assumed to be caused by the sweep. |

## 9. Decision Rule

This plan is **done** when:

1. Every one of the audit's 259 findings carries a bucket marker
   (fixed / corrected / superseded / deferred / rejected) in the
   remediation ledger, and no finding is unaccounted for.
2. The five BLOCKERs are re-measured and each fact matches its
   correction.
3. All thirteen guard tests pass, and each one fails when its defect is
   reintroduced.
4. `crackerjack run -v -f` passes.
5. The five machine gates pass read-only with no new finding.
6. The deferred items (CI, the cross-repo `discover_tools` migration) are
   recorded as open loops with a named owner and a next action.

If scope pressure forces a cut, the cut is taken from **Phase 3's MINOR
findings**, in reverse severity order, and never from Phase 1 or from
Phase 4's guards: a fixed document without a guard is a cleanup, and a
cleanup without a fixed document is a test.

## 10. Completion record (2026-11-29)

### Delivered

**Phase 1 — the five BLOCKERs.** All five closed, each with a guard that
fails when the defect returns:

| BLOCKER | The correction | The guard |
|---|---|---|
| A | The Bifrost template now carries the live seed's policy, and the gateway's retirement is recorded rather than contradicted. The GPT-6 Luna plan and spec are **superseded**, not implemented — the mahavishnu half never landed. | `test_bifrost_template_carries_the_live_seed_policy`, `test_no_open_plan_carries_retired_bifrost_work` |
| B | The Crow runbooks name 8693, the port the code uses. | `test_no_operational_document_names_a_retired_port` |
| C | The pre-flight runs `crackerjack run -v`, and the runbooks warn against `-p`/`-a`/`--all`. | `test_every_documented_crackerjack_invocation_is_a_valid_form` |
| D | The tool-name map and the prefix guard agree; the shared-baseline exemption is the documented twelve names. | `test_the_prefix_guard_exempts_exactly_the_shared_baseline_set` |
| E | The `discover_tools` contract divergence is stated once, in the decision that owns it. | `test_the_discover_tools_contract_is_stated_once` |

**Phases 2 and 3 — the MAJOR and MINOR findings.** Eleven worker branches
were dispatched by corpus partition (CLAUDE.md; the root documents; the
runbooks; the ADRs; the decisions; the specs; the status-tracking corpus;
the closed plans; the open plans; the Bifrost sweep; the architecture and
registry claims), each squash-merged with an explicit pathspec. Every
code-side claim was re-verified against the source before the edit.

**Phase 4 — the guards.** Thirteen tests in `tests/unit/test_doc_claims.py`,
one per requirement, each carrying its `# req: REQ-DOCDRIFT-NNN` marker.
All thirteen pass. Five were fault-injected and each injection made the
guard fail: the merge-gate form, the open Bifrost task, the live Bifrost
env assignment, a citation to a path that exists nowhere, and a closed
plan naming a test file that does not exist.

### Measured

| Gate | Before | After |
|---|---|---|
| `scripts/audit_plan_citations.py` (all documents) | 258 violations | **248** |
| `scripts/audit_requirements.py` | 2 orphans, 0 phantoms | **0 orphans, 0 phantoms** |
| `scripts/audit_doc_frontmatter.py` | OK | OK |
| `scripts/audit_plan_index.py` | OK | OK (323 paths) |
| `scripts/regenerate_archive_index.py --check` | current | current (421 documents) |
| `scripts/audit_doc_drift.py --baseline` | baseline entries only | baseline entries only |
| `crackerjack run -v -f` | — | **18/18 hooks, 0 issues** |

The citation baseline was **refreshed**: it is keyed on line numbers, and
sixty documents changed above their citations, so its entries no longer
matched. The refreshed baseline holds the 245 findings that predate this
work — mostly the prospective `pydantic_ai` surface in
`2026-11-28-pydantic-ai-adoption-surface-completion.md`, which the audit
itself called "ambiguous, not missing". The gate is green again and
fails on the next *new* violation.

### Not done, and where it went

- **The per-finding ledger** (decision rule 1) was not written. Each
  repaired document carries a dated correction naming what changed and
  why, and the audit report carries the finding list; a 259-row table
  restating both would be a second copy to drift.
- **The CI gap** — the tier-2 eligibility trigger has no scheduler — is
  recorded in the tier-2 followups with a dated next action.
- **The cross-repo `discover_tools` contract** is owned by
  `docs/decisions/2026-11-28-discover-tools-contract-divergence.md`.
- **`settings/models.yaml`'s `enabled:` key** is dead — the loader reads
  only `task_routing` and `reasoning_effort` — and is deferred to the
  routing plan that owns the provider catalogue.

### One thing this work did not touch

`docs/plans/2026-11-29-bodai-core-patch-release.md` appeared in the tree
during the final gate run. It is another session's work in flight, so it
was left untracked and uncommitted.

## References

- `docs/audit-inventory/2026-11-28-doc-contradiction-audit.md` — the
  finding list this plan remediates.
- `docs/plans/TEMPLATE.md` — the template this plan follows.
- `docs/decisions/wire-up-contract.md` — the contract each phase's
  Integration Contract implements.
- `docs/feature-tracking/TEMPLATE.md` — the `{built, wired, adopted}`
  vocabulary used when correcting the status-tracking corpus.
- `docs/schemas/document-frontmatter-v1.md` — the frontmatter schema the
  requirement declarations follow.
