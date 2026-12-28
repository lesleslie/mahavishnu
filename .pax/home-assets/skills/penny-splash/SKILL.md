---
name: penny-splash
title: Penny Pax Splash Screen Pipeline
owner: Penny Pax
last_reviewed: '2026-12-28'
status: active
id: 8f3c2a1d4b5e46c7a9d0e1f2b3c4d5e6
category: customization
description: >-
  Use when rebuilding, re-trimming, resizing, re-grading, or adding an option
  for the Penny Pax startup splash clip and its derived assets (the Kitty
  graphics PNG-frame JSON, the iTerm2 animated GIF, and the 24-bit colour ASCII
  frames), or when the splash shows the wrong format on a terminal.
---

# Penny Pax Splash Screen Pipeline

The splash options are runtime assets under
`~/.config/pydantic-ai-pax/penny-splash/`, rendered from the source video
`~/Downloads/penny_pax_1.mp4` (854×480, 29.97 fps, 368 s). The launcher
(`~/.local/bin/penny-pax-launch.py`, tracked at
`.pax/home-assets/pax/penny-pax-launch.py`) loads the assets through the root
symlinks; the tracked README is `.pax/home-assets/pax/README.md`.

## Layout

```
~/.config/pydantic-ai-pax/penny-splash/
  penny_pax_1.mp4  penny_pax_2.mp4          # graded source clips
  options/<name>/
    frames.json       # 24-bit ANSI ASCII frames (100×28, 20 fps)
    splash.gif        # animated GIF for iTerm2 (400×224, gifski q70, 10 fps)
    splash-kitty.json # Kitty graphics PNG frames (400×225, 20 fps, 64 colours)
  frames.json  splash.gif  splash-kitty.json  # symlinks → active option
```

`~/.local/bin/penny-splash-select <name|number>` switches options
(`--list`, `--status`). Keep backups of the replaced files at the
`penny-splash/` root (`<what>.penny_pax_2-<label>-backup-<date>.*`).

## Current options

- `penny_pax_2` (default): 52–63 s of `penny_pax_1.mp4` (11 s), 20 fps for
  ASCII/Kitty, GIF at 10 fps (110 frames). `penny_pax_2.mp4` is graded;
  `penny_pax_2_ungraded.mp4` is the ungraded cut used for the Kitty frames.
- `penny_pax_1`: 26–36 s, 12 fps ASCII / 10 fps Kitty and GIF.

## Rebuild recipe (same window, changed length = 11 s example)

Work in a scratch dir (`W=/tmp/penny-splash-work-3`) and keep intermediates
there. The start time (52 s) stays fixed when extending the end.

1. Cut the window from the source (ungraded), then grade it:

```sh
ffmpeg -y -v error -nostdin -ss 52 -i ~/Downloads/penny_pax_1.mp4 -t 11 -an \
  -c:v libx264 -crf 18 -preset medium -pix_fmt yuv420p -movflags +faststart \
  "$W/penny_pax_2_ungraded.mp4"
ffmpeg -y -v error -nostdin -i "$W/penny_pax_2_ungraded.mp4" \
  -vf "eq=contrast=1.5:brightness=0.0147:gamma=1.5,unsharp=5:5:1.0" \
  -c:v libx264 -crf 18 -preset medium -pix_fmt yuv420p -movflags +faststart \
  "$W/penny_pax_2.mp4"
```

2. Render the ASCII frames from the **graded** clip (gamma 0.65 brightens the
   dark clip; `--gamma 1.0` keeps source tones):

```sh
python3 ~/.local/bin/penny-splash-render.py "$W/penny_pax_2.mp4" \
  -o "$W/frames-20fps.json" --width 100 --fps 20 --duration 11
```

3. Render the Kitty graphics JSON from the **ungraded** clip (preserves the
   current Kitty look). 20 fps, 400×225, 64-colour median-cut PNG frames,
   base64 in one JSON `frames` list (about 17 s for 220 frames):

```python
import subprocess, io, base64, json
from PIL import Image

w, h, fps, col = 400, 225, 20, 64
src = "/tmp/penny-splash-work-3/penny_pax_2_ungraded.mp4"
raw = subprocess.run(
    ["ffmpeg", "-v", "error", "-nostdin", "-i", src,
     "-vf", f"fps={fps},scale={w}:{h}:flags=lanczos",
     "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
    capture_output=True, check=True,
).stdout
fs = w * h * 3
frames = []
for i in range(0, len(raw) - fs + 1, fs):
    q = Image.frombytes("RGB", (w, h), raw[i:i + fs]).quantize(
        colors=col, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE
    )
    buf = io.BytesIO()
    q.save(buf, format="PNG", optimize=True)
    frames.append(base64.b64encode(buf.getvalue()).decode("ascii"))
with open("/tmp/penny-splash-work-3/kitty-k20_400.json", "w") as fh:
    json.dump({"version": 1, "width": w, "height": h, "fps": float(fps), "frames": frames}, fh)
```

4. Encode the iTerm2 GIF from the **graded** clip:

```sh
gifski -r 10 -Q 70 -W 400 -o "$W/splash.gif" "$W/penny_pax_2.mp4"
```

5. Verify before installing:

```python
# Expected counts for 11 s: kitty 220 frames, ASCII 220 frames, GIF 110 frames.
# Also: _gif_stats(gif_bytes) == (11.0, 110); kitty meta 400x225 fps 20.0;
# ASCII meta cols=100 rows=28 fps=20.0 gamma=0.65.
```

6. Install with backups: copy `$W/penny_pax_2.mp4` to the `penny-splash/`
   root and `$W/frames-20fps.json`, `$W/kitty-k20_400.json`, `$W/splash.gif`
   to `options/penny_pax_2/{frames.json,splash-kitty.json,splash.gif}`. The
   root symlinks stay in place. Check `~/.local/bin/penny-splash-select --status`
   reports the active option, and update the durations/frame counts in
   `.pax/home-assets/pax/README.md`.

## Format behaviour (do not re-learn the hard way)

- **iTerm2**: the animated GIF is the default. iTerm2 3.6+ draws Kitty
  graphics **still images but ignores Kitty animation frames** (`a=f`/`a=a`),
  so the Kitty JSON would show only frame 0 there. iTerm2 decodes the animated
  GIF lazily (~25 ms/frame at 400px wide); the hold budgets a conservative
  50 ms/frame plus 0.5 s transfer headroom. iTerm2 ignores a GIF's loop count
  and repeats frames on the final cumulative delay, so the launcher sends a
  one-shot copy: it drops the NETSCAPE loop extension and sets the last frame's
  delay to the 16-bit ceiling (655.35s). The clip plays from start to finish
  once and rests on its last frame; the hold still uses the original clip
  length.
- **Kitty / Ghostty**: the Kitty graphics animation (`splash-kitty.json`) is
  the default and near-instant; the hold is frames × gap_ms.
- **Other terminals**: the colour ASCII `frames.json`.
- Knobs: `PENNY_SPLASH_GIF=0` (ASCII on iTerm2), `PENNY_SPLASH_KITTY=0`
  (disable Kitty animation), `PENNY_SPLASH_HOLD` (seconds / `auto` / `0`),
  `PENNY_SPLASH_VIDEO=0` or `penny-pax --no-splash` (skip).
- Hold: `auto` = clip length for ASCII/Kitty; for GIF = clip seconds +
  frames×0.05 + 0.5 s.

## Editing the launcher/docs

Edit `.pax/home-assets/pax/penny-pax-launch.py` and the tracked README in
Mahavishnu, keep the live `~/.local/bin/penny-pax-launch.py` in sync (or run
`uv run python scripts/publish_home_assets.py --publish` when no other session
has unpublished launcher edits). Run:

```sh
uv run pytest tests/unit/scripts_tests/test_pax_penny_pax_assets.py -k splash -q --no-cov
```

The live launcher is loaded at process start; restart `penny-pax` to see a
splash change. Commit the tracked changes (do not push without approval).
