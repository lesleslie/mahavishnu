---
name: ecosystem-agent-loader
description: Use ONLY when the user explicitly types `/ecosystem-agent-loader` or selects this Skill from the picker to install, find, or load a Bodai-ecosystem agent. Do not auto-trigger. Routes through `mcp__akosha__akosha_list_ecosystem_skills` (reuses Phase 4 federation; agents share the same `SkillMetadata` schema in Phase 3 v1) then materializes the selected agent at `~/.agents/agents/<server>-<name>.md` after explicit user confirmation.
---

# Ecosystem Agent Loader

Phase 6 of the Bodai Skill/Agent Distribution Plan (`~/Projects/mahavishnu/docs/plans/2026-09-09-bodai-skill-agent-distribution.md`).

This Skill is the **client-side install seam** that fetches the
agent catalog from running Bodai MCP servers and materializes
chosen agents at `~/.agents/agents/<server>-<name>.md`. While Claude
Code is still a host, user-global installs are also copied to
`~/.claude/agents/<server>-<name>.md`.

> **Auto-trigger guard**: The frontmatter `description` deliberately
> begins with "Use ONLY when the user explicitly types" to bias Claude
> Code's auto-trigger classifier against prompt-injection escalation
> (B-2 / S-2). Do not invoke this Skill for any other reason —
> every install performs a write to the user's local agents directory
> AND the agent's body becomes the runtime system prompt (larger RCE
> surface than Skills — see Phase 3 §11 B-6).

## Prerequisites

Phase 1 ships complete (all 5 Bodai servers expose `list_skills` /
`get_skill` with ed25519 signing). Phase 3 ships `list_agents` /
`get_agent` on every server (`<server>__<server>_list_agents` returns
`AgentMetadata` mirroring the `SkillMetadata` shape; Phase 3 v1
unifies wire shapes so this loader reuses the Phase 4 federation
entry point via `list_ecosystem_skills`). Phase 3's
`mcp__mahavishnu__mahavishnu_dispatch_specialist(server, task_type)` resolves
the metadata for the chosen agent without install (preview mode).

The Skill body is a thin shell that drives the 10-step flow;
heavy lifting (signature verification, atomic writes, audit log,
frontmatter rendering) lives in `scripts/installer.py`.

## 10-step install flow (B-2 + B-3 + B-6)

01. **Take user search query** — the user's first message after
    `/ecosystem-agent-loader` becomes the query. Examples: "install
    an agent that wires durable storage", "find a specialist for
    Crackerjack quality gates", "I need a dispatcher for
    session-buddy sessions".
02. **Call `list_ecosystem_skills`** (federated, preferred) via
    `mcp__akosha__akosha_list_ecosystem_skills`. The Phase 4 federation
    response carries `data: list[SkillMetadata]`; in Phase 3 v1
    the schema is shared between Skills and Agents, so the agent
    catalog rides the same response. Fallback to per-server
    `mcp__<server>__<server>_list_agents` if Akosha is unreachable.
03. **Hybrid-search** — `scripts/installer.py::rank_agents(query, agents)` performs v1 lexical scoring (token overlap + substring
    match). Semantic / vector scoring is deferred; documented as
    "v1 lexical-only" in the installer's module docstring.
04. **Present top 3** — the Skill body shows the user's query,
    per-agent description, server, model, and version. Use Claude
    Code's `AskUserQuestion` (or equivalent selection UI) so the
    user picks one. Do not auto-select.
05. **Fetch the chosen Agent** — call
    `mcp__<server>__<server>_get_agent(name)` on the server that published
    the chosen entry. Response carries
    `{metadata: AgentMetadata, body: str}` where `body == system_prompt`. This is the **critical fix from Phase 3 §11
    B-6** — without `body`, the installer ships non-functional
    agents that have no system prompt.
06. **Verify signature** (B-1) — `scripts/installer.py::verify_signature`
    reads the server's pubkey manifest from `/health`
    (`checks.skills_signer.pubkeys[]`) — Agents and Skills share the
    same per-server signing keypair (Phase 1.5), so the pubkey
    manifest already exists. Re-canonicalizes the metadata via
    `canonical_payload_for_signing(...)` (strips `signature` and
    `server_pubkey_id` first), and verifies the ed25519 signature.
    On failure, abort with a clear error message — never install
    an unverified Agent.
07. **Render Agent + tool-allowlist disclosure** — assemble the
    frontmatter block: `name`, `description`, `model` from the
    `AgentMetadata` (the body becomes the markdown content under
    the frontmatter). Show the user:
    - Name, version, server, model
    - The first ~200 chars of the system_prompt body
    - The full `tools` list (already declared in the frontmatter)
      with this prompt: "This Agent will gain access to:
      `<list-of-tools>`. Confirm install?"
08. **Two-phase confirmation** (B-2) — only after explicit `yes` does
    the installer write to
    `~/.agents/agents/.pending/<server>-<name>-<ts>.md`. The pending
    directory makes a crashed install trivially recoverable. Before
    the atomic rename, validate frontmatter + body:
    - Required frontmatter keys: `name`, `description`, `model`
    - No unknown keys
    - No LLM-injection patterns: `\n\n(system|System|SYSTEM|<system>):`
      or `\n\n###\s*Instruction:` (regex)
    - `name`, `server` match the path-traversal allowlist
      `^[a-z0-9][a-z0-9._-]{0,63}$`
      Then atomic `os.replace()` from
      `.pending/<server>-<name>-<ts>.md` to the live path
      `~/.agents/agents/<server>-<name>.md`.
09. **Hash-pin verification** (B-1) — re-hash the written file with
    `hashlib.sha256` and compare to `metadata.content_hash`. Mismatch
    aborts the install (cleans up `.pending/`, leaves the live path
    untouched).
10. **Audit log entry** (B-3) — append a JSON line to
    `~/.agents/audit/agent_installs.jsonl` with `prev_hash` chain
    link. Each line's `prev_hash` is `sha256(prior_line_json)`. The
    audit log lives OUTSIDE the agent loader's allowed write paths
    (verified via `test_audit_log_path_outside_skill_writes`).
    **The agent audit log is a separate file from
    `~/.agents/audit/skill_installs.jsonl`** (B-3 forensic clarity:
    agent RCE surface is materially larger so the audit log is
    partitioned).

## Project-vs-global default (M-1)

`scripts/installer.py::resolve_install_root()` checks
`<cwd>/.agents/agents/` writability first; if writable, installs
there (project-local). Else falls back to `~/.agents/agents/`
(user-global). The user can override with `--global` (force
user-global) or `--project` (force project-local).

## Host mirror (`~/.claude/agents`)

While Claude Code is still a host, a **user-global** install under
`~/.agents/agents/` is atomically copied to the sibling
`~/.claude/agents/` root: install, upgrade, no-op repair, and uninstall
all keep the two roots in sync. The mirror is a copy, never a symlink,
matching the installers' atomic-write and manifest safety.
Project-local `<cwd>/.agents/agents/` installs are not mirrored, and the
`.agents` root remains the manifest source of truth.

## Hash-based upgrade (M-3)

When re-installing an existing Agent, the installer compares the
new `content_hash` to the manifest's recorded `content_hash`:

- Identical → no-op (idempotent re-install).
- Different → the installer atomically replaces the live file and records
  `install.upgrade` in the audit log. `AgentInstaller.install(..., dry_run=True)`
  previews the install without writing.

## Manifest + audit log files (M-2 + B-3)

- `~/.agents/agents/.install-manifest.json` — keyed by
  `<server>-<name>`, contains `{server, name, version, content_hash, signature_ok, installed_at, install_path, install_mode, prev_hash, model}`. Atomically updated on every install/uninstall.
- `~/.agents/agents/.install-log.jsonl` — one JSON line per
  install/uninstall/upgrade event. Not hash-chained (read-mostly).
- `~/.agents/audit/agent_installs.jsonl` — append-only, hash-chained
  (B-3). Lives OUTSIDE the agent loader's allowed write paths.
  **Separate file from the Skills audit log** for forensic clarity.

## List mode (M-10)

`AgentInstaller.list_installed()` returns a table of every agent
in the manifest. Columns: `name`, `version`, `model`, `install_date`,
`server`, `install_path`, `signature_ok`. The Skill body surfaces
this when the user runs `/ecosystem-agent-loader list`.

## Doctor mode (M-10)

`AgentInstaller.doctor()` scans for four classes of failure:

- **Orphans** — `.md` file at `~/.agents/agents/<server>-<name>.md`
  without a manifest entry.
- **Stale `.pending`** — files in `~/.agents/agents/.pending/`
  older than 5 minutes (indicator of a crashed installer).
- **Frontmatter schema mismatches** — files missing `name`,
  `description`, `model`.
- **Duplicate names** — same `<server>-<name>` installed twice
  (would silently overwrite due to allowlist collisions).

The Skill body surfaces doctor results via `AskUserQuestion` so the
user can choose to fix automatically.

## Restart-required disclosure

Every successful install emits a one-line toast:

```
Restart Claude Code for `<server>-<name>` to appear in the Agent picker.
```

The Agent is only registered with Claude Code after restart — the
picker's agent registry is loaded at startup.

## Allowed write paths (grep guard)

The Skill's `allowed-tools` MUST NOT include `Write` to
`~/.agents/audit/`. The grep test in
`tests/integration/test_agent_installer_e2e.py::test_audit_log_path_outside_skill_writes`
verifies this contract by reading the frontmatter and asserting
`~/.agents/audit/` is not in the allowed-tools list.

## What this Skill does NOT do

- Does not auto-trigger on user prompts (B-2 / S-2).
- Does not install unsigned Agents (B-1).
- Does not write to `~/.agents/audit/` (B-3, S-8).
- Does not handle path-traversal attacks (rejected at the
  `name` / `server` validator; B-4).
- Does not handle the Skill case (Phase 2 ships a parallel
  `ecosystem-skill-loader` Skill).
- Does not dispatch the installed Agent — that's
  `mcp__mahavishnu__mahavishnu_dispatch_specialist(server, task_type)`, a
  separate read-only lookup from Phase 3 task #5.

## Script reference

| Script | Purpose |
|---|---|
| `scripts/installer.py` | Core install/uninstall/list/doctor logic (this Skill delegates here) |

## Test reference

| Test | What it asserts |
|---|---|
| `tests/integration/test_agent_installer_e2e.py::test_atomic_install_round_trip` | `.pending → live` rename; file contents match server-published `system_prompt` and `content_hash` |
| `tests/integration/test_agent_installer_e2e.py::test_signature_verification_against_pubkey_manifest` | Signature verifies against the mocked pubkey manifest |
| `tests/integration/test_agent_installer_e2e.py::test_manifest_and_audit_log_entries_present` | Manifest + audit-log entries present after install |
| `tests/integration/test_agent_installer_e2e.py::test_audit_log_hash_chain_validates` | Audit log `prev_hash` chain links correctly |
| `tests/integration/test_agent_installer_e2e.py::test_path_traversal_attempts_rejected` | `../`, `foo/bar`, `.hidden`, `FOO` all rejected |
| `tests/integration/test_agent_installer_e2e.py::test_two_phase_confirmation_gates_install` | Install aborted when user declines confirmation |
| `tests/integration/test_agent_installer_e2e.py::test_hash_pin_rejects_post_write_tampering` | Mismatch between written-file hash and `content_hash` aborts |
| `tests/integration/test_agent_installer_e2e.py::test_audit_log_path_outside_skill_writes` | Grep guard: `~/.agents/audit/` NOT in Skill's `allowed-tools` |
| `tests/integration/test_agent_installer_e2e.py::test_list_mode_returns_table_of_installed_agents` | `list` returns ≥1 row after a successful install |
| `tests/integration/test_agent_installer_e2e.py::test_doctor_mode_detects_orphan_files` | `doctor` flags a `.md` file missing from the manifest |
| `tests/integration/test_agent_installer_e2e.py::test_doctor_mode_detects_stale_pending` | `doctor` flags `.pending/` files older than 5 minutes |
| `tests/integration/test_agent_installer_e2e.py::test_separate_audit_log_for_agents` | `~/.agents/audit/agent_installs.jsonl` is a separate file from `skill_installs.jsonl` (B-3) |

## Related

- Plan: `docs/plans/2026-09-09-bodai-skill-agent-distribution.md` §5
  Phase 6
- Phase 3 schema: `<server>/mcp/agent_schema.py::AgentMetadata`
- Phase 3 dispatcher: `mcp__mahavishnu__mahavishnu_dispatch_specialist`
- Phase 1.5 signing: `<server>/skills_signer/{canonicalize,verify,manifest}.py`
- Phase 1 routing source: `mcp__akosha__akosha_list_ecosystem_skills`
