---
status: complete
role: implementation
kind: plan
date: 2026-11-23
last_reviewed: 2026-11-23
superseded_by:
topic: absolute-path-scrub
title: "Absolute Path Scrub — no tracked file in a public repository names an absolute home path"
requirements:
  - id: REQ-PATHLEAK-001
    title: "No tracked file in the repository contains an absolute home path"
    implementation_repo: fastblocks
  - id: REQ-PATHLEAK-002
    title: "A tracked file that resolves a path at runtime derives it from the checkout or the shared projects root"
    implementation_repo: fastblocks
  - id: REQ-PATHLEAK-003
    title: "The guard detects the encoded forms of an absolute home path"
    implementation_repo: fastblocks
  - id: REQ-PATHLEAK-004
    title: "The guard fails loudly when the scan finds nothing to check"
    implementation_repo: fastblocks
---

# Absolute Path Scrub

## 1. Outcome

No tracked file in the framework repository names an absolute home path.

Success signal: the guard finds zero occurrences of `/Users/<name>/` in any
form across the tracked tree, and the tests that used to resolve a path
through a hardcoded absolute prefix still resolve it — through a path
derived from the checkout instead.

## 2. Goals

1. The public repository discloses no account name and no macOS home
   layout.
2. The paths that *were* absolute keep working. A scrub that breaks a test
   is not a scrub; it is a relocation of the disclosure into a broken
   build.
3. A guard makes the rule hold. The previous pass in this fleet shipped a
   guard that missed encoded paths, so the encoded forms are in scope from
   the start.

## 3. Non-Goals

1. **Not** sweeping `mahavishnu`'s own 214 tracked files that carry the same
   prefix. That is the deferred remainder of
   `docs/plans/2026-10-28-registry-root-relative-paths.md` §11 ("Still
   deferred: the other 205 tracked files that carry an operator's home
   path"), tracked separately. This plan is the framework repository's
   half.
2. **Not** untracking the repository's `.superpowers/sdd/` scratch
   directory, which the fleet convention says should be git-ignored. That is
   a change to *what the repository publishes*, not a path scrub; it is
   recorded in §8 as a finding for a separate decision.
3. **Not** relocating the framework repository out of the shared projects
   root, or changing where sibling repositories live.
4. **Not** adopting a shared path-resolution library across the fleet. The
   framework repository's needs are one script's default root and a handful
   of test fixtures.

## 4. Current Findings

**The repository is public.** `github.com/lesleslie/fastblocks` reports
`isPrivate: false`. A tracked absolute path is visible in the current tree
to anyone who clones it.

**78 tracked files, 567 occurrences**, by area:

| Area | Files | What they are |
|---|---|---|
| `docs/` | 53 | Prose: plans, ADRs, baselines, archive |
| `.superpowers/sdd/` | 11 | Scratch briefs and task reports |
| `tests/` | 9 | Test files, several with load-bearing paths |
| `scripts/` | 2 | One docstring, one runtime default |
| `fastblocks/tests/` | 1 | A test with load-bearing paths |
| `.gitignore`, `.claude/CLAUDE.md` | 2 | A comment and agent-path prose |

**Ten of the hits are load-bearing.** These are not documentation; they are
paths the test suite resolves at runtime:

| File | The path | Still needed? |
|---|---|---|
| `tests/unit/test_tool_profile.py` | `REPO_ROOT = Path("/Users/les/Projects/fastblocks")` | yes — it is the module's root |
| `tests/mcp/test_ci_guard.py` | six sibling repository roots | yes — the guard scans them |
| `fastblocks/tests/examples/test_cross_deliverable.py` | two example directories | yes |
| `tests/test_filesystem_loader.py` | three `sys.path` prefixes, four search paths | two yes, one **no** |
| `tests/adapters/templates/test_htmy/*.py` (3 files) | a sibling checkout and the framework root | yes |
| `tests/test_bidirectional_interop.py`, `tests/test_context_sharing.py` | four search paths each | yes |

**One of them is already dead.** `tests/test_filesystem_loader.py` inserts
`/Users/les/Projects/acb` on `sys.path`. That directory does not exist on
disk — measured, not assumed. It should be deleted rather than relocated.

**The rest are prose.** A path in a plan's command transcript is incidental
to what the plan decided; rewriting it costs the record nothing.

**The precedent already scoped this out.** `docs/plans/2026-10-28-registry-root-relative-paths.md`
fixed the registry and named its own remainder: "the other 205 tracked files
that carry an operator's home path ... a separate plan." The registry's
own fix was root-relative paths plus a declared resolution rule; its
follow-up pass (§11) rendered a live document's path column root-relative
for the same reason.

**The encoded forms are a known gap.** The fleet's earlier path-hygiene
guard checked for a literal prefix and missed an absolute path encoded as a
directory slug. A guard that only looks for the obvious spelling repeats
that gap, so the encoded forms are in scope here from the start.

## 4.5 Requirements

- **REQ-PATHLEAK-001** — No tracked file in the repository contains an
  absolute home path.
- **REQ-PATHLEAK-002** — A tracked file that resolves a path at runtime
  derives it from the checkout or the shared projects root.
- **REQ-PATHLEAK-003** — The guard detects the encoded forms of an absolute
  home path.
- **REQ-PATHLEAK-004** — The guard fails loudly when the scan finds nothing
  to check.

## 5. Implementation Phases

### Phase 1: The guard

**Goal:** a test that fails on today's tree. *(REQ-PATHLEAK-001,
REQ-PATHLEAK-003, REQ-PATHLEAK-004)*

**Tasks:**

- `tests/unit/test_absolute_path_leaks.py`:
  - Enumerate the tracked and untracked-but-not-ignored files with
    `git ls-files --cached --others --exclude-standard -z`.
  - Match `/Users/<name>/` and its encoded variants — percent-encoded
    (`%2FUsers%2F`, `%2fUsers%2f`), JSON-escaped (`\/Users\/`), and the
    POSIX-home form (`/home/<name>/`).
  - Report `file:line` and the offending line, so the failure names the
    place to fix.
  - **Fail loudly when the scan finds nothing to check.** A guard that
    enumerates zero files and exits 0 is a guard that has stopped working,
    and it would do so silently the day the repository stopped being a git
    repository. The fleet has a standing rule for this: only "there is
    nothing to do" may exit 0.
  - Build the pattern from parts so the guard file does not itself contain
    a literal absolute home path. Nothing is exempt — the guard's own file
    is included in the scan.

**Exit criteria:** the guard fails against the current tree, naming real
files.

#### Integration Contract

- **Triggered from**: `pytest tests/unit/test_absolute_path_leaks.py` and
  `crackerjack run -v -f` (the framework repository's merge gate).
- **Returns to / updates**: nothing at runtime. It is a merge gate, and it
  fails the build.
- **Demonstrable by**: `.venv/bin/pytest tests/unit/test_absolute_path_leaks.py -q`
  → `failed` against the pre-scrub tree, `passed` after Phase 2.
- **Rollback signal**: the guard reports "no files to scan" and exits
  non-zero — the enumeration broke, not the tree.
- **Observability added**: the failure message names `file:line` and the
  offending text, so the fix location is the message.

### Phase 2: The scrub

**Goal:** the tracked tree carries no absolute home path, and the paths
that were absolute still resolve. *(REQ-PATHLEAK-001, REQ-PATHLEAK-002)*

**The rule for what replaces a path:**

| Context | Replaced with | Why |
|---|---|---|
| Prose, shell commands, comments | `~/Projects/...` | Home-relative. Discloses no account name, still runs in a shell. |
| Python resolving a path inside this repository | derived from `Path(__file__)` | The checkout knows where it is. |
| Python resolving a sibling repository | `REPO_ROOT.parent / "<name>"` | The shared projects root, one level above the checkout. |
| A script's default root | `$BODAI_PROJECTS_ROOT`, else `~/Projects` | The fleet's established override, then the fallback the registry already publishes. |

**Tasks:**

- The ten load-bearing files get the derived-path form. Each one keeps
  resolving to the same directory it resolved to before.
- The dead `sys.path` prefix is deleted, not rewritten.
- The sixty-odd prose files get the `~/` form.
- `scripts/audit_type_checking_runtime_refs.py` resolves its default root
  through the override-then-fallback chain, and its `--per-repo` grouping
  uses the same resolved root rather than a second literal.

**Exit criteria:** the guard passes; every test file whose path changed
still passes.

#### Integration Contract

- **Triggered from**: the same guard as Phase 1.
- **Returns to / updates**: the tracked tree.
- **Demonstrable by**: `.venv/bin/pytest tests/unit/test_absolute_path_leaks.py -q`
  → `passed`; `.venv/bin/pytest tests/unit/test_tool_profile.py
  tests/mcp/test_ci_guard.py tests/test_filesystem_loader.py -q` → the same
  result as before the scrub.
- **Rollback signal**: a test that used to pass now skips or fails for
  want of a directory — the derived path resolved somewhere else.
- **Observability added**: none (a tree change, not a runtime path).

## 6. Required Code Changes

**fastblocks**

- [x] `tests/unit/test_absolute_path_leaks.py` — the guard (new)
- [x] `tests/unit/_tracked_file_scan.py` — the shared enumeration helper
      (new), so the two guards cannot drift
- [x] `tests/_paths.py` — the derived paths and the projects-root resolver
      (new)
- [x] `tests/unit/test_private_repo_leaks.py` — refactored onto the
      shared helper, behaviour unchanged
- [x] `tests/unit/test_tool_profile.py` — root derived from `__file__`
- [x] `tests/mcp/test_ci_guard.py` — sibling roots derived from the
      checkout's parent
- [x] `fastblocks/tests/examples/test_cross_deliverable.py` — example
      directories derived from `__file__`
- [x] `tests/test_filesystem_loader.py` — search paths derived; the dead
      `acb` prefix deleted
- [x] `tests/adapters/templates/test_htmy/test_htmy_caching.py`,
      `test_htmy_minimal.py`, `test_htmy_standalone.py` — sibling checkout
      derived
- [x] `tests/test_bidirectional_interop.py`,
      `tests/test_context_sharing.py` — search paths derived
- [x] `scripts/audit_type_checking_runtime_refs.py` — default root
      resolved through the override chain
- [x] `scripts/verify_oneiric_otel_attrs.py` — docstring path
- [x] `docs/`, `.superpowers/`, `.gitignore`, `.claude/CLAUDE.md` — the
      prose form

**splashstand**

- [x] `tests/unit/test_codegen/test_inheritance.py` — the generated-tables
      root derived from the checkout; three silently skipping tests put
      back in play
- [x] `.mcp.json` — the server's project directory
- [x] `splashstand/deps.py`, `splashstand/mcp/__main__.py` — docstring
      paths
- [x] `.gitignore` — the fleet-list comment
- [ ] `pyproject.toml`, `uv.lock` — the editable dependency pins, left
      deliberately alone; §11 records the three attempts and why each
      fails

**mahavishnu**

- [x] `docs/plans/2026-11-23-absolute-path-scrub.md` — this plan

## 7. Validation Matrix

| Command | Expected | Result |
|---|---|---|
| `.venv/bin/pytest tests/unit/test_absolute_path_leaks.py -q` (pre-scrub) | fails, names real files | failed, 80 files named |
| `.venv/bin/pytest tests/unit/test_absolute_path_leaks.py -q` (post-scrub) | `passed` | passed |
| `.venv/bin/pytest tests/unit/test_tool_profile.py tests/mcp/test_ci_guard.py tests/test_filesystem_loader.py -q` | unchanged from baseline | 59 passed / 6 skipped, against a baseline of 58 / 6 — the extra test is the new guard |
| `git grep -n --text "/Users/" -- .` | no tracked hits | no hits |
| `crackerjack run -v -f` (framework repository) | the same result as the pre-change baseline | 15/18; the three failures are pre-existing or environmental — see §10 |
| `.venv/bin/pytest -q --no-cov` (framework repository, full) | passes in the worktree and in the primary checkout | passes in both |
| `.venv/bin/pytest -q --no-cov` (consumer repository, full) | matches a matched-environment baseline | same six failures in both; three more pass, three fewer skip |
| `crackerjack run -v -f` (consumer repository) | the same result as the pre-change baseline | 17/18 in both; the one failure is the same environmental crash |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| A derived path resolves somewhere else than the literal did | Medium — this is the real hazard of the change | Every changed test file is run before and after; the two results must match |
| A derived path resolves differently inside a worktree than in the primary checkout | Medium | Derive from `__file__`, not from a hardcoded parent, so a worktree's own location is used |
| A prose rewrite changes a command that is meant to be copy-pasteable | Low | The `~/` form still runs in a shell; the root-relative form is confined to code |
| The guard is too noisy and gets disabled | Low | It fails only on a real disclosure, and the message names the line |
| The sweep leaves the same disclosure in the other public repositories | Certain — it is a per-repository change | §3.1 names the remainder explicitly; this plan does not claim to close it |

**Findings recorded, not acted on:** the repository tracks 17 files under
`.superpowers/sdd/`, which the fleet convention says is scratch and
git-ignored. They are internal briefs published in a public repository. That
is a disclosure question, not a path question, and it is §3.2's exclusion.

## 9. Decision Rule

This plan is done when the guard passes against the tracked tree, every test
file whose path changed still passes, and the guard fails loudly when the
scan is empty. The remainder of the fleet's public repositories is out of
scope and named in §3.1.

## 10. Evidence

**The guard fails before the scrub and passes after.** Watched it fail on
the pre-scrub tree naming real files, then pass on the scrubbed tree.

**Every derived path resolves where its literal did.** Measured, not
assumed: the sibling application, the sibling repositories and the
template fixtures all resolve to the same directories the absolute paths
named. One of them — the template components directory — no longer exists
on disk; it did not exist before the change either, so the behaviour is
unchanged.

**The tests that used the paths still pass.** The affected test set went
from 58 passed / 6 skipped to 59 passed / 6 skipped — the extra test is
the new guard, and the rest are identical. The full suite passes in the
worktree and in the primary checkout.

**The encoded forms are covered.** The guard matches the plain path, its
percent-encoded form, its JSON-escaped form and the POSIX home form, and
it excludes a placeholder account — an elided one or a braced one names
nobody, and two documents use that shape to illustrate a path structure.

**Nothing is exempt.** The guard scans the whole tracked tree, including
its own file and the dated records. Two files that used the elided
placeholder shape were rewritten anyway, so a reader scanning the tree
for `/Users` finds nothing at all.

**The remaining fleet work is named, not claimed.** `mahavishnu` itself
still carries 214 tracked files with the same prefix, which is the
remainder of the 2026-10-28 plan and stays a separate pass.

**The merge gate's three failures are not this change's.** The framework
repository's gate reports 15/18. One is a lint error in a file this work
never touched, one is a scanner that visits no directories at all, and
one is a formatter that refuses to run because its YAML-frontmatter
extension is missing from the environment. The consumer repository's
gate reports 17/18, and the unmodified baseline reports the same 17/18
with the same scanner crash — so that one is environmental by
comparison, not by assertion. The gate did not modify the tree.

**A gate that rewrote files the generator owns was caught before the
landing.** The consumer repository's branch carried a 16,922-line diff
across 24 files under `splashstand/adapters/schemas/_generated/`. None
of it was this plan's work: the base `_generated/` tree contains **zero**
absolute paths, so the diff was the gate's formatter stripping trailing
whitespace. That is a regression rather than a cleanup, because the
committed generated tree is compared **byte-for-byte** against regenerated
output by `tests/unit/test_codegen/test_drift.py`, and the generator
legitimately emits those spaces — its Jinja `Environment` is built without
`trim_blocks=True`, so every `{% for %}` and `{% if %}` control line
renders as a 4-space-only line. The churn was reverted from the branch
before the landing; the branch diff is 133 insertions and 133 deletions
across 14 files, all of it prose.

**Both drift tests skip without network access.** The generator needs the
schemaorg snapshots, which are gitignored and downloaded at codegen time,
so a green local suite does not clear that gate — it is vacuous offline,
and the failure would only appear in CI. The whitespace divergence was
found by reading the generator's output contract, not by running it.

**The landings.** Each change is squashed onto its repository's local
`main`; nothing is pushed, because pushing is the operator's.

| Repository | Landing | Scope |
|---|---|---|
| framework (public) | `af85e5a` | 86 files — the guard, the derived paths, the prose |
| consumer (private) | `86e73571eb` | 14 files — prose, the codegen test, the MCP path |
| control plane | `6d04e023b` | this plan and the regenerated index |


## 11. The same class in a private repository

The framework repository was not the only one. The proprietary
consumer repository carries a smaller version of the same disclosure,
and the same rule was applied to its code.

**Three of its hits were prose** and took the home-relative form.

**One was load-bearing and wrong.** A codegen test pointed at a
hardcoded worktree path from an old brief. The directory it names does
not exist, so the test had been **skipping silently** rather than
asserting anything — three tests, indefinitely. It now derives the
generated-tables root from its own file location, the same way its
sibling test already did, which puts the three back in play. They pass.

**One was an MCP server's launch path**, which now uses the project
directory Claude Code documents for the purpose,
`${CLAUDE_PROJECT_DIR:-.}`. The default is required, not decorative:
Claude Code sets that variable in the spawned server's environment
rather than in its own, so a project-scoped entry has to carry one.

**One was deliberately left alone, and the reason is measured.** The
consumer repository pins two sibling repositories as local editable
sources, with absolute paths. Three ways of removing them were tried:

| Attempt | Outcome |
|---|---|
| Depend on the published versions (the fleet's own convention) | Does not resolve. The published framework wheel declares a *lower* dependency floor than the local checkout, so the requirements are unsatisfiable until the framework is published with that change. |
| Relative paths | `uv lock` fails in a worktree: a relative source resolves against the project root, and a worktree's root is the worktree bucket, not the projects root. |
| Environment-variable expansion | uv does not expand it. It treats the braces as a literal path component and URL-encodes them. |

So the absolute path is load-bearing rather than sloppy: it is the only
single string that reaches the primary checkout's sibling from any
checkout depth. The real fix is the fleet's own — publish the framework
with its dependency-floor change, then depend on the published version.
That is a publish, and a publish is the operator's.

**Verification.** The consumer repository's suite was measured against an
unmodified baseline in a matched environment, because the primary
checkout's virtual environment had been synced from a *different* lock
revision and was not comparable. With the lock matched and the
hypothesis seed pinned, both trees fail the **same three** pre-existing
tests — `test_admin.py`'s manifest-endpoint and video-preview cases,
which fail identically on the unmodified base commit — and the scrubbed
tree passes **three more** and skips **three fewer**, the three that had
been silently skipping.

## References

- `docs/plans/2026-10-28-registry-root-relative-paths.md` — the
  precedent, and the remainder this plan defers.
- `docs/decisions/wire-up-contract.md` — the policy this plan implements.
- `docs/plans/TEMPLATE.md` — the plan shape.
- Claude Code MCP documentation — the `${CLAUDE_PROJECT_DIR:-.}`
  placeholder and the reason a project-scoped entry needs the default.
