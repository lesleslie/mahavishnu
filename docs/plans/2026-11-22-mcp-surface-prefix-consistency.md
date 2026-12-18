---
status: complete
role: superseded
kind: plan
date: 2026-11-22
last_reviewed: 2026-11-29
superseded_by: docs/plans/2026-11-07-mcp-tool-disambiguation.md
blocks_on: []
topic: mcp-tool-disambiguation
related_plans:
  - docs/decisions/2026-11-08-mcp-tool-component-prefix-convention.md
title: "MCP surface prefix and allowlist consistency -- every served name prefixed, every allowlisted name served"
---

# MCP surface prefix and allowlist consistency

> **Superseded 2026-11-29 -- merged into
> `docs/plans/2026-11-07-mcp-tool-disambiguation.md`.** This plan's content
> lives in that plan now: its sections 5.12 and 5.13 (the oneiric
> measurement and the live-bug argument), its Phase 6 (prefixing oneiric's
> seven names), and the phase-ordering constraint in its Decision Rule.
>
> **Its requirements moved with it.** `REQ-MCPPREFIX-001` became
> `REQ-MCPTD-009`, `REQ-MCPPREFIX-002` became `REQ-MCPTD-010`, and
> `REQ-MCPPREFIX-004` became `REQ-MCPTD-011`. `REQ-MCPPREFIX-003` was
> **folded into** `REQ-MCPTD-007` rather than renumbered: both named the
> same requirement -- the guard fails when `KNOWN_TOOLS` names a tool no
> live server serves -- and giving one requirement two ids is the defect
> this merge was made to remove. The code markers were re-stamped in the
> same commit as the declarations, because a re-stamped declaration with
> an unstamped marker is a phantom.
>
> **This document is not archived.** The archive gate
> (`docs/decisions/2026-10-18-archive-completed-plans.md` rule 2) requires
> `status: shipped` first, and Phase 6 -- the oneiric rename -- has not
> started. The file stays tracked until the merged plan ships.

## 1. Outcome

Every tool name the Bodai fleet serves carries its component prefix, and
every name the fleet's own allowlist claims is a name a live server
actually serves. A guard enforces both, so neither can drift again.

## 2. Goals

1. **Prefix every served name.** Oneiric serves 7 of its 18 tools under
   bare names.
2. **Repair the allowlist.** `KNOWN_TOOLS` in
   `mahavishnu/core/skill_mcp_validator.py` names 8 crackerjack tools that
   no live server serves.
3. **Make the guard enforce both.** `scripts/check_mcp_tool_surface.py`
   currently checks 4 things and neither of these.

## 3. Non-Goals

- Renaming any tool that is already prefixed. The convention is working
  everywhere else: 11 of oneiric's 18 tools, all 53 crackerjack tools, all
  180 mahavishnu tools. **Not every served name carries its prefix**: 43
  served-name occurrences are in the twelve-name shared-baseline set the
  convention exempts (akosha 10, crackerjack 10, mahavishnu 12, oneiric 0,
  session-buddy 11) — one implementation fanned out across servers, which
  must keep one name — and 7 more are oneiric's own bare names, the subject
  of Phase 2. The earlier wording here ("all 53 crackerjack tools, all 178
  mahavishnu tools carry the prefix") was false on both counts: the
  mahavishnu surface is 180 tools, and 22 of the 53 crackerjack and 180
  mahavishnu tools are unprefixed shared-baseline names.
- Changing the tool *implementation* in any sibling repo beyond the name
  and the registration.
- The cross-component collision work — that belongs to
  `docs/plans/2026-11-07-mcp-tool-disambiguation.md`, which owns the
  rename of names that collide *across* servers. This plan owns names that
  are unprefixed *within* their own server.

## 4. Current Findings

### 4.1 Oneiric serves 7 bare names

Measured from `tests/fixtures/mcp_surface/tools_list.json`, the live
snapshot of the fleet's served surface:

| Served name | Prefix? |
|---|---|
| `oneiric_get_adapter`, `oneiric_get_adapter_health`, `oneiric_get_agent`, `oneiric_get_contract_info`, `oneiric_get_health`, `oneiric_list_adapter_versions`, `oneiric_list_adapters`, `oneiric_list_agents`, `oneiric_report_runtime`, `oneiric_store_adapter`, `oneiric_validate_adapter` | yes (11) |
| `read_context`, `read_progress`, `read_settings`, `schedule_task`, `write_context`, `write_progress`, `write_settings` | **no (7)** |

`docs/decisions/2026-11-08-mcp-tool-component-prefix-convention.md`:
*"Every Bodai-maintained MCP server prefixes its tool names with the
component name."* Oneiric is a Bodai-maintained server. It complies on 11
tools and not on 7.

### 4.2 This is not a theoretical risk

On 2026-11-22 the fleet-green-baseline repair found the same defect class
in mahavishnu's own code, and it was a live production bug rather than a
style question: `mahavishnu/core/worktree_providers/session_buddy.py` and
`mahavishnu/pools/session_buddy_pool.py` called Session-Buddy's MCP tools
by bare names (`create_worktree`, `create_pool`, `execute_on_pool`,
`subagent_marker`) while Session-Buddy registers them with the prefix
(`session_buddy_create_worktree`, …). The symptom was "No healthy worktree
provider available" — the provider was healthy and its tool names were
simply wrong. Fixed in the repair pass; the fix is the proof that an
unprefixed name is a live defect, not a naming preference.

The generalisation this plan removes: a bare name is ambiguous the moment
any other server serves the same bare name, and it breaks silently the
moment a server renames.

### 4.3 `KNOWN_TOOLS` is a stale allowlist

`KNOWN_TOOLS` (`mahavishnu/core/skill_mcp_validator.py:25`) is the
allowlist the validator uses to decide whether a tool reference is known.
8 of its entries name crackerjack tools that **no live server serves**:

| `KNOWN_TOOLS` entry | Status | Live equivalent |
|---|---|---|
| `analyze_crackerjack` | renamed | `crackerjack_analyze` |
| `crackerjack_run` | renamed | `crackerjack_run_stage` |
| `execute_crackerjack` | renamed | `crackerjack_execute` |
| `smart_error_analysis` | renamed | `crackerjack_analyze_errors` |
| `execute_skill` | removed | none — no equivalent exists |
| `find_workflow_patterns` | removed | `crackerjack_suggest_patterns` is the nearest, and is not the same tool |
| `get_skills_for_issue` | removed | none |
| `search_skills` | removed | `crackerjack_get_skill`, `crackerjack_list_skills` are the nearest |

The four "renamed" entries are the same tools under their pre-rename bare
names — crackerjack's component-prefix rename never propagated back into
mahavishnu's allowlist. The four "removed" entries name tools that no
longer exist in any form.

**The validator therefore accepts a reference to a tool that cannot be
called.** That is the failure the allowlist exists to prevent.

### 4.4 The guard checks neither

`scripts/check_mcp_tool_surface.py` implements exactly four checks
(`CHECKS` at `:393`):

```python
CHECKS = (
    ("empty description", check_descriptions),
    ("duplicate tool name", check_duplicates),
    ("version registry drift", check_registry),
    ("parameter signature drift", check_signatures),
)
```

There is no check that a `KNOWN_TOOLS` entry is served, and no check that a
served name carries its prefix. The guard is a drift detector for
*shape*; it says nothing about *identity*.

## 4.5 Requirements

- **REQ-MCPPREFIX-001** — Every Bodai server's live tool names all carry
  the component prefix.
- **REQ-MCPPREFIX-002** — `KNOWN_TOOLS` names only tools a live server
  serves, under their current names.
- **REQ-MCPPREFIX-003** — The MCP surface guard fails when `KNOWN_TOOLS`
  names a tool no live server serves.
- **REQ-MCPPREFIX-004** — The MCP surface guard fails when a live tool
  name lacks its component prefix.

## 5. Implementation Phases

### Phase 1: Repair `KNOWN_TOOLS` in mahavishnu

**Goal:** the allowlist names only tools a live server serves, under
their current names.

> **Phase 1 shipped 2026-11-28** (commit `2faa928d3`, with
> `docs/decisions/2026-11-28-mcp-run-tools-are-not-callable.md`).
> `KNOWN_TOOLS` now holds **121** entries, all namespaced and none bare,
> and `tests/unit/test_config_validator_mcp.py::TestKnownToolsTracksTheSurface`
> pins both halves against the surface snapshot. The four replacements in
> Task 1 below are correct as mappings to live names — `crackerjack_run_stage`
> and `crackerjack_execute` are live because crackerjack's MCP run path was
> fixed the same day (`crackerjack/docs/decisions/2026-11-28-mcp-run-path-runs.md`),
> which is what `docs/plans/2026-11-07-mcp-tool-disambiguation.md:313-333`
> required before any rename could be considered.

**Tasks:**

1. Replace the 4 stale crackerjack entries with their live prefixed
   names: `analyze_crackerjack` → `crackerjack_analyze`,
   `crackerjack_run` → `crackerjack_run_stage`,
   `execute_crackerjack` → `crackerjack_execute`,
   `smart_error_analysis` → `crackerjack_analyze_errors`.
2. Remove the 4 entries that name no live tool: `execute_skill`,
   `find_workflow_patterns`, `get_skills_for_issue`, `search_skills`.
   Before removing, check whether any skill, agent or workflow in this
   repo still references them by name — `rg` the whole repo including
   `.claude/`, `docs/` and `scripts/`.
3. Add the 7 bare oneiric names to the allowlist **in their current
   form**, so that Phase 1 does not break the validator before Phase 2
   renames them. This is a deliberate transitional state: the allowlist
   tracks what is served, and Phase 2 changes what is served.
4. Stamp `REQ-MCPPREFIX-002` on the `KNOWN_TOOLS` definition.

**Exit criteria:** every `KNOWN_TOOLS` entry resolves to a name in the
live snapshot; `python scripts/audit_requirements.py` finds the marker.

#### Integration Contract — `KNOWN_TOOLS`

- **Triggered from**: `mahavishnu/core/skill_mcp_validator.py` — every
  skill reference check (`validate_skill_mcp_references` and its callers)
  consults this set; `tests/unit/test_skill_mcp_validator.py` exercises it.
- **Returns to / updates**: the validator's verdict on a skill reference —
  `known` vs `unknown` — and the `stale_refs` report at
  `skill_mcp_validator.py:225` and `:237`.
- **Demonstrable by**: `python scripts/audit_mcp_launchers.py --json`
  reports zero `known_but_unserved` entries; and
  `pytest tests/unit/test_skill_mcp_validator.py -q` passes.
- **Rollback signal**: the validator reports a *known* tool as
  `stale_refs` for a skill that previously passed — visible as a
  non-empty `stale_refs` list in the validator's report where it was empty
  before.
- **Observability added**: none. This is an allowlist edit; the signal is
  the validator's own report.

### Phase 2: Prefix oneiric's 7 tool names

**Goal:** every tool oneiric serves carries the `oneiric_` prefix.

**Tasks:**

1. In `~/Projects/oneiric`, rename the 7 registered tools:
   `read_context` → `oneiric_read_context`, `read_progress` →
   `oneiric_read_progress`, `read_settings` → `oneiric_read_settings`,
   `schedule_task` → `oneiric_schedule_task`, `write_context` →
   `oneiric_write_context`, `write_progress` → `oneiric_write_progress`,
   `write_settings` → `oneiric_write_settings`.
2. Update every caller of those 7 names — inside oneiric, and in any
   sibling repo. `rg` the fleet for each bare name before renaming; a
   caller left behind is a silent runtime failure, exactly as the
   session-buddy case in §4.2 showed.
3. Bump oneiric's minor version and publish it **before** mahavishnu
   depends on the new names. This is a breaking change to a served
   surface, so it takes the release-ordering path
   (`docs/decisions/2026-10-18-archive-completed-plans.md` rule 1
   pattern: publish the breaking side first).
4. Update `KNOWN_TOOLS` in mahavishnu to the new names, in the same
   change that updates the callers.
5. Regenerate `tests/fixtures/mcp_surface/tools_list.json` so the live
   snapshot reflects the new names.

**Exit criteria:** every oneiric tool name in the live snapshot starts
with `oneiric_`; no caller anywhere in the fleet references a bare
`read_context` / `write_progress` / `schedule_task` / etc.

#### Integration Contract — oneiric's tool registrations

- **Triggered from**: the oneiric MCP server's tool registration
  (`oneiric/oneiric/mcp/server.py`) — each renamed function is registered
  under its new name; and every fleet client that calls
  `mcp__oneiric__<name>`.
- **Returns to / updates**: oneiric's `tools/list` response, and the
  `KNOWN_TOOLS` allowlist in mahavishnu (Phase 1's transitional entry is
  replaced by the prefixed name).
- **Demonstrable by**: `python scripts/audit_mcp_launchers.py --json`
  reports zero unprefixed names across every server; and
  `pytest tests/unit/test_mcp_tool_surface.py -q` passes.
- **Rollback signal**: a fleet client logs "Unknown tool" for any of the 7
  names — the message is oneiric's JSON-RPC error for an unregistered
  method, and it names the method.
- **Observability added**: none new. The rename is visible in the
  `tools/list` diff and in the guard's report.

### Phase 3: Make the guard enforce both rules

**Goal:** neither rule can drift again without the gate failing.

**Tasks:**

1. Add `check_known_tools_served` to `scripts/check_mcp_tool_surface.py`
   — every `KNOWN_TOOLS` entry must appear in the live snapshot. Covers
   `REQ-MCPPREFIX-003`.
2. Add `check_name_prefix` — every served tool name must start with its
   component prefix. Covers `REQ-MCPPREFIX-004`. The component name is
   the server's key in the snapshot; the allowed exceptions are named
   explicitly, and the **violation list** must be empty for a clean run.
   The exceptions are:
   - the **twelve shared-baseline names** of
     `docs/decisions/2026-11-08-mcp-tool-component-prefix-convention.md`
     Rule 2 — `discover_tools`, `get_channel_sessions`, `get_health`,
     `get_liveness`, `get_readiness`, `health_check_all`,
     `health_check_service`, `pycharm_health`, `query_local_traces`,
     `track_channel_session`, `wait_for_all_dependencies`,
     `wait_for_dependency`. One implementation fanned out across servers;
     prefixing them per server would register the same function under
     several names and break the allowlist. The shipped guard already
     encodes this set as `SHARED_BASELINE_TOOLS`
     (`scripts/check_mcp_tool_surface.py:78`) — the check must reuse that
     constant, not restate it. **These 43 served-name occurrences are the
     reason a check written without the exemption fails on arrival.**
   - oneiric's **seven** bare names (`read_context`, `read_progress`,
     `read_settings`, `schedule_task`, `write_context`, `write_progress`,
     `write_settings`), for as long as Phase 2 is pending — see §9.
3. Register both in `CHECKS`.
4. Add the two checks to
   `tests/integration/test_ci_gates.py` as a gate against the live
   snapshot — the same pattern the doc-drift gate uses.
5. Stamp `REQ-MCPPREFIX-003` and `REQ-MCPPREFIX-004` on the two check
   functions.

**Exit criteria:** removing any one served name's prefix, or adding any
one `KNOWN_TOOLS` entry for an unserved tool, makes the gate fail.

#### Integration Contract — `scripts/check_mcp_tool_surface.py`

- **Triggered from**: `tests/integration/test_ci_gates.py` (subprocess,
  live tree) and manually via `python scripts/check_mcp_tool_surface.py`.
- **Returns to / updates**: the checker's stdout — one line per
  violation, `server` + `tool name` — and its exit code (non-zero on a
  violation).
- **Demonstrable by**: `pytest tests/integration/test_ci_gates.py -q`
  passes on a clean tree and fails when a served name loses its prefix.
- **Rollback signal**: non-zero exit from the gate test in the pytest run.
- **Observability added**: the checker's violation lines are the signal;
  they name the server and the tool, so a failing run says which name to
  fix.

## 6. Required Code Changes

- [x] `mahavishnu/core/skill_mcp_validator.py` — `KNOWN_TOOLS` repaired
- [x] `scripts/check_mcp_tool_surface.py` — two new checks
- [ ] `tests/integration/test_ci_gates.py` — the two checks become a gate. **Not done, and not owned here.** The plan was superseded by `2026-11-07-mcp-tool-disambiguation.md`, which is closed and which runs the checks in the merge gate (`crackerjack run -v -f`); the gate test itself was never wired to them, and the specification says so.
- [x] `oneiric/oneiric/mcp/server.py` — 7 registrations renamed
- [x] oneiric's callers of the 7 names
- [x] `tests/fixtures/mcp_surface/tools_list.json` — regenerated

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `python scripts/audit_mcp_launchers.py --json` | zero unprefixed served names | stdout JSON |
| `python scripts/check_mcp_tool_surface.py` | exit 0 on a clean tree | stdout |
| `python scripts/check_mcp_tool_surface.py` with one prefix removed | exit non-zero, naming the server and the tool | stdout |
| `pytest tests/integration/test_ci_gates.py -q` | pass | pytest output |
| `pytest tests/unit/test_skill_mcp_validator.py -q` | pass | pytest output |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| A fleet caller is left calling a bare name after the oneiric rename | medium | `rg` the fleet for every one of the 7 names before renaming; the session-buddy case in §4.2 is the precedent for how this fails — silently, at runtime, with a misleading symptom |
| Oneiric's rename breaks a downstream consumer outside the six core repos | low | The names are prefixed, not renamed in place, so the old names become unknown rather than wrong — but publish oneiric's minor version first so the fleet can pin it |
| The guard's prefix check is wrong for a server whose prefix is not its repo name | medium | The prefix map is explicit and lives beside `CHECKS`; a new server is a one-line addition |
| The transitional `KNOWN_TOOLS` state in Phase 1 masks a real drift | low | Phase 1's transitional entries are exactly the 7 names Phase 2 renames; Phase 2 removes them in the same change |

## 9. Decision Rule

Phases 1 and 3 ship first and are independent of any sibling repo.
Phase 2 is a cross-repo breaking change and may be deferred without
blocking them — but **Phase 3's prefix check must not ship with the 7
bare oneiric names still served**, or the gate fails on arrival. If Phase 2
is deferred, Phase 3's prefix check ships with an explicit, named
allowlist entry recording that oneiric is pending, and that allowlist
entry is itself a gate failure when oneiric lands.

## References

- `docs/decisions/2026-11-08-mcp-tool-component-prefix-convention.md`
- `docs/plans/2026-11-07-mcp-tool-disambiguation.md`
- `docs/plans/2026-11-22-fleet-green-baseline-repair.md` §4.7 — the
  live instance of this defect class
- `docs/schemas/document-frontmatter-v1.md`
