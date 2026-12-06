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

**Disposition.** Every finding was put to the operator as a question
with the options spelled out, and every one was decided. The decisions
and what they produced are in *What was decided* below; the finding
table's status column carries the outcome.

## Bottom line

The subsystem's machinery is sound and its credential gate is real. The
defects were of three kinds:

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

**All 31 findings are now closed**: 11 were fixed in the review pass
itself, and the remaining 20 were put to the operator, decided, and
closed. One of them (#30) was recorded as a defect and is really a
deliberate design, and is now recorded as such.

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
| 10 | The `plan_index/` namespace is absent from the KV tools' namespace map, so the plan-index records are readable under `READ_ECOSYSTEM_STATE` with no credential, and `kv_put`/`kv_delete` accept `plan_index/` keys — a forged record is then served by the credential-gated `plan_show` as authoritative | **major** | **fixed** — the namespace is in the map with `READ_PLAN_INDEX`, the internal service role carries that permission, and the write protection exempts the **verified** internal principal and nobody else |
| 11 | The CLI and the TUI read the corpus with no credential and no permission check, so "the plan-index surfaces need a credential" holds on one of the three surfaces that read them | **major** | **decided** — the corpus is public, so the CLI keeps no credential; `docs/CONFIGURATION.md` now says the credential guards the network surface, and says which surfaces do not present it |
| 12 | The MCP corpus root follows the *server's* working directory — `resolve_project_root()` walks up from `Path.cwd()` — while three separate comments assert the opposite | **minor** | **fixed** — the root is resolved from `MAHAVISHNU_PROJECT_ROOT`, then from the checkout the package was installed from, and only then from the working directory; every comment now says what the code does |
| 13 | The Needs column counts `private-product` as a repository, though the plan states in so many words that it is not a repository name: it is the description, deliberately, because naming the repository would publish the name this plan exists to withhold. "3-repo coordination" is two repositories and a placeholder | **minor** | **fixed** — the count is over the names the ecosystem manifest knows, so it reads "2-repo coordination"; the plan's repo set is unchanged, so bundle membership did not move |
| 14 | The principals store's directory is `0755`, not the `0700` the decision record claims: `_prepare_parent` early-returns on an existing parent and never tightens it. The file itself is correctly `0600`, so the substantive protection holds | **minor** | **fixed** — the directory is warned about, the way the file already was, and the record's claim is corrected to what the code delivers |
| 15 | `_coerce_mode(None)` still resolves to `claimed`, the more permissive channel — the exact downgrade commit `17e0a7f51` set out to close. The production path is safe, because the settings model types the mode | **minor** | **fixed** — a missing mode raises, like an unknown one, which is what `identity_mode`'s own contract says it does |
| 16 | The feature doc's Integration point is false twice: neither entry point writes the tracked document, and the two do drift. "Which is why the document and the tool cannot drift" describes no code | **minor** | **fixed** — the doc names the generator as the writer, and says what actually keeps the document in step |
| 17 | The plan's "Implementation status" block hardcodes four counts, all of them now false — the block the previous audit closed as "a second stale document" without making it non-stale | **minor** | **fixed** — the live counts point at the generated index; the dated ones are dated |
| 18 | The advisory facts (`named_files`, `named_symbols`) are computed by reading the whole body of every in-scope document on every build and are read by nothing in production | **minor** | **fixed** — both fields and the body read that only existed to serve them are gone |
| 19 | `updated_at_ms` is the scan time, not a fact about the document, and `PlanFacts`' docstring says every non-advisory field comes from the record | **minor** | **fixed** — the fact is carried as `scanned_at_ms`, under the name that says what it is |
| 20 | The corpus-directory vocabulary is written twice — `scope.py` owns it, `facts.py` re-implements it as path prefixes | **nit** | **fixed** — the store list is derived from the scope table's corpus directories |
| 21 | The CLI raises an unhandled `UnmappedStatusError` traceback over an unrelated repository's documents when run from a sibling checkout, and `CLI_REFERENCE.md` says the terminal and the agent read the same corpus | **minor** | **fixed** — the CLI prints one line naming the document and its status, and exits non-zero |
| 22 | The feature doc names `AUTH_CREDENTIAL_REQUIRED` where the server now answers `AUTH_IDENTITY_UNVERIFIED`; its PID and tool count (181) no longer describe any process (180 now) | **minor** | **fixed** — the observation is dated, and the refusal code's move is recorded |
| 23 | `mahavishnu plan purge` is a registered subcommand that `docs/CLI_REFERENCE.md` does not document | **minor** | **fixed** — documented, including that it is a placeholder that exits 2 |
| 24 | REQ-EXECIDX-014 is declared and implemented but claimed by no contract block and absent from the plan's own §4.5 table | **minor** | **fixed** — it is in the table |
| 25 | The previous audit's published census (162 blocks, 127 findings) and the repair plan's scope (83 blocks across 19 plans) are stale against the live corpus (109 findings) | **minor** | **fixed** — both are marked as of their date: a published audit is history and a plan's scope was measured on one day |
| 26 | The fleet view is machine-dependent in ways the rendered document does not disclose: a plan's block status and confidence flip with which sibling repositories are cloned; the `local:<path>` plan-id fallback is not repo-scoped, so two repositories' plans at the same relative path collide and one is silently dropped | **minor** | **fixed** — the fleet view's document says it is machine-dependent, and the `local:` fallback is scoped by the repository's own tracked name |
| 27 | The trusted root was derived from the **imported module's** location, and `python -m` puts the current directory first on `sys.path` — so on the SessionEnd-hook and CLI paths the candidate's own package won the import, the "trusted generator" became the candidate's own script, and the divergence guard compared the tree with itself | **critical** | **fixed** — the trusted root is resolved from the tree under judgement, not from the import |
| 28 | The check judges the **pre-rebase** tree; the tree that lands is the post-rebase one. A rebase can graft in corpus documents the check never saw | **major** | **fixed** — the check runs again after the rebase, before the squash-merge |
| 29 | `PLAN_INDEX.md` is a second generated index with a `--check` mode that nothing on the merge path calls and no test asserts — the same defect class, second instance. It drifted the moment this review's own record was added, and only a manual check noticed | **major** | **fixed** — the same pre-commit gate now covers it |
| 30 | The corpus walk reads the git **index**, not HEAD, so the check judges a tree that includes staged-but-uncommitted documents — and therefore may never land | **minor** | **by design** — the walk reads the index on purpose, and the reason is written down: the corpus is walked exactly when a plan is staged, and over-reporting is the safer error. The finding was recorded as a defect; it is a decision |
| 31 | `plan_id` is derived from the clone's origin remote URL, a fourth machine-dependence axis the previous audit's #9 closure did not name. Nothing reaches the rendered bytes today, but that is a property of the present corpus rather than a guarantee | **minor** | **decided** — the id stays derived from the remote URL, because changing the derivation would mint new ids for every plan in the fleet; the machine-dependence that is real (the fleet view) is now disclosed in the document |

## What was fixed in the review pass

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
still says "No open plans are in scope." The scope disclosure names the
feature store's status axis and its mapping onto the plan lifecycle,
and the legend says the same thing where the priority rule is stated —
so a row reading `built` can be placed in the `high` band by the reader
rather than by guesswork.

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

## What was decided, and what it produced

The twenty findings that were still open were put to the operator as
questions — the options, the trade-offs, and the consequence of each —
and every one was decided. The decisions are recorded here because a
decision without its reasoning is a number, and the next reviewer
needs the reasoning.

### The ranking must be stable and complete (findings 13, 26, 30, 31)

- **The coordination count is over real repositories.** A plan may
  carry a *description* in `implementation_repo`, on purpose. The
  ecosystem manifest is what says which names are repositories, and it
  is tracked, so the answer is the same on every machine. The count
  reads "2-repo coordination" now. The plan's *repo set* is unchanged,
  so the bundle that forms on the shared description still forms — the
  count was the thing that was wrong, and only the count was touched.
- **The fleet view's document says it is machine-dependent.** A plan's
  blocker status and confidence flip with which siblings are cloned;
  that is a property of the fleet view, which the code already says and
  the rendered bytes did not.
- **The `local:` plan-id fallback is scoped.** Two repositories with
  no usable remote that both held a plan at the same path minted the
  same id, and the second record overwrote the first. The scope is the
  repository's own tracked project name, so it is the same on every
  machine and for every clone.
- **The plan id stays derived from the remote URL.** Changing the
  derivation would mint new ids for every plan in the fleet, and the
  record's `repo` field is an identity input for that reason.
- **The corpus walk keeps reading the git index.** Finding 30 recorded
  a deliberate design as a defect: the corpus is walked exactly when a
  plan is staged and about to be committed, and reading HEAD instead
  would leave the corpus one commit behind the documents it describes.
  Over-reporting is the safer error.

### The root the corpus comes from (finding 12)

The corpus root is now resolved from `MAHAVISHNU_PROJECT_ROOT`, then
from the checkout the package was installed from, and only then by
walking up from the working directory. A server launched from a
worktree, from a sibling repository, or from an unrelated directory
answers from the same corpus, where the working-directory walk answered
from whichever of those it happened to be standing in. Every comment
that claimed the opposite now says what the code does.

### The boundaries the code draws (findings 10, 11, 14, 15)

- **The plan-index namespace is protected, and the producer still
  works.** The audit recorded that adding `plan_index/` to the KV
  namespace map would refuse the producer's own writes, and that both
  halves were needed. The missing piece was that the producer writes
  through the public surface *with the process credential*, and the
  auth middleware records that it checked. So the namespace is in the
  map with `READ_PLAN_INDEX`, the internal service role carries that
  permission, and the write protection exempts the **verified**
  internal principal and nobody else. A caller that merely names the
  internal service is still refused.
- **The CLI keeps no credential.** The corpus is public — the
  repository is `PUBLIC` and both generated indexes are on
  `origin/main` — so a credential on a local reader guards nothing. The
  record now says the credential guards the network surface, and which
  surfaces do not present it.
- **The principals directory is warned about.** The file is 0600, but
  the directory is the boundary that stops another local account
  replacing the file, and an existing directory keeps the mode it was
  created with. The warning is now the same shape as the file's, and
  the decision record says what the code delivers rather than what it
  does not.
- **A missing identity mode raises.** `identity_mode`'s own contract
  says "uncertainty must not downgrade ... this function raises rather
  than guessing", and then answered a missing mode with the more
  permissive one. It raises now, like an unknown mode.

### The documents that no longer said what the code does (findings 16, 17, 21, 22, 23, 24, 25)

The feature doc's integration point names the generator as the writer
and says what keeps the document in step. The stale counts either
point at the generated index or carry the date they were measured on.
The CLI prints one line naming the document it cannot read and exits
non-zero. `plan purge` is documented, including that it is a
placeholder. REQ-EXECIDX-014 is in the plan's contract table. The
published audit's census and the repair plan's scope are both marked as
of their date — a published audit is history, and a plan's scope was
measured on one day.

### The corpus that is a fact (findings 18, 19, 20)

The advisory facts are gone, and with them the read of every in-scope
plan's body that existed only to scrape them. The timestamp is carried
as `scanned_at_ms`, under the name that says what it is: the moment
the walk ran, not a property of the plan. The corpus-directory
vocabulary is declared once, in the scope table, and derived from
there.

### The tree that lands is the tree that was judged (finding 28)

The check runs again after the rebase, before the squash-merge, so the
tree that becomes `main` is the tree the check judged. A rebase can
graft in corpus documents the pre-rebase check never saw.

**The re-check fails closed.** A first version of it skipped when it
could not run — no trusted generator, or a candidate whose generator
diverges — on the reasoning that the gate had already failed closed on
those cases. A security review of that commit called it what it was: a
fail-open path. The re-check now fails closed like every other run of
it, so the only way it reports success is by having compared the
tracked document with a fresh rendering of the corpus and found them
equal. The check is what stands between a stale document and `main`,
and a second opinion that quietly withholds itself is not a second
opinion.

## Verification

- `scripts/regenerate_execution_index.py --check` and
  `scripts/regenerate_plan_index.py --check` both exit 0
- `tests/unit/plan_execution_index/`, `tests/unit/plan_index/`,
  `tests/unit/mcp/`, `tests/unit/cli/`, the CI gate test and the
  principals-permission guard: green
- `tests/unit/mcp/tools/test_kv_tools.py` — 42 passed, including the
  two new guards: an ordinary caller cannot write a plan-index record,
  and the verified internal principal can
- `tests/unit/core/test_principals_permissions.py` — 4 passed: a
  permissive directory is reported, a private one is not, the write path
  creates the directory at 0700, and an existing directory keeps its
  mode
- `tests/unit/plan_index/test_cron_core.py` — the root resolution
  tests now cover the three steps: the override, the installed
  checkout, and the walk
- `mdformat --check` is clean on the regenerated document; two renders
  are byte-identical
- `ruff check` and `ruff format --check` pass on every file touched;
  `ty check` passes
