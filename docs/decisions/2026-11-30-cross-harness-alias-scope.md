---
status: active
role: canonical
kind: decision
date: 2026-11-30
last_reviewed: 2026-11-30
topic: cross-harness-alias-scope
title: "The Crow-alias rule governs code that runs outside Claude Code, not an agent's tools: frontmatter"
---

# Cross-Harness Alias Scope

## Context

The root `CLAUDE.md` carries a section, "Cross-harness tool aliases (any
MCP harness)", that maps the Claude-Code-only built-ins `Read`, `Write`,
`Edit`, `WebFetch` and `Bash` onto their Crow equivalents `mcp__crow__read`,
`mcp__crow__write`, `mcp__crow__edit`, `mcp__crow__web_fetch` and
`mcp__crow__terminal`. The built-ins are Claude-Code-specific; the Crow tools
are reachable from any MCP client. The mapping is sound, with one caveat the
table now states: `mcp__crow__terminal` is **one-shot** — each call runs a
fresh `bash -c`, so cwd and env do not persist the way Claude Code's `Bash`
does.

The **scope** the section stated was not. Its parenthetical named
"agents defined in `.claude/agents/`" among the surfaces whose code should
use the Crow equivalents, with no statement of what a definition's
`tools:` frontmatter means. A reader could reasonably conclude that a
definition's `tools:` list should carry `mcp__crow__read` rather than
`Read`.

A second ambiguity was fixed alongside it. `mcp__crow__*` is the **crow-mcp**
stdio server; this repository's own HTTP server exposes the same capabilities
under a **different prefix**, `mcp__bodai-crow__*`, on
`http://localhost:8693/mcp` — see `docs/runbooks/BODAI_CROW_SERVER.md` — and
`mahavishnu/terminal/adapters/crow.py` proxies there. The section now names
both, so an alias written from this table is matched to the server that
actually serves it.

That reading is wrong, and it was wrong in practice. A definition's
`tools:` frontmatter is a **Claude Code permission list**: Claude Code
resolves those names against its own built-in tool registry, so it names
Claude Code built-ins by design. Measured over `.claude/agents/` on
2026-11-30:

- **47** files declare no `tools:` key at all and inherit the full tool set.
- At the first measurement (**63** files on disk) **16** declared one:
  **13** named only Claude Code built-ins (`Read`, `Grep`, `Glob`, `Bash`,
  `Write`, `Edit`), and **3** also named a served MCP tool
  (`mahavishnu-orchestrator`, `pool-router-agent`, `workflow-monitor`).
  At the second measurement (**58** files) five built-ins-only definitions
  had been deleted by a concurrent session, leaving **11** that declare
  one — **8** built-ins only, the same **3** naming a served MCP tool.
- **0** declare anything that is neither a Claude Code built-in nor an
  `mcp__` tool.
- **0** use a `mcp__crow__*` alias anywhere — frontmatter or body.

The absolute counts are a point-in-time measurement and the file set is
in flux; the two invariants the decision rests on are the last two
bullets, and they held at both measurements.

The useful rule is the one the practice already follows, and it is about
the **code a definition writes**, not the definition itself. Separately,
**15** agent bodies name `mcp__…` tools (`database-operations-specialist`
names `mcp__mahavishnu__mahavishnu_kv_put` and
`mcp__akosha__akosha_analyze_trends` in its Ecosystem section, among
others). That is a call to a tool the server actually serves — a
different thing from substituting a Crow alias for a Claude Code
built-in.

One further fact, recorded because it bounds the rule's reach: **no file
in the repository outside `CLAUDE.md` itself uses `mcp__crow__read`,
`mcp__crow__write`, `mcp__crow__edit`, `mcp__crow__web_fetch` or
`mcp__crow__terminal`.** The
`crow` terminal adapter (`mahavishnu/terminal/adapters/crow.py`) calls
crow-mcp's one-shot `terminal` tool through its own client rather than
through a spelled-out `mcp__crow__` alias. The rule is currently
documentation with no live instance; that is a reason to state its scope
precisely, not a reason to delete it.

## Decision rule

1. **The rule governs code whose consumer may not be Claude Code.**
   Scripts, hooks, slash commands, MCP server code, the `crow` terminal
   adapter, and code a definition in `.claude/agents/` writes for such a
   host call `mcp__crow__read` / `mcp__crow__write` / `mcp__crow__edit` /
   `mcp__crow__web_fetch` / `mcp__crow__terminal`.
2. **The rule does not govern a definition's own `tools:` frontmatter.**
   That is a Claude Code permission list and names Claude Code built-ins
   by design. A Crow alias never appears there.
3. **Naming a served MCP tool is not alias substitution.** A
   definition's `tools:` frontmatter or body may name any tool the server
   actually serves (`mcp__mahavishnu__…`, `mcp__akosha__…`). That is a
   call to a real tool, and it is unaffected by this rule.
4. **The default stays the built-ins.** Reach for the Crow equivalents
   only where portability is a requirement. `mcp__crow__edit` is fuzzy,
   not an exact-match replace, so use the built-in `Edit` for precise
   patches.

The canonical statement of the rule is the "Cross-harness tool aliases"
section of the repository root `CLAUDE.md`. This file records the scope
decision that section now carries; where the two disagree, `CLAUDE.md`
is the statement of the rule and this file is the reasoning.

## Status

Active — 2026-11-30. The scope amendment landed in the root `CLAUDE.md`
the same day. No agent definition was changed: the practice the amendment
describes was already the practice, so nothing had to be rewritten to
conform to it.
