# CLAUDE.md

This file supplements [AGENTS.md](../AGENTS.md) for Claude Code. Use the shared guide for plan readiness, worktree and merge rules, and validation.

## What Matters

- The repo is organized around `.claude/agents/`, `.claude/hooks/`, and `.claude/skills/` — the workflow playbooks are the 19 skills under `.claude/skills/` that carry a `risk:` field; a skill's `name:` is its directory's name. There is no `.claude/commands/` directory: every capability is either an MCP tool or a skill.
- Prefer the workflow catalog when you need help choosing a multi-step process.
- Use specialized agents and tools only when they materially reduce risk or coordination cost.
- Keep changes aligned with the repo-local guidance in `AGENTS.md`.
- **MiniMax-modeled Claude Code sessions lack `TodoWrite`, `Grep`, `Glob`, `MultiEdit`, `BashOutput`, `KillShell`, `NotebookRead`, and `SlashCommand`** (the upstream proxy doesn't advertise them). See `../CLAUDE.md` § "Missing built-in tools in MiniMax-modeled Claude Code sessions" for the substitution table (`mcp__crackerjack__crackerjack_search_code`, `mcp__akosha__akosha_search_code_patterns`, etc.).

## Session Notes

- Session startup and status are managed by repo scripts and centralized MCP configuration.
- Settings are intended to stay local and configuration-driven, not hard-coded.
- Runtime verbosity and debug controls are available through dedicated commands.

## Validation

- `python scripts/agent_metadata_audit.py`
- `python scripts/tool_frontmatter_validator.py`

## Decisions

Repo-local decisions and policy live in `docs/decisions/`. Use this
directory when a non-trivial choice needs to be recorded for future
contributors — typically a policy that future code, frontmatter, or
docs must respect.

**When to add a file here:**

- A change introduces a recurring rule (e.g. "no speculative
  `required_scripts:` entries") that future contributors will need
  to know.
- A reviewer repeatedly has to explain the same tradeoff — write it
  down so the next reviewer doesn't have to.
- A script or frontmatter reference points at something that
  intentionally does not exist, and the reason for the absence
  should not be lost.

**When to use `docs/adr/` instead:** `docs/adr/` is for
architectural decisions — choices that affect the structure or
long-term direction of the system (e.g. "MCP-first design",
"oneiric for config"). Use ADRs when the decision is about *what
to build*; use this directory when the decision is about *how to
operate within the current build*.

**File shape:** one file per topic. A short header (`## Context`,
`## Decision rule`, `## Status`) is enough; full ADR-style structure
is not required. See `docs/decisions/removed-scripts.md` for an example.

**Index:** `docs/decisions/README.md` lists the current files.

## Principles

1. Keep instructions short and specific.
2. Favor reusable files over duplicated guidance.
3. Treat archived or backup content as non-primary context.
4. Preserve the MCP-first structure of the repo.

## Working Style

- **Primary language**: Python
- **Implementation work** (algorithms, data structures, refactoring): Show reasoning through code — sketches, examples, tests — then summarize.
- **Architecture work** (design, trade-offs, requirements): Lead with written analysis before proposing code.

## Usage Guidelines

- Always use IDE diagnostics to validate code after implementation if available
- Make as few edits as possible by batching related changes together
- Always put implementation plans in a markdown document for review and reference

## Summary

This repository represents a comprehensive AI-assisted development environment with:

- **58 active ecosystem agents** — 48 Bodai-curated specialists, 7 mycelium-core reviewers promoted into this repo (`security-auditor`, `sre-engineer`, `backend-developer`, `ux-researcher`, `nlp-engineer`, `ml-engineer`, `frontend-developer`), and 3 global-scope specialists promoted in (`quality-strategist`, `pool-router-agent`, `workflow-monitor`); retired agents are archived *outside* the agents dir, at `~/.claude/.archive/agents-removed/`
- **43 skills** in `.claude/skills/` — 24 general skills plus the workflow playbooks below
- **19 production-ready workflows** (100% active, zero deprecated)
- **17 MCP servers** providing enhanced capabilities
- **88% coverage floor** enforced by the test suite (`--cov-fail-under=88`)

The ecosystem covers every aspect of modern software development from simple scripts to enterprise-scale systems. Generic language/framework specialists are provided by the `mycelium-core` plugin (119 agents); the 48 curated agents cover Bodai-specific components and stack specialists not in mycelium-core. Seven mycelium-core reviewers are additionally promoted into this repo, so the phase-boundary review gate (`task-orchestration-review`) resolves its roster without the plugin installed, and three global-scope specialists serving this repo's own components are promoted in so a fresh clone resolves them.

The repo-local Markdown agents and skills do not require the marketplace for discovery. Plugin-provided specialists, tools, hooks, and permission settings are separate; verify what the active harness loads before relying on them.
