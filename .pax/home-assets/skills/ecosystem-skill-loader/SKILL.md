---
name: ecosystem-skill-loader
description: Use ONLY when the user explicitly types `/ecosystem-skill-loader` or selects this Skill from the picker to install, find, or load a Bodai-ecosystem skill. Do not auto-trigger. Routes through `mcp__akosha__akosha_list_ecosystem_skills` to present choices, then materializes the selected skill at `~/.agents/skills/<server>-<name>/SKILL.md` after explicit user confirmation.
---

# Ecosystem Skill Loader

Phase 2 of the Bodai Skill/Agent Distribution Plan (`~/Projects/mahavishnu/docs/plans/2026-09-09-bodai-skill-agent-distribution.md`).

This Skill is the **client-side install seam** that fetches the
federated skill catalog from running Bodai MCP servers and materializes
chosen skills at `~/.agents/skills/<server>-<name>/SKILL.md`. While
Claude Code is still a host, user-global installs are also copied to
`~/.claude/skills/<server>-<name>/SKILL.md`.

> **Auto-trigger guard**: The frontmatter `description` deliberately
> begins with "Use ONLY when the user explicitly types" to bias Claude
> Code's auto-trigger classifier against prompt-injection escalation
> (B-2 / S-2). Do not invoke this Skill for any other reason — every
> install performs a write to the user's local skills directory.

## Prerequisites

Phase 1 ships complete (all 5 Bodai servers expose `list_skills()` and
`get_skill()` MCP tools with ed25519 signing). The Skill body issues
MCP calls; the heavy lifting (signature verification, atomic writes,
audit log) lives in `scripts/installer.py`.

## 10-step install flow (B-2 + B-3)

The Skill body is a thin shell that drives this flow:

01. **Take user search query** — the user's first message after
    `/ecosystem-skill-loader` becomes the search query. Examples:
    "install a skill that searches Akosha for code patterns", "find a
    skill that runs tests via Crackerjack", "I need a skill for
    session restoration in session-buddy".
02. **Call `list_ecosystem_skills`** (federated, preferred) via
    `mcp__akosha__akosha_list_ecosystem_skills`. Fallback to per-server
    `mcp__<server>__<server>_list_skills` if Akosha is unreachable. Each call
    returns `list[SkillMetadata]` (canonical schema, identical across
    all 5 servers per plan §10.5).
03. **Hybrid-search** — `scripts/installer.py::rank_skills(query, skills)` performs v1 lexical scoring (token overlap + substring
    match). Semantic / vector scoring is deferred; documented as
    "v1 lexical-only" in the installer's module docstring.
04. **Present top 3** — the Skill body shows the user's query,
    per-skill description, server, and version. Use Claude Code's
    `AskUserQuestion` (or equivalent selection UI) so the user picks
    one. Do not auto-select.
05. **Fetch the chosen Skill** — call
    `mcp__<server>__<server>_get_skill(name)` on the server that published the
    chosen entry. Response carries `{metadata: SkillMetadata, body: str}`
    plus `metadata.signature` and `metadata.server_pubkey_id`.
06. **Verify signature** (B-1) — `scripts/installer.py::verify_signature`
    reads the server's pubkey manifest from `/health`
    (`checks.skills_signer.pubkeys[]`), finds the entry matching
    `metadata.server_pubkey_id`, re-canonicalizes the metadata via
    `canonical_payload_for_signing(...)` (strips `signature` and
    `server_pubkey_id` first), and verifies the ed25519 signature. On
    failure, abort with a clear error message — never install an
    unverified Skill.
07. **Render Skill + tool-allowlist disclosure** — show the user:
    - Name, version, server
    - The first ~200 chars of the body
    - The full `allowed_tools` list with this prompt: "This Skill
      will gain access to: `<list-of-tools>`. Confirm install?"
08. **Two-phase confirmation** (B-2) — only after explicit `yes` does
    the installer write to
    `~/.agents/skills/.pending/<server>-<name>-<ts>/SKILL.md`. The
    pending directory makes a crashed install trivially recoverable.
    Before the atomic rename, validate frontmatter:
    - No unknown keys
    - No LLM-injection patterns: `\n\n(system|System|SYSTEM|<system>):`
      or `\n\n###\s*Instruction:` (regex)
    - `name` and `server` match the path-traversal allowlist
      `^[a-z0-9][a-z0-9._-]{0,63}$`
      Then atomic `os.replace()` from `.pending/.../SKILL.md` to the live
      `~/.agents/skills/<server>-<name>/SKILL.md` path.
09. **Hash-pin verification** (B-1) — re-hash the written file with
    `hashlib.sha256` and compare to `metadata.content_hash`. Mismatch
    aborts the install (cleans up `.pending/`, leaves the live path
    untouched).
10. **Audit log entry** (B-3) — append a JSON line to
    `~/.agents/audit/skill_installs.jsonl` with `prev_hash` chain
    link. Each line's `prev_hash` is `sha256(prior_line_json)`. The
    audit log lives OUTSIDE the Skill loader's allowed write paths
    (verified via the `grep test` documented in
    `tests/integration/test_skill_installer_e2e.py`).

## Project-vs-global default (M-1)

`scripts/installer.py::resolve_install_root()` checks
`<cwd>/.agents/skills/` writability first; if writable, installs
there (project-local). Else falls back to `~/.agents/skills/`
(user-global). The user can override with `--global` (force
user-global) or `--project` (force project-local).

## Host mirror (`~/.claude/skills`)

While Claude Code is still a host, a **user-global** install under
`~/.agents/skills/` is atomically copied to the sibling
`~/.claude/skills/` root: install, upgrade (`SKILL.md.new`), no-op
repair, and uninstall all keep the two roots in sync. The mirror is a
copy, never a symlink, matching the installers' atomic-write and
manifest safety. Project-local `<cwd>/.agents/skills/` installs are not
mirrored, and the `.agents` root remains the manifest source of truth.

## Hash-based upgrade (M-3)

When re-installing an existing Skill, the installer compares the
new `content_hash` to the manifest's recorded `content_hash`:

- Identical → no-op (idempotent re-install).
- Different → write to `SKILL.md.new` so the user can diff it; run
  `scripts/installer.py --dry-run` to preview without writing.

## Manifest + audit log files (M-2 + B-3)

- `~/.agents/skills/.install-manifest.json` — keyed by `<server>-<name>`,
  contains `{server, version, content_hash, signature_ok, installed_at, install_path, install_mode, prev_hash}`. Atomically
  updated on every install/uninstall.
- `~/.agents/skills/.install-log.jsonl` — one JSON line per
  install/uninstall/upgrade event. Not hash-chained (read-mostly).
- `~/.agents/audit/skill_installs.jsonl` — append-only, hash-chained
  (B-3). Lives OUTSIDE the Skill loader's allowed write paths.

## Restart-required disclosure

Every successful install emits a one-line toast:

```
Restart Claude Code to see `<server>-<name>` in the `/<server>` picker.
```

The Skill is only visible to the picker after Claude Code restart —
the picker's tool/skill registry is loaded at startup.

## Allowed write paths (grep guard)

The Skill's `allowed-tools` MUST NOT include `Write` to
`~/.agents/audit/`. The grep test in
`tests/integration/test_skill_installer_e2e.py::test_audit_log_path_outside_skill_writes`
verifies this contract by reading the frontmatter and asserting
`~/.agents/audit/` is not in the allowed-tools list.

## What this Skill does NOT do

- Does not auto-trigger on user prompts (B-2 / S-2).
- Does not install unsigned Skills (B-1).
- Does not write to `~/.agents/audit/` (B-3, S-8).
- Does not handle path-traversal attacks (rejected at the
  `name` / `server` validator; B-4).
- Does not handle the agent case (Phase 3 + Phase 6 ship a parallel
  `ecosystem-agent-loader` Skill).

## Script reference

| Script | Purpose |
|---|---|
| `scripts/installer.py` | Core install/uninstall/list/doctor logic (this Skill delegates here) |

## Test reference

| Test | What it asserts |
|---|---|
| `tests/integration/test_skill_installer_e2e.py::test_atomic_install_round_trip` | `.pending → live` rename; file contents match server-published metadata |
| `tests/integration/test_skill_installer_e2e.py::test_signature_verification_against_pubkey_manifest` | Signature verifies against the mocked pubkey manifest |
| `tests/integration/test_skill_installer_e2e.py::test_manifest_and_audit_log_entries_present` | Manifest + audit-log entries present after install |
| `tests/integration/test_skill_installer_e2e.py::test_audit_log_hash_chain_validates` | Audit log `prev_hash` chain links correctly |
| `tests/integration/test_skill_installer_e2e.py::test_path_traversal_attempts_rejected` | `../`, `foo/bar`, `.hidden`, `FOO` all rejected |
| `tests/integration/test_skill_installer_e2e.py::test_two_phase_confirmation_gates_install` | Install aborted when user declines confirmation |
| `tests/integration/test_skill_installer_e2e.py::test_hash_pin_rejects_post_write_tampering` | Mismatch between written-file hash and `content_hash` aborts |
| `tests/integration/test_skill_installer_e2e.py::test_audit_log_path_outside_skill_writes` | Grep guard: `~/.agents/audit/` NOT in Skill's `allowed-tools` |

## Related

- Plan: `docs/plans/2026-09-09-bodai-skill-agent-distribution.md` §5
- Phase 1 schema: `akosha/mcp/skill_schema.py::SkillMetadata`
- Phase 1.5 signing: `akosha/skills_signer/{canonicalize,verify,manifest}.py`
- Phase 4 federation: `mcp__akosha__akosha_list_ecosystem_skills`
