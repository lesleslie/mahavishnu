---
status: active
role: canonical
kind: decision
date: 2026-12-28
last_reviewed: 2026-12-30
superseded_by:
blocks_on: []
authorization: authorized
topic: penny-pax-theme
title: "Penny's `penny` Termflow palette is the selected Pax theme"
related:
  - .pax/home-assets/pax/README.md
  - docs/decisions/2026-12-13-merge-execution-procedure.md
---

# Penny's `penny` Termflow palette is the selected Pax theme

## Context

Pax offered `default` plus Termflow's 15 bundled palettes. Penny's role colours
were applied by launcher monkey-patches that assumed `display.theme = default`:
selecting any bundled palette routed `theme.color(role)` through shared ANSI
slots (`_SLOTS`), collapsing ACCENT/INFO onto slot 12, THINKING/SHELL_VIOLET
onto slot 5 and WARNING/EDIT_ORANGE onto slot 3, and OSC 4/10/11 rewrote the
terminal palette with colours that were not Penny's. On 2026-12-28 the operator
picked the palette path: a dedicated `penny` palette assembled from the Penny
hexes, so a real `/theme` choice exists without losing Penny's colours.

## Decision rule

- The launcher registers Termflow `TerminalPalette` entries named `penny` and
  `penny-rrt` (`PENNY_PALETTE_ANSI`, bg `#000000`, fg `#BBBBBB`) through a patch
  on `pydantic_ai_pax.config.theme_names`, and `display.theme = "penny"` is the
  operator's selected theme. `penny-rrt` is an opt-in second name with the same
  palette slots and a different code-block syntax theme.
- `PENNY_PALETTE_ANSI` and the `_SLOTS` assignments in `_recolour_theme` are a
  paired contract: slot 1 ERROR, 2 SUCCESS, 3 WARNING, 4 INFO, 5 SHELL_VIOLET,
  6 THINKING, 7 SUGAR, 8 MUTED, 9 bright red, 10 ELEMENT_PURPLE, 11 AMBER,
  12 ACCENT, 13 EDIT_ORANGE, 14 RUN_CODE_BLUE, 0 DARK_PURPLE, 15 LIGHT_PURPLE.
  Edit both together; never collapse a role pair back onto one slot. The
  INFO/AI_CYAN cyan `#22D3EE` and THINKING/PURPLE `#9B77FF` swap (2026-12-30)
  aligned the two constants with their names; RUN_CODE_BLUE keeps `#3B66FF`
  on its own slot 14.
- Under the Penny palettes (`penny`, `penny-rrt`) only, `_readable` returns
  colours unchanged (exact hexes), and parity patches keep everything outside
  code blocks identical to `default`:
  `markdown_style()` keeps THINKING purple for H3 headings and ERROR red for
  markdown errors (instead of palette slots 10 and 9), `_rule_style` keeps bold
  `#FFFFFF` prompt rules, `_task_name_colour` keeps general-purpose task names
  `bold #FFFFFF`, and `prompt_background()` uses the default tint
  (`#1F1F1F` on a `#000000` terminal).
- Code blocks under `penny` use Pax's `ANSI_LIGHT` map through the palette
  slots (Penny hues: keywords INFO cyan, types/builtins THINKING purple,
  function/class names SUCCESS green, strings WARNING yellow,
  variables/constants ERROR red, operators/decorators SHELL_VIOLET, tags
  ACCENT). Under `penny-rrt` only, the launcher overrides `theme.syntax_theme()`
  with a Penny-tuned Pygments `rrt` style: rrt's red keywords, yellow functions,
  green comments, sky-blue strings, magenta numbers, violet types and
  aquamarine constants/tags, with Penny role hexes filling rrt's unstyled tokens
  (classes SUCCESS green, builtins/namespaces/exceptions/attributes THINKING
  purple, decorators bold SHELL_VIOLET, errors ERROR red, default text
  `#BBBBBB`). `penny` remains the default and keeps its existing code-block
  palette.

## What this does not change

- The `_SLOTS` remap applies to every palette, not only `penny` (bundled
  palettes no longer collapse the three role pairs in `_SLOTS`; palettes that
  define the paired slots with the same colour, such as `tokyo_night` 4/12 or
  `green_screen`'s monochrome slots, still render those pairs alike by their
  own palette definition).
- Diff rendering is unchanged (the launcher's PlainDiffRenderer ignores
  `diff_theme()`), shell command headers keep the launcher's diff highlighter
  (`_patch_command_syntax`), and `PENNY_ROLES`, plugin colours and push
  behaviour are unchanged.
- Selecting any palette, `penny` and `penny-rrt` included, still applies its
  background, foreground and ANSI slots to the terminal session via OSC and
  resets them on exit or `/theme default`.

## Status

Active — 2026-12-28; slot 4/6 colours aligned with the AI_CYAN/PURPLE constant
names on 2026-12-30. Implemented in `.pax/home-assets/pax/penny-pax-launch.py`
and documented in `.pax/home-assets/pax/README.md` ("The `penny` and
`penny-rrt` themes").
