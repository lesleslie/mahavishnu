---
name: pax-customization
description: Answer questions about Penny Pax (pydantic-ai-pax) itself and how to customize it — plugins, commands, settings menus, rendering, TUI menus, harness capabilities, models and providers. Use when the user asks what Pax supports, which widgets or renderables work in Pax, how Pax draws output, or how to extend Pax; reads Pax's shipped docs rather than guessing.
---

# Pax Customization

Pax ships its own documentation inside the installed package. Read those docs instead of
recalling an API or copying a snapshot — the docs match the installed Pax version.

## Where the docs are

- Inside Pax (when `search_pax_docs` / `read_pax_docs` are available): load the deferred
  `pax_customization` capability if needed, then `read_pax_docs('')` to list the docs and
  `read_pax_docs('customization')` for the customization guide (read it before advising).
  Long docs return an outline of section paths (`doc#section`); `search_pax_docs(query)`
  finds sections by words.
- Without those tools: read the installed files under
  `~/.local/share/uv/tools/pydantic-ai-pax/lib/python3.*/site-packages/pydantic_ai_pax/`:
  `customization.md`, then `_docs/writing-plugins.md`, `_docs/PLUGINS.md`,
  `_docs/reference.md`, `_docs/README.md`, `_docs/declarative-plugins.md`, and the
  Pydantic AI Harness capability READMEs (for example `harness/coder`, `harness/skills`).

## Extension points to start from

- A plugin is a `Plugin` subclass from `pydantic_ai_pax.plugins`; override `get_capabilities`,
  `get_commands`, `render(event)`, `render_task(event)`, `get_status_segments`, `get_spinners`,
  `get_model_providers`, `settings_menu()`, or the lifecycle hooks. `customization.md` →
  "Choose the extension point" lists them.
- Drop-in plugins live at `~/.config/pydantic-ai-pax/plugins/<name>.py`.
- Custom TUI menus: an async slash command that builds a Termflow `Menu` with `MenuBuilder`
  and runs it through `run_worker` (see `customization.md` → "Custom TUI menus").

## The three UI layers (verified against pax 1.0.1.dev301+4d81a9c27e)

- prompt-toolkit: internal to Pax's prompt editor and line input (`PromptSession`,
  `TextArea`, `Layout`, `HSplit`, `Window`, `KeyBindings`, completions). Not exposed to
  plugins; not used for full-screen menus.
- Full-screen widgets (menus, pager, text input, the `ask_user` picker): Termflow
  (`termflow.tui`), dependency-free raw ANSI — no prompt-toolkit. `MenuItem.label`,
  `description` and the `.preview` callback are plain strings.
- Rich: the plugin-level widget API. `render(event)` / `render_task(event)` may return any
  Rich renderable (or a str), printed through a Rich `Console`; outside streams use
  `self.host.console`. Status-row fragments and spinner frames are strings only. Avoid Rich
  full-screen/live renderables.

## Boundaries

- Replacing the prompt editor, splash, streaming Markdown, the built-in model catalog, or
  adding palettes is a Pax source change, not a plugin extension.
- Re-verify UI internals against the installed package when Pax is upgraded; the version
  above is what the notes were checked on.
- For building or fixing Pax itself see the `pax-specialist` agent; for local setup and
  configuration see `pax-environment-auditor`.
