---
status: active
role: canonical
topic: execution-index-naming
title: "The initiative is EXECUTION_INDEX, and the repository name comes from the package"
date: 2026-11-23
last_reviewed: 2026-11-28
---

# The initiative is EXECUTION_INDEX, and the repository name comes from the package

## Context

Two names were in play for one thing. The initiative's documents were
called `implementation-workflow-index` — the plan, the design spec, the
topic slug — while what they produce was called `EXECUTION_INDEX.md`,
the package `plan_execution_index/`, and the generator
`regenerate_execution_index.py`. "Implementation Workflow Index" and
"Execution Index" are near-synonyms for the same surface, and a reader
who met both had to work out whether they were two things.

The second name was worse than a synonym. The generator took the
repository's name from the **checkout's directory**: the
single-repository view read `args.repo_root.name`, while the fleet view
took the manifest's name. Everything the index keys — the bundle ids,
the blocker resolution, the repo-qualified paths written into the
rendered reasons — was therefore a function of *where the index was
generated*. A worktree, or any clone under another directory name,
rendered a different document, and `test_execution_index_is_current`
failed there with a diff that looked like corpus drift and was not.
The fleet's own worktree convention
(`~/.local/state/mahavishnu/worktrees/mahavishnu/`) guarantees every
worktree has a non-canonical directory name, so regenerating the index
from one silently corrupted it.

## Decision rule

### One name for the initiative

The initiative is `execution-index`, and its documents are named for it:

- `docs/plans/.archive/2026-11-23-execution-index.md`
- `docs/specs/2026-11-23-execution-index-design.md`
- the topic slug `execution-index`, on both

The artifact names were already settled and do not move:
`docs/plans/EXECUTION_INDEX.md`, the package
`mahavishnu/plan_execution_index/`, and
`scripts/regenerate_execution_index.py`. `PLAN_INDEX` and
`EXECUTION_INDEX` stay distinct on purpose — the first says what plan
documents exist, the second says what to do next and in what order.

### The repository name comes from the package

The index takes the repository's name from `pyproject.toml`'s
`[project].name`: tracked metadata, and the same name the ecosystem
manifest gives every repository in the fleet. The checkout's directory
name is the fallback for a repository with no `pyproject.toml`, and
nothing else.

### Two rejected alternatives, and why

*Take the name from the ecosystem manifest.* The manifest is the source
of truth for the fleet's names, but it is gitignored and holds this
machine's absolute paths — so a tracked document generated from it would
not be reproducible on another machine, and the manifest is not even
present in a worktree. `pyproject.toml` carries the same name in
tracked metadata, so the manifest stays a convenience for the fleet
view and the package metadata is the source for the tracked one.

*Keep the directory name, and require every checkout to be named
`mahavishnu`.* This makes the name a property of how a repository was
cloned rather than of the repository, and it fails silently: the gate
reports staleness, the diff shows bundle ids that no corpus change
explains, and the reader concludes the corpus drifted. The fleet's own
worktree convention guarantees the failure, so it is not a rule anyone
can keep.

## Status

Active — decided 2026-11-23, applied 2026-11-28. The rule is carried by
the plan `docs/plans/.archive/2026-11-23-execution-index.md` and its design spec
`docs/specs/2026-11-23-execution-index-design.md`. The repository-name
half is enforced by the generator
(`scripts/regenerate_execution_index.py::_canonical_repo_name`) and
covered by `tests/unit/plan_execution_index/test_generator.py`, which
renders the index from a checkout under a different directory name and
asserts the result is the tracked document, byte for byte.
