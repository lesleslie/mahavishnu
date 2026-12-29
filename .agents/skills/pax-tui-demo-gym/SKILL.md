---
name: pax-tui-demo-gym
description: Run a timed dummy workload of background sub-agents to exercise the Penny Pax TUI for a live demo or rendering smoke test. Use when asked to "demo the TUI", "exercise Pax", "show off Penny", "stress the transcript", or after changing task rows, `[id]` accents, diff gutters, status segments or footer fragments. Generates random data under /tmp only, in staggered waves, so concurrent colour-coded child rows, diffs, search rows and question rows stay visible for several minutes. Never writes to repositories.
---

# Pax TUI demo gym

A repeatable workout for the Penny Pax transcript. It spins dummy background
sub-agents in staggered waves, each working only in `/tmp/<root>-<n>`, so the
operator can watch the TUI while many tool calls and several sub-agents are on
the screen at once.

The default run is about five minutes and exercises:

- per-task `[id]` tags and accent colours on child header rows (`● <tool> [id] · <summary>`)
- concurrent agents using the same tool (`shell`, `write_file`, `edit_file`) distinguished by id + accent
- slow tool headers from progress loops
- edit diffs with the coloured `▎` gutter and folded over-long lines
- read/search rows from a read-only explorer
- a blocked sub-agent question row (`ask_parent` → `answer_task`) and a lifecycle row
- file-only specialists (no shell tool)

## Ground rules

1. **Only `/tmp`.** All demo files live under `/tmp/<root>` (default
   `/tmp/penny-demo`). Never write into a repository, never change git state,
   never commit, publish or push. At the end confirm
   `git -C <repo> status --short` is clean.
2. **Pre-create directories with the shell before delegating.** Some
   specialists have no shell tool, and `write_file` will not create missing
   parent directories. One `shell` call with `mkdir -p` for every demo
   directory is enough.
3. **Every delegation is background.** Call `delegate_task(..., background=True)`
   so the rows appear live; the main loop never waits for a demo task to
   finish. Starting a wave's several background calls in one step with
   `asyncio.gather` only launches them together — each returns an acceptance
   receipt immediately.
4. **Stagger with a timer.** Use `schedule_timer(delay_seconds=...)` between
   waves (about 75–85 s) instead of waiting inline. `schedule_timer` is a Pax
   tool; if a host does not provide it, fall back to a `sleep` in a short
   `shell` call between waves.
5. **Match the agent to the toolset.** `self` (general-purpose) and
   `python-pro` have shell tools and can run slow loops. `Explore`,
   `documentation-specialist`, `tui-designer`, `mermaid-expert` and
   `critical-audit-specialist` are file-only: give them write/edit/read tasks
   and tell them to skip any shell step. If any sub-agent asks a question
   (`ask_parent`), answer it with `answer_task` — the question row is part of
   the demo.
6. **Start each prompt with `Purpose: <one sentence>`** — that line is the task-row
   summary. Also tell the worker its exact `/tmp` directory (`{dir}`) and to
   leave every repository and everything outside `{dir}` alone.
7. **Randomise the data.** Use a seed (default: today's date) to pick silly
   module names, recipe titles, release themes and diagram themes from the
   lists in `references/prompt-pack.md`. Never use real customer or personal data.

## Inputs

| Input | Default | Notes |
|---|---|---|
| duration | 5 min | 3 waves ≈ 75–85 s apart + wrap-up |
| seed | `YYYY-MM-DD` | picks names/messages deterministically |
| root | `/tmp/penny-demo` | unique per run if several demos overlap |
| roster | full | drop a task if its agent has no useful tools |
| model | `minimax:MiniMax-M3.1-Flash` on every delegation | cheap and quick; do not let the six file-only tasks default to the flagship model |

## Run recipe

1. **Pre-flight** (one `shell` call): create the demo directories, resolve
   `{repo}` to the checkout under test (use `git -C <repo> rev-parse --show-toplevel`),
   record `git -C <repo> status --short` and `git -C <repo> rev-parse --short HEAD`.
   If the run is validating a launcher or plugin change, check that the home
   assets are current (`python scripts/publish_home_assets.py --check`, which
   prints a `drift: N` count plus a RESULT line and exits 1 on drift; expect
   `drift: 0` / matching manifest) and that Pax was restarted after the last
   publish.
2. **Wave 1** (t=0): launch four background tasks in one step (`asyncio.gather`
   over `delegate_task(..., background=True, model="minimax:MiniMax-M3.1-Flash")`):
   - `self`: ~40 s progress loop script + README (10 lines × 4 s)
   - `python-pro`: 5-line recipe file + three edits + `sleep 15` + `cat` read-back
   - `Explore`: read-only search for `task_row` and `_task_accent_index` in `{repo}` + short report
   - `documentation-specialist`: six-bullet fictional release notes (file-only)
     Then `schedule_timer(delay_seconds=75)`.
3. **Wave 2** (t≈75 s):
   - `self`: ~48 s compile loop (12 lines × 4 s) + `build.log`
   - `tui-designer`: 13-line box-drawn ASCII dashboard, edited three times (title, accent column, footer)
   - `critical-audit-specialist`: read the recipe and critique it as a spec (3 strengths, 2 nits)
     Then `schedule_timer(delay_seconds=80)`.
4. **Wave 3** (t≈155 s):
   - `mermaid-expert`: 8-node Mermaid flowchart markdown, edited twice
   - `self`: ~32 s artifact-upload loop (8 lines × 4 s) + log
     Then `schedule_timer(delay_seconds=70)`.
5. **Wrap-up**: confirm every task settled, list `/tmp` artifacts, re-check
   the repo is clean, and report which surfaces were exercised. Link the
   checklist in `references/checklist.md`.

Copy the ready-to-use prompts from `references/prompt-pack.md`; substitute the
seed-picked names and the run's `/tmp` directory.

## Looking at the result

Watch the live transcript and check the checklist in
`references/checklist.md`. At minimum confirm:

- `● tool [id] · summary` on child rows, 8-char id, same accent on bullet and id
- concurrent same-tool calls from different agents are distinguishable
- edit diffs have the `▎` gutter on every line and over-long lines fold, not crop
- the blocked `ask_parent` question row and its answer render with the id accent
- main-agent rows carry no `[id]` tag

### Variant passes

Run the gym once per mode (each mode needs a fresh Pax process because the
environment is read when Pax starts):

| Mode | How | Expect |
|---|---|---|
| default dark | normal terminal | `TASK_ACCENTS` colours |
| light terminal | light background colour | `TASK_ACCENTS_LIGHT` colours |
| no truecolour | unset `COLORTERM` / 256-colour terminal | muted id, never white |
| colours off | `PENNY_COLOURS=0` | muted id, launcher patches skipped |
| attribution off | `PENNY_TASK_ATTRIBUTION=0` | rows byte-identical to pre-attribution output |

## References

- `references/prompt-pack.md` — prompt templates, timing, seed-selected data lists, observed agent toolsets
- `references/checklist.md` — per-surface visual checklist and failure signs
