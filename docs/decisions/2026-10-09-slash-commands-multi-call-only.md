---
status: active
role: canonical
kind: decision
date: 2026-10-09
last_reviewed: 2026-11-28
superseded_by:
topic: slash-commands-multi-call-only
---

# Slash Commands Are for Multi-Call Workflows Only

## Context

Slash commands (`/<x>`) and MCP tools (`mcp__x__y`) are two independent
surfaces in Claude Code and every other MCP-capable harness. MCP tools
are the cross-harness portable API — they work in Claude Code, Cursor,
Windsurf, Cline, and any future MCP client without modification. Slash
commands are Claude Code-specific (and partially portable to a few
harnesses that have their own slash-command systems, but with divergent
syntax). The Bodai ecosystem's stated goal is harness-agnostic operation
(see `2026-08-24-bodai-mcp-routing-pattern.md`); the cross-harness
surface is the MCP tool.

A 1:1 slash command — a file whose entire body says "use this MCP tool" —
adds zero capability on top of the MCP tool it wraps. It does add:

- **Staleness risk.** The MCP tool evolves (new params, renamed fields);
  the markdown file drifts unless someone hand-syncs the description.
- **Discoverability tax.** A user asking for the capability can invoke
  the MCP tool directly via a natural-language prompt — Claude picks
  the right `mcp__x__y` from its tool description. The slash command
  hides the same capability behind a separate, hand-named route that
  has to be remembered.
- **Cross-harness inconsistency.** The slash command disappears in
  Cursor; the MCP tool stays. Two parallel surfaces for the same
  capability, one portable, one not.
- **The "is it user-driven or model-driven?" confusion.** A slash
  command is a user invocation; an MCP tool is a model invocation.
  When the two paths exist, neither has clear ownership.

The third surface — **skills** — already covers the auto-triggered
guidance role: tell Claude *when* to use the tools. The system prompt
already lists `mahavishnu-status` and `bodai-status` as skills, not
slash commands. The architecture is consistent at the skill layer; the
slash-command layer is the inconsistency.

## Decision rule

A slash command file in `~/.claude/commands/`, `<repo>/.claude/commands/`,
or `<repo>/commands/` is **justified only when** it orchestrates ≥2
distinct tool calls in a deterministic sequence the user wants to drive.

**Forbidden:** any slash command that wraps a single MCP tool call —
regardless of whether the file's frontmatter advertises one or more
tools. A wrapper around one tool is always a single-tool wrapper, no
matter how many sibling tool names appear in `allowed-tools:`
documentation noise.

**Required pattern for 1:1 wrappers:** remove the file. The MCP tool
itself is the capability. Users invoke via natural-language prompt;
Claude dispatches via the tool's description.

**Required pattern for genuine orchestrations:** keep the file, but
ensure the orchestration is real — at least two distinct tool invocations
or a multi-step bash sequence, not a single `mcp__x__y` call with
surrounding prose.

**Required pattern for methodology:** a file that carries a *methodology*
rather than an orchestration — a playbook the model follows, with no tool
calls of its own — is not a slash command either. It is a skill. There is
no MCP tool that can hold it: a tool is a callable function with a schema,
a playbook is a narrative. See the audit correction below, which records
the case this rule originally missed.

**Discovery surface:** when a user wants a tool to be discoverable,
write a skill (auto-triggered context, cross-harness where supported),
not a slash command. Skills are the cross-harness layer that complements
MCP tools; slash commands are a Claude Code-specific UX convenience.

## Status of the existing fleet (audit 2026-10-09)

Fifteen 1:1 wrappers existed on 2026-10-09. All were slated for deletion:

| File | Wrapped MCP tool | Repo |
|---|---|---|
| `~/.claude/commands/checkpoint.md` | `mcp__session-buddy__session_buddy_checkpoint` | (user-level) |
| `~/.claude/commands/start.md` | `mcp__session-buddy__session_buddy_start` | (user-level) |
| `~/.claude/commands/end.md` | `mcp__session-buddy__session_buddy_end` | (user-level) |
| `akosha/commands/akosha-search.md` | `mcp__akosha__akosha_search_all_systems` | akosha |
| `akosha/commands/akosha-analyze.md` | `mcp__akosha__akosha_analyze_imports` | akosha |
| `legacy-mcp/commands/legacy-get.md` | `mcp__mahavishnu__mahavishnu_kv_get` (1 tool) | legacy-mcp |
| `legacy-mcp/commands/legacy-put.md` | `mcp__mahavishnu__mahavishnu_kv_put` (1 tool) | legacy-mcp |
| `session-buddy/commands/session-buddy-checkpoint.md` | `mcp__session-buddy__session_buddy_checkpoint` | session-buddy |
| `session-buddy/commands/session-buddy-end.md` | `mcp__session-buddy__session_buddy_end` | session-buddy |
| `session-buddy/commands/session-buddy-start.md` | `mcp__session-buddy__session_buddy_start` | session-buddy |
| `crackerjack/commands/crackerjack-init.md` | `mcp__crackerjack__crackerjack_init` | crackerjack |
| `crackerjack/commands/crackerjack-run.md` | `mcp__crackerjack__crackerjack_execute` | crackerjack |
| `crackerjack/commands/crackerjack-status.md` | `mcp__crackerjack__crackerjack_get_comprehensive_status` | crackerjack |
| `mailgun-mcp/commands/mailgun-send.md` | `mcp__mailgun__send_message` | mailgun-mcp |
| `porkbun-domain-mcp/commands/porkbun-domain-pricing.md` | `mcp__porkbun-domain__get_pricing` | porkbun-domain-mcp |

> **Deletion status (2026-11-28).** Twelve of the fifteen wrappers above
> are gone — the `akosha`, `session-buddy`, `crackerjack`, `mailgun-mcp`,
> `porkbun-domain-mcp` and `legacy-mcp` entries. **Three user-level
> wrappers remain, and the deletion is unexecuted for them**:
> `~/.claude/commands/checkpoint.md`, `~/.claude/commands/start.md` and
> `~/.claude/commands/end.md` still exist, and each is a verbatim 1:1
> wrapper — "Please use the `mcp__session-buddy__session_buddy_checkpoint`
> tool to …". They are forbidden by the rule above (a slash command that
> wraps a single MCP tool call), and removing them is still outstanding.

The remaining slash command files in the fleet (≈30 per-MCP-server
orchestrations in css-mcp, excalidraw-mcp, graphics-mcp, langsmith-mcp,
mailgun-mcp, neo4j-mcp, opera-cloud-mcp, penpot-api-mcp, porkbun-dns-mcp,
raindropio-mcp, spline-mcp, synxis-crs-mcp, synxis-pms-mcp, unifi-mcp
plus the multi-call mahavishnu workflows in
`mahavishnu/.claude/commands/{bodai-status,merge-to-main,run}.md`,
`mahavishnu/commands/mahavishnu-status.md`, the verbose toggles, and
the full `workflows/` tree) all bundle ≥2 distinct tool calls and
remain.

## Audit correction (2026-11-28)

The 2026-10-09 fleet audit above was **wrong about the mahavishnu
`workflows/` tree**, and the error changed what the rule said.

**What the audit claimed.** The remaining files — "the multi-call
mahavishnu workflows in `mahavishnu/.claude/commands/{bodai-status,merge-to-main,run}.md`,
`mahavishnu/commands/mahavishnu-status.md`, the verbose toggles, and the
full `workflows/` tree" — "all bundle ≥2 distinct tool calls and remain."

**What the tree actually contained.** All eighteen files under
`.claude/commands/workflows/` contain **zero** tool references — no
`mcp__`, no `Workflow(`, no `Bash`. They are methodology playbooks:
*When to use / Workflow / Output / Approval*. The audit classified them as
orchestrations because they lived in a directory of commands, not because
anyone counted their tool calls.

**Why the rule did not cover them.** The rule has two cases — 1:1 wrapper
(delete it) and genuine orchestration (keep it). A playbook fits neither.
It is not a wrapper, because there is no MCP tool it wraps; and it is not
an orchestration, because it invokes nothing. The rule's own logic had no
answer for it, and the audit papered over the gap by asserting a
tool-call count that was never true.

**The third case.** A file carrying methodology rather than orchestration
is a **skill**. Claude Code already surfaces `.claude/commands/**` as
skills, so the playbooks were double-exposed; moving them to
`.claude/skills/<slug>/SKILL.md` makes the declared home match how they
actually behave, and preserves every invocation name.

**The layout has to be flat, and that is not obvious.** Claude Code's
project skill loader reads `.claude/skills/*/SKILL.md` and **nothing
deeper**. A nested layout — `.claude/skills/workflows/<category>/<slug>/SKILL.md`
— leaves every playbook on disk and absent from the catalogue: a silent
capability loss. The first attempt at this move used the nested layout
and was corrected after a live `claude -p` session listed zero
playbook skills. The playbooks now sit **one level** under
`.claude/skills/`, with the invocation name in the `name:`
frontmatter field. (Those names changed on 2026-12-11: a skill's name is
now its directory's name, so the second harness can load them too.) A
test pins the depth, because a future reshuffle would fail the same way
— quietly.

**The fleet state after the correction.** The Bodai core six now hold
**zero** slash commands:

| Capability | Before | After |
|---|---|---|
| Cross-component activity | `.claude/commands/bodai-status.md` (a Python program in markdown) | `mahavishnu_get_bodai_status` MCP tool + a `bodai-status` skill |
| Merge cycle | `.claude/commands/merge-to-main.md` (documentation over a module) | `mahavishnu_merge_to_main` MCP tool + the SessionEnd hook |
| Jot lifecycle | `.claude/commands/jot.md` (10 CLI wrappers) | the fifteen `mahavishnu_jot_*` MCP tools + a `jot` skill |
| 18 methodology playbooks | `.claude/commands/workflows/**` | `.claude/skills/<slug>/SKILL.md` (flat, one level — same invocation names) |

The `*-mcp` integration servers keep their command files. Verified: they
are genuine multi-call orchestrations — `css-mcp/commands/css-audit-project.md`
declares three `allowed-tools` and has a conditional fallback branch — so
they satisfy the rule as written.

**Two live defects found along the way.** The audit checked whether files
existed, not whether they were *true*:

1. `crackerjack_list_slash_commands` advertised `/crackerjack: run`,
   `/crackerjack: status` and `/crackerjack: init` after all three were
   deleted in `31326eec`. An agent following that catalogue would invoke
   commands that do not exist. The fix replaces the hardcoded catalogue
   with a live enumeration of the served tool surface. **It lives in the
   `crackerjack` repository**, on that repo's branch
   `fix/phantom-slash-command-catalogue` — it is not part of the
   mahavishnu change, and until it merges the phantom catalogue is still
   what `crackerjack` serves.
2. `.claude/skills/mahavishnu-status/SKILL.md` pointed at
   `.claude/commands/mahavishnu-status.md`, a path that never existed,
   and instructed the agent to invoke a `/mahavishnu:status` slash command
   that was never registered. The skill now names the MCP tools it was
   standing in for.

**The rule that survives.** A command file must either orchestrate real
tool calls, or carry methodology. The first earns the file; the second
earns a skill. A file that does neither is a wrapper, and a wrapper's
capability already exists somewhere else — find it, or write it.

## Future additions

When adding a new slash command:

1. **First question:** does this need to be user-invoked? If no, write
   a skill instead.
2. **Second question:** does this orchestrate ≥2 tool calls? If no,
   it's a 1:1 wrapper — write nothing, the MCP tool is the API.
3. **Third question (only after the first two pass):** does this need
   to be Claude Code-specific, or could it be a skill (cross-harness)?
   If cross-harness suffices, write a skill.
4. **Only if all three pass:** write a slash command, with the
   orchestration clearly documented in the body.

## Cross-references

- **Spec (cross-harness surface rationale):** this decision
  operationalizes the harness-agnostic goal stated in
  `2026-08-24-bodai-mcp-routing-pattern.md`.
- **Memory (auto-triggered layer):** the system prompt's existing
  skill listings for `mahavishnu-status` and `bodai-status` are the
  cross-harness complement to MCP tools. Slash commands are deliberately
  not in that layer.
- **Sibling decision (worktree convention):** the trunk-based
  workflow at `2026-10-03-trunk-based-agent-review.md` is the route
  for removing the 1:1 wrappers above; this decision establishes the
  *what*, the workflow establishes the *how*.
