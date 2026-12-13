---
status: active
role: canonical
kind: decision
date: 2026-12-11
last_reviewed: 2026-12-13
superseded_by:
topic: frontmatter-tool-restriction
title: "How the fleet's agent frontmatter is spelled, and what is checked"
---

# Frontmatter and Tool-Restriction Convention

## Context

Pax became the fleet's main harness on 2026-12-11, by the
operator's decision. Pax reads the agent estate from Markdown, through a
frontmatter reader that has no YAML library: `_parse_frontmatter` in
`pydantic_ai_harness/sub_agents/_disk.py:77` (harness 0.81.0)
partitions each line on its first colon and keeps the remainder as the
value. The module's own docstring at `:16` says so outright — *"`pyyaml`
is not a runtime dependency of harness"* — and a folded block reached
that reader as the two characters `>-`, with the block itself dropped.

The cited line numbers were read against harness 0.80.0 and re-verified
against 0.81.0 on 2026-12-13: the reader is unchanged at every range
this record cites, so the rule below is the same rule under both
versions.

The description is the field an agent is routed by, so a description the
harness cannot read is an agent the harness cannot choose. Measured on
2026-12-11 against `main` at `991eee8a7`:

| Population | Files | `description: >-` |
|---|---|---|
| `.claude/agents/*.md` | 58 | 56 |
| `mahavishnu/mcp/agents/*.md` | 3 | 0 |
| `.claude/skills/*/SKILL.md` | 43 | 8 |

The 56 folded agent descriptions were converted to single-line scalars
on 2026-12-11, by Phase A1 of the Pax adoption plan and by Phase R of
the Pydantic AI adoption plan
(`docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md`),
which is where the folded-block question was decided: normalise, do not
require a YAML-parsing reader.
The 8 folded skill descriptions were left alone, and that asymmetry is
deliberate: the skills loader uses PyYAML
(`pydantic_ai_harness/skills/_loader.py:22`), so a folded block costs
nothing there. The skill estate is a separate phase (A1b), and its own
problem — a skill whose `name:` is not its directory's name — is not
this record's.

## Decision rule

**1. An agent definition's frontmatter carries one line per key.** No
folded (`>`) or literal (`|`) block scalar, and no value that continues
on the next line. Both are valid YAML and both are unreadable by a
reader without a YAML library: the reader keeps the first line's
remainder and drops the rest.

**2. A description that cannot be a plain scalar is singly quoted.** A
plain scalar cannot contain `": "`, so a description carrying that
sequence (six of the 56 did) is written `'...'` instead. Single quotes
rather than double: the reader strips one layer of quotes and processes
no escapes, and a YAML single-quoted scalar interprets nothing except
`''`. A singly quoted description must therefore carry no single quote
of its own.

**3. Both `tools` and `allowed-tools` are read; the fleet keeps the
spelling it has.** `_parse_tools` in
`pydantic_ai_harness/sub_agents/_disk.py:111` reads `tools` **or**
`allowed-tools`, so the spelling buys a convention, not a capability.
Measured on 2026-12-11: 14 agent definitions declare a restriction under
`tools:` (11 in `.claude/agents/`, 3 in `mahavishnu/mcp/agents/`) and
none under `allowed-tools:`. The fleet keeps `tools:` until the
operator confirms the rename — renaming tool-restriction frontmatter is
a change to agent permission configuration, and the permission
classifier declined it on 2026-12-11 as needing the operator's explicit
confirmation. When the operator confirms it, the rename returns as its
own small change, together with the validator rule that makes bare
`tools:` an error.

**4. The value vocabulary of a tool restriction.** An entry is either a
Claude Code built-in tool name — the estate uses `Bash`, `Edit`,
`Glob`, `Grep`, `Read` and `Write` — or a fully qualified served MCP
tool name of the form `mcp__<server>__<tool>` (the estate uses nine
`mcp__mahavishnu__*` names). A Crow alias (`mcp__crow__read` and
friends) is not a value here: the cross-harness alias decision
(`docs/decisions/2026-11-30-cross-harness-alias-scope.md`) keeps aliases out of a
definition's permission list, because the list names Claude Code
built-ins by design.

**5. The rule has one implementation, in
`scripts/tool_frontmatter_validator.py`, scoped to the agent
directories.** Run with no arguments it checks the agent estate
(`.claude/agents/` and `mahavishnu/mcp/agents/`) for the forms a reader
without a YAML library cannot read, and exits non-zero if any file fails;
given a path, it checks that file or directory, and a directory that
holds files which are not agent definitions is not failed for them.
`scripts/agent_metadata_audit.py` imports the same rule from that module
and scans the same two directories, so the form cannot come back through
either door and there is no second implementation of the rule to drift.
`validate-all` still validates the skill and tool files against the tool
schema, which is a different question.

**6. An agent that declares no tool restriction is a report, not an
error.** 47 of the 58 agent definitions in `.claude/agents/` declare
none. Making that an error would block the fleet on a decision nobody
has made; making it invisible loses the signal. The validator prints
the count on every run, so "how many agents can touch the fleet" is
answerable from the repository rather than from memory.

## Status

Active — decided 2026-12-11, with the agent estate converted the same
day. Rules 1, 2, 5 and 6 are checked by the two scripts named in rule 5,
and running them is currently a manual step: no crackerjack hook and no
quality gate invokes either script, so the check happens when a person
runs it. Rule 3's rename is deferred to the operator's confirmation, and
rule 4 is a convention the validator does not yet check.

The validator's reader-versus-YAML equality check compares `name` and
`description` only; `tools` and `allowed-tools` are outside it. A tool
restriction the two readers disagree about — a flow-style list such as
`tools: [Read, Grep]`, which the YAML-less reader keeps as the string
`[Read, Grep]` and the harness then splits into `('[Read', 'Grep]')` —
therefore passes the check and reaches the harness unverified.
