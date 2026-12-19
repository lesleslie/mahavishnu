#!/bin/bash
# Kit personal, session-start onboarding inject (tester edition).
#
# Printed to stdout at a coding agent's SessionStart so the model reliably
# wakes Kit first, even when the static guidance file is long or skimmed.
# This is the deterministic version of the guidance block: the guidance
# block is soft (the model may or may not read it); this fires every session.
#
# Self-contained and offline: the rich payload (identity, soul, handoff,
# recall) comes from the wake MCP tool itself; this only nudges the
# model to call it. The output JSON shape is the one all four hook-capable
# CLIs accept (Claude Code, Codex, Gemini, Qwen); Cursor gets its own.
#
# Usage:  kit-onboard-inject.sh <mcp-server-name> [display-name] [env-file]
#         (reads the host's hook JSON on stdin, when there is one)
#
# display-name is the instance's chosen name, whatever the operator picked.
# Without it the injected prose said "Kit" no matter what they named their
# instance, so a renamed Kit kept being told to wake up "Kit" (2026-07-10).
#
# Kit not running (12 and 14 October 2026, Beta B's reports). With Kit quit,
# every session was still told to wake it, and each called wake one to three
# times into a closed port. The hook first checks that Kit is running, with a
# short timeout; anything but an answer (refused, timed out, no env file) is
# not running, and the session is told so and not to call it.
#
# Capture paused (13 October 2026, api/services/capture_pause.py), by the api
# or by the Mac app while Kit was quit: the session is told nothing from it is
# kept and not to wake Kit; Kit's tools still answer when the person asks.
#
# The program is passed with -c, not on stdin: stdin is the hook's JSON.

SERVER="${1:-Kit}"
DISPLAY="${2:-$SERVER}"
ENV_FILE="${3:-}"
HOOKS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY=/usr/bin/python3

read -r -d '' PROG <<'PYEOF' || true
import json, os, select, sys
server, display, env_file, hooks_dir = sys.argv[1:5]
event = {}
try:
    if not sys.stdin.isatty() and select.select([sys.stdin], [], [], 0.2)[0]:
        event = json.loads(sys.stdin.read(65537) or "{}")
except Exception:
    event = {}
running, paused = False, None
try:
    sys.path.insert(0, hooks_dir)
    import _kit_state
    if _kit_state.host_paused(env_file):
        paused = True
    else:
        running = _kit_state.kit_running(env_file)
        if running:
            paused = _kit_state.capture_paused(env_file)
            # A port that is open on an api that does not answer in time is
            # a Kit that is not running, as far as this session can tell.
            running = paused is not None
except Exception:
    pass
if paused:
    context = (
        f"Capture is paused in {display}, so nothing from this session is kept. "
        f"Don't call wake. If the person asks {display} something, its tools still answer."
    )
elif not running:
    context = (
        f"{display} isn't running right now. If it comes back during this "
        "session, call its wake tool then."
    )
else:
    # One sentence for the wake (Beta B, 11 October 2026). "Recall before your
    # own tools" is said once, by the MCP server's own instructions, which
    # every host reads before the first message, and on Claude Code the
    # per-prompt recall hook does the recalling.
    context = (
        f'{display} is connected as the "{server}" MCP server. Call its wake tool '
        "before anything else this session."
    )
# Cursor (22 November 2026) reads its own shape, {"additional_context": ...},
# and says it is Cursor by sending cursor_version with every hook. The other
# four hosts send no such field and get the shape they have always had.
if isinstance(event, dict) and event.get("cursor_version"):
    print(json.dumps({"additional_context": context}))
else:
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": context,
        }
    }))
PYEOF
exec "$PY" -c "$PROG" "$SERVER" "$DISPLAY" "$ENV_FILE" "$HOOKS_DIR"
