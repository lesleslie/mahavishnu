---
status: active
role: canonical
kind: decision
date: 2026-11-28
last_reviewed: 2026-11-28
superseded_by:
topic: mcp-run-tool-callability
title: "The crackerjack MCP run-tools cannot run anything; prose must name the CLI"
---

# The MCP Run-Tools Cannot Run Anything

> **Partly superseded on 2026-11-28.** The run tools now run — see
> [Status](#status). The title records the decision as it was made.

## Context

An agent file that tells a model how to run the quality gates is only
useful if the thing it names actually runs. Two tools the markdown estate
named were checked against the live servers on 2026-11-28, and neither one
ran.

**1. `mcp__crackerjack__crackerjack_run` is not served at all.** The
crackerjack server exposes 53 tools; the name is not among them, and it is
not in the checked-in surface snapshot either. It was removed, not
profile-gated — the plan that recorded its removal,
`docs/plans/2026-11-07-mcp-tool-disambiguation.md` §4.11, required exactly
that distinction before anything was renamed, and the answer is *gone*.

**2. Its two replacements are both non-functional, and they fail
differently.** Measured live over MCP HTTP on 2026-11-28:

| Tool | What it does | Why it is not a substitute |
|---|---|---|
| `crackerjack_run_stage` | returns `{"error": "Workflow orchestration removed in Phase 2 (legacy runtime removal). Will be reimplemented in Phase 3 (Oneiric integration).", "success": false}` | The body is a literal `return` of that string. It runs no stage. Note that the MCP envelope reports `isError: false`, so a caller that only checks the envelope sees a *successful* call carrying a failure payload. |
| `crackerjack_execute` | returns `{"job_id": "38d60400", "status": "running"}` | The job id is orphaned: the next `crackerjack_get_job_progress("38d60400")` answers `{"error": "Job 38d60400 not found"}`. The caller has no result and no way to get one. This has been the behaviour since at least 2026-09-14. |

So the plan's replacement table (`crackerjack_run` →
`crackerjack_run_stage`) points at a tool that provably does nothing.
Renaming to it would have been worse than the stale reference: the agent
would get a green-looking MCP call carrying a failure.

**3. The working path is the CLI.** `crackerjack run -v -f` (fast hooks),
`-v` (fast + comprehensive) and `-v -t` (plus tests) all run. The repo's own
merge gate invokes the CLI: `CRACKERJACK_INVOCATION = "crackerjack run -v -f "` in `mahavishnu/core/merge_to_main.py`.

**4. The Mermaid MCP server was uninstalled on 2026-09-09** — recorded in
`docs/diagrams/DIAGRAM_REGENERATION.md`, which names mermaid-cli as the
replacement path. No `mermaid` server appears in the live surface or the
snapshot. What the fleet can still do is **validate** a mermaid block:
`crackerjack docs check-mermaid` (lexer-only via `mermaid.parse()`; no
Chromium needed) and the repo guard `tests/test_mermaid_renders.py`, which
passes 17/17. **Rendering** to PNG or SVG needs mermaid-cli's `mmdc`, which
drives Chromium through Puppeteer — and no Chromium is installed here, so
`mmdc` fails with `browserType.launch: Executable doesn't exist`.

## Decision rule

**1. Prose that names a way to run something must name a way that runs.**

An agent file, a skill body, or a document that tells a model to "run the
quality gates" names the CLI. Not a tool whose body returns a hard-coded
error, and not a tool whose job id is orphaned.

**2. A tool that returns a failure payload with `isError: false` is
treated as a failure.**

The MCP envelope's error flag is not the signal. The payload is. A caller
that reads only the envelope will believe a stub succeeded.

**3. `crackerjack_run_stage` was not a rename target; as of 2026-11-28 it
runs.**

Before 2026-11-28 the tool returned a literal failure payload and
`crackerjack_execute` orphaned its job id, so neither could be a rename
target for `crackerjack_run`: renaming to a stub would have been worse
than the stale reference it replaced. Both were fixed the same day (see
[Status](#status)) — the cause was the uninitialised server context, not
the tools.

The run tools are now a working MCP path over the same gates, so prose
*may* name them. Rule 1 still makes the CLI the gate path, because the
merge gate invokes the CLI and a document that says "run the gates"
should name the command the gate actually runs.

**4. Mermaid work validates; it does not promise rendering.**

The agent that writes mermaid produces fenced blocks and validates them
with `crackerjack docs check-mermaid`. Rendering is named as conditional on
a Chromium runtime, because it is.

**5. The allowlist is checked against the surface, in both directions.**

`KNOWN_TOOLS` in `mahavishnu/core/skill_mcp_validator.py` is
hand-maintained and drifts in both directions: a dead tool stays listed (so
a broken reference is never reported) and a new live tool stays unlisted
(so a live reference is reported as stale). On 2026-11-28 it held one dead
tool and was missing 26 live ones, so it reported a false "clean" on the
exact defect it exists to catch. Both halves are now pinned by
`tests/unit/test_config_validator_mcp.py::TestKnownToolsTracksTheSurface`
against `tests/fixtures/mcp_surface/tools_list.json`.

## Cross-references

- `docs/plans/2026-11-07-mcp-tool-disambiguation.md` §4.11 — the table
  this decision corrects.
- `docs/decisions/2026-11-08-mcp-tool-component-prefix-convention.md` —
  why a reference may be spelled bare or component-prefixed.
- `scripts/generate_tool_alias_inventory.py` — reports broken references
  across the markdown estate; it found the six this decision fixes.
- `mahavishnu/core/merge_to_main.py` — the CLI invocation the merge gate
  already uses.

## Status

Rule 1 through 4 are implemented: the six broken references in the agent
estate now name the CLI (`crackerjack run -v -t`), a live MCP tool
(`crackerjack_get_stage_status`), or the mermaid validator. Rule 5 is
implemented for the markdown estate.

**Superseded in part, 2026-11-28.** Both crackerjack-repo items below
were fixed in the crackerjack repository the same day; the decision's
rules stand, but the "not done" list is empty.

- `crackerjack_run_stage` now runs the stage it names and returns a job
  id; `crackerjack_execute` no longer orphans its job id. The cause of
  the orphan was not the tools: `MCPServerContext.initialize()` was
  never called, so the progress directory was never created and every
  progress write failed inside a swallowed `except`. The server now owns
  its context through a FastMCP lifespan. See
  `crackerjack/docs/decisions/2026-11-28-mcp-run-path-runs.md`.
- The `crackerjack` wheel now ships `crackerjack/bin/` and
  `crackerjack/data/`, so `crackerjack docs check-mermaid` works from a
  site-packages install. The release is still the operator's.

Rule 1 still holds: prose names the **CLI** for running the gates. The
MCP run tools are an additional path over MCP, not the gate.
