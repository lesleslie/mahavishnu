---
status: active
role: canonical
kind: decision
date: 2026-11-07
last_reviewed: 2026-12-26
superseded_by:
topic: mcp-tool-namespace
title: "MCP tool names are namespaced by config entry, not by a gateway"
---

# MCP Tool Names Are Namespaced by Config Entry

## Context

The retired aggregation plan (`docs/plans/2026-10-19-bifrost-mcp-skills-aggregation.md`)
would have put one Bifrost/MCPM gateway in front of the Bodai MCP fleet. The
evidence gathered before retiring it (successor plan §4.1–4.3) showed two
constraints that outlast the plan:

1. **The double underscore belongs to the host, not the tool.** The host
   derives `mcp__<server>__<tool>` from the configured server-entry name; it
   is not a tool-name property. A gateway that mounts upstreams under
   `<prefix>_<tool>` (MCPM) or `<client>-<tool>` (Bifrost) cannot reproduce
   the separator. The only way to preserve the contract is to keep one host
   config entry per server.
2. **A rename is not cosmetic.** `KNOWN_TOOLS` in
   `mahavishnu/core/skill_mcp_validator.py` exact-matches the namespaced tool
   names, and agents, skills and configuration reference them by exact name.
   Aggregation also does not reduce the prompt surface: it sends the same
   schemas plus proxy prefix text. Only profile subsetting reduces it.

The five-server fleet exposes 513 tools in the checked-in snapshot
(`tests/fixtures/mcp_surface/tools_list.json`: mahavishnu 177, session-buddy
226, crackerjack 53, akosha 39, oneiric 18). Mahavishnu's own full-profile
surface is 177 tools.

The successor plan,
`docs/plans/2026-11-07-mcp-profile-groups-and-shared-llm-egress.md`, keeps
the MCP profile-groups work and drops the gateway.

## Decision rule

**Do not put an MCP aggregation proxy between a Pax session and the Bodai MCP
servers.** Every server is its own config entry, so its tools keep the
`mcp__<server>__<tool>` namespace unchanged. A profile selects which server
entries to activate; it does not rename, multiplex or proxy their tools. Any
future proposal that reintroduces aggregation must show how it preserves the
per-entry namespace without renaming tools.

## Consequences

- `config/mcp/servers.yaml` is the single registry; named profiles in
  `config/mcp/profiles.yaml` activate one entry per member server in Pax's
  MCP config.
- Server-side tool-profile gating (for example `standard` instead of `full`)
  is the mechanism for reducing the tool surface; each server's
  `*_TOOL_PROFILE` value lives in the registry and the launcher rows that
  configure the running servers derive from it (`mahavishnu mcp launcher`).
- The Bifrost MCP gateway and its config path (`http://127.0.0.1:8471/mcp`)
  are retired. A config entry that points at the gateway is a regression.
- `mahavishnu mcp sync` and `mahavishnu mcp use` write Pax config only; no
  other harness config writer is in scope.
