---
status: complete
role: implementation
date: 2026-12-14
last_reviewed: 2026-12-28
superseded_by:
blocks_on: []
authorization: authorized
topic: host-integration-consolidation
related:
  - docs/decisions/2026-12-14-pax-only-worker-surfaces.md
  - docs/decisions/2026-12-19-pydantic-ai-pax-only-focus.md
  - docs/decisions/2026-12-18-execution-authorization-metadata.md
  - docs/decisions/2026-12-18-hook-surface-registry-path.md
  - docs/plans/2026-12-11-pax-main-harness-and-review-economics.md
  - docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md
  - docs/plans/2026-12-20-pax-constellation-layout.md
requirements:
  - id: REQ-HOSTINT-001
    title: "One merge-trigger implementation with thin host adapters"
    implementation_repo: mahavishnu, session-buddy, akosha, crackerjack, bodai
  - id: REQ-HOSTINT-002
    title: "Pax session-end merge trigger verified on the existing hook path"
    implementation_repo: mahavishnu
  - id: REQ-HOSTINT-003
    title: "Skill and agent catalogue published from one shared implementation"
    implementation_repo: mcp-common, mahavishnu, oneiric, session-buddy, akosha, crackerjack
  - id: REQ-HOSTINT-004
    title: "Instruction files canonicalized to AGENTS.md with a drift check"
    implementation_repo: mahavishnu, mcp-common, oneiric, session-buddy, akosha, crackerjack
  - id: REQ-HOSTINT-005
    title: "Legacy Claude merge adapters removed after the Pax trigger observation period"
    implementation_repo: mahavishnu, session-buddy, akosha, crackerjack
  - id: REQ-HOSTINT-006
    title: "CLAUDE.md pointers removed after a recorded harness-retirement decision"
    implementation_repo: mahavishnu, mcp-common, oneiric, session-buddy, akosha, crackerjack
---

# One Host Integration Per Surface, Hosted In mcp-common

**Goal:** Each of the three host integrations — the session-end merge trigger, the skill and agent catalogue, and the instruction files — has exactly one implementation that every Bodai repository shares, with a path that works from Pax.

**Status update (2026-12-28): `partial`.** Phases 1–4 have landed across
the six repositories: the shared merge trigger is in
`mahavishnu/core/merge_hook.py` with thin Claude adapters; the Pax
`.pax/hooks/hooks.json` trigger and missed-event detector are in place;
`mcp-common/mcp_common/skills_tools.py`/`agents_tools.py` and the single
signer are shared; `AGENTS.md` is canonical with `CLAUDE.md` a pointer and
`audit_instruction_drift.py` reporting none. Phases 5–6 are gated and
open (the four Claude merge adapters and the `.pax/hooks/agent-merge-on-end.py`
copy; the `CLAUDE.md` pointers and `QWEN.md` removal), each awaiting its
observation or recorded retirement decision.

**Status (2026-12-21):** activated by the operator on 2026-12-21. The row-by-row worker-registry review is complete (`docs/decisions/2026-12-14-pax-only-worker-surfaces.md`) and the execution hold is lifted for this plan. Durable-substrate checks (Herdr blocked-state, Homebrew-build and Pax session-store) remain tracked as phase-relevant evidence where a phase depends on the session substrate, not as a blanket hold. The 2026-12-19 Pax-only focus (`docs/decisions/2026-12-19-pydantic-ai-pax-only-focus.md`) sets the forward direction: Pax is the only harness the fleet supports going forward, and Claude Code is a host only until retired.

## 1. Outcome

The three things a Bodai repository does for its coding-agent host — run the merge trigger when a session ends, publish and install skills and agent definitions, and maintain the instruction files the host loads — are each implemented once. The other five repositories keep their own tool names and their own host directories only as thin adapters over that one implementation, and each of the three has a working path from Pax. No repository loses a working behaviour before its replacement has run beside it.

## 2. Goals

- One merge-trigger implementation, with a trigger that fires from a Pax session.
- One skill and agent catalogue, writing to a host-neutral root that Pax reads first.
- One instruction file per repository, the one Pax loads first.
- Each phase independently mergeable, behind its own approval, with the old path still working.

## 3. Non-Goals

- Not a change to what the merge trigger does. It still runs `mahavishnu.core.merge_to_main --no-push`, gated by `MAHAVISHNU_AUTO_MERGE`; only where it lives and how it is triggered change.
- Not the removal of any `terminal-*` worker, the merge-review pool or Bifrost. Those belong to `docs/decisions/2026-12-14-pax-only-worker-surfaces.md`.
- Not a migration of the operator's existing `~/.claude/skills` and `~/.claude/agents` content. The mirror keeps reading them; migrating them is a separate, operator-approved step.
- Not a consolidation of the MCP servers themselves. Every repository keeps its tool names.
- Technically independent of Task 17 (Pax opt-in pool workers) and the Herdr spike; the operator's durable-substrate evidence remains relevant where a phase depends on the session store.

## 4. Current Findings

Surveyed on 2026-12-14 and refreshed on 2026-12-21 against Pax `0.83.1.dev19+3bd97c5e34`; line counts are a dated snapshot.

In scope: 1,229 lines of merge hook, 345 of hook payload reader, 5,924 of catalogue code, 488 of signer code and 5,261 of instruction files.

### 4.1 Session-end merge trigger — five diverged copies (four Claude, one Pax)

| Repository | File | Lines | sha256 (first 8) |
|---|---|---|---|
| mahavishnu | `.claude/hooks/agent-merge-on-end.py` | 333 | bcb65d1f |
| session-buddy | `.claude/hooks/agent-merge-on-end.py` | 301 | 87d1d9e3 |
| akosha | `.claude/hooks/agent-merge-on-end.py` | 297 | 9e7cf19d |
| crackerjack | `.claude/hooks/agent-merge-on-end.py` | 298 | e7cced0b |
| mahavishnu (Pax) | `.pax/hooks/agent-merge-on-end.py` | 333 | current tracked copy |

- Every copy is wired as a `SessionEnd` hook in its repository's `.claude/settings.json` and invokes `python -m mahavishnu.core.merge_to_main --no-push`. Mahavishnu runs it with `$CLAUDE_PROJECT_DIR/.venv/bin/python3`; the other three with `uv run --python $CLAUDE_PROJECT_DIR/.venv/bin/python`.
- No two copies are identical: 84 differing lines between Mahavishnu and Session-Buddy, 96 between Mahavishnu and Akosha, 27 between Session-Buddy and Akosha. The differences read are docstrings, a parenthesised `except` clause and a `noqa` comment — drift from cosmetic edits, not behaviour.
- Each repository also carries a payload reader, `.claude/hooks/_hook_io.py`: 87 lines in Mahavishnu, the same 86 lines in Session-Buddy, Akosha and Crackerjack.
- **Pax already has a manifest-driven session-end path.** `.pax/hooks/hooks.json` registers `agent-merge-on-end.py` on `session_end`, and `.pax/home-assets/pax/plugins/harness_hooks.py` is the drop-in plugin that reads `.pax/hooks/hooks.json` and maps `session_end` to `on_session_end`. The plugin documents that `session_end` runs only on a real close (not reload/unload), so Phase 2 must verify/harden this path and test a normal close, an interrupted session and a kill. The terminal-status plugin notes that a Pax killed before `on_session_end` can leave stale state; the watcher fallback remains available if the event is missed.

### 4.2 Skill and agent catalogue — six implementations, five signers

| Repository | Modules | Lines |
|---|---|---|
| mahavishnu | `mahavishnu/mcp/tools/agents_tools.py` (293), `mahavishnu/mcp/tools/skill_tools.py` (353), `mahavishnu/core/skill_registry.py` (147), `scripts/publish_agents.py` (811) | 1,604 |
| mcp-common | `mcp_common/skills_tools.py` (424), `mcp_common/agents_tools.py` (461) | 885 |
| oneiric | `oneiric/mcp/agents_tools.py` (406) | 406 |
| session-buddy | `session_buddy/mcp/tools/agents_tools.py` (341), `session_buddy/mcp/tools/skill_tools.py` (400), `session_buddy/mcp/tools/installer_cache.py` (397) | 1,138 |
| akosha | `akosha/mcp/tools/agents_tools.py` (370), `akosha/mcp/tools/skill_tools.py` (320), `akosha/mcp/tools/ecosystem_skills.py` (622) | 1,312 |
| crackerjack | `crackerjack/mcp/tools/agent_registry.py` (287), `crackerjack/mcp/tools/skill_registry.py` (292) | 579 |

- The catalogue is partially migrated. `scripts/publish_agents.py`, `.pax/hooks/bodai-agent-mirror.py` and `.pax/home-assets/manifest.json` already target `.agents` roots (`~/.agents/agents` / `~/.agents/skills`); `mahavishnu/mcp/tools/agents_tools.py` and `skill_tools.py` still expose the older `~/.claude` paths, and no skills installer exists yet (Pax-only adoption Phase U covers that work). `mahavishnu/core/skill_registry.py` is an in-memory promotion/rollback registry, not a publishing implementation.
- `skills_signer/verify.py` exists in five repositories: 98 lines in Mahavishnu, Oneiric, Session-Buddy and Crackerjack, 96 in Akosha.

### 4.3 Instruction files — up to three per repository, none identical

| Repository | CLAUDE.md | QWEN.md | AGENTS.md |
|---|---|---|---|
| mahavishnu | 1,133 | 248 | 268 |
| mcp-common | 676 | — | 31 |
| oneiric | 642 | 185 | 48 |
| session-buddy | 634 | — | 40 |
| akosha | 687 | — | 63 |
| crackerjack | 434 | 138 | 50 |

- The code that maintains them is spread out. `scripts/stamp_version.py` rewrites a version line in `CLAUDE.md` in both Crackerjack (line 66) and Oneiric (line 65). Crackerjack's release audit checks that the `CLAUDE.md` version and coverage claims match `pyproject.toml` and `.coverage-ratchet.json` (`crackerjack/checks/release_audit.py:6-7`). `scripts/converge_line_length.py` and `scripts/_frontmatter_apply_C1.py` list the three files as targets in Crackerjack and Session-Buddy. Akosha's `tests/test_doc_drift.py` pins tool counts and environment variables against its README and `CLAUDE.md`.
- Session-Buddy's doctor has a health check that reads a hard-coded `~/.claude/settings.local.json` (`session_buddy/doctor.py:355-368`).
- `.claude/CLAUDE.md` is a pointer/supplement to `AGENTS.md`, and `.pax/home-assets/AGENTS.md` is the global instruction layer published to `~/.agents/AGENTS.md`; both are in scope notes for Phase 4.

### 4.4 What Pax loads

From the installed `pydantic-ai-pax` 0.83.1.dev19+3bd97c5e34 (line anchors below were recorded on 0.81.0 and must be re-verified against the installed version):

- Instruction files: `AGENTS.md`, then `CLAUDE.md` — "the first of these it finds" in the start folder, its parents and its subfolders (Pax workspace-trust lookup order).
- Skill folders, in order: `~/.agents/skills`, `~/.claude/skills`, `.agents/skills`, `.claude/skills`. The first skill with a name wins, so a repository cannot shadow a personal skill (Pax coder plugin).
- Agent folders: `.agents/agents`, `.claude/agents`, `.codex/agents`, in the project and in the home directory (Pax workspace trust and coder plugin).
- The first start in a folder asks whether to trust its instruction files, skills and agent folders, and remembers the answer per repository.
- Project settings live in `.pax/settings.json` (Pax project settings).

## 5. Design

### 5.1 Merge trigger

1. Move the body into Mahavishnu as a host-neutral entry point — `python -m mahavishnu.core.merge_hook` — that reads a session payload on stdin and runs the same `merge_to_main --no-push` logic. The four Claude copies become adapters of fewer than 30 lines that translate their host's event and exit code; the Pax copy is registered as an adapter over the same entry point.
2. Harden the existing Pax path in `.pax/hooks/hooks.json` and `.pax/home-assets/pax/plugins/harness_hooks.py` rather than adding a second plugin. Phase 2 measures a normal exit, an interrupted session and a kill; if the event proves unreliable, the fallbacks are a `turn_end` command hook with an idle debounce and a Mahavishnu-owned watcher that sees a Pax session go idle.
3. Delete the four Claude adapters and their `SessionEnd` wiring, and retire the duplicate Pax hook copy, only after the shared trigger has fired correctly on real sessions for an agreed period.

### 5.2 Catalogue

1. `mcp_common.skills_tools`, `mcp_common.agents_tools` and one `skills_signer` become the implementation. The publish root is `~/.agents/skills` and `~/.agents/agents` — host-neutral, and first in Pax's order — with a mirror to `~/.claude/skills` and `~/.claude/agents` while Claude Code is still a host. Preserve the existing `.agents` targets already used by `publish_agents.py`, the Pax mirror and the home-assets manifest.
2. The other five repositories keep their tool names as thin re-exports, and their tests keep asserting the same tool behaviour. Name the installer path in this phase; `mcp_common` owns the implementation and one pinned release per phase.
3. One verification path: the single signer in mcp-common. Coordinate Phase 3 with adoption Phase U (`2026-11-28-pydantic-ai-adoption-surface-completion.md`), the `.agents` sync in `2026-12-11-pax-main-harness-and-review-economics.md`, and `publish_home_assets.py` in `2026-12-20-pax-constellation-layout.md`.

### 5.3 Instruction files

1. `AGENTS.md` becomes the canonical, hand-maintained file in each repository; `.claude/CLAUDE.md` is accounted for as a pointer/supplement, and the global `.pax/home-assets/AGENTS.md` layer is explicitly out of the per-repository canonicalization.
2. `CLAUDE.md` becomes a short pointer to `AGENTS.md` for as long as Claude Code is a host. `QWEN.md` is deleted only after a recorded Qwen-harness retirement decision; Phase 4 does not make that decision itself.
3. The scattered stampers, audits and drift tests collapse into one drift check — `scripts/audit_instruction_drift.py` — that reads `AGENTS.md`, owned by the same shared package as the catalogue.
4. Session-Buddy's doctor check reads its settings path from configuration instead of the hard-coded one.

## 6. Phases

| Phase | Change | Repositories | Gate before the next phase |
|---|---|---|---|
| 0 | This plan is reviewed; nothing changes | — | Operator approved activation and lifted the hold on 2026-12-21; durable-substrate checks remain tracked where a phase depends on the session store |
| 1 | Merge trigger: one implementation and thin adapters, behaviour unchanged; update the fleet hook-surface registry | mahavishnu, session-buddy, akosha, crackerjack, bodai | The Claude `SessionEnd` path still runs a real merge in all four repositories and the hook-surface drift test passes |
| 2 | Pax merge trigger: harden the existing `.pax/hooks/hooks.json` + `harness_hooks.py` path; test normal exit, interrupted session and kill | mahavishnu | A Pax session that ends runs the merge trigger once, and only once, with the missed-event detector recording exceptions |
| 3 | Catalogue: `~/.agents` root with a `~/.claude` mirror, five re-exports, one signer, named installer | mcp-common and the other five | Each repository's list and install tools return what they returned before, for both roots; `scripts/check_mcp_tool_surface.py --fixture tests/fixtures/mcp_surface/tools_list.json` passes |
| 4 | Instruction files: `AGENTS.md` canonical, `CLAUDE.md` a pointer, `QWEN.md` removal conditional on a recorded retirement decision, one drift check, the doctor path from configuration | six | Pax started in each repository loads the intended instructions, `python scripts/audit_instruction_drift.py` reports none, and the doctor test proves no hard-coded settings path |
| 5 | Delete the four Claude merge adapters, their wiring and the duplicate Pax hook copy | four plus mahavishnu | Phase 2 has run with no missed and no duplicate trigger for an agreed period (at least 20 real sessions or 7 days) |
| 6 | Delete the `CLAUDE.md` pointers | six | A recorded retirement decision says Claude Code is no longer a host for these repositories |

### 6.1 Requirement map

| Phase | Fulfils |
|---|---|
| 1 | `REQ-HOSTINT-001` |
| 2 | `REQ-HOSTINT-002` |
| 3 | `REQ-HOSTINT-003` |
| 4 | `REQ-HOSTINT-004` |
| 5 | `REQ-HOSTINT-005` |
| 6 | `REQ-HOSTINT-006` |

## Progress Notes

### 2026-12-28 — Phase 5 gate assessment (not met; observation restarted)

Phase 2 landed at `1664addb5` on 2026-12-24 22:15 PST. Since then the hook
state has recorded 37 transcript-bearing real sessions and 12 entries in
`missed_session_ends.jsonl`, all on 2026-12-28; none of the 12 has a
transcript, so they were sessions that exited before starting a turn. The
missed-event detector was treating those empty startup markers as missed
sessions.

Fix applied to the Phase-2 plugin: the session marker now carries
`turn_started`; `on_turn_start` marks it true; the detector discards a dead
`turn_started: false` marker without recording a missed session_end. Real
sessions (one or more turns) still leave a marker the detector catches if
the process is killed. The 12 historical entries remain in the state log.

At this point Phase 5 was **held**: the gate in §6 requires no missed and no
duplicate trigger for 20 real sessions or 7 days. No Claude adapter had been
deleted.

### 2026-12-28 — Phase 6 gate assessment (not met; operator decision required)

No recorded retirement decision states that Claude Code is no longer a host
for these repositories. `docs/decisions/2026-12-19-pydantic-ai-pax-only-focus.md`
sets the forward direction only and leaves retirement timing separate; a
Claude Code session is still live on this host. Phase 6 remains held until
the operator records that decision.

### 2026-12-28 — Phase 5 complete: Claude merge adapters removed

The operator accepted the observation evidence (37 transcript-bearing real
sessions since Phase 2, zero-turn misses fixed) and authorized Phase 5. The
four `.claude/hooks/agent-merge-on-end.py` adapters (mahavishnu, session-buddy,
akosha, crackerjack) and their `.claude/settings.json` `SessionEnd` wiring
were deleted, together with the duplicate Pax adapter
`.pax/hooks/agent-merge-on-end.py`. `.pax/hooks/hooks.json` now invokes
`python -m mahavishnu.core.merge_hook` directly. The fleet hook-surface
registry (`bodai/config/hook-surface.yaml`) is updated and the live-tree
sync test verifies it. `REQ-HOSTINT-005` is fulfilled.

### 2026-12-28 — Phase 6 draft decision filed (still held)

Per the operator's instruction to draft only, a draft decision
`docs/decisions/2026-12-28-claude-code-host-retirement.md` is filed in
mahavishnu. Phase 6 remains held until that decision is recorded active; the
`CLAUDE.md` pointers in all six repositories remain in place.

### 2026-12-28 — Phase 6 complete; Qwen retirement executed

The operator approved `docs/decisions/2026-12-28-claude-code-host-retirement.md`
(now active) and directed removal of the repository-level `CLAUDE.md` pointers
and stale `QWEN.md` files. Removed `CLAUDE.md` from all six repositories (plus
mahavishnu's `.claude/CLAUDE.md` and crackerjack's `docs/guides/CLAUDE.md`) and
`QWEN.md` from mahavishnu, crackerjack, and oneiric. The Qwen retirement is
recorded in `docs/decisions/2026-12-28-qwen-harness-retirement.md`. Updated
`mcp_common.instruction_drift` so an absent `CLAUDE.md` is clean after the
retirement, while a present pointer must still be exact. `REQ-HOSTINT-006` is
fulfilled; the plan is complete. The legacy home `~/.claude` and `~/.qwen`
copies were left untouched.

## 7. Verification

- **Phase 1:** a real SessionEnd in each of the four repositories runs the merge trigger through the new entry point — one run each, not a suite. Each adapter's diff is under 30 lines; `bodai/tests/test_hook_surface_sync.py` passes with the registry updated.
- **Phase 2:** a normal exit and an interrupted session each produce exactly one trigger; a killed Pax is recorded with either one event or zero events plus the missed-event detector, and the watcher fallback is enabled if zero is observed. `pytest` against the `.pax/hooks` + `harness_hooks` path covers both outcomes.
- **Phase 3:** for each repository, list and install through that repository's own tool name against `~/.agents` and `~/.claude`; signatures verify through the single signer; tool names are unchanged; `python scripts/check_mcp_tool_surface.py --fixture tests/fixtures/mcp_surface/tools_list.json` passes for Mahavishnu.
- **Phase 4:** `AGENTS.md` and the pointer load in Pax from a clean start; `python scripts/audit_instruction_drift.py` reports no drift; the doctor test proves the settings path is configuration-derived; `rg -n "/Users/[^/]+" session-buddy/session_buddy` returns nothing.
- **Every phase:** the repository's own quality gate passes on the branch before merge.

## 8. Risks and Rollback

- **A missed merge on session end** would strand a finished branch. Mitigation: the Pax trigger runs beside the Claude one (Phase 2) before anything is deleted (Phase 5). Rollback: restore the adapter and the `SessionEnd` entry from git; the entry point stays.
- **A Pax killed before `on_session_end` runs sends no event.** A crash or `SIGKILL` would skip the merge. Mitigation: Phase 2 tests a kill; if the event is missed, either the watcher option covers it or a Mahavishnu-side check at the next start finds branches with no merge record. Rollback: disable the `session_end` entry in `.pax/hooks/hooks.json` or revert `harness_hooks.py`.
- **The catalogue root change** could make a skill invisible to a host that reads only `~/.claude`. Mitigation: the mirror writes both roots. Rollback: point the root back to `~/.claude`.
- **The instruction-file change** could drop guidance a host silently depended on. Mitigation: `CLAUDE.md` stays as a pointer until the Claude host is retired, and the drift check compares what each host would load against the canonical file. Rollback: restore from git.
- **Shared-package coupling:** six repositories depending on one implementation means one bug reaches all six. Mitigation: one `mcp-common` release per phase with a pinned floor, and adapters thin enough to revert to a local implementation.
- **Rollback signals by phase:** Phase 1 restore the pre-change Claude adapter; Phase 2 disable the `.pax/hooks/hooks.json` entry or revert `harness_hooks.py`; Phase 3 repoint the publish root/mirror; Phase 4 restore instruction files from git; Phase 5 restore deleted adapters; Phase 6 restore pointers from git.

## 9. Expected Effect

- Merge trigger: about 1,000 lines fewer (five current copies, approximately 1,900 lines; one implementation plus thin adapters after).
- Catalogue and signer: roughly 4,500 lines fewer (6,412 today; the mcp-common implementation plus five thin re-exports after). The exact figure depends on how much of each module is behaviour and how much is tool registration.
- Instruction files: 571 lines of `QWEN.md` go outright. The net size of `CLAUDE.md` and `AGENTS.md` depends on the content review in Phase 4 and is not estimated here.

## 10. Open Questions

- Does `on_session_end` run under every way a Pax session can end, including a kill and a closed terminal? The existing `harness_hooks.py` real-close constraint is the baseline; Phase 2 decides whether the watcher fallback is needed.
- When do the remaining non-Pax harnesses (Qwen, Claude Code) retire? `docs/decisions/2026-12-19-pydantic-ai-pax-only-focus.md` sets the forward target to Pydantic AI and Pax; retirement timing remains a separate decision. Removing `QWEN.md` and the `CLAUDE.md` pointers depends on it.
- Who owns moving the operator's content from `~/.claude/skills` and `~/.claude/agents` to `~/.agents`, and does the mirror stay indefinitely or for a fixed period? This is a Phase 3 operator decision; content migration itself remains a non-goal.
- Does the catalogue consolidation absorb Akosha's `ecosystem_skills` (listing across the ecosystem), or does that stay in Akosha as a separate surface? Phase 3 treats it as a separate surface until the operator says otherwise.

These open questions are phase decisions, not activation blockers: Phase 2 decides the kill behavior, Phase 3 owns catalogue mirror/scope decisions, and Phase 4/6 gate deletion on a recorded harness-retirement decision.
