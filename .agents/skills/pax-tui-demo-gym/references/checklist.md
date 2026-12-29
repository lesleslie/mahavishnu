# Visual checklist for a Pax TUI demo run

Use this while watching the live transcript, then note anything off in the
wrap-up. Every surface below is part of the task-attribution feature
(`docs/plans/2026-12-29-pax-task-row-attribution.md`) or the launcher's
rendering; check the ones the change under test touches.

## Child task rows

| Check | Expected | Failure sign |
|---|---|---|
| Header shape | `● <tool> [id] · <summary>` on child rows | missing `[id]`, or tag after the summary |
| Id length | full 8-char id | truncated/abbreviated id |
| Accent pairing | bullet `●` and `[id]` share one accent per task id | bullet and tag differ in colour |
| Same id everywhere | the same id gets the same accent across rows/panel/`/tasks` | colour drifts between surfaces |
| Concurrency | simultaneous same-tool calls from different agents have distinct ids/accents | two agents indistinguishable |
| Main-agent rows | no `[id]` tag | tag appears on parent tool rows |
| Wrapping | long summaries wrap cleanly; continuation lines align | continuation drifts left/right |

## Diff blocks

| Check | Expected | Failure sign |
|---|---|---|
| Gutter | `▎` accent bar on every diff line | missing gutter on added/removed/empty lines |
| Truncation | `Diff truncated.` line also has the gutter | unguttered truncation marker |
| Long lines | over-long lines fold and keep their tail | tail silently cropped (old bug) |
| Width | renderer width `max(max_width - 1, 1)` | gutter steals a column or overflows |
| Empty lines | blank diff lines still render the gutter | ragged left edge |

## Launcher surfaces

| Surface | Expected |
|---|---|
| Panel rows (`_panel_row`) | id accent; intensity reset (`\x1b[22m`) before the id so bold names do not bleed |
| Panel rows (`_row_lines`) | same reset before the id |
| `/tasks` view | bare `{agent} {id[:8]}` head with only the id accented; muted id when attribution is off |
| Task reports header | single-report id restyled with the accent; multi-report line untouched; missing module safe |
| Lifecycle rows (`task_row`) | id span accented by offset; short/empty ids safe |
| Question rows (`question_row`) | id span accented; answered question row still styled |

## Kill switches and colour modes

| Mode | Expected |
|---|---|
| `PENNY_TASK_ATTRIBUTION=0` | every surface byte-identical to the pre-attribution output; no `[id]` tag |
| `PENNY_COLOURS=0` | tag muted; launcher patches skipped |
| Light terminal background | `TASK_ACCENTS_LIGHT` palette (alternating contrast) |
| Non-truecolour terminal | muted id; never white (`\x1b[97m`) |
| Default dark truecolour | `TASK_ACCENTS` palette |

Remember: environment modes need a fresh Pax process; set the variable before
starting Pax and re-run the gym.

## Launcher/footer extras (optional)

- Footer fragments refresh smoothly (10 Hz reads from the in-process snapshot).
- `/fleet` and `/activity` render their sections without flicker.
- Status segments and spinners stay readable next to the new accents.

## End-of-run hygiene

- [ ] All demo files are under `/tmp/<root>`; nothing outside it changed except tool scratch logs.
- [ ] `git -C <repo> status --short` is clean.
- [ ] Every launched sub-agent settled or was deliberately left documented.
- [ ] Wrap-up names the surfaces exercised and any visual anomaly seen.
