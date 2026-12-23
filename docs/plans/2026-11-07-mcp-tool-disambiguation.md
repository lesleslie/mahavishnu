---
status: complete
role: implementation
kind: plan
date: 2026-11-29
last_reviewed: 2026-12-23
superseded_by:
topic: mcp-tool-disambiguation
title: "MCP Tool Disambiguation — unique, self-describing, component-prefixed tool names across the Bodai core fleet"
requirements:
  - id: REQ-MCPTD-001
    title: Every Bodai core MCP tool carries a non-empty, rubric-compliant description
    description: The four duplicated tools whose descriptions are empty (crackerjack search_code, pycharm_health, query_local_traces; session-buddy search_code) are given descriptions satisfying the 6-criterion rubric in docs/decisions/tool-description-rubric.md.
    implementation_repo: crackerjack
  - id: REQ-MCPTD-002
    title: Same-named tools document their parameter contract, including the auth parameters
    description: The channel-session tools accept different auth parameters on each server — user_id is the principal mahavishnu's RBAC gate authorizes against (caller-supplied; require_mcp_auth prefers the middleware's session context when it has one), token is the signed credential session-buddy pops and validates. Both are consumed by the tool decorators rather than the tool bodies, so each tool's docstring states which parameter is the auth parameter and which are query filters.
    implementation_repo: session-buddy
  - id: REQ-MCPTD-003
    title: query_local_traces exposes one parameter contract across the fleet
    description: akosha, crackerjack and mahavishnu expose query_local_traces with the same parameter names, requiredness and defaults.
    implementation_repo: akosha
  - id: REQ-MCPTD-004
    title: mcp-common exposes each health and baseline tool name exactly once
    description: mcp_common/baseline_tools.py and mcp_common/health/__init__.py overlap on get_liveness, get_readiness and health_check_all; the overlap is collapsed so no server can double-register a name.
    implementation_repo: mcp-common
  - id: REQ-MCPTD-005
    title: Mahavishnu sources its health tools from mcp-common instead of a vendored fork
    description: mahavishnu/mcp/tools/health_tools.py is a 1256-line divergence from mcp_common/health/__init__.py; the fork is retired and the shared implementation is mounted, with the deprecation shim parameterized rather than dropped.
    implementation_repo: mahavishnu
  - id: REQ-MCPTD-006
    title: Tools whose names collide across components carry a component-scoped name
    description: detect_anomalies, find_path and search_code are renamed to component-scoped names following the fleet's existing <component>_<tool> convention.
    implementation_repo: akosha
  - id: REQ-MCPTD-007
    title: A fleet-wide guard rejects duplicate names, empty descriptions and stale validator entries
    description: A script probes every live Bodai core server and fails when a bare tool name appears on two servers, a description is empty, or KNOWN_TOOLS names a tool no server serves.
  - id: REQ-MCPTD-008
    title: The fleet's markdown estate is checked against the tool surface its servers actually serve
    description: A script reads the fleet's markdown estate, resolves every mcp__<server>__<tool> reference against the named server's served surface (accepting the bare or the component-prefixed name), and reports the references that name a tool no server serves. The inventory it renders also states each server's discover_tools contract, so a contract divergence cannot go unnoticed.
    implementation_repo: mahavishnu
  - id: REQ-MCPTD-009
    title: Every Bodai server's live tool names carry the component prefix, except the shared-baseline set the convention exempts
    description: "Every served tool name starts with its component prefix. The exemption is the twelve shared-baseline names of docs/decisions/2026-11-08-mcp-tool-component-prefix-convention.md Rule 2 -- one implementation fanned out across servers, which must keep one name. Phase 6 (2026-12-18) prefixed oneiric's seven bare names and retired the transitional exemption, so no server serves a bare name outside the shared-baseline twelve. Measured on 2026-11-29 against tests/fixtures/mcp_surface/tools_list.json: 43 served-name occurrences fall in the shared set (akosha 10, crackerjack 10, mahavishnu 12, oneiric 0, session-buddy 11); the seven oneiric names measured bare then were prefixed in Phase 6 and are no longer exempt."
  - id: REQ-MCPTD-010
    title: KNOWN_TOOLS names only tools a live server serves, under their current names
    description: The allowlist the skill and agent estate cites names only tools a live server serves. An entry whose tool is not served is a reference to a tool that cannot be called, which is the failure the allowlist exists to prevent.
  - id: REQ-MCPTD-011
    title: The MCP surface guard fails when a live tool name lacks its component prefix
    description: The guard fails when a served tool name does not start with its component prefix, exempting only the twelve shared-baseline names. The oneiric transitional exemption was retired on 2026-12-18 when Phase 6 prefixed its seven bare names, so the exemption set is empty and any bare name outside the shared baseline fails the guard.
  - id: REQ-MCPTD-012
    title: The MCP tool-surface guard runs in the build, not only in a test
    description: The guard is invoked by Cracker's `mcp-surface-guard` fast hook and by the pre-push consolidation gate, in fixture mode against the checked-in snapshot, so a duplicate bare name fails the merge rather than waiting to be found by a reader.
    implementation_repo: crackerjack, mahavishnu
related_plans:
  - docs/decisions/2026-11-08-mcp-tool-component-prefix-convention.md
  - docs/decisions/2026-11-28-discover-tools-contract-divergence.md
  - docs/decisions/2026-11-28-mcp-run-tools-are-not-callable.md
  - docs/plans/2026-11-22-cross-repo-requirement-stamping.md
---

# MCP Tool Disambiguation — unique, self-describing tool names across the Bodai core fleet

## 1. Outcome

Every MCP tool exposed by a Bodai core server is distinguishable from its
same-named peers by **name alone**, carries a **description a model can route
on**, and shares **one parameter contract** with every server that exposes
the same name.

**Success signal:** the fleet-wide guard (`scripts/check_mcp_tool_surface.py`)
reports zero duplicate bare names, zero empty descriptions, and zero stale
`KNOWN_TOOLS` entries across the five live servers — and it fails when any
one of those regresses.

The guard will contribute acceptance-packet evidence: checked component
versions, active profile, exposed tool names, and the parameter-contract
verdict for the canonical Vishnu demos. A demo will not be accepted when its
profile exposes a tool surface different from the one the packet names.

## 2. Goals

1. Make each duplicated tool name unique across the fleet, without breaking
   the `mcp__<server>__<tool>` config-entry namespace that Claude Code
   depends on.
2. Give every duplicated tool a description a language model can route on,
   satisfying the canonical 6-criterion rubric.
3. Make same-named tools accept the same parameters, so a caller that learned
   one server's shape is not broken by the other.
4. Collapse the *implementation* duplication behind the duplicated names —
   one library, one registration, no vendored fork.
5. Install a guard so the next duplicate fails the build instead of waiting
   to be noticed.

## 3. Non-Goals

1. **Not** prefixing all 516 fleet tools with their component name. The
   `mcp__<server>__` prefix already namespaces the tool registry; a blanket
   prefix would yield `mcp__akosha__akosha_search_code_patterns`, touch
   103 `KNOWN_TOOLS` entries + 268 executable/config references + 525 doc
   mentions + 23 model-visible agent-frontmatter hints, and buy nothing.
2. **Not** renaming the 7 shared health/baseline names. They are one library
   correctly fanned out — see §5.2.
3. **Not** renaming `get_health`. Same-name-per-service self-health is a
   deliberate pattern; each server answers for itself.
4. **Not** introducing an MCP aggregator, proxy or gateway. Any single-endpoint
   gateway renames every tool (see the `mcp-tool-namespace-is-config-entry`
   memory) and adds a hop without reducing the tool count.
5. **Not** adding backwards-compatible aliases for renamed tools — see
   §4 Policy below.

## 4. Policy: No backwards compatibility / legacy support

Bodai is pre-1.0. Renames are **forward-only and clean**:

- A renamed tool keeps **no** deprecated alias, no dual registration, no
  deprecation window, no "old name" fallback branch.
- A removed parameter keeps **no** shadow parameter that silently no-ops.
- Callers — validators, agent frontmatter, skills, docs, tests — are updated
  in the same change that renames the tool.
- If a rename breaks a caller that cannot be updated in the same change, the
  rename is not ready to land; it does not get a compatibility shim.

## 5. Current Findings

All findings below were measured against the **live** servers on 2026-11-07
(`/tmp/mcp_tool_dupes/probe_tools.py` — a real MCP `initialize` +
`tools/list` handshake against each of the five running servers). The live
surface is the ground truth: several of these facts are invisible to a source
scan because the tools are registered dynamically.

### 5.1 The fleet surface

| Server | Port | Tools | In the shared-baseline set |
|---|---|---|---|
| session-buddy | 8678 | 226 | 11 |
| mahavishnu | 8680 | 180 | 12 |
| crackerjack | 8676 | 53 | 10 |
| akosha | 8682 | 39 | 10 |
| oneiric | 8681 | 18 | 0 |
| **Total** | | **516** | **43 occurrences; 12 distinct names** |

Measured 2026-11-29 against `tests/fixtures/mcp_surface/tools_list.json`.
The live probe reproduces the snapshot exactly — 5 servers, 485 distinct
names, all six checks clean. The twelve shared names are the
shared-baseline set the component-prefix convention exempts. Outside
that set, no server serves a bare name, except oneiric's seven (see
§5.12).

### 5.2 The names are already unique where uniqueness matters

The `mcp__<server>__<tool>` prefix is Claude Code's **config-entry
namespace** — derived from the MCP entry name, not from the tool name. So the
15 duplicated names are already 47 distinct registry entries. Verified on
four surfaces:

| Surface | Namespacing | Result |
|---|---|---|
| Claude Code tool registry | `mcp__<config-entry>__<tool>` | 47 distinct entries |
| `mahavishnu/core/skill_mcp_validator.py::KNOWN_TOOLS` | 121 entries, **121 namespaced, 0 bare** | no ambiguity |
| `.claude/agents/*.md` + `.claude/skills/*/SKILL.md` `Ecosystem:` frontmatter | 23 refs, **all namespaced** | no ambiguity |
| Live surface **within** each server | 0 duplicate registrations | no last-wins shadowing |

**There is no collision to fix.** The 15 names decompose into four classes
with very different costs, and only two of them are genuine defects.

### 5.3 Class A — one library, fanned out correctly (7 names × 4 servers)

`discover_tools`, `get_liveness`, `get_readiness`, `health_check_all`,
`health_check_service`, `wait_for_dependency`, `wait_for_all_dependencies`.

Akosha, Crackerjack and Session-Buddy mount mcp-common's health toolkit;
their descriptions and schemas are byte-identical. **The duplicate name is
the correct outcome of a shared library** — each server should answer "how
am I?" with an identically-shaped tool. Renaming these would break the
consistency that makes the toolkit reusable.

### 5.4 Class B — same-name-per-service self-health (2 names)

`get_health` (akosha, mahavishnu, session-buddy) and `pycharm_health`
(akosha, crackerjack, mahavishnu). Each returns **its own** server's
snapshot; `get_health` deliberately routes through the same builder as the
HTTP `GET /health` route, per `docs/decisions/mcp-backend-wiring-discipline.md`.
Correct by design.

### 5.5 Class C — genuine cross-server redundancy (3 names)

- `track_channel_session`, `get_channel_sessions` — mahavishnu's description
  reads *"Delegates to Session-Buddy's track_channel_session MCP tool."*
- `query_local_traces` — crackerjack and mahavishnu are contract-identical;
  akosha's is a divergent superset.

### 5.6 Class D — coincidental collisions, different functions (3 names)

| Name | Server A | Server B |
|---|---|---|
| `detect_anomalies` | akosha: system-metric z-scores (`metric_name` required) | session-buddy: skill-usage performance (`threshold`, `time_window_hours`) |
| `find_path` | akosha: KG shortest path (`source_id`/`target_id`/`max_hops`) | session-buddy: DuckPGQ SQL/PGQ (`from_entity`/`to_entity`/`max_depth`) |
| `search_code` | crackerjack: regex (`pattern`/`file_pattern`) | session-buddy: semantic (`query`/`project`/`limit`) |

These are the only three where the same name genuinely means two different
things.

### 5.7 The real defect: descriptions that are empty

Four duplicated tools expose **no description at all**:

| Server | Tool | Source |
|---|---|---|
| crackerjack | `search_code` | `crackerjack/mcp/tools/pycharm_tools.py:227` |
| crackerjack | `pycharm_health` | `crackerjack/mcp/tools/pycharm_tools.py:345` |
| crackerjack | `query_local_traces` | `crackerjack/mcp/tools/otel_tools.py:65` |
| session-buddy | `search_code` | `session_buddy/mcp/tools/memory/search_tools.py:1630` |

This is the one place where a duplicate name defeats routing outright: the
model has an empty string to disambiguate with, and crackerjack's `search_code`
(regex) is indistinguishable from session-buddy's `search_code` (semantic).

Note also that session-buddy has a **second** `search_code` definition at
`session_buddy/tools/search_tools.py:46` that is **not** the registered copy
— `session_buddy/mcp/tools/__init__.py:72` imports `register_search_tools`
from `.memory.search_tools`. This is the dual-track registration hazard; the
live copy is the one in `mcp/tools/memory/search_tools.py`.

### 5.8 The root cause behind the Class-A block: mcp-common double-registers

`mcp_common/baseline_tools.py` registers `discover_tools`, `get_liveness`,
`get_readiness`, `health_check_all`.
`mcp_common/health/__init__.py` registers `health_check_service`,
`health_check_all`, `wait_for_dependency`, `wait_for_all_dependencies`,
`get_liveness`, `get_readiness`.

**The two modules overlap on `get_liveness`, `get_readiness` and
`health_check_all`.** `baseline_tools.py:500` acknowledges it: *"the same
shape `mcp_common.health.register_health_tools` uses."*

Crackerjack mounts **only** health, deliberately — `crackerjack/mcp/server_core.py:381`:

> `bootstrap_baseline_tools(mcp)` is intentionally NOT called here: adding it
> would either double-register get_liveness/get_readiness/health_check_all
> (shadowing the more comprehensive health tools also registered by
> register_health_tools) or replace the custom crackerjack_discovery-backed
> discover_tools …

**Session-Buddy mounts both.** `session_buddy/mcp/tools/profiles.py` registers
`register_baseline_tools` (line 254) *and* `register_health_tools_sb`
(line 257). The live `tools/list` shows one copy of each name — the health
implementation wins, confirmed by the served description matching
`health/__init__.py` rather than `baseline_tools.py` — but the baseline
copies are registered and shadowed on every session-buddy start.

### 5.9 Mahavishnu's vendored fork

`mahavishnu/mcp/tools/health_tools.py` diverges from
`mcp_common/health/__init__.py` by **1256 diff lines**. It registers the 6
shared health tools **plus** 3 Mahavishnu-specific ones (`mcp_list_tools`,
`mcp_test_connection`, `mcp_get_metrics`).

It also drifts on the parameter contract: mahavishnu's `health_check_service`
takes **`service_name`**, while mcp-common's takes **`service_name_arg`**.

That odd name exists for a closure-shadowing reason, not a collision reason —
`mcp_common/health/__init__.py:552` declares
`register_health_tools(mcp, service_name="mcp-server", …)`, so the enclosing
`service_name` shadows the tool's own parameter and forces the rename. The
leak into a public tool schema is avoidable by renaming the outer parameter.

Mahavishnu's fork additionally carries a **deprecation shim** that
mcp-common's does not: `_warn_deprecated_tool("health_check_service", "health_check_all")`, resolved through `mahavishnu/mcp/tool_versions.py`,
per the deprecation plan in the fork's own module docstring (`health_check_service`,
`get_liveness` and `get_readiness` are slated for replacement by
`ecosystem_status`). **A de-vendor must carry this forward, not drop it.**

### 5.10 Two contract divergences found in Class C

> **Correction (2026-11-08).** An earlier draft of this section read the two
> channel-session tool *bodies* and concluded that `user_id` was a dead filter
> and `token` was vestigial. **Both conclusions were wrong**, and the plan
> originally scheduled their removal. The parameters are load-bearing — they
> are consumed by the *decorators*, not by the tool bodies:
>
> - Mahavishnu's `track_channel_session` and `get_channel_sessions` accept
>   `user_id`, which `require_mcp_auth` reads as the **authenticated
>   principal**. `mahavishnu/mcp/auth.py:183` resolves it from FastMCP
>   Context state first, then falls back to `kwargs.get("user_id")`.
>   Removing the parameter makes every call fail closed with
>   "Authentication required: user_id parameter missing".
> - Session-Buddy's `get_channel_sessions` accepts `token`, which
>   `require_auth` **pops from the call kwargs** and validates as a signed
>   credential (`session_buddy/mcp/auth.py:97-106`) before injecting the
>   caller's `user_id` into the wrapped function. It is the credential.
>
> Neither is a filter, so neither silently returns unfiltered results. The
> genuine divergence is that the two servers use **different auth contracts
> for the same tool names** — mahavishnu takes a principal *name*,
> session-buddy takes a signed *token*. That is an auth-model difference, not
> a naming bug; it is recorded as a follow-up (§12) rather than "fixed" here.
> The lesson generalises: **read the decorator before concluding a parameter
> is unused.**

**The `query_local_traces` divergence is real.** Four implementations of the
same tool name carry four different parameter contracts (akosha, crackerjack,
mahavishnu, session-buddy). Unlike the channel-session parameters, nothing
consumes these — they are plain query filters — so this one *is* unified in
Phase 1.

> **Correction (2026-11-08, post-merge).** Only **three** of the four are in
> a live surface. Session-buddy's `register_otel_trace_tools` is exported and
> unit-tested but never called from `session_buddy/server_optimized.py`, so
> `mcp__session-buddy__query_local_traces` has never existed — confirmed
> against the pre-merge inventory *and* the live `tools/list`. The divergence
> is therefore real in the source and latent in the served surface. Phase 1
> unified all four implementations; wiring session-buddy's is deliberately
> **not** done here — it adds a tool to a 225-tool live server, which is a
> surface change that wants its own review, not a side effect of a
> contract-alignment phase. Tracked in §12.

### 5.11 Stale references found en route (adjacent, not naming)

Eleven `KNOWN_TOOLS` entries and four agent-frontmatter references name tools
no live server serves:

| Stale reference | Live equivalent |
|---|---|
| `mcp__crackerjack__crackerjack_run` | *not renameable* — see the correction below |
| `mcp__mahavishnu__pool_execute` | `mcp__mahavishnu__mahavishnu_pool_route_execute` — the stale reference drops the `mahavishnu_` component prefix |
| `mcp__mahavishnu__plan_list` | `mcp__mahavishnu__mahavishnu_plan_list` — the stale reference drops the `mahavishnu_` component prefix |
| `mcp__mermaid__generate_mermaid_diagram` | *server not configured* |

**Correction (2026-11-29).** Two of the four rows were wrong about the
*mahavishnu* entries, and in the same way: the live equivalent was written
without the `mahavishnu_` component prefix that mahavishnu's own served
names carry. Verified against the 180 served names in
`mahavishnu/mcp/tool_versions.py`:

- `mahavishnu_pool_route_execute` is served
  (`mahavishnu/mcp/tool_versions.py:199`); `mahavishnu_pool_execute` is
  not. The row's *mapping* was right, its *spelling* was not — the
  served MCP name is `mcp__mahavishnu__mahavishnu_pool_route_execute`.
- `mahavishnu_plan_list` **is served** — registered at
  `mahavishnu/mcp/tools/plan_tools.py:200` and present at
  `mahavishnu/mcp/tool_versions.py:224`. The row previously read *no
  such tool*, which was false: the tool exists, and the stale reference
  `mcp__mahavishnu__plan_list` drops the same `mahavishnu_` prefix. The
  live equivalent is `mcp__mahavishnu__mahavishnu_plan_list`.
  `mahavishnu/core/skill_mcp_validator.py:141` already lists the
  prefixed spelling, so `KNOWN_TOOLS` was never the offender here.

The `crackerjack_run` and `mermaid` rows are unchanged: the first is
resolved in the 2026-11-28 correction below, the second names a server
this deployment does not configure.

*Caveat: crackerjack may run a narrower tool profile in some deployments, so
`crackerjack_run` may be profile-gated rather than removed. REQ-MCPTD-007's
guard must distinguish "profile-gated" from "gone" before anything is
renamed — the first is expected, the second is a stale reference.*

**Correction (2026-11-28).** The distinction is resolved: `crackerjack_run`
is **gone**, not profile-gated. It is absent from the live `tools/list`
(crackerjack serves 53 tools) and from the checked-in surface snapshot.

The table's first row named `crackerjack_run_stage` as the live equivalent.
That is wrong, and the error would have been worse than the stale reference:
`crackerjack_run_stage` returns a literal
`{"error": "Workflow orchestration removed in Phase 2 ...", "success": false}`
without running a stage, and reports `isError: false`, so a caller reading
only the MCP envelope sees a successful call carrying a failure. The other
candidate, `crackerjack_execute`, returns a `job_id` that
`crackerjack_get_job_progress` immediately rejects as `Job not found`.

Neither is a rename target. Prose that ran the gates now names the CLI —
`crackerjack run -v -t` — which is what the merge gate already invokes
(`CRACKERJACK_INVOCATION` in `mahavishnu/core/merge_to_main.py`). The
mermaid row resolves the same way: the server was uninstalled on
2026-09-09, so mermaid work validates with `crackerjack docs check-mermaid`
and renders only when a Chromium runtime is present.

Recorded in `docs/decisions/2026-11-28-mcp-run-tools-are-not-callable.md`.

### 5.12 Oneiric serves 7 bare names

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

### 5.13 This is not a theoretical risk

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

## 6. Requirements

See the frontmatter `requirements:` block. Summary:

| ID | Title | Primary repo |
|---|---|---|
| REQ-MCPTD-001 | Every Bodai core MCP tool carries a non-empty, rubric-compliant description | crackerjack |
| REQ-MCPTD-002 | Same-named tools document their parameter contract, including the auth parameters | session-buddy |
| REQ-MCPTD-003 | `query_local_traces` exposes one parameter contract across the fleet | akosha |
| REQ-MCPTD-004 | mcp-common exposes each health and baseline tool name exactly once | mcp-common |
| REQ-MCPTD-005 | Mahavishnu sources its health tools from mcp-common instead of a vendored fork | mahavishnu |
| REQ-MCPTD-006 | Tools whose names collide across components carry a component-scoped name | akosha |
| REQ-MCPTD-007 | A fleet-wide guard rejects duplicate names, empty descriptions and stale validator entries | mahavishnu |
| REQ-MCPTD-008 | The fleet's markdown estate is checked against the tool surface its servers actually serve | mahavishnu |
| REQ-MCPTD-009 | Every Bodai server's live tool names carry the component prefix, except the shared-baseline set the convention exempts | mahavishnu |
| REQ-MCPTD-010 | `KNOWN_TOOLS` names only tools a live server serves, under their current names | mahavishnu |
| REQ-MCPTD-011 | The MCP surface guard fails when a live tool name lacks its component prefix | mahavishnu |

## 7. Implementation Phases

Phases are ordered by value-per-line and by dependency: P0 and P1 are
independent and land first; P2 is the architectural change; P3 is the
user-visible rename and lands last, once the contracts behind it are stable;
P4 is the guard that keeps all four from regressing.

### Phase 0: Descriptions on the four blind-spot tools

**Goal:** every duplicated tool carries a description a model can route on.

**Status:** shipped. The four blank-description tools now carry rubric-compliant
docstrings naming the negative case — `crackerjack/mcp/tools/pycharm_tools.py`,
`crackerjack/mcp/tools/otel_tools.py`,
`session-buddy/session_buddy/memory/search_tools.py`,
`akosha/akosha/mcp/tools/pycharm_tools.py`.

**Tasks:**

1. Rewrite the descriptions of `crackerjack/mcp/tools/pycharm_tools.py:227`
   (`search_code`), `:345` (`pycharm_health`) and
   `crackerjack/mcp/tools/otel_tools.py:65` (`query_local_traces`) against the
   6-criterion rubric in `docs/decisions/tool-description-rubric.md`.
2. Rewrite the description of
   `session_buddy/mcp/tools/memory/search_tools.py:1630` (`search_code`).
3. Each description must state the **negative case** — for crackerjack's
   `search_code`, explicitly say semantic search lives on session-buddy; for
   session-buddy's, say regex search lives on crackerjack.
4. Confirm the *registered* session-buddy copy is
   `mcp/tools/memory/search_tools.py` and that
   `session_buddy/tools/search_tools.py:46` is not registered. If the second
   copy is reachable, delete it — it is a shadow, and per the dual-track
   memory its unit test proves nothing about the served surface.
5. Apply the same rubric to the four thin mahavishnu descriptions
   (`get_liveness`, `get_readiness`, `health_check_service`, `health_check_all`)
   while that file is open for Phase 2.

#### Integration Contract

- **Triggered from**: `mahavishnu mcp start` / `crackerjack mcp start` /
  session-buddy's `server_optimized.build_live_server()` — each server's
  tool-registration path; the descriptions reach the model through the
  `tools/list` `description` field.
- **Returns to / updates**: the `tools/list` payload served on ports
  8676 / 8678 / 8680. No persisted state.
- **Demonstrable by**: `scripts/check_mcp_tool_surface.py --describe` shows
  a non-empty description for all four tools; a `tools/list` probe against
  8676 returns a non-empty `description` for `search_code`.
- **Rollback signal**: the guard reports a description *length* drop below
  the floor for any tool whose description was non-empty before this phase.
- **Fulfils**: `REQ-MCPTD-001`.
- **Observability added**: the guard's `empty_descriptions` count is emitted
  as a CI-visible non-zero exit; per-tool description length is printed in
  `--describe` mode.

### Phase 1: Unify the parameter contracts

**Goal:** the same tool name accepts the same parameters on every server that
exposes it.

**Status:** shipped. `query_local_traces` carries one contract across the four
servers that serve it; the channel-session auth divergence is documented
rather than unified (`REQ-MCPTD-002`).

**Tasks:**

1. **Keep the channel-session auth parameters; document them instead.**
   `user_id` on mahavishnu's proxies is the principal the RBAC gate
   authorizes against (caller-supplied; see
   `docs/decisions/2026-10-29-learning-pipeline-tools-authz-block.md`) — read by
   `require_mcp_auth`; `token` on session-buddy's tool is the signed
   credential `require_auth` pops and validates (§5.10). Both are consumed
   by the decorators, so the tool bodies never see them. Update each
   tool's docstring to say so, so a caller does not read `user_id` as a
   query filter.

2. **Unify `query_local_traces`.** Four implementations of the name carry
   four different contracts; three of them are in a live surface (see the
   correction in §5.10). The fleet-wide contract is akosha's richer set,
   with `task_class` promoted to required:

   ```python
   query_local_traces(
       task_class: str,
       system_id: str | None = None,
       start_time: str | None = None,   # ISO8601, absolute
       end_time: str | None = None,     # ISO8601, absolute
       limit: int = 100,
       dry_run: bool = False,
   ) -> list[dict]
   ```

   `time_range_minutes` is **removed** from the tool contract rather than
   kept alongside the absolute window — two window conventions on one tool
   is the dual-API smell §4 Policy rejects. The relative window survives
   where it belongs, in the *client helpers*
   (`mahavishnu/mcp/bodai_component_client.py:114` and
   `akosha/mcp/client.py:58`), which convert it to an absolute window on the
   wire. Update `akosha/mcp/tools/otel_tools.py:31`,
   `crackerjack/mcp/tools/otel_tools.py:65`,
   `mahavishnu/mcp/tools/otel_tools.py:257` and
   `session_buddy/mcp/tools/memory/otel_trace_tools.py:78` together.

3. **`dry_run` is a shape switch, not a scope switch.** It returns the raw
   stored metadata instead of the full record and clamps `limit` — it does
   **not** disable the `system_id` / `task_class` filters. Akosha's
   pre-existing `dry_run` *did* disable them, and aligning the fleet
   propagated that escape hatch to three more servers; a caller-supplied
   flag that switches off scoping is a real weakness on a tool that carries
   no authentication of its own. Rows outside a filter are reachable by
   omitting `system_id`, which is the documented all-systems query.

4. Confirm no caller is left on the old shape. The Akosha fitness analyzer
   does **not** poll this tool — it reads the local `spans_substrate` table
   (`akosha/processing/fitness_analyzer.py:160`), and its
   `akosha/mcp/client.py` helper has no importers. The two helpers that do
   exist (`akosha/mcp/client.py:59` and
   `mahavishnu/mcp/bodai_component_client.py:115`) are the conversion
   points, so the grep is over their *callers*, not over the fitness
   analyzer.

#### Integration Contract

- **Triggered from**: `mcp__akosha__query_local_traces` /
  `mcp__crackerjack__query_local_traces` /
  `mcp__mahavishnu__query_local_traces` (and its siblings on akosha,
  crackerjack and session-buddy);
  `mcp__mahavishnu__track_channel_session` /
  `mcp__mahavishnu__get_channel_sessions` (called by mahavishnu's
  `BodaiComponentMCPClient.call_tool` against session-buddy at
  `mahavishnu/mcp/bodai_component_client.py:99`).
- **Returns to / updates**: each server's OTel trace store; the
  channel-session store behind session-buddy's `_ChannelSessionStore`.
- **Demonstrable by**: `pytest tests/unit/test_channel_tracking_tools.py`
  in session-buddy still passes with `token` present; a mahavishnu
  `get_channel_sessions` call with a `sender_id` returns only that sender's
  sessions; the fleet guard reports one `query_local_traces` schema across
  the servers that expose it.
- **Rollback signal**: a caller of either client helper starts receiving an
  "unexpected keyword argument" from the server — that is the wire contract
  breaking in the superset direction. (There is no live consumer to watch,
  so the tripwire is the error, not a trace count.)
- **Fulfils**: `REQ-MCPTD-002`, `REQ-MCPTD-003`.
- **Observability added**: the guard records a per-tool parameter signature
  hash; a change to a shared tool's signature is visible in the guard's diff
  output rather than in a production trace-count change.

### Phase 2: One registration per name, one implementation behind it

**Goal:** mcp-common exposes each health/baseline tool name exactly once, and
mahavishnu stops carrying a fork.

**Status:** tasks 1–5 shipped. Task 6 (the `discover_tools` convergence) is
**superseded** and deferred, not delivered by this plan:
`docs/decisions/2026-11-28-discover-tools-contract-divergence.md`
(2026-11-28) now governs it — the envelope is the target contract and
`mcp_common.baseline_tools.register_baseline_tools` is the single
implementation; the migration crosses four repos and the mcp-common version
bump is the operator's. `REQ-MCPTD-004` is stamped in mcp-common (commit
`9275ddc`, 2026-12-23) and `REQ-MCPTD-006` is stamped in akosha (commit
`9307c8d`, 2026-12-23) — see Phase 7.

> **Phase 2 has shipped (verified 2026-11-22).** Every task below is done in
> the tree; this plan still read as if none of it had shipped. Measured:
>
> | Task | State | Evidence |
> |---|---|---|
> | 1 — collapse the mcp-common overlap | **done** | `mcp_common/baseline_tools.py` no longer defines `get_liveness`, `get_readiness` or `health_check_all` — only `discover_tools_handler` (`:222`) remains |
> | 2 — un-shadow the `service_name` parameter | **done** | `register_health_tools` at `mcp_common/health/__init__.py:670` takes `server_name` |
> | 3 — parameterize the deprecation shim | **done** | `mcp_common/health/__init__.py:676` takes `deprecated_tools: Mapping[str, str] | None = None` |
> | 4 — de-vendor mahavishnu | **done** | `mahavishnu/mcp/tools/health_tools.py:49-50` imports `register_health_tools` from `mcp_common.health` |
> | 5 — stop session-buddy double-registering | **done** | `session_buddy/mcp/tools/__init__.py:9` imports the shared `register_health_tools`; no fork |
> | 6 — reconcile `discover_tools` | **superseded** (2026-11-28) | The instruction below was reversed by `docs/decisions/2026-11-28-discover-tools-contract-divergence.md`, the newer governing decision: the **envelope** is the target contract and `mcp_common.baseline_tools.register_baseline_tools` is the single implementation. **Not implemented** — mahavishnu still serves its inline copy (`rg 'register_baseline_tools' mahavishnu/` → 0); the migration crosses four repositories and mcp-common's version bump is the operator's. |
>
> **What this means for the plan:** Phase 2's requirements
> (`REQ-MCPTD-004`, `REQ-MCPTD-005`) are satisfied by the tree and stamped:
> `REQ-MCPTD-005` in mahavishnu, and `REQ-MCPTD-004` in mcp-common (commit
> `9275ddc`, 2026-12-23 — see Phase 7). Task 6 remains **deferred** to
> `docs/decisions/2026-11-28-discover-tools-contract-divergence.md`, not
> delivered by this plan.

**Tasks:**

1. **Collapse the mcp-common overlap.** `mcp_common/baseline_tools.py` drops
   `get_liveness`, `get_readiness` and `health_check_all` — `health/__init__.py`
   owns them, and crackerjack's own comment establishes the health versions
   as the more comprehensive ones. `baseline_tools.py` keeps `discover_tools`,
   which is the part that carries per-tool `group` metadata.
   *Alternative (reject):* drop them from `health/` instead — rejected because
   three of four servers already mount `health/` for `health_check_service`,
   `wait_for_dependency` and `wait_for_all_dependencies`, so that path would
   have to grow.

2. **Un-shadow the `service_name` parameter.** Rename the outer parameter of
   `register_health_tools` (`mcp_common/health/__init__.py:670`) from
   `service_name` to `server_name`, so the tool's own parameter becomes
   `service_name` and the public schema stops leaking `service_name_arg`.
   Update the three callers: `akosha/mcp/tools/__init__.py`,
   `crackerjack/mcp/tools/health_tools_wrapper.py:60`, and session-buddy's
   health registration.

   > **Shipped upstream (verified 2026-11-22).** `mcp-common`'s
   > `register_health_tools` already takes `server_name` (line 672) and
   > `deprecated_tools` (line 676). Task 3 has landed too. The citation
   > above was stale — it said line 552.

3. **Parameterize the deprecation shim.** Add an optional
   `deprecated_tools: Mapping[str, str] | None = None` argument to
   `register_health_tools`, mapping tool name → replacement name. Mahavishnu
   passes its `health_check_service` → `health_check_all` map. The warning is
   emitted only for names present in the map, so the other three servers stay
   warning-free.

4. **De-vendor mahavishnu.** Replace `mahavishnu/mcp/tools/health_tools.py`
   with a thin module that mounts `mcp_common.health.register_health_tools`
   with mahavishnu's dependency map and deprecation map, and keeps the three
   Mahavishnu-specific tools (`mcp_list_tools`, `mcp_test_connection`,
   `mcp_get_metrics`) — either in the same file or split into
   `mahavishnu/mcp/tools/connection_tools.py`. Register the new module in
   **all four** tables mahavishnu requires
   (`REGISTRATION_MAP`, `MAHAVISHNU_MANDATORY_GROUPS`, `PROFILE_REGISTRATIONS`,
   `_OPTIONAL_TOOL_BLOCKS`) — per the four-table drift memory, missing the
   fourth changes nothing on the live server.

5. **Stop session-buddy double-registering.** With baseline dropping the
   health trio, session-buddy's `register_baseline_tools` mount no longer
   overlaps `register_health_tools_sb`. Verify the served `get_liveness`
   description still comes from `health/__init__.py`.

6. **Reconcile `discover_tools`.** Mahavishnu's own `discover_tools`
   (`mahavishnu/mcp/server_core.py:1656`, params `capability` + `query`)
   differs from mcp-common's baseline `discover_tools` (param `query`).

   > **Superseded 2026-11-28.** The original instruction — "keep
   > mahavishnu's own; it is the richer contract and is referenced by agent
   > frontmatter. Do not fold it into the baseline" — was **reversed** by
   > `docs/decisions/2026-11-28-discover-tools-contract-divergence.md`,
   > which is the newer and governing decision: the **envelope** is the
   > target contract, `mcp_common.baseline_tools.register_baseline_tools`
   > is the single implementation, and a server that needs
   > `routable_workers` extends the library rather than replacing it.
   >
   > The migration is **pending, not done**: `rg 'register_baseline_tools' mahavishnu/'` returns 0, so mahavishnu still serves its inline copy.
   > It crosses four repositories and mcp-common's version bump is the
   > operator's, so it is tracked as deferred work against the decision —
   > not as a completed phase task.

#### Integration Contract

- **Triggered from**: each server's `build_live_server()` / tool-registration
  path — `mcp_common.server.launch` calls the `build_server` hook that
  session-buddy's `server_optimized.py` implements; mahavishnu's path is
  `lifecycle.py` → `register_profile_tools` → `_register_optional_tools` →
  `_OPTIONAL_TOOL_BLOCKS`.
- **Returns to / updates**: the registered tool surface on ports
  8676 / 8678 / 8680 / 8682. Specifically, `health_check_service`'s published
  input schema changes from `service_name_arg` to `service_name` on akosha,
  crackerjack and session-buddy.
- **Demonstrable by**: `mahavishnu mcp start --background && mahavishnu mcp call discover_tools '{}' | jq '.loaded_tools | length'` shows the expected count
  change (mahavishnu loses no tool — the fork and the shared implementation
  register the same 6 names); the fleet guard reports **one** implementation
  per health tool name and zero cross-module overlap.
- **Rollback signal**: any server's `tools/list` count drops by more than
  the expected delta, or `health_check_service` fails with "missing required
  parameter `service_name_arg`" — the latter means a caller was not updated
  in the same change.
- **Fulfils**: `REQ-MCPTD-004`, `REQ-MCPTD-005`.
- **Observability added**: the fleet guard reports, per shared tool name, the
  set of servers exposing it and the count of distinct implementations
  behind it. A count above 1 is a regression.

### Phase 3: Rename the three coincidental collisions

**Goal:** the three names that mean two different things become
component-scoped.

**Status:** shipped. `akosha_detect_anomalies`, `akosha_find_path`,
`crackerjack_search_code`, `session_buddy_detect_anomalies`,
`session_buddy_find_path` and `session_buddy_search_code` all exist.
`REQ-MCPTD-006` is stamped in akosha (commit `9307c8d`, 2026-12-23) — see
Phase 7.

**Renames** (following the fleet's existing `<component>_<tool>` convention —
mahavishnu already ships `mahavishnu_get_agent`, `mahavishnu_kv_get`,
`mahavishnu_list_events`; session-buddy ships `session_buddy_get_skill`,
`session_buddy_list_agents`; crackerjack ships `crackerjack_analyze`,
`crackerjack_run_stage`):

| Current | Renamed to |
|---|---|
| `mcp__akosha__detect_anomalies` | `mcp__akosha__akosha_detect_anomalies` |
| `mcp__session-buddy__detect_anomalies` | `mcp__session-buddy__session_buddy_detect_anomalies` |
| `mcp__akosha__find_path` | `mcp__akosha__akosha_find_path` |
| `mcp__session-buddy__find_path` | `mcp__session-buddy__session_buddy_find_path` |
| `mcp__crackerjack__search_code` | `mcp__crackerjack__crackerjack_search_code` |
| `mcp__session-buddy__search_code` | `mcp__session-buddy__session_buddy_search_code` |

**Tasks:**

1. Rename in each repo's registration site and its function definition.
2. Update every caller in the same change:
   - `KNOWN_TOOLS` in `mahavishnu/core/skill_mcp_validator.py`
     (`mcp__akosha__detect_anomalies`, `mcp__akosha__find_path` and
     `mcp__crackerjack__search_code` are present; the three session-buddy
     names are not — add them while renaming so the validator covers the
     whole fleet).
   - Agent frontmatter `Ecosystem:` lines — `mcp__akosha__detect_anomalies`
     appears in 2 files; `find_path` and `search_code` appear in none, but
     re-grep after the rename rather than trusting this count.
   - All `docs/` references and the skill catalog.
3. Grep the whole ecosystem for the bare names, not just the namespaced
   form — a bare `search_code` in a doc or an agent body is now ambiguous.
4. Add the renamed session-buddy tools to `KNOWN_TOOLS` (they are absent
   today — see §5.11).

**Why the component prefix and not a semantic rename:** a semantic rename
(`find_graph_path` vs `find_entity_path`) is arguably more descriptive, but
it would not satisfy the Claude Code TUI picker, which prefix-matches on the
tool's registered name — the gap the `akosha-tool-naming-gap` memory records.
The component prefix is the convention three of four components already
follow, so it adds no new vocabulary. The semantic distinction (system
metrics vs skill usage; KG vs DuckPGQ; regex vs semantic) belongs in the
**description**, which Phase 0 already writes.

**Resolved (2026-11-08).** The operator chose the **component-prefix** form
and extended the convention to **every Bodai-maintained repo**, not just the
three that already follow it. The canonical rule is recorded in
`docs/decisions/2026-11-08-mcp-tool-component-prefix-convention.md`.

Consequences for this plan:

- Akosha's remaining 37 bare tools become in scope for a fleet-wide sweep,
  tracked as Phase 5 (§7) and as a follow-up in §12.
- The rename table above is the **first tranche**: the three coincidental
  collisions, renamed to `akosha_*` / `session_buddy_*` / `crackerjack_*`.
- Every later tranche follows the same rule, so the fleet converges on one
  convention rather than two.

Akosha's internal inconsistency during the transition (prefixed
`akosha_find_path` alongside bare `search_code_patterns`) is temporary and
resolves when Phase 5 lands.

#### Integration Contract

- **Triggered from**: model tool selection — the renamed names appear in the
  `tools/list` payload on ports 8676 / 8678 / 8682.
- **Returns to / updates**: `KNOWN_TOOLS` (103 → 106 entries), agent
  frontmatter, the skill catalog, and every doc reference.
- **Demonstrable by**: the fleet guard reports zero duplicate bare names
  across the five servers; `mcp__akosha__akosha_find_path` and
  `mcp__session-buddy__session_buddy_find_path` both appear in their
  servers' `tools/list` and the old names appear in neither.
- **Rollback signal**: the guard reports a *new* duplicate, or an agent
  frontmatter reference resolves to a tool absent from `tools/list` — the
  latter means a model-visible routing hint was left dangling, which breaks
  agent selection rather than a build.
- **Fulfils**: `REQ-MCPTD-006`.
- **Observability added**: the guard's `duplicate_names` list is empty and is
  asserted in CI.

### Phase 4: The fleet-wide guard

**Goal:** the next duplicate fails the build instead of waiting to be found.

**Status:** shipped. The script exists and has grown to six checks,
`tests/unit/test_mcp_tool_surface.py` runs the analysis over a checked-in
snapshot, and **task 3 landed on 2026-11-29**: the guard is now invoked by
Cracker's `mcp-surface-guard` fast hook (so `crackerjack run -v -f` fails
on a violation) and by the pre-push consolidation gate's stage 4.5 (so
nothing reaches `origin/main` with a broken surface).

**Tasks:**

1. Add `scripts/check_mcp_tool_surface.py` to mahavishnu. It performs the
   same MCP `initialize` + `tools/list` handshake used to produce §5.1
   against the five core servers (the `SERVER_URLS` map in the script
   itself — it does not read `settings/repos.yaml`; that is a live
   divergence between this plan and the shipped guard, recorded in
   §11), and asserts:

   1. **no duplicate bare name** across servers, except the documented
      shared-library set (§5.3), which is asserted as an explicit allowlist;

   2. **no empty description** on any tool;

   3. **every `KNOWN_TOOLS` entry is served** by some live server — this is
      `check_known_tools_served` (`REQ-MCPTD-007`) — and **every live
      served name carries its component prefix** except the shared-baseline
      set and the named transitional exemptions — this is
      `check_name_prefix` (`REQ-MCPTD-009`, `REQ-MCPTD-011`).

      *Two divergences between this plan and the shipped guard, both
      recorded rather than papered over:* the shipped
      `check_known_tools_served` **skips** any `KNOWN_TOOLS` entry whose
      named server is absent from the snapshot, rather than reporting it —
      so the §5.11 caveat about profile-gated tools is **not** implemented
      and the requirement text is narrower than this plan originally
      claimed; and `check_name_prefix` exempted oneiric's seven bare names
      as a named transitional entry, which was itself reported as a finding
      once no server served it any more — removed on 2026-12-18 when Phase 6
      prefixed those names, leaving only the shared-baseline twelve exempt.

   4. **every same-named tool shares one parameter signature**, with an
      allowlist for the intentional per-service `get_health` / `pycharm_health`
      differences.

2. Add a test that runs the guard's pure analysis (no network) over a
   checked-in fixture of the five `tools/list` responses, so CI catches a
   duplicate even when the servers are down.

3. Wire the guard into Crackerjack's quality hooks
   (`crackerjack run -v -f`) as a fast check, and into the pre-push
   consolidation gate as a blocking stage.

   **Which mode belongs in which tier.** The guard has two modes, and
   they have different cost profiles. `--fixture` analyses the
   checked-in snapshot and measures **0.44 s** (0.24 s user) — stdlib
   only, no network, deterministic, non-zero exit on a violation. That
   is fast-hook grade, and the closest builtin analogue is
   `check-local-links`: also a local, file-based check that fails the
   build. `--live` probes the five fleet servers over MCP HTTP; it
   needs the fleet up, it is slow when they are down, and its result
   varies with fleet state — so it is **not** fast-hook material. It
   belongs in a slow stage, or in the CI job that *regenerates* the
   snapshot the fast hook then reads.

   **The caveat that decides the design.** A fast hook running only
   `--fixture` checks a snapshot, so it is only as fresh as the
   snapshot. Today they agree exactly — the snapshot of 2026-11-28 and
   the live probe both report 5 servers, 516 served names, 485 distinct
   names, all six checks clean — but keeping them in step needs the
   slow job that regenerates it.

   **Fleet-generic, or Bodai-specific?** The six checks are universal
   MCP hygiene; none of them is Bodai-specific. The *harness* is: the
   script's `SERVER_URLS` hard-codes the five Bodai endpoints, and
   check 3 compares against **mahavishnu's own `TOOL_VERSIONS`
   registry**. A fleet-wide version therefore belongs in **mcp-common**
   (which owns the MCP server base and the registry conventions), with
   the server list and the registry supplied as config. As it stands
   the script lives here because this repo owns the registry it checks.

   **What shipped on 2026-11-29 (REQ-MCPTD-012).** The split the
   section above describes is now a real one, in code:

   - `crackerjack/tools/mcp_surface_guard.py` — the *generic* half. It
     looks for the repository's own `scripts/check_mcp_tool_surface.py`
     and `tests/fixtures/mcp_surface/tools_list.json`, runs the guard in
     fixture mode, and propagates its verdict. It is registered as the
     `mcp-surface-guard` fast hook, so it runs in `crackerjack run -v -f`. A repository that ships no guard is skipped quietly; a
     repository that ships one which then *dies* is a failure, because
     the build expects a verdict.
   - `mahavishnu/core/merge_to_main.py` — the *specific* half, at the
     pre-push consolidation gate (stage 4.5). It runs the same script in
     the same mode and holds the push back, recording the offending
     tool names in the dev-log entry and the sticky-failure marker.

   The two are not redundant. The fast hook lives in stage 3 and is
   skipped when the operator passes `--no-crackerjack`; the gate check
   lives in stage 4.5 and runs independently of that flag. A repository
   that wants the check gets it from the generic half; this repo also
   gets it from the push gate.

   **Still open.** The *analysis* is still this repo's: the server list
   and the registry it checks are Bodai's, so the script stays here
   until a fleet-wide version lands in mcp-common with the server list
   and the registry supplied as config.

#### Integration Contract

- **Triggered from**: `crackerjack run -v -f` (fast hooks) and the
  pre-push consolidation gate stage 4.5.
- **Returns to / updates**: a non-zero exit and a per-violation report on
  stdout; CI status.
- **Demonstrable by**: `python scripts/check_mcp_tool_surface.py` exits 0 on
  the current fleet; introducing a deliberately duplicated tool name in the
  fixture makes it exit 1 with the offending name listed.
- **Rollback signal**: the guard fails on a **live** fleet whose servers are
  simply down — the fixture-backed test is the authority in that case, and
  the live mode should skip (not fail) when a server is unreachable.
- **Fulfils**: `REQ-MCPTD-007`, `REQ-MCPTD-011`, `REQ-MCPTD-012`.
- **Observability added**: guard violations are logged with a
  `mcp_tool_surface_violations` counter, so a rise is visible without
  reading CI output.

#### What the gate adds (task 3, shipped 2026-11-29)

- **Triggered from**: `crackerjack run -v -f` — the `mcp-surface-guard`
  fast hook (`crackerjack/tools/mcp_surface_guard.py`) — and the pre-push
  consolidation gate stage 4.5
  (`mahavishnu/core/merge_to_main.py:_check_mcp_tool_surface`).
- **Returns to / updates**: a non-zero exit and a per-violation report on
  stdout; CI status; and, at the gate, a held-back push whose dev-log
  entry and sticky-failure marker name the offending tools.
- **Demonstrable by**: `python -m crackerjack.tools.mcp_surface_guard --repo-root .` exits 0 against this repository's snapshot and exits 1
  when the snapshot carries a duplicated bare name; the gate's
  `_check_mcp_tool_surface` returns the offending names as failure
  reasons.
- **Rollback signal**: a push held back with `MCP tool-surface:` in the
  dev-log entry — the named tool is the one to fix.
- **Observability added**: the guard prints one line per failing check
  with the offending names under it, on stdout, so the report is the CI
  log. The `mcp_tool_surface_violations` counter named above is **not
  implemented** — the guard is deliberately stdlib-only, which is what
  makes it fast-hook grade and deterministic, so a metric would have to be
  emitted by the hook wrapper rather than the guard. Tracked as a
  follow-up rather than silently promised here.
- **Trust boundary**: the hook executes only *committed* code and reads
  only *committed* data. Both the guard script and the snapshot must be
  in the repository's index, must be regular files rather than symlinks,
  and the bytes on disk must be the bytes HEAD holds — a file that was
  staged and then edited again does not qualify. A file dropped into a
  working tree is never executed by the gate.
- **The judge is not editable by the judged**: at the push gate, the
  authority is the tip of the protected branch *as it stood before this
  branch's work landed on it*, captured by the pipeline before stage 4
  moves anything. The guard that runs must be byte-identical to the one
  that authority holds; a branch that removed or rewrote it is reported
  and held back rather than obeyed. The snapshot is the exception: it is
  the *subject* under test, so it may differ — that is how a new tool
  reaches the check — but it must still be a regular committed file
  whose bytes on disk are the bytes HEAD holds.
- **Fail closed, including on git's own failures**: "the protected
  branch never carried a guard" is the one case that skips, because
  there is then nothing to judge by. An authority that does not resolve,
  a guard that cannot be read, and a snapshot that is not a regular
  committed file are all reported, and the push is held back — a gate
  that quietly passes when its check cannot run is not a gate.
- **What the guard reads is the branch's own**: it consults
  `TOOL_VERSIONS` and `KNOWN_TOOLS` from the branch under review, and
  that is deliberate. The check is about *this branch's* surface, and a
  branch that renames a tool necessarily renames it in the registry too;
  pinning the registry to the protected branch would fail every
  legitimate rename. What the gate catches is the accidental regression
  — a duplicate bare name, an empty description, a snapshot that
  disagrees with the registry. What it cannot catch is a branch that
  edits the snapshot and the registry together; for that, the live mode
  and the review stage are the boundary, not this gate.
- **Fail closed**: at the push gate, a branch that *removed* the guard
  (the merge-base with the base branch still has it) is reported and the
  push is held back. A branch that predates the guard — the merge-base
  lacks it too — is skipped, because nothing was deleted. The rule
  exists because a gate that quietly passes when its check is missing is
  not a gate.

### Phase 5: Fleet-wide component-prefix sweep

**Goal:** every Bodai-maintained repo exposes only component-prefixed tool
names, so the Claude Code TUI picker can filter by component and no future
aggregator can flatten two tools onto one name.

**Status:** shipped. Measured against the live snapshot: akosha, crackerjack,
mahavishnu and session-buddy serve no bare name outside the shared-baseline
set. Oneiric's seven were the only exception; Phase 6 (2026-12-18) prefixed
them and the transitional exemption was removed.

**Tasks:**

1. Enumerate the repos in scope: mahavishnu, akosha, session-buddy,
   crackerjack, oneiric, mcp-common, plus any other Bodai-maintained MCP
   server. Confirm the list against `settings/repos.yaml` rather than
   assuming.

2. For each server, prefix every tool that is not already prefixed:
   akosha's 37 bare tools are the largest tranche; mahavishnu, session-buddy
   and crackerjack are mostly done already.

3. Apply the rename as a **function-name** change plus the `@tool(name=...)`
   override where the function name cannot move (the `name=` override is
   non-breaking for callers that import the function, and is the form the
   `akosha-tool-naming-gap` decision recommends for the short term).

4. Update `KNOWN_TOOLS`, agent frontmatter, skills, docs and tests in the
   same change — no aliases, per §4 Policy.

5. Leave the shared names **unprefixed** — the twelve in
   `docs/decisions/2026-11-08-mcp-tool-component-prefix-convention.md`:
   the seven mcp-common baseline names (`get_liveness`, `get_readiness`,
   `health_check_all`, `health_check_service`, `wait_for_dependency`,
   `wait_for_all_dependencies`, `discover_tools`), plus `query_local_traces`
   (the fleet-wide trace contract), `get_health` (each server's own
   health), `pycharm_health` (all three proxy the same PyCharm MCP server),
   and `track_channel_session` / `get_channel_sessions` (mahavishnu's
   client speaks these to session-buddy over the wire). The first seven
   are one library fanned out across servers; the other five are shared
   contracts that mean the same thing on every server that has them.
   Prefixing any of the twelve breaks a contract between servers, not just
   a name. Record them in the guard's allowlist as the shared set.

   *(Widened from seven to twelve on 2026-11-08: the first sweep drafts
   renamed `query_local_traces`, `get_health` and `pycharm_health` along
   with everything else.)*

#### Integration Contract

- **Triggered from**: each server's tool-registration path.
- **Returns to / updates**: the `tools/list` payloads on every Bodai port;
  `KNOWN_TOOLS`; agent frontmatter; the skill catalog.
- **Demonstrable by**: the fleet guard reports every tool name as
  component-prefixed, except the shared-baseline allowlist; typing
  `/ak` in the Claude Code TUI picker surfaces akosha's tools.
- **Rollback signal**: the guard reports a bare name outside the allowlist.
- **Fulfils**: `REQ-MCPTD-009`, `REQ-MCPTD-010`.
- **Observability added**: the guard's `unprefixed_tools` count (outside the
  allowlist) is asserted to be zero.

### Phase 6: Prefix oneiric's 7 tool names

**Goal:** every tool oneiric serves carries the `oneiric_` prefix.

**Status:** DONE (2026-12-18). The seven substrate and scheduler tools
are now `oneiric_read_settings`, `oneiric_write_settings`,
`oneiric_read_context`, `oneiric_write_context`, `oneiric_read_progress`,
`oneiric_write_progress` and `oneiric_schedule_task`, matching the
eleven other tools the server already serves. Oneiric commit `9018404`;
mahavishnu's `KNOWN_TOOLS` moved with them (the four renamed, the three
that were never listed now listed), the surface snapshot was regenerated
from the live fleet, and the guard's transitional exemption set is gone
— the exemption was self-expiring, and it expired.

Session-Buddy's `search_code_graph` was the last unprefixed name in the
fleet outside that set; it is now `session_buddy_search_code_graph`
(session-buddy commit `c6040510`). The live surface check reports no
violations against either the live fleet or the checked-in snapshot.

**Outstanding (release ordering, not a gate):** oneiric's minor version
still has to be bumped and published so a consumer that installs the
package sees the renamed surface. The served names are an MCP wire
contract, so no caller in the fleet was left behind by the rename.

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
   session-buddy case in §5.13 showed.
3. Bump oneiric's minor version and publish it **before** mahavishnu
   depends on the new names. This is a breaking change to a served
   surface, so it takes the release-ordering path
   (`docs/decisions/2026-10-18-archive-completed-plans.md` rule 1
   pattern: publish the breaking side first).
4. Update `KNOWN_TOOLS` in mahavishnu to the new names, in the same
   change that updates the callers. Three of the seven — `read_settings`,
   `write_settings`, `schedule_task` — were never added to `KNOWN_TOOLS`
   at all, so they need adding rather than renaming. The other four
   (`read_context`, `write_context`, `read_progress`, `write_progress`)
   were added unprefixed and need renaming.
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
  `KNOWN_TOOLS` allowlist in mahavishnu (the four unprefixed entries are
  replaced by the prefixed names; the three absent ones are added).
- **Demonstrable by**: `python scripts/check_mcp_tool_surface.py --fixture tests/fixtures/mcp_surface/tools_list.json` reports no missing component
  prefix once the transitional exemption is removed; and
  `pytest tests/unit/test_mcp_tool_surface.py -q` passes.
- **Rollback signal**: a fleet client logs "Unknown tool" for any of the 7
  names — the message is oneiric's JSON-RPC error for an unregistered
  method, and it names the method.
- **Observability added**: the guard's own report is the observable — it
  names each unprefixed served tool and the server that serves it, so the
  transition is visible in the tool surface rather than only in a diff.
- **Fulfils**: `REQ-MCPTD-009`, `REQ-MCPTD-010`.

### Phase 7: Stamp the outstanding requirement ids

**Goal:** every requirement this plan declares has a marker where it is
implemented, so `scripts/audit_requirements.py` can tell implemented from
declared.

**Status:** shipped (2026-12-23). Both markers are on their sibling repos'
local main branches (not pushed). `REQ-MCPTD-004` is stamped in
`mcp-common` — `mcp_common/baseline_tools.py`,
`mcp_common/health/__init__.py` and
`tests/test_tool_registration_overlap.py` carry
`# Implements: REQ-MCPTD-004` (mcp-common commit `9275ddc`).
`REQ-MCPTD-006` is stamped in `akosha` — the renamed registrations
`akosha_detect_anomalies` and `akosha_find_path` in
`akosha/mcp/tools/akosha_tools.py` carry `# Implements: REQ-MCPTD-006`
(akosha commit `9307c8d`).

**Tasks:**

1. `REQ-MCPTD-004` — mcp-common exposes each health and baseline name
   exactly once. Implemented (`mcp_common/baseline_tools.py` no longer
   defines `get_liveness` / `get_readiness` / `health_check_all`), and
   stamped in `mcp_common/` at `baseline_tools.py`, `health/__init__.py`
   and `tests/test_tool_registration_overlap.py` (commit `9275ddc`).
2. `REQ-MCPTD-006` — tools whose names collide across components carry a
   component-scoped name. Implemented in all three repos
   (`akosha_detect_anomalies`, `akosha_find_path`, `crackerjack_search_code`,
   `session_buddy_detect_anomalies`, `session_buddy_find_path`,
   `session_buddy_search_code`). Akosha already carried `REQ-MCPTD-001` and
   `REQ-MCPTD-003` markers; `# Implements: REQ-MCPTD-006` is now stamped at
   the two renamed registrations in `akosha/mcp/tools/akosha_tools.py`
   (commit `9307c8d`).

**Exit criteria:** `python scripts/audit_requirements.py` reports zero
unstamped, zero orphaned and zero phantom requirements in this plan's
`REQ-MCPTD-*` namespace. Verified 2026-12-23 with the sibling repos at
`/Users/les/Projects`: the namespace is clean. The audit's overall exit code
is still 1 because of four unrelated, pre-existing `REQ-MCP-*` orphans in
`docs/plans/2026-11-07-mcp-profile-groups-and-shared-llm-egress.md`.

#### Integration Contract — requirement stamping

- **Triggered from:** `scripts/audit_requirements.py`, which reports each
  declared requirement whose implementation repo carries no marker.
- **Returns to / updates:** the `# Implements:` marker comments in
  `mcp_common/` and akosha — the sibling repos, not this one.
- **Demonstrable by:** `python scripts/audit_requirements.py` reports no
  unstamped, orphaned or phantom requirement in the `REQ-MCPTD-*` namespace.
  The command still exits 1 overall: four unrelated, pre-existing
  `REQ-MCP-*` orphans in
  `docs/plans/2026-11-07-mcp-profile-groups-and-shared-llm-egress.md`
  (`REQ-MCP-004`, `-005`, `-006`, `-009`) remain outside this plan's
  namespace and are not addressed here.
- **Rollback signal:** the audit reports the requirement as orphaned again —
  a marker that names a requirement the declaring plan does not carry.
- **Observability added:** none — the audit's own report is the observable.
- **Fulfils**: `REQ-MCPTD-004`, `REQ-MCPTD-006`.

## 8. Required Code Changes

```
mcp-common/
  mcp_common/health/__init__.py          # rename outer service_name → server_name; add deprecated_tools arg
  mcp_common/baseline_tools.py           # drop get_liveness, get_readiness, health_check_all

crackerjack/
  crackerjack/mcp/tools/pycharm_tools.py   # descriptions for search_code, pycharm_health
  crackerjack/mcp/tools/otel_tools.py      # description for query_local_traces; unify query_local_traces contract
  crackerjack/tests/unit/mcp/test_otel_tools_query_local_traces.py  # dry_run forwarding pin
  crackerjack/mcp/tools/health_tools_wrapper.py  # update for renamed register_health_tools signature

akosha/
  akosha/mcp/tools/otel_tools.py          # unify query_local_traces contract
  akosha/mcp/client.py                     # relative window -> absolute window on the wire
  akosha/tests/unit/test_mcp_client.py      # new — the helper's conversion had no test
  akosha/mcp/tools/akosha_tools.py         # rename detect_anomalies, find_path
  akosha/mcp/tools/__init__.py             # update register_health_tools call
  akosha/mcp/tools/pycharm_tools.py        # description for pycharm_health

session-buddy/
  session_buddy/mcp/tools/memory/search_tools.py       # description + rename search_code
  session_buddy/mcp/tools/session/channel_tracking_tools.py  # document token as the credential; rename detect_anomalies, find_path
  session_buddy/mcp/tools/skills/phase4_tools.py        # rename detect_anomalies
  session_buddy/mcp/tools/collaboration/knowledge_graph_tools.py  # rename find_path
  session_buddy/mcp/tools/monitoring/health_tools.py     # update register_health_tools call
  session_buddy/mcp/tools/ide.py                         # update pycharm_health description if registered

mahavishnu/
  mahavishnu/mcp/tools/health_tools.py      # retire fork; mount mcp_common.health; keep 3 MV tools
  mahavishnu/mcp/tools/session_buddy_tools.py  # document user_id as the principal; align channel-session contract
  mahavishnu/mcp/tools/otel_tools.py         # align query_local_traces contract
  mahavishnu/core/skill_mcp_validator.py     # update KNOWN_TOOLS for renames; add the 3 SB names
  mahavishnu/mcp/tool_versions.py             # query_local_traces 1.0.0 -> 2.0.0 (removed field = MAJOR)
  scripts/check_mcp_tool_surface.py           # new — the fleet guard
  tests/fixtures/mcp_tool_surface/*.json      # new — checked-in tools/list responses
```

## 9. Validation Matrix

| Check | Expected outcome | Evidence location |
|---|---|---|
| Fleet guard, live mode | exit 0; 0 duplicate names, 0 empty descriptions | `python scripts/check_mcp_tool_surface.py` |
| Fleet guard, fixture mode | exit 0 against the checked-in fixture | `pytest tests/unit/test_mcp_tool_surface.py` |
| Guard catches a seeded duplicate | exit 1, names the offending tool | seeded fixture case |
| Mahavishnu tool count | unchanged from 180 (fork → shared impl, same 6 names) | `mahavishnu mcp call discover_tools '{}'` |
| Crackerjack tool count | unchanged from 53 | `tools/list` probe on 8676 |
| Session-Buddy tool count | unchanged from 226 | `tools/list` probe on 8678 |
| `health_check_service` schema | param is `service_name` on all four servers | `tools/list` probe, 8676/8678/8680/8682 |
| Channel-session contract | `user_id` still accepted on MV (the RBAC principal) and `token` on SB (the credential); each docstring says which is which | `tools/list` probe + `pytest tests/unit/test_channel_tracking_tools.py` in session-buddy |
| `query_local_traces` contract | one schema across akosha, crackerjack, mahavishnu | `tools/list` probe, 8676/8680/8682 |
| Renamed tools | old names absent, new names present | `tools/list` probe, 8676/8678/8682 |
| Agent frontmatter | every `mcp__*` ref resolves to a served tool | guard, frontmatter section |
| Quality gate | `crackerjack run -v -f` passes on all touched repos | per-repo gate run |
| Requirements audit | no phantom requirement IDs | `python scripts/audit_requirements.py` |
| Orphan audit | no newly-added symbol without a caller | `python scripts/audit_orphans.py` |

## 10. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| A rename silently breaks agent selection — `.claude/agents/*.md` `Ecosystem:` lines are model-visible routing hints, so a dangling ref degrades routing without failing a build | High | Phase 4's guard resolves every frontmatter ref against the live surface and fails on a miss; Phase 3 re-greps after renaming rather than trusting the pre-rename count |
| Renaming `health_check_service`'s parameter breaks a caller that was not updated in the same change | Medium | The contract change is a breaking change per §4 Policy — no alias. The guard's parameter-signature check and the per-server `tools/list` probe catch the mismatch |
| De-vendoring mahavishnu's health fork loses the deprecation warnings | Medium | `deprecated_tools` is parameterized in the same change; a test asserts mahavishnu still warns on `health_check_service` |
| Session-Buddy's `discover_tools` changes shape when baseline stops registering the health trio | Low | Baseline never registered `discover_tools` differently — verify by probe before and after Phase 2 |
| The live `tools/list` is stale relative to the running server's code | Low | The probe performs a full `initialize` handshake; the guard distinguishes unreachable servers (skip) from served surfaces (assert) |
| A narrower tool profile in another deployment makes the guard's stale-reference check fire spuriously | Medium | The guard separates "profile-gated" from "gone" before reporting; §5.11's `crackerjack_run` is the worked example |
| The rename scope creeps to all 496 tools | Low | §3 Non-Goals names the sweep explicitly; the guard's allowlist is the only place a shared name is permitted |

## 11. Decision Rule

This plan is done when **all** of the following hold:

1. The fleet guard reports zero duplicate bare names, zero empty descriptions
   and zero stale `KNOWN_TOOLS` entries.
2. `mcp_common` exposes each health/baseline name exactly once, and
   mahavishnu's health tools come from it.
3. Every same-named tool shares one parameter contract, except the
   documented per-service exceptions.

**If scope pressure forces a cut**, cut in this order:

- **Cut P3 first** (the renames). They are the most user-visible and the
  highest blast radius; the fleet is unambiguous without them because the
  config-entry namespace already disambiguates. The *descriptions* (P0) carry
  most of the routing benefit at a fraction of the cost.
- **Then cut P4's live mode** and keep the fixture-backed test. The guard is
  what stops the next regression, but a fixture-only guard still catches
  duplicates introduced in a pull request.
- **Never cut P1's `query_local_traces` unification.** It is the one place
  where the same tool name genuinely means four different things, and it
  breaks a caller that learned one server's shape. It is also the change
  with a live consumer — the Akosha fitness analyzer.
- **Never cut P2's deprecation-shim parameterization.** Dropping it silently
  changes mahavishnu's operator-visible warnings.

**Naming scheme (resolved 2026-11-08).** The component-prefix form is
settled: `akosha_detect_anomalies` / `session_buddy_detect_anomalies`,
`akosha_find_path` / `session_buddy_find_path`,
`crackerjack_search_code` / `session_buddy_search_code`. The semantic
alternative (`detect_metric_anomalies`, `find_graph_path`,
`search_code_regex`) is **not** used. The guard's invariant ("no bare name
appears on two servers") holds under either scheme; only the naming form
changes, and the prefix form is the one the Claude Code TUI picker
prefix-matches on.

**Phase-ordering constraint (folded in from the prefix plan, 2026-11-29).**
The prefix check and the oneiric rename are separate deliverables, and
their order matters: **the prefix check must not ship with the 7 bare
oneiric names still served**, or the gate fails on arrival. If Phase 6 is
deferred, the prefix check ships with an explicit, named allowlist entry
recording that oneiric is pending — and that allowlist entry is itself a
gate failure when oneiric lands. This is how the shipped guard already
behaves (`TRANSITIONAL_PREFIX_EXEMPTIONS`), and the exemption is
self-expiring.

**The exemption expired on 2026-12-18.** Oneiric shipped the prefixed
names, the seven entries came out of the allowlist, and the guard now
rejects any bare name outside the documented shared-baseline twelve. The
prefix check and the rename landed in that order, as the constraint
required.

## 12. Follow-ups explicitly out of scope

1. **The trace tools have no authentication.** `query_local_traces` is
   registered without an auth decorator on every server, so `system_id` and
   `task_class` are **query filters, not authorization boundaries** — a
   caller can already pass any `system_id` it likes. That is why Phase 1
   keeps `system_id` optional (it is akosha's pre-existing, documented
   reference contract) and only removes the `dry_run` escape hatch. If
   per-caller scoping is wanted, it needs an authenticated principal and a
   caller→system mapping — a separate piece of work, not a parameter change.
   See `docs/decisions/2026-10-29-learning-pipeline-tools-authz-block.md`,
   which records the same class of gap for `require_mcp_auth` and
   deliberately defers the fleet-wide fix.

2. **Session-Buddy's all-systems path needs the semantic index.** — RESOLVED
   (2026-11-08).
   The tool was never in a live surface, so the index-dependent all-systems
   path was latent. It is now mounted and rewritten: session-buddy's
   `query_local_traces` no longer runs a similarity or text search at all.
   It reads the store directly through a new adapter method
   (`query_conversations_by_classification`), so the all-systems query is a
   plain filtered read with no dependency on the embedding chain.

3. **Session-Buddy's `query_local_traces` is never registered.** — RESOLVED
   (2026-11-08, `33060bd1`).
   The tool is mounted through `REGISTRATION_MAP` (so the profile dispatch
   owns it — FULL tier, never double-registered) and the live FULL surface
   is 226 tools. Wiring it exposed that the old implementation could not
   have worked: it passed `system_id` to `search_conversations(query=...)`,
   which is a CONTENT LIKE search rather than a provenance filter, and the
   all-systems query passed an empty query, which the adapter's text path
   treats as "matches nothing".

   What session-buddy actually stores is now stated in the tool's own
   description rather than left to be discovered: it has no local
   OpenTelemetry span store. It emits spans to the fleet collector and keeps
   its own records in the reflection database, so `task_class` matches a
   memory classification (`facts`, `context`) and `system_id` matches the
   working directory the writing session ran in. A `task_class` from the OTel
   taxonomy matches nothing there, which is an accurate answer rather than a
   bug.

4. **The fleet-wide schema-parity guard (REQ-MCPTD-007) is still Phase 4.**
   Nothing currently stops the `query_local_traces` signatures drifting
   apart again — the guard that would is a Phase-4 deliverable.

5. **The channel-session auth contract divergence.** `track_channel_session`
   and `get_channel_sessions` take different auth parameters on mahavishnu
   (`user_id`, a principal name) than on session-buddy (`token`, a signed
   credential). That is an auth-model difference, not a naming bug, and it
   is why Phase 1 documents the parameters instead of unifying them. Worth
   a separate decision on whether the two servers should converge on one
   credential model. See §5.10.

6. **Akosha's full component-prefix sweep** — akosha's other 37 tools remain
   bare. Tracked by the `akosha-tool-naming-gap` memory; a separate plan.

7. **The stale `KNOWN_TOOLS` / frontmatter references** in §5.11 — the guard
   (§7 Phase 4) *reports* them; the cleanup is a separate change once
   profile-gating is confirmed.

8. **The `mcp__<server>__` namespace itself** — protected by the
   `mcp-tool-namespace-is-config-entry` memory. Any future aggregator must
   preserve it or the 103 `KNOWN_TOOLS` entries, 268 executable/config
   references and 23 frontmatter hints all break at once.

## Deferred/remaining

Status is `complete`: every phase above is shipped, done, or superseded.
Nothing in the `REQ-MCPTD-*` namespace is outstanding, unstamped, orphaned
or phantom. Two items are explicitly not work this plan still owes:

1. **`discover_tools` convergence (Phase 2 task 6) — deferred, not
   delivered here.** It is superseded by
   `docs/decisions/2026-11-28-discover-tools-contract-divergence.md`, which
   owns the migration (the envelope is the target contract and
   `mcp_common.baseline_tools.register_baseline_tools` the single
   implementation; mahavishnu still serves its inline copy, and the change
   crosses four repos plus an operator-gated mcp-common version bump).
2. **Oneiric version bump and publish — release ordering, not a gate.**
   Phase 6's rename is DONE and the served names match; oneiric's minor
   version still has to be bumped and published so a consumer installing
   the package sees the renamed surface.
