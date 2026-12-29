---
status: complete
role: implementation
kind: plan
date: 2026-11-23
last_reviewed: 2026-12-29
superseded_by:
topic: private-product-doc-relocation
title: "Private Product Doc Relocation — move a product's design record out of the public repository"
requirements:
  - id: REQ-DOCRELOC-001
    title: "No tracked file in a public repository enumerates the private repository set"
    implementation_repo: mahavishnu
  - id: REQ-DOCRELOC-002
    title: "The private product repository carries its own design, privacy-posture, and feature records"
    implementation_repo: private-product
  - id: REQ-DOCRELOC-003
    title: "The fleet's MCP wiring rule names no proprietary product"
    implementation_repo: mahavishnu
  - id: REQ-DOCRELOC-004
    title: "Every cross-reference between a public repository and the private product repository resolves"
    implementation_repo: private-product
  - id: REQ-DOCRELOC-005
    title: "The generated indexes agree with the tree after relocation"
    implementation_repo: mahavishnu
  - id: REQ-PRIVSCRUB-007
    title: "A public repository carries no name of a repository that exists on one machine only"
    implementation_repo: fastblocks
  - id: REQ-PRIVSCRUB-008
    title: "The IPC client library hardcodes no path belonging to a one-machine application"
    implementation_repo: private-product
authorization: authorized
---

# Private Product Doc Relocation

> **Status — 2026-12-29 (complete).** Phases A–C landed in `a52341cc2`
> (2026-12-26). Phase D (product-repo relocation) merged in the product
> repository as `16afb0b` (branch `docs/doc-relocation-2026-12-28`,
> 2026-12-28): the four tracked documents live at
> `docs/decisions/0008-scapy-mcp-integration.md`,
> `docs/decisions/0009-multi-agent-review.md`, `docs/legal/GDPR_POSTURE.md`
> and `docs/feature-tracking/scapy-mcp-enrichment.md`, and the implementation
> plan and design specification are tracked under `docs/superpowers/`.
> Phase E merged in mahavishnu as `cda16ea85` (branch
> `feat/doc-relocation-phase-e-2026-12-28`, 2026-12-28): the four tracked
> documents and the two local archive copies are removed, the generated
> indexes are rebuilt, references are repointed at the product repository,
> and the leak guard's dated-record allowlist is trimmed. The guard
> tightening itself landed in `d53347346` (2026-12-28). The four live
> leak-guard violations
> (`.pax/home-assets/skills/find-capability/SKILL.md`,
> `.pax/home-assets/skills/swiftui-ipc-client/SKILL.md`,
> `scripts/audit_scapy_enrichment.py`,
> `tests/unit/scripts_tests/test_audit_scapy_enrichment.py`) were scrubbed
> in `6f0c1e236` (branch `fix/leak-guard-scrub-2026-12-28`, commit
> `c64f38a3b`); `tests/unit/test_private_repo_leaks.py` passes. Phase F3
> merged in the framework repository as `93b6a3d` (branch
> `feat/private-name-guard-2026-12-28`, commit `dfd1b98`, 2026-12-28): the
> private-name guard is live there.

> **How the requirements are marked.** The three requirements this plan
> implements in the product's own repository (`REQ-DOCRELOC-002`,
> `REQ-DOCRELOC-004`, `REQ-PRIVSCRUB-008`) carry
> `implementation_repo: private-product`. That is **not** a repository
> name — it is the description, deliberately, because naming the
> repository here would publish the name this plan exists to withhold.
> `scripts/audit_requirements.py` resolves `implementation_repo` against
> the sibling repositories on disk; a name that does not resolve is filed
> as **unverified** ("the sibling clone is not on disk") rather than as
> an orphan, so the requirement stops being an unwritten promise without
> the name ever entering a public repository. The three
> mahavishnu-side requirements are stamped in the files that enforce
> them: `REQ-DOCRELOC-001` and `REQ-DOCRELOC-003` on
> `tests/unit/test_private_repo_leaks.py`, `REQ-DOCRELOC-005` on the
> generated-index gates in `tests/integration/test_ci_gates.py`.

## 1. Outcome

A proprietary product's design record lives with the product, and no
tracked file in a public repository enumerates the set of repositories
the operator withholds.

Concretely, after this plan ships:

- The four tracked documents that describe one proprietary product's
  private design are in that product's own repository, not in a public
  one.
- The product's implementation plan and design specification — currently
  gitignored local files in a public repository's archive — are tracked
  in the product's own repository, where the clean-room audit trail can
  reach them.
- The fleet's MCP wiring rule keeps its substance and loses its
  proprietary worked example.
- A short, name-free fleet decision keeps the reusable principle the
  product's decision record contributed.
- The public repository's generated indexes agree with the tree.
- Every pointer between the public repository and the product
  repository resolves.

**No proprietary repository name appears in this plan.** The names live
in `~/.local/state/mahavishnu/private-repos.txt`, outside every
repository. This plan is the second application of that rule to the
plan layer: a document whose job is to withhold names must not carry
them, or it publishes the thing it withholds.

**Success signal**: the inventory in §6 comes back empty for every
tracked file except the two dated records this plan leaves standing, and
the product repository's documentation pointers resolve.

## 2. Goals

1. Move the four tracked product documents into the product's own
   repository.
2. Move the product's implementation plan and design specification out
   of a public repository's gitignored archive and into the product's
   repository as tracked files.
3. Reduce the fleet's MCP wiring rule to a name-free statement of the
   rule.
4. Replace the product's decision record in the public repository with a
   short, name-free decision that keeps the fleet-relevant principle and
   drops the product.
5. Remove the enumeration of the private repository set from the one
   tracked plan that carries it.
6. Repair every pointer the move breaks, in both directions.
7. Tighten the leak guard so the relocated paths cannot be re-populated.
8. Remove every hardcoded one-machine project name from the live
   source, live tests and live documentation of the public
   repositories, and guard each against reintroduction.

## 3. Non-goals

1. **Rewriting git history.** The names are already in the public
   repositories' history, and rewriting it is destructive. This plan
   changes the working tree; it does not retract what is already
   committed. §10 states the consequence precisely.
2. **Rewriting the CHANGELOG.** Its entries are release notes. Editing
   them would make the record lie about what was said.
3. **The product's implementation.** This plan moves documentation. It
   changes no behaviour in either repository.
4. **Renumbering the public repository's decision records.** The
   numbering there has pre-existing collisions — `0016-*` appears twice
   alongside `016-*`, and `001-*` and `015-*` also appear twice. That is
   a separate defect with its own blast radius.
5. **The product repository's own documentation hygiene.** Its status
   table is stale and several of its links are broken. Fixing the
   links the move breaks is in scope; fixing the rest is not.

## 4. The rule this plan enforces

The prior plan's rule was: *a proprietary repository name may appear in
a tracked file only under a dated-history path.* §6 shows that rule
leaves two gaps, and this plan closes them.

**Refined rule.** A proprietary name may appear in a tracked file only
where the file is *about* the proprietary subject, and only in
proportion to that subject matter. A file that *enumerates* the
proprietary set is not about any one of them; it is a registry of the
withheld set, and it defeats the withholding no matter which directory
it sits in.

| Surface | Rule |
|---|---|
| Source, config, patterns, scripts, tests | no proprietary name |
| Live documentation | no proprietary name |
| Dated record *about* a proprietary subject | name retained |
| Dated record that *enumerates* the proprietary set | names removed |
| A product's own design record | lives with the product |

The second clause is the change. It does not depend on the directory
the file sits in, which is what makes it enforceable: the prior rule's
directory list was a naming convention, and a convention is easy to
satisfy accidentally.

## 5. Constraints

1. **Work happens in worktrees** and lands on the local `main` branch.
   Nothing is pushed; the push is the operator's.
2. **The operator's other sessions keep their work.** No stash, no
   reset, no checkout over a shared tree.
3. **Behaviour is preserved.** Nothing in either repository's code path
   changes.
4. **No tracked list of private names** — including in this plan, and
   including in the plans that implement it.
5. **The product's clean-room protocol is not disturbed.** The product
   repository is BSD-3-Clause and enforces a clean-room protocol against
   a GPL codebase. Moving documentation into it changes the audit
   trail's contents, not its rules.

## 6. What is published today

Measured on the `main` checkout on 2026-11-23, at commit `668eaf8f7`.
Every row is a file git would push.

| File | Names private repos | Nature of the naming |
|---|---|---|
| `docs/adr/0016-scapy-mcp-integration.md` | 1 | The product's design record: architecture, settings surface, metrics, rollback thresholds, alternatives |
| `docs/legal/GDPR_POSTURE.md` | 1 | The product's privacy posture: data-subject determination, controller/processor framing, lawful basis, DPIA scope |
| `docs/feature-tracking/scapy-mcp-enrichment.md` | 1 | The product's feature wiring state, with an operator-specific absolute path |
| `docs/adr/0016-multi-agent-review.md` | 1 | The multi-agent review of the design record |
| `docs/decisions/mcp-backend-wiring-discipline.md` | 1 | A fleet rule that uses the product as its worked example |
| `docs/plans/.archive/2026-11-22-fleet-registry-consolidation.md` | 4 | **Enumerates the whole private set**: a visibility table, a checklist, and a shell command |
| `docs/plans/2026-11-22-pytest-otel-integration.md` | 1 | One incidental mention |
| `docs/archive-index.md` | 1 | Generated index; rows pointing at the product's gitignored local copies |
| `docs/plans/PLAN_INDEX.md` | 0 | Generated index; rows for the four documents, no private names |
| `CHANGELOG.md` | 1 | Historical release notes |

Two findings in this table are not about the product at all.

**The enumeration is the largest single disclosure.** One tracked plan
lists all four private repositories by name, in a table whose column
header says they are proprietary, and again in a `grep` command that
lists them as shell arguments. It is the exact failure the prior plan
warned about: *tracking the names in order to withhold them defeats the
purpose.* The prior plan's guard does not catch it, because
`docs/plans/` is a dated-history exemption — the file is exempt by
directory, and the content is an enumeration rather than a record about
one of the four.

**The design record describes code that shipped somewhere else.** The
decision record specifies an enrichment-provider abstraction, a
name-driven provider registry with a no-op default, and a nested
enrichment settings block. All three are present, with matching names
and matching defaults, in the private product repository's
implementation. The public repository therefore carries a detailed
specification of a private product's internals — the parts a reader
would most want and the product would most want withheld.

## 7. Approach

### 7.1 Phase A — the enumeration (mahavishnu)

The highest-value, lowest-risk change, and it comes first because it
reduces the disclosure that is largest and least defensible.

The four private names are removed from the fleet-registry plan. The
document's meaning is preserved: the table becomes a row-count and a
rule rather than a list, the checklist refers to the per-machine
catalog, and the verification command reads the names from the catalog
instead of carrying them as literals.

The plan stays a truthful record. It recorded that the registry
excluded four components; it does not need to record which four, and
the per-machine catalog is where that membership already lives.

One incidental mention in a second dated plan goes with it. That plan
describes dependency breadth across the fleet and names a proprietary
component in passing; the sentence reads the same without the name.

**REQ-DOCRELOC-001.**

### 7.2 Phase B — the fleet rule (mahavishnu)

`docs/decisions/mcp-backend-wiring-discipline.md` names the product
nine times as its worked example. The rule is fleet-wide and its
substance does not depend on which product motivated it: a consumer-side
MCP *dependency* is not an exposure, and a consumer-side integration
needs explicit policy coverage rather than a bypass.

The rule is restated with a generic consumer-side case. The amendment
history in its frontmatter keeps the pointer to the review that
triggered it, expressed in terms the review can still be found by.

**REQ-DOCRELOC-003.**

### 7.3 Phase C — the fleet principle (mahavishnu)

The design record's fleet-relevant contribution is one distinction: a
component that *calls* an MCP server is a dependency, while a component
that *serves* an MCP surface is an exposure, and only the second changes
the trust boundary. That distinction is reusable across the fleet and
is worth keeping in the public repository.

A short, name-free decision record states it, with the regulatory
reasoning that makes it non-obvious, and points at the product
repository for the worked instance — a pointer to a repository, not a
name in a table. This is the replacement for the four documents leaving.

**REQ-DOCRELOC-002** (mahavishnu half).

### 7.4 Phase D — the relocation (product repository)

**Landed (2026-12-28)** in the product repository on branch
`docs/doc-relocation-2026-12-28` (commit `5461d74`). The four tracked
documents live at `docs/decisions/0008-scapy-mcp-integration.md`,
`docs/decisions/0009-multi-agent-review.md`, `docs/legal/GDPR_POSTURE.md`
and `docs/feature-tracking/scapy-mcp-enrichment.md`; the implementation
plan and design specification are tracked under `docs/superpowers/` in the
same repository.

The four tracked documents move into the product's own repository, in
that repository's house style rather than the public repository's. Its
decision records use a numbered prefix and a bold-header convention, and
it has no legal or feature-tracking directories yet; those are created
as the documents land.

The product's implementation plan and design specification move out of
the public repository's gitignored archive into the product repository
as tracked files. Two reasons, and the second is the stronger one:

1. Their names appear in the public repository's *tracked* archive
   index, as rows pointing at paths no clone contains — a published
   pointer to a local-only file.
2. The product's clean-room protocol makes the design specification the
   record of what was designed. A specification that lives in a
   gitignored directory of another repository is not reachable by anyone
   auditing the product's provenance.

The product repository's own documentation pointers are repaired in the
same change: its README and contributing guide reference a
superpowers-era path and an ADR directory that exist in neither
repository today, and one pointer embeds an operator-specific absolute
path.

**REQ-DOCRELOC-002** (product half), **REQ-DOCRELOC-004.**

### 7.5 Phase E — the indexes and the guard (mahavishnu)

**Landed (2026-12-28)** in mahavishnu on branch
`feat/doc-relocation-phase-e-2026-12-28` (commit `80ccf3d62`); the guard
tightening landed earlier in `d53347346`. The four documents and the two
local archive copies
are gone, the generated indexes are rebuilt, and references point at the
product repository's paths as plain text.

The generated indexes are rebuilt rather than hand-edited: the plan
index gains this plan and loses the four moved documents, and the
archive index loses the rows for the relocated local copies.

The guard is then tightened, and this is where the refined rule in §4
becomes mechanical. The current guard exempts whole directories of dated
history, which is why the enumeration in §6 survives it. Two changes:

1. The guard gains a check that no tracked file carries a name from the
   private set at all, with a named allowlist of the two dated records
   this plan leaves standing. The allowlist is explicit and small, and
   it is a list of *paths*, not of names.
2. The directory exemptions stay, for genuine dated records about
   proprietary subjects. They stop being a general amnesty.

**REQ-DOCRELOC-005**, **REQ-DOCRELOC-001** (guard half).

## 8. Integration contract

| Deliverable | Triggered from | Returns to / updates | Demonstrable by | Rollback signal | Observability added |
|---|---|---|---|---|---|
| A1 enumeration removed | `git grep` over the tracked tree | the fleet-registry plan's body | the four names resolve to zero matches outside the allowlist | the plan's checkboxes no longer describe what the file says | none — a document |
| B1 fleet rule reduced | the wiring-discipline rule is read | the rule's text and its amendment note | `git grep` finds no private name in the rule | the consumer-side clause is missing from the rule | the rule's own audit cadence |
| C1 fleet principle added | the fleet principle is needed | a new decision record in the public repository | the record states the dependency/exposure distinction | the record is absent or contradicts the rule | none — a decision record |
| D1 documents relocated | the product's design is consulted | the product repository's documentation tree | the product's pointers resolve; the public repository's paths are gone | the product's design record is missing from its own repository | none — documentation |
| D2 plan and specification tracked | the product's provenance is audited | the product repository's tracked tree | a fresh clone contains the specification | the specification is absent from a fresh clone | none — documentation |
| D3 pointers repaired | the product's README and contributing guide are read | those two files | every documentation pointer in them resolves | a pointer still resolves outside the repository | none — documentation |
| E1 indexes rebuilt | `scripts/regenerate_plan_index.py`, `scripts/regenerate_archive_index.py` | both generated files | both generators report in sync | a generator reports the file stale | none — generated |
| E2 guard tightened | `pytest tests/unit/test_private_repo_leaks.py` | the guard's exit status | the guard fails when a private name is introduced anywhere tracked | a non-zero pytest exit naming the file and line | the failing assertion names the file and line |

- **Fulfils**: `REQ-DOCRELOC-001`, `REQ-DOCRELOC-002`, `REQ-DOCRELOC-003`, `REQ-DOCRELOC-004`, `REQ-DOCRELOC-005`.

## 9. Verification

1. The §6 inventory is re-measured after the move, and every row is
   either empty or an explicitly allowed one.
2. Each guard test is watched failing before its change and passing
   after.
3. The public repository's built artifacts are rebuilt and searched, and
   every remaining hit is in a dated record the plan names.
4. A fresh clone of the product repository is checked for the presence of
   the relocated documents and the absence of broken documentation
   pointers.
5. The public repository's own suite is run; failures are attributed
   against a clean baseline before being attributed to this change.

## 10. Residual risk

1. **The names remain in the public repositories' git history.** The
   commits that carried them are already pushed. This plan reduces the
   browsing surface and the published-artifact surface; it does not
   retract the clone surface. `git log -S` on a public clone still
   finds them, and always will without a history rewrite, which §3
   declines.
2. **The two dated records stay.** The CHANGELOG and the two dated
   plans remain named entries. The CHANGELOG is history. The plans are
   dated records about the withholding itself.
3. **The guard is local.** It runs where the names are known. A
   repository that never receives a private name needs no guard.
4. **The product repository's documentation conventions are thin.** Its
   decision directory holds one record, its plans directory one plan.
   Four documents arriving at once is a larger landing than that tree
   has taken before.
5. **The product repository has another session's work in it.** Five
   workflow files are staged for deletion there. The relocation must not
   disturb them.

## 11. Decisions taken

The operator settled the three open questions on 2026-11-23.

1. **The product's implementation plan and design specification become
   tracked files in the product repository.** On clean-room audit-trail
   grounds: a specification unreachable from any clone is a hole in the
   trail whose stated purpose is to be reviewable.
2. **The fleet principle survives in the public repository** as a short
   name-free decision record. It applies to any consumer-side
   integration, not only to this product.
3. **The CHANGELOG's naming is accepted permanently.** Rewriting a
   changelog would make the record false about what was said.

The operator also widened the rule this plan started from, and the
widening is a separate phase below:

> No maintained repository, public or private, carries the name of a
> project that exists only in the current user's environment.

That rule is about a *hardcoded* name in a tracked file, and it reaches
further than the relocation does: a live source file that hardcodes a
one-machine project is a disclosure whether or not a document moves.
The relocation moves documents; this phase removes the hardcoding.

## 12. Phase F — the naming rule across public repositories

**Phase F1 — the hardcoded scope.** The adapter naming audit in the
public repository wrote down the eight repositories it covers, and the
list named a repository that exists on one machine only. It was also a
snapshot: a repository that grew an adapter package after the list was
written stopped being audited, and the repositories it excluded were
excluded by assertion rather than by property.

The scope is now derived. A repository is in scope when it registers the
adapter entry-point group, when its package carries an adapters
directory, or when it has a module whose name borrows the word. Two
things follow: a server that is oneiric-based comes into scope the
moment it grows an adapter, and a repository with an adapters package
that was never scanned had five modules at the wrong depth that nothing
was reporting.

**Phase F2 — the live surface.** A second public repository carried a
one-machine project in its live source, its live tests, its agent
instructions and two live documents. The references were provenance
pointers -- "mirrors the pattern from the consumer application" -- and
they still say that; they just do not name the project. Dated records
keep their names.

**Phase F3 — the guard.** A guard in each public repository fails when a
one-machine project name reappears in a live tracked file. The names
live outside every repository, in the per-machine catalog, so the guard
cannot publish what it withholds. A discovery that finds nothing fails
loudly, so a missing catalog or a filter that matches nothing cannot
read as a clean audit.

The guard is not one implementation copied. Each repository carries its
own, in that repository's test language, reading the same per-machine
catalog. A shared library would be a published version of the rule
lagging behind the code it guards.

**Status (2026-12-29):** the framework repository's guard merged as `93b6a3d`
(branch `feat/private-name-guard-2026-12-28`, commit `dfd1b98`).

**REQ-PRIVSCRUB-007** (the framework repository), **REQ-PRIVSCRUB-008**
(the IPC client library).

The requirements audit walks `*.py` files for its markers, so the Swift
repository's marker is there for a human reader rather than for the
audit. Widening that walk is a separate change, because one existing
Swift file in the fleet carries a bare `REQ-305` reference that the
audit would then report as informal.
