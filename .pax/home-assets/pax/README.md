# Penny: the Pax customisation layer

Penny is the operator's interface to `pydantic-ai-pax`. The installed Pax package
is never edited: everything is layered from the home directory through a launcher
shim and drop-in plugins. The tracked copies here are the source of truth and are
published to `$HOME` by `scripts/publish_home_assets.py` (see the
[home-assets README](../README.md)).

## Layout

| Tracked source | Home destination | What it is |
|---|---|---|
| `penny-pax-launch.py` | `~/.local/bin/penny-pax-launch.py` | Launcher shim: monkeypatches installed Pax modules as they are imported |
| `plugins/penny.py` | `~/.config/pydantic-ai-pax/plugins/penny.py` | Welcome panel (wordmark, sweep, stars, read-only continuity brief), footer `fleet`/`last` fragments, `/fleet` ecosystem health, `/activity` recent non-hook events, `/colors` palette slot table and live slot editor (with `/colors pick` Termflow colour picker), and read-only continuity commands |
| `plugins/continuity_lifecycle.py` | `~/.config/pydantic-ai-pax/plugins/continuity_lifecycle.py` | Phase 2 lifecycle: Kit presence registration/close, Session-Buddy start/pre-compact/end calls, and a redacted session-end Kit WIP candidate with idempotency ledger |
| `plugins/continuity_knowledge.py` | `~/.config/pydantic-ai-pax/plugins/continuity_knowledge.py` | Phase 3 guarded commands: `/candidate` reviewable Kit drafts, `/candidates` draft listing, `/fixes` similar-error lookup, `/fix` explicit deduped Session-Buddy writeback |
| `plugins/kit_inbox.py` | `~/.config/pydantic-ai-pax/plugins/kit_inbox.py` | Idle-time Bodai-Kit direct-message watcher: wakes the session with queued messages |
| `plugins/run_summary.py` | `~/.config/pydantic-ai-pax/plugins/run_summary.py` | Turning `# Purpose:` comments and shell steps into tool-call summaries, and passing shell commands to expanded-output highlighting |
| `plugins/agent_tools.py` | `~/.config/pydantic-ai-pax/plugins/agent_tools.py` | Maps disk sub-agent `tools:` frontmatter to capability-wrapped `FileSystem`/`Shell` tools (`SubAgents.tool_resolver` workaround) |
| `plugins/render_layout_fix.py` | `~/.config/pydantic-ai-pax/plugins/render_layout_fix.py` | Registers plugin-drawn tool headers with `ToolOutput` state, suppresses blank lines for empty plugin renderables, and preserves Penny's live tool-call dots (`StreamRenderer` workaround) |
| `plugins/frontmatter_fix.py` | `~/.config/pydantic-ai-pax/plugins/frontmatter_fix.py` | Adds YAML folded/literal block-scalar parsing to Harness markdown sub-agent frontmatter (`_parse_frontmatter` workaround) |
| `plugins/tool_execution_mode.py` | `~/.config/pydantic-ai-pax/plugins/tool_execution_mode.py` | Pax setting for pydantic-ai tool-call execution mode (`parallel` / `sequential` / `parallel_ordered_events`) |
| `plugins/harness_hooks.py` | `~/.config/pydantic-ai-pax/plugins/harness_hooks.py` | Pax port of the Claude Code hook set (`pax/hooks/`) |
| `plugins/minimax.py` | `~/.config/pydantic-ai-pax/plugins/minimax.py` | `minimax:` model provider (OpenAI-compatible MiniMax chat models) |
| `plugins/iterm2.py` | `~/.config/pydantic-ai-pax/plugins/iterm2.py` | iTerm2 tab state chrome, HUD variables, watermark badge (off by default), and `/peek` |
| `iterm2/` | `~/.config/pydantic-ai-pax/iterm2/` | iTerm2 Python-API helper for the status-bar HUD and `/peek` panes |
| `spinners.json` | `~/.config/pydantic-ai-pax/spinners.json` | Penny working animations (`/spinner` picks one) |
| `hooks/` | `~/.config/pydantic-ai-pax/hooks/` | Hook scripts and `hooks.json` manifest read by `harness_hooks.py` |

`~/.local/bin/penny-pax` is an untracked, 18-line shell shim that runs the installed
Pax entry point's interpreter on `penny-pax-launch.py` with `PENNY_LAUNCH=1`. Launch
Pax as `penny-pax`; the `pax` console script runs unmodified Pax. The launcher
brands Pax as Penny Pax and names the command `penny-pax` in hints and messages.

Runtime state (not tracked): `~/.config/pydantic-ai-pax/penny-splash/` holds the
splash options and the active selection. Each option lives in
`options/<name>/` with `frames.json` (pre-rendered ASCII frames the launcher and
welcome panel replay), `splash.gif` (animated GIF drawn inline on iTerm2) and
`splash-kitty.json` (PNG frame list animated through the Kitty graphics protocol
on Kitty and Ghostty); each falls back to the frames when absent or unsupported.
The `frames.json`, `splash.gif` and `splash-kitty.json` symlinks at the
`penny-splash/` root point at the active option, which the launcher reads by
default. `~/.local/bin/penny-splash-select <name|number>` switches options
(`--list`, `--status`). The shipped options are `penny_pax_1` (26–36s of
`penny_pax_1.mp4`, 10 fps) and the default `penny_pax_2` (52–63s, 20 fps);
`penny_pax_2.mp4` is the graded 52–63s source clip. The splash only plays while
Pax imports, so frame rate sets how many frames are seen: `penny_pax_2` doubles
the frame rate of every path (Kitty PNG 400×225, ASCII 100×28) at about 1.5×
the transfer size, and its GIF is 400×224 gifski q70 at 10 fps (110 frames).
iTerm2 draws Kitty-graphics still images but ignores the Kitty animation frames
(`a=f`/`a=a`), so its splash stays on the animated GIF by default; iTerm2's
sandboxed worker decodes an animated GIF lazily at about 25 ms per frame at
400px wide, so the animation starts after ~3.2 s. The hold budgets a
conservative 50 ms per frame (~5.5 s for 110 frames) plus 0.5 s transfer
headroom, so a busy CPU cannot cut the clip short. iTerm2
ignores a GIF's loop count and repeats frames on its final cumulative delay, so
the launcher sends a one-shot copy: the NETSCAPE loop extension is dropped and
the final frame's delay is extended to the 16-bit ceiling, so the clip plays
from start to finish once and rests on its last frame until the splash closes.
Set `PENNY_SPLASH_GIF=0` to fall back to the ASCII frames (100×28, 20 fps). By
default
the splash stays up for one
full pass of the clip (11s, plus the GIF decode budget on iTerm2 — 17s total)
before Pax takes over; launch with
`penny-pax --no-splash` to skip the splash for one start, or set
`PENNY_SPLASH_HOLD` to override
that (seconds, `auto` for the clip length, `0` to close as soon as imports
finish); the hold is measured from `Splash.start()`, so it also applies to the
fallback paths. `~/.config/pydantic-ai-pax/state/continuity/`
holds the content-addressed lifecycle idempotency markers described above.

## How the launcher patches Pax

`penny-pax-launch.py` installs a `MetaPathFinder` (`_PennyFinder`) before importing
`pydantic_ai_pax.__main__`. When Pax imports (or reloads) one of the module names
in `PATCHES`, `_PennyLoader.exec_module` runs the original module and then its
patch function. `PATCHES` is built by `_patches()`; setting `PENNY_COLOURS=0`
leaves out the colour/UX patches and keeps only the splash, diff-limit and
update/branding ones.

Patches reach into Pax internals by module path, class and function name. A Pax
upgrade can move them; the launcher guards attribute lookups where it can, but
after upgrading Pax re-run the import smoke test below. Patches are also why
plugin APIs alone cannot reach some surfaces (for example tool-call headers):
those changes must live here.

### Patch catalogue

| Pax module | Patch | Effect |
|---|---|---|
| `ui.rendering.welcome` | `_patch_welcome` | Drops Pax's wordmark; colours the welcome hint's slash commands violet |
| `ui.rendering.theme` | `_recolour_theme` | Penny's role colours (`PENNY_ROLES`), light-terminal shades, per-role 16-colour slots, diff colours; installs the plain diff renderer; overrides `syntax_theme()` for `penny-rrt` |
| `config.theme_names` | `_register_penny_palette` | Adds the `penny` and `penny-rrt` palettes (`PENNY_PALETTE_ANSI`) to Termflow's registry so `/theme penny` and `/theme penny-rrt` validate and render |
| `ui.rendering.tool_output` | `_patch_tool_output` | Tool-name accents (`TOOL_ACCENTS`); live markdown-block headers with a pulsing dot that settles green/red; violet shell headers; green `exit 0` result rows; syntax-highlighted expanded shell output from a command-derived language hint or JSON/diff sniff, keeping existing ANSI colour intact |
| `ui.rendering.compact_transcript` | `_patch_compact_transcript` | Passes each expanded shell entry's command to the highlighted shell output renderer |
| `ui.rendering.explored_group` | `_patch_explored_group` | Green `● Explored …` line with a pulsing dot that settles on the group's outcome |
| `ui.rendering.rendering` | `_patch_markdown_style` | Orange markdown borders/bullets/numbers, purple inline code, green prompt marker; prompt echoes pad their tinted rows to the full terminal width, like diff rows; wraps `StreamRenderer._render_result` to settle tool-call dots by outcome, and `StreamRenderer._render_with_plugins` so plugin-drawn tool headers (from `run_summary.py`) render as live dot blocks |
| `ui.prompt.live_prompt` | `_patch_live_prompt` | Working title coloured by activity, white prompt rules, green prompt marker and violet shell marker, `tick()` invalidation for running dot blocks; idle prompt pets (cat/dog/yarn, cow, mushroom thief, UFO, butterflies, hummingbird, horse race; `PENNY_CAT=0` disables, `PENNY_DOG=0` disables the dog). The compact key legend rides the bottom rule's right edge (`⏎ send · ⇧⏎ newline · /input`, dynamic route verb, exact `{queue_label} Delivery` omitted, `/input` dropped last, at least three `─` between status and hint); the separate stock hint row is removed outside shell mode (`PENNY_PROMPT_HINTS=0` restores it; shell mode is unchanged) |
| `ui.control_hints` | `_patch_control_hints` | Labels newline with its configured binding (`Shift+Enter` by default) instead of always naming the Ctrl+J fallback |
| `ui.prompt.prompt_surface` | `_patch_prompt_surface` | "more below" scroll hint in the rule colour, pinned to the composer's top rule and right-aligned beside the left-aligned `Working …`/`Interrupting …` title (fitted into the space left of the title, hidden when no variant fits); transcript fallback only when no composer top rule is visible (`PENNY_PROMPT_HINTS=0` restores the last all-dash-rule placement) |
| `ui.rendering.status` | `_patch_status` | Footer/status row fields (shortened token labels, `streamed: `, fixed-width columns) |
| `runtime.tasks` | `_patch_tasks` | Task rows, background-tool rows and the `/tasks` panel coloured by task type / activity, with a spacer row below the task panel, short task/question briefs, a cached compact token count (`· 12.4k tok`) after the mode, and the task `[id]` / span coloured with the task's accent (`PENNY_TASK_ATTRIBUTION=0` disables) |
| `ui.menus.task_view` | `_patch_task_view` | `/tasks` inspector rows coloured by task type and tool, with the token suffix on the second line when it fits the 34-column sidebar, and the task id coloured with the task's accent |
| `ui.rendering.task_reports` | `_patch_task_reports` | Colours the task `[id]` in a single delivered report's header line with the task's accent |
| `runtime.session_runtime` | `_patch_session_runtime` | Gives the editor the shown session's status so the spinner follows it |
| `builtin_plugins.terminal_status` | `_patch_terminal_status` | Reports working as OSC 9;4 indeterminate progress so iTerm2 animates its tab progress ring instead of filling it solid from the plan percentage |
| `ui.rendering.splash` | `_patch_splash` | Replays the pre-rendered splash instead of Pax's animation: the animated GIF inline on iTerm2 by default (`PENNY_SPLASH_GIF=0` keeps the ASCII frames), the PNG frames via Kitty's graphics animation on Kitty/Ghostty, else the ASCII frames |
| `pydantic_ai_harness.file_system._events` / `_changes` / `_toolset` | `_patch_diff_*` | Raises diff limits (event chars, source chars, line pairs) |
| `pydantic_ai_pax.cli.self_update` | `_pin_update_command` | Pins `/update` to Python 3.15 and runs `uv` against `~` |
| `pydantic_ai_pax.cli.install` | `_brand_command` | Names the command `penny-pax` (agent name `Penny Pax`) in resume hints and similar messages |
| `pydantic_ai_pax.app` | `_patch_plugin_report` | Leaves a blank line after the startup plugin lines |
| `pydantic_ai_pax` (every module) | `_rebrand_source`, `_PennyLoader` | Shows `Pax` as `Penny Pax` in Pax's own output, caching compiled bytecode under `~/.cache/pydantic-ai-pax/penny-pyc`; keeps the managed-settings paths intact |

### The `penny` and `penny-rrt` themes

Selecting `/theme penny` (or saving `display.theme = "penny"`) uses a Termflow
`TerminalPalette` assembled from the Penny colours, so palette mode resolves
roles to the hexes they already have:

- `PENNY_PALETTE_ANSI` holds the 16 slots: ERROR `#FF2424` (1), SUCCESS
  `#2CF54A` (2), WARNING `#D9C152` (3), INFO `#22D3EE` (4), SHELL_VIOLET
  `#A06BFF` (5), THINKING `#9B77FF` (6), SUGAR `#C9D6E2` (7), MUTED `#9A9086`
  (8), ELEMENT_PURPLE `#49353F` (10), AMBER `#FFB347` (11), ACCENT `#6B93FF`
  (12), EDIT_ORANGE `#FF9E2E` (13), RUN_CODE_BLUE `#3B66FF` (14),
  LIGHT_PURPLE `#F0E0FD` (15), DARK_PURPLE `#36182D` (0), bright red `#FF5555`
  (9); background `#000000`, foreground `#BBBBBB`.
- `_recolour_theme` gives each role its own slot (INFO 4, THINKING 6,
  SUCCESS 2, RUN_CODE_BLUE 14, SHELL_VIOLET 5, EDIT_ORANGE 13) so the role
  pairs and the code-tool blue map to distinct slots instead of collapsing in
  `_SLOTS`. Palettes whose own ANSI arrays alias those slots to one colour (for
  example `tokyo_night` slots 4/12 and `green_screen`'s monochrome slots) still
  render the pair alike; that is the palette's own definition.
- `penny-rrt` is the opt-in second `PENNY_THEMES` name: the same background,
  foreground and slots, so all chrome is identical to `penny`, while its
  `syntax_theme()` returns a Penny-tuned Pygments `rrt` theme (see below).
- Under the Penny palettes (`penny`, `penny-rrt`) only, `_readable` returns
  colours unchanged, so the slots are not contrast-nudged away from the hexes
  above.
- Code blocks under `penny` use Pax's `ANSI_LIGHT` map through those slots
  (keywords INFO cyan, types/builtins THINKING purple, function and class names
  SUCCESS green, strings WARNING yellow, numbers INFO cyan,
  variables/constants ERROR red, word operators and decorators SHELL_VIOLET,
  tags ACCENT). Under `penny-rrt`, `theme.syntax_theme()` returns the tuned
  `rrt` style instead: `rrt`'s red keywords, yellow functions, green comments,
  sky-blue strings, magenta numbers, violet types and aquamarine
  constants/tags, with Penny hexes filling the tokens `rrt` leaves grey (classes
  SUCCESS green, builtins/namespaces/exceptions/attributes THINKING purple,
  decorators bold SHELL_VIOLET, errors ERROR red, default text `#BBBBBB`).
  Shell command headers in tool calls stay on `_patch_command_syntax`'s diff
  highlighter either way.
- Outside code blocks the `penny` palette renders identically to `default`:
  roles resolve to their exact hexes, and four parity patches cover the places
  palette mode would otherwise diverge — `markdown_style()` keeps THINKING purple
  for H3 headings and ERROR red for markdown errors (instead of palette slots
  10 and 9), `_rule_style` keeps white prompt rules, `_task_name_colour` keeps
  general-purpose task names white, and `prompt_background()` uses the default
  tint (`#1F1F1F` on a `#000000` terminal) instead of a palette bg/fg blend.
  Those parity checks apply to both `penny` and `penny-rrt`. The diff renderer
  is unchanged (PlainDiffRenderer ignores `diff_theme()`).
- Choosing any palette (including `penny` and `penny-rrt`) applies its
  background, foreground and slots to the terminal session with OSC 4/10/11
  (`app.py` passes the console's file) and resets them on exit or on
  `/theme default`. The palette matches the classic terminal defaults, but a
  terminal whose colours were set outside its profile is replaced while Pax
  runs.
- `PENNY_COLOURS=0` still registers both palette names (so a saved
  `display.theme` validates) but skips `_recolour_theme`, so roles and
  `syntax_theme()` fall back to Pax's stock behaviour (INFO/THINKING/EDIT_ORANGE
  slots differ; `penny-rrt` renders like `penny`'s slots, without the rrt
  override).

### Prompt pets

While the draft is empty and nobody is typing — even while a turn runs and the
working spinner is going — one idle scene plays on the prompt row every 20–75 s
on the editor's own tick:

- **Cat (30%)** — a cat (`🐈`) enters from the right edge, facing left, and
  walks a cell at a time toward the left edge, pausing now and then and
  sometimes taking a small hop back toward its tail before carrying on; it
  leaves at the left edge. A dog (`🐕`) sometimes turns up on a visit (55%,
  3–10 s in) from the right edge and chases the cat out to the left.
- **Yarn (11%)** — a ball of yarn (`🧶`) appears; a cat arrives from the right
  edge, facing left, walks up and bats it away (a 3–7 cell roll), chases it, and
  bats again until the yarn rolls off the left edge, then trots after it and
  leaves the left edge.
- **Cow (11%)** — a cow (`🐄`) ambles in slowly from the right edge, facing
  left, stops to stand in one spot for 6–12 s, moos (`moo` beside it every
  2–4 s for about 1.6 s), then walks on and leaves at the left edge.
- **Mushroom thief (12%)** — a mushroom (`🍄`) pops up mid-row; after a beat a
  random wizard, bear, fairy or alien (`🧙` `🐻` `🧚` `👽`) arrives from the nearer end,
  walks to it, pauses, picks it up and carries it off the far side.
- **UFO (7%)** — a UFO (`🛸`) flies in from either edge and zooms straight
  across the row and out the other side.
- **Butterfly (7%)** — a single butterfly (`🦋`) flutters in from either edge
  and crosses the row at an uneven pace — a cell onward, sometimes a brief
  flutter in place, occasionally a cell of wander back — and leaves the far side.
- **Butterfly flock (9%)** — 3–5 butterflies (`🦋`) trail in from one edge a few
  cells apart and staggered behind the leader, each fluttering at its own pace,
  and the whole flock crosses and leaves the far side.
- **Hummingbird (5%)** — a hummingbird (`🐦`) darts in from either edge, stops
  mid-row to hover for 1.6–3.2 s (flickering one cell back and forth at its
  wing-beat), then darts on and out the far side.
- **Horse race (8%)** — 3 or 4 horses (`🏇`) bunch up at the right edge and
  gallop left across the row with different paces and the odd surge, so places
  can change; they only ever move left — the way the horse glyph faces — and
  leave off the left edge.

Typing sends the forward-facing actors running right: the UFO speeds off right;
the butterflies (one or a flock) race off right ahead of the text; the
hummingbird zips out right; and the thief grabs the mushroom and runs (a
mushroom whose thief has not arrived yet pops back down). All stay a blank cell
or more ahead of the incoming text and exit right. Left-facing animals only
travel the way their glyphs face — cats, dogs, cows, the yarn cat, the horse
race, llamas and camels vanish on the spot rather than being driven back the
other way. Scenes stay hidden only while a question owns the keys or the editor
is suspended. Emoji keep their font-drawn facing (all face left), so the
left-facing animals (cat, dog, cow, horse, llama, camel) always enter from the
right and leave at the left; forward-facing glyphs may enter and leave from
either side.

`PENNY_CAT=0` disables the pets, `PENNY_DOG=0` keeps the cat and never spawns
the dog, and `PENNY_CAT_SEED` repeats the walks.

### Tool-call dots

- Colour: `_dot_style(theme, colour, status)` returns a Rich style. While
  `running` it blends the tool's accent (or green for an `Explored` group) toward
  the terminal background on a 1.8 s sine (`DOT_PULSE_PERIOD`), never below 28%
  brightness. Once settled it is solid `SUCCESS` (green), `ERROR` (red) or
  `WARNING` (cancelled).
- Rendering: each live header and `Explored` line is a `MarkdownBlock` created
  with `expanded=render`, so `block.invalidate()` re-renders it in place. The
  existing `LivePrompt.tick` (every 0.1 s while a turn runs) calls `_pulse_dots()`
  to bump those blocks' revision — no extra timer.
- Plugin-drawn headers count too: `run_summary.py`'s `_ToolHeader` sets
  `_penny_header = True` and takes a `dot_style`; the launcher exposes
  `StreamRenderer._penny_live_header_eligible` / `_penny_render_live_header` and
  its `_render_with_plugins` wrapper swaps the static line for a live block keyed
  by the call's id, and `render_layout_fix.py` calls those same helpers so its
  `ToolOutput` header-state registration keeps the dots alive. `run_code`,
  nested child tools, and summarised `shell` headers pulse and settle like Pax's
  own.
- Outcome: `StreamRenderer._render_result` calls `_settle_call(tool_call_id, failed=...)`; a non-zero shell `exit_code` also settles the dot red; an aborted
  run settles remaining dots `cancelled`; an error is never overwritten by a
  later success. A failure inside an `Explored` group turns the group's dot red.
- Caveat: a header row that has scrolled into the terminal's own scrollback keeps
  the frame it was last painted in; only rows still owned by the live prompt can
  be repainted.

### Task-row attribution

Sub-agent transcript rows are tagged with the task's 8-character `[id]` and
coloured with a hashed accent, so each delegated task's tool calls are easy to
tell apart:

- Tool headers read `● <tool> [<id>] · <summary>`; the bullet and `[<id>]` take
  the accent and the summary stays muted. Diff blocks gain a 1-cell accent
  gutter `▎` on every line (including the truncation note).
- The bottom panel, `/tasks`, lifecycle and question rows, and a single
  delivered report header colour the task id with the same accent.
- Twelve accents (`TASK_ACCENTS` for dark, `TASK_ACCENTS_LIGHT` for light
  backgrounds; three free hue bands, ≥ 12° from the nearest role hue) are
  indexed by the first byte of `blake2b(task_id[:8])` mod 12. They are
  truecolour-only and never enter `_SLOTS` / `_ON_LIGHT` / `PENNY_PALETTE_ANSI`,
  so the `penny` palette's 16-slot contract is unchanged.
- Degraded paths: without 24-bit colour (`COLORTERM` unset) the id renders
  muted and the `[id]` tag remains the signal; on a light terminal (OSC 11 /
  `COLORFGBG`, or a light palette background) the light accent variants are
  used. `▎` (U+258E) is width-ambiguous in some CJK terminals and may fold;
  cropping cannot prevent the terminal itself folding the glyph. Rich
  `NO_COLOR` handling covers plugin rows only; launcher rows still paint
  (pre-existing).
- `PENNY_TASK_ATTRIBUTION=0` (set before launch) disables attribution on all
  surfaces and restores the previous rendering.

## Plugins

- **penny.py** — on session start draws the welcome panel: Penny wordmark, a
  highlight sweep, a random scatter of twinkling stars on all four sides
  (`_star_sides` / `_star_cells`; `PENNY_STARS_SECONDS`, `PENNY_STAR_SEED`), and
  a full-width bordered Bodai ecosystem snapshot panel covering the six core
  components (Mahavishnu, Session-Buddy, Akosha, Crackerjack, Oneiric,
  Bodai-Kit), each with its MCP (`initialize` probe) and `/health` status shown
  as `mcp / health` with short labels (`ok`, `warn`, `fail`, `unk`, `down`,
  `off`, `check`). Bodai-Kit is health-only and reads `n/a / health` because
  its MCP runs over stdio rather than HTTP.
  The components lay out in three columns (2 / 2 / 2 rows), falling back to two
  columns then one as the terminal narrows. The `mcp / health` subtitle uses the
  theme's muted grey (not `dim`, which is too faint on dark terminals). The
  panel and its health probes only run when the workspace is a core component
  checkout (`mahavishnu`, `session-buddy`, `akosha`, `crackerjack`, `oneiric`,
  `bodai`); in any other workspace the welcome shows only the wordmark,
  workspace line and hint. The workspace name on the `Workspace:` line uses the
  `edit_file` orange; the hint line paints `/fleet` and `/tasks` in shell
  violet, then leaves a blank line before Pax's plugin lines.
  Adds `/fleet`. `PENNY_WELCOME_VIDEO=1` replays the splash frames inside the
  panel instead of the sweep; the stars still twinkle after the video settles.
  `_welcome_live_console` animates the panel through a console bound to the
  terminal output beneath Pax's `PromptSurface` (held while it runs) and prints
  the settled panel once, so Rich Live frames stay out of the prompt transcript
  instead of being replayed later as repeated banners.
  Also adds the read-only continuity surface: one owner-labelled Kit line
  (`/kit/left-off`) and one Session-Buddy line (due reminders / open tasks) in
  the welcome panel, plus `/recall`, `/stand`, `/noticed` (Bodai-Kit) and
  `/errors`, `/file`, `/convo`, `/impact` (Session-Buddy) and `/continuity`
  (Kit open loops + Session-Buddy tasks/reminders). Every call is read-only,
  work scope, bounded by `CONTINUITY_BUDGET`, and reports an
  unavailable source honestly instead of blocking the panel.
- **run_summary.py** — turns a `run_code` snippet's leading `# Purpose:` comment
  (or a reading of the shell steps) into the tool-call header summary; a
  heredoc shell command is summarized from its `# Purpose:` comment or command
  line (`running a Python heredoc`), never its body. Its `_ToolHeader` is a
  Penny-aware header whose dot the launcher drives.
- **harness_hooks.py** — runs `hooks.json` manifests as a session-scoped plugin
  (session/turn lifecycle, `before_tool`/`after_tool` hooks). The home manifest's
  `auto-commit-turn.py` records a dirty-path baseline on `user_prompt_submit` /
  `session_start` and, on `turn_end` / `pre_compact` / `session_end`, commits
  only the paths whose status or content changed since it (`git commit --no-verify --no-gpg-sign`, local WIP only; skips clean trees and in-progress
  merge/rebase/cherry-pick/revert/bisect). `sb-session-checkpoint.py` calls
  Session-Buddy's `session_buddy_checkpoint` detached at `session_end`, passing
  the changed paths as `explicit_files` so the main checkout can commit them.
- **minimax.py** — registers `minimax:` models via `MINIMAX_API_KEY` (or the
  `/keys` entry) and `MINIMAX_BASE_URL`.
- **iterm2.py** — when running inside iTerm2, uses the native animated tab
  outline from `terminal_status` (OSC 9;4), colours the tab-status dot by the
  active state/tool, updates the `user.pax_*` variables, and — when enabled —
  sets a faint watermark badge with the thin-spaced `P A X` wordmark once the
  welcome banner has scrolled off the visible screen (the helper checks the
  banner's hint line on the screen). The badge is off by default; when enabled
  its tint blends 6% away from the terminal background. Set
  `PENNY_ITERM2_BADGE=1` to show it (or `=0` to hide it) as a quick debug
  switch, or toggle `badge` in the plugin settings menu. It bounces the Dock
  once when approval or input is needed. It adds `/peek [plan|diff [--stat] [path]| file <path>|image <path>|close]` (floating pane, falling back to a
  split, running `less -R` or `imgcat`). Settings are `dot_color`, `badge`,
  `attention`, `hud`, `hud_fields` (selected codes), `fleet_probe`, and
  `fleet_probe_seconds`; the settings menu exposes per-field toggles and the
  `standard`, `minimal`, `attention`, `fleet`, and `none` presets. The default
  visible fields are `10,11,12,13,14,20,31,40`; all selectable V1 codes are
  `10,11,12,13,14,16,20,31,32,40,62,63,64,70`. Field `70` shows the live terminal
  dimensions (`columns×rows` from the helper; the user@host label is disabled
  for now). Deferred: `35,53,54,61,66`
  and the removed badge code `83`.
- **kit_inbox.py** — while the session is idle, asks Kit
  (`/federation/state?deliver_carry=1&self_session=<kit session>&scope=all`) for
  this session's queued direct messages, consumes them, and calls `host.wake()`
  so the model runs a turn with no user prompt. Message bodies are framed as
  quoted data; the Kit session id comes from the latest wake result in the
  conversation (including a `bodai_kit_wake` call inside `run_code`).
- **spinners.json** — `typing-pulse`; selected by `display.spinner`.

### Logging in plugins

A plugin and the launcher configure no logging. A plugin that logs takes
`logging.getLogger(__name__)` and logs at DEBUG; Pax's `runtime_log` routes it
to `pax.log`. Never `logging.basicConfig`, `logging.config.dictConfig`,
`structlog.configure`, `addHandler`, `setLevel`, `propagate = False` or
`import structlog`, and never a bare `print(...)` or a `sys.stderr` write:
operator-facing output goes through the Pax console/host surface
(`console.print(...)` and the plugin's own renderers). This is rule 6 of
`docs/decisions/2026-12-30-bodai-logging-contract.md` in the mahavishnu
repository, enforced by
`tests/unit/scripts_tests/test_pax_plugin_logging_guard.py`.

### Pax Constellation footer and commands

`Penny` declares `scope = "session"` and owns one in-process snapshot (no disk
state, no daemon). A single refresh task runs every 30s, started in
`on_session_start` before the welcome animation and cancelled and awaited in
`on_session_end`; each slice has a generation guard so an older in-flight read
cannot overwrite a newer live read, and refreshes never stack. Both reads run
concurrently through `fastmcp.Client` (10s budget for
`mahavishnu_ecosystem_status(sections=["services", "errors"],  timeout_per_section_ms=6000)` and 7s for
`mahavishnu_get_bodai_status(count=100,  exclude_topic_prefixes=["bodai.hooks.",  "session_buddy.publisher.heartbeat"])`), passing
`MAHAVISHNU_OPERATOR_CREDENTIAL` as the bearer token when set. The activity read
needs the server in verified identity mode with a principal holding
`READ_EVENT_BUS`; without it `/activity` reports a configuration error rather
than an empty success.

Footer fragments (`get_status_segments()`): Pax calls it once at plugin load and
repaints through the returned zero-argument callables. Both read only the
snapshot and catch their own errors. They are registered only for the
launcher's interactive session — `PENNY_LAUNCH=1`, `sys.stdin.isatty()` and
`host.console.is_terminal` — so plain `pax`, headless and web sessions get no
permanent `fleet ?`.

- `fleet N/M` — counts healthy+reachable services from the configured order;
  names the first non-healthy non-disabled service (`fleet 5/6 !Oneiric`, or
  `!Name+N` for more than one), `fleet 5/6 off` when only disabled services are
  non-ok, and `fleet ?` when the cache is absent/older than 90s or the report
  is incomplete (errors, missing configured service, unparseable entry, older
  server without `configured_services`). Capped at 22 terminal cells with a
  `+N` count preserved when a name is shortened.
- `last HH:MM source topic` — the newest non-hook/non-heartbeat event by
  normalized event time (producer timestamp, else the Redis stream-id
  estimate; UTC-aware only), local time, capped at 24 cells, or empty.

`/fleet` (launcher-gated, `live=True`) prints the aligned component panel in
the server's `configured_services` order with Bodai-Kit last, fills
configured-but-missing rows as `unk`, keeps extra server entries before
Bodai-Kit, notes an incomplete snapshot when errors are present, and never
prints `ok` for an unread service. `/activity` shows up to eight newest rows
with allowlisted payload summaries (`status`, `workflow_id`, `stage`,
`passed`, `failed`, `suite`, `tool_name`), sanitized and cell-width capped,
and distinguishes events, `no recent events` (`scanned == 0`), `no recent non-hook events` (with a truncated-window note when applicable), the event bus
being unavailable, and configuration/schema/client failures.

Both commands print a Rich panel on a terminal console; when
`host.console.is_terminal` is false (for example `penny --web`) they return
the same rows as plain text, because the web channel only publishes the
command's return value.

`/colors` (alias `/palette`; launcher-gated, `live=True`) prints the current
theme's 16 ANSI slots as a table: slot, hex, constant, role and use. The hex,
constant and role cells render in the slot's own colour on a terminal console;
non-terminal sessions get the aligned plain-text table. For `penny` and
`penny-rrt` the table carries the constant, role and use metadata; other
palettes show slot and hex only. `/colors <slot|constant|role> <#rrggbb>` (or
`/colors set ...`) updates the active Termflow palette in place and re-applies
it with OSC, so a colour trial takes effect live for the session;
`/colors reset [selector]` restores the session baseline. `/colors save` writes
the changed slots to `~/.config/pydantic-ai-pax/penny-colors.json`, which the
launcher applies to registered palettes at startup (`penny` and `penny-rrt`
share the `penny` key); `/colors unsave [selector]` removes saved overrides
(effective next launch).

`/colors pick [selector] [--save]` opens an interactive colour picker for the
chosen slot (or a slot chooser first when no selector is given) on Termflow's
menu stack: ↑/↓ selects R/G/B/H/S/V or Hex, ←/→ adjusts by 8 for RGB or 5 for
H/S/V, typing hex digits on the Hex row enters an exact colour, and Enter
applies it live with a colour-swatch preview. `/colors pick [selector] --picker TOOL` (or `--external`, defaulting to `PENNY_COLOR_PICKER` or `termpicker`)
runs an external picker in the terminal and reads the `#RRGGBB` or `rgb(r,g,b)`
colour from its stdout; `termpicker` gets `--oneshot` automatically. `--save`
writes the override too.

### iTerm2 HUD and peek helper

`iterm2/helper.py` holds one iTerm2 Python API connection. It registers the
`Pax` status-bar component (attention-first rendering from `fields.json`; fields
are separated by `|`, and each holds a fixed fraction of the session's
terminal width (proportional to its configured width) so columns stay put as
values change; the
first field is the Bodai-Kit callsign (falling back to `Penny Pax` until the
wake result arrives), the elapsed field reads
`elapsed: <time>`, field `31` reads `tasks: <done>/<total>`, tool fields read `shell: <time>` while a tool runs and fall
back to `pax: <state>` (`pax: working`, `pax: idle`, `pax: done`) otherwise, and
field `64` reads `tools: <loaded>/<total>` across all configured MCP servers, and field `62`
counts the core services plus every configured MCP server (an MCP server counts
available while enabled and usable);
the `Fields` knob overrides the plugin's `pax_hud_fields` selection; click for
the detail popover) and listens on `iterm2/helper.sock` for `/peek` requests. It
bumps the status-bar layout font to `Menlo-Regular 13` on profiles that carry
the Pax component so the fixed-width columns align (a larger existing font is
left alone). It
also polls live sessions every 2s for cross-tab attention (`16`) and native
unread counts (`12`), reconciles on reconnect, and ignores dead PIDs. When
`pax_hud_fields` is absent it keeps the legacy seven-argument HUD layout for
compatibility. The plugin spawns it on session start if the socket is not
answering, checks its reported source mtime every 10s (restarting it when the
published `helper.py` changes), and closes `/peek` panes before opening
another. It reconnects if iTerm2 restarts, holds `iterm2/helper.lock`, and logs
to `iterm2/helper.log`.

Create the helper's isolated environment once per machine/install:

```sh
sh ~/.config/pydantic-ai-pax/iterm2/setup.sh
```

The plugin falls back to `uv run --no-project --with iterm2 python helper.py`
when that venv is absent. To show the HUD, enable the status bar in iTerm2 once:
Settings → Profiles → Session → turn on **Status bar enabled** → **Configure
Status Bar** → drag the **Pax** component into Active Components. The `Fields`
knob accepts comma-separated codes (e.g. `10,11,20,40`) and overrides the
plugin selection for all sessions using the component; leave it empty to follow
Pax's `hud_fields`. Tab dot, badge, notifications and `/peek` work without that step.

For the selected fields **62/63/64**, the plugin runs cached local probes
(60s default, 1.5s per-probe timeout, last-good values kept on failure): six
core `/health` endpoints (Bodai-Kit is health-only), Mahavishnu
`mahavishnu_pool_health`, and five HTTP MCP endpoints. Field `64` prefers the
live MCP runtime's loaded/total tool counts across every configured MCP server
(user, project, and trusted `.mcp.json`), falling back to the five core HTTP
endpoints (`mcp: 5/5`) when that runtime is unavailable. Disable with
`fleet_probe=false` or by deselecting those codes. All slow work runs in
tracked background tasks cancelled on session end.

## Knobs

| Variable | Effect |
|---|---|
| `PENNY_COLOURS=0` | Skip the colour/UX patches (keep splash, diff and branding patches) |
| `PENNY_PROMPT_HINTS=0` | Restore the stock separate input hint row and the last all-dash-rule scroll-hint placement (compact bottom-rule legend and top-rule scroll hint disabled) |
| `PENNY_SHELL_OUTPUT_SYNTAX=0` | Disable syntax highlighting of expanded shell output (plain/ANSI-preserving output remains) |
| `PENNY_TASK_ATTRIBUTION=0` | Disable task `[id]` tags, task accents, and the diff gutter on transcript and launcher surfaces |
| `PENNY_CAT=0` | Disable the idle prompt pets |
| `PENNY_DOG=0` | Keep the prompt cat but never spawn the dog |
| `PENNY_CAT_SEED` | Repeatable pet walks; unset means fresh each start |
| `PENNY_SPLASH_VIDEO=0` | Do not replay the splash (GIF or frames) |
| `penny-pax --no-splash` | Skip the startup splash for one launch (equivalent to `PAX_NO_SPLASH=1` or `PENNY_SPLASH_VIDEO=0`) |
| `PENNY_SPLASH_HOLD` | Minimum seconds the splash stays up before Pax takes over: a number, `auto` (default — the full clip length, 11s for `penny_pax_2`) or `0` to close as soon as imports finish |
| `PENNY_SPLASH_DEBUG=1` | Append splash asset selection and hold timing to `/tmp/penny-splash-debug.log` |
| `PENNY_SPLASH_GIF` | Animated-GIF splash on iTerm2: default/`1` uses `~/.config/pydantic-ai-pax/penny-splash/splash.gif`, or give a path; `0` plays the ASCII frames. iTerm2 decodes animated GIFs slowly (~25 ms/frame at 400px wide for the shipped 110-frame GIF); the hold budgets a conservative 50 ms/frame plus 0.5 s transfer headroom |
| `PENNY_SPLASH_KITTY` | Path to the Kitty graphics splash JSON for Kitty/Ghostty (default `~/.config/pydantic-ai-pax/penny-splash/splash-kitty.json`); `0` disables the Kitty animation and keeps the text frames |
| `PENNY_SPLASH_FRAMES` | Path to startup splash frames JSON; falls back to `PENNY_WELCOME_FRAMES`, then `~/.config/pydantic-ai-pax/penny-splash/frames.json` |
| `PENNY_WELCOME_FRAMES` | Path to welcome-panel video frames JSON; falls back to `PENNY_SPLASH_FRAMES`, then `~/.config/pydantic-ai-pax/penny-splash/frames.json` |
| `PENNY_WELCOME_VIDEO=1` | Play the welcome video frames inside the welcome panel |
| `PENNY_STARS_SECONDS` | Seconds the welcome stars twinkle (0–15, default 4.2) |
| `PENNY_STAR_SEED` | Repeatable star layout; unset means fresh each start |
| `PENNY_DIFF_EVENT_CHARS` / `PENNY_DIFF_SOURCE_CHARS` / `PENNY_DIFF_LINE_PAIRS` | Raised diff limits |
| `MAHAVISHNU_HEALTH_URL` / `SESSION_BUDDY_HEALTH_URL` / `BODAI_KIT_HEALTH_URL` / `AKOSHA_HEALTH_URL` / `CRACKERJACK_HEALTH_URL` / `ONEIRIC_HEALTH_URL` | Startup snapshot endpoints; each overrides that component's `/health` probe and, minus `/health`, its `/mcp` probe (Bodai-Kit is health-only) |

The splash option is chosen with `~/.local/bin/penny-splash-select <name|number>`
(see Runtime state), not an environment variable.

Also relevant: `display.tool_calls` (`detailed` / `grouped`), `display.spinner`,
`display.theme` (`/theme penny` selects the Penny palette), `MAHAVISHNU_MCP_URL` for `/fleet` and `/activity`; `MAHAVISHNU_OPERATOR_CREDENTIAL` (bearer credential for the activity read; needs verified identity mode and `READ_EVENT_BUS`); `KIT_API_URL` /
`KIT_API_KEY` (or `pax.env`) for the read-only Kit commands and welcome brief;
`SESSION_BUDDY_MCP_URL` for the Session-Buddy read-only commands.

## Follow-ups

- External Bodai workflow/worker event notifications remain deferred; Pax's
  built-in `notifications` and `terminal_status` cover Pax-local turn,
  permission and state moments only. Ecosystem activity stays on the footer
  fragment and `/activity`.

## Editing and testing

1. Edit the tracked copy under `.pax/home-assets/pax/`.
2. Publish: `uv run python scripts/publish_home_assets.py --publish` (then commit
   the tracked change).
3. Restart `penny-pax` — the launcher's patches and plugins load at process start.

Checks that work without the live TUI (run with `PENNY_LAUNCH=1` so the
commands and segments exist; the segment check fakes a TTY):

```sh
# Every patched module still imports through the launcher's finder, and the
# plugin and launcher compile, in the interpreter Pax itself runs. Also pins
# the canonical six-component order (Bodai-Kit last) and the two footer
# segment callables.
python=$(head -1 ~/.local/bin/pydantic-ai-pax | sed 's/^#!//')
PENNY_LAUNCH=1 "$python" - <<'PY'
import importlib.util, pathlib, py_compile, sys, types

launcher = pathlib.Path.home() / ".local/bin/penny-pax-launch.py"
plugin = pathlib.Path.home() / ".config/pydantic-ai-pax/plugins/penny.py"
py_compile.compile(str(launcher), doraise=True)
py_compile.compile(str(plugin), doraise=True)

spec = importlib.util.spec_from_file_location("penny_launch", launcher)
pl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pl)
sys.meta_path.insert(0, pl._PennyFinder())
for name in pl.PATCHES:
    __import__(name)

spec = importlib.util.spec_from_file_location("penny_plugin", plugin)
penny = importlib.util.module_from_spec(spec)
sys.modules["penny_plugin"] = penny
spec.loader.exec_module(penny)
keys = [key for _label, key, _url, _env in penny.CORE_COMPONENTS]
assert keys == ["mahavishnu", "session-buddy", "akosha", "crackerjack", "oneiric", "bodai-kit"], keys
sys.stdin = types.SimpleNamespace(isatty=lambda: True)
console = types.SimpleNamespace(is_terminal=True, print=lambda *a, **k: None)
host = types.SimpleNamespace(console=console, directory=penny.Path("/tmp"), warn=lambda m: None)
segments = penny.Penny(host, None).get_status_segments()
assert len(segments) == 2
assert [segment() for segment in segments] == ["fleet ?", ""]
print("ok:", len(pl.PATCHES), "patched modules; segments:", len(segments))
PY
```

For rendering checks, build a real `PromptSurface(output=io.StringIO(), size=lambda: (100, 40))` and a `Console(file=surface, force_terminal=True, color_system="truecolor", width=100)`, apply the patch functions directly, then
drive `ToolOutput` / `ExploredGroup` and inspect `MarkdownBlock.rows(width=100)`.
