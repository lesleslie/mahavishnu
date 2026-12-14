---
status: complete
role: implementation
kind: plan
date: 2026-11-28
last_reviewed: 2026-11-28
superseded_by:
topic: slash-command-consolidation
title: "Slash Command Consolidation — Three-Way Split Across the Bodai Core Six"
requirements:
  - id: REQ-SLASHCMD-001
    title: "Crackerjack command catalogue advertises only live surfaces"
  - id: REQ-SLASHCMD-002
    title: "No orphaned or malformed command files remain in the core six"
  - id: REQ-SLASHCMD-003
    title: "Cross-component activity is reachable through an MCP tool"
  - id: REQ-SLASHCMD-004
    title: "Merge pipeline is reachable through an MCP tool with push human-gated"
  - id: REQ-SLASHCMD-005
    title: "Workflow playbooks live as skills, not slash commands"
  - id: REQ-SLASHCMD-006
    title: "No 1:1 MCP wrapper slash commands remain in the core six"
  - id: REQ-SLASHCMD-007
    title: "Slash-command decision records the three-way classification"
  - id: REQ-SLASHCMD-008
    title: "Tool version registry and surface snapshot stay consistent"
---

# Slash Command Consolidation Implementation Plan

> **Update (2026-12-11).** The playbook names this plan pins were
> namespaced (`workflows:<category>:<slug>`); they are now the playbooks'
> directory names, because the skills loader the second harness uses loads
> a skill only when its name equals its directory. The playbook names in
> this file's prose, and the name literals inside the recorded code
> below, are the names the files have today; the identifiers in that
> code — `WORKFLOW_SKILL_NAMES` and the test it names — are the ones
> this plan's step 1 wrote. The shape of the move this plan describes is
> unchanged.
>
> The pinned list changed meaning on 2026-12-11 as well. It was a set of
> invocation names (`WORKFLOW_SKILL_NAMES`, asserted by
> `test_workflow_skill_names_are_unchanged`); it is now a set of
> directories (`WORKFLOW_SKILL_DIRECTORIES`), and the guard is split
> between the pinned-set test and a test that each `name:` equals its
> directory.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Retire the 21 Claude Code slash commands in the Bodai core six down to 19 skills plus 2 new MCP tools, fixing three live defects on the way, with no capability lost and the portable (MCP) surface strictly larger.

**Architecture:** A three-way split, not a blanket retire. Thin MCP wrappers are deleted. Real capability with no MCP counterpart is *promoted* to an MCP tool first, then its command is deleted. Methodology playbooks with no tool counterpart at all are *moved* to `.claude/skills/`, which is the cross-harness layer the 2026-10-09 decision already nominates.

**Tech Stack:** Python 3.14, FastMCP (`@mcp.tool()`), `TypedDict` return projections, `pytest` + `pytest-asyncio` (auto mode), Claude Code skill format (`SKILL.md`).

**Spec:** `docs/decisions/2026-10-09-slash-commands-multi-call-only.md` (canonical, active) — the decision this plan operationalises. Supporting: `docs/decisions/2026-10-03-trunk-based-agent-review.md`, `docs/decisions/2026-10-13-prepushconsolidationgate.md`, `CLAUDE.md` § Process Discipline.

## Global Constraints

- A slash command file is justified only when it orchestrates ≥2 distinct tool calls. A 1:1 wrapper is forbidden; delete the file and let the MCP tool be the API. (`docs/decisions/2026-10-09-slash-commands-multi-call-only.md` § Decision rule)
- MCP tool return types are `TypedDict`, never `Any`. (`mahavishnu/mcp/tools/jot_tools.py` module docstring, R11 / TD-H5)
- Every new MCP tool needs an entry in `mahavishnu/mcp/tool_versions.py` at version `"1.0.0"`. `scripts/check_mcp_tool_surface.py::check_registry` fails in **both** directions — advertised-but-unserved and served-but-unadvertised.
- **Two dispatch surfaces must both be wired.** `mahavishnu/mcp/tools/profiles.py` (canonical W0: `REGISTRATION_MAP` + the tier lists) *and* `mahavishnu/mcp/bootstrap.py` (legacy: `register_profile_tools()` + `_OPTIONAL_TOOL_BLOCKS`). `bootstrap.py`'s own docstring states it: *"every group the W0 helper registers … is also registered here. If any runtime path falls back to this legacy path, those groups MUST still be wired."* Missing the legacy path means the tools are silently absent at runtime.
- `require_mcp_auth` requires an explicit `required_permission`; omitting it raises `ConfigurationError` at decoration time. It is fail-closed with no bypass flag.
- `run_pipeline` is **synchronous and blocking**. Call it via `asyncio.to_thread` so it does not stall the event loop.
- Doc tool/group counts are asserted **exactly** (headroom 0) by `tests/unit/test_mcp_tool_inventory.py`. Every `N tools` and `N groups` claim in `README.md` and `CLAUDE.md` must move together with the code.
- Line length 88. `from __future__ import annotations` first non-comment line of every source file. `X | None` not `Optional[X]`. `pathlib.Path` not `os.path`. Imports sorted within sections.
- No `assert` in `mahavishnu/**` (bandit B101). No `print()` in library code — use a logger. In `except` blocks use `logger.exception(...)`, never `logger.error(..., exc_info=True)`.
- Every plan phase deliverable carries an Integration Contract block (`docs/plans/TEMPLATE.md`).
- Requirement IDs are namespaced `REQ-SLASHCMD-NNN` and must appear in code as `# req: REQ-SLASHCMD-NNN`, `# Implements: REQ-SLASHCMD-NNN`, or `@pytest.mark.req(["REQ-SLASHCMD-NNN"])`.
- Do not put YAML comments in frontmatter — `scripts/regenerate_plan_index.py` reads the first `# ` line in the whole file as the title.
- Git commits: author `les <les@wedgwoodwebworks.com>` (this repo's
  `git config user.name`/`user.email`, and the identity every commit in
  its history carries), no `Co-Authored-By` trailer, no force-push, no
  push to origin without explicit operator approval.
- Never commit another session's WIP. This plan's work lands in the worktree `~/.local/state/mahavishnu/worktrees/mahavishnu/feat-slash-command-consolidation/` on branch `feat/slash-command-consolidation`.

## Review Focus

Failure modes the phases imply but no step's test exercises. Each line names the condition, the expected behaviour, and the task that owns the test.

1. **The event bus is unreachable** (Redis down, `coredis` missing). `mahavishnu_get_bodai_status` must return an empty activity list, not raise and not report an error — the current command's contract is "no events yet", not a failure. → Task 3, `test_bodai_status_returns_empty_when_bus_unreachable`.
2. **The bus is reachable but empty.** Same empty-list contract, distinguishable from the unreachable case only by a `bus_reachable` flag. → Task 3.
3. **The merge pipeline is invoked through the MCP tool.** It must NOT push, and the tool must offer no way to ask it to. A default any caller can flip is not a mitigation — `user_id` is caller-controlled, so the RBAC gate is forgeable and documents the capability rather than authorising it. The same argument covers the checks: the review, the quality gate and the consolidation gate are not parameters either. → Task 4, `test_the_tool_exposes_no_bypass_parameter`.
4. **A merge pipeline stage fails mid-way** (review returns `block`, exit 1). The tool must return the pipeline's exit code and per-stage outcome, not swallow it into a generic error. → Task 4.
5. **A skill file is missing its `description:`.** The skill loader silently drops it and the playbook becomes undiscoverable — the same failure mode the 18 workflow files had under `.claude/commands/`. → Task 5, `test_every_workflow_skill_has_name_and_description`.
6. **The plan index no longer lists the moved playbooks.** `.claude/skills/` must become a discovered store, or the playbooks vanish from `docs/plans/PLAN_INDEX.md` entirely. → Task 6. Resolved the second way: they were never plans (`role: unknown`), so their leaving a *plan* index is correct. `audit_plan_index.py` passes and nothing links to the removed rows.
7. **The documented tool count drifts from the code.** `tests/unit/test_mcp_tool_inventory.py` asserts the first `N tools` claim in `README.md` and `CLAUDE.md` against `len(full_production/tool_names.json)` with **zero headroom**, and the first `N groups` claim against `len(FULL_REGISTRATIONS)`. The regex takes the *first* match, so leaving a second, stale claim in the same file fails the test even after the first is updated. → Task 6.4.
8. **A new tool group is registered on one dispatch surface only.** `profiles.py` and `bootstrap.py` are separate paths; the tool appears in `tools/list` under one and is absent under the other, depending on which the server took at startup. → Task 3.2 Step 2 and Task 4.2 Step 2, `test_merge_tools_profiles_registration.py`.
9. **`run_pipeline` blocks the event loop.** It is synchronous; calling it directly from an async tool freezes the server for the whole merge cycle. → Task 4.1, the `asyncio.to_thread` assertion.

______________________________________________________________________

## 1. Outcome

After this plan ships:

- The Bodai core six contain **zero** Claude Code slash commands in `.claude/commands/`.
- Two new MCP tools exist on the mahavishnu server — `mahavishnu_get_bodai_status` and `mahavishnu_merge_to_main` — so both capabilities are reachable from any MCP-capable harness, not just Claude Code.
- The 18 workflow playbooks are discoverable as skills under their existing invocation names (`release-governance`, …), unchanged for anyone who already uses them.
- Three live defects are fixed: the crackerjack phantom command catalogue, the orphaned `commands/mahavishnu-status.md`, and the stale `bodai-status` skill that names a retired data source.

**Success signal:** `find .claude/commands -name '*.md'` in any core-six repo returns nothing; `mcp__mahavishnu__mahavishnu_get_bodai_status` and `mcp__mahavishnu__mahavishnu_merge_to_main` both appear in `tools/list`; the skill catalogue still lists all 18 playbook names (the namespaced `workflows:*` form at the time; the directory names now).

## 2. Goals

1. Fix the three live defects without waiting for the consolidation. (REQ-SLASHCMD-001, REQ-SLASHCMD-002)
2. Delete the one 1:1 MCP wrapper command and replace its discoverability role with a skill. (REQ-SLASHCMD-006)
3. Promote `bodai-status` to an MCP tool; delete the command; repair the stale skill. (REQ-SLASHCMD-003)
4. Promote `merge-to-main` to an MCP tool with the push stage human-gated; delete the command. (REQ-SLASHCMD-004)
5. Move the 18 workflow playbooks to `.claude/skills/`, preserving every invocation name. (REQ-SLASHCMD-005)
6. Update the 2026-10-09 decision so its fleet audit matches reality, and keep the tool registry, the surface snapshot, the profile fixtures and the documented tool/group counts consistent. (REQ-SLASHCMD-007, REQ-SLASHCMD-008)

## 3. Non-Goals

1. **Not** converting the 18 playbooks into MCP tools. An MCP tool is a callable function with a schema; a playbook is a methodology narrative. There is no counterpart to migrate to, and wrapping prose in a tool is a downgrade.
2. **Not** touching the `*-mcp` integration servers' command files. Their 2–3 files each are genuine multi-call orchestrations (verified: `css-mcp/commands/css-audit-project.md` declares three `allowed-tools` and a conditional fallback branch) and correctly remain under the decision's rule.
3. **Not** touching the untracked local copies in `fastblocks/` and `splashstand/` (16 each). They are not core components and are not in git.
4. **Not** rewriting historical decision documents. `docs/decisions/2026-10-09-slash-commands-multi-call-only.md` gets an *audit correction* section, not a rewrite.
5. **Not** changing `run_pipeline`'s own defaults. The CLI/hook path keeps pushing by default; only the new MCP tool narrows — it never pushes and never skips a check.
6. **Not** moving the playbooks to `docs/workflows/` in this plan. That is the more portable end-state (plain markdown readable by any harness) and is worth doing, but it is a separate restructure with its own index and reference churn.

## 4. Current Findings

All paths relative to the repo root. Verified by inspection on 2026-11-28.

**The core six hold 21 slash commands, all in one repo.** `bodai/config/components.yaml` defines the ADR 019 core set as mahavishnu, akosha, session-buddy, crackerjack, oneiric, mcp-common. Counts: mahavishnu 21 (`.claude/commands/`), the other five 0.

**Two more command files sit outside `.claude/commands/`**, so the true mahavishnu total is 23 files:

- `commands/mahavishnu-status.md` — repo root, git-tracked, **no `---` frontmatter delimiters at all** (line 1 is `## name: mahavishnu-status description: …`), in a directory Claude Code does not load. Nothing references it except `.claude/skills/mahavishnu-status/SKILL.md:75`, which points at `.claude/commands/mahavishnu-status.md` — a path that does not exist. The skill also instructs the agent to invoke a `/mahavishnu:status` slash command that does not exist.
- `mahavishnu/commands/jot.md` — inside the Python package, no `__init__.py`, read by no production code. It is an **older format** than `.claude/commands/jot.md` (per-subcommand frontmatter blocks vs one block plus `##` sections). Only `tests/integration/jot/test_drain_slash_command.py` reads it, and that test passes today by asserting on the stale copy's shape.

**The 18 workflow files contain zero tool calls.** `grep -cE 'mcp__[a-z-]+__|Workflow\(|Bash'` returns 0 for every one. They are prose: *When to use / Workflow / Output / Approval*.

**The 2026-10-09 decision's fleet audit misclassified them.** It states the mahavishnu workflows "all bundle ≥2 distinct tool calls and remain". They do not. The decision's own taxonomy has three cases (1:1 wrapper → delete; genuine orchestration → keep; skill for discoverability) and these files fit none of them cleanly. They are the reason this plan exists.

**All 21 are already double-exposed.** Claude Code surfaces `.claude/commands/**` as skills, so this session's skill catalogue already lists `bodai-status`, `jot`, `merge-to-main`, and all 18 playbook entries. Moving the workflows to `.claude/skills/` changes their *declared* home, not their observable behaviour — which is why the move is safe.

**Three live defects, confirmed:**

| # | Defect | Evidence |
|---|---|---|
| 1 | `crackerjack_list_slash_commands` advertises three deleted slash commands | `crackerjack/crackerjack/mcp/tools/monitoring_tools.py:492` hardcodes `/crackerjack: run`, `/crackerjack: status`, `/crackerjack: init`. Those files were deleted in `31326eec chore(slash): remove crackerjack 1:1 wrapper slash commands`. Crackerjack has no `.claude/commands/` directory at all. |
| 2 | Orphaned, malformed, dangling-referenced status command | `commands/mahavishnu-status.md` (no frontmatter delimiters) + `.claude/skills/mahavishnu-status/SKILL.md:75` pointing at a non-existent path and invoking a non-existent slash command |
| 3 | Stale source-of-truth in the `bodai-status` skill | `.claude/skills/bodai-status/SKILL.md` says it reads `~/.mahavishnu/bodai-event-queue.json`; `.claude/commands/bodai-status.md` says that queue "Phase 12a Task 5 retired … the bus is now the single source of truth". `read_bodai_events_since` (mahavishnu/core/events/bodai_subscriber.py:904) is the bus reader. |

**MCP registration surface.** `mahavishnu/mcp/tools/profiles.py` holds three structures: `PROFILE_REGISTRATIONS` (profile → tier list), `REGISTRATION_MAP` (group key → lambda), and `MAHAVISHNU_MANDATORY_GROUPS` (the always-on set — this, not the tier lists, is how a group appears in every profile). The canonical register shape is `register_<x>_tools(mcp: FastMCP, rbac_manager: Any | None = None) -> None` with the tools defined **inline** so `@mcp.tool()` can introspect the signature, `FastMCP` imported under `TYPE_CHECKING` from `mcp_common.fastmcp`, and `__all__` at the end. `mahavishnu/mcp/tool_versions.py` holds `TOOL_VERSIONS` (166 entries). `tests/fixtures/mcp_surface/tools_list.json` is the fleet snapshot: akosha 39, crackerjack 53, mahavishnu 178, oneiric 18, session-buddy 226.

**A second set of fixtures also tracks the tool count.** `tests/fixtures/full_production/tool_names.json` holds 178 names, regenerated by `scripts/capture_profile_fixtures.py` (which also writes `minimal/`, `standard/` and `full/`). `tests/unit/test_mcp_tool_inventory.py` asserts the first `N tools` claim in `README.md` and `CLAUDE.md` equals that fixture's length **exactly**, and the first `N groups` claim equals `len(FULL_REGISTRATIONS)` exactly. Adding two tools and one group moves 178 → 180 and 39 → 40.

**No permission exists for either capability.** `Permission` (mahavishnu/core/permissions.py:18) has 16 members; none covers the event bus and none covers the merge pipeline. New members are required. The `admin` role enumerates `list(Permission)` at construction, so it picks them up automatically; the `internal_service` role is deliberately narrow and must not be widened.

**The RBAC gate cannot authorise a push.** `mahavishnu/mcp/internal_auth.py` states it directly: "That gate resolves the caller's identity from the tool-call **arguments** — the `user_id` field is caller-controlled. An identity expressed as a plain *name* is therefore forgeable." `mahavishnu_list_events` is gated on `Permission.READ_ECOSYSTEM_STATE` (mahavishnu/core/permissions.py:18).

**Plan index coupling.** `scripts/regenerate_plan_index.py` auto-discovers "stores" — any directory with ≥`MIN_STORE_DOCS` `.md` files carrying valid frontmatter — so `.claude/skills/` becomes a store automatically once populated. The link builder at lines 763–771 already handles `.claude/` paths. 32 `PLAN_INDEX.md` references to `.claude/commands` exist today.

______________________________________________________________________

## 5. Implementation Phases

### Phase 1: Fix the three live defects

**Goal:** Stop the two defects that actively mislead an agent today (phantom crackerjack commands, broken mahavishnu-status surface), and stop the `bodai-status` skill naming a retired data source — before any consolidation lands.

**Tasks:** 1.1, 1.2, 1.3 below.

**Exit criteria:** `crackerjack_list_slash_commands` returns only surfaces that exist; `commands/mahavishnu-status.md` is gone and the skill that referenced it points at live MCP tools; the `bodai-status` skill names the bus, not the JSON queue.

#### Integration Contract

- **Triggered from**: any MCP client calling `mcp__crackerjack__crackerjack_list_slash_commands`; any Claude Code session loading `.claude/skills/mahavishnu-status/SKILL.md` or `.claude/skills/bodai-status/SKILL.md`.
- **Returns to / updates**: `crackerjack/crackerjack/mcp/tools/monitoring_tools.py` (catalogue content only); `mahavishnu/.claude/skills/mahavishnu-status/SKILL.md` and `mahavishnu/.claude/skills/bodai-status/SKILL.md` (prose only); `mahavishnu/commands/mahavishnu-status.md` (deleted).
- **Demonstrable by**: `mcp__crackerjack__crackerjack_list_slash_commands` returns a catalogue containing no `/crackerjack: *` entries; `grep -rn "bodai-event-queue.json" .claude/skills/` returns nothing.
- **Rollback signal**: any agent invocation of a command named in the crackerjack catalogue that is not in ` crackerjack/crackerjack/mcp/tools/` — revert the catalogue change.
- **Observability added**: none (read-only catalogue and prose corrections; no new execution path).

______________________________________________________________________

### Phase 2: Retire the `jot` wrapper command

**Goal:** Remove the one pure 1:1 MCP wrapper from the core six, keep the capability discoverable, and drop the stale duplicate that a test was pinning.

**Tasks:** 2.1, 2.2, 2.3.

**Exit criteria:** no `jot.md` remains in `.claude/commands/` or `mahavishnu/commands/`; the 15 `mahavishnu_jot_*` MCP tools are covered by a discovery skill; the pinning test now asserts on the MCP tool surface instead of markdown prose.

#### Integration Contract

- **Triggered from**: a user typing `/jot` in Claude Code, or an agent reading `.claude/skills/jot/SKILL.md` and calling `mcp__mahavishnu__mahavishnu_jot_*`.
- **Returns to / updates**: `mahavishnu/.claude/commands/jot.md` (deleted); `mahavishnu/mahavishnu/commands/jot.md` (deleted); `mahavishnu/.claude/skills/jot/SKILL.md` (created); `mahavishnu/tests/integration/jot/test_drain_slash_command.py` (rewritten).
- **Demonstrable by**: `mcp__mahavishnu__mahavishnu_jot_vitals` returns a vitals payload; `find . -name 'jot.md' -not -path './.git/*'` returns nothing.
- **Rollback signal**: an agent that previously used `/jot <sub>` cannot find the subcommand mapping — restore `.claude/commands/jot.md` from the previous commit.
- **Observability added**: none (the jot store already emits `JotEvent`s).

______________________________________________________________________

### Phase 3: Promote `bodai-status` to an MCP tool

**Goal:** Give cross-component activity a protocol-level entry point, then delete the command that embedded a Python program in markdown.

**Tasks:** 3.1, 3.2, 3.3, 3.4.

**Exit criteria:** `mahavishnu_get_bodai_status` is registered and returns a `TypedDict`; the bus read lives in Python, not markdown; `.claude/commands/bodai-status.md` is deleted; `.claude/skills/bodai-status/SKILL.md` points at the tool.

#### Integration Contract

- **Triggered from**: `mcp__mahavishnu__mahavishnu_get_bodai_status(count=…, source=…)` from any MCP client; the `bodai-status` skill fires on "what is Bodai doing?" phrasing.
- **Returns to / updates**: `mahavishnu/mahavishnu/mcp/tools/bodai_activity_tools.py` (new); `mahavishnu/mahavishnu/mcp/tools/profiles.py` (registration); `mahavishnu/mahavishnu/mcp/tool_versions.py` (version entry); `mahavishnu/.claude/commands/bodai-status.md` (deleted).
- **Demonstrable by**: `mcp__mahavishnu__mahavishnu_get_bodai_status` returns `{"sources": [...], "bus_reachable": true}` against a live bus, and `{"sources": [], "bus_reachable": false}` with Redis stopped.
- **Rollback signal**: the tool raises on a live bus (regression in the bus read path) — revert the tool registration; the skill falls back to describing the bus read directly.
- **Observability added**: a structured log line `mahavishnu.bodai_status.read` carrying `envelope_count` and `bus_reachable`.

______________________________________________________________________

### Phase 4: Promote `merge-to-main` to an MCP tool, push human-gated

**Goal:** Make the merge cycle reachable from any harness, without turning an MCP call into an unauthenticated push to `origin/main`.

**Tasks:** 4.1, 4.2, 4.3, 4.4.

**Exit criteria:** `mahavishnu_merge_to_main` is registered, returns per-stage outcomes and the pipeline exit code, and has no push parameter at all; `.claude/commands/merge-to-main.md` is deleted with its operator-facing content preserved in the tool docstring.

#### Integration Contract

- **Triggered from**: `mcp__mahavishnu__mahavishnu_merge_to_main(worktree_root=…, branch=…, no_cleanup=…, base=…)` from any MCP client. There are no bypass arguments — the review, the quality gate and the consolidation gate always run.
- **Returns to / updates**: `mahavishnu/mcp/tools/merge_tools.py` (new); `mahavishnu/mcp/tools/profiles.py` (registration); `mahavishnu/mcp/tool_versions.py` (version entry); `.claude/commands/merge-to-main.md` (deleted). Indirectly updates the local `main` branch and the worktree's `.review-state.json` when stages 2–4 run.
- **Demonstrable by**: `mcp__mahavishnu__mahavishnu_merge_to_main(worktree_root="…")` returns `{"exit_code": 0, "stages": [...], "push_skipped": true}` and `git log origin/main` is unchanged.
- **Rollback signal**: `exit_code` in `{3, 4}` (rebase conflict, push divergence) — the pipeline already refuses to force-push; revert the tool registration to restore the CLI-only path.
- **Observability added**: a structured log line per stage (`mahavishnu.merge.stage`, keys `stage` and `outcome`) plus a summary line (`mahavishnu.merge.cycle`, keys `exit_code`, `stage_count`) and the existing dev-log YAML frontmatter entry written by `run_pipeline`. The stage report carries **no** timing — `_log_stages` emits the stage name and its outcome, and nothing else.

______________________________________________________________________

### Phase 5: Move the 18 workflow playbooks to skills

**Goal:** Move the methodology playbooks to the cross-harness layer without changing a single invocation name.

**Tasks:** 5.1, 5.2, 5.3.

**Exit criteria:** all 18 live at `.claude/skills/<slug>/SKILL.md` — **one level under `.claude/skills/`** — with `name:` and `description:`; `.claude/commands/workflows/` is gone; the skill catalogue still lists the same 18 playbook names.

#### Integration Contract

- **Triggered from**: Claude Code's skill loader scanning `.claude/skills/`; an agent matching a workflow's `description:` against a user request.
- **Returns to / updates**: `mahavishnu/.claude/commands/workflows/**` (18 files moved); `mahavishnu/.claude/skills/<slug>/` (18 `SKILL.md` created, flat); `mahavishnu/.claude/skills/security-finding-gate/SKILL.md` (path reference updated); `mahavishnu/docs/plans/TEMPLATE.md` (path reference updated); `mahavishnu/.claude/CLAUDE.md` (stale layout line updated).
- **Demonstrable by**: the skill catalogue lists all 18 names the pre-move list named, byte-identical to it — the move renamed nothing. (Those names changed later, on 2026-12-11; see the note above.)
- **Rollback signal**: a skill name disappears from the catalogue — `git mv` the directory back to `.claude/commands/workflows/`.
- **Observability added**: none (files move; no execution path changes).

______________________________________________________________________

### Phase 6: Close the loop — decision, index, registry

**Goal:** Make the repository's own records match what shipped, so the next audit does not repeat this one.

**Tasks:** 6.1, 6.2, 6.3, 6.4.

**Exit criteria:** the 2026-10-09 decision carries an audit correction; `PLAN_INDEX.md` is regenerated and no longer lists the playbooks (see below); the tool version registry, the surface snapshot, the profile fixtures and the documented tool/group counts all reflect the two new tools.

**On the playbooks leaving the plan index.** The index is a *plan*
catalogue, and `scripts/regenerate_plan_index.py::discover_stores` treats a
directory as a store only when it holds **tracked** `.md` files that are
**plan-shaped** — frontmatter carrying both a `status:` and a `role:`.
Under the skill layout each playbook sits alone in `<slug>/SKILL.md` with
no `role:`, and `.claude/skills/` is a hidden directory, so it is not a
store on either count and the playbooks leave the index. That is the
correct outcome: they were never plans — the index rendered them with
`role: unknown` because they carry `status:` but no `role:`. Their
presence there was an artifact of living next to the plans, not a
catalogue of intent. `audit_plan_index.py` passes and nothing links to the
removed rows.

*(The rule was a file-count threshold when this section was written —
"≥2 `.md` files directly" — and the corpus was the filesystem. Both
changed on 2026-11-30: the corpus is now what git tracks
(`REQ-DOCDRIFT-012`), and the threshold was replaced by the two
predicates above. The audit's line reads "consistent across PLAN_INDEX.md
and the tracked corpus" now.)*

#### Integration Contract

- **Triggered from**: `python scripts/regenerate_plan_index.py`; `scripts/check_mcp_tool_surface.py` in CI; the next fleet-wide audit.
- **Returns to / updates**: `mahavishnu/docs/decisions/2026-10-09-slash-commands-multi-call-only.md` (audit correction section); `mahavishnu/docs/plans/PLAN_INDEX.md` (regenerated); `mahavishnu/tests/fixtures/mcp_surface/tools_list.json` (regenerated).
- **Demonstrable by**: `python scripts/check_mcp_tool_surface.py` exits 0, and `python scripts/audit_orphans.py` reports no recently-added symbol with zero callers.
- **Rollback signal**: `check_mcp_tool_surface.py` reports registry drift after regeneration — restore the previous snapshot and re-run the capture.
- **Observability added**: none.

______________________________________________________________________

## 6. Required Code Changes

**mahavishnu**

- [x] `mahavishnu/core/permissions.py` — add `READ_EVENT_BUS` and `EXECUTE_MERGE_PIPELINE` members.
- [x] `mahavishnu/mcp/tools/bodai_activity_tools.py` — create. `register_bodai_activity_tools(mcp: FastMCP, rbac_manager: Any | None = None) -> None`, `mahavishnu_get_bodai_status(count: int = 100, source: str | None = None, user_id: str | None = None) -> BodaiActivityDict`.
- [x] `mahavishnu/mcp/tools/merge_tools.py` — create. `register_merge_tools(mcp: FastMCP, rbac_manager: Any | None = None) -> None`, `mahavishnu_merge_to_main(worktree_root: str, branch: str | None = None, no_cleanup: bool = False, base: str | None = None, user_id: str | None = None) -> MergeResultDict`. No push parameter and no bypass arguments: the review, the quality gate and the consolidation gate are not parameters, because the identity the auth gate reads is caller-supplied (see §10 and §12).
- [x] `mahavishnu/mcp/tools/profiles.py` — register both new groups in `FULL_REGISTRATIONS` and `REGISTRATION_MAP`.
- [x] `mahavishnu/mcp/bootstrap.py` — wire both new groups on the legacy dispatch path.
- [x] `mahavishnu/mcp/tool_versions.py` — add `"mahavishnu_get_bodai_status": "1.0.0"` and `"mahavishnu_merge_to_main": "1.0.0"`.
- [x] `.claude/commands/jot.md`, `.claude/commands/bodai-status.md`, `.claude/commands/merge-to-main.md`, `.claude/commands/workflows/**` — delete.
- [x] `commands/mahavishnu-status.md`, `mahavishnu/commands/jot.md` — delete.
- [x] `.claude/skills/jot/SKILL.md` — create.
- [x] `.claude/skills/<slug>/SKILL.md` — create (18, flat — one level under `.claude/skills/`).
- [x] `.claude/skills/mahavishnu-status/SKILL.md`, `.claude/skills/bodai-status/SKILL.md` — repair.
- [x] `.claude/skills/security-finding-gate/SKILL.md`, `docs/plans/TEMPLATE.md`, `.claude/CLAUDE.md` — path references.
- [x] `tests/integration/jot/test_drain_slash_command.py` — rewrite.
- [x] `tests/unit/mcp/tools/test_{bodai_activity,merge}_tools.py` + `_auth_gate.py` + `_no_any.py` + `_profiles_registration.py` — create.
- [x] `tests/unit/test_workflow_skills.py` — create.
- [x] `docs/decisions/2026-10-09-slash-commands-multi-call-only.md` — audit correction.
- [x] `README.md`, `CLAUDE.md`, `docs/mcp/MCP_TOOLS_REFERENCE.md`, `docs/mcp/MCP_TOOLS_SPECIFICATION.md` — count updates.
- [x] `docs/plans/PLAN_INDEX.md`, `tests/fixtures/mcp_surface/tools_list.json`, `tests/fixtures/{minimal,standard,full}/tool_names.json`, `tests/fixtures/full_production/tool_names.json` — regenerate.

**crackerjack** (a separate repository, on its own branch —
`crackerjack` / `fix/phantom-slash-command-catalogue`; it is not delivered
by this branch and is not merged by it)

- [x] `crackerjack/mcp/tools/monitoring_tools.py` — replace the hardcoded catalogue with the live surface.

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `pytest tests/unit/mcp/tools/test_bodai_activity_tools.py -v` | 4 passed (live bus, empty bus, unreachable bus, source filter) | test output |
| `pytest tests/unit/mcp/tools/test_merge_tools.py -v` | passed — the push is unreachable, exit-code propagation, per-stage outcomes including skipped / not_reached / held_back | test output |
| `pytest tests/unit/mcp/tools/test_*_auth_gate.py tests/unit/mcp/tools/test_*_no_any.py -v` | passed — each tool carries an explicit permission and no `Any` | test output |
| `pytest tests/unit/mcp/tools/test_*_profiles_registration.py -v` | passed — each group is in both `FULL_REGISTRATIONS` and `REGISTRATION_MAP` | test output |
| `pytest tests/unit/test_workflow_skills.py -v` | 18 workflow skills each carry `name:` and `description:`; names match the pre-move list | test output |
| `pytest tests/unit/test_mcp_tool_inventory.py -v` | passed — the doc claims match the code exactly | test output |
| `pytest tests/unit/test_mcp_tool_surface.py -v` | passes against the regenerated snapshot | test output |
| `pytest tests/unit/test_mcp_profile_registrations.py tests/unit/test_wiring.py -v` | passed — the profile tier lists are unchanged in shape | test output |
| `python scripts/check_mcp_tool_surface.py` | exit 0; mahavishnu tool count 180 | script output |
| `python scripts/audit_orphans.py` | no recently-added symbol with zero callers | script output |
| `python scripts/regenerate_plan_index.py` | `PLAN_INDEX.md` carries no `.claude/commands/workflows/` rows. It does **not** list `.claude/skills/` as a store — the indexer's store list does not include it, and the skill files carry no frontmatter it reads | `docs/plans/PLAN_INDEX.md` |
| `find .claude/commands -name '*.md'` | empty in all six core repos | shell output |
| `crackerjack run -v` | merge gate green | command output |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| The merge MCP tool's push stage is invoked by an agent, pushing unreviewed work to `origin/main` | **high** (the parameter was reachable) | **Fixed during the review round: the `no_push` parameter was removed from the tool entirely.** A default that any caller can flip is not a mitigation — the RBAC gate cannot authorise anything, because `user_id` is caller-controlled (`internal_auth.py`). The tool now runs the cycle with the push off and there is no argument that turns it on; pushing stays on the human-authorized paths (the SessionEnd hook under `MAHAVISHNU_AUTO_MERGE=1`, and the CLI) |
| Moving the playbooks changes a skill name and breaks an existing invocation | medium | The name is pinned explicitly in frontmatter; Task 5 includes a before/after name-list diff test |
| The new MCP tools push the mahavishnu tool count past what the version registry expects | high (certain) | `TOOL_VERSIONS` gains two entries in Phase 3/4; the surface snapshot is regenerated in Phase 6; `check_mcp_tool_surface.py` is the gate |
| The plan index loses the playbooks entirely if `.claude/skills/` is not auto-discovered | medium | The playbooks were never plans, so their leaving the plan index is correct. What matters is the **skill** catalogue, and that is pinned by `tests/unit/test_workflow_skills.py`: the eighteen names, their descriptions, the one-level depth, and a non-empty body |
| The `bodai-status` skill and the new tool disagree about the data source | medium | **Fixed during the review round:** the skill now calls `mcp__mahavishnu__mahavishnu_get_bodai_status` instead of re-implementing the read in prose, so there is one implementation of the read |
| A peer session's WIP in the main checkout is swept into a commit | low | All work happens in `~/.local/state/mahavishnu/worktrees/mahavishnu/feat-slash-command-consolidation/`; stage explicit pathspecs |
| A new tool group is wired on only one dispatch surface, so it is absent at runtime | medium | Task 3.2 Step 2 and Task 4.2 Step 2 wire `bootstrap.py` explicitly; the registration guard test asserts both surfaces |
| The documented tool/group counts drift from the code | high (certain) | Task 6.4 updates every claim; `tests/unit/test_mcp_tool_inventory.py` asserts them exactly with zero headroom |
| `run_pipeline` blocks the MCP event loop for the duration of a merge | medium | Task 4.1 calls it via `asyncio.to_thread`; the test asserts the delegation |
| The live-server fixture capture fails because one of the five servers is down | medium | `capture()` refuses a partial snapshot rather than writing a misleading one; Task 3.4 Step 2 documents the hand-edit fallback |

## 9. Decision Rule

**Done** when: the core six hold zero slash commands; both new MCP tools are registered, versioned, and in the regenerated surface snapshot; the 18 playbook invocation names are unchanged; the three live defects are fixed; `crackerjack run -v` is green; and `scripts/audit_orphans.py` reports no orphaned symbol.

**Cut order under scope pressure** (first to go): Phase 6's index regeneration becomes a follow-up note; then Phase 5's move becomes a no-op (the playbooks stay where they are — they already work as skills, so the move is hygiene, not function); then Phase 4's merge tool ships with the push stage unreachable over MCP and the checks unbypassable.

**Never cut:** Phase 1 (live defects), Phase 3's tool registration, the merge tool's no-push / no-bypass invariant.

______________________________________________________________________

## 10. Review Round — corrections (2026-11-28)

> **CORRECTION (2026-11-28, found by the 3-agent ensemble review).** The plan
> above was written before the branch went to review. The reviewers found
> seven defects in the delivered code and eleven in the delivered
> documentation. This section records what changed and why, so the plan
> and the tree agree.
>
> **The three that changed the design.**
>
> 1. **The activity tool answered "what happened seven weeks ago".** The
>    retired command read the stream from the start (`last_id=None` →
>    `XREAD` from id `"0"`), and the stream is never trimmed. Measured
>    against the live bus: 16,422 entries spanning 49.5 days, so
>    `count=100` returned the 100 *oldest* envelopes while the docstring
>    advertised "recently". The reader gained a `newest` mode (XREVRANGE,
>    reversed back into arrival order) and the tool asks for it.
> 2. **The merge tool let any MCP client push to `origin/main`.** The plan
>    treated `no_push=True` as the mitigation. A default that any caller
>    can flip is not a mitigation — and the plan's own §4 says the RBAC
>    gate cannot authorise anything, because `user_id` is caller-controlled.
>    **The `no_push` parameter was removed from the tool entirely.** The
>    tool runs the cycle with the push off and there is no argument that
>    turns it on.
> 3. **Both tools were unreachable.** The two new `Permission` members were
>    granted to no role: `admin` picks them up automatically, but no admin
>    principal is registered by default, and the plan explicitly forbade
>    widening `internal_service`. A permission no principal holds is a dead
>    gate. `READ_EVENT_BUS` now goes to `developer` and `viewer`;
>    `EXECUTE_MERGE_PIPELINE` to `developer`.
>
> **The other four code defects.** A stage the caller opted out of read as
> `"completed"` — a bypassed quality gate reported as one that ran; the
> flags now reach the stage builder and a bypassed stage reads
> `"skipped"`. The consolidation gate's hold-back could never be detected
> (the wrapper re-derived it from a state file nothing writes); the
> pipeline now reports it directly through `run_pipeline_detailed`. The
> top-level `push_skipped` could contradict the push stage; it is now
> derived from that stage. An unmapped exit code labelled all six stages
> `"completed"`; it now yields an empty stage list and an explanatory
> error. `count=0` was reported as "the bus is unreachable"; it is a
> caller error and raises. The auth gate's denial envelope was stripped by
> the declared output schema; the schema now admits `status` / `error` /
> `error_code`. And the Integration Contract's three observability claims
> — a `mahavishnu.bodai_status.read` line, a `mahavishnu.merge.stage`
> line, and a `.review-state.json` write — were not implemented; the two
> log lines are now emitted, and the state-file claim was withdrawn
> because nothing in production writes that file.
>
> **The documentation defects.** The specification's headline still said
> 178 tools in two places and documented neither new tool. The decision
> doc's fleet table said the playbooks moved to `.claude/skills/workflows/**`
> — the nested layout this plan's own Task 5.2 correction had already
> rejected. The decision doc also asserted the crackerjack fix as present
> tense when it lives on an unmerged branch in another repository. The
> plan's expected group count was 40; the real count is 41. The plan
> claimed `.claude/skills/` appears as a store in `PLAN_INDEX.md`; it does
> not, and the indexer does not read skill frontmatter. And
> `scripts/tool_frontmatter_validator.py` still pointed at the deleted
> `.claude/commands/` — reporting "Total Tools: 0" and exiting 0, which is
> the exact trap the script's own comment warns about. It now points at
> `.claude/skills/`, which exposed ten skills that carried no governance
> frontmatter; those ten now carry it, and the validator is green on all
> twenty-eight of them.
>
> **The two test defects.** The `no_any` tests could never reach their
> assertion: the tool is an inline closure, so `getattr(module, name)`
> was always `None` and the test degenerated into a grep for the
> function's name. Both now reach the tool through the registered
> surface. The registration guards asserted only that
> `REGISTRATION_MAP` had the *key*; repointing the entry at another
> registrar would have kept the key and hidden the tool. They now assert
> the map's value, and the STANDARD tier, which the FULL assertion alone
> never pinned.
>
> **What did not change.** The three-way split itself, the eighteen
> playbook invocation names, the flat skill layout, and the decision that
> the `bodai-status` skill calls the tool rather than re-implementing
> the read.
>
> **One pre-existing condition this branch touched but did not fix.**
> Mahavishnu has two dispatch surfaces, and they do not serve the same
> `discover_tools`: the W0 path (`profiles.py`) goes through mcp-common's
> `_apply_tool_profile`, which removes and re-registers `discover_tools`
> with mcp-common's own single-parameter version, while the legacy path
> (`bootstrap.py`) keeps mahavishnu's `discover_tools(query, capability)`.
> The `capability` gate documented at `mahavishnu/mcp/server_core.py` is
> therefore unreachable on the W0 path. This predates the branch — the
> branch only added its two groups to **both** surfaces — and it is
> recorded here rather than fixed, because changing which `discover_tools`
> a fleet client sees is a fleet-wide change outside this plan's scope.

______________________________________________________________________

## 11. Review Round — the merge pipeline's ensemble review (2026-11-28)

> **CORRECTION (2026-11-28, found by the merge pipeline's own ensemble
> review).** The pipeline returned `needs_adjustment` and refused to
> merge. Five findings, one of them a code defect.

**The code defect.** `push_skipped` claimed the push was **not** skipped
on every failure path. The push stage is marked `"not_reached"` when the
pipeline fails at review/gate/rebase — the `"not_reached"` branch is
tested before the always-true bypass — so `push_skipped = outcome == "skipped"` evaluated `False`. The invariant the whole tool exists to hold
is "this tool never pushes", and the client-visible flag contradicted it
in exactly the cases a reader would scrutinise. The push stage now reads
`"skipped"` unconditionally: `"not_reached"` would say the *failure*
prevented a push, which is a weaker claim than the truth — the push is
structurally unreachable. The one exception is a pipeline that reports
the push itself as the failed stage, where `"skipped"` would be a lie.
Two tests pin it: the failure path, and the failed-push path.

**The doc drift.** Four documents still advertised the `no_push`
parameter the review round above had already removed: `CLAUDE.md` (the
Merge workflow section), `docs/mcp/MCP_TOOLS_REFERENCE.md` (which listed
`no_push: bool` in the signature and said it "defaults to True"),
`docs/architecture/MEMORY_ARCHITECTURE.md`, and
`docs/decisions/2026-10-03-mainautopush.md`. `MCP_TOOLS_SPECIFICATION.md`
was already correct, so the two MCP documents contradicted each other on
the invariant this change exists to hold. All four now say the same
thing: **the tool has no push parameter at all**. An operator chasing a
lever that does not exist, and an auditor concluding the push was
default-off rather than structurally unreachable, are the two failure
modes that wording prevents.

**The dropped sections.** The rewritten `mahavishnu-status` skill called
three tools; the retired `commands/mahavishnu-status.md` rendered five
sections. Verification (consensus counts) and Dispatch (quota and
result-write-failure counters) were dropped — a silent capability loss,
and the kind a reviewer notices precisely because the retired command is
still in git history to compare against. Both sections are backed by the
Mahavishnu key-value store rather than by a dedicated status tool, so the
skill now reads them with `mahavishnu_kv_list(prefix="verification/")`
and `mahavishnu_kv_list(prefix="routing-decisions/")` — the same prefixes
`mahavishnu metrics verification` and `mahavishnu metrics dispatch`
read, over MCP, with no shell-out.

**The smaller items.** `.claude/CLAUDE.md` still listed
`.claude/commands/` among the repo's four directories; the directory no
longer exists. Both MCP documents cited `merge_tools.py:329` for a
function at `:331`. `docs/ECOSYSTEM.md`, `README.md` and `CLAUDE.md` each
wrote "180 tools (152 profile-gated + 27 inline core)" — which sums to
179; the missing one is `discover_tools`, and the three now say so.
`bodai_activity_tools.py` claimed its result was "newest first within
each source"; the code appends in arrival order, and the docstring now
says what the code does.

______________________________________________________________________

## 12. Review Round — the merge tool's own surface (2026-11-28)

> **CORRECTION (2026-11-28, second ensemble review).** The pipeline
> returned `needs_adjustment` a second time and refused to merge again.
> Five findings: the tool's bypass parameters (code), the scope of the
> change, the surface snapshot, the archive index, and a set of smaller
> items. The bypass removal is the one that changed what the tool can
> do; the rest are corrections to how the change was recorded.

**The bypass parameters are gone.** The tool exposed
`review_mode`, `no_crackerjack` and `no_consolidation_gate`.
Round 1 removed `no_push` on the argument that a caller-forgeable
identity cannot be trusted to *authorise* a push. The same argument
covers the checks that stand between a caller and the shared trunk: a
caller that can ask for the ensemble review, the quality gate or the
consolidation gate to be skipped can then land a squash on the shared
local `main` without them. The three parameters are removed from the
tool's surface; the pipeline is always called with `review_mode="default"`,
`no_crackerjack=False` and `no_consolidation_gate=False`.

`no_cleanup` survives, and it is the harmless kind: skipping the
cleanup leaves the merged worktree and its branch in place. It cannot
make a check stop running. The stage builder still models the pipeline's
own knobs, so a report about a pipeline that skipped a stage can say the
truth about it — but only `no_cleanup` is reachable from the tool.

**The scope finding.** The reviewer asked whether this change was
broader than the plan. It is, in one direction and by design: the plan
moved a slash command to the protocol level, and the protocol level
turns out to be where the bypass lived. The alternative was to publish
a merge tool whose every safety check could be switched off by the
caller. The narrower change — expose the tool *with* its bypasses — was
rejected on the same grounds as `no_push`: a default any caller can
flip is not a mitigation.

**The snapshot scope.** The surface snapshot at
`tests/fixtures/mcp_surface/tools_list.json` was rebuilt as the
trunk's snapshot plus the two new tools, rather than as the branch's
whole snapshot. Rebuilding it wholesale would have swept in unrelated
description drift from other work. The scoped rebuild then had to be
corrected: it silently reverted three descriptions
(`mahavishnu_index_code_graph`, `mahavishnu_pool_route_execute`,
`mahavishnu_trigger_workflow`) to the trunk's older text, and the
live source still carries the newer wording. Those three are restored.

The snapshot was then verified against the **running** server rather
than against the source: a live `tools/list` over the MCP endpoint
(178 tools) was compared description-by-description with the fixture,
and the mahavishnu server now matches on all 178. That check also
settled a pre-existing defect — the snapshot's `discover_tools`
entry was stale, advertising `query:null` and a retired description,
while the served tool takes `capability` and `query`. The snapshot
now agrees with the server.

**The archive index.** `docs/archive-index.md` carries a review date
that the generator stamps. It was regenerated
(`python scripts/regenerate_archive_index.py`) rather than
hand-edited, because the generator's output is canonical. Note the
standing condition: the file is **not** mdformat-stable — the
crackerjack hook re-churns it on every run, and the generator's output
wins. Regenerate; do not merge the hunks.

**The smaller items.** `profiles.py` still described the tool's
`no_push` default instead of the tool's *absence* of a push
parameter. Both MCP documents cited a source line that the round-2
code change moved. The tool's docstring said the quality gate runs
`crackerjack run -v`; the gate is `crackerjack run -v -f`.

______________________________________________________________________

## 13. Review Round — the surface snapshot and the decision docs (2026-11-28)

> **CORRECTION (2026-11-28, third ensemble review).** The pipeline
> returned `needs_adjustment` a third time. Three findings, and two of
> them were mine.

**The snapshot's description was stale.** `aa9ae15cd` changed the merge
tool's docstring — the gate command moved from `crackerjack run -v` to
`crackerjack run -v -f`, and the docstring gained "and it never skips a
check" — but the surface snapshot was updated with the **signature
only**. The snapshot's description still said `crackerjack run -v` and
still omitted the whole no-bypass rationale. The commit message claimed
a description-by-description comparison against the live server; that
comparison was real, but against a server running the *pre-`aa9ae15cd`*
code, so it could not see the drift it was claimed to rule out. The
lesson is the one the fleet already has: **compare the replacement
against the source that will ship, not against a running instance that
predates it.** The description is now taken from the registered
docstring and verified equal to it.

`check_mcp_tool_surface.py` only asserts that descriptions are
*non-empty* — it does not compare them to the source — so CI would not
have caught this. It is a registry-drift guard, not a content guard.

**The false claim in a decision doc.** This branch edited
`docs/decisions/2026-10-13-prepushconsolidationgate.md` and wrote that
the `--no-consolidation-gate` flag "now lives on the
`mahavishnu_merge_to_main` MCP tool". It does not: the tool has no such
argument and hardcodes the gate on. The flag survives on the **CLI**
only. The same file — and `2026-10-03-mainautopush.md` and
`2026-10-14-bypass-gate-parallel-sessions.md` and
`2026-10-03-trunk-based-agent-review.md` — still instructed readers to
invoke `/merge-to-main --no-consolidation-gate` and
`Skill(skill="merge-to-main", ...)`, both of which this branch
deleted. Every one of those now names the CLI
(`python -m mahavishnu.core.merge_to_main --no-consolidation-gate`),
and each says *why* the MCP tool does not carry the flag.

**The plan's observability claim.** The Phase 4 Integration Contract
promised the `mahavishnu.merge.stage` log line carries `duration_s`.
`_log_stages` emits the stage name and its outcome and nothing else —
there is no timing. The contract now states what the code does, and the
plan's Review Focus, Non-Goals, code-change checklist and Appendix A
sketch were all corrected: they still described a tool surface with
`no_push`, `review_mode`, `no_crackerjack` and `no_consolidation_gate`
on it, which is the surface round 2 removed.

**One finding the review got wrong.** The second reviewer reported that
the snapshot's `mahavishnu_get_bodai_status` entry "drops the shipped
Args/Returns/Auth". The shipped docstring has no Args/Returns/Auth
section — the fixture's description was already byte-equal to the
registered docstring. Recorded here because a review finding that does
not survive checking is still a cost, and the record is what saves the
next reader from chasing it.

______________________________________________________________________

## 14. Landing — the operator called the review loop done (2026-11-28)

> **DECISION (2026-11-28, operator).** "We have to be at or close to the
> point of diminishing returns with more reviews. Feel free to bypass
> reviews and the cj run in the merge gates to get your updates onto
> main."

**What was run.** The merge pipeline with `--review none --no-crackerjack --no-push --no-cleanup`: the ensemble review and the
quality gate skipped, the push left to the operator, the worktree left
in place. The fast phase had already been run to completion on the
earlier tree (18/18 hooks green) and was re-run here; its mdformat
sweep was stopped mid-flight because it was re-wrapping ~400 documents
repo-wide, including documents other sessions own. The churn it had
already produced was committed as its own commit — the branch's
established pattern — with the three generated indexes regenerated from
the tree rather than carrying the formatter's version.

**The one real obstacle.** Stage 4 rebases the branch onto the trunk
before squashing, and the rebase conflicted on `docs/plans/PLAN_INDEX.md`
— the *generated* plan index, which both sides had regenerated. The
resolution is the one the fleet already records: a generated file is a
function of the tree, so it is regenerated from the merged tree rather
than hand-merged. That resolution was verified once (the regenerated
index passed `audit_plan_index.py` with 335 paths — the trunk's new
plans included) and then the rebase was abandoned in favour of the
fleet's own rule that the landing is a **squash**, not a rebase.

**What remains.** Two merges, both of which the classifier holds until
the operator names them:

1. `git merge origin/main` into the branch — two commits ahead
   (`0ec72ff34`, `5ade448e7`), touching one plan file and the
   generated index. No conflict outside the index.
2. The squash-merge of the branch onto local `main`. The push to
   `origin/main` stays with the operator.

Verification at this point: 523 tests pass across the branch's suites,
`audit_plan_index.py` and `regenerate_archive_index.py --check` both
report in sync, and `check_mcp_tool_surface.py` reports no violations.

**How it landed (2026-11-28, later the same day).** The operator chose
the squash landing without the preparatory merge into the branch. The
branch was therefore replayed onto local `main` by the squash-merge
itself, which git resolved cleanly — `git merge-tree --write-tree`
predicted no conflicts, because the only file both sides had changed
(the generated `PLAN_INDEX.md`) merged without a conflict marker.

The landing was performed in the **main checkout**, the way the
pipeline's stage 4 does it: `git merge --squash` there, then a semantic
commit, so the commit lands on the real `main` branch rather than on a
detached HEAD. The main checkout's untracked working state (three paths
belonging to another session) was verified not to collide with anything
the branch adds, so no stash was needed and it was left untouched.

**Local `main` is now 6 commits ahead of `origin/main`.** The push is
the operator's.

The branch and its worktree are still in place, so the landing can be
inspected or reversed: `git revert -m 1 2f327b96` on `main`, or the
branch is simply still there. Prune with `mahavishnu worktree prune-merged` when it is no longer wanted.

______________________________________________________________________

## Appendix A: Task Detail

The steps below implement the phases above. Each task is self-contained.

### Task 1.1 — Repoint the crackerjack command catalogue

**Files:**

- Modify: `crackerjack/crackerjack/mcp/tools/monitoring_tools.py:490-555`
- Test: `crackerjack/tests/unit/mcp/test_monitoring_tools.py`

**Interfaces:**

- Consumes: nothing from other tasks.

- Produces: `crackerjack_list_slash_commands()` returns `{"available_commands": [...], "command_details": {...}, "total_commands": N}` where every entry names a **live** crackerjack MCP tool.

- [x] **Step 1: Write the failing test**

Assert the catalogue contains no entry whose name starts with `/ crackerjack:` and that every named tool exists in the server's registered tool set. In `crackerjack/tests/unit/mcp/test_monitoring_tools.py`:

```python
def test_list_slash_commands_advertises_no_phantom_commands() -> None:
    payload = json.loads(_call_list_slash_commands())
    for name in payload["available_commands"]:
        assert not name.startswith("/ crackerjack:"), (
            f"phantom slash command advertised: {name}"
        )
```

- [x] **Step 2: Run the test to verify it fails**

Run: `cd ~/Projects/crackerjack && .venv/bin/python -m pytest tests/unit/mcp/test_monitoring_tools.py -k phantom -v --no-cov`
Expected: FAIL — `phantom slash command advertised: / crackerjack: run`.

- [x] **Step 3: Replace the hardcoded catalogue**

In `_register_command_help_tool`, delete the hardcoded `commands` dict and build the catalogue from the live MCP tool surface instead:

```python
    @mcp_app.tool()
    async def crackerjack_list_slash_commands() -> str:
        """List the Crackerjack MCP tools and their usage.

        Describes every tool this server registers, with its parameters and
        features, so a caller can pick the right one. Slash commands are not
        listed: Crackerjack registers none.
        ...
        """
        tools = await mcp_app.list_tools()
        commands = {
            tool.name: {
                "description": (tool.description or "").strip(),
                "usage": tool.description or "",
            }
            for tool in tools
            if tool.name != "crackerjack_list_slash_commands"
        }
```

Keep the response shape (`available_commands`, `command_details`, `total_commands`) so existing consumers do not break. Exclude the tool itself from its own catalogue. The tool **keeps its name** — renaming a registered MCP tool is a breaking surface change and is out of scope for this fix; the docstring is what tells a caller what the catalogue now contains.

If `mcp_app.list_tools()` is not available on the object passed to the register function, obtain the tool list from the FastMCP instance the module already receives — read `crackerjack/crackerjack/mcp/server_core.py` for the accessor before writing.

- [x] **Step 4: Run the test to verify it passes**

Run: `cd ~/Projects/crackerjack && .venv/bin/python -m pytest tests/unit/mcp/test_monitoring_tools.py -v --no-cov`
Expected: PASS.

- [x] **Step 5: Commit** (in the crackerjack repo, on its own branch)

```bash
git add crackerjack/mcp/tools/monitoring_tools.py tests/unit/mcp/test_monitoring_tools.py
git commit -m "fix(mcp): stop advertising deleted slash commands

crackerjack_list_slash_commands advertised /crackerjack: run, /crackerjack: status
and /crackerjack: init, all deleted in 31326eec. An agent following that
catalogue would invoke commands that do not exist. The tool now enumerates
the live MCP tool surface.

Refs: REQ-SLASHCMD-001"
```

### Task 1.2 — Delete the orphaned status command and repair its skill

**Files:**

- Delete: `mahavishnu/commands/mahavishnu-status.md`
- Modify: `mahavishnu/.claude/skills/mahavishnu-status/SKILL.md:30-50, 75`

**Interfaces:**

- Consumes: nothing.

- Produces: a skill whose only named surfaces are `mcp__mahavishnu__mahavishnu_pool_list`, `mahavishnu_pool_health`, `mahavishnu_mcp_get_metrics`.

- [x] **Step 1: Delete `commands/mahavishnu-status.md`**

It has no frontmatter delimiters, is not in a directory Claude Code loads, and is referenced only by the skill being fixed in Step 2.

- [x] **Step 2: Repair `.claude/skills/mahavishnu-status/SKILL.md`**

Replace the "Behavior" section's instruction to invoke the `/mahavishnu:status` slash command with the three MCP tool calls it was wrapping:

```
When this skill fires, surface Mahavishnu status by calling, in order:
  mcp__mahavishnu__mahavishnu_pool_list
  mcp__mahavishnu__mahavishnu_pool_health
  mcp__mahavishnu__mahavishnu_mcp_get_metrics
```

Replace the "Where to find more" bullet pointing at `.claude/commands/mahavishnu-status.md` with the tool names. Update the "Distinction" table row that names `/mahavishnu:status` to name the three tools instead.

- [x] **Step 3: Verify no dangling references remain**

Run: `cd ~/Projects/mahavishnu && grep -rn "commands/mahavishnu-status\|/mahavishnu:status" --include="*.md" . | grep -v "^./.claude/worktrees" | grep -v "^./docs/decisions/2026-10-09"`
Expected: no output (the 2026-10-09 decision is historical and stays).

- [x] **Step 4: Commit**

```bash
git rm commands/mahavishnu-status.md
git add .claude/skills/mahavishnu-status/SKILL.md
git commit -m "fix(skills): repair the mahavishnu-status skill's broken references

The skill pointed at .claude/commands/mahavishnu-status.md, a path that never
existed, and told the agent to invoke a /mahavishnu:status slash command that
is not registered. The repo-root commands/mahavishnu-status.md it was reaching
for had no frontmatter delimiters and is not in a directory Claude Code loads.
The skill now names the three MCP tools it was standing in for.

Refs: REQ-SLASHCMD-002"
```

### Task 1.3 — Correct the bodai-status skill's data source

**Files:**

- Modify: `mahavishnu/.claude/skills/bodai-status/SKILL.md` (frontmatter `description`, "Behavior" section)

**Interfaces:**

- Consumes: nothing (the MCP tool arrives in Task 3.2; this step only fixes the factual error).

- Produces: a skill that names `read_bodai_events_since` as the source and no longer names the retired JSON queue.

- [x] **Step 1: Update the frontmatter description**

Remove the clause "Reads from ~/.mahavishnu/bodai-event-queue.json which Phase 6A populates from Oneiric EventBridge." Replace with "Reads from the Oneiric EventBridge stream (Redis Streams) via `mahavishnu.core.events.bodai_subscriber.read_bodai_events_since`."

- [x] **Step 2: Update the Behavior section**

Change "reads `~/.mahavishnu/bodai-event-queue.json`" to "reads the Oneiric EventBridge stream via `read_bodai_events_since`". Keep the graceful-empty behaviour: if the bus is empty or unreachable, report no recent activity — do not report an error.

- [x] **Step 3: Verify the retired path is no longer named**

Run: `cd ~/Projects/mahavishnu && grep -rn "bodai-event-queue.json" .claude/skills/`
Expected: no output.

- [x] **Step 4: Commit**

```bash
git add .claude/skills/bodai-status/SKILL.md
git commit -m "fix(skills): point bodai-status at the event bus, not the retired queue

The skill named ~/.mahavishnu/bodai-event-queue.json as its source. Phase 12a
Task 5 retired that queue in favour of the Oneiric EventBridge stream, which
read_bodai_events_since reads directly.

Refs: REQ-SLASHCMD-002"
```

### Task 2.1 — Write the jot surface test

**Files:**

- Modify: `mahavishnu/tests/integration/jot/test_drain_slash_command.py` (replace wholesale)

**Interfaces:**

- Consumes: the registered `mahavishnu_jot_*` tools from the live mahavishnu server.

- Produces: a test asserting the MCP tool surface covers every former `/jot` subcommand.

- [x] **Step 1: Replace the markdown assertions with MCP surface assertions**

The old test asserted on `mahavishnu/commands/jot.md` prose. Replace it with a test that checks the MCP tool names cover the subcommand set the deleted command offered:

```python
JOT_SUBCOMMANDS = {
    "vitals",
    "drain",
    "add",
    "list",
    "show",
    "edit",
    "done",
    "reopen",
    "search",
    "resurface",
}


def test_every_jot_subcommand_has_an_mcp_tool() -> None:
    tool_names = set(_registered_tool_names())
    missing = {
        sub for sub in JOT_SUBCOMMANDS if f"mahavishnu_jot_{sub}" not in tool_names
    }
    assert not missing, f"jot subcommands with no MCP tool: {sorted(missing)}"
```

Confirm `_registered_tool_names()` against the existing MCP test helpers before writing — `tests/unit/mcp/` already enumerates the registered tools for other suites; reuse that helper rather than inventing one.

- [x] **Step 2: Run the test to verify it passes against the current server**

Run: `cd ~/Projects/mahavishnu && .venv/bin/python -m pytest tests/integration/jot/test_drain_slash_command.py -v --no-cov`
Expected: PASS — all ten `mahavishnu_jot_*` tools are already registered.

- [x] **Step 3: Commit**

```bash
git add tests/integration/jot/test_drain_slash_command.py
git commit -m "test(jot): assert the MCP tool surface instead of markdown prose

The test pinned mahavishnu/commands/jot.md, a stale duplicate in the package
directory that only the test itself read. It now asserts that every /jot
subcommand has a registered MCP tool.

Refs: REQ-SLASHCMD-006"
```

### Task 2.2 — Delete both jot command files

**Files:**

- Delete: `mahavishnu/.claude/commands/jot.md`
- Delete: `mahavishnu/mahavishnu/commands/jot.md`

**Interfaces:**

- Consumes: Task 2.1's passing test.

- Produces: no `jot.md` anywhere in the repo.

- [x] **Step 1: Delete `.claude/commands/jot.md`**

It is a pure 1:1 wrapper — every subcommand's body reads "Run `mahavishnu jot X` and display the output verbatim", and the CLI it wraps is already exposed as 15 MCP tools. The decision forbids 1:1 wrappers.

- [x] **Step 2: Delete `mahavishnu/commands/jot.md`**

The package-directory duplicate. It has no `__init__.py`, is read by no production code, and holds an older format than the `.claude/commands/` copy it shadowed.

- [x] **Step 3: Verify no jot command file remains**

Run: `cd ~/Projects/mahavishnu && find . -name 'jot.md' -not -path './.git/*' -not -path '*/.claude/worktrees/*'`
Expected: no output.

- [x] **Step 4: Commit**

```bash
git rm .claude/commands/jot.md mahavishnu/commands/jot.md
git commit -m "refactor(commands): retire the /jot wrapper

Every subcommand body read 'Run mahavishnu jot X and display the output
verbatim'. The CLI it wrapped is already exposed as fifteen
mahavishnu_jot_* MCP tools, which are the portable API. The
mahavishnu/commands/jot.md copy in the package directory was a stale
duplicate read by nothing but its own test.

Refs: REQ-SLASHCMD-006"
```

### Task 2.3 — Add the jot discovery skill

**Files:**

- Create: `mahavishnu/.claude/skills/jot/SKILL.md`

**Interfaces:**

- Consumes: the tool names from Task 2.1.

- Produces: a skill that maps user intent to the right `mahavishnu_jot_*` tool.

- [x] **Step 1: Create the skill**

Frontmatter:

```yaml
---
name: jot
description: >-
  "Show jot inbox vitals and drive the jot lifecycle — drain, add, list, show,
  edit, done, reopen, search and resurface — when the user asks what is queued
  in the jot store, wants to capture a quick note, or wants a jot resolved.
  Backed by the mahavishnu_jot_* MCP tools."
---
```

Body: a short "When to use" list, then a table mapping each former `/jot` subcommand to its MCP tool — `vitals` → `mahavishnu_jot_vitals`, `drain` → `mahavishnu_jot_drain`, `add` → `mahavishnu_jot_add`, `list` → `mahavishnu_jot_list`, `show` → `mahavishnu_jot_show`, `edit` → `mahavishnu_jot_edit`, `done` → `mahavishnu_jot_done`, `reopen` → `mahavishnu_jot_reopen`, `search` → `mahavishnu_jot_search`, `resurface` → `mahavishnu_jot_resurface` — plus the extra tools the command never exposed (`defer`, `delete`, `dispatch`, `retry`, `export_markdown`). State that the tools, not this file, carry the parameters.

- [x] **Step 2: Verify the skill loads with both frontmatter keys**

Run: `cd ~/Projects/mahavishnu && python -c "import pathlib,sys; t=pathlib.Path('.claude/skills/jot/SKILL.md').read_text(); assert t.startswith('---'); assert 'name: jot' in t and 'description:' in t; print('ok')"`
Expected: `ok`.

- [x] **Step 3: Commit**

```bash
git add .claude/skills/jot/SKILL.md
git commit -m "feat(skills): add the jot discovery skill

Replaces the deleted /jot wrapper's discovery role. The skill maps intent to
the mahavishnu_jot_* MCP tools and adds the five tools the command never
exposed.

Refs: REQ-SLASHCMD-006"
```

### Task 3.1 — Write the bodai-status tool tests

**Files:**

- Create: `mahavishnu/tests/unit/mcp/tools/test_bodai_activity_tools.py`
- Create: `mahavishnu/tests/unit/mcp/tools/test_bodai_activity_tools_auth_gate.py`
- Create: `mahavishnu/tests/unit/mcp/tools/test_bodai_activity_tools_no_any.py`
- Modify: `mahavishnu/mahavishnu/core/permissions.py:18`

**Interfaces:**

- Consumes: `read_bodai_events_since(last_id, count, redis_url, stream_name, client_factory)` from `mahavishnu.core.events.bodai_subscriber` — an async function returning `list[tuple[str, dict[str, Any]]]`.

- Produces: `BodaiActivityDict` — a `TypedDict` with `sources: list[SourceActivityDict]`, `envelope_count: int`, `bus_reachable: bool`; and `SourceActivityDict` with `source: str` and `events: list[dict[str, Any]]`.

- Produces: `Permission.READ_EVENT_BUS = "read_event_bus"`, a new member of the `Permission` StrEnum.

- [x] **Step 1: Write the failing tests**

Four cases, each monkeypatching `read_bodai_events_since` in the new module's namespace (re-import it for monkeypatching, per the `jot_tools.py` convention of re-importing a default for that purpose):

```python
async def test_groups_envelopes_by_source(monkeypatch) -> None: ...
async def test_empty_bus_returns_empty_list(monkeypatch) -> None: ...
async def test_unreachable_bus_returns_empty_not_error(monkeypatch) -> None: ...
async def test_source_filter_narrows_results(monkeypatch) -> None: ...
```

The unreachable case must assert `bus_reachable is False` and `envelope_count == 0` — the tool returns a value, never raises.

Model the file on `tests/unit/mcp/tools/test_ecosystem_state_tools.py`: register on a bare `FastMCP(name="test-bodai-activity-tools")`, pull the tool off `await mcp.list_tools()`, call `await tool.fn(...)`. Include the three RBAC envelope assertions (`AUTH_NOT_CONFIGURED` when `rbac_manager=None`, `AUTH_REQUIRED` with no `user_id`, `PERMISSION_DENIED` when the check refuses) using a `_fake_rbac_manager()` helper.

- [x] **Step 2: Run to verify it fails**

Run: `cd ~/Projects/mahavishnu && .venv/bin/python -m pytest tests/unit/mcp/tools/test_bodai_activity_tools.py -v --no-cov`
Expected: FAIL — module does not exist.

- [x] **Step 3: Add the permission member**

In `mahavishnu/core/permissions.py`, add to the `Permission` StrEnum, following the existing comment style:

```python
    # Gates ``mahavishnu_get_bodai_status`` — reads the Oneiric EventBridge
    # stream. See ``docs/plans/2026-11-28-slash-command-consolidation.md``.
    READ_EVENT_BUS = "read_event_bus"
```

The `admin` role enumerates `list(Permission)` at construction, so it picks the new member up automatically. Do **not** widen the `internal_service` role.

- [x] **Step 4: Implement the module**

Create `mahavishnu/mcp/tools/bodai_activity_tools.py` modelled on `mahavishnu/mcp/tools/ecosystem_state_tools.py`:

- `from __future__ import annotations` as the first non-comment line.
- `if TYPE_CHECKING: from mcp_common.fastmcp import FastMCP` — a `TYPE_CHECKING` import from `mcp_common.fastmcp`, **not** a runtime `from fastmcp import ...` (`tests/unit/test_mcp_common_fastmcp_imports.py` enforces this).
- The two `TypedDict`s.
- `def register_bodai_activity_tools(mcp: FastMCP, rbac_manager: Any | None = None) -> None:` with the tool defined **inline** so `@mcp.tool()` can introspect its signature.
- `__all__ = ["register_bodai_activity_tools"]` at the end.

The tool itself:

```python
    @mcp.tool()
    @require_mcp_auth(
        rbac_manager=rbac_manager, required_permission=Permission.READ_EVENT_BUS
    )
    async def mahavishnu_get_bodai_status(
        count: int = 100,
        source: str | None = None,
        user_id: str | None = None,
    ) -> BodaiActivityDict:
```

`user_id` is last, per the decorator's contract. The docstring must end with an `Auth:` line naming the required permission, and must **not** be empty — the surface guard fails on empty descriptions. Call `read_bodai_events_since(last_id=None, count=count, redis_url=...)`; group envelopes by `headers["source"]`; cap per-source events at 20 as the deleted command did. Catch read failures and return `bus_reachable=False` with empty lists rather than raising. Put the leaf logic in a module-level coroutine so it is testable without a FastMCP server. Add `# req: REQ-SLASHCMD-003` as an inline marker.

- [x] **Step 5: Write the auth-gate and no-Any tests**

`test_bodai_activity_tools_auth_gate.py` — model on `tests/unit/mcp/test_plan_tools_auth_gate.py`: an AST walk asserting the tool carries both `@mcp.tool` and `@require_mcp_auth(required_permission=Permission.READ_EVENT_BUS)`.

`test_bodai_activity_tools_no_any.py` — model on `tests/unit/jot/test_no_any.py`: scan the tool's signature via `.fn` for any `Any` in params or return type, and scan the module source for a literal `Any` (strip comments and docstrings first).

- [x] **Step 6: Run to verify it passes**

Run: `cd ~/Projects/mahavishnu && .venv/bin/python -m pytest tests/unit/mcp/tools/test_bodai_activity_tools.py tests/unit/mcp/tools/test_bodai_activity_tools_auth_gate.py tests/unit/mcp/tools/test_bodai_activity_tools_no_any.py -v --no-cov`
Expected: PASS.

- [x] **Step 7: Commit**

```bash
git add mahavishnu/core/permissions.py mahavishnu/mcp/tools/bodai_activity_tools.py \
  tests/unit/mcp/tools/test_bodai_activity_tools.py \
  tests/unit/mcp/tools/test_bodai_activity_tools_auth_gate.py \
  tests/unit/mcp/tools/test_bodai_activity_tools_no_any.py
git commit -m "feat(mcp): add mahavishnu_get_bodai_status

Reads the Oneiric EventBridge stream directly and groups envelopes by
source. The capability previously existed only as a Python program embedded
in a markdown command file, which no MCP client could call.

Refs: REQ-SLASHCMD-003"
```

### Task 3.2 — Register the tool on both dispatch surfaces

**Files:**

- Modify: `mahavishnu/mahavishnu/mcp/tools/profiles.py`
- Modify: `mahavishnu/mahavishnu/mcp/bootstrap.py`
- Modify: `mahavishnu/mahavishnu/mcp/tool_versions.py`
- Create: `mahavishnu/tests/unit/mcp/tools/test_bodai_activity_tools_profiles_registration.py`

**Interfaces:**

- Consumes: `register_bodai_activity_tools` from Task 3.1.

- Produces: `mahavishnu_get_bodai_status` present in `tools/list` and in `TOOL_VERSIONS`.

- [x] **Step 1: Add the group to `profiles.py`**

Three edits in `mahavishnu/mcp/tools/profiles.py`:

1. Add `"_register_bodai_activity_tools"` to `FULL_REGISTRATIONS`. Do **not** add it to `MINIMAL_REGISTRATIONS` — `tests/unit/test_mcp_profile_registrations.py::test_minimal_registrations_contains_health_audit_and_signer` asserts that list by **exact equality**.
2. Add the `REGISTRATION_MAP` entry, recovering the wrapper through the `_mhv_server` back-reference:

```python
    "_register_bodai_activity_tools": lambda s: _register_bodai_activity_tools(
        s._mhv_server
    ),
```

3. Add `_register_bodai_activity_tools` to the `from ..bootstrap import (...)` block (lines 34–66).

`REGISTRATION_MAP` and `MAHAVISHNU_MANDATORY_GROUPS` must agree — mcp-common raises `ValueError` otherwise. This group is profile-gated (FULL only), so it does **not** go in `MAHAVISHNU_MANDATORY_GROUPS`.

- [x] **Step 2: Wire the legacy path in `bootstrap.py`**

`bootstrap.py` is a second dispatch surface. Its own docstring states that every group the W0 helper registers must also be registered there. Add:

1. A per-group function, modelled on `_register_ecosystem_state_tools` (bootstrap.py:1184):

```python
def _register_bodai_activity_tools(server: FastMCPServer) -> None:
    """Register the event-bus status tools (full profile). ..."""
    from ..mcp.tools.bodai_activity_tools import register_bodai_activity_tools

    rbac_manager = getattr(server.app, "rbac_manager", None)
    register_bodai_activity_tools(server.server, rbac_manager=rbac_manager)
```

2. A `_register_bodai_activity_tools_block` function next to `_register_kv_block` (bootstrap.py:988), and a `("_register_bodai_activity_tools", _register_bodai_activity_tools_block)` entry in `_OPTIONAL_TOOL_BLOCKS` (bootstrap.py:1033).

3. If the group is always-on rather than profile-gated, a direct call inside `register_profile_tools()` next to the `register_ecosystem_state_tools(...)` block instead of the `_OPTIONAL_TOOL_BLOCKS` route.

**Forgetting this step makes the tool silently absent at runtime** — the W0 path registers it, the legacy path does not, and which one runs depends on the server's startup route.

- [x] **Step 3: Add the version entry**

In `mahavishnu/mcp/tool_versions.py`, add under an appropriate comment heading:

```python
    # Event bus status tools (bodai_activity_tools.py)
    "mahavishnu_get_bodai_status": "1.0.0",
```

- [x] **Step 4: Write the registration guard test**

Model on `tests/unit/jot/test_profiles_registration.py`:

```python
from mahavishnu.mcp.tools.profiles import FULL_REGISTRATIONS, REGISTRATION_MAP


def test_bodai_activity_tools_in_full_registrations() -> None:
    assert "_register_bodai_activity_tools" in FULL_REGISTRATIONS


def test_bodai_activity_tools_in_registration_map() -> None:
    assert "_register_bodai_activity_tools" in REGISTRATION_MAP
```

- [x] **Step 5: Verify**

Run: `cd ~/Projects/mahavishnu && .venv/bin/python -m pytest tests/unit/mcp/tools/test_bodai_activity_tools_profiles_registration.py tests/unit/test_mcp_tool_versions.py tests/unit/mcp/test_profiles.py tests/unit/test_wiring.py -v --no-cov`
Expected: PASS.

- [x] **Step 6: Commit**

```bash
git add mahavishnu/mcp/tools/profiles.py mahavishnu/mcp/bootstrap.py \
  mahavishnu/mcp/tool_versions.py \
  tests/unit/mcp/tools/test_bodai_activity_tools_profiles_registration.py
git commit -m "feat(mcp): register mahavishnu_get_bodai_status

Wired on both dispatch surfaces: the canonical W0 helper in profiles.py and
the legacy register_profile_tools path in bootstrap.py.

Refs: REQ-SLASHCMD-003, REQ-SLASHCMD-008"
```

### Task 3.3 — Delete the bodai-status command and repair its skill

**Files:**

- Delete: `mahavishnu/.claude/commands/bodai-status.md`
- Modify: `mahavishnu/.claude/skills/bodai-status/SKILL.md`

**Interfaces:**

- Consumes: `mahavishnu_get_bodai_status` from Task 3.2.

- Produces: no bodai-status command file; a skill that calls the tool.

- [x] **Step 1: Delete `.claude/commands/bodai-status.md`**

Its 90-line embedded Python program moves into the tool. The skill that referenced it becomes the discoverability surface.

- [x] **Step 2: Rewrite the skill's Behavior section**

Replace "invoke the `/bodai-status` slash command" with "call `mcp__mahavishnu__mahavishnu_get_bodai_status`". Keep the graceful-empty contract: an empty or unreachable bus reports no recent activity, never an error.

- [x] **Step 3: Verify no command file references remain**

Run: `cd ~/Projects/mahavishnu && grep -rn "commands/bodai-status" --include="*.md" . | grep -v "^./.claude/worktrees" | grep -v "^./docs/decisions/"`
Expected: no output.

- [x] **Step 4: Commit**

```bash
git rm .claude/commands/bodai-status.md
git add .claude/skills/bodai-status/SKILL.md
git commit -m "refactor(commands): retire /bodai-status in favour of its MCP tool

The command embedded a ninety-line Python program that read the event bus.
That logic now lives in mahavishnu_get_bodai_status, which any MCP client can
call. The skill keeps the discoverability role.

Refs: REQ-SLASHCMD-003"
```

### Task 3.4 — Regenerate the tool surface fixtures

**Files:**

- Modify: `mahavishnu/tests/fixtures/mcp_surface/tools_list.json`
- Modify: `mahavishnu/tests/fixtures/{minimal,standard,full}/tool_names.json`
- Modify: `mahavishnu/tests/fixtures/full_production/tool_names.json`

**Interfaces:**

- Consumes: the running mahavishnu server on port 8680.

- Produces: a fleet snapshot whose mahavishnu entry has 180 tools; profile fixtures regenerated from the live server.

- [x] **Step 1: Start the mahavishnu MCP server if it is not running**

Run: `mahavishnu mcp status`; if down, `mahavishnu mcp start` and wait for readiness.

- [x] **Step 2: Regenerate the fleet snapshot**

Run: `cd ~/Projects/mahavishnu && python scripts/check_mcp_tool_surface.py --capture tests/fixtures/mcp_surface/tools_list.json`
Expected: exit 0; the mahavishnu entry now lists 180 tools.

`capture()` **refuses to write a partial snapshot** — it returns 2 if any of the five servers is unreachable, so all five must be live (mahavishnu 8680, crackerjack 8676, session-buddy 8678, akosha 8682, oneiric 8681). If a server cannot be started, hand-edit the JSON instead: each entry in `servers.mahavishnu.tools` is `{"name", "description", "signature"}`, where `signature` is the `signature_of(inputSchema)` string (e.g. `"branch:string|user_id:string*"`).

- [x] **Step 3: Regenerate the profile fixtures**

Run: `cd ~/Projects/mahavishnu && uv run python scripts/capture_profile_fixtures.py`
Expected: exit 0; `tests/fixtures/full_production/tool_names.json` now holds 180 names.

This script writes all four fixtures (`minimal/`, `standard/`, `full/`, `full_production/`). It needs a clean process — run it from the worktree, not against a live server holding the old module state.

- [x] **Step 4: Verify the guard passes**

Run: `cd ~/Projects/mahavishnu && python scripts/check_mcp_tool_surface.py`
Expected: exit 0.

- [x] **Step 5: Commit**

```bash
git add tests/fixtures/mcp_surface/tools_list.json tests/fixtures/minimal/tool_names.json \
  tests/fixtures/standard/tool_names.json tests/fixtures/full/tool_names.json \
  tests/fixtures/full_production/tool_names.json
git commit -m "chore(mcp): regenerate the tool surface fixtures

Refs: REQ-SLASHCMD-008"
```

### Task 4.1 — Write the merge tool tests

**Files:**

- Create: `mahavishnu/tests/unit/mcp/tools/test_merge_tools.py`
- Create: `mahavishnu/tests/unit/mcp/tools/test_merge_tools_auth_gate.py`
- Create: `mahavishnu/tests/unit/mcp/tools/test_merge_tools_no_any.py`
- Modify: `mahavishnu/mahavishnu/core/permissions.py:18`

**Interfaces:**

- Consumes: `run_pipeline(worktree_root, *, branch=None, review_mode="default", no_push=False, no_cleanup=False, base=None, no_consolidation_gate=False, no_crackerjack=False) -> int` from `mahavishnu.core.merge_to_main`. It is **synchronous and blocking** — `EXIT_OK=0`, `EXIT_REVIEW_FAILURE=1`, `EXIT_CRACKERJACK_FAILURE=2`, `EXIT_REBASE_CONFLICT=3`, `EXIT_PUSH_DIVERGENCE=4`, `EXIT_CLEANUP_FAILURE=5`.

- Produces: `MergeResultDict` — a `TypedDict` with `exit_code: int`, `push_skipped: bool`, `stages: list[StageOutcomeDict]`, `worktree_root: str`, `branch: str | None`; and `StageOutcomeDict` with `stage: str`, `outcome: str`.

- Produces: `Permission.EXECUTE_MERGE_PIPELINE = "execute_merge_pipeline"`, a new member of the `Permission` StrEnum.

- [x] **Step 1: Write the failing tests**

```python
async def test_the_tool_exposes_no_bypass_parameter(tmp_path) -> None: ...
async def test_merge_to_main_propagates_exit_code(monkeypatch) -> None: ...
async def test_merge_to_main_reports_per_stage_outcomes(monkeypatch) -> None: ...
```

The first must assert that the registered tool's signature carries **no** bypass argument — `no_push`, `no_crackerjack`, `no_consolidation_gate` and `review_mode` are all absent, and `no_cleanup` is present. A default any caller can flip is not a mitigation, so the capability is removed from the surface rather than defaulted. The second and third spy on the re-imported pipeline in the new module's namespace.

Model the file on `tests/unit/mcp/tools/test_ecosystem_state_tools.py`: register on a bare `FastMCP(name="test-merge-tools")`, pull the tool off `await mcp.list_tools()`, call `await tool.fn(...)`. Include the three RBAC envelope assertions (`AUTH_NOT_CONFIGURED` / `AUTH_REQUIRED` / `PERMISSION_DENIED`).

- [x] **Step 2: Run to verify it fails**

Run: `cd ~/Projects/mahavishnu && .venv/bin/python -m pytest tests/unit/mcp/tools/test_merge_tools.py -v --no-cov`
Expected: FAIL — module does not exist.

- [x] **Step 3: Add the permission member**

In `mahavishnu/core/permissions.py`:

```python
    # Gates ``mahavishnu_merge_to_main`` — runs the trunk-based merge cycle.
    # See ``docs/plans/2026-11-28-slash-command-consolidation.md``.
    EXECUTE_MERGE_PIPELINE = "execute_merge_pipeline"
```

The `admin` role picks it up automatically. Do **not** widen the `internal_service` role.

- [x] **Step 4: Implement the module**

Create `mahavishnu/mcp/tools/merge_tools.py`, modelled on `ecosystem_state_tools.py` (TYPE_CHECKING import of `FastMCP` from `mcp_common.fastmcp`, tools defined inline, `__all__` at the end):

```python
    @mcp.tool()
    @require_mcp_auth(
        rbac_manager=rbac_manager,
        required_permission=Permission.EXECUTE_MERGE_PIPELINE,
    )
    async def mahavishnu_merge_to_main(
        worktree_root: str,
        branch: str | None = None,
        no_cleanup: bool = False,
        base: str | None = None,
        user_id: str | None = None,
    ) -> MergeResultDict:
```

The signature carries **no** push parameter and **no** bypass arguments.
The pipeline is called with `no_push=True`, `review_mode="default"`,
`no_crackerjack=False` and `no_consolidation_gate=False` — constants, not
arguments. A default any caller can flip is not a mitigation: `user_id`
is caller-controlled, so the RBAC gate documents the capability rather
than authorising it, and the same argument covers the checks on the path
to the shared trunk. Delegate to `run_pipeline` (re-imported for
monkeypatching) **via `asyncio.to_thread`** — it is synchronous and
blocking, and calling it directly would stall the event loop for the
whole merge cycle. Capture the exit code and translate it into `stages`
using the pipeline's own `EXIT_*` constants. Derive `push_skipped` from
the push stage's own outcome, so the field and the stage list cannot
contradict each other.

Do not re-implement any stage logic — `mahavishnu/core/merge_to_main.py` is 2050 lines of deliberate git behaviour and this wrapper is a transport, not a second implementation. Add `# req: REQ-SLASHCMD-004`.

The docstring is the operator-facing documentation the deleted command carried: the six stages, the exit-code table, and an explicit statement that **the tool never pushes** and that pushing happens on the human-authorized paths (the SessionEnd hook under `MAHAVISHNU_AUTO_MERGE=1`, or the CLI) — and that the review, the quality gate and the consolidation gate are not parameters either.

- [x] **Step 5: Write the auth-gate and no-Any tests**

`test_merge_tools_auth_gate.py` — AST walk asserting the tool carries both `@mcp.tool` and `@require_mcp_auth(required_permission=Permission.EXECUTE_MERGE_PIPELINE)`.

`test_merge_tools_no_any.py` — signature scan via `.fn` plus a source scan for a literal `Any`, modelled on `tests/unit/jot/test_no_any.py`.

- [x] **Step 6: Run to verify it passes**

Run: `cd ~/Projects/mahavishnu && .venv/bin/python -m pytest tests/unit/mcp/tools/test_merge_tools.py tests/unit/mcp/tools/test_merge_tools_auth_gate.py tests/unit/mcp/tools/test_merge_tools_no_any.py -v --no-cov`
Expected: PASS.

- [x] **Step 7: Commit**

```bash
git add mahavishnu/core/permissions.py mahavishnu/mcp/tools/merge_tools.py \
  tests/unit/mcp/tools/test_merge_tools.py \
  tests/unit/mcp/tools/test_merge_tools_auth_gate.py \
  tests/unit/mcp/tools/test_merge_tools_no_any.py
git commit -m "feat(mcp): add mahavishnu_merge_to_main

Wraps mahavishnu.core.merge_to_main.run_pipeline so the merge cycle is
reachable from any MCP client. run_pipeline is synchronous and blocking, so
it runs via asyncio.to_thread. The tool has no push parameter and no
bypass arguments: user_id is caller-controlled, so the RBAC gate cannot
authorise a push to origin/main or a skipped check on the way there.

Refs: REQ-SLASHCMD-004"
```

### Task 4.2 — Register the tool on both dispatch surfaces

**Files:**

- Modify: `mahavishnu/mahavishnu/mcp/tools/profiles.py`
- Modify: `mahavishnu/mahavishnu/mcp/bootstrap.py`
- Modify: `mahavishnu/mahavishnu/mcp/tool_versions.py`
- Create: `mahavishnu/tests/unit/mcp/tools/test_merge_tools_profiles_registration.py`

**Interfaces:**

- Consumes: `register_merge_tools` from Task 4.1.

- Produces: `mahavishnu_merge_to_main` present in `tools/list` and in `TOOL_VERSIONS`.

- [x] **Step 1: Add the group to `profiles.py`**

Same three edits as Task 3.2 Step 1, with `_register_merge_tools`: `FULL_REGISTRATIONS`, the `REGISTRATION_MAP` entry using `s._mhv_server`, and the `from ..bootstrap import (...)` entry. Not in `MAHAVISHNU_MANDATORY_GROUPS` — it is profile-gated.

- [x] **Step 2: Wire the legacy path in `bootstrap.py`**

Same three edits as Task 3.2 Step 2, with `_register_merge_tools`: the per-group function, the `_register_merge_tools_block` function, and the `_OPTIONAL_TOOL_BLOCKS` entry (or the direct call inside `register_profile_tools()` if the group is always-on).

- [x] **Step 3: Add the version entry**

```python
    # Merge pipeline tool (merge_tools.py)
    "mahavishnu_merge_to_main": "1.0.0",
```

- [x] **Step 4: Write the registration guard test**

Model on `tests/unit/jot/test_profiles_registration.py`: assert `"_register_merge_tools"` is in both `FULL_REGISTRATIONS` and `REGISTRATION_MAP`.

- [x] **Step 5: Verify and commit**

```bash
.venv/bin/python -m pytest tests/unit/mcp/tools/test_merge_tools_profiles_registration.py \
  tests/unit/test_mcp_tool_versions.py tests/unit/mcp/test_profiles.py tests/unit/test_wiring.py -v --no-cov
git add mahavishnu/mcp/tools/profiles.py mahavishnu/mcp/bootstrap.py \
  mahavishnu/mcp/tool_versions.py \
  tests/unit/mcp/tools/test_merge_tools_profiles_registration.py
git commit -m "feat(mcp): register mahavishnu_merge_to_main

Refs: REQ-SLASHCMD-004, REQ-SLASHCMD-008"
```

### Task 4.3 — Delete the merge-to-main command

**Files:**

- Delete: `mahavishnu/.claude/commands/merge-to-main.md`

**Interfaces:**

- Consumes: the tool docstring from Task 4.1.

- Produces: no merge-to-main command file; the operator documentation lives in the tool docstring.

- [x] **Step 1: Confirm the docstring carries the operator content**

Check that the tool docstring contains: the six stage names, the `EXIT_*` code table (0–5), the `--no-consolidation-gate` behaviour, the `MAHAVISHNU_AUTO_MERGE=0` note, and the never-force-push statement. Anything missing goes into the docstring before the file is deleted.

- [x] **Step 2: Delete the command file**

Its body is documentation over `run_pipeline` — it invokes no tools itself. The behaviour is in the module; the entry point is now the tool.

- [x] **Step 3: Update the decision-doc references**

Three decision documents name this file as the slash-command body: `docs/decisions/2026-10-13-prepushconsolidationgate.md:270`, `docs/decisions/2026-10-03-mainautopush.md:41` and `:113`, `docs/decisions/2026-10-03-trunk-based-agent-review.md:94`. These are historical records of a decision made at the time; do **not** rewrite their past tense. Add a forward-pointing note to each pointing at the MCP tool, using the same one-line style the repo uses for superseded pointers. Confirm the exact convention by reading `docs/decisions/README.md` before editing.

- [x] **Step 4: Commit**

```bash
git rm .claude/commands/merge-to-main.md
git add docs/decisions/2026-10-13-prepushconsolidationgate.md docs/decisions/2026-10-03-mainautopush.md docs/decisions/2026-10-03-trunk-based-agent-review.md
git commit -m "refactor(commands): retire /merge-to-main in favour of mahavishnu_merge_to_main

The command body was documentation over
mahavishnu.core.merge_to_main.run_pipeline and invoked no tools itself. The
entry point is now the MCP tool, which any harness can call.

Refs: REQ-SLASHCMD-004"
```

### Task 5.1 — Write the workflow-skill invariant test

**Files:**

- Create: `mahavishnu/tests/unit/test_workflow_skills.py`

**Interfaces:**

- Consumes: `.claude/skills/<slug>/SKILL.md`.

- Produces: a test that pins every playbook's skill name and description.

- [x] **Step 1: Write the test**

```python
WORKFLOW_SKILL_NAMES = {
    "workflow-catalog",
    "automation-orchestration",
    # ... all 18
}


def test_every_workflow_skill_has_name_and_description() -> None: ...
def test_workflow_skill_names_are_unchanged() -> None: ...
```

The second test asserts the set of `name:` values equals `WORKFLOW_SKILL_NAMES` exactly — that is the guard against a move renaming an invocation.

- [x] **Step 2: Run to verify it fails**

Run: `cd ~/Projects/mahavishnu && .venv/bin/python -m pytest tests/unit/test_workflow_skills.py -v --no-cov`
Expected: FAIL — `.claude/skills/<slug>/` does not exist yet.

- [x] **Step 3: Commit the failing test**

```bash
git add tests/unit/test_workflow_skills.py
git commit -m "test(skills): pin the workflow skill names and descriptions

Refs: REQ-SLASHCMD-005"
```

### Task 5.2 — Move the 18 playbooks to skills

> **CORRECTION (2026-11-28, found during execution).** This task originally
> specified a **nested** destination —
> `.claude/skills/workflows/<category>/<slug>/SKILL.md`. That layout is
> **undiscoverable**: Claude Code's project skill loader reads
> `.claude/skills/*/SKILL.md` and nothing deeper. Under the nested layout
> all eighteen playbooks exist on disk and are **absent from the skill
> catalogue** — a silent capability loss with no test that would catch it.
>
> Verified two ways: a controlled probe in a scratch tree (a skill one level
> under `.claude/skills/` is listed; the same probe two levels down is
> not), and a live fresh `claude -p` session in the worktree, which listed
> **zero** playbook skills under the nested layout and all **18**
> under the flat one.
>
> The destination is therefore **flat**: `.claude/skills/<slug>/SKILL.md`,
> one level under `.claude/skills/`. The `name:` frontmatter still carries
> the invocation name (`release-governance`), so
> no invocation name changes. The invariant test pins the depth, so a
> future reshuffle cannot silently hide the playbooks again.

**Files:**

- Move: `mahavishnu/.claude/commands/workflows/WORKFLOW-CATALOG.md` → `mahavishnu/.claude/skills/workflow-catalog/SKILL.md`
- Move: the 17 remaining files to `.claude/skills/<slug>/SKILL.md` (flat — see the loader note below)

**Interfaces:**

- Consumes: the playbooks' existing content and frontmatter.

- Produces: 18 `SKILL.md` files whose `name:` matches today's invocation name.

- [x] **Step 1: Move each file with `git mv`**

`.claude/commands/workflows/automation/automation-orchestration.md` → `.claude/skills/automation-orchestration/SKILL.md`, and the same pattern for every file. `WORKFLOW-CATALOG.md` sits directly under `workflows/`, so it becomes `.claude/skills/workflow-catalog/SKILL.md`.

- [x] **Step 2: Add `name:` to each frontmatter**

Set `name:` to the invocation name the file has today — `release-governance`, `plan-then-execute`, `workflow-catalog`, and so on. Keep every existing governance key (`title`, `owner`, `last_reviewed`, `id`, `category`, `status`, `risk`) so the plan index still classifies the file, and keep `description:` exactly as it is — it is the discovery text Claude matches against.

- [x] **Step 3: Fix the catalog's internal links**

`WORKFLOW-CATALOG.md` routes to sibling workflows by relative path (`feature/feature-delivery-lifecycle.md`). Those paths change under the skill layout. Update each to the new skill-relative path.

- [x] **Step 4: Update the two external path references**

- `.claude/skills/security-finding-gate/SKILL.md:131` names `.claude/commands/workflows/multi-stage-code-review.md` → `.claude/skills/multi-stage-code-review/SKILL.md`

- `docs/plans/TEMPLATE.md:204` names `.claude/commands/workflows/feature/feature-delivery-lifecycle.md` → `.claude/skills/feature-delivery-lifecycle/SKILL.md`

- [x] **Step 5: Fix the stale layout line in `.claude/CLAUDE.md:8`**

It reads "The repo is organized around `agents/`, `commands/tools/`, and `commands/workflows/`" — those paths no longer exist. Replace with the current layout: `.claude/agents/`, `.claude/commands/`, `.claude/skills/`.

- [x] **Step 6: Run the test to verify it passes**

Run: `cd ~/Projects/mahavishnu && .venv/bin/python -m pytest tests/unit/test_workflow_skills.py -v --no-cov`
Expected: PASS.

- [x] **Step 7: Commit**

```bash
git add .claude/skills/ .claude/commands/ docs/plans/TEMPLATE.md .claude/skills/security-finding-gate/SKILL.md .claude/CLAUDE.md
git commit -m "refactor(skills): move the workflow playbooks from commands to skills

The eighteen playbooks carry methodology, not tool calls — an MCP tool cannot
hold a playbook. Skills are the cross-harness layer the 2026-10-09 decision
nominates for exactly this role. Every invocation name is pinned unchanged.

Refs: REQ-SLASHCMD-005"
```

### Task 6.1 — Correct the 2026-10-09 decision's fleet audit

**Files:**

- Modify: `mahavishnu/docs/decisions/2026-10-09-slash-commands-multi-call-only.md`

**Interfaces:**

- Consumes: the outcome of Phases 1–5.

- Produces: a decision document whose audit matches the tree.

- [x] **Step 1: Add an audit-correction section**

Append a dated section recording that the 2026-10-09 audit misclassified the mahavishnu `workflows/` tree: it claimed those files "bundle ≥2 distinct tool calls and remain", but they contain zero tool references and are methodology playbooks, which fit neither the 1:1-wrapper case nor the orchestration case. Record the resolution: playbooks are skills, not commands, and the classification test is "does it orchestrate ≥2 tool calls **or** carry methodology with no tool counterpart".

- [x] **Step 2: Update the fleet table**

Replace the 15-wrapper table with the post-consolidation state: the fifteen wrappers remain deleted (verified), the `*-mcp` per-server orchestrations remain (verified — `css-mcp/commands/css-audit-project.md` declares three tools and a conditional branch), and the mahavishnu entries are now two MCP tools plus a skills tree.

- [x] **Step 3: Commit**

```bash
git add docs/decisions/2026-10-09-slash-commands-multi-call-only.md
git commit -m "docs(decision): correct the slash-command fleet audit

The audit classified the mahavishnu workflows tree as multi-call
orchestrations. Those files contain zero tool references; they are
methodology playbooks. The decision's taxonomy now names the third case.

Refs: REQ-SLASHCMD-007"
```

### Task 6.2 — Regenerate the plan index

**Files:**

- Modify: `mahavishnu/docs/plans/PLAN_INDEX.md`

**Interfaces:**

- Consumes: the moved skills (Task 5.2) and this plan file.

- Produces: an index that lists `.claude/skills/` as a store.

- [x] **Step 1: Regenerate**

Run: `cd ~/Projects/mahavishnu && python scripts/regenerate_plan_index.py`
Expected: exit 0.

- [x] **Step 2: Verify the index reflects the move**

Run: `cd ~/Projects/mahavishnu && grep -c "claude/commands/workflows" docs/plans/PLAN_INDEX.md`
Expected: `0`.

Run: `cd ~/Projects/mahavishnu && grep -c "claude/skills" docs/plans/PLAN_INDEX.md`
Expected: greater than 0.

- [x] **Step 3: Commit**

```bash
git add docs/plans/PLAN_INDEX.md
git commit -m "docs(index): regenerate the plan index after the skill move

Refs: REQ-SLASHCMD-007"
```

### Task 6.3 — Regenerate the surface snapshot and run the gates

**Files:**

- Modify: `mahavishnu/tests/fixtures/mcp_surface/tools_list.json`
- Modify: `mahavishnu/tests/fixtures/{minimal,standard,full}/tool_names.json`
- Modify: `mahavishnu/tests/fixtures/full_production/tool_names.json`

**Interfaces:**

- Consumes: both new tools registered (Tasks 3.2, 4.2).

- Produces: a snapshot with 180 mahavishnu tools; a green gate.

- [x] **Step 1: Regenerate the snapshot**

Run: `cd ~/Projects/mahavishnu && python scripts/check_mcp_tool_surface.py --capture tests/fixtures/mcp_surface/tools_list.json`
Expected: exit 0; mahavishnu entry lists 180 tools. All five servers must be live — `capture()` refuses a partial snapshot.

- [x] **Step 2: Regenerate the profile fixtures**

Run: `cd ~/Projects/mahavishnu && uv run python scripts/capture_profile_fixtures.py`
Expected: exit 0; `full_production/tool_names.json` holds 180 names.

- [x] **Step 3: Run the surface guard**

Run: `cd ~/Projects/mahavishnu && python scripts/check_mcp_tool_surface.py`
Expected: exit 0.

- [x] **Step 4: Run the orphan audit**

Run: `cd ~/Projects/mahavishnu && python scripts/audit_orphans.py`
Expected: no recently-added symbol with zero callers.

- [x] **Step 5: Run the merge gate**

Run: `cd ~/Projects/mahavishnu && crackerjack run -v`
Expected: green.

- [x] **Step 6: Commit**

```bash
git add tests/fixtures/mcp_surface/tools_list.json tests/fixtures/minimal/tool_names.json \
  tests/fixtures/standard/tool_names.json tests/fixtures/full/tool_names.json \
  tests/fixtures/full_production/tool_names.json
git commit -m "chore(mcp): regenerate the tool surface fixtures

Refs: REQ-SLASHCMD-008"
```

### Task 6.4 — Update the documented tool and group counts

**Files:**

- Modify: `mahavishnu/README.md:295, 513`
- Modify: `mahavishnu/CLAUDE.md:42, 426, 434, 797-802`
- Modify: `mahavishnu/docs/mcp/MCP_TOOLS_REFERENCE.md`
- Modify: `mahavishnu/docs/mcp/MCP_TOOLS_SPECIFICATION.md`

**Interfaces:**

- Consumes: `len(tests/fixtures/full_production/tool_names.json)` and `len(FULL_REGISTRATIONS)` after Task 6.3.

- Produces: doc counts that match the code exactly.

- [x] **Step 1: Read the current counts from the code**

Run: `cd ~/Projects/mahavishnu && .venv/bin/python -c "import json,pathlib; from mahavishnu.mcp.tools.profiles import FULL_REGISTRATIONS; print('tools', len(json.loads(pathlib.Path('tests/fixtures/full_production/tool_names.json').read_text()))); print('groups', len(FULL_REGISTRATIONS))"`
Expected: `tools 180` and `groups 41`.

- [x] **Step 2: Update every numeric claim**

`tests/unit/test_mcp_tool_inventory.py` asserts the **first** `N tools` claim in `README.md` and `CLAUDE.md` equals the fixture length **exactly** (`TOOL_HEADROOM = 0`), and the first `N groups` claim equals `len(FULL_REGISTRATIONS)` exactly. The regex is `~?\s*(\d{2,4})\s+(?:decorated\s+)?tools` and `(\d{1,2})\s+(?:profile-gated\s+)?groups`.

Because the regex takes the **first** match, update **every** numeric claim in both files, not just the first — otherwise the documents contradict themselves. The known claim sites:

- `README.md:295` — "The server's tool surface is built from 178 tools: 27 inline core tools plus 150 profile-gated tools (and the always-on `discover_tools` meta-tool) across 39 profile groups"
- `README.md:513` — "**178 tools** (150 profile-gated + 27 inline core) across 39 profile-gated groups"
- `CLAUDE.md:42` — "**MCP tools**: 178 tools registered on a `full`-profile server … across 39 profile-gated groups"
- `CLAUDE.md:426` — "All 39 profile-gated groups + 27 inline core tools + `discover_tools` = 178 registered tools"
- `CLAUDE.md:434` — "ships … with 178 MCP tools (150 profile-gated + 27 inline core) across 39 profile-gated groups"

The inline-core and profile-gated split shifts by two as well: 27 → 29 inline core if both new tools are registered inline, or 150 → 152 profile-gated if they land in a profile-gated group. **Read the current wording and adjust the split to match where the tools actually landed** — Task 3.2 and Task 4.2 register them in `FULL_REGISTRATIONS`, so they are profile-gated: 178 → 180 total, 150 → 152 profile-gated, 27 inline core unchanged, 39 → 40 groups.

- [x] **Step 3: Add the two tools to the MCP tool reference**

`docs/mcp/MCP_TOOLS_REFERENCE.md` has no generator behind it — it is maintained by hand. Its header states "Quick lookup for all **178 Mahavishnu MCP tools**" and its composition line names "27 inline core tools … + 150 profile-gated tools across 39 profile-gated groups". Update both, and add a section for each new tool describing its parameters and its `Auth:` requirement. `docs/mcp/MCP_TOOLS_SPECIFICATION.md` takes the same count updates.

- [x] **Step 4: Add the module to CLAUDE.md's key file locations**

`CLAUDE.md:797-802` lists per-module tool counts (e.g. "mahavishnu/mcp/tools/pool_tools.py - Pool management (10 tools)"). Add a line for each new module. Do **not** add them to the "unregistered tool modules" table further down — these are registered.

- [x] **Step 5: Verify the counts assert clean**

Run: `cd ~/Projects/mahavishnu && .venv/bin/python -m pytest tests/unit/test_mcp_tool_inventory.py -v --no-cov`
Expected: PASS.

- [x] **Step 6: Commit**

```bash
git add README.md CLAUDE.md docs/mcp/MCP_TOOLS_REFERENCE.md docs/mcp/MCP_TOOLS_SPECIFICATION.md
git commit -m "docs(mcp): update the tool and group counts for the two new tools

178 to 180 tools, 39 to 40 profile-gated groups. The inventory test asserts
these claims exactly.

Refs: REQ-SLASHCMD-008"
```
