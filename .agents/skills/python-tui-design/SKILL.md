---
name: python-tui-design
description: Designing or building Python terminal interfaces - Rich for pretty output, Textual for widget apps, prompt_toolkit for REPLs, full-screen shells and streaming agent transcripts, blessed and urwid when fine control is needed. Use when choosing a Python TUI stack, building a terminal UI for a CLI tool, or designing the transcript, status row and input line of a streaming agent TUI. Not for browser or native GUI work.
---

# Python TUI design

The fleet's own guidance for Python terminal interfaces. It owns the stack choice and
the prompt_toolkit depth; the `terminal:tui-design` plugin owns the breadth this skill
does not duplicate.

## Pick the stack by the shape of the program

| Shape of the program | Stack | Why |
|---|---|---|
| One-shot CLI that prints and exits | **Rich** | Output formatting, no event loop, no state |
| Widget app: forms, dashboards, panes, screens | **Textual** | Reactive widget tree, TCSS layout, async event loop |
| REPL or shell-like tool | **prompt_toolkit** | Input, completion, history, key bindings |
| Full-screen shell with panes, menus and pickers | **prompt_toolkit** (`Application` + `Layout`) | The same toolkit, at screen level |
| Streaming agent TUI: transcript, status row, live input | **prompt_toolkit** + **Rich** | prompt_toolkit owns the keyboard, Rich owns the rendered transcript |

Textual and prompt_toolkit are not competitors. Textual is a widget framework;
prompt_toolkit is an interaction toolkit. A dashboard is a widget app. A conversation
with a model is a line-oriented log, and a widget layout fights a scrolling transcript.
Choose on the shape of the output, not on which framework is newer.

## The agent-TUI rule

A terminal agent needs two layers live in one screen: the model streams rendered
markdown while the user keeps typing.

- **prompt_toolkit** owns the interactive layer: the input buffer, key bindings,
  completion, the scrolling region, the status row.
- **Rich** owns the content layer: markdown, tables, diffs, colour.

Keep the Rich console off stdout while the app owns the screen, and convert Rich output
into prompt_toolkit's formatted text rather than letting it write straight to the
terminal.

Pydantic's `pax` is the reference implementation of this shape. The `pydantic-ai-pax`
distribution depends on `prompt-toolkit>=3.0.52` and `rich>=14` (verified against the
PyPI metadata of 0.77.0), with the coding agent itself supplied as a plugin on top of
the Pydantic AI Harness.

## References

- `references/prompt-toolkit.md` - the prompt_toolkit stack in depth: prompt style, the
  full-screen `Application`, the streaming agent transcript, the Rich pairing, headless
  testing, and the pitfalls that bite.
- The `terminal:tui-design` skill, when installed, owns what this skill does not
  duplicate: `references/ecosystem-python.md` for Textual and Rich detail, and
  `references/ecosystem-go.md`, `ecosystem-rust.md` and `ecosystem-typescript.md` for
  the other ecosystems. Load its ecosystem reference before making API claims about
  those stacks.

## House rules

- Measure terminal cell width, not bytes, code points or `len()`.
- Never let a background task write to stdout while the app owns the screen.
- Restore the terminal on every exit path, including errors and panics.
- Prefer framework-managed cleanup over hand-rolled signal handling.
- Bind `Ctrl+C` deliberately. In prompt_toolkit it raises `KeyboardInterrupt` rather
  than quitting, so decide whether it cancels the turn or exits the program.
