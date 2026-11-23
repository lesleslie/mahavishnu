---
status: complete
role: implementation
kind: plan
date: 2026-11-22
last_reviewed: 2026-11-23
superseded_by:
topic: private-repo-leak-scrub
title: "Private Repository Leak Scrub — keep proprietary names out of published artifacts"
requirements:
  - id: REQ-PRIVSCRUB-001
    title: "No proprietary repository name appears in a committable file outside a dated-history path"
    implementation_repo: mahavishnu
  - id: REQ-PRIVSCRUB-002
    title: "Crackerjack's published defaults and CLI reference name no private repository"
    implementation_repo: crackerjack
  - id: REQ-PRIVSCRUB-003
    title: "Mahavishnu's live documentation, patterns, and scripts name no private repository"
    implementation_repo: mahavishnu
  - id: REQ-PRIVSCRUB-004
    title: "Bodai's portmap ships in its sdist without naming a private repository"
    implementation_repo: bodai
  - id: REQ-PRIVSCRUB-005
    title: "The private-application worker is reachable from per-machine configuration"
    implementation_repo: mahavishnu
  - id: REQ-PRIVSCRUB-006
    title: "Bodai's third-source portmap assertion fails loudly when it discovers no repositories"
    implementation_repo: bodai
---

# Private Repository Leak Scrub

## 1. Outcome

No proprietary repository name appears in any file that ships in a published
artifact, or in any live tracked file of a public repository.

Concretely, after this plan ships:

- The three public repositories that publish to PyPI — `mahavishnu`,
  `crackerjack`, `bodai` — carry no proprietary project name in their
  wheels or source distributions.
- Crackerjack's Xcode defaults name a generic project rather than a
  private application, and its CLI reference shows a placeholder path
  rather than the operator's filesystem.
- Mahavishnu's live documentation, its scaffolding patterns, its fleet
  audit scripts, and its worker registry name no private project.
- Bodai's port allocation map — which ships in the `bodai` sdist — names
  no private project.
- A guard in each of the three repositories fails when a proprietary name
  reappears in a live tracked file.

**The proprietary set is not named in this plan.** The names live in
`~/.local/state/mahavishnu/private-repos.txt`, outside every repository,
because tracking the names in order to withhold them defeats the purpose
— the same rule the registry-withholding decision already established.

**Success signal**: each repository's guard test fails when a
proprietary name is introduced into a live tracked file, and passes on
the scrubbed tree; the built sdists contain no proprietary name.

## 2. Goals

1. Remove every proprietary repository name from the live tracked files
   of the three public repositories.
2. Move the two entries that do real work out of tracked files and into
   per-machine configuration, so the operator's machine keeps behaving
   the same way.
3. Replace crackerjack's private-application Xcode defaults with a
   generic default that behaves identically.
4. Give each repository a guard that fails loudly on a reintroduction.
5. Fix Bodai's third-source portmap assertion, which passes vacuously
   outside a `~/Projects` checkout.

## 3. Non-goals

1. **Rewriting git history.** The repositories are public on GitHub and
   the names are already in their history. Rewriting it is destructive
   and was declined.
2. **Scrubbing dated records.** ADRs, dated plans, dated reviews, the
   CHANGELOG, the archive index, dated audits, and dated security
   verifications record what was decided and when. They keep their names.
3. **The legal-posture document.** `docs/legal/GDPR_POSTURE.md` analyses
   one proprietary product in depth. It is a point-in-time analysis bound
   to a dated ADR review and is treated as a dated record; it is flagged
   to the operator separately, because moving it out of the public
   repository is a stronger action than this plan takes.
4. **Repositories that are not public.** Only the three public
   repositories are in scope.

## 4. The rule this plan enforces

A proprietary repository name may appear in a tracked file only under a
dated-history path. Everything else — source, configuration, patterns,
scripts, tests, live documentation — is clean.

The boundary is mechanical, not editorial:

| Surface | Rule |
|---|---|
| Source, config, patterns, scripts, tests | no proprietary name |
| Live documentation | no proprietary name |
| Dated-history paths | names retained |

A dated-history path is a directory of dated records (`docs/adr/`,
`docs/plans/`, `docs/reviews/`, `docs/proposals/`, `docs/analysis/`,
`docs/audit-inventory/`, `docs/feature-tracking/`, `docs/followups/`,
`docs/specs/`, `docs/legal/`, `docs/decisions/`, `docs/security/`) or a
dated document (`CHANGELOG.md`, `docs/archive-index.md`).

## 5. Constraints

1. **Work happens in worktrees** and lands on the local `main` branch.
   Nothing is pushed; the push is the operator's.
2. **The operator's other sessions keep their work.** No stash, no reset,
   no checkout over a shared tree.
3. **Behaviour is preserved.** The scrub changes what is published, not
   what the operator's machine does.
4. **No tracked list of private names.** The guard reads a file outside
   every repository.

## 6. Approach

### 6.1 The guard

One test per repository, same shape, in that repository's own test tree.
It is deliberately not a shared library: a guard that depends on a
published version of another repository lags behind the code it guards.

The guard:

1. Reads the proprietary names from `BODAI_PRIVATE_REPOS` (comma
   separated) or from `~/.local/state/mahavishnu/private-repos.txt`.
   With neither present the test is a no-op — a fresh machine has no
   proprietary repositories to guard.
2. Enumerates the files git would accept with
   `git ls-files --cached --others --exclude-standard -z`, so it never
   reads an archive, a virtualenv, or a cache.
3. Skips the dated-history paths.
4. Fails with the file and line of every hit.

The guard is necessarily local. It protects the operator's private names
in the operator's repositories; it is not a mechanism for a third party
to police what they publish, because a third party does not have the
names and must not be given them.

### 6.2 The per-machine relocation

The two load-bearing entries move to the mechanism that already exists
for exactly this purpose:

- **The private-application worker.** `mahavishnu/workers/registry.py`
  declares the worker in the in-code `WORKER_REGISTRY` dict. The
  capability-driven registry already exists — `settings/mahavishnu.yaml`
  carries a `worker_registry:` block that Oneiric loads into
  `MahavishnuSettings.worker_registry`, and `get_worker_entry()`
  consults it before falling back to the in-code dict. The entry moves to
  the operator's gitignored `settings/local.yaml`, which the same
  layering mechanism loads. The worker stays reachable; the name leaves
  the tracked tree.
- **The audit skip-lists.** `scripts/audit_mcp_launchers.py` carries a
  special-case transport entry and an out-of-scope list. The
  out-of-scope list keeps its public entries and drops the private ones;
  the special-case entry moves to the per-machine catalog the script
  already reads.

### 6.3 The generic defaults

Crackerjack's Xcode defaults become a generic project name. The Xcode
path is opt-in (`xcode_tests` defaults to false) and the current default
already points at a path that does not exist in the published package, so
the substitution is behaviour-preserving.

The two remaining scripts that hard-code a project list become
discovery-based rather than name-based: they enumerate the operator's
project directories instead of naming them.

## 7. Phases

### Phase A — Crackerjack

**A1. Generic Xcode defaults.** `crackerjack/cli/constants.py`,
`crackerjack/cli/options.py`, `crackerjack/config/settings.py`,
`crackerjack/models/config.py`, `crackerjack/models/config_adapter.py`,
`crackerjack/models/pydantic_models.py`, `crackerjack/models/protocols.py`,
`crackerjack/managers/test_command_builder.py`,
`crackerjack/managers/test_manager.py`, and the matching tests.

**A2. Published documentation.** `docs/CLI_REFERENCE.md` shows the
operator's absolute path and a private project name in the
`BODAI_ECOSYSTEM_CONFIG` example; `docs/MCP_GLOBAL_MIGRATION_GUIDE.md`
names a private project in a removal note.

**A3. Comments and fixtures.** The remaining source comments and the
test fixtures that use a private project as an arbitrary string.

**A4. The guard.** `tests/unit/test_private_repo_leaks.py`.

### Phase B — Mahavishnu

**B1. Live documentation.** `docs/GETTING_STARTED.md`,
`docs/REPOSITORY_ROLES.md`, `docs/CODE_INDEXING.md`,
`docs/mcp/SERVER_MIGRATION_TRACKER.md`.

**B2. The worker registry.** Remove the private-application worker from
the in-code dict; add it to the operator's `settings/local.yaml`.

**B3. Patterns.** The four pattern files that cite a private project as
their source.

**B4. Scripts.** `scripts/audit_mcp_launchers.py`,
`scripts/marketplace/compile_mcp_servers.py`,
`scripts/maintenance-reminder.sh`, and the generated
`scripts/marketplace/migration-report.json`.

**B5. Test fixtures.** The tests that use a private project name as an
arbitrary string.

**B6. The guard.** `tests/unit/test_private_repo_leaks.py`.

### Phase C — Bodai

**C1. The portmap.** `config/portmap.yaml` — the allocation row, and
the comments that name the previous holder.

**C2. The portmap document.** `docs/portmap.md`.

**C3. The third-source assertion.** `tests/test_portmap_sync.py` — the
helper that discovers repository-declared ports resolves its search root
from the checkout's parent directory, so outside a `~/Projects` checkout
it discovers nothing and the assertion passes vacuously. The helper
resolves the root from the tracked registry's own repository paths, and
fails loudly when it finds none.

**C4. The guard.** `tests/test_private_repo_leaks.py`.

## 8. Integration contract

| Deliverable | Triggered from | Returns to / updates | Demonstrable by | Rollback signal | Observability added |
|---|---|---|---|---|---|
| A1 generic defaults | `crackerjack --xcode-tests` | the Xcode command line | `crackerjack --help` shows the generic default | the Xcode command references a project the operator did not name | none — a default value |
| A2 published docs | a reader of the published docs | nothing | `rg` finds no proprietary name in `docs/` | n/a — documentation | none |
| A4 / B6 / C4 guards | `pytest` in each repository | the test's exit status | the guard fails on an introduced name | a non-zero pytest exit | the failing assertion names the file and line |
| B2 worker relocation | `mahavishnu worker` dispatch | the worker registry | the worker is reachable with the operator's `settings/local.yaml` present | `get_worker_entry` raises `RESOURCE_NOT_FOUND` | the existing worker-registry coverage test |
| B3 / B4 scripts | the fleet audit and the marketplace compile | the audit's own output | the audit runs without naming a private project | the audit's summary counts change | the existing audit summary |
| C1 / C2 portmap | the portmap loader | the port allocation table | the built sdist contains no proprietary name | n/a — a registry | none |
| C3 third-source fix | `pytest tests/test_portmap_sync.py` | the assertion's exit status | the assertion fails when no repository is discovered | a non-zero pytest exit with the discovery count in the message | the failure message names the root it searched |

## 9. Verification

1. Each guard test is watched failing before the scrub and passing after.
2. Each repository's own suite is run and green.
3. Each published artifact is built and searched for a proprietary name.
4. The operator's machine behaviour is checked: the private-application
   worker is still reachable, and the fleet audit still runs.

## 10. Residual risk

1. **The names remain in public git history** and in artifacts already on
   PyPI. This plan cleans the tree and the next release; it does not
   retract what is already out.
2. **The guard is local.** It runs where the names are known. A
   repository that never receives a proprietary name needs no guard.
3. **A dated record can be copied into a live file.** The guard catches
   that on the next run.
4. **`docs/legal/GDPR_POSTURE.md` still describes one proprietary
   product in depth.** It is a dated record by this plan's rule, and the
   operator may want it moved out of the public repository.

## 11. Outcome

All three phases shipped. The three repositories publish wheels with no
proprietary name anywhere in them, and their live tracked files carry
none either.

| Repo | Merge | What changed |
|---|---|---|
| crackerjack | `4f24784a` | Generic Xcode defaults in six modules; the CLI reference's operator path and private project replaced with placeholders; a private GitLab project id replaced with an obvious placeholder; comments rewritten to describe the incident class rather than the project it happened to; guard added |
| mahavishnu | `3ff9276d7` | The private worker moved to a gitignored per-machine overlay; the audit script's special case derived from the per-machine catalog and its dead out-of-scope list deleted; two scripts' hardcoded project lists replaced by discovery; the live docs, the patterns' provenance, the machine-local marketplace report and the test fixtures cleaned; guard added |
| bodai | `c0e3689` | The portmap's private allocation recorded without its holder; the portmap document follows; the third-source assertion's search root derived from the tracked registry and made to fail loudly when it discovers nothing; guard added |

Two deviations from the plan as written, both forced by what the code
turned out to be:

**The per-machine worker overlay is a new mechanism, not the existing
one.** The plan said the private worker would move to the
capability-driven `worker_registry:` block. It cannot: `WorkerEntry`
has no `mcp_server` field, `extra="forbid"`, and the legacy
`get_worker_config()` never consults the settings — the projection
into `WorkerEntry` documents that `mcp_server` is "intentionally
dropped". The worker moves to a new gitignored
`settings/workers.local.yaml`, merged into the registry at import. The
plan's intent — the operator's machine keeps the worker, the published
package does not carry the name — holds; the mechanism is different.

**The private worker turned out to be inert.** `WorkerConfig.mcp_server`
is read by no code outside the registry's own definition, and the
worker's `runtime_kind` is `NONE`, so `_create_worker()` would raise
before constructing it. The entry is metadata, not a live dispatch path.
It was still moved rather than deleted, because the operator asked for
that and because a private component is going private next and will
need the same door — but it is worth knowing that nothing was riding on
it.

The published artifacts were checked rather than assumed: the wheels
are clean, and every remaining hit in the source distributions is in a
dated record — the CHANGELOG, dated ADRs, dated plans, dated audits,
dated reviews, the archive index, the dated legal posture, and the
dated security verification. Those keep their names by the operator's
decision, and the names were already public in git history and in the
artifacts already on PyPI.

`docs/legal/GDPR_POSTURE.md` remains the one live-sounding document
that describes a proprietary product in depth. It is a point-in-time
analysis bound to a dated ADR review, so it is treated as a dated
record here. Moving it out of the public repository is a stronger
action than this plan takes, and it is the operator's call.
