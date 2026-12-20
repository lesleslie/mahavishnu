#!/bin/bash
# Kit personal, the wake gate: no wake, no tools.
#
# Wired as a PreToolUse hook on Claude Code by the Kit Personal app. Every Kit
# session is supposed to start by calling `wake`; the identity, latest handoff
# and recall it returns are why a session makes better decisions than a cold
# model. The session-start inject asks for it; this makes it certain.
#
# The first call to the MCP server's `wake` (whatever the server is named, and
# however the host spells the tool: mcp__Kit__wake on Claude Code, user-Kit/wake
# on Cursor) writes a stamp for the session id the host hands every hook; until then
# only `wake` itself and `ToolSearch` (which loads a deferred tool's schema)
# may run, and every other tool is refused with a message that says what to
# do. Subagents share the parent's session id, so a woken parent covers them.
#
# Fails open on anything it cannot read: a broken hook must never brick a
# session. KIT_WAKE_GATE=0 in the environment disarms it.
#
# A window that cannot wake (19 December 2026, a beta tester's report: Claude in
# VS Code with no working Kit server, every tool refused for good, another
# server's too): refused twice and still not woken ten seconds after the first
# refusal, a session is taken to have no Kit and the gate steps aside for the
# rest of it. The second refusal says so, so the person learns Kit is not
# connected there. _kit_state.wake_refusal holds the rule and its reasons, for
# this gate and the repository's own (scripts/hooks/pretool__require_wake.py).
#
# Kit not running (12 and 14 October 2026, Beta B's reports, where a quit Kit
# had every session calling wake one to three times, each failing): the gate
# stands down, quickly and silently. Not running is anything but a connection
# that answers within a moment, a timeout included (_kit_state.py). The env
# file is where the hook learns Kit's address; without one it cannot tell, and
# stands down too. The app rewrites an entry written without it on launch.
#
# And while the person has paused capture (13 October 2026,
# api/services/capture_pause.py): Kit keeps nothing, and a session that is not
# being remembered is not pushed to wake. Kit still answers if asked.
#
# The recall gate (Beta R's reports, 18 October 2026, built from the gate he
# ran on his own Mac): once woken, a prompt that kit-recall-first.sh marked
# "recall owed" (it points back in time or names someone Kit knows, under the
# "always" mode) holds back the first tool call that is not Kit's own, once,
# with the reason, until a recall, remember or trace runs. Once per prompt is
# the safety: a wrong trigger costs one recall and can never trap a session.
# A subagent's call is left alone, and so is everything while Kit is paused
# or not running. A Cockpit copy's inner call reaches this hook as Kit's own
# tool, so it clears the mark like a direct one. KIT_RECALL_GATE=0 disarms it.
#
# Usage: kit-wake-gate.sh [env-file]   (reads the hook JSON on stdin)
#
# The program is passed with -c, not on stdin: stdin is the hook's JSON, and a
# heredoc into `python3 -` would replace it and the gate would never see the
# tool name.
PY=/usr/bin/python3
HOOKS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROG=$(cat <<'PYEOF'
import json, os, re, sys, time
hooks_dir = sys.argv[1] if len(sys.argv) > 1 else ""
env_file = sys.argv[2] if len(sys.argv) > 2 else ""
if os.environ.get("KIT_WAKE_GATE", "1").strip().lower() in ("0", "false", "no", "off"):
    sys.exit(0)
try:
    data = json.load(sys.stdin)
except Exception:
    sys.exit(0)
tool = str(data.get("tool_name") or data.get("tool") or "").strip()
# Claude Code hands session_id; Cursor hands conversation_id.
sid = str(data.get("session_id") or data.get("conversation_id") or "").strip()
if not tool or not sid:
    sys.exit(0)
stamp_dir = os.path.join(os.path.expanduser("~"), ".config", "pydantic-ai-pax", "hooks", "state", "kit-wake-stamps")
stamp = os.path.join(stamp_dir, re.sub(r"[^A-Za-z0-9._-]", "_", sid)[:200])
# mcp__Kit__wake (Claude Code), user-Kit/wake or "MCP: user-Kit/wake" (Cursor),
# Kit:wake (Codex): the tool is the last segment, whatever the host put first.
name = tool[4:].strip() if tool.lower().startswith("mcp:") else tool
bare = re.split(r"__|/|:", name)[-1] or name
is_mcp = tool.startswith("mcp__") or "/" in tool or ":" in tool
if is_mcp and bare in ("wake", "kit_onboard"):
    try:
        sys.path.insert(0, hooks_dir)
        import _kit_state
        _kit_state.forget_wake_refusal(sid)
    except Exception:
        pass
    try:
        os.makedirs(stamp_dir, exist_ok=True)
        with open(stamp, "w") as f:
            f.write(f"{int(time.time())} {tool}\n")
        cutoff = time.time() - 14 * 24 * 3600
        for name in os.listdir(stamp_dir):
            path = os.path.join(stamp_dir, name)
            if os.path.getmtime(path) < cutoff:
                os.remove(path)
    except OSError:
        pass
    sys.exit(0)
# Schema loaders pass on every host: ToolSearch (Claude Code), GetDynamicTools
# (Cursor). Cursor's catalog can list only mcp_auth for Kit even after auth, so
# the message below must not promise a loader will surface wake's schema.
if tool in ("ToolSearch", "GetDynamicTools"):
    sys.exit(0)


def kit_answers():
    """Running and capturing. Anything else, or cannot tell, stands down."""
    try:
        sys.path.insert(0, hooks_dir)
        import _kit_state
        # Paused, or a Kit whose port is open but whose api does not answer in
        # time (hung, still starting): either way Kit cannot be had.
        return bool(_kit_state.kit_running(env_file)) and _kit_state.capture_paused(env_file) is False
    except Exception:
        return False  # cannot tell: never block a session on it


def recall_gate():
    if os.environ.get("KIT_RECALL_GATE", "1").strip().lower() in ("0", "false", "no", "off"):
        return
    if data.get("agent_id"):
        return
    owed = os.path.join(os.path.expanduser("~"), ".config", "pydantic-ai-pax", "hooks", "state", "kit-recall-owed",
                        re.sub(r"[^A-Za-z0-9._-]", "_", sid)[:200])
    try:
        with open(owed) as f:
            mark = json.load(f)
    except Exception:
        return
    if is_mcp and bare in ("recall", "remember", "trace"):
        try:
            os.remove(owed)
        except OSError:
            pass
        return
    # A host may put its own prefix before the name (user-Kit, claude_ai_Kit),
    # so the name may follow a dash or an underscore, but "toolkit" is not Kit.
    # Kit's own tools pass, under whatever name the host gave its server
    # (mcp__Kit__, user-Kit/, Kit:), and Cockpit's copies of them.
    segs = re.split(r"__|/|:", name)
    server_seg = (segs[-2] if len(segs) > 1 else "").lower()
    kit = str(mark.get("server") or "kit").lower()
    if is_mcp and ((server_seg == kit or server_seg.endswith(("-" + kit, "_" + kit))) or server_seg == "cockpit"):
        return
    if mark.get("refused") or not kit_answers():
        return
    mark["refused"] = True
    try:
        with open(owed, "w") as f:
            json.dump(mark, f)
    except OSError:
        return  # a refusal that cannot be recorded could repeat: let it through
    query = str(mark.get("query") or "").replace('"', "'")
    sys.stderr.write(
        f"This prompt is about past work, people or decisions ({mark.get('why') or 'Kit marked it'}): "
        f"call recall on the \"{mark.get('server') or 'Kit'}\" MCP server before anything else"
        + (f' (suggested query: "{query}")' if query else "")
        + ", then carry on. Only this one call is held back.\n"
    )
    sys.exit(2)


if os.path.exists(stamp):
    recall_gate()
    sys.exit(0)
if not kit_answers():
    sys.exit(0)
try:
    import _kit_state
    verdict = _kit_state.wake_refusal(sid)
    again = _kit_state.STILL_NOT_WOKEN if verdict == "again" else ""
except Exception:
    verdict, again = "aside", ""  # cannot count refusals: never trap the session
if verdict == "aside":
    sys.exit(0)
# How to call wake says what the server says (13 October 2026, Beta B's
# report): the gate read "with no arguments" while the wake result says to
# reuse its kit_session_id on later wakes. A host can start a new session id
# for a chat that already holds one (a resume), so the gate names both cases.
sys.stderr.write(
    "Kit has not woken in this session. Call `wake` first. If this conversation "
    "already holds a kit_session_id from an earlier wake, pass it; otherwise call "
    "wake without one. If your host has not listed it (Cursor may show only "
    "mcp_auth), call it by name anyway: the tool exists even when its schema is "
    "not advertised. wake returns who Kit is, the current context, and the "
    "contract that names the moment for every other tool." + again + "\n"
)
sys.exit(2)
PYEOF
)
exec "$PY" -c "$PROG" "$HOOKS_DIR" "${1:-}"
