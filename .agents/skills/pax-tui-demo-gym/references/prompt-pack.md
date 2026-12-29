# Prompt pack and demo data

Each prompt is self-contained: a sub-agent has no memory of this conversation.
Always include the `Purpose:` first line, the exact `/tmp` directory, and the
"leave every repository and everything outside `{dir}` alone" rule.

## Timing

| Wave | Start | Tasks | Visible for |
|---|---|---|---|
| 1 | t=0 s | countdown loop, recipe edits, repo search, release notes | ~70 s |
| 2 | t≈75 s | compile loop, ASCII dashboard, recipe audit | ~80 s |
| 3 | t≈155 s | Mermaid diagram, upload loop | ~70 s |

Three to five concurrent ids at any time is enough to see the colours and
tags clearly without flooding the transcript.

## Seed-selected data

With `seed` (default `YYYY-MM-DD`), pick one item per list using a stable
hash — Python's built-in `hash()` is salted per process, so it is not
repeatable across runs:

```python
import hashlib


def pick(seed: str, list_name: str, items: list[str]) -> str:
    digest = hashlib.blake2b(f"{seed}:{list_name}".encode(), digest_size=1).digest()
    return items[digest[0] % len(items)]
```

Invented names only.

### `modules` (compile loop)

`flibbertigibbet`, `whirligig`, `noodledorf`, `snorkelwhisk`, `gizmodrifter`,
`mumbledore`, `bumbershoot`, `tintinnabulum`, `splendiferous`, `wigglesworth`,
`scallywag`, `hullabaloo`

### `widgets` (upload loop)

`widget-part-alpha`, `widget-part-bravo`, `widget-part-charlie`,
`widget-part-delta`, `widget-part-echo`, `widget-part-foxtrot`,
`widget-part-golf`, `widget-part-hotel`, `widget-part-india`,
`widget-part-juliet`

### `recipes` (edit diff)

- "Synthetic Pancakes (Weekend Batch)"
- "Imaginary Sourdough (Countertop Proof)"
- "Fictional Focaccia (Rainy Afternoon)"
- "Simulated Scones (Tea Tray)"
- "Notional Noodles (Weeknight Bowl)"

### `releases` (notes)

- "Widget 2.0"
- "Sprocket 4.1"
- "Gadget Nova"
- "Contraption Lite 0.9"
- "Doohickey Enterprise"

### `diagrams` (Mermaid)

- release pipeline: build → test → review → package → deploy → monitor → GA, rollback back to build
- incident flow: alert → triage → mitigate → verify → postmortem
- data flow: source → ingest → normalise → store → query → dashboard

### `dashboards` (ASCII mockups)

- "PAX LIVE OPS BOARD" with five service rows and an accent column
- "FLEET CONSOLE" with queue depth and worker rows
- "DEPLOY WATCH" with stage rows and a footer hint

## Prompt templates

## Placeholders

- `{dir}` — the wave/N directory, `/tmp/<root>-<n>` (already created)
- `{repo}` — the checkout under test, resolved in pre-flight (`git -C <repo> rev-parse --show-toplevel`); read-only
- `{recipe_dir}` — the wave-1 `python-pro` directory (`/tmp/<root>-2`), passed to the wave-2 audit prompt
- `{name}`, `{widget}`, `{recipe}`, `{release}`, `{diagram}`, `{dashboard}` — seed-picked from the lists above

Pin the cheap model on every delegation: pass `model="minimax:MiniMax-M3.1-Flash"`
to every `delegate_task` call for the demo, not only the slow shell loops —
otherwise the six file-only workers default to the session's flagship model.

### W1 — slow countdown loop (`self`, fast model)

```
Purpose: running a slow progress demo script for the Pax TUI.
You are a demo sub-agent. Work ONLY in {dir} (already exists). Do not touch any git repo or anything outside {dir}.
Tasks:
1. Write {dir}/countdown.py that prints 10 lines, sleeping 4 seconds between each (~40s total), e.g. "step i/10 - downloading {name}" with a different silly message each line.
2. Run it with the shell (python3 {dir}/countdown.py).
3. Write a small README.md summarising the demo and run `ls -la {dir}`.
Finish with a one-line summary.
```

### W1 — multi-edit recipe (`python-pro`)

```
Purpose: doing a multi-edit diff demo for the Pax TUI.
You are a demo sub-agent. Work ONLY in {dir} (already exists). Do not touch any git repo or anything outside {dir}.
Tasks:
1. Create {dir}/recipe.txt with a short 5-line recipe for "{recipe}".
2. Edit it three separate times (change a measurement, add a step, rename the title) so multiple edit/diff blocks appear.
3. Run a shell command that sleeps 15s then prints the final file with cat.
4. Read the final file back and print a one-line summary.
```

### W1 — read-only repo search (`Explore`)

```
Purpose: exercising read/search tool rows for the Pax TUI.
You are a demo sub-agent (read-only). Do not modify any files and do not run git commands that change state.
Tasks:
1. Search the repository under test ({repo}, read-only) for where `task_row` and `_task_accent_index` are defined.
2. Read the relevant small sections of those files.
3. Report a 3-line summary of where the per-task accent code lives and one thing you notice.
```

### W1 — release notes (`documentation-specialist`, file-only)

```
Purpose: generating a small documentation artifact for the Pax TUI demo.
You are a demo sub-agent. Work ONLY in {dir} (already exists). Do not touch any git repo or anything outside {dir}.
You may have no shell tool — if so, skip the optional shell step and just write and read the file.
Tasks:
1. (optional, shell) print 6 progress lines with 5-second sleeps.
2. Write {dir}/notes.md with 6 fictional "{release}" release-note bullets.
3. Read the file back and print a one-line summary.
```

### W2 — compile loop (`self`, fast model)

```
Purpose: running a second longer progress-loop demo for the Pax TUI.
You are a demo sub-agent. Work ONLY in {dir} (already exists). Do not touch any git repo or anything outside {dir}.
1. Using the shell, run a loop that prints 12 lines, sleeping 4 seconds between each (~48s total): "compiling module i/12: {name}_i" and finally "synthetic build OK".
2. Write the same lines to {dir}/build.log through the shell (tee) rather than an in-memory write.
Finish with a one-line summary.
```

### W2 — ASCII dashboard (`tui-designer`, file-only)

```
Purpose: drawing and revising an ASCII TUI mockup for the Pax TUI demo.
You are a demo sub-agent. Work ONLY in {dir} (already exists). Do not touch any git repo or anything outside {dir}.
1. Write {dir}/dashboard.txt with a small box-drawn ASCII mockup of "{dashboard}" (12–16 lines, use +, -, |, or unicode blocks).
2. Edit the file three separate times (change the title, add an accent column, add a footer line) so multiple edit diffs appear.
3. Read the final file and report a 2-line summary. If you have no shell tool, skip any cat step.
```

### W2 — audit critique (`critical-audit-specialist`, file-only)

```
Purpose: reviewing the demo recipe artifact as an auditor for the Pax TUI demo.
You are a demo sub-agent (read-only). Do not modify files in any repo or outside {dir}; you may write a short report to {dir}/audit.md if your tools allow.
1. Read {recipe_dir}/recipe.txt (a synthetic recipe demo file; if missing, say so).
2. Critique it briefly as if it were a spec: 3 strengths, 2 nits.
3. Finish with a 3-line summary.
```

### W3 — Mermaid diagram (`mermaid-expert`, file-only)

```
Purpose: authoring a small Mermaid diagram for the Pax TUI demo.
You are a demo sub-agent. Work ONLY in {dir} (already exists). Do not touch any git repo or anything outside {dir}.
1. Write {dir}/flow.md containing a mermaid flowchart of "{diagram}" (6–8 nodes, with a dashed rollback branch where it fits).
2. Edit the diagram twice (rename a node, add a legend note).
3. Read the final file and report a one-line summary.
```

### W3 — upload loop (`self`, fast model)

```
Purpose: running a final slow status loop for the Pax TUI demo.
You are a demo sub-agent. Work ONLY in {dir} (already exists). Do not touch any git repo or anything outside {dir}.
1. Using the shell, run a loop printing 8 lines with 4-second sleeps (~32s): "uploading artifact i/8 - {widget} ... done" ending with "all artifacts uploaded".
2. Write {dir}/upload.log with the lines.
Finish with a one-line summary.
```

## Observed agent toolsets (checked 2026-12-29)

- Has shell: `self` / general-purpose, `python-pro`.
- File-only in the demo observations: `Explore` (read-only),
  `documentation-specialist`, `tui-designer`, `mermaid-expert`,
  `critical-audit-specialist`.
- `write_file` in the sandbox refuses a missing parent directory, and a
  sandbox `open()` may land in a scratch FS — slow-loop log files should be
  written through `tee` in the shell if they must exist on disk.
- Re-check these when Pax is upgraded; the roster may change.

## Useful variants

- Swap agent names to try other accent ids: every distinct task id
  hashes to one of 12 accents, so a run with 6–9 tasks shows most of them.
- To test wrapping, make one summary long (e.g. 100+ characters) — the
  continuation lines should stay aligned under the summary.
- To test questions deliberately, give a file-only specialist a non-existent
  parent directory; it will `ask_parent`, and answering with `answer_task`
  creates the question row and lets it finish.
