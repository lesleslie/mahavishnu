---
status: active
role: canonical
kind: decision
date: 2026-12-28
last_reviewed: 2026-12-28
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

- The launcher registers a Termflow `TerminalPalette` named `penny`
  (`PENNY_PALETTE_ANSI`, bg `#000000`, fg `#BBBBBB`) through a patch on
  `pydantic_ai_pax.config.theme_names`, and `display.theme = "penny"` is the
  operator's selected theme.
- `PENNY_PALETTE_ANSI` and the `_SLOTS` assignments in `_recolour_theme` are a
  paired contract: slot 1 ERROR, 2/14 SUCCESS, 3 WARNING, 4 INFO, 5
  SHELL_VIOLET, 6 THINKING, 7 SUGAR, 8 MUTED, 9 bright red, 10 ELEMENT_PURPLE,
  11 AMBER, 12 ACCENT, 13 EDIT_ORANGE, 0 DARK_PURPLE, 15 LIGHT_PURPLE. Edit both
  together; never collapse a role pair back onto one slot.
- Under `penny` only, `_readable` returns colours unchanged (exact hexes), and
  parity patches keep everything outside code blocks identical to `default`:
  `markdown_style()` keeps THINKING cyan for H3 headings and ERROR red for
  markdown errors (instead of palette slots 10 and 9), `_rule_style` keeps bold
  `#FFFFFF` prompt rules, `_task_name_colour` keeps general-purpose task names
  `bold #FFFFFF`, and `prompt_background()` uses the default tint
  (`#1F1F1F` on a `#000000` terminal).
- Code blocks use Pax's `ANSI_LIGHT` map through the palette slots (Penny hues:
  keywords INFO blue, types/builtins THINKING cyan, function/class names
  SUCCESS green, strings WARNING yellow, variables/constants ERROR red,
  operators/decorators SHELL_VIOLET, tags ACCENT). The `rrt` Pygments style is
  out of scope; switching syntax tokens would be a separate `syntax_theme()`
  change.

## What this does not change

- The `_SLOTS` remap applies to every palette, not only `penny` (bundled
  palettes no longer collapse the three role pairs).
- Diff rendering is unchanged (the launcher's PlainDiffRenderer ignores
  `diff_theme()`), and `PENNY_ROLES`, plugin colours and push behaviour are
  unchanged.
- Selecting any palette, `penny` included, still applies its background,
  foreground and ANSI slots to the terminal session via OSC and resets them on
  exit or `/theme default`.

## Status

Active — 2026-12-28; implemented in `.pax/home-assets/pax/penny-pax-launch.py`
and documented in `.pax/home-assets/pax/README.md` ("The `penny` theme").
