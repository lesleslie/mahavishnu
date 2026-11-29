---
status: active
role: canonical
kind: decision
date: 2026-11-28
last_reviewed: 2026-11-28
superseded_by:
topic: discover-tools-contract
title: "The fleet serves three different discover_tools contracts; the envelope is the target"
---

# The `discover_tools` Contract Divergence

## Context

Every Bodai core server exposes a tool named `discover_tools`. Until
2026-11-28 that was assumed to be one tool. There are three
implementations of it, and they return two different shapes.

Measured against the live servers on 2026-11-28 (`tools/list` over MCP
HTTP), and against `tests/fixtures/mcp_surface/tools_list.json`:

| Server | Contract | Signature | Implementation |
|---|---|---|---|
| mahavishnu | **envelope** | `query`, `capability` | its own, inline in `mahavishnu/mcp/server_core.py:1611` |
| akosha | **list** | `query` | mcp-common's `apply_tool_profile` |
| crackerjack | **list** | `query` | mcp-common's `apply_tool_profile`, with `crackerjack_discovery` as the filter |
| session-buddy | **list** | `query` | mcp-common's `apply_tool_profile` |
| oneiric | *not served* | — | — |

Two shapes are in service:

- **Envelope** — a dict with `loaded_tools`, `not_loaded_tools`,
  `loaded_count`, `not_loaded_count`, `total_known` and a `hint`.
- **List** — a list of `{name, description, inputSchema}` entries, with a
  `group` key where the server supplies one.

A caller that assumes one breaks on the other. `mcp__akosha__discover_tools()`
returns a JSON array; `mcp__mahavishnu__discover_tools()` returns an object.
Neither shape is wrong; they are different contracts under one name.

Three further facts sharpen this:

1. **mcp-common already has the canonical implementation, and mahavishnu
   does not use it.** `mcp_common/baseline_tools.py::register_baseline_tools`
   registers the envelope contract and its docstring says it is "the
   entrypoint every Bodai core server calls at boot". Mahavishnu registers
   its own inline copy instead — `grep register_baseline_tools mahavishnu/`
   returns nothing. The library's canonical implementation has **one** user
   in the fleet, not zero: `session_buddy/mcp/tools/profiles.py:102`
   imports it, `:257` puts it in `REGISTRATION_MAP`, and `:329` puts it in
   `SESSION_BUDDY_MANDATORY_GROUPS`, so it is mounted at every profile
   tier. Its envelope never reaches the wire anyway, because a later
   `remove_tool("discover_tools")` in
   `mcp_common/tools/dispatch.py:242-252` takes the tool out and
   re-registers the list contract over it — a materially different fact,
   with a materially different fix.
2. **The `capability="ready"` gate is a no-op in mcp-common.** Its
   docstring promises "the routable-worker snapshot from
   `mcp_common.health.DependencyConfig`", but the implementation never
   reads `DependencyConfig` and never adds a worker snapshot — it echoes
   the parameter and mentions the behaviour in the `hint`. Mahavishnu's own
   implementation does add `routable_workers`, so the gate is real there
   and decorative in the library.
3. **mcp-common's list contract is the older path.** The envelope is
   described as canonical and the list registration lives in the profile
   dispatch, whose job is applying a tool profile, not defining a
   discovery contract.

This is pre-existing: it predates the 2026-11-28 slash-command
consolidation, which touched none of it.

## Decision rule

**1. The envelope is the target contract. The list contract is legacy.**

Every Bodai core server ends up serving the envelope: `loaded_tools`,
`not_loaded_tools`, `total_known`, `hint`.

**2. `mcp_common.baseline_tools.register_baseline_tools` is the single
implementation of that contract.**

A server registers the envelope by calling it — not by copying it. Where a
server needs to add to the envelope (mahavishnu's `routable_workers`), it
extends the library rather than replacing it.

**3. A server that serves no `discover_tools` is a defect, not a
simplification.**

Oneiric serves none today. Its MCP server is the fleet's foundation layer
and is reachable from any MCP client; a client that cannot ask it what it
can do is a client that guesses.

**4. A capability gate that does nothing must be removed, not documented.**

If `capability="ready"` cannot produce a routable-worker snapshot on a
given server, the parameter must not be advertised there. Advertising a
gate that always no-ops teaches callers to send a parameter that changes
nothing.

**5. `discover_tools` may not gain a bypass parameter.**

The same reasoning as the merge tool applies: the tool's identity is
caller-supplied, so a default any caller can flip is not a mitigation.
The convergence work must not introduce a "give me the raw list" flag to
paper over the shape difference.

## Migration

Not yet implemented. The fleet's servers are the blast radius, and the
change crosses four repositories. Note that
`docs/plans/2026-11-07-mcp-tool-disambiguation.md` currently records the
opposite for mahavishnu — its §Phase-2 table marks "mahavishnu keeps its
own `discover_tools`" as done, which it is not: the migration is still
**pending**, and it also crosses an operator-gated mcp-common version bump
(step 1 below). In order:

1. **mcp-common** — make `capability="ready"` real, or drop the parameter
   from `register_baseline_tools`. Decide which, then bump the version.
   The version bump is the operator's.
2. **mahavishnu** — replace the inline `discover_tools` in
   `mahavishnu/mcp/server_core.py` with `register_baseline_tools`, and
   move the `routable_workers` extension into mcp-common so it is shared
   rather than duplicated. Keep the known-tool universe as
   `known_tool_names=TOOL_VERSIONS.keys()`, which is what
   `not_loaded_tools` reports against today.
3. **akosha, crackerjack, session-buddy** — stop registering the list
   contract through `apply_tool_profile`; register the envelope
   instead. Each one's discovery filter (akosha's profile-aware hint,
   crackerjack's `crackerjack_discovery` group labels) has to survive the
   move, so these are not a mechanical swap.
4. **oneiric** — register the envelope. Its lean shape ("currently
   registered tools" as the known universe) is already what
   `register_baseline_tools` defaults to.

Each step is separately revertable, and each one changes a response shape,
so each needs its own consumer check.

## Cross-references

- **Sibling decisions:**
  - `2026-11-08-mcp-tool-component-prefix-convention.md` — why a
    reference may be spelled bare or component-prefixed, which is what
    makes the drift check in
    `scripts/generate_tool_alias_inventory.py` able to accept either.
  - `2026-11-12-mcp-tool-description-required.md` — the same reasoning
    applied to descriptions: a tool a model cannot choose is a tool that
    is not really registered.
- **The drift check:** `scripts/generate_tool_alias_inventory.py` reports
  each server's `discover_tools` contract in the table it renders, so
  this divergence cannot go unnoticed again.
- **mcp-common:** `mcp_common/baseline_tools.py`,
  `mcp_common/tools/dispatch.py`.

## Status

The divergence stands. Rule 1 through 5 are the target; none of them is
implemented. The fleet surface snapshot
(`tests/fixtures/mcp_surface/tools_list.json`) still records the current,
divergent state, and that is deliberate — the snapshot describes what is
served, and changing the snapshot without changing the servers would be
a lie the CI gate would then enforce.
