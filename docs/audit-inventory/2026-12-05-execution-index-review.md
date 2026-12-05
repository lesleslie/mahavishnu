---
status: complete
role: canonical
kind: audit
topic: execution-index
title: "Execution Index review — five-reviewer sweep of the consumable surface, the renderer, the auth gate and the merge gate"
date: 2026-12-05
last_reviewed: 2026-12-05
superseded_by:
---

# Execution Index review — 2026-12-05

A five-reviewer sweep of the Execution Index subsystem, run against the
delta the 2026-11-29 audit did not cover.

**Base.** `b633f576d` — the commit the previous audit reviewed at. The
74 commits since it are the consumable-surface rewrite (the whole
`mahavishnu/plan_execution_index/` package, the generator, the MCP
tool, the CLI) and the credential-verified auth work. That delta had
never been reviewed.

**Method.** Five read-only reviewers, each in its own git worktree:
one on the package's logic and its arithmetic, one on corpus accuracy
and gate enforcement, one on the MCP surface and the credential gate,
one on wiring and the truth of the documentation, and one unbriefed
generalist for blind spots. Every finding the parent session marked
**verified** was reproduced against the source before it was recorded
here, not merely reported. Nothing outside the fix list was modified
during the review.

## Bottom line

The subsystem's machinery is sound and its credential gate is real. The
defects are of three kinds:

1. **A gate that stopped covering the path commits take.** The tracked
   index was stale on `main`; four tracked tests were red; the merge
   gate that would have caught it never ran, because the last forty
   commits landed directly rather than through the pipeline. This is a
   *recurrence* — the previous audit found the same class in its
   section 2 and closed the instance, not the class.
2. **One implementation, two vocabularies.** The renderer resolved a
   row's cross-references against the *filtered* rows, so a filtered
   view published bare plan ids; and the number of unmet preconditions
   was computed twice, from two definitions, so a row could publish the
   confidence of a plan waiting on two prerequisites beside a reason
   naming one.
3. **A boundary that does not reach every surface.** The KV tools serve
   the plan-index records under a different permission, and without the
   credential the gate was built around.

## Findings

| # | Finding | Severity | Status |
|---|---|---|---|
| 1 | The tracked execution index was stale on `main`: 134 corpus documents where the corpus held 137, 47 ranked plans where it held 49. Two open plans were invisible and four tracked tests were red | **critical** | **fixed** — regenerated; `--check` exits 0 and the 369 tests pass |
| 2 | The gate's reach stopped covering the path commits take. `check_execution_index_current()` runs only inside `merge_to_main`; the last forty commits on `main` are direct commits, none carrying the pipeline's `merge: <branch> -> <base>` subject, so the gate never ran on them | **critical** | **fixed** — the check is now a pre-commit gate, so it runs on every commit whatever path it takes |
| 3 | A filtered view published bare 32-hex plan ids in the Signals column, against the renderer's own contract ("a plan id has to name the plan it names, or the reader is left with a hash and no way to act on it"). Both surfaces filter by default — `--limit 10` on the CLI, `limit: int = 10` on the tool | **major** | **fixed** — the renderer resolves against the whole ranked corpus |
| 4 | The Bundles table dropped the members a filter removed while keeping the Purpose column's count over the full membership: three members beside "13 plans" | **major** | **fixed** |
| 5 | The MCP payload carried bundle membership as plan ids the payload itself could not resolve: thirteen members, ten of them unresolvable against the ranked rows | **major** | **fixed** — members travel with the title and path they resolve to |
| 6 | A filter that matched nothing rendered "No open plans are in scope." two lines under "Ranked plans: 0 (of 49 in the corpus)" | **major** | **fixed** — the view says the filter matched nothing |
| 7 | The scope disclosure enumerated three statuses while the ranked table published five: the feature store's `built` and `deferred` appeared with nothing explaining them, so the legend's priority rule could not be applied to those rows | **major** | **fixed** — the disclosure and the legend both name the mapping |
| 8 | The number of unmet preconditions was computed twice. `ranking.py` de-duplicated the pending resolutions by plan id; `index.py` counted the same resolutions raw and overwrote the confidence and the published count with the raw number | **major** | **fixed** — the ranker owns the count; the index builder no longer recomputes it |
| 9 | A non-ASCII `Authorization` header raised an unhandled `TypeError` and killed the request with a transport-level "Internal server error" instead of the denial envelope. `internal_auth.py` was the only one of three `compare_digest` call sites comparing raw `str` | **major** | **fixed** — both sides encode to bytes |
| 10 | The `plan_index/` namespace is absent from the KV tools' namespace map, so the plan-index records are readable under `READ_ECOSYSTEM_STATE` with no credential, and `kv_put`/`kv_delete` accept `plan_index/` keys — a forged record is then served by the credential-gated `plan_show` as authoritative | **major** | **open** — the plan-index producer writes through that same public surface with the internal identity, so the namespace map cannot simply gain the entry; see below |
| 11 | The CLI and the TUI read the corpus with no credential and no permission check, so "the plan-index surfaces need a credential" holds on one of the three surfaces that read them | **major** | **open** — a policy question, not a defect: the corpus is public |
| 12 | The MCP corpus root follows the *server's* working directory — `resolve_project_root()` walks up from `Path.cwd()` — while three separate comments assert the opposite | **minor** | **open** — a policy question: pin the root, or correct the comments |
| 13 | The Needs column counts `private-product` as a repository, though the plan states in so many words that it is not a repository name. "3-repo coordination" is two repositories and a placeholder | **minor** | **open** — the slug rule cannot exclude a value that is a valid slug; excluding it by name is a policy decision |
| 14 | The principals store's directory is `0755`, not the `0700` the decision record claims: `_prepare_parent` early-returns on an existing parent and never tightens it. The file itself is correctly `0600`, so the substantive protection holds | **minor** | **open** — the record states a mechanism the code does not deliver |
| 15 | `_coerce_mode(None)` still resolves to `claimed`, the more permissive channel — the exact downgrade commit `17e0a7f51` set out to close. The production path is safe, because the settings model types the mode | **minor** | **open** |
| 16 | The feature doc's Integration point is false twice: neither entry point writes the tracked document, and the two do drift. "Which is why the document and the tool cannot drift" describes no code | **minor** | **open** — a documentation correction |
| 17 | The plan's "Implementation status" block hardcodes four counts, all of them now false — the block the previous audit closed as "a second stale document" without making it non-stale | **minor** | **open** |
| 18 | The advisory facts (`named_files`, `named_symbols`) are computed by reading the whole body of every in-scope document on every build and are read by nothing in production | **minor** | **open** — dead work whose cost grows with the corpus |
| 19 | `updated_at_ms` is the scan time, not a fact about the document, and `PlanFacts`' docstring says every non-advisory field comes from the record | **minor** | **open** |
| 20 | The corpus-directory vocabulary is written twice — `scope.py` owns it, `facts.py` re-implements it as path prefixes | **nit** | **open** |
| 21 | The CLI raises an unhandled `UnmappedStatusError` traceback over an unrelated repository's documents when run from a sibling checkout, and `CLI_REFERENCE.md` says the terminal and the agent read the same corpus | **minor** | **open** |
| 22 | The feature doc names `AUTH_CREDENTIAL_REQUIRED` where the server now answers `AUTH_IDENTITY_UNVERIFIED`; its PID and tool count (181) no longer describe any process (180 now) | **minor** | **open** |
| 23 | `mahavishnu plan purge` is a registered subcommand that `docs/CLI_REFERENCE.md` does not document | **minor** | **open** |
| 24 | REQ-EXECIDX-014 is declared and implemented but claimed by no contract block and absent from the plan's own §4.5 table | **minor** | **open** |
| 25 | The previous audit's published census (162 blocks, 127 findings) and the repair plan's scope (83 blocks across 19 plans) are stale against the live corpus (109 findings) | **minor** | **open** |
| 26 | The fleet view is machine-dependent in ways the rendered document does not disclose: a plan's block status and confidence flip with which sibling repositories are cloned; the `local:<path>` plan-id fallback is not repo-scoped, so two repositories' plans at the same relative path collide and one is silently dropped | **minor** | **open** |
| 27 | The trusted root was derived from the **imported module's** location, and `python -m` puts the current directory first on `sys.path` — so on the SessionEnd-hook and CLI paths the candidate's own package won the import, the "trusted generator" became the candidate's own script, and the divergence guard compared the tree with itself | **critical** | **fixed** — the trusted root is resolved from the tree under judgement, not from the import |
| 28 | The check judges the **pre-rebase** tree; the tree that lands is the post-rebase one. A rebase can graft in corpus documents the check never saw | **major** | **open** — the check would have to run again after the rebase |
| 29 | `PLAN_INDEX.md` is a second generated index with a `--check` mode that nothing on the merge path calls and no test asserts — the same defect class, second instance. It drifted the moment this review's own record was added, and only a manual check noticed | **major** | **fixed** — the same pre-commit gate now covers it |
| 30 | The corpus walk reads the git **index**, not HEAD, so the check judges a tree that includes staged-but-uncommitted documents — and therefore may never land | **minor** | **open** |
| 31 | `plan_id` is derived from the clone's origin remote URL, a fourth machine-dependence axis the previous audit's #9 closure did not name. Nothing reaches the rendered bytes today, but that is a property of the present corpus rather than a guarantee | **minor** | **open** |

## What was fixed, and how

### The gate now covers the path commits take (findings 1, 2)

The index is regenerated — 137 corpus documents, 88 excluded, 49 ranked
plans, 3 bundles — and the check moves to the pre-commit hook, so it
runs on a commit whether it lands through the merge pipeline or
directly. The check is read-only (`--check` never writes) and costs
1.46 s. The hook prefers the repo's own venv, because the check must
run the generator *in this checkout* rather than an installed copy of
it.

### The renderer resolves against the corpus, not the filter (findings 3, 4, 5)

`ExecutionIndex` now carries `all_plans` — every plan the corpus
ranked, whether or not a filter kept it — and `filtered_index()` fills
it. The renderer resolves a row's `blocks:`/`blocked_by:` signals
against that set, so a filtered view names the plans its rows point at.
The Bundles table renders a bundle's full membership, so the member
list and the Purpose column's count agree. The MCP payload carries
each member with the title and path it resolves to.

The unfiltered render is unchanged: `all_plans` is empty there, and
the resolver falls back to `plans`, which is the same set.

### One definition of a pending blocker (finding 8)

The index builder no longer recomputes the confidence. The ranker owns
the count — the pending resolutions de-duplicated by plan id — and the
builder leaves it alone. The defect was reachable by an ordinary
corpus edit: a plan naming the same prerequisite twice, either by
listing it twice or by naming it once bare and once repo-qualified.
The row then published `0.250 (rule — 2 pending blockers)` beside
"blocked by 1 pending plan".

### The disclosures (findings 6, 7)

A filtered view that matched nothing says so; the corpus's own emptiness
still says "No open plans are in scope." The scope disclosure names
the feature store's status axis and its mapping onto the plan
lifecycle, and the legend says the same thing where the priority rule
is stated — so a row reading `built` can be placed in the `high` band
by the reader rather than by guesswork.

### The auth crash (finding 9)

`verify_internal_token` encodes both sides to bytes before comparing.
Its two siblings already did; this one did not, and a header byte
above 0x7F — which Starlette decodes as latin-1 into a non-ASCII
`str` — raised a `TypeError` out of the auth middleware, killing every
gated tool's request with "Internal server error" instead of the
denial envelope the schema advertises.

### The trust boundary (finding 27)

The check's whole design is that the **trusted** generator referees the
candidate's index. The trusted root was derived from the imported
module's location — `Path(__file__).resolve().parents[2]` — and that
is the candidate's tree on two of the three paths the pipeline is
entered by.

`python -m mahavishnu.core.merge_to_main` puts the current directory
first on `sys.path`. This repo's editable install is a plain path
`.pth`, which appends to `sys.path` and so loses to the current
directory. The SessionEnd hook invokes the pipeline with
`cwd=worktree_path`, so the candidate's own package won the import;
the same is true of the operator's CLI invocation from inside a
worktree. The "trusted generator" was then the candidate's own script,
and `_generator_divergence(TRUSTED_REPO_ROOT, worktree_root)` compared
the tree with itself and reported no divergence — the guard that
exists to catch exactly this, disabled by the very thing it guards.

Verified from a worktree at HEAD: the module resolves to the
worktree's own copy and the import-derived root to the worktree. The
MCP tool path was sound throughout, because the server imports the
module from the main checkout.

The trusted root is now resolved from the tree under judgement — the
main checkout, found by the same helper the squash-merge already uses
— so it holds on every path: when the tree under judgement *is* the
main checkout the answer is that checkout and the import-derived root
agrees with it, and when it is a worktree the answer is the main
checkout and the import-derived root is the worktree. When no checkout
holds `main`, the check fails loudly rather than falling back to the
import-derived root, which on the worktree path is the candidate's.

## What is open, and why

Finding 10 is the one that most deserves attention, and it is not a
one-line fix. `_is_write_protected` derives the write-protected
namespaces from `_NAMESPACE_READ_PERMISSIONS`, so adding `plan_index/`
to that map would refuse the plan-index producer's own writes: the
producer reaches the store through the public `mahavishnu_kv_put` tool
with the internal service identity, not through the in-process
substrate the other domain-owned namespaces use. The fix is to move
that producer onto the substrate — the arrangement `_is_write_protected`
already documents — and then to add the namespace to the map. Both
halves are needed; either alone leaves the boundary wrong.

Findings 11, 12 and 13 are policy questions rather than defects, and
they are recorded here as such:

- The corpus is **public** (`gh repo view` reports `PUBLIC`, and both
  generated indexes are on `origin/main`), so the confidentiality half
  of finding 10 discloses what is already published. The integrity
  half — a forged record served by the credential-gated tool — is the
  part that matters.
- The CLI and the TUI reading the corpus without a credential is
  defensible for the same reason. What is not defensible is the
  decision record asserting a boundary the code does not draw.
- The corpus root following the server's working directory is a real
  hazard when the server is started from a worktree or a sibling
  checkout, and three comments claim the opposite. Either the root is
  pinned or the comments are corrected; the comments are the smaller
  change and the weaker fix.

Findings 16 to 26 are documentation truth and small cleanups. They are
recorded with evidence rather than fixed here because each one needs a
decision about what the document should say — a stale count replaced by
a live one, a checked box unticked, a mechanism restated accurately —
and the shape of those documents is the operator's to set.

## Verification

- `scripts/regenerate_execution_index.py --check` and
  `scripts/regenerate_plan_index.py --check` both exit 0
- `tests/unit/plan_execution_index/` plus the CI gate test: 369 passed,
  0 failed
- `tests/unit/test_mcp_internal_auth.py`: the new non-ASCII guard
  raises against the old comparison and passes against the new one
- `tests/unit/core/test_merge_to_main_execution_index.py`: 17 passed,
  including three new tests that pin the trusted-root resolution
- The trust boundary, verified from a worktree at the fixed commit:
  the module resolves to the worktree's own copy and the import-derived
  root to the worktree, while `_trusted_repo_root()` resolves to
  `/Users/les/Projects/mahavishnu` -- the main checkout, which the
  candidate cannot write
- `check_execution_index_current()` returns clean; the merge path
  passes
- `mdformat --check` is clean on the regenerated document; two renders
  are byte-identical
- `ruff check` and `ruff format --check` pass on every file touched;
  `ty check` passes
