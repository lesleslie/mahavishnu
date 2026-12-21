---
status: draft
role: implementation
date: 2026-12-14
last_reviewed: 2026-12-21
superseded_by:
blocks_on: []
execution_hold: true
authorization: operator_required
topic: host-integration-consolidation
---

# One Host Integration Per Surface, Hosted In mcp-common

**Goal:** Each of the three host integrations — the session-end merge trigger, the skill and agent catalogue, and the instruction files — has exactly one implementation that every Bodai repository shares, with a path that works from Pax.

**Status (2026-12-21):** the operator has held every phase. The row-by-row worker-registry review is complete (`docs/decisions/2026-12-14-pax-only-worker-surfaces.md`); the remaining gate is durable-substrate evidence — Herdr's blocked-state, Homebrew-build and Pax session-store checks are still outstanding, and the durable substrate is not yet chosen. The 2026-12-19 Pax-only focus (`docs/decisions/2026-12-19-pydantic-ai-pax-only-focus.md`) sets the forward direction: Pax is the only harness the fleet supports going forward, and Claude Code is a host only until retired. Nothing starts until the operator lifts the hold.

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
- Not dependent on Task 17 (Pax opt-in pool workers) or on the Herdr spike.

## 4. Current Findings

Surveyed on 2026-12-14 by reading each repository's files. Line counts are `wc -l`.

In scope: 1,229 lines of merge hook, 345 of hook payload reader, 5,924 of catalogue code, 488 of signer code and 5,261 of instruction files.

### 4.1 Session-end merge trigger — four diverged copies

| Repository | File | Lines | sha256 (first 8) |
|---|---|---|---|
| mahavishnu | `.claude/hooks/agent-merge-on-end.py` | 333 | bcb65d1f |
| session-buddy | `.claude/hooks/agent-merge-on-end.py` | 301 | 87d1d9e3 |
| akosha | `.claude/hooks/agent-merge-on-end.py` | 297 | 9e7cf19d |
| crackerjack | `.claude/hooks/agent-merge-on-end.py` | 298 | e7cced0b |

- Every copy is wired as a `SessionEnd` hook in its repository's `.claude/settings.json` and invokes `python -m mahavishnu.core.merge_to_main --no-push`. Mahavishnu runs it with `$CLAUDE_PROJECT_DIR/.venv/bin/python3`; the other three with `uv run --python $CLAUDE_PROJECT_DIR/.venv/bin/python`.
- No two copies are identical: 84 differing lines between Mahavishnu and Session-Buddy, 96 between Mahavishnu and Akosha, 27 between Session-Buddy and Akosha. The differences read are docstrings, a parenthesised `except` clause and a `noqa` comment — drift from cosmetic edits, not behaviour.
- Each repository also carries a payload reader, `.claude/hooks/_hook_io.py`: 87 lines in Mahavishnu, the same 86 lines in Session-Buddy, Akosha and Crackerjack.
- **Pax can fire on session end, but only from a plugin.** The default-enabled `hooks` plugin runs commands from a `hooks` table in `.pax/settings.json` for `before_tool`, `after_tool`, `turn_start` and `turn_end` only, so a command hook cannot see a session end (`_docs/PLUGINS.md`, "Lifecycle hooks: commands from settings"). The plugin API does have one: `SessionEnd` — "Pax is quitting, or this plugin is being unloaded" (`plugins/__init__.py:961`) — delivered through `on_session_end`, which seven built-in plugins already implement (`timers`, `terminal_status`, `cdp_browser`, `aoe`, `mcp`, `compaction`, `logfire`). The merge trigger for Pax is therefore a small plugin, not a settings entry. One limit to test: the terminal-status plugin documents that a Pax killed before `on_session_end` runs leaves its last state behind, so a crash or `SIGKILL` skips the event.

### 4.2 Skill and agent catalogue — six implementations, five signers

| Repository | Modules | Lines |
|---|---|---|
| mahavishnu | `mahavishnu/mcp/tools/agents_tools.py` (293), `mahavishnu/mcp/tools/skill_tools.py` (353), `mahavishnu/core/skill_registry.py` (147), `scripts/publish_agents.py` (811) | 1,604 |
| mcp-common | `mcp_common/skills_tools.py` (424), `mcp_common/agents_tools.py` (461) | 885 |
| oneiric | `oneiric/mcp/agents_tools.py` (406) | 406 |
| session-buddy | `session_buddy/mcp/tools/agents_tools.py` (341), `session_buddy/mcp/tools/skill_tools.py` (400), `session_buddy/mcp/tools/installer_cache.py` (397) | 1,138 |
| akosha | `akosha/mcp/tools/agents_tools.py` (370), `akosha/mcp/tools/skill_tools.py` (320), `akosha/mcp/tools/ecosystem_skills.py` (622) | 1,312 |
| crackerjack | `crackerjack/mcp/tools/agent_registry.py` (287), `crackerjack/mcp/tools/skill_registry.py` (292) | 579 |

- All six write to `~/.claude/skills` and `~/.claude/agents`; every module in the table contains those literals. None mentions `.agents`.
- `skills_signer/verify.py` exists in five repositories: 98 lines in Mahavishnu, Oneiric, Session-Buddy and Crackerjack, 96 in Akosha.

### 4.3 Instruction files — up to three per repository, none identical

| Repository | CLAUDE.md | QWEN.md | AGENTS.md |
|---|---|---|---|
| mahavishnu | 1,131 | 248 | 254 |
| mcp-common | 676 | — | 31 |
| oneiric | 642 | 185 | 48 |
| session-buddy | 634 | — | 40 |
| akosha | 687 | — | 63 |
| crackerjack | 434 | 138 | 50 |

- The code that maintains them is spread out. `scripts/stamp_version.py` rewrites a version line in `CLAUDE.md` in both Crackerjack (line 66) and Oneiric (line 65). Crackerjack's release audit checks that the `CLAUDE.md` version and coverage claims match `pyproject.toml` and `.coverage-ratchet.json` (`crackerjack/checks/release_audit.py:6-7`). `scripts/converge_line_length.py` and `scripts/_frontmatter_apply_C1.py` list the three files as targets in Crackerjack and Session-Buddy. Akosha's `tests/test_doc_drift.py` pins tool counts and environment variables against its README and `CLAUDE.md`.
- Session-Buddy's doctor has a health check that reads a hard-coded `/Users/les/.claude/settings.local.json` (`session_buddy/doctor.py:355-368`).

### 4.4 What Pax loads

From the installed `pydantic-ai-pax` 0.81.0:

- Instruction files: `AGENTS.md`, then `CLAUDE.md` — "the first of these it finds" in the start folder, its parents and its subfolders (`runtime/workspace_trust.py:35`).
- Skill folders, in order: `~/.agents/skills`, `~/.claude/skills`, `.agents/skills`, `.claude/skills`. The first skill with a name wins, so a repository cannot shadow a personal skill (`builtin_plugins/coder.py:70-72`).
- Agent folders: `.agents/agents`, `.claude/agents`, `.codex/agents`, in the project and in the home directory (`runtime/workspace_trust.py:39`, `builtin_plugins/coder.py:182-188`).
- The first start in a folder asks whether to trust its instruction files, skills and agent folders, and remembers the answer per repository (`_docs/README.md`).
- Project settings live in `.pax/settings.json` (`config/project_settings.py:22`).

## 5. Design

### 5.1 Merge trigger

1. Move the body into Mahavishnu as a host-neutral entry point — `python -m mahavishnu.core.merge_hook`, or a `mahavishnu merge-hook` subcommand — that reads a session payload on stdin and runs the same `merge_to_main --no-push` logic. The four copies become adapters of fewer than 30 lines that translate their host's event and exit code.
2. Build the Pax trigger as a small Pax plugin that runs the trigger in `on_session_end` (§4.1). If the event proves unreliable, the fallbacks are a `turn_end` command hook with an idle debounce and a Mahavishnu-owned watcher that sees a Pax session go idle. Phase 2 starts with the plugin and measures a normal exit, an interrupted session and a kill.
3. Delete the four Claude adapters and their `SessionEnd` wiring only after the Pax trigger has fired correctly on real sessions for an agreed period.

### 5.2 Catalogue

1. `mcp_common.skills_tools`, `mcp_common.agents_tools` and one `skills_signer` become the implementation. The publish root becomes `~/.agents/skills` and `~/.agents/agents` — host-neutral, and first in Pax's order — with a mirror to `~/.claude/skills` and `~/.claude/agents` while Claude Code is still a host.
2. The other five repositories keep their tool names as thin re-exports, and their tests keep asserting the same tool behaviour.
3. One verification path: the single signer in mcp-common.

### 5.3 Instruction files

1. `AGENTS.md` becomes the canonical, hand-maintained file in each repository.
2. `CLAUDE.md` becomes a short pointer to `AGENTS.md` for as long as Claude Code is a host. `QWEN.md` is deleted when the Qwen harness is retired.
3. The scattered stampers, audits and drift tests collapse into one drift check that reads `AGENTS.md`, owned by the same shared package as the catalogue.
4. Session-Buddy's doctor check reads its settings path from configuration instead of the hard-coded one.

## 6. Phases

| Phase | Change | Repositories | Gate before the next phase |
|---|---|---|---|
| 0 | This plan is reviewed; nothing changes | — | The operator approves the scope and the order; held on 2026-12-15 until the row review and the substrate evidence are in |
| 1 | Merge trigger: one implementation and four thin adapters, behaviour unchanged | mahavishnu, session-buddy, akosha, crackerjack | The Claude `SessionEnd` path still runs a real merge in all four repositories |
| 2 | Pax merge trigger plugin: build, then test a normal exit, an interrupted session and a kill | mahavishnu | A Pax session that ends runs the merge trigger once, and only once |
| 3 | Catalogue: `~/.agents` root with a `~/.claude` mirror, five re-exports, one signer | mcp-common and the other five | Each repository's list and install tools return what they returned before, for both roots |
| 4 | Instruction files: `AGENTS.md` canonical, `CLAUDE.md` a pointer, `QWEN.md` removed, one drift check, the doctor path from configuration | six | Pax started in each repository loads the intended instructions, and the drift check reports none |
| 5 | Delete the four Claude merge adapters and their wiring | four | Phase 2 has run with no missed and no duplicate trigger for the agreed period |
| 6 | Delete the `CLAUDE.md` pointers | six | Claude Code is no longer a host for these repositories |

## 7. Verification

- **Phase 1:** a real SessionEnd in each of the four repositories runs the merge trigger through the new entry point — one run each, not a suite. Each adapter's diff is under 30 lines.
- **Phase 2:** the trigger fires exactly once per ended Pax session, checked against one session that ends normally and one that is interrupted. A killed Pax is checked too: the event is either absent and detected as absent, or present.
- **Phase 3:** for each repository, list and install through that repository's own tool name against `~/.agents` and `~/.claude`. Signatures verify through the single signer. Tool names are unchanged, and `scripts/check_mcp_tool_surface.py` still passes for Mahavishnu.
- **Phase 4:** `AGENTS.md` and the pointer load in Pax from a clean start. The drift check reports no drift. `rg -n "/Users/les" session-buddy/session_buddy` returns nothing.
- **Every phase:** the repository's own quality gate passes on the branch before merge.

## 8. Risks and Rollback

- **A missed merge on session end** would strand a finished branch. Mitigation: the Pax trigger runs beside the Claude one (Phase 2) before anything is deleted (Phase 5). Rollback: restore the adapter and the `SessionEnd` entry from git; the entry point stays.
- **A Pax killed before `on_session_end` runs sends no event.** A crash or `SIGKILL` would skip the merge. Mitigation: Phase 2 tests a kill; if the event is missed, either the watcher option covers it or a Mahavishnu-side check at the next start finds branches with no merge record. Rollback: disable the plugin in Pax's plugin settings.
- **The catalogue root change** could make a skill invisible to a host that reads only `~/.claude`. Mitigation: the mirror writes both roots. Rollback: point the root back to `~/.claude`.
- **The instruction-file change** could drop guidance a host silently depended on. Mitigation: `CLAUDE.md` stays as a pointer until the Claude host is retired, and the drift check compares what each host would load against the canonical file. Rollback: restore from git.
- **Shared-package coupling:** six repositories depending on one implementation means one bug reaches all six. Mitigation: one `mcp-common` release per phase with a pinned floor, and adapters thin enough to revert to a local implementation.

## 9. Expected Effect

- Merge trigger: about 1,000 lines fewer (1,574 today; one implementation plus four adapters after).
- Catalogue and signer: roughly 4,500 lines fewer (6,412 today; the mcp-common implementation plus five thin re-exports after). The exact figure depends on how much of each module is behaviour and how much is tool registration.
- Instruction files: 571 lines of `QWEN.md` go outright. The net size of `CLAUDE.md` and `AGENTS.md` depends on the content review in Phase 4 and is not estimated here.

## 10. Open Questions

- Does `on_session_end` run under every way a Pax session can end, including a kill and a closed terminal? Phase 2 decides whether the watcher fallback is needed.
- When do the remaining non-Pax harnesses (Qwen, Claude Code) retire? `docs/decisions/2026-12-19-pydantic-ai-pax-only-focus.md` sets the forward target to Pydantic AI and Pax; retirement timing remains a separate decision. Removing `QWEN.md` and the `CLAUDE.md` pointers depends on it.
- Who owns moving the operator's content from `~/.claude/skills` and `~/.claude/agents` to `~/.agents`, and does the mirror stay indefinitely or for a fixed period?
- Does the catalogue consolidation absorb Akosha's `ecosystem_skills` (listing across the ecosystem), or does that stay in Akosha as a separate surface?
