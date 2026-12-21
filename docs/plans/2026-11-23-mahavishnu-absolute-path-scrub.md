---
status: complete
role: implementation
kind: plan
date: 2026-11-23
last_reviewed: 2026-11-23
superseded_by:
topic: mahavishnu-absolute-path-scrub
title: "Mahavishnu absolute-path scrub — no tracked file names an absolute home path"
requirements:
  - id: REQ-MVLEAK-001
    title: "No tracked file in the repository contains an absolute home path"
    implementation_repo: mahavishnu
  - id: REQ-MVLEAK-002
    title: "The guard scans the whole tracked tree, not a named list of documents"
    implementation_repo: mahavishnu
  - id: REQ-MVLEAK-003
    title: "The guard detects the encoded forms of an absolute home path"
    implementation_repo: mahavishnu
  - id: REQ-MVLEAK-004
    title: "A tracked file that resolves a path at runtime derives it from the checkout, the projects root, or the user's home"
    implementation_repo: mahavishnu
  - id: REQ-MVLEAK-005
    title: "A launchd plist names no machine's directory; it is interpolated at install time"
    implementation_repo: mahavishnu
---

# Mahavishnu absolute-path scrub

## 1. Outcome

No tracked file in mahavishnu names an absolute home path.

mahavishnu is a **public** repository on GitHub
(`https://github.com/lesleslie/mahavishnu.git`, `isPrivate: false`). A
tracked absolute path discloses the operator's account name and the
shape of their machine to anyone who clones the repo. The registry
already publishes root-relative paths and declares the rule for
resolving them; this plan holds the same line for the rest of the tree.

## 2. Goals

- No tracked file names an absolute home path, in any of its spellings.
- The rule is enforced by a guard that scans the **whole** tracked tree,
  so the disclosure cannot grow back.
- A path that a program resolves at runtime resolves from the checkout,
  the projects root, or the user's home — so it is correct on every
  machine, not correct on one.
- The disclosure class is closed as a *class*, not as a list of files.

## 3. Non-Goals

- The 214-file remainder deferred by the 2026-10-28 plan is exactly this
  work; it is not deferred again.
- No change to what any tool *does*. Only where it looks for things.
- No publish, and no dependency-pin change.

## 4. Current findings

**215 tracked files carry the prefix**, measured on `main` at
`0add54516`. The 2026-10-28 plan recorded 214; the tree moved.

| Bucket | Count | Nature |
|---|---|---|
| Prose-only hits | 171 across 51 files | mechanical |
| `.md` prose | 120 files | mechanical |
| Executable-path hits | 72 across 44 files | needs derivation |

The executable-path files by area: `tests` 12, `scripts` 17,
`mahavishnu` 4, `.claude` 6, `config` 2, `examples` 2, `monitoring` 1.

**Most production hits are docstring examples, not code.** In
`mahavishnu/` the nine hits across nine files are six docstring
examples, one comment, two message strings, and two real code sites:
`mahavishnu/cli/launchd_cli.py`'s hardcoded plist path and
`mahavishnu/engines/agno_tools/file_tools.py`'s hardcoded projects-root `Path`.

**The resolution chain already exists.** `scripts/bodai_paths.py`
implements it — `$BODAI_PROJECTS_ROOT`, then the repository's own
location (a worktree does not define a root: its `.git` is a *file*,
a primary checkout's is a *directory*), then `~/Projects`. The
code half of this work is *use the resolver that exists*.

**The existing guard is scoped to two documents.**
`tests/unit/test_published_docs_path_hygiene.py` asserts that the
migration tracker and the dispatch template hold no `/Users/`. That is
why the other 215 files accumulated: the guard protects the files the
2026-10-28 pass happened to touch.

**The launchd plists are a real bug, not just a leak.**
`mahavishnu/bifrost/lifecycle.py:install_plist()` copies the repo plist
into `~/Library/LaunchAgents` **verbatim** — no interpolation — so the
operator's absolute paths are baked into the installed job. Installing
on another machine writes a job whose paths do not exist. The prefect
plist already has the answer: a `%USER_HOME%` token, substituted at
install time by `_interpolate_user_paths()` in
`mahavishnu/cli/launchd_cli.py`. The three bifrost and redis plists
never got that treatment, which is why they hold literals.

## 5. Implementation phases

### Phase 1: The guard

A tree-wide guard, mirroring `fastblocks/tests/unit/test_absolute_path_leaks.py`:
six spellings (plain, percent-encoded, JSON-escaped, Windows backslash,
POSIX home, path-mangled), assembled from parts so the guard can scan
itself, and failing loudly when the scan enumerates nothing.

### Phase 2: The prose scrub

Prose takes the home-relative form. A shell command in a code block
takes `$BODAI_PROJECTS_ROOT`, so it still runs; a path inside a quoted
Python string does not, so code takes derivation instead.

### Phase 3: The code derivation

Each runtime path resolves from `scripts/bodai_paths.py`, from the
file's own location, or from `Path.home()`.

### Phase 4: The plists and the one-off scripts

The four plists become tokenized templates, and every installer
interpolates them. The three already-applied one-shot migration scripts
are deleted rather than scrubbed.

## 6. Required code changes

| File | Change |
|---|---|
| `tests/unit/test_absolute_path_leaks.py` | new — the tree-wide guard |
| `mahavishnu/core/paths.py` | `interpolate_launchd_paths()` — `%USER_HOME%` and `%REPO_ROOT%` substitution |
| `mahavishnu/bifrost/lifecycle.py` | interpolate before the copy; no verbatim copy |
| `mahavishnu/cli/launchd_cli.py` | use the shared helper; derive `PLIST_TEMPLATE_PATH` from `__file__` |
| `config/launchd/*.plist` (4) | tokenized templates |
| `.claude/skills/tools/*.py` (6) | `Path.home() / ".claude" / "skills"` |
| `scripts/`, `tests/`, `examples/`, `monitoring/` | derived paths |

## 7. Validation matrix

| Check | Command | Expected |
|---|---|---|
| The guard | `.venv/bin/python -m pytest tests/unit/test_absolute_path_leaks.py -q` | passes after the scrub; fails before it |
| The resolver | `.venv/bin/python -m pytest tests/unit/test_bodai_paths.py -q` | unchanged |
| The plist install | `.venv/bin/python -m pytest tests/unit/test_bifrost_lifecycle.py -q` | passes; no machine path in the installed file |
| The tree | `.venv/bin/python -m pytest tests/ -q` | no new failure |
| The gate | `crackerjack run -v -f` | passes |

## 8. Risks

- **A false positive in the guard.** The `/home/` segment would match a
  route path. The account segment refuses an elided or braced name, and
  the route-shaped forms are pinned as placeholders.
- **A guard that cannot scan itself.** Every literal in the guard is
  assembled from parts.
- **The gate rewrites generated files.** `splashstand`'s drift gate
  compares generated trees byte-for-byte; a formatter's whitespace strip
  is a divergence there. mahavishnu's generated trees are checked before
  landing.

## 9. Decision Rule

If a tracked file must name a machine's directory to work, it is
**tokenized and interpolated at install time** — the launchd answer —
rather than left as a literal. A path that cannot be tokenized is
derived at runtime.

## 10. Evidence

**The guard failed before the scrub and passes after.** On the pre-scrub
branch, the tree-wide guard found the existing disclosures; after the
scrub, `tests/unit/test_absolute_path_leaks.py` reports **17 passed**.
The guard scans the complete `git ls-files --cached --others --exclude-standard -z` set, fails when enumeration is empty, scans its
own source, and pins all six spellings, including the path-mangled form.

> **Corrected 2026-11-28.** "17 passed" was true when the plan was
> written (2026-11-23) and is no longer true now. Measured today:
> **1 failed, 16 passed** — the failing case is the tree-wide scan,
> `tests/unit/test_absolute_path_leaks.py::test_no_tracked_file_names_an_absolute_home_path`.
> The regression came from later work, not from this scrub: three
> subsequent plans reintroduced the operator's absolute path —
> `docs/plans/2026-11-25-gpt-6-luna-model-id-update.md:305` (a
> `--root` argument in a command transcript),
> `docs/plans/2026-11-28-fleet-python-3.15-rollout.md:194-195` (a
> command transcript), and
> `docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md:4169`
> (a site-packages path). The scrub itself still holds; the guard is red
> on those three files.

**The measured disclosure count was 215 files.** The earlier plan recorded
214; the tree had moved. The scrub removed the operator's exact path from
all tracked files while preserving legitimate placeholders such as
`/Users/someone` and `/home/user`.

**The focused regression set passes.** The path helpers, private-repo
neighbor guard, launchd CLI, Bifrost lifecycle, worktree registry tests,
MCP registry tests, lazy event import test, probe guard, and review capture
integration test report **195 passed**.

**Launchd templates no longer carry machine paths.** The four tracked
plists use `%USER_HOME%` and `%REPO_ROOT%`. `interpolate_launchd_paths()`
was added to `mahavishnu.core.paths`; both Bifrost installers render before
writing, and the Prefect installer uses the same helper. The token contract
is pinned by `test_interpolate_launchd_paths_replaces_install_tokens` and
`test_user_home_interpolation_does_not_leak_token`.

**The quality gate is not fully green for pre-existing reasons.**
`crackerjack run -v -f` passed 16/18 fast hooks. Ruff reported four existing
issues in `scripts/regenerate_archive_index.py` (two DTZ011 and two ISC004),
and local-link checking reported 420 pre-existing broken archive-index
links. The gate did not report a new issue in the changed Python files.

**The full suite was run with its real exit status preserved.** It reported
20,299 passed, 149 failed, 10 errors, 116 skipped, 1 xfailed and 3 xpassed
in 12 minutes. The focused scrub/regression set passed 195 initially and
62 after the final plan self-scan correction. The broad failures are not
this change's path-sensitive tests: the plan-citation drift reproduces on
local `main`, and the Mermaid failure reports the missing lockfile-pinned
`node_modules/jsdom` toolchain. The remaining failures are broad
integration/pool/worktree environment failures; they are recorded rather
than presented as a green suite.

**The three one-shot migration scripts were removed.** They were already
applied migrations, not live entry points, and their deletion avoids
preserving a machine-specific path solely to keep dead tooling runnable.

### Integration Contract

- **Triggered from**: the repository's Crackerjack quality gate and the
  unit suite; launchd token interpolation is triggered by
  `mahavishnu launchd prefect install`, `bifrost install`, and the cache
  sweep installer.
- **Returns to / updates**: tracked source/docs/config remain portable;
  launchd installers write the rendered plist into the user's
  `~/Library/LaunchAgents` directory.
- **Demonstrable by**: `.venv/bin/python -m pytest tests/unit/test_absolute_path_leaks.py tests/unit/test_paths.py tests/unit/cli/test_launchd_cli.py tests/unit/test_bifrost_lifecycle.py -q --no-cov` and
  the tracked-file scan returning no files with the operator's absolute-home prefix.
- **Rollback signal**: the path guard fails with the offending file and
  line; a launchd install fails plist validation if token rendering emits
  malformed XML.
- **Observability added**: guard assertion output names every offending
  tracked file and line; launchd continues to report the existing
  install/status output, with no silent verbatim-copy path.

## References

- `docs/plans/.archive/2026-10-28-registry-root-relative-paths.md` — the
  precedent, its resolution chain, and the deferred remainder.
- `docs/plans/.archive/2026-11-23-absolute-path-scrub.md` — the same class in
  fastblocks (public) and splashstand (private).
- `scripts/bodai_paths.py` — the resolution chain this work uses.
