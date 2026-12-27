---
status: complete
role: implementation
kind: plan
date: 2026-11-07
last_reviewed: 2026-12-26
superseded_by:
blocks_on: []
authorization: authorized
related:
  - docs/plans/2026-10-19-bifrost-mcp-skills-aggregation.md
  - docs/specs/2026-10-15-bifrost-gateway-wiring-design.md
  - docs/decisions/2026-11-27-native-llm-routing-service.md
  - mahavishnu/core/skill_mcp_validator.py
  - ~/.claude/scripts/mcp-launchd/mcp-ctl.sh
replaces: docs/plans/2026-10-19-bifrost-mcp-skills-aggregation.md
topic: mcp-profile-groups
title: "MCP profile groups + shared LLM egress — replacing MCP aggregation"
requirements:
  - id: REQ-MCP-001
    title: "Checked-in MCP server registry is the single source of truth"
  - id: REQ-MCP-002
    title: "Named MCP profiles group servers for task-shaped work"
  - id: REQ-MCP-003
    title: "mahavishnu mcp CLI exposes list/profile/use/sync/status"
  - id: REQ-MCP-004
    title: "Profile activation writes one config entry per server, preserving tool names"
  - id: REQ-MCP-005
    title: "Pax MCP config writing that preserves server entries and tool names"
  - id: REQ-MCP-006
    title: "Per-server tool-profile gating bounds each profile's tool surface"
  - id: REQ-MCP-007
    title: "Per-upstream health status replaces aggregator telemetry"
  - id: REQ-MCP-009
    title: "Registration tables derive from the registry, ending four-table drift"
related_plans:
  - docs/decisions/2026-11-08-mcp-tool-component-prefix-convention.md
  - docs/plans/2026-11-07-mcp-tool-disambiguation.md
---

# MCP profile groups + shared LLM egress — replacing MCP aggregation

> **Bifrost half retired 2026-11-28.** The Bifrost gateway was shut down on
> 2026-11-27 and is no longer used by the fleet. The *shared LLM egress* half
> of this plan dies with it: **REQ-MCP-008 is withdrawn** (decision rule 1 in
> `docs/decisions/2026-11-27-native-llm-routing-service.md` — the semantic
> cache is dropped, and it was the only thing REQ-MCP-008 asked for). The
> *MCP profile groups* half — REQ-MCP-001 through REQ-MCP-007 and REQ-MCP-009
> — is unaffected and stays live. The `related:` entries that pointed at
> `config/bifrost/README.md` and `mahavishnu/bifrost/cache_headers.py` were
> removed because both are deleted with the gateway.
>
> **2026-11-29 — Phase 5 closed.** Phase 5 ("Shared LLM egress — the fleet
> shares Bifrost's semantic cache") and the requirement it carried
> (REQ-MCP-008) are withdrawn outright, not merely blocked. The gateway they
> build on is retired with no compatibility window (decision rule 10), so the
> phase has no executable target left: the `ONEIRIC_BIFROST_*` egress env, the
> `mahavishnu bifrost cache-report` command, and the `x-bifrost-cache-*`
> hit-rate contract all address a process that is being removed. The
> surrounding Outcome, Goals, findings, requirement table, validation matrix
> and exit criteria are conditioned to match. Phases 1-4 and 6 are unaffected
> and stay live.
>
> **2026-12-19 — Pax-only focus; re-scoped 2026-12-21.**
> `docs/decisions/2026-12-19-pydantic-ai-pax-only-focus.md` narrows forward
> work to Pydantic AI and Pax and forbids new compatibility shims for other
> harnesses. **REQ-MCP-005** is re-scoped to Pax config writing only (project
> `.mcp.json` or `.pax/mcp_servers.json`, plus Pax's user-scope MCP config);
> the MCP profile-groups requirements (REQ-MCP-001 through REQ-MCP-004,
> REQ-MCP-006, REQ-MCP-007, REQ-MCP-009) are unaffected. Do not implement
> config writers or client detection for Claude Code, Codex, Qwen, Gemini,
> Goose, OpenCode or Cursor from this plan; those are legacy surfaces.
>
> **2026-12-23 — Phase 3 complete (Pax-only, native serializer).**
> `mahavishnu mcp use <profile>` and `mahavishnu mcp sync` write Pax's MCP
> config through a native serializer in `mahavishnu/mcp/pax_config.py`; no
> `mcpm` dependency was added (it is not installed and has no Pax client).
> Decisions: default project target is `<repo>/.pax/mcp_servers.json` (`{"servers": {...}}`,
> legacy `.clai` never written); user scope is opt-in (`XDG_CONFIG_HOME/pydantic-ai-pax/mcp.json`
> or `~/.config/pydantic-ai-pax/mcp.json`) and preserves `trusted_projects`
> verbatim; managed entries are registry names in `config/mcp/servers.yaml`
> and unowned entries are untouched; active-profile state lives in
> `STATE_DIR/mcp/pax_profiles.json` keyed by resolved target path; writes
> validate the existing target and serialized output first, back up to
> `<file>.bak`, use atomic writes, and skip unchanged output; `--dry-run`
> prints an entry-level diff and writes nothing. Schema is `extra="forbid"`
> with server names `^[A-Za-z][A-Za-z0-9-]{0,63}$`, http `url` preserved
> verbatim with no registry `env`, stdio `command`/`args`/`env`. `.mcp.json`
> overlap is warned because Pax loads both files; only the chosen target is
> managed. Legacy harness/MCPM client detection in `mcp_cli.py` was replaced
> with Pax-only config detection (`~/.config/pydantic-ai-pax/mcp.json`
> `servers`, `<repo>/.pax/mcp_servers.json` `servers`, `<repo>/.mcp.json`
> `mcpServers`); `mcp list`/`status` report Pax state. Trust caveat: writing
> a config changes its digest, so run `/mcp trust accept` in Pax; trust
> hashes/`trusted_projects` are never auto-updated. Structured log
> `mcp.config.written` and `mcp_config_writes_total` increment only on real
> writes. `audit_requirements.py` orphan count drops 4 → 2 (REQ-MCP-006/009
> remain for Phase 4).
>
> **2026-12-26 — Phase 4 and Phase 6 verified.** Phase 4's in-repo half is
> present: `config/mcp/servers.yaml` records `<REPO>_TOOL_PROFILE: standard`
> for mahavishnu, akosha, session-buddy and crackerjack, and a `launcher:`
> entry for `oneiric`; `mahavishnu mcp launcher --view ctl|supervisor|env`
> projects the launchd rows from the registry (`mahavishnu/cli/mcp_cli.py`,
> `mahavishnu/mcp/registry.py`), and `mahavishnu mcp list`/`status` report
> the declared tool profile. The operator scripts in
> `~/.claude/scripts/mcp-launchd/` already derive their `MCP_SERVERS` arrays
> and env from that projection (external commits `2ef8d0f`, `b03a8c2`,
> `36ae166`; verified read-only), the plists were regenerated 2026-12-26
> 00:14 with `standard`, and live `tools/list` counts are mahavishnu 130,
> akosha 24, crackerjack 23, session-buddy 152, oneiric 18. Phase 6's
> decision record is `docs/decisions/2026-11-07-mcp-tool-namespace-constraint.md`;
> `config_mcp_clients` and `mcp_tool_logs` read 0 rows, and no Pax config,
> `.mcp.json` or `.pax/mcp_servers.json` references `8471/mcp`.
> `# req: REQ-MCP-006, REQ-MCP-009` markers were added to
> `mahavishnu/mcp/registry.py` and `mahavishnu/cli/mcp_cli.py`. Stale tool
> counts were corrected to 177 for mahavishnu's full profile (27 inline core
>
> - 149 profile-gated + `discover_tools`) and 513 across the five Bodai
>   servers. The plan index was regenerated when the sibling Phase 6 commit
>   (`docs/mcp-plan-phase6-retirement`) was reconciled: `PLAN_INDEX.md` carries
>   the new decision entry and line 402 shows the superseded plan as
>   `complete` / `superseded`; `EXECUTION_INDEX.md` was already current and is
>   unchanged.

> **2026-12-26 — Closed as `complete` (independent re-verification).**
> Every §9 decision-rule bullet was re-verified on branch
> `exec-index/plan1-closeout` (base `99b6fb9d3`, no code change) against the
> live tree and the five live Bodai servers — no service was restarted and no
> MCP config was written.
>
> - **Phase 1.** `load_registry()` parses `config/mcp/servers.yaml` (28
>   servers) and `config/mcp/profiles.yaml` (2 profiles), resolves every
>   profile member, finds no duplicate name, and logs `registry.loaded` at
>   INFO. Every `.mcp.json` server is in the registry exactly once.
> - **Phase 2.** `mahavishnu mcp list`, `profile list`, `profile show web-dev` and `status` all work read-only against the registry; `status`
>   prints the per-server `reachable` column and names the one unreachable
>   server rather than dropping it.
> - **Phase 3.** `mahavishnu mcp use web-dev --dry-run` prints the
>   entry-level diff and writes nothing (no config, no backup, no state).
>   `tests/integration/test_mcp_profile_activation.py` asserts that `url`
>   survives, unowned entries are untouched, the backup is written, the state
>   file records the profile and its members, a dry run writes no state and
>   does not move the write counter, and `sync` is idempotent.
> - **Phase 4.** The registry carries `standard` for the four profile-gated
>   servers; `mahavishnu mcp launcher --view ctl|supervisor|env` projects
>   `oneiric:oneiric:8681:1:Standard:`, `oneiric:8681:1:-` and the four
>   `*_TOOL_PROFILE=standard` rows; the supervisor state file carries a
>   healthy `oneiric` with `tool_profile: -`; live `tools/list` counts are
>   mahavishnu 130, akosha 24, crackerjack 23, session-buddy 152 and oneiric
>   18, and the in-tree profile counts are minimal 58, standard 115, full 177.
> - **Phase 6.** The superseded plan carries `status: complete`, `role: superseded`, `superseded_by` and the "RETIRED 2026-11-07" section;
>   `docs/decisions/2026-11-07-mcp-tool-namespace-constraint.md` is indexed
>   in `docs/decisions/README.md`; `config_mcp_clients` and `mcp_tool_logs`
>   read 0 rows; no Pax config references `8471/mcp`; `PLAN_INDEX.md` shows
>   the superseded plan as `complete`/`superseded`.
> - **The tool-name contract is intact.** `tests/unit/test_skill_mcp_validator.py`
>   (16) and `tests/unit/test_mcp_tool_surface.py` (7) pass, so the
>   exact-match `KNOWN_TOOLS` allowlist still resolves against the surface.
> - **Fleet-wide checks that are still red are red on `main` too, and belong
>   to another plan.** `scripts/audit_requirements.py` reports 8 orphans and 0
>   phantoms; every orphan is declared by
>   `docs/plans/2026-11-07-archived-requirements-registry.md`, and the same 8
>   orphans are reported on `main` at `99b6fb9d3`. No requirement of this
>   plan is orphaned or phantom. The §7 row
>   `python -m pytest tests/integration/test_audit_requirements.py` therefore
>   fails with the identical assertion on `main` (`1 failed, 3 passed`) —
>   pre-existing, outside this plan's scope, and not caused by it.
>   `scripts/audit_orphans.py` finds no orphan in `mahavishnu/cli/mcp_cli.py`
>   or `mahavishnu/mcp/pax_config.py`; the `allowed_in` flag on
>   `mahavishnu/mcp/registry.py` is a scanner blind spot (it scans production
>   entry points only) — the method is exercised by
>   `tests/unit/mcp/test_registry.py`, so it is not dead code.

> **Plan scope**: replace the superseded plan's *MCP aggregation* phase with
> **configuration-time profile groups** — named sets of MCP servers (`web-dev`,
> `bodai-full`, …) that an operator activates per project. Definitions live in
> this repo. Bifrost's MCP gateway is retired from the MCP path. The plan's
> second scope item — routing the MCP fleet's internal LLM egress through
> Bifrost to share one semantic cache — is **withdrawn** (see the retirement
> notes above).

## 1. Outcome

When this plan ships:

- **One checked-in registry** (`config/mcp/servers.yaml`) names every MCP server
  the fleet knows about, with URL, transport, health expectation, and per-server
  tool-profile env.
- **Named profiles** group those servers for task-shaped work. A `web-dev`
  profile (chrome-devtools, playwright, a fetch server) is what a fastblocks or
  splashstand session runs with; a `bodai-full` profile is the whole Bodai set.
- **One operator surface**: `mahavishnu mcp list | profile | use | sync | status`.
  MCPM is a *library dependency* behind it, not a runtime process and not a CLI
  the operator invokes.
- **Profile activation writes one config entry per member server into Pax's
  MCP configuration**, using each server's original transport. The
  `mcp__<server>__<tool>` namespace is preserved exactly — no aggregation, no
  rename, no new proxy hop.
- **The tool surface is bounded by the profile, not by the fleet.** Today the
  five Bodai servers expose **496** tools (331 KB of schema) because every
  server runs at `TOOL_PROFILE=full`. A profile cuts that to the subset the
  task needs.
- ~~**The fleet's internal LLM calls share Bifrost's semantic cache** under one
  bucket, so a repeated prompt across servers is served from cache.~~ —
  **withdrawn 2026-11-29** with REQ-MCP-008; the gateway is retired.
- **The superseded plan is closed.** Its Phase 2 (MCP aggregation) and its
  Bifrost-MCP-gateway premise are retired with evidence, not deferred.

**Proof it worked**:

- `mahavishnu mcp profile show web-dev` lists its members with URLs.
- After `mahavishnu mcp use web-dev` in a consumer repo, Pax's project MCP
  config (`.mcp.json` or `.pax/mcp_servers.json`) contains exactly the
  profile's members — one entry each, `url` preserved — and the Pax session
  exposes `mcp__<server>__<tool>` names unchanged.
- `mahavishnu mcp status` reports per-server reachability for every registry
  entry.

The profile commands feed the ecosystem acceptance packet with the selected
profile, member servers, resolved URLs/transports, and per-server
reachability. The packet must show that no MCP aggregation hop is
reintroduced. (The packet's "LLM egress route" field is dropped with
REQ-MCP-008: there is no shared-egress route to report.)

## 2. Goals

1. **Make the tool surface task-shaped.** Group servers so a session sees the
   tools it needs instead of all 496.
2. **Preserve the `mcp__<server>__<tool>` contract.** It is load-bearing for
   268 executable/config references, 525 doc mentions, and
   `mahavishnu/core/skill_mcp_validator.py`'s exact-match `KNOWN_TOOLS`
   frozenset (105 entries) which fails agent/skill validation on any rename.
3. **One operator surface** for MCP server configuration in Pax — project
   and user MCP config only — matching the existing
   `mahavishnu <subsystem> <cmd>` convention (e.g. `mahavishnu pool`,
   `mahavishnu terminal`). Other harness config writers are out of scope.
4. ~~**Share Bifrost's semantic cache across the fleet's internal LLM
   egress** — the real, already-partially-built caching win.~~ —
   **withdrawn 2026-11-29** with REQ-MCP-008; the gateway is retired.
5. **End the four-table registration drift** (`mcp-ctl.sh` 16 entries,
   `mcp-supervisor.sh` 18, repo `.mcp.json` 17, ~20 installed plists, with
   `oneiric` in none of the registries) by making the registry authoritative
   and the generators derive from it.
6. **Keep failures loud.** A dead upstream must fail at session start, naming
   the server — not silently disappear from a `tools/list` that returns 200.

## 3. Non-Goals

- **Runtime MCP aggregation.** No single-endpoint proxy. Rejected with
  evidence: every aggregator renames tools (`<client>-<tool>` in Bifrost's MCP
  gateway — a surface retired on 2026-11-27 and never configured here,
  `<prefix>_<tool>` in MCPM/FastMCP), which breaks the contract above; the
  `__` server segment is Claude Code's *config-entry* namespace and no
  protocol mechanism can inject it per-tool.
- **Other-harness MCP config writers or detection.** Under the 2026-12-19
  Pax-only focus decision, this plan writes and inspects Pax's MCP config only.
  Existing configs for Claude Code, Codex, Qwen, Gemini, Goose, OpenCode and
  Cursor are legacy surfaces and are not managed here.
- **Bifrost as the MCP ingress gateway.** Its MCP gateway is retired from this
  path. `config_mcp_clients` holds 0 rows and `mcp_tool_logs` holds 0 rows —
  the capability was never configured or exercised here.
- **Bifrost Skills Repository / cross-harness skill distribution.** The
  superseded plan's Phase 3. Deferred to a future plan: the marketplace route
  currently returns 503 (`skills_external_client_url` unset), the repository
  has no authored skills, and the ecosystem already distributes skills through
  repo-local `.claude/skills/` and plugin marketplaces. Revisit when a
  concrete cross-machine distribution requirement appears.
- **Caching MCP tool results.** Bifrost's semantic cache was an LLM-inference
  plugin (`mcp_tool_execution` is a separate `RequestType` with its own plugin
  interface), and `cache_tool_call_responses` defaults to `false` precisely
  because "a replayed tool call runs in a later caller's agent loop with
  arguments chosen for someone else's prompt." Caching results of mutating
  tools (`write_file`, git commit, worker spawn) is unsafe. Out of scope.
  (The cache itself is retired — decision rule 1.)
- **Public hosting, per-user virtual keys, enterprise SSO, agent
  distribution, custom sync CLIs, cross-machine skills sync.** Inherited
  unchanged from the superseded plan.
- **Vendoring or forking MCPM.** Consumed as an installed dependency.

## 4. Current Findings

### 4.1 The superseded plan's premise is dead, and its findings were stale

`docs/plans/2026-10-19-bifrost-mcp-skills-aggregation.md` aimed to put the 5
Bodai servers behind one Bifrost `/mcp` endpoint. Verified on 2026-11-07 —
and the gateway itself was shut down on 2026-11-27, so the "Live" column below
records a state that no longer exists:

| Plan claim | Reality |
|---|---|
| Bifrost serves MCP at `:8080` | `:8471` serves both LLM and MCP; nothing listens on 8080 |
| "Bifrost is paused indefinitely" (Gatekeeper) | Live since 2026-10-30; transport pinned v2.4.0 |
| `scripts/bifrost-ctl` drives the lifecycle | Deleted; now `mahavishnu/bifrost/lifecycle.py` + `mahavishnu/cli/bifrost_cli.py` |
| Phase 2 writes `clients[]` into `config/bifrost/config.json` | No `mcp` block exists in `config/bifrost/config.template.json`; live `config_mcp_clients` = **0 rows** |
| Phase 3 edits `config/bifrost/config.json` | The SQLite `config_store` is authoritative; the file is ignored |
| `claude mcp list` → exactly `["bifrost"]` | Unreachable — `.mcp.json` has 17 entries, `~/.claude.json` 4 more. Real outcome: **21 → 17** |
| 5 Bodai servers; oneiric "N/A", stdio | All five are HTTP; oneiric is `:8681`, live, 18 tools |

### 4.2 Aggregation renames every tool — and the rename is build-breaking

- **Bifrost** prefixes at discovery: `fmt.Sprintf("%s-%s", clientName, mcpTool.Name)`
  (upstream `core/mcp/utils.go:1394-1400`) → `mahavishnu-pool_route_execute`.
- **MCPM** mounts each upstream with `prefix=<server_name>` and FastMCP composes
  `prefix_toolname` with a **single underscore** (`fastmcp/server/server.py:2229`)
  → `mahavishnu_pool_route_execute`.
- Neither reproduces the `__` separator. Critically, the `__` segment is
  **Claude Code's config-entry namespace**, derived 1:1 from the configured
  entry name — it is not a tool-name property, and no gateway can inject it
  per-tool. The only way to keep it is to keep one config entry per server.
- Blast radius: `grep -c 'mcp__' mahavishnu/core/skill_mcp_validator.py` → **105**
  exact-match strings in `KNOWN_TOOLS`; 268 executable/config references;
  **525** doc mentions. `skill_mcp_validator.py` already documents a
  triple-underscore edge case (`mcp__session-buddy___code_get_symbol_graph_impl`),
  so the convention is already load-bearing and brittle.

### 4.3 Aggregation does not reduce the tool surface — it adds to it

Live inventory, 2026-11-07 (streamable-HTTP handshake + `tools/list`):

| Server | Port | Tools | `tools/list` bytes |
|---|---|---|---|
| mahavishnu | 8680 | 161 | 109,210 |
| session-buddy | 8678 | 225 | 158,359 |
| crackerjack | 8676 | 53 | 24,575 |
| akosha | 8682 | 39 | 29,452 |
| oneiric | 8681 | 18 | 10,007 |
| **Total** | | **496** | **331,603** |

> **Re-measured 2026-11-22 — the table above is stale.** From the checked-in
> live snapshot `tests/fixtures/mcp_surface/tools_list.json`:
> mahavishnu **178**, session-buddy **226**, crackerjack 53, akosha 39,
> oneiric 18 — **514** total, 483 distinct. mahavishnu alone grew from 161
> to 178 and session-buddy from 225 to 226. Every count in this section
> that reads 496 should be read as 514, and the two that read 161 and 225 as
> 178 and 226.

15 tool names collide across servers (`discover_tools`, `get_health`,
`get_liveness`, `get_readiness`, `health_check_all`, `search_code`,
`wait_for_dependency`, …) — which is why any single-entry namespace needs a
prefix, and why the prefix breaks the contract.

Aggregation delivers the same schemas to the prompt either way, plus
~12 KB of extra prefix text. Only **subsetting** reduces it.

### 4.4 The tool-profile gating already exists and is switched off

`mahavishnu/mcp/tools/profiles.py` gates mahavishnu's tools behind
`MAHAVISHNU_TOOL_PROFILE`. Measured against the production entry point
(`build_mahavishnu_mcp_server`):

| Profile | mahavishnu tools |
|---|---|
| `full` | 168 (161 live) |
| `standard` | 109 |
| `minimal` | 58 |

> **Re-measured 2026-11-22 — the profile table above is stale, and its
> shape has changed.** `profiles.py` now defines profile *groups* rather
> than a flat per-tool count: `MINIMAL_REGISTRATIONS` (`:79`),
> `STANDARD_REGISTRATIONS` (`:101`, built as `MINIMAL +` a list, plus
> `_register_capability_tools` appended at `:129`) and the `FULL` group.
> None of 153 / 168 / 109 / 58 matches the tree. The live `full` surface is
> **178**. The plan should be re-derived from the group definitions rather
> than from the old per-tool counts.

Every server is launched at `full` — hardcoded in
`~/.claude/scripts/mcp-launchd/mcp-ctl.sh` (lines 103, 109, 117, 124) and in
the installed plists. The mechanism is built, tested, and unused.

The profile is read **per server process**, so today a harness can point at a
differently-profiled instance. That control is lost if one shared gateway fronts
all servers — another argument for per-server entries.

### 4.5 The four-table registration drift is real and live

| Table | Entries |
|---|---|
| `mcp-ctl.sh` `MCP_SERVERS` | 16 |
| `mcp-supervisor.sh` `MCP_SERVERS` | 18 |
| repo `.mcp.json` (gitignored, machine-local) | 17 |
| installed `com.mcp.*.plist` | ~20 |

`oneiric` has a plist and a `.mcp.json` entry but appears in **neither**
registry array — so the supervisor never health-checks it and `mcp-ctl generate`
never manages it.

### 4.6 The cache-sharing benefit was real, and it lived on the LLM egress path

> **Historical — the conclusion below no longer holds.** Measured on
> 2026-11-07, this section found the one place Bifrost earned its keep for
> this fleet. The gateway was shut down on 2026-11-27 and is deleted outright
> (decision rule 10 in
> `docs/decisions/2026-11-27-native-llm-routing-service.md`), so the
> "already partly built" egress it describes no longer exists and Phase 5
> cannot be built on it. The findings are kept as the record of why the
> shared-egress idea was pursued and why it was dropped; REQ-MCP-008 and
> Phase 5 are withdrawn (2026-11-29). `docs/decisions/2026-11-08-bifrost-cache-layers.md`
> had already measured the cache at a 0.4% hit rate — the benefit this
> section claims was never realised.

This is the one place Bifrost earned its keep for this fleet, and it was
**already partly built**.

- `mcp-ctl.sh` lines 96-101 launch mahavishnu with
  `ONEIRIC_BIFROST_ENABLED=true`, `ONEIRIC_BIFROST_BASE_URL=http://127.0.0.1:8471/v1`,
  `ONEIRIC_BIFROST_CACHE_MODE=semantic`. **mahavishnu's internal LLM calls
  already flow through Bifrost's semantic cache.**
- **akosha, session-buddy, crackerjack and oneiric do not.** They get no
  `ONEIRIC_BIFROST_*` environment at all — so their internal LLM calls bypass
  the cache, the routing rules, and the cost accounting.
- The code path is already there: `session-buddy/session_buddy/worker.py` and
  `session-buddy/session_buddy/reflection/embeddings.py` reference
  `ONEIRIC_BIFROST`, and `session-buddy/pyproject.toml:73-74` +
  `crackerjack/pyproject.toml:67-69` pin `oneiric` for
  `oneiric.adapters.llm.bifrost` (`REQ-BIFROST-009` / `REQ-BIFROST-010`).
  **The servers are code-ready; they are simply not launched with the env.**
- Cache mechanics (upstream docs + `mahavishnu/bifrost/cache_headers.py`):
  `x-bf-cache-key` selects the bucket; **without it and without the plugin's
  `default_cache_key`, caching never engages**. The live
  `config/bifrost/config.template.json` semantic_cache block sets no
  `default_cache_key`, so a bucket must be named explicitly. Entries are also
  partitioned by identity (virtual key + user) unless
  `disable_identity_scoping` is set.
- **Bifrost's semantic cache does not cache MCP tool executions.**
  `mcp_tool_execution` is a sibling `RequestType` driven through a separate
  plugin interface, and `cache_tool_call_responses` defaults to `false`.

**Conclusion (superseded 2026-11-29)**: "share Bifrost's cache across the MCP
fleet" was achievable — by routing each server's *internal LLM egress*
through Bifrost with a shared traffic class and principal — and it required
**no MCP gateway at all**. The route it describes is retired with the
gateway; no server is launched with `ONEIRIC_BIFROST_*` for this purpose
after Stage 1 of the deletion.

### 4.7 MCPM supplies exactly the tedious part

MCPM v2.15.0 (installed as a `uv tool`, **not** Homebrew — see the memory
`mcpm-install-is-uv-not-brew`) ships client managers for 14 harnesses:
`claude_code`, `codex_cli`, `qwen_cli`, `gemini_cli`, `goose`, `opencode`,
`cursor`, `vscode`, `cline`, `continue_extension`, `windsurf`, `trae`,
`fiveire`, `claude_desktop`. Each encodes that client's config format and
location — the part that would take weeks to reimplement by hand.

Two source facts make it usable in the intended shape:

- `mcpm/clients/base.py:299-310` — `to_client_format` branches: stdio servers
  become `command`/`args`/`env`; **remote servers go through `to_dict()` and
  keep their `url`**. Bodai's HTTP entries stay HTTP entries.
- `mcpm/clients/managers/claude_code.py:23-34` — every manager accepts
  `config_path_override`, so MCPM can be pointed at a repo's `.mcp.json`
  instead of `~/.claude.json`. The CLI exposes it as `--file`
  (`mcpm/commands/client.py:220`).

Activation is scriptable: `--set-servers`, `--add-server`, `--remove-server`,
`--add-profile`, `--remove-profile`, `--set-profiles`, `--file`, `--force`
(`mcpm/commands/client.py:222-229`).

### 4.8 What we deliberately will not do with MCPM

- **No `mcpm profile run <profile> --http`.** That shape is the runtime
  aggregator: `auth_enabled=False` (`mcpm/fastmcp_integration/proxy.py:27`),
  no `/health`, no timeouts, silent port drift
  (`find_available_port` increments on a busy port, DEBUG-level log only), and
  FastMCP's `mounted_components_raise_on_load_error = False`
  (`fastmcp/settings.py:362`) makes a dead upstream's tools vanish from a
  `tools/list` that still returns 200. Aggregation converts a loud
  `ECONNREFUSED` into a quiet, session-long, misattributed absence.
- **No MCPM-managed global store as the source of truth.** `~/.config/mcpm/`
  is machine-local and untracked, so it does not travel and would become a
  fifth registration table. The registry in this repo is authoritative; MCPM
  is a writer library.

## 4.5 Requirements

Declared in the plan frontmatter (`requirements:`). Tracked by
`python scripts/audit_requirements.py`; implementation must carry
`# req: REQ-MCP-NNN` markers.

| ID | Requirement | Fulfilled by |
|---|---|---|
| REQ-MCP-001 | Checked-in MCP server registry is the single source of truth | Phase 1 |
| REQ-MCP-002 | Named MCP profiles group servers for task-shaped work | Phase 1 |
| REQ-MCP-003 | `mahavishnu mcp` CLI exposes list/profile/use/sync/status | Phase 2 |
| REQ-MCP-004 | Profile activation writes one config entry per server, preserving tool names | Phase 3 |
| REQ-MCP-005 | Pax MCP config writing that preserves server entries and tool names | Phase 3 |
| REQ-MCP-006 | Per-server tool-profile gating bounds each profile's tool surface | Phase 4 |
| REQ-MCP-007 | Per-upstream health status replaces aggregator telemetry | Phase 2 |
| REQ-MCP-008 | ~~MCP servers share Bifrost semantic cache for internal LLM egress~~ — **withdrawn 2026-11-29** with the gateway's retirement | Phase 5 — **closed 2026-11-29** |
| REQ-MCP-009 | Registration tables derive from the registry, ending four-table drift | Phase 4 |

## 5. Implementation Phases

### Phase 1: Registry + profile definitions

**Goal**: one checked-in file names every MCP server; named profiles group them.

**Tasks**:

- [x] Create `config/mcp/servers.yaml` — one entry per server: `name`, `url`,
  `transport`, `enabled_by_default`, `health` (url + expectation), `env`
  (per-server `*_TOOL_PROFILE`), `pax_enabled` (whether Pax may expose it; no
  other-harness flags).
- [x] Create `config/mcp/profiles.yaml` — named groups referencing server
  names. Seed with `bodai-full` (the 5 Bodai servers) and `web-dev`
  (chrome-devtools, playwright, a fetch server).
- [x] Add `config/mcp/README.md` documenting the schema and the "registry is
  authoritative" rule.
- [x] Validate the registry at load: every profile member resolves to a
  server entry; every URL parses; no duplicate names.

**Exit criteria**:

- `config/mcp/servers.yaml` and `config/mcp/profiles.yaml` exist, parse, and
  every profile member resolves.
- The five Bodai servers and the 12 non-Bodai entries in `.mcp.json` are all
  represented exactly once.

#### Integration Contract — Phase 1

- **Triggered from**: `mahavishnu mcp list` (Phase 2) and any registry consumer;
  the loader entry point is `mahavishnu/mcp/registry.py:load_registry()`.
- **Returns to / updates**: `config/mcp/servers.yaml`, `config/mcp/profiles.yaml`
  (both git-tracked).
- **Demonstrable by**: `python -c "from mahavishnu.mcp.registry import load_registry; r=load_registry(); print(len(r.servers), len(r.profiles))"`
  prints the server and profile counts with no unresolved profile member.
- **Rollback signal**: registry load raises on unresolved profile member →
  the CLI exits non-zero and writes nothing to any MCP config.
- **Observability added**: registry parse emits one structured log line
  (`registry.loaded`, `servers`, `profiles`) at INFO.
- **Fulfils**: `REQ-MCP-001`, `REQ-MCP-002`.

### Phase 2: `mahavishnu mcp` CLI — read-only surface

**Goal**: `mahavishnu mcp list|profile|status` work against the registry
without writing to any MCP config.

**Tasks**:

- [x] Add `mahavishnu/cli/mcp_cli.py` and register the `mcp` subcommand group
  in `mahavishnu/cli.py`.
- [x] `mahavishnu mcp list` — servers with URL, transport, profile membership,
  and whether the server appears in Pax's project MCP config (`.mcp.json` or
  `.pax/mcp_servers.json`).
- [x] `mahavishnu mcp profile list|show <name>` — profiles and members.
- [x] `mahavishnu mcp status` — health-probe every registry entry, report
  per-server reachability and whether it appears in Pax's MCP config.
- [x] Inspect Pax's project MCP files and user-scope MCP config; do not
  enumerate other harness clients through MCPM's client registry.

**Exit criteria**:

- `mahavishnu mcp list` prints every registry server with its URL.
- `mahavishnu mcp status` reports 5/5 Bodai servers reachable when they are up,
  and names the unreachable one otherwise.

#### Integration Contract — Phase 2

- **Triggered from**: `mahavishnu mcp list|profile|status` from the CLI entry
  point `mahavishnu/cli/mcp_cli.py`.
- **Returns to / updates**: nothing on disk — this phase is read-only by
  construction (deliberate: the first writable path is proven separately).
- **Demonstrable by**: `mahavishnu mcp status` exits 0 and prints a per-server
  table with a `reachable` column.
- **Rollback signal**: a non-zero exit or an unhandled exception in any
  `mcp` subcommand — the subcommand is removed; no state to unwind.
- **Observability added**: one structured log line per status probe
  (`mcp.status.probe`, `server`, `reachable`, `latency_ms`).
- **Fulfils**: `REQ-MCP-003`, `REQ-MCP-007`.

### Phase 3: Profile activation for Pax

**Goal**: `mahavishnu mcp use <profile>` writes the profile's members into
Pax's MCP config, one entry per server, each keeping its original transport —
and nothing else changes.

**Tasks**:

- [x] Resolve a profile to its member servers; for each member, obtain the
  Pax-compatible `.mcp.json` entry via MCPM's `to_client_format`/serializer
  where it matches Pax's schema (remote servers keep `url`). *(2026-12-23:
  implemented with a native serializer in `mahavishnu/mcp/pax_config.py`
  instead of adding the MCPM dependency.)*
- [x] Write to Pax's project MCP file — the target repo's `.mcp.json`, or
  `.pax/mcp_servers.json` if chosen in Phase 1 — with `config_path_override`
  and explicit `--scope project`; for `--scope user`, resolve the active Pax
  user MCP config path and verify it against installed Pax before writing.
  *(Default project target is `.pax/mcp_servers.json`; user scope is opt-in
  and preserves `trusted_projects`.)*
- [x] Remove members of previously-active profiles that are not in the new
  profile; never touch entries this plan does not own.
- [x] Target Pax only. Accept `--client pax` (or omit the flag and default to
  Pax) and reject other harness names; support `--dry-run` (print the diff,
  write nothing).
- [x] Add `mahavishnu mcp sync` — re-apply the active profile idempotently.
- [x] Unit-test the round trip: profile → written Pax config → profile
  membership, asserting `url` survives for remote servers.

**Exit criteria**:

- After `mahavishnu mcp use web-dev --scope project` (or `--client pax`), the
  Pax project MCP file contains exactly the profile's members, each with its
  original `url`, and no other entry changed.
- The resulting Pax session exposes `mcp__<server>__<tool>` names unchanged —
  verified by `mahavishnu mcp status` reporting the same names as before.

#### Integration Contract — Phase 3

- **Triggered from**: `mahavishnu mcp use <profile>` /
  `mahavishnu mcp sync`, entry point `mahavishnu/cli/mcp_cli.py`.
- **Returns to / updates**: Pax's MCP config — project scope
  `<repo>/.mcp.json` or `.pax/mcp_servers.json`, or Pax's user-scope MCP
  config (path verified in Phase 1); no other harness config is written.
- **Demonstrable by**: `mahavishnu mcp use web-dev --dry-run` prints the exact
  entry-level diff; applying it and re-running `mahavishnu mcp status` shows
  the profile's members active and the rest inactive.
- **Rollback signal**: `mahavishnu mcp use bodai-full` restores the previous
  membership; every write is preceded by a backup of the target file to
  `<file>.bak` so a bad write is a one-line restore.
- **Observability added**: structured log line per write
  (`mcp.config.written`, `client`, `profile`, `servers_added`,
  `servers_removed`) and a `mcp_config_writes_total` counter.
- **Fulfils**: `REQ-MCP-004`, `REQ-MCP-005`.

### Phase 4: Tool-profile gating + registration-drift consolidation

**Goal**: a profile's tool surface is bounded, and one registry feeds every
registration table.

The existing `~/.claude/scripts/mcp-launchd/` scripts are server-launcher
infrastructure, not a harness config written by this plan; their historical
path name does not make them a Pax target.

**Tasks**:

- [x] Change `~/.claude/scripts/mcp-launchd/mcp-ctl.sh` server env blocks from
  `<REPO>_TOOL_PROFILE=full` to `standard` for mahavishnu, akosha,
  session-buddy and crackerjack. — the values live in
  `config/mcp/servers.yaml` and `mahavishnu mcp launcher --view env` projects
  them into the generated plists; `mcp-ctl.sh` reads that projection (verified
  2026-12-26; external script commits `2ef8d0f`, `36ae166`).
- [x] Regenerate the plists (`mcp-ctl generate`) and restart; verify live tool
  counts drop (mahavishnu 161 → ~102). — plists regenerated 2026-12-26 00:14
  with the `standard` env; live `tools/list` counts: mahavishnu 130, akosha
  24, crackerjack 23, session-buddy 152, oneiric 18 (mahavishnu's full
  surface is 177 now and the in-tree `standard` fixture is 115; the live count
  includes runtime-conditional groups).
- [x] Add the `oneiric` entry to both `MCP_SERVERS` arrays — it is currently
  in neither, so the supervisor never checks it. — `oneiric` is in
  `config/mcp/servers.yaml` with `launcher:` metadata and appears in
  `mahavishnu mcp launcher --view ctl` (`oneiric:oneiric:8681:1:Standard:`) and
  `--view supervisor` (`oneiric:8681:1:-`); the live scripts read the
  projection, and the supervisor state file carries `oneiric` (healthy,
  `tool_profile: -`).
- [x] Make the registry the input to the generator: `mcp-ctl generate` and the
  supervisor read `config/mcp/servers.yaml` rather than a hand-maintained
  array. The two registries become views of one source. —
  `mahavishnu mcp launcher --view ctl|supervisor|env` is implemented in
  `mahavishnu/cli/mcp_cli.py` over `McpServer.launcher`/`launcher_service`/
  `launcher_port` in `mahavishnu/mcp/registry.py`; tests in
  `tests/unit/cli/test_mcp_cli.py`; both live scripts call it
  (`_load_mcp_servers`/`_load_registry_envs`).
- [x] Record the `*_TOOL_PROFILE` value per server in `config/mcp/servers.yaml`
  so Phase 1 and this phase cannot drift. — `AKOSHA_TOOL_PROFILE`,
  `CRACKERJACK_TOOL_PROFILE`, `MAHAVISHNU_TOOL_PROFILE` and
  `SESSION_BUDDY_TOOL_PROFILE` are `standard`; `McpServer.tool_profile`
  exposes the value and
  `tests/unit/mcp/test_registry.py::test_checked_in_registry_launcher_and_tool_profiles`
  pins it.

**Exit criteria**:

- `mahavishnu mcp list` reports the tool profile in force for every server.
  Verified: `TOOL_PROFILE` shows `standard` for the four servers and `-` for
  `oneiric`.
- Live `tools/list` counts match the registry's declared profile. Verified
  2026-12-26: mahavishnu 130, akosha 24, crackerjack 23, session-buddy 152,
  oneiric 18; all five `/health` endpoints return 200.
- `oneiric` appears in both `MCP_SERVERS` arrays and in the supervisor's
  health state file. Verified: the registry projection includes
  `oneiric:8681` and `mcp-state.json` has a healthy `oneiric` entry with
  `tool_profile: -`.

#### Integration Contract — Phase 4

- **Triggered from**: `mcp-ctl generate && mcp-ctl restart` (operator-run), and
  `mahavishnu mcp sync` for the registry-derived arrays.
- **Returns to / updates**: `~/Library/LaunchAgents/com.mcp.*.plist`,
  `~/.claude/scripts/mcp-launchd/mcp-ctl.sh`,
  `~/.claude/scripts/mcp-launchd/mcp-supervisor.sh`,
  `~/.local/state/mcp/mcp-state.json`.
- **Demonstrable by**: `mahavishnu mcp list --tools` shows the live
  `tools/list` count per server and the declared profile beside it.
- **Rollback signal**: a Bodai server failing its `mcp_tool_calls_total`
  health check or a supervisor restart count exceeding `MAX_RESTARTS=3` →
  revert the profile value to `full` and re-run `mcp-ctl generate`.
- **Observability added**: supervisor state gains a per-server `tool_profile`
  field; a `mcp_tool_profile` label is added to the existing per-server
  health probe. — Clarified 2026-12-26: the supervisor JSON state carries
  `tool_profile`; the existing in-repo per-server health probe is the
  structured log line `mcp.status.probe`
  (`mahavishnu/cli/mcp_cli.py:_probe_server`), which carries the declared
  profile as `tool_profile` (`ProbeResult.tool_profile`; pinned by
  `tests/unit/cli/test_mcp_cli.py::test_probe_registry_reports_reachability_and_logs`).
  The tree has no existing Prometheus per-server health-probe metric
  (`mcp_tools_registered{server}` is a registration gauge, not a probe;
  `mahavishnu mcp status` is a one-shot CLI whose registry is not scraped),
  so a `mcp_tool_profile` Prometheus label has no honest target; exporting a
  series would be a new metric on the long-running server, not a label on
  the existing probe.
- **Fulfils**: `REQ-MCP-006`, `REQ-MCP-009`.

### Phase 5: Shared LLM egress — the fleet shares Bifrost's semantic cache

**CLOSED 2026-11-29 — withdrawn with the gateway it builds on.** The Bifrost
gateway was shut down on 2026-11-27 and is deleted outright, with no
compatibility window (decision rule 10 in
`docs/decisions/2026-11-27-native-llm-routing-service.md`). Every artifact
this phase builds on is in that deletion's scope: the `ONEIRIC_BIFROST_*`
egress environment, the `mahavishnu bifrost` CLI surface, and the semantic
cache the phase measures. **REQ-MCP-008 is withdrawn** and this phase is not
to be executed. The text below is kept as the record of what was planned and
why; the tasks and exit criteria are struck because they are closed, not
because they are done.

**Goal**: akosha, session-buddy, crackerjack and oneiric route their internal
LLM calls through Bifrost under a shared cache bucket, so a repeated prompt
across servers is served from cache.

> **BLOCKED 2026-11-22 — Phase 5 asks for something the fleet has decided
> against.** `docs/decisions/2026-11-08-bifrost-cache-layers.md` (active,
> canonical, last reviewed 2026-11-13) measured the gateway's semantic cache
> at **0.4% of requests, worth $2.60 a month against a $4,832 bill**, while
> every consulted request paid an embedding round trip (~950 ms) and 59% of
> them failed the embedding outright. Its rule 1 is that Claude Code does not
> use the gateway's response cache, and it couples the absence of
> `default_cache_key` to a shipped test —
> `tests/unit/test_bifrost_semantic_cache_config.py:281`
> (`test_semantic_cache_has_no_default_cache_key`) asserts the plugin does
> NOT set it.
>
> (The cited file was deleted 2026-12-26 — Plan #9 Task 9 removed
> `tests/unit/test_bifrost_semantic_cache_config.py` with the retired
> gateway's control plane.)
>
> **Implementing this phase as written would break a shipped test.** The task
> below that says "Set an explicit `default_cache_key`" is therefore not
> executable; the parenthetical alternative it offers — "or send
> `x-bf-cache-key` per request" — is the only live path, and it changes the
> phase's goal from "a shared default bucket" to "a per-request derived
> bucket".
>
> This phase's own cut rule has already fired, by decision rather than by
> measurement: "If Phase 5's shared-bucket hit rate stays at zero after the
> env change, ship Phases 1-4 and diagnose the bucket separately — do not
> gate the profile work on the cache work." The hit rate is known, and it is
> 0.4%. **The correct action is to drop Phase 5 and ship Phases 1-4**, or to
> re-aim it at a per-session derived bucket and record why the shared
> default bucket is not wanted. Do not execute the checklist below as
> written.

**Tasks**:

- [x] ~~Extend the `mcp-ctl.sh` server env blocks with the same
  `ONEIRIC_BIFROST_*` variables mahavishnu already has
  (`ENABLED=true`, `BASE_URL=http://127.0.0.1:8471/v1`,
  `CACHE_MODE=semantic`), so their `oneiric.adapters.llm.bifrost` path is
  live.~~ — **closed 2026-11-29, not built**: the `ONEIRIC_BIFROST_*` egress
  dies with the gateway (decision rule 10).
- [x] ~~Give the fleet a **shared** traffic class so the bucket resolves
  identically across servers (`mahavishnu/bifrost/cache_headers.py:     resolve_cache_bucket(traffic_class, principal)`).~~ —
  **closed 2026-11-29, not built**: `cache_headers.py` is deleted with the
  semantic cache (decision rule 1).
- [x] ~~Confirm the identity scope: Bifrost partitions entries by virtual key
  and user unless `disable_identity_scoping` is set. Either align the
  servers on one principal, or set `disable_identity_scoping: true` with
  the isolation cost recorded in the decision log. **Default: align the
  principal** — do not weaken scoping to buy a cache.~~ — **closed
  2026-11-29, not built**: the gateway's identity scoping goes with it.
- [x] ~~Set an explicit `default_cache_key`~~ — **superseded by
  `docs/decisions/2026-11-08-bifrost-cache-layers.md`; a shipped test
  asserts it must NOT be set.** Send `x-bf-cache-key` per request instead,
  with a bucket derived per session rather than a fleet-wide default. —
  **closed 2026-11-29, not built**.
- [x] ~~Add `mahavishnu bifrost cache-report --hours 24` (or extend
  `mahavishnu metrics bifrost`) showing hit rate per bucket, so the
  sharing is observable rather than assumed.~~ — **closed 2026-11-29, not
  built**: the `mahavishnu bifrost` CLI surface is removed by Task 9 of
  `docs/plans/2026-11-28-native-llm-routing-service-implementation.md`.
- [x] ~~Add a `oneiric` server env block (it is missing from `mcp-ctl.sh`
  entirely) so it participates in the same egress.~~ — **closed 2026-11-29,
  not built**: there is no shared egress to join.

**Exit criteria** (not met — the phase is closed, not satisfied):

- ~~All five Bodai servers appear in `mahavishnu bifrost cache-report` with a
  non-zero request count against the shared bucket.~~
- ~~A repeated prompt issued by two different servers produces one cache write
  and one hit, evidenced by `x-bifrost-cache-*` response headers in the
  Bifrost access log.~~
- ~~No server's LLM egress bypasses Bifrost.~~

#### Integration Contract — Phase 5 (void — the phase is closed)

- **Triggered from**: `mcp-ctl generate && mcp-ctl restart` for the env
  blocks; per-request `x-bf-cache-key` from `oneiric.adapters.llm.bifrost`.
- **Returns to / updates**: the `com.mcp.*` plists' `EnvironmentVariables`;
  Bifrost's semantic_cache plugin config (`default_cache_key`,
  `disable_identity_scoping`) in `config/bifrost/config.template.json` — which
  is a **seed only**; the SQLite `config_store` is authoritative, so the live
  change goes through `mahavishnu bifrost` or the Management API, never by
  editing `config/bifrost/config.json`.
- **Demonstrable by**: `mahavishnu bifrost cache-report --hours 24` shows a
  non-zero hit rate on the shared bucket; `curl -s http://127.0.0.1:8471/health`
  still returns `{"status":"ok"}`.
- **Rollback signal**: Bifrost error rate on any provider above 50% over 60s
  (the existing `MahavishnuBifrostLocalErrorRateHigh` alert shape) → unset
  `ONEIRIC_BIFROST_ENABLED` for the affected server and restart it.
- **Observability added**: per-bucket hit-rate and request-count series in the
  Bifrost dashboard, plus a `mahavishnu.bifrost.cache.hit` counter exported
  through the existing Prometheus registry.
- **Fulfils**: n/a — the phase is closed (2026-11-29): its requirement was withdrawn with the Bifrost gateway's retirement, so it delivers no declared requirement.

### Phase 6: Retire the aggregation path

**Goal**: the superseded plan is closed and its premise is recorded as
rejected, so nobody re-litigates it from the plan index.

**Tasks**:

- [x] Set the superseded plan's frontmatter to `status: superseded`,
  `role: superseded`, `superseded_by: docs/plans/2026-11-07-mcp-profile-groups-and-shared-llm-egress.md`,
  and add a short "Retired — and why" section citing this plan's §4.1–4.3. —
  present with `status: complete` (the plan-index lifecycle has no
  `superseded` status; retirement is `role: superseded` + `superseded_by`),
  `role: superseded`, `superseded_by` set, and the "RETIRED 2026-11-07 —
  superseded by …" section citing §4.1–4.3; `last_reviewed` refreshed to
  2026-12-26.
- [x] Record the decision in `docs/decisions/` — the tool-namespace constraint
  (`mcp__<server>__<tool>` is Claude Code's config-entry namespace; no
  gateway can inject it per-tool) is a durable architectural constraint, not
  a plan detail. — `docs/decisions/2026-11-07-mcp-tool-namespace-constraint.md`
  (listed in `docs/decisions/README.md`).
- [x] Confirm `config_mcp_clients` and `mcp_tool_logs` remain at 0 rows and
  that Pax's MCP config does not reference `http://127.0.0.1:8471/mcp`. —
  read-only queries: `config_mcp_clients` = 0 in `~/.config/bifrost/config.db`,
  `mcp_tool_logs` = 0 in `~/.config/bifrost/logs.db`; `.mcp.json`,
  `.pax/mcp_servers.json` and `~/.config/pydantic-ai-pax/mcp.json` contain no
  `8471`.
- [x] Re-run `python scripts/regenerate_plan_index.py` so the index reflects
  the supersession. — regenerated in the reconciled Phase 6 commit on
  `docs/mcp-plan-phase6-retirement` (`PLAN_INDEX.md` adds the new decision
  entry and line 402 shows `complete` / `superseded` for the old plan).

**Exit criteria**:

- `grep -rn "8471/mcp" .mcp.json .pax/mcp_servers.json` returns nothing (and
  a legacy-config sweep is optional cleanup, not this plan's target).
- The plan index shows the old plan as superseded with a pointer to this one.

#### Integration Contract — Phase 6

- **Triggered from**: `python scripts/regenerate_plan_index.py` after the
  frontmatter edit.
- **Returns to / updates**: `docs/plans/2026-10-19-bifrost-mcp-skills-aggregation.md`
  frontmatter, `docs/decisions/`, `docs/plans/PLAN_INDEX.md`.
- **Demonstrable by**: `grep -n "status:" docs/plans/2026-10-19-bifrost-mcp-skills-aggregation.md`
  shows `superseded`, and the regenerated index links it to this plan.
- **Rollback signal**: none — this phase only edits documentation; revert the
  commit.
- **Observability added**: none (documentation-only phase; stated explicitly
  per the template's convention).
- **Fulfils**: n/a — the phase retires the superseded aggregation plan in documentation only; no declared requirement names the retirement.

## 6. Required Code Changes

**New — mahavishnu**:

- [x] `mahavishnu/mcp/registry.py` — registry + profile loading and
  validation.
- [x] `mahavishnu/mcp/pax_config.py` — native Pax config serializer, profile
  activation, state, backups, logging and metric (2026-12-23; no MCPM).
- [x] `mahavishnu/cli/mcp_cli.py` — the `mahavishnu mcp` subcommand group.
- [x] `tests/unit/mcp/test_registry.py` — schema, validation, profile
  resolution.
- [x] `tests/unit/mcp/test_pax_config.py` — Pax schema/serializer tests.
- [x] `tests/unit/cli/test_mcp_cli.py` — list/profile/use/sync/status.
- [x] `tests/integration/test_mcp_profile_activation.py` — round trip against
  a scratch config file; asserts `url` survives and unrelated entries are
  untouched.

**Modified — mahavishnu**:

- [x] `mahavishnu/cli.py` — register the `mcp` subcommand group.
- [x] `pyproject.toml` — ~~add `mcpm` as a dependency~~ — **decided
  2026-12-23**: no MCPM dependency (not installed, no Pax client); native
  serializer in `mahavishnu/mcp/pax_config.py`.

**Modified — operator environment (outside this repo)**:

- [x] `~/.claude/scripts/mcp-launchd/mcp-ctl.sh` — profile values, `oneiric`
  entry, registry-derived arrays. (The Bifrost env blocks this list also named
  are removed with the gateway — Task 9 of
  `docs/plans/2026-11-28-native-llm-routing-service-implementation.md`.) —
  verified read-only 2026-12-26: the script derives `MCP_SERVERS` from
  `mahavishnu mcp launcher --view ctl` and env from `--view env` (external
  commits `2ef8d0f`, `b03a8c2`, `36ae166`); not modified from this repo
  (`~/.claude` is a separate repo).
- [x] `~/.claude/scripts/mcp-launchd/mcp-supervisor.sh` — `oneiric` entry. —
  verified read-only: derives `MCP_SERVERS` from
  `mahavishnu mcp launcher --view supervisor`, which includes `oneiric:8681`;
  the state file carries `oneiric` and per-server `tool_profile`.
- [x] ~~`config/bifrost/config.template.json` — semantic_cache
  `default_cache_key` (seed only; live store is authoritative).~~ —
  **closed 2026-11-29**: the whole `config/bifrost/` tree is deleted by
  Task 9 of the routing plan.

**Documentation**:

- [x] `config/mcp/README.md` — registry schema and Pax activation details.
- [x] `docs/decisions/2026-11-07-mcp-tool-namespace-constraint.md` — the
  constraint and its consequences. — added, and indexed in
  `docs/decisions/README.md`.
- [x] `CLAUDE.md` — the MCP server/tool-count figures are stale (161 live for
  mahavishnu, 496 across the five Bodai servers); correct them. — root
  `CLAUDE.md` is a pointer to `AGENTS.md`; corrected the full-profile count
  to 177 (27 inline core + 149 profile-gated + `discover_tools`) and the
  five-server fleet total to 513 in `AGENTS.md`, `README.md`,
  `docs/adr/0001-mahavishnu-niche.md`,
  `docs/mcp/MCP_TOOLS_{REFERENCE,SPECIFICATION}.md`, `docs/ECOSYSTEM.md`,
  `docs/architecture/{TOOL_PROFILE_RATIONALE,MEMORY_ARCHITECTURE}.md`, and
  noted the 513 figure in
  `docs/decisions/2026-11-08-mcp-tool-component-prefix-convention.md`.

## 7. Validation Matrix

| Check | Command | Expected | Evidence location |
|---|---|---|---|
| Registry parses | `mahavishnu mcp list` | every server with URL | terminal output |
| Profiles resolve | `mahavishnu mcp profile show web-dev` | members with URLs | terminal output |
| Per-upstream health | `mahavishnu mcp status` | per-server `reachable` column | terminal output |
| Activation diff | `mahavishnu mcp use web-dev --dry-run` | entry-level diff, no writes | terminal output |
| Activation writes | `mahavishnu mcp use web-dev --scope project` | target `.pax/mcp_servers.json` = profile members | file diff |
| Transport preserved | `grep '"url"' <target>.pax/mcp_servers.json` | `url` present, no `mcpm run` shims | file diff |
| Names unchanged | session tool list | `mcp__<server>__<tool>` unchanged | session transcript |
| Validator green | `python scripts/audit_requirements.py` | 0 orphans, 0 phantoms | terminal output |
| Validator green | `python -m pytest tests/integration/test_audit_requirements.py` | pass | terminal output |
| Tool surface bounded | `mahavishnu mcp list --tools` | mahavishnu 115 tools in-tree at `standard` (live 130; `full` 177) | terminal output |
| No stray MCP gateway | `grep -rn "8471/mcp" .mcp.json .pax/mcp_servers.json` | no matches | terminal output |
| No orphans | `python scripts/audit_orphans.py` | no new orphan symbols | terminal output |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| MCPM's client manager writes stdio shims instead of `url` entries | low | `to_client_format` (`mcpm/clients/base.py:299-310`) branches on server type; verified in source. Round-trip unit test asserts `url` survives (REQ-MCP-004). |
| MCPM writes user scope while the repo needs project scope | medium | Every manager accepts `config_path_override` (`claude_code.py:23-34`); `--scope project` selects the repo's `.mcp.json`. |
| Writing `.pax/mcp_servers.json` or `.mcp.json` dirties a machine-local config | medium | `.mcp.json` is gitignored; the default project target is `.pax/mcp_servers.json`. Writes are backed up to `<file>.bak`, only registry-named entries are owned, and unowned entries are preserved. |
| Profiles live in this repo but are consumed by fastblocks/splashstand | medium | Cross-repo read dependency. Mitigate by having each consumer repo check in its own generated `.mcp.json` and re-run `mahavishnu mcp sync` after a registry change; add a CI check for drift. |
| `mcpm` upgrades break the CLI | low | Pin `mcpm==2.15.0` in the dependency spec (the current `uv` receipt is unpinned); add a CI guard test like `test_bifrost_transport_version.py`. |
| ~~Shared cache weakens isolation between callers~~ | ~~medium~~ | Closed 2026-11-29 with Phase 5 — the gateway's identity scoping is deleted with it. |
| The four-table drift reappears | medium | REQ-MCP-009 makes the registry authoritative and the generators derive from it; a CI check asserts the arrays match the registry. |
| `standard` profile removes a tool a workflow depends on | medium | `discover_tools` remains registered; roll back per server by setting the profile back to `full` in the registry and re-running `mcp-ctl generate`. |
| The superseded plan is re-litigated from the index | low | Phase 6 records the namespace constraint as a decision, not a plan detail. |

## 9. Decision Rule

The plan is "done enough" when:

- **Phase 1**: `config/mcp/servers.yaml` and `config/mcp/profiles.yaml` parse,
  and every profile member resolves to a server entry.
- **Phase 2**: `mahavishnu mcp list|profile|status` work read-only against the
  registry and report per-server reachability.
- **Phase 3**: `mahavishnu mcp use web-dev` writes exactly the profile's
  members into Pax's MCP config as `url` entries, and the resulting Pax
  session's tool names are unchanged.
- **Phase 4**: every Bodai server runs at `standard` (or a documented
  alternative), `oneiric` is registered in both supervisor arrays, and the
  live tool count per server matches the registry.
- ~~**Phase 5**: all five Bodai servers appear in the Bifrost cache report with
  a non-zero shared-bucket hit rate.~~ — **closed 2026-11-29**; the phase and
  REQ-MCP-008 are withdrawn with the gateway's retirement.
- **Phase 6**: the superseded plan is marked superseded, the namespace
  constraint is recorded as a decision, and the plan index is regenerated.

Cut rules:

- ~~If Phase 5's shared-bucket hit rate stays at zero after the env change, ship
  Phases 1-4 and diagnose the bucket separately — do not gate the profile work
  on the cache work.~~ — **closed 2026-11-29**: Phase 5 is withdrawn outright,
  so the profile work is not gated on cache work by any measure.
- If Phase 3 cannot preserve `url` entries for Pax's MCP config format, ship
  that scope as "config not managed" rather than degrading it to stdio shims.
- If the registry's ownership rule (this repo vs. each consumer repo) cannot be
  settled, ship Phase 1 with the registry in this repo and treat per-repo
  `.mcp.json` generation as Phase 3's follow-up.

## References

- `docs/plans/2026-10-19-bifrost-mcp-skills-aggregation.md` — the superseded
  plan (Phase 2 aggregation and the Bifrost-MCP-gateway premise are retired).
- `docs/specs/2026-10-15-bifrost-gateway-wiring-design.md` — Bifrost LLM-side
  design; §4.1/§4.2 are superseded by `config/bifrost/README.md` and by the
  `llm_gateway` package deletion (commit `03146be0`).
- `config/bifrost/README.md` — authoritative record of Bifrost's live state,
  transport pin, and config-store authority. **Deleted with the gateway**
  (Task 9 of the routing plan); retained here as the record of the state it
  described.
- `mahavishnu/bifrost/cache_headers.py` — `x-bf-cache-key` /
  `resolve_cache_bucket` semantics. **Deleted with the semantic cache**
  (decision rule 1); retained here as the record of the semantics it
  implemented.
- `mahavishnu/core/skill_mcp_validator.py` — the exact-match `KNOWN_TOOLS`
  registry that makes tool renames build-breaking.
- `~/.claude/scripts/mcp-launchd/mcp-ctl.sh` — the server registry and the
  `TOOL_PROFILE=full` values. (The `ONEIRIC_BIFROST_*` env blocks it also
  carried are removed with the gateway.)
- `docs/decisions/wire-up-contract.md` — the Integration Contract policy this
  plan implements.
- `docs/decisions/mcp-backend-wiring-discipline.md` — per-feed health
  requirements satisfied by `mahavishnu mcp status`.
- MCPM — <https://mcpm.sh/> · <https://github.com/pathintegral-institute/mcpm.sh>
- Bifrost — <https://docs.getbifrost.ai/mcp/overview> ·
  <https://docs.getbifrost.ai/features/governance/virtual-keys> ·
  <https://github.com/maximhq/bifrost>
