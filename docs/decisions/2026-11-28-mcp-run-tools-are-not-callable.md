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

## Context

An agent file that tells a model how to run the quality gates is only
useful if the thing it names actually runs. Two tools the markdown estate
named were checked against the live servers on 2026-11-28, and neither one
runs.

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
merge gate invokes the CLI: `CRACKERJACK_INVOCATION = "crackerjack run -v
-f "` in `mahavishnu/core/merge_to_main.py`.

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

**3. `crackerjack_run_stage` is not a rename target.**

Any prose that pointed at `crackerjack_run` points at the CLI instead.
`crackerjack_run_stage` stays until the Phase 3 runtime replaces the stub
with a real implementation — at which point it becomes a candidate, and
this decision is revisited.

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

Two things are **not** done, and both are in the crackerjack repository:

- `crackerjack_run_stage` still returns the Phase 2 stub, and
  `crackerjack_execute` still orphans its job id. Until one of them works,
  the MCP path for running the gates stays unusable.
- The `crackerjack` wheel does not ship `crackerjack/bin/`, so
  `crackerjack docs check-mermaid` fails from a site-packages install with
  `FileNotFoundError: validate-mermaid.mjs not found`. It works from a
  source checkout. The file is present in the repository at
  `crackerjack/bin/validate-mermaid.mjs`; it is simply not packaged.
