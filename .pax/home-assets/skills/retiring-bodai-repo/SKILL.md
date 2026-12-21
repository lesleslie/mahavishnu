---
name: retiring-bodai-repo
description: Use when retiring, archiving, or decommissioning a Bodai repository or project — e.g. "retire this repo", "archive cmux-mcp", "we no longer use X", "remove X from the ecosystem". Covers confirming live usage, GitHub archiving, scrubbing the Mahavishnu ecosystem catalog/registry/generated docs, Bodai fleet config/portmap/tests, www-mcp-servers and plugin marketplaces, moving the checkout to ~/Projects/ARCHIVED/, verification, and the often-missed published/runtime/client cleanup.
---

# Retiring a Bodai Repo or Project

Retirement is a fleet-wide scrub plus an archive, not just `git rm`. Work in this order:

1. confirm scope and live usage
2. bring the repo's git state to its final state and archive it on GitHub
3. scrub every canonical config and generated doc
4. search the whole ecosystem and home configs for remaining references
5. move the checkout to `~/Projects/ARCHIVED/<name>` last
6. verify archive status, generated-doc drift, and tests

## 0. Confirm scope and live state

- Identify the repo name, Python package/import name, component/MCP name, and port.
- Check git state: `git status --short`, `git branch -vv`, `git worktree list`.
  Do not move a dirty repo or one with extra worktrees. Other repos may already
  have unrelated dirty files — never sweep them into this cleanup.
- Check live consumers before removing:
  - installed tool: `uv tool list`, `which <cli>`
  - running listener: `lsof -nP -iTCP:<port> -sTCP:LISTEN`
  - launchd: `grep -ril <name> ~/Library/LaunchAgents`
  - MCP clients: `~/.claude.json`, `~/.claude/settings*.json`,
    `~/.codex/config.toml`, `~/.config/pydantic-ai-pax/` (config, not session history)
  - Claude Code plugins: `~/.claude/plugins/installed_plugins.json`,
    `~/.claude/plugins/marketplaces/`, and marketplace repos
  - shell/env: `~/.zshenv`, `~/.zshrc`, repo `.envrc`, `.mcp.json`
- Check published artifacts: PyPI (`curl -s https://pypi.org/pypi/<pkg>/json`),
  npm, container registries, GitHub Pages. Archiving a repo does **not** unpublish
  a package. Surface that to the operator; yanking/deprecating needs a separate
  decision and credentials. On PyPI, yanking releases and archiving a project are
  web-session actions — a `pypi-...` upload API token (e.g. `UV_PUBLISH_TOKEN`)
  cannot perform them (Warehouse restricts tokens to upload).
- Note active-plan, worker-list, or cross-repo code/comment references.

## 1. Finish and archive GitHub

- Sync local with remote before archiving so the archive preserves final state:
  `git fetch origin`, rebase/merge any divergence, then push when the operator's
  archive request implies preserving those commits.
- Confirm a clean tree and no worktrees left behind.
- Archive and verify:
  `gh repo archive <owner>/<repo> --yes`
  `gh repo view <owner>/<repo> --json isArchived,url` — must report `true`.
- Optional: if a specific reason/date should travel with the repo, add an
  "Archived" note to README before archiving; GitHub adds its own banner.

## 2. Mahavishnu ecosystem catalog and generated docs

`~/Projects/mahavishnu` is the ecosystem/registry source of truth.

1. `settings/ecosystem.yaml` (gitignored, per-machine) — delete the `<name>:`
   entry from `repos:`; bump `last_updated`.

2. `settings/registry_metadata.yaml` (tracked) — delete the repo's overlay block
   (provenance/notes/pins).

3. `settings/registry_metadata.local.yaml` (gitignored, per-machine) — add under
   `archived_repos:`:

   ```yaml
   <name>:
     archive_path: /Users/les/Projects/ARCHIVED/<name>/
     archived_on: "YYYY-MM-DD"
     exclusion_reason: "<why retired>"
   ```

   Do not put it in `excluded_repos:` — that section is for non-archived
   exclusions.

4. Regenerate the tracked registry:
   `.venv/bin/python scripts/regen_bodai_registry.py`
   It removes the active row, adds a row to `Deprecated / Archived`, updates the
   counts, and keeps paths relative. Verify with `--check`.

5. If it is an MCP tool-profile adopter: remove the repo from
   `scripts/generate_tool_profiles_doc.py` (`REPO_LIST` and hardcoded counts/
   comments), then regenerate:
   `.venv/bin/python scripts/generate_tool_profiles_doc.py --output-path docs/ecosystem/MCP_TOOL_PROFILES.md`
   That doc is generated — never hand-edit it.

6. Update live docs/trackers that enumerate fleet members:

   - `docs/mcp/SERVER_MIGRATION_TRACKER.md` — remove the row and adjust the
     heading count.
   - `scripts/audit_mcp_launchers.py` — remove examples/comments and count refs.
   - Active `docs/plans/*` — add a dated note and remove the repo from actionable
     tasks; leave historical measurements and archive-index/CHANGELOG entries
     intact.
   - Search `docs/` for `<name>`, `<package>`, port, and GitHub URL; separate live
     references from dated/archived records.

## 3. Bodai fleet meta-repo (`~/Projects/bodai`)

For an MCP server:

- `config/mcp-servers.yaml` — remove the component block.
- `config/portmap.yaml` — mark the port `retired` (not `available`):
  `3061: retired  # Was <name>; archived YYYY-MM-DD`. Retired ports stay reserved.
- `docs/portmap.md` — change the row to
  `| <port> | - | (Was <Name>; archived YYYY-MM-DD) | Retired |`.
- `tests/test_health.py` — remove the name from `MCP_SERVER_COMPONENTS`.
- Run `tests/test_portmap_sync.py`, `tests/test_health.py`, `tests/test_config.py`
  after the checkout has been moved: `test_portmap_sync` scans active repo
  `settings/*.yaml`, and an unmoved repo still declares its retired port.
- Keep historical `CHANGELOG.md` entries; add a new entry only if the repo's
  convention calls for one.

## 4. `www-mcp-servers` and plugin marketplaces

- `README.md` — remove the server row from the catalog table.
- `PORTMAP.md` — remove the server row; update the max-port/gap policy to note
  the retired port stays reserved; add a dated change-log entry (keep the original
  "added" entry as history).
- `.claude-plugin/marketplace.json` — remove the plugin object and validate:
  `python3 -m json.tool .claude-plugin/marketplace.json >/dev/null`.
- Check other marketplaces/plugin catalogs (`~/Projects/bodai-plugins/.claude-plugin/marketplace.json`,
  `~/.claude/plugins/*.json`) and client plugin caches; uninstall from clients if
  it was installed there.

## 5. Scan the whole fleet and home configs

Use `rg --hidden --no-ignore` because `ecosystem.yaml`,
`registry_metadata.local.yaml`, `.claude-plugin/`, and `.claude/` are hidden or
gitignored:

```bash
rg --hidden --no-ignore -n -i '<name>|<package>|\b<port>\b' \
  ~/Projects ~/.claude ~/.codex ~/.config/pydantic-ai-pax ~/.agents \
  -g '!**/.git/**' -g '!**/.venv/**' -g '!**/node_modules/**' \
  -g '!**/htmlcov/**' -g '!**/coverage*' -g '!**/dist/**' \
  -g '!**/.pydantic-ai-harness/**' -g '!**/data/workflow_state/**' \
  -g '!**/sessions*' -g '!**/*.db*' -g '!**/*.sqlite*' -g '!**/*.jsonl'
```

Expected remaining hits after a clean scrub: the `Deprecated / Archived` row, the
retired portmap row/comment, historical CHANGELOG/archive-index/archived plans,
and dated notes in active plans. A stale comment/docstring in another repo is
worth cleaning; docs about the same upstream tool (not this repo) should be left
alone.

## 6. Move the checkout

Only after the scrub and generated-doc updates:

```bash
mv ~/Projects/<name> ~/Projects/ARCHIVED/<name>
```

- Confirm `~/Projects/ARCHIVED/<name>` does not already exist.
- Keep `.git` with the repo; do not delete history.
- Use the plain repo name (matching the `archive_path` in
  `registry_metadata.local.yaml`).

## 7. Verify

- `cd ~/Projects/mahavishnu && .venv/bin/python scripts/regen_bodai_registry.py --check` → `OK`
- `cd ~/Projects/bodai && <test runner> pytest tests/test_portmap_sync.py tests/test_health.py tests/test_config.py -q --no-cov` → pass
- `gh repo view <owner>/<repo> --json isArchived` → `true`
- Check `git status` in each edited repo; leave unrelated pre-existing
  modifications untouched. In the canonical Bodai trunk-based workflow, land the
  config/doc edits through a worktree and quality gate rather than committing onto
  a dirty main checkout.
- Record what was archived and any open decision (e.g. yank a PyPI package,
  remove a client plugin install) in Bodai memory or a note.

## Often missed

- **Published packages stay live**: PyPI/npm/container images are not unpublished
  by a GitHub archive; decide yank/deprecate separately.
- **Local runtime**: `uv tool uninstall <name>`, stop launchd/processes, free the
  port, remove `~/.local/bin` shim, check `*_TOOL_PROFILE` env vars.
- **MCP client configs/plugins**: check every harness config and plugin install on
  every machine; marketplace removal does not uninstall an already-installed
  client plugin.
- **Unpushed commits / diverged branch**: archiving GitHub does not push local
  commits; reconcile first.
- **Generated docs drift**: always run the generators; `BODAI_REPO_REGISTRY.md`
  and `MCP_TOOL_PROFILES.md` are generated, not hand-edited.
- **Active plans**: scope counts go stale; leave dated measurements but note the
  removal and fix actionable tasks.
- **Similarly-named components**: a distinct component whose name shares a prefix
  is not automatically part of the retirement — confirm with the operator before
  deleting it.
- **Port reuse**: retired ports stay reserved in `portmap.yaml`/`PORTMAP.md`;
  don't return them to `available`.
