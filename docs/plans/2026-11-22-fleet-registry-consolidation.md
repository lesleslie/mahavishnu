---
status: complete
role: implementation
kind: plan
date: 2026-11-22
last_reviewed: 2026-11-22
superseded_by:
topic: fleet-registry-consolidation
title: "Fleet Registry Consolidation — retire Mahavishnu repos.yaml, split bodai's component registry"
requirements:
  - id: REQ-FLEETREG-001
    title: "Mahavishnu resolves exactly one repository manifest path"
  - id: REQ-FLEETREG-002
    title: "Bodai component registry is split by ecosystem scope with no filename collision"
    implementation_repo: bodai
  - id: REQ-FLEETREG-003
    title: "Bodai component registry carries the ADR 019 core set"
    implementation_repo: bodai
  - id: REQ-FLEETREG-004
    title: "Proprietary and soon-private components are excluded from published registry output"
---

# Fleet Registry Consolidation

## 1. Outcome

The fleet has one file per concept, and no file name means two different
things in two repositories.

Concretely, after this plan ships:

- `settings/repos.yaml` does not exist in any form in the Mahavishnu
  repository, and no code path, config value, test, or tracked document
  points at it.
- Mahavishnu resolves exactly one manifest path, `settings/ecosystem.yaml`.
- The Bodai meta repository's component registry is split into
  `config/components.yaml` (the core Bodai ecosystem) and
  `config/mcp-servers.yaml` (the `*-mcp` integration servers), so neither
  file collides by name with Mahavishnu's `settings/ecosystem.yaml`.
- `config/components.yaml` carries all six ADR 019 core components,
  including the two it is currently missing.
- No proprietary or soon-private component appears in a tracked file in a
  public repository.

**Success signal**: `rg -n "repos\.yaml"` across the Mahavishnu working
tree returns only historical hits — the CHANGELOG, dated ADRs, dated
plans, dated reviews, dated security verifications, follow-ups, and the
retirement notes that carry the retirement date. The live half of that
rule is enforced by
`tests/unit/test_registry_sync.py::TestLegacyFileRetired`, not by a
reviewer's grep. `rg -n "ecosystem\.yaml"` across the Bodai working tree
returns no hit for the retired `config/ecosystem.yaml` path outside the
dated audits; and `pytest tests/test_portmap_sync.py` in the Bodai
repository is green against both registry files.

## 2. Goals

1. Retire `settings/repos.yaml` from Mahavishnu with no behavioural
   regression and no dangling reference.
2. Fix the fresh-install defect where `settings/mahavishnu.yaml.example`
   points the primary manifest path at the file being removed.
3. Split the Bodai component registry along the boundary
   `config/portmap.yaml` already draws (`mcp_core_range` 8676-8699 versus
   `mcp_integration_range` 3030-3069).
4. Rename the Bodai files so `ecosystem.yaml` names one concept across the
   fleet.
5. Add the two ADR 019 core components the Bodai registry is missing.
6. Keep proprietary and soon-private components out of tracked public
   files.

## 3. Non-Goals

1. **The fleet tool/CLI inventory.** The MCP-tool and CLI-command
   inventory with live-derived functional status is a separate plan that
   depends on Phase 2 completing. It is not in scope here; this plan only
   establishes the registry boundaries and the publication channel it will
   build on.
2. **Changing Mahavishnu's manifest schema.** `settings/ecosystem.yaml`
   keeps its `repos:` list shape and its role taxonomy. Only the *fallback*
   disappears, not the format.
3. **Moving the `*-mcp` servers' source repositories.** Only their
   *registry entries and published documentation* move. The repositories
   themselves stay where they are.
4. **Re-homing `fastblocks`, `splashstand`, `mdinject`.** They leave the
   Bodai component registry. They remain in Mahavishnu's canonical
   manifest, which is the fleet-wide catalogue.
5. **Re-deriving the port map.** `config/portmap.yaml` stays the port
   authority; this plan only stops the component registry from
   contradicting it.

## 4. Current Findings

### 4.1 `settings/repos.yaml` was not read at runtime, but it was not fully dead

| Consumer | Reads |
|---|---|
| `mahavishnu/repo_cli.py:20` | `REPOS_CATALOG_PATH = Path("settings/ecosystem.yaml")` |
| `settings/mahavishnu.yaml:18` | `repos_path: settings/ecosystem.yaml` |
| `mahavishnu/core/bootstrap.py:243-268` | `settings/ecosystem.yaml`, falling back to `settings/repos.yaml` only when the primary is absent |

The runtime read path already read only the canonical manifest. Three live
references remained, found during implementation and added to Phase 1:

- `mahavishnu/worktree_cli.py:1016` — `_scan_resolve_repos_path()` had a
  second fallback of its own, behind `mahavishnu worktree scan`.
- `mahavishnu/core/config_validator.py` — `ConfigurationWizard.save()`
  **wrote** `settings/repos.yaml`. The wizard had no production caller, but
  it was the only thing that could recreate the retired file.
- `mahavishnu/core/errors.py` — the `CONFIGURATION_ERROR` recovery guidance
  named both files, so an operator following it was told to look at a file
  that no longer existed.

`settings/repos.yaml` is gitignored; `settings/repos.yaml.example` is
tracked.

### 4.2 The example template points the primary path at the retired file

`settings/mahavishnu.yaml.example:4` reads:

```yaml
repos_path: settings/repos.yaml
```

A fresh install that copies the example therefore sets the **primary**
manifest path to the deprecated file. Deleting `settings/repos.yaml`
without correcting the example converts a graceful fallback into a hard
`ConfigurationError` at startup. This is the one defect in the cleanup
that changes behaviour rather than removing it.

### 4.3 Two different files named `ecosystem.yaml`

| | Mahavishnu | Bodai |
|---|---|---|
| Shape | `repos:` **list** | `components:` **map** |
| Carries | role taxonomy, tags, package, `mcp:` marker, absolute `path` | `port`, `repo` (tilde), `nicknames`, `start_command`, `status`, `license` |
| Purpose | control-plane manifest | operational registry for the Orb |

Same filename, incompatible schemas, different purposes.

### 4.4 The Bodai registry is missing two of the six core components

`config/ecosystem.yaml` has no `oneiric` and no `mcp-common`, although
`config/portmap.yaml:17` allocates port **8681 to oneiric** and ADR 019
defines the core set as `{mahavishnu, akosha, session-buddy, crackerjack, oneiric, mcp-common}`. The registry the Bodai meta repository would
publish as the core catalogue is therefore missing a third of its
contents.

### 4.5 The port map already draws the split this plan follows

`config/portmap.yaml` declares `mcp_core_range: 8676-8699` and
`mcp_integration_range: 3030-3069`, with matching comment sections in
`allocations:`. The component registry never followed. This plan makes
the component registry agree with the port map's own taxonomy.

### 4.6 The port map sync test reads the registry directly

`bodai/tests/test_portmap_sync.py` uses `ECOSYSTEM_PATH` in six places
(lines 100, 121, 134, 139, 173-174, 195). The split therefore requires
updating the test, not only the loader.

Two assertions in that test are **one-directional** and survive the
removal of `mdinject` (port 8679) from the component registry:

- `test_ecosystem_ports_match_portmap` checks registry ports against the
  port map, not the reverse. A port allocated to a repo absent from the
  core registry is not a violation.
- `test_repo_settings_match_ecosystem_where_both_declare` only fires
  where a port is declared by **both** the registry and a repo's own
  settings.

`config/portmap.yaml` therefore keeps `8679: mdinject`. The port map is
the port authority; the component registry is the core-ecosystem
authority. Different scopes, and the test's shape accommodates both.

### 4.7 Public / private split, measured from git remotes

The private repositories are named here without their remotes. This
plan is a tracked file in a public repository, so a private GitLab
project path is itself information the public repository should not
carry; the names were already widely present before this plan, the
private paths are not.

| Repository | Publishing consequence |
|---|---|
| `splashstand` | proprietary — exclude from public output |
| `mdinject` | proprietary — exclude from public output |
| `flowscape` | proprietary — exclude from public output |
| `jinja2-custom-delimiters` | going private — exclude from public output |
| `fastblocks` | public, but not a core component — out of the core registry by decision |
| `www-mcp-servers` | public — publication target for the `*-mcp` catalogue |
| `bodai` | public — publication target for the core catalogue |

`flowscape` is absent from both registries today, so it needs no removal
— only exclusion from future published output.

Names for the proprietary set currently appear in tracked files in the
public Mahavishnu repository, including `settings/registry_metadata.yaml`,
`BODAI_REPO_REGISTRY.md`, `docs/REPOSITORY_ROLES.md`,
`docs/CODE_INDEXING.md`, `docs/legal/GDPR_POSTURE.md`,
`patterns/composite/pwa-app.yaml`, `patterns/adapters/auth.yaml`, and
`scripts/audit_mcp_launchers.py`.

`scripts/audit_mcp_launchers.py` reads `settings/ecosystem.yaml` — the
Mahavishnu manifest, not the Bodai registry — so the Bodai split does not
break it.

### 4.8 The config validator's write path could not simply be re-pointed

`ConfigurationWizard.save()` wrote `{"repos": [...]}` — no `roles`, no
`coordination`. `settings/ecosystem.yaml` carries 37 repo entries, a
16-entry role taxonomy, and a `coordination` block. Re-pointing the wizard
at the canonical manifest would have let it silently truncate two of them.

The wizard had no production caller, and the `mahavishnu init` command its
own error messages pointed at does not exist. It was deleted rather than
re-pointed. `validate_repos_yaml()` was renamed `validate_manifest()` and
its deprecation warning — which would have fired while validating the
canonical manifest — was removed; `validate_config()` now validates
`ecosystem.yaml`.

### 4.9 The published registry could not be regenerated as it stood

`scripts/regen_bodai_registry.py --check` was already failing before this
plan touched it. Two causes, both real:

- The generator's ordered lists emitted `1.` for every item. The committed
  registry had been hand-corrected to `2.`, `3.`, `4.` after the last
  generation, so the file and its generator disagreed.
- The per-machine `settings/ecosystem.yaml` still carried `dhara` with
  `status: active`, while its own description said it was "not a core
  fleet component". Regenerating from it put a retired component back
  into the published registry.

Both had to be fixed before the registry could be regenerated at all,
which is what Phase 3 needed in order to change it.

## 4.5 Requirements

| ID | Requirement | Fulfilled by |
|---|---|---|
| `REQ-FLEETREG-001` | Mahavishnu resolves exactly one repository manifest path | Phase 1 |
| `REQ-FLEETREG-002` | Bodai component registry is split by ecosystem scope with no filename collision | Phase 2 |
| `REQ-FLEETREG-003` | Bodai component registry carries the ADR 019 core set | Phase 2 |
| `REQ-FLEETREG-004` | Proprietary and soon-private components are excluded from published registry output | Phase 3 |

Declarations live in this file's frontmatter. Every implementation site
must carry a marker the audit can find: `# req: REQ-FLEETREG-00N`
(inline comment), `# Implements: REQ-FLEETREG-00N` (docstring), or
`@pytest.mark.req(["REQ-FLEETREG-00N"])` (test marker). The Bodai-side
requirements are declared with `implementation_repo: bodai`, so
`scripts/audit_requirements.py` verifies the marker in that repository
rather than reporting it as missing.

## 5. Implementation Phases

### Phase 1: Retire `settings/repos.yaml` in Mahavishnu

**Goal:** one manifest path in Mahavishnu, and no dangling reference to a
file that no longer exists.

**Repository:** mahavishnu
**Branch:** `feat/fleet-registry-consolidation`
**Worktree:** `~/.local/state/mahavishnu/worktrees/mahavishnu/feat-fleet-registry-consolidation`

**Tasks:**

- [x] Delete the local `settings/repos.yaml` (gitignored, so a working-tree
  deletion only).
- [x] Delete the tracked `settings/repos.yaml.example`.
- [x] `mahavishnu/core/bootstrap.py` — remove the `fallback_path` branch
  from `_resolve_repos_path()`. The `ConfigurationError` names only
  `settings/ecosystem.yaml`. Add `# Implements: REQ-FLEETREG-001` to
  the function docstring.
- [x] `mahavishnu/worktree_cli.py` — remove the second fallback from
  `_scan_resolve_repos_path()`; its stderr message names only the
  canonical manifest.
- [x] `mahavishnu/core/config_validator.py` — delete `ConfigurationWizard`
  (the only writer of `settings/repos.yaml`); rename
  `validate_repos_yaml()` to `validate_manifest()` and drop its
  deprecation warning; point `validate_config()` at `ecosystem.yaml`.
- [x] `mahavishnu/cli/config_validator.py` — default `repos_path` to
  `ecosystem.yaml`.
- [x] `mahavishnu/core/errors.py` — the three `RECOVERY_GUIDANCE` entries
  name only `settings/ecosystem.yaml`.
- [x] `settings/mahavishnu.yaml` — drop the "falls back to
  settings/repos.yaml" comment at line 17.
- [x] `settings/mahavishnu.yaml.example` — change line 4 to
  `repos_path: settings/ecosystem.yaml`. **This is the fresh-install
  fix; it is not optional.**
- [x] `settings/README.md` — delete the `repos.yaml` table row (line 14).
- [x] `mahavishnu/repo_cli.py` — fix the module docstring (line 3) and the
  `REPOS_CATALOG_PATH` comment (lines 17-18) to say `ecosystem.yaml`.
- [x] `mahavishnu/task_cli.py` — fix the `complete_repository` docstring
  (line 54); it reads the `MAHAVISHNU_REPOS` environment variable and
  a hardcoded list, never a file.
- [x] `mahavishnu/agents/mahavishnu_agent.py`,
  `mahavishnu/cli/index_cli.py`, `mahavishnu/mcp/server_core.py`,
  `mahavishnu/core/worktree_providers/pre_migrate.py`,
  `mahavishnu/core/worktree_validation.py`,
  `mahavishnu/core/merge_to_main.py` — the docstring and message
  references.
- [x] `monitoring/backup_system.py:375` — replace the `"**/repos.yaml"`
  backup glob with the ecosystem manifest.
- [x] `.gitignore` — remove the `settings/repos.yaml` rule from both
  blocks (lines 122 and 377).
- [x] `tests/unit/test_registry_sync.py` — remove `LEGACY_PATH`, the
  `test_new_server_not_added_to_legacy` test, and the legacy branch of
  the superset assertion. Keep every assertion about `ECOSYSTEM_PATH`.
- [x] `tests/unit/test_repo_cli_coverage.py:26`,
  `tests/unit/test_cli.py:190,201` — fix the stale docstrings.
- [x] `mahavishnu/core/app.py:197`,
  `mahavishnu/core/code_index/path_validation.py:11`,
  `mahavishnu/core/errors.py:1537`,
  `mahavishnu/core/unified_config.py:4` — the four references this task
  list did not name. Each is a live instruction rather than a dated
  record: a docstring promising a fallback that Phase 1 removed, and an
  error message sending an operator to the retired file. They were found
  by running the exit criterion's grep, which lists them.
- [x] `CLAUDE.md:282`, `QWEN.md:89,91,145`, `README.md:232`,
  `docs/CONFIGURATION.md:108`, `docs/ECOSYSTEM.md`,
  `docs/FILE_REFERENCE.md:68`, `docs/REPOSITORY_ROLES.md:24`,
  `docs/PRODUCTION_DEPLOYMENT_GUIDE.md:319`,
  `docs/incident-response/DISASTER_RECOVERY_RUNBOOK.md:560` — update the
  references. ADRs, dated plans, dated reviews and dated verification
  documents are historical records and are left alone.
- [x] Run `python scripts/audit_requirements.py` and confirm
  `REQ-FLEETREG-001` resolves to a marker and no new orphans appear.

**Exit criteria:**

- `git grep -n "repos\.yaml" -- mahavishnu settings monitoring` returns
  nothing outside the retirement notes that explain why the file is
  gone. Five lines qualify: `bootstrap.py`, `config_validator.py` (two),
  `repo_cli.py`, and `worktree_cli.py`. Each says on the same line that
  the file was retired or is legacy.
  `tests/unit/test_registry_sync.py::TestLegacyFileRetired::test_live_code_does_not_reference_the_retired_manifest`
  enforces this, so a future edit that reintroduces a live mention fails
  the suite rather than the review.
- `python -c "from mahavishnu.core.bootstrap import load_config; load_config()"`
  succeeds with `settings/ecosystem.yaml` present.
- The same command raises `ConfigurationError` naming only
  `settings/ecosystem.yaml` when the manifest is absent.
- `pytest tests/unit/test_registry_sync.py tests/unit/test_repo_cli_coverage.py`
  passes.

#### Integration Contract

- **Triggered from**: `mahavishnu/core/bootstrap.py::load_config()`,
  which calls `_resolve_repos_path()` on every settings load, including
  MCP server startup and every CLI entry point.
- **Returns to / updates**: `MahavishnuSettings.repos_path`
  (`settings/mahavishnu.yaml:18`) — a single value,
  `settings/ecosystem.yaml`. No other path is consulted.
- **Demonstrable by**:
  `python -c "from mahavishnu.core.bootstrap import load_config; load_config()"`
  raises `ConfigurationError` whose message names `settings/ecosystem.yaml`
  and not `settings/repos.yaml`, when the manifest is absent.
- **Rollback signal**: `ConfigurationError: No repository configuration found` at startup for any operator whose working tree holds only the old
  `repos.yaml`. Revert the Phase 1 commit; the fallback branch is a
  three-line restore.
- **Observability added**: the existing
  `logger.warning("Repository config fallback: ...")` line is removed with
  the branch it described. The replacement signal is the
  `ConfigurationError` message itself, which names the single path an
  operator must create.

### Phase 2: Split and rename the Bodai component registry

**Goal:** the Bodai registry has one file per ecosystem scope, no filename
collision with Mahavishnu's manifest, and the full ADR 019 core set.

**Repository:** bodai
**Branch:** `feat/registry-split`
**Worktree:** `~/.local/state/mahavishnu/worktrees/bodai/feat-registry-split`

**Tasks:**

- [x] Create `config/components.yaml` from the core entries of
  `config/ecosystem.yaml`: `mahavishnu`, `akosha`,
  `session-buddy`, `crackerjack`. Keep the `components:` map shape and
  every existing field (`name`, `role`, `port`, `repo`, `nicknames`,
  `start_command`, `status`, `description`).
- [x] **Add the two missing core components** to `config/components.yaml`:
  \- `oneiric` — `role: resolver` (or `foundation`), `port: 8681`,
  `repo: ~/Projects/oneiric`, `start_command: ["python", "-m",       "oneiric.mcp.server"]`, `status: production`. The port must match
  `config/portmap.yaml:22`.
  \- `mcp-common` — `role: foundation`, no `port` (it is a library
  with no server), `repo: ~/Projects/mcp-common`, `status:       production`.
- [x] Create `config/mcp-servers.yaml` from the `*-mcp` entries of
  `config/ecosystem.yaml` (graphics-mcp, porkbun-dns-mcp,
  porkbun-domain-mcp, neo4j-mcp, spline-mcp, synxis-crs-mcp,
  synxis-pms-mcp, excalidraw-mcp, raindropio-mcp, opera-cloud-mcp,
  unifi-mcp, mailgun-mcp, langsmith-mcp, css-mcp, archive-org-mcp,
  medium-mcp, scapy-mcp). Same field shape.
- [x] **Remove `fastblocks`, `splashstand`, and `mdinject`** from both
  files. They are not core Bodai components and do not belong with the
  `*-mcp` servers. They remain in Mahavishnu's canonical manifest.
- [x] Delete `config/ecosystem.yaml`.
- [x] `config/portmap.yaml` — **keep** `8679: mdinject`. Add a comment
  recording that mdinject is out of the core component registry and
  that the port map is the port authority independent of registry
  scope. Confirm `fastblocks` and `splashstand` hold no allocation
  (they hold none today; `8684` and `8685` are crackerjack's).
- [x] `bodai/core/config.py` — `load_ecosystem()` reads
  `config/components.yaml`; add `load_mcp_servers()` reading
  `config/mcp-servers.yaml`. Add `# Implements: REQ-FLEETREG-002` and
  `# Implements: REQ-FLEETREG-003` to the module or function
  docstrings.
- [x] `bodai/cli.py:306` — report both registries; the summary line
  becomes `components.yaml: N components` plus
  `mcp-servers.yaml: M servers`.
- [x] `bodai/tests/test_portmap_sync.py` — read **both** files:
  \- add `_load_components()` and `_load_mcp_servers()` helpers;
  \- `_ecosystem_ports()` merges both files' ports;
  \- `TestEcosystemComponentPaths` and
  `TestThreeSourceAgreement.test_no_port_claimed_by_two_components`
  merge both files — cross-file collision detection is the point of
  the merge and must not be weakened;
  \- `test_new_server_component_declared` and
  `test_n8n_mcp_is_not_an_active_component` read
  `mcp-servers.yaml`;
  \- `test_no_component_claims_the_retired_curator_port` merges both.
  \- Add `@pytest.mark.req(["REQ-FLEETREG-002"])` to the new
  cross-file collision test.
- [x] `bodai/.gitignore` — replace the `config/ecosystem.yaml` rule with
  rules for the two new names **only if** they are to stay untracked.
  `config/components.yaml` uses `~/Projects/...` tilde paths and is
  publishable; decide and record whether it is tracked or ignored, and
  make the ignore rule and the index agree. The same applies to
  `config/storage-map.yaml`, whose absolute-path content has not been
  checked.
- [x] `bodai/docs/plans/2026-02-20-bodai-design.md` and
  `bodai/docs/plans/2026-02-20-bodai-implementation.md` — update the
  `config/ecosystem.yaml` references to the new paths.

**Exit criteria:**

- `pytest tests/test_portmap_sync.py` passes.
- `bodai` CLI reports six core components and seventeen MCP servers.
- `rg -n "config/ecosystem\.yaml"` in the Bodai tree returns no hit
  outside `docs/` history.

#### Integration Contract

- **Triggered from**: `bodai/core/config.py::load_ecosystem()` (the core
  registry), `::load_mcp_servers()` (the integration servers), and
  `::load_all_components()` (both). The operational surfaces — health
  checks, start, stop — call the third; the CLI's `config validate`
  calls the first two; `config show` and `bodai health` call the third.
- **Returns to / updates**: `config/components.yaml` and
  `config/mcp-servers.yaml` on disk; `Ecosystem` model instances in
  `bodai/models/ecosystem.py`, each carrying the `scope` it was loaded
  from; the port map at `config/portmap.yaml` remains the port authority
  and is not modified except for the added comment.
- **Demonstrable by**: `pytest tests/test_portmap_sync.py` — green, and
  `python -m bodai.cli config validate` prints `components.yaml: 6 components` and `mcp-servers.yaml: 19 servers`.
- **Rollback signal**: `TestThreeSourceAgreement::test_ecosystem_ports_match_portmap`
  failing, or a port collision reported by
  `test_no_port_claimed_by_two_components` — either means the split moved
  a component to the wrong file. Revert the Phase 2 commit.
- **Observability added**: the Bodai CLI status line now reports the two
  registries separately, so a component that moves between scopes changes
  a visible count instead of silently disappearing. The health listing
  carries a **Scope** column, so an operator can tell a core component
  from an integration server in the same table.

### Phase 3: Keep proprietary components out of published output

**Goal:** no proprietary or soon-private component appears in a tracked
file in a public repository.

**Repositories:** mahavishnu (primary), bodai (review)

**Tasks:**

- [x] Add a `visibility: private` marker to the catalog schema so a
  component's visibility is a declared fact rather than an inference
  from its git remote, and have the registry generator drop such a
  component from every section of the rendered document.
- [x] Mark `splashstand`, `mdinject`, `flowscape`, and
  `jinja2-custom-delimiters` `visibility: private` in the per-machine
  `settings/ecosystem.yaml`.
- [x] Remove their entries from the tracked
  `settings/registry_metadata.yaml` — the per-repo annotation block and
  the Phase 0.8 `phase_order` list.
- [x] Remove the `splashstand` section mapping and the comment naming it
  from `scripts/regen_bodai_registry.py`.
- [x] Fix the generator's ordered lists, which emitted `1.` for every
  item. The committed registry had been hand-corrected to `2.`, `3.`, `4.`
  after the last generation, which is why `--check` was already failing
  before this phase.
- [x] Correct `dhara`'s status in the per-machine catalog from `active`
  to `excluded`. Its own description says it is "not a core fleet
  component", but `status: active` put it back into the published
  registry on regeneration.
- [x] Verify the generated `BODAI_REPO_REGISTRY.md` contains no
  proprietary name after regeneration, and that
  `python scripts/regen_bodai_registry.py --check` exits zero.

**Scope note.** The phase as first written asked for every tracked file
to stop naming a proprietary component. That is not achievable without
breaking things, and the measurement shows why: about seventy tracked
mentions remain across thirty files. They fall into three groups.

1. *Load-bearing.* `scripts/audit_mcp_launchers.py` carries
   `flowscape` and `jinja2-custom-delimiters` in a skip-list,
   `mahavishnu/workers/registry.py` registers an `application-mdinject`
   worker, and `patterns/**/*.yaml` lists `splashstand` as a source
   repo. Removing a name from any of these changes behaviour.
2. *Historical.* Dated decisions, dated reports, dated security
   verifications, feature-tracking entries, and plans. These are records
   of what was decided and audited at the time.
3. *Fleet-composition documentation.* `docs/GETTING_STARTED.md`,
   `docs/REPOSITORY_ROLES.md`, `docs/CODE_INDEXING.md`, and
   `docs/mcp/SERVER_MIGRATION_TRACKER.md` describe the fleet's
   composition, which on this machine includes those repos.

This phase therefore covers the **publication path** — the published
registry document, the generator that writes it, and the tracked overlay
it reads — which is the artifact explicitly designed to be published.
Group 1 stays because removing a name would change behaviour. Group 2
stays because it is dated history. Group 3 is a judgement call about how
much of the operator's own fleet composition to publish, and it is left
for the operator rather than decided here.

**Exit criteria:**

- `grep -c "splashstand\|mdinject\|flowscape\|jinja2-custom-delimiters"`
  returns zero for `BODAI_REPO_REGISTRY.md`,
  `scripts/regen_bodai_registry.py`, and `settings/registry_metadata.yaml`.
- `python scripts/regen_bodai_registry.py --check` exits zero.

#### Integration Contract

- **Triggered from**: `scripts/regen_bodai_registry.py`, run manually or
  by the Crackerjack merge gate; it merges
  `settings/registry_metadata.local.yaml` into the overlay at render time.
- **Returns to / updates**: `BODAI_REPO_REGISTRY.md` (tracked, public) —
  regenerated with proprietary components absent; and
  `settings/ecosystem.yaml` (gitignored, per-machine) — which carries the
  `visibility: private` marker that decides what is withheld.
- **Demonstrable by**: `python scripts/regen_bodai_registry.py --check`
  exits zero, and `grep -c "splashstand" BODAI_REPO_REGISTRY.md` returns
  no match.
- **Rollback signal**: the `--check` gate failing after regeneration, or
  an operator reporting a legitimate component missing from the published
  registry. Revert the Phase 3 commit.
- **Observability added**: the exclusion is visible in the rendered
  document rather than silent — a withheld repo leaves no row at all, and
  the summary count drops, so the difference between the published set
  and the per-machine catalog is legible in the output.

#### Per-machine steps (not carried by the merge)

Two of this phase's effects live in a **gitignored** file, so they do
not travel with the branch. They are operator steps on each machine
that generates the registry:

1. `settings/ecosystem.yaml` carries the `visibility: private` markers
   and the corrected `dhara` status. The file is per-machine by design
   — it holds this machine's absolute paths — so the markers are
   per-machine too. A machine whose catalog lists a proprietary
   repository *without* the marker will publish it. **Tracking the
   private names in order to withhold them would defeat the purpose**,
   so no such list exists in tracked data; the tracked template
   `settings/ecosystem.yaml.example` documents the field so the marker
   is discoverable.
2. The retired `settings/repos.yaml` is deleted from the working tree.
   It is gitignored, so the branch cannot delete it for anyone else,
   and with the ignore rule gone it would otherwise sit in the working
   tree as an untracked file that `git add .` could sweep back into the
   tracked tree.

Both were carried out on this machine before the merge. Verify them
with:

```bash
grep -c "visibility: private" settings/ecosystem.yaml   # 4
ls settings/repos.yaml                                    # should not exist
python scripts/regen_bodai_registry.py --check            # exit 0
```

## 6. Required Code Changes

**mahavishnu**

- [x] `settings/repos.yaml` (delete, untracked)
- [x] `settings/repos.yaml.example` (delete, tracked)
- [x] `settings/mahavishnu.yaml`
- [x] `settings/mahavishnu.yaml.example`
- [x] `settings/README.md`
- [x] `mahavishnu/core/bootstrap.py`
- [x] `mahavishnu/worktree_cli.py`
- [x] `mahavishnu/core/config_validator.py`
- [x] `mahavishnu/cli/config_validator.py`
- [x] `mahavishnu/core/errors.py`
- [x] `mahavishnu/agents/mahavishnu_agent.py`
- [x] `mahavishnu/cli/index_cli.py`
- [x] `mahavishnu/mcp/server_core.py`
- [x] `mahavishnu/core/worktree_providers/pre_migrate.py`
- [x] `mahavishnu/core/worktree_validation.py`
- [x] `mahavishnu/core/merge_to_main.py`
- [x] `mahavishnu/repo_cli.py`
- [x] `mahavishnu/task_cli.py`
- [x] `monitoring/backup_system.py`
- [x] `.gitignore`
- [x] `tests/unit/test_registry_sync.py`
- [x] `tests/unit/test_bootstrap.py`
- [x] `tests/unit/test_worktree_cli.py`
- [x] `tests/unit/test_config_validator.py`
- [x] `tests/unit/test_config_validator_cli.py`
- [x] `tests/unit/test_unified_config.py`
- [x] `tests/unit/test_errors.py`
- [x] `tests/unit/test_repo_cli_coverage.py`
- [x] `tests/unit/test_cli.py`
- [x] `CLAUDE.md`, `QWEN.md`, `README.md`, `docs/CONFIGURATION.md`,
  `docs/ECOSYSTEM.md`, `docs/FILE_REFERENCE.md`,
  `docs/REPOSITORY_ROLES.md`, `docs/PRODUCTION_DEPLOYMENT_GUIDE.md`,
  `docs/incident-response/DISASTER_RECOVERY_RUNBOOK.md`

**bodai**

- [x] `config/components.yaml` (new)
- [x] `config/mcp-servers.yaml` (new)
- [x] `config/ecosystem.yaml` (delete)
- [x] `config/portmap.yaml` (comment only)
- [x] `bodai/core/config.py`
- [x] `bodai/cli.py`
- [x] `bodai/tests/test_portmap_sync.py`
- [x] `bodai/.gitignore`
- [x] `bodai/docs/plans/2026-02-20-bodai-design.md`,
  `bodai/docs/plans/2026-02-20-bodai-implementation.md`

## 7. Validation Matrix

| Command | Expected | Evidence |
|---|---|---|
| `git grep -n "repos\.yaml" -- mahavishnu settings monitoring` | only the retirement notes | terminal |
| `python -c "from mahavishnu.core.bootstrap import load_config; load_config()"` | succeeds | terminal |
| `pytest tests/unit/test_registry_sync.py` (mahavishnu) | passed | terminal |
| `pytest tests/unit/test_repo_cli_coverage.py` (mahavishnu) | passed | terminal |
| `python scripts/audit_requirements.py` (mahavishnu) | `REQ-FLEETREG-001` resolved, no new orphans | terminal |
| `pytest tests/test_portmap_sync.py` (bodai) | passed | terminal |
| `python -m bodai.cli config validate` | `components.yaml: 6 components`, `mcp-servers.yaml: 19 servers` | terminal |
| `python scripts/regen_bodai_registry.py --check` (mahavishnu) | exit 0 | terminal |
| `crackerjack run -v` (both repos) | merge gate green | terminal |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| A fresh install breaks because the example template still names the deleted file | Certain if unaddressed | Phase 1 task for `settings/mahavishnu.yaml.example` is explicit and non-optional; the exit criterion exercises the missing-manifest error path |
| The retired file reappears because the config validator can still write it | Certain if unaddressed | `ConfigurationWizard` — the only writer — is deleted rather than re-pointed; a test asserts the file and its example template do not exist |
| Re-pointing the config validator at `ecosystem.yaml` truncates its `roles` taxonomy and `coordination` block | High if the wizard were re-pointed | The wizard is deleted instead of re-pointed; `validate_config()` only reads, and its fixture tests were renamed to `ecosystem.yaml` |
| An operator's working tree holds only `settings/repos.yaml` | Low — the file is gitignored, so no clone ships it | The fallback branch is a three-line restore; the Phase 1 commit is revertible independently of Phase 2 |
| Splitting the registry drops a component from every consumer | Medium | `test_no_port_claimed_by_two_components` merges both files, so a component lost in the split shows as a missing port rather than silence. The operational surfaces read `load_all_components()`, which spans both registries — the split is a file boundary, not a coverage boundary |
| The cross-repo checks pass vacuously | Medium — the three third-source assertions derive the projects root from the repository root, so in a worktree they scan the worktrees bucket, which holds no sibling repositories | Run them from a main checkout under `~/Projects`, or point the scan at that root. The portmap range guard (`test_the_registry_scope_matches_the_portmap_ranges`) is not affected: it reads bodai's own files |
| `oneiric` at 8681 disagrees with what oneiric actually binds | Medium — 8681 was allocated 2026-09-21 | The registry value is correct — oneiric's own `oneiric/cli/mcp.py` sets `DEFAULT_MCP_PORT = 8681`. The third-source test cannot catch a conflict here: oneiric declares no MCP port in `settings/`, only `mqtt_port: 1883` and `metrics_port: 15692`. Verify against the code default, not the test |
| Removing proprietary names breaks a fleet tool | Low — `audit_mcp_launchers.py` reads Mahavishnu's manifest, not the Bodai registry, and its skip-list entries are names, not registry lookups | Phase 3 sweeps each tracked file individually and the Crackerjack gate runs the full suite |
| The `*-mcp` publication target (`www-mcp-servers`) has no docs surface | Certain | Phase 2 does not publish; the publication lands in the follow-on inventory plan |
| Another session's working-tree change conflicts during merge | Medium — two sessions are live in Mahavishnu | Each phase merges to local `main` separately; the squash subject shape is `merge: <branch> -> main` |

## 9. Decision Rule

The plan is done when:

1. `settings/repos.yaml` does not exist in the Mahavishnu repository in
   any form, and no live source file or live documentation file
   references it. A mention survives only in a retirement note that
   carries the retirement date, or in a dated record. The rule is
   enforced by
   `tests/unit/test_registry_sync.py::TestLegacyFileRetired`, not by
   review.
2. `settings/mahavishnu.yaml.example` resolves to
   `settings/ecosystem.yaml`, and a fresh install loads configuration
   without the operator creating a second manifest.
3. The Bodai repository has `config/components.yaml` and
   `config/mcp-servers.yaml`, `config/ecosystem.yaml` is gone, and
   `pytest tests/test_portmap_sync.py` passes against both.
4. `config/components.yaml` names all six ADR 019 core components, and
   the operational surfaces (health, start, stop) still cover the
   integration servers. The registry files are split by scope; the
   fleet's operations are not.
5. No proprietary or soon-private component name appears in the
   **published registry** — `BODAI_REPO_REGISTRY.md`, the generator that
   writes it, and the tracked overlay it reads — in any section of the
   rendered document, including the Deprecated/Archived section, the
   Excluded section, and the summary counts. Names remain elsewhere in
   tracked files: in load-bearing configuration (the launcher-audit
   skip-list, the worker registry, the pattern configs), where removing
   one changes behaviour; in dated records; and in documentation of the
   operator's own fleet composition, which is the operator's judgement
   call, not this plan's. See
   `docs/decisions/2026-11-22-registry-scope-and-private-component-withholding.md`.
6. `crackerjack run -v -f` is green in mahavishnu. In bodai two hooks
   fail for reasons that predate this change and are not caused by it:
   `osv-scanner` reports 19 dependency advisories and fails identically
   on bodai's `main`, and `check-local-links` reports 26 sibling-repository
   links in `docs/memory/INDEX.md` that resolve from `~/Projects/` but
   not from a worktree. Both were measured against the unmodified
   checkout before this plan started.

If scope pressure forces a cut, **Phase 1 is never cut** — it removes a
known confusion and fixes a known fresh-install defect at the lowest cost
of the three phases. Phase 2's `mcp-servers.yaml` extraction is the
next-to-cut, because the split can be deferred to the inventory plan that
will consume it. Phase 3's per-file sweep beyond the registry generator
is the most deferrable, except for the entries that must move before the
inventory publishes.

## References

- `docs/decisions/2026-11-08-mcp-tool-component-prefix-convention.md`
- `docs/decisions/mcp-backend-wiring-discipline.md`
- `docs/adr/019-legacy-mcp-server-decommissioning.md` — the core component set
- `docs/adr/020-bodai-ecosystem-memory-architecture.md` — canonical ownership per information kind
- `docs/decisions/wire-up-contract.md` — the policy this plan implements
- `docs/plans/TEMPLATE.md` — the plan shape this document follows
- `docs/plans/2026-08-25-bodai-cli-audit.md` (archived) — the CLI inventory whose JSON this plan's sibling work will supersede
- Bodai memory m#10700 (split ownership for the Bodai inventory),
  m#10702 (Mahavishnu manifest is canonical),
  m#10703 (the Bodai registry is separate),
  m#10726 (the `repos.yaml` and missing-core-component findings)
