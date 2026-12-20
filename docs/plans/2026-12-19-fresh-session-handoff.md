---
status: active
role: canonical
kind: plan
topic: fresh-session-handoff
date: 2026-12-19
last_reviewed: 2026-12-19
owner: operator
authorization: operator_required
scope: mahavishnu — a gate-formatter drift pre-flight, the two unpushed repos, and the two Session-Buddy storage bugs
---

# Fresh-session prompt — two follow-ups from the 2026-12-19 session

> **Status note (2026-12-19):** Task 1 landed in `ff9a8c7c1`
> (`merge: feat/gate-format-drift-preflight -> main`). Task 2 (2a–2c)
> remains, and the pushes in Task 2a await the operator's decision.

Copy everything below this line into the new session.

______________________________________________________________________

## Context you need before touching anything

This is a continuation of a long session in `~/Projects/mahavishnu`. Read
Bodai first — the memories carry the hard-won facts, and several of them
contradict the obvious guess:

- `bodai_wake` (then `bodai_recall` for anything below)
- **`m#18142`** — the handoff for the session that just ended
- **`m#17019`**, **`m#17039`** — the merge gate MUTATES the tree it validates
- **`m#13591`**, **`m#13798`** — stage 4's rebase refuses a dirty tree, and the
  dirt comes from the GATE's own formatters, not from another session
- **`m#15838`** — a stage-4 failure leaves the worktree mid-rebase with
  conflict markers; check `git status` directly, never trust the error message
- **`m#17018`** — invoke the merge pipeline from the BRANCH'S OWN WORKTREE
- **`w#563`** — the session's own note on the review-cost fix

**Current state of `~/Projects/mahavishnu`:**

```
origin/main:  c7facc088
ahead:        several commits, unpushed
dirty:        M uv.lock   (the operator's; do not commit, revert or fold it in)
```

**Do not trust a commit count written here** -- it goes stale the moment a
commit lands, including the commits that carry this file. Read the live
state instead:

```
cd ~/Projects/mahavishnu && git log --oneline origin/main..main
```

The unpushed commits were:

```
3f586d12a  merge: fix/review-cost-preflight -> main
45c3b2ab7  fix(workers): match Session-Buddy names before prefix stripping
213f64b87  chore(hooks): track Pax hook copies and manifests
d1f5b8c0a  docs(gate): document explicit betterleaks config override
94769e899  test(skills): tolerate operator skill-set growth in real-data checks
0b94ee612  refactor(merge): keep run_review cyclomatic complexity under the gate threshold
```

**Current state of `~/Projects/session-buddy`:**

```
main:         dd8dee4d  merge: integration/fanout-2026-12-18-2-markdown -> main
origin/main:  19a2eb2e
ahead:        10 commits, unpushed
dirty:        M uv.lock   (the operator's)
```

The 10 unpushed session-buddy commits:

```
dd8dee4d  merge: integration/fanout-2026-12-18-2-markdown -> main
19d81097  style(docs): land the merge gate's markdown formatting for the restored frontmatter
7de24720  fix(profiles): keep pool and reflection-reset tools out of the minimal tier
e999e43e  docs(di): repair the corrupted text in the DI usage guide
e2ccb76d  fix(events): JSON-encode nested payload fields before XADD so task.updated reaches bodai:events
48a10673  docs: repair the collapsed ordered-list numbering
d72ee15f  docs: restore the frontmatter that b36d2625 collapsed
8304bae2  test(memory-health): the tool reads the registered analyzer, and an unreadable store says so
8ff5f373  fix(hooks): the lifecycle hooks call the tools the server serves
c6040510  fix(mcp): the code-graph tool carries the component prefix
```

**The last three (`8304bae2`, `8ff5f373`, `c6040510`) belong to a CONCURRENT
external session**, not to the work that ended. That matters for the push
decision below.

______________________________________________________________________

## Task 1 — the gate-formatter drift pre-flight (NEW TOOL, mahavishnu)

### The problem

The merge gate's fast hooks **write** to the files they check, and stage 4
rebases with **no autostash**. So any file committed to `main` in a form the
gate's formatter would change leaves the tree dirty on **every** merge, and
the rebase refuses it.

This already cost one merge four attempts. `.pax/hooks/hooks.json` was
committed unsorted in `213f64b87`; the gate's `format-json` hook sorts keys,
so every gate run rewrote it and left the tree dirty. It was fixed on
2026-12-19 by landing the formatter's output as a `style:` commit
(`af43f412c`), the same treatment the reader fixture got in `0440b7c48`.

**But that was one file, found by accident.** The class is open: any tracked
file whose committed bytes differ from what the gate's formatters would
produce will dirty the tree on every future merge, forever, until someone
lands the formatter's output.

### What to build

A pre-flight that answers, in one command: **which tracked files on `main`
would the gate's formatters change?**

It should mirror the gate's own behaviour exactly. The facts you need:

**The hook → extension map** (`crackerjack/executors/hook_executor.py:466-482`):

```python
"ruff-check": [".py"],        "ruff-format": [".py"],
"mdformat": [".md"],          "refurb": [".py"],
"complexipy": [".py"],        "semgrep": [".py"],
"check-yaml": [".yaml", ".yml"],  "check-toml": [".toml"],
"check-json": [".json"],      "format-json": [".json"],
"check-ast": [".py"],         "codespell": [".py", ".md", ".txt", ".rst"],
"check-jsonschema": [".json", ".yaml", ".yml"],
"trailing-whitespace": [""],  "end-of-file-fixer": [""],
```

**The MUTATING hooks** — only these write (the `check-*` ones only read):

- `format-json` → `crackerjack/tools/format_json.py:format_json_file`:
  `json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n"`
- `mdformat` → `crackerjack/tools/mdformat_wrapper.py:_build_mdformat_cmd`
  builds `[mdformat, "--no-codeformatters", "--number"]`
- `ruff-format` → `ruff format`
- `trailing-whitespace`, `end-of-file-fixer` → these affect **every** file

**How the gate selects files**: `get_changed_files_by_extension(extensions)` —
the hooks run over the **CHANGED** files, so a clean tree touches nothing.
Your pre-flight is different in purpose: it must scan **all** tracked files,
because the question is which ones are committed in a non-canonical form.

**Traps, all hit for real on 2026-12-19** (from `m#17019` / `m#17039`):

1. **Skip generated documents** in the simulation. Cracker's mdformat wrapper
   skips files marked `Do not edit by hand`, and `plan_index_sync` runs
   *before* `fast_hooks`, not after. Validate generated documents with their
   generators' own `--check` instead — `scripts/regenerate_plan_index.py --check`, `scripts/regenerate_execution_index.py --check`.
2. **`mdformat` rewrites `superseded_by: null` → `superseded_by:`** in YAML
   frontmatter. Both parse to `None`, but a byte comparison sees a difference,
   so a naive diff reports churn that is not churn. (`m#12345`, `m#12373`.)
3. **mdformat is a second writer to the tracked index** — it can leave the
   tree dirty even when the file's *content* is unchanged. (`m#12345`.)
4. **A dirty file that reappears with the SAME BLOB after every gate run is
   the gate's signature, not a concurrent writer's** — a formatter is a pure
   function of its input. (`m#13798`.) Use that to distinguish "the gate
   rewrote it" from "another session is editing it".

### Design guidance

- **Do NOT write to the repo.** The pre-flight must be read-only — it runs
  before a merge, possibly against a dirty tree, possibly while other
  sessions work. Simulate each formatter on a **copy** and diff the copy
  against the original. That is exactly the protocol in `m#17019`.
- Reuse the gate's own code where you can (import
  `crackerjack.tools.format_json.format_json_file`, and
  `crackerjack.tools.mdformat_wrapper`'s command builder) rather than
  reimplementing the formatting. If the mdformat wrapper's internals are
  awkward to call, shell out to the same binary with the same flags.
- Consider making it a **merge-pipeline pre-flight** (a stage before the
  review), so a merge that would dirty the tree is caught before the review
  is spent — the same shape as the review-cost fix that just landed
  (`m#18142`, `3f586d12a`). Or make it a standalone `crackerjack`-style
  command that reports the drift. **Decide which, and say why** — the
  pipeline integration is stronger but touches the pipeline; a standalone
  command is safer and can be run by hand before a batch of merges.
- The output should name each file, the hook that would change it, and
  whether the change is content or formatting. A list of paths is not
  enough — the operator needs to know which formatter owns the fix.
- Where the fix is "commit the formatter's canonical output as a `style:`
  commit", that is the repo's established convention (`m#17019`).

### Verification

- The tool must report **zero** drift on a tree it has already fixed, and
  must be **idempotent** — running it twice gives the same answer.
- It must report the `.pax/hooks/hooks.json` case **if** you revert that file
  to its unsorted form (`213f64b87`'s version) — that is your regression test,
  and it is a real historical case.
- Tests under `tests/unit/` mirroring the repo's layout.
- Gate: `crackerjack run -v -f` → 19/19 hooks, 0 issues. **If the gate leaves
  the tree dirty, that dirt is the gate's own formatter output — commit it as
  a `style:` commit, do not discard it** (`m#17019`).
- Land it on a branch and merge it with the pipeline **from the branch's own
  worktree** (`m#17018`):
  ```
  cd <worktree> && python -m mahavishnu.core.merge_to_main \
      --branch <branch> --from main --review none --no-push --no-cleanup
  ```
  Capture the exit code into the log. A push will be held back by the
  pre-push consolidation gate — that is expected, not a failure.

______________________________________________________________________

## Task 2 — the two unpushed repos, and two real bugs

### 2a. The pushes (DECISION NEEDED FROM LES — do not push unprompted)

Both repos have unpushed work. Les's standing instruction is **"merge only,
no push"** — so **do not push without an explicit go-ahead in this session.**

**mahavishnu: 6 commits.** All of it is this fleet's own reviewed work
(the review-cost fix, the review-clock fixes, the hook manifest, the
cyclomatic refactor). Low risk. Before pushing: confirm the pre-push
consolidation gate passes (it did at `3f586d12a` — zero hold-backs), and
confirm the operator's `uv.lock` is still uncommitted and intact.

**session-buddy: 10 commits — and 3 of them belong to a concurrent external
session.** That is the decision point. `8304bae2`, `8ff5f373` and `c6040510`
are another session's work; the other 7 are this session's (the publisher
fix, the frontmatter restore, the numbering repair, the DI-guide repair, the
minimal-profile fix, and their style: companion). Options:

- push all 10 (publishes the peer's work too),
- push only this session's 7 (needs the peer's 3 to be rebased or dropped —
  they are *not* ancestors of the peer's own remote state, so check),
- push none and leave it.

**Ask Les.** Present the choice with the concrete commit lists, and say what
each option means for the peer session. Do not guess.

### 2b. The Akosha memory sync is broken on BOTH paths (`m#17870`)

**Nothing from the operator's Session-Buddy reaches the cloud today.** The
operator's 271 reflections are backed up nowhere.

The sync is *automatic*, not on-demand: `session_buddy/storage/akosha_sync.py`'s
`HybridAkoshaSync` uploads on session end, via
`session_buddy/mcp/tools/session/session_tools.py` →
`sync.sync_memories(force_method='auto')`. Config resolves to
`cloud_endpoint=https://48689cc71ee24fca495f580d124d6460.r2.cloudflarestorage.com`,
`upload_on_session_end=True`, `force_method=auto`.

It fails twice over:

1. **The cloud path**: `Cloud sync failed: [cloud] Failed to create S3 adapter: S3StorageAdapter.__init__() got an unexpected keyword argument config`.
   `session_buddy/storage/cloud_sync.py:278` calls `S3StorageAdapter(config=config)`,
   but `oneiric.adapters.storage.s3.S3StorageAdapter`'s signature is now
   `(self, settings: S3StorageSettings, *, client=None, client_factory=None)`.
   An upstream API change broke the caller.
2. **The HTTP fallback**: `auto` tries cloud, then falls back to http — and
   http POSTs to `https://48689cc71ee24fca495f580d124d6460.r2.cloudflarestorage.com/mcp/v1`,
   **an S3 bucket URL used as an HTTP endpoint**. It gets `400 Bad Request`,
   retried twice. The fallback is not a fallback to a working thing; it is a
   second broken path.

So: fix the S3 adapter call against the current oneiric API, and fix the
fallback's URL (or make `auto` fail loudly rather than falling back to a
nonsense endpoint). Verify by **actually reading a reflection back from the
cloud** — not by checking that the call returns without raising.

Still open and adjacent: **what causes the Akosha R2 endpoint's `400 Bad Request`?** The same broken-fallback question. Answer it.

### 2c. The reflection.duckdb WAL is poisoned (`m#17865`, `m#17870`)

**A read-write open of the store fails; a read-only open works.** The
mechanism: DuckDB takes an exclusive file lock, so a second writer on the
same file corrupts the WAL sidecar, and every later open replays the poison.
`session_buddy/memory/duckdb_open.py` has poisoned-WAL recovery code that
exists *precisely because* of this.

Two facts to work from:

- The operator's live instance holds the lock (pid on port 8678) — a
  read-write open of its store will fail **by design** while it runs. Test
  against a **copy**, or with the instance stopped, and say which you did.
- On 2026-12-18 a sub-agent's first test run **wrote a probe row into the
  live store** before the harness was pointed at a temp tree. It was removed
  and the WAL was checkpointed, but the lesson is recorded: **point every
  path override at a temp tree from the start, and `lsof` the PID to confirm
  which files it holds before writing anything.**

The related still-open Session-Buddy task is
`t-01a1b77b1747700ebbecae01de6bf625` — *"task reflections can become invisible
to tasks_get/tasks_list while still existing on disk"*. Its suspected cause is
the live connection's view falling behind the on-disk state, which is exactly
what a second writer on the same file produces.

**Also note the topology constraint this creates** (`m#17865`): one writer.
The fleet's second Session-Buddy instance cannot share the operator's
`reflection.duckdb` for writing — a read-only connect works. That is why the
fleet's instance (port 8679) was given its own store, and why the fleet
profile's mount was pointed back at the operator's instance (`:8678`) so the
two share memory in one direction. **If you fix the WAL, do not break that
topology** — one writer, and the shared instance is the one that writes.

______________________________________________________________________

## Working rules for this session

1. **Read the memories before you attempt anything.** On 2026-12-19 four
   merge attempts were wasted because `m#13798` already said the recurring
   dirty file was the gate's signature and I read it backwards. The knowledge
   was on file.
2. **A clean tree is self-protecting.** Restore it before merging.
3. **Never touch the operator's `uv.lock`** — not commit it, not revert it,
   not fold it into another change. It is theirs and it is deliberately
   uncommitted.
4. **One merge pipeline at a time.** Two concurrent pipelines interleave
   their squash-merge into one shared git index and one branch's work ends up
   staged under another branch's name. Check
   `ps aux | grep "[m]erge_to_main"` before starting, and
   `ls <repo>/.git/index.lock` before any git write.
5. **A stage-4 failure leaves the worktree half-applied.** Check
   `git status` directly; do not trust the error message (`m#15838`).
6. **Verify with the tool, not with the exit code.** A green
   `crackerjack run -v -f` is NOT evidence a branch can merge — the
   execution-index drift gate is separate and runs at merge time (`m#17783`).
7. **Report what you did not do, and why.** And do not claim a check passed
   unless you ran it and saw it pass.
8. The repo's standards: Python 3.14+, explicit type hints, `ty` (not mypy)
   for type checks, `ruff` for lint and format, the 88% coverage floor, and
   `docs/decisions/` for any non-trivial choice you record.

## Order of work

Task 1 first — it is self-contained, it is the thing that will keep biting,
and it is the same shape as the fix that just landed. Task 2's pushes need
Les's decision, so raise that question early and work around the wait.
