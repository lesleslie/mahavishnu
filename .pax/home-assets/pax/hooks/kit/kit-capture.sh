#!/bin/bash
# Kit personal, universal capture hook (tester edition).
#
# Generalises the two proven dev-rig capture scripts (Codex notify +
# Claude PreCompact) into one. A coding agent's lifecycle hook hands this
# script its event JSON on stdin; the script finds the on-disk transcript
# and POSTs it to the local Kit at /chat/sessions/import, so a conversation
# is saved the moment a turn ends or context is about to compact, not just
# on the hourly sweep. The server dedups by external_id, and once it holds the
# start of a session only the new lines are sent, so firing on every turn is cheap.
#
# Usage (from a hook command):
#   kit-capture.sh <surface> <env-file>
#     <surface>  : claude-code | codex | gemini | qwen | cursor | pax
#     <env-file> : file defining KIT_API_URL and KIT_API_KEY
#
# Self-contained: no repo dependency, talks only to the local endpoint.
# Fire-and-forget and fail-silent: a broken or absent Kit must NEVER break
# the host agent.
#
# Receipts (backlog item 15). Fail-silent used to mean this script had one
# claim and it was its own exit code: it returned 0 on a missing transcript,
# on an absent file, on an undersized one, and it threw the upload's answer
# away, so a 401 and a capture read identically. Both incidents the receipt
# ledger exists for were exactly that, captures that exited cleanly and
# stored nothing. Every path out of here now leaves one content-free receipt
# saying which thing happened, and the upload writes its own from inside the
# background block with the real curl exit and HTTP status. The emitter is
# _receipt.py beside this script, the same file the repository hooks run, so
# there is one receipt vocabulary rather than two. An install without it (an
# older app build) still captures exactly as it did before.

set -u
STARTED="$(date +%s)"
HOOKS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HOOK_NAME="$(basename "${BASH_SOURCE[0]}")"
RECEIPT="$HOOKS_DIR/_receipt.py"
SURFACE="${1:-}"
ENV_FILE="${2:-}"
# No surface means no receipt: this hook is registered per surface and a
# receipt that could not say which one fired would be noise in the rollup.
[ -z "$SURFACE" ] && exit 0
# shellcheck disable=SC1090
[ -n "$ENV_FILE" ] && [ -f "$ENV_FILE" ] && . "$ENV_FILE"
KIT_API_URL="${KIT_API_URL:-http://127.0.0.1:8111}"
KIT_API_KEY="${KIT_API_KEY:-}"
# Exported before the first receipt rather than just before the upload: the
# emitter launches its own detached shipper, and that shipper reaches Kit on
# these two and on nothing else.
export KIT_API_URL KIT_API_KEY
PY=/usr/bin/python3

SESSION_ID=""
EVENT=""

receipt() {
  [ -f "$RECEIPT" ] || return 0
  "$PY" "$RECEIPT" spool --hook "$HOOK_NAME" --event "${EVENT:-unknown}" \
    --outcome "$1" --surface "$SURFACE" --session "$SESSION_ID" \
    --started "$STARTED" --script "${BASH_SOURCE[0]}" >/dev/null 2>&1 || true
}

INPUT="$(cat)"

field() {
  printf '%s' "$INPUT" | "$PY" -c 'import json,sys
try:
    d=json.load(sys.stdin)
except Exception:
    d={}
print(d.get(sys.argv[1],"") or "")' "$1" 2>/dev/null
}

# A payload that is not JSON is the host's problem and a different one from a
# transcript that is missing; the receipt says which.
if ! printf '%s' "$INPUT" | "$PY" -c 'import json,sys; json.load(sys.stdin)' 2>/dev/null; then
  receipt invalid_payload
  exit 0
fi

TRANSCRIPT="$(field transcript_path)"
SESSION_ID="$(field session_id)"
[ -z "$SESSION_ID" ] && SESSION_ID="$(field thread-id)"
[ -z "$SESSION_ID" ] && SESSION_ID="$(field thread_id)"
CWD="$(field cwd)"
# Claude-Code-style hosts name the event; the others do not, and "unknown" is
# the honest answer rather than a guess from the surface.
EVENT="$(field hook_event_name)"

# A session Kit runs as an instrument: the product gym's judge sets
# KIT_CAPTURE=off, and this hook runs as its child, so it inherits it. The
# repository's hook has read this since 31 October 2026; this one did not, so a
# Mac install went on keeping the judge's sessions.
if [ "${KIT_CAPTURE:-}" = "off" ]; then
  receipt intentional_skip
  exit 0
fi

# Codex hooks do not always hand a transcript_path; its rollout JSONL is found
# by session/thread id under ~/.codex/sessions, the same lookup the notify hook
# uses. Other surfaces always carry transcript_path.
if [ -z "$TRANSCRIPT" ] && [ "$SURFACE" = "codex" ] && [ -n "$SESSION_ID" ]; then
  TRANSCRIPT="$(ls -t "$HOME"/.codex/sessions/*/*/*/rollout-*"$SESSION_ID".jsonl 2>/dev/null | head -1)"
fi

# Cursor hands transcript_path on stdin and in CURSOR_TRANSCRIPT_PATH (null
# when the person turned transcripts off). Its session is named after the
# transcript file, lowercased, which is how the hourly sweep names it
# (derivedExternalID), so a hook fire and the sweep add to one session.
if [ "$SURFACE" = "cursor" ]; then
  [ -z "$TRANSCRIPT" ] && TRANSCRIPT="${CURSOR_TRANSCRIPT_PATH:-}"
  [ -n "$TRANSCRIPT" ] && SESSION_ID="$(basename "$TRANSCRIPT" .jsonl | tr '[:upper:]' '[:lower:]')"
fi

if [ -z "$TRANSCRIPT" ] || [ ! -f "$TRANSCRIPT" ]; then
  receipt missing_input
  exit 0
fi
[ -z "$SESSION_ID" ] && SESSION_ID="$(basename "$TRANSCRIPT" .jsonl)"

# Pause capture (api/services/capture_pause.py). A pause Kit knows about is
# decided there: the transcript is sent, and the api drops every line said
# while capture was paused (api/services/capture_gate.py), so a session that
# straddles a pause keeps what came before and after it. A pause set on the
# Mac while Kit was quit, which Kit has not been told about yet, is decided
# here: nothing is sent until the app has handed it over (_kit_state.py), and
# the hourly sweep sends the session afterwards with the pause in place.
STATE="$HOOKS_DIR/_kit_state.py"
if [ -f "$STATE" ] && [ -n "$ENV_FILE" ] && "$PY" "$STATE" hold "$ENV_FILE" >/dev/null 2>&1; then
  receipt intentional_skip
  exit 0
fi

# What happened, on every turn end and session end (item 140): one small row
# saying the turn ended, with the last lines of the reply, so wake can tell a
# session that is still working from one waiting on the operator. After the
# pause check, so nothing is sent while paused; ahead of the capture,
# backgrounded, three seconds at most, and no model call.
case "$EVENT" in
  Stop) EVENT_KIND=turn_ended ;;
  SessionEnd) EVENT_KIND=session_ended ;;
  *) EVENT_KIND="" ;;
esac
if [ -n "$EVENT_KIND" ] && [ -n "$SESSION_ID" ]; then
  EVENT_PROJECT=""
  if [ -n "$CWD" ]; then
    EVENT_PROJECT="$(basename "$(cd "$CWD" 2>/dev/null && git rev-parse --show-toplevel 2>/dev/null)" 2>/dev/null)"
  fi
  nohup "$PY" -c "$(cat <<'PYEOF'
import json, os, sys, urllib.request
path, sid, kind, surface, project = sys.argv[1:6]
said, model = "", None
if kind == "turn_ended" and surface in ("claude-code", "pax"):
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 262144))
            lines = f.read().decode("utf-8", "replace").splitlines()
        for line in reversed(lines):
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("type") != "assistant":
                continue
            model = model or (row.get("message") or {}).get("model")
            parts = (row.get("message") or {}).get("content") or []
            words = "\n".join(p.get("text", "") for p in parts if isinstance(p, dict) and p.get("type") == "text").strip()
            if words:
                # The end holds any question; a cut front opens with an
                # ellipsis at a line or word break (store.reply_end).
                said = words
                if len(words) > 600:
                    said = words[-599:]
                    said = said.split("\n", 1)[1] if "\n" in said else said.split(" ", 1)[-1]
                    said = "\u2026" + said.lstrip()
                break
    except Exception:
        said = ""
event = {"session_id": sid, "kind": kind, "text": said or None,
         "surface": surface, "project": project or None}
# The model that ended the turn, and whether this is a worker (item 140, part 2).
if isinstance(model, str) and model and not model.startswith("<"):
    event["model"] = model[:80]
worktree, here = os.environ.get("KIT_RUN_WORKTREE") or "", sys.argv[6] if len(sys.argv) > 6 else ""
if worktree and here and os.path.realpath(here).startswith(os.path.realpath(worktree)):
    event["role"] = "worker"
body = json.dumps(event).encode()
request = urllib.request.Request(os.environ.get("KIT_API_URL", "") + "/kit-config/session-events",
                                 data=body, headers={"Content-Type": "application/json"})
if os.environ.get("KIT_API_KEY"):
    request.add_header("Authorization", "Bearer " + os.environ["KIT_API_KEY"])
try:
    urllib.request.urlopen(request, timeout=3).read()
except Exception:
    pass
PYEOF
)" "$TRANSCRIPT" "$SESSION_ID" "$EVENT_KIND" "$SURFACE" "$EVENT_PROJECT" "$CWD" </dev/null >/dev/null 2>&1 &
  disown 2>/dev/null || true
fi

# Skip trivially small transcripts (almost certainly empty / noise).
SIZE="$(wc -c < "$TRANSCRIPT" 2>/dev/null | tr -d ' ')"
[ -z "$SIZE" ] && SIZE=0
if [ "$SIZE" -lt 300 ]; then
  receipt intentional_skip
  exit 0
fi

PROJECT=""
if [ -n "$CWD" ]; then
  GIT_ROOT="$(cd "$CWD" 2>/dev/null && git rev-parse --show-toplevel 2>/dev/null)"
  [ -n "$GIT_ROOT" ] && PROJECT="$(basename "$GIT_ROOT")"
fi

# What to send. A Claude Code session's file only grows, so once Kit holds the
# start of it, only the new whole lines go: a long session sent whole after
# every turn took the server to several times its resting memory each time
# (2 November 2026). The file is checked against what Kit says it read, by hash,
# and anything off sends the whole file, which is always right. Kept in a
# variable because the detached block below needs it again if Kit answers 409.
export KIT_PAYLOAD_PY="$(cat <<'PYEOF'
import hashlib, json, os, sys
import urllib.parse, urllib.request
from datetime import datetime, timezone
path, surface, sid, project, out, want = sys.argv[1:7]
BLOCK = 1024 * 1024
# When the file was made and last written: the times a transcript with no
# times of its own is judged by, so one that overlaps a pause is left out.
def stamp(seconds):
    return datetime.fromtimestamp(seconds, tz=timezone.utc).isoformat() if seconds else None
try:
    st = os.stat(path)
    born, modified = stamp(getattr(st, "st_birthtime", 0) or st.st_ctime), stamp(st.st_mtime)
except OSError:
    born = modified = None
def cursor():
    query = urllib.parse.urlencode({"surface": surface, "external_id": sid})
    request = urllib.request.Request(os.environ["KIT_API_URL"] + "/chat/sessions/import/cursor?" + query)
    if os.environ.get("KIT_API_KEY"):
        request.add_header("Authorization", "Bearer " + os.environ["KIT_API_KEY"])
    try:
        with urllib.request.urlopen(request, timeout=3) as answer:
            found = json.load(answer)
        return int(found["bytes"]), str(found["sha256"])
    except Exception:
        return None
def tail_payload():
    held = cursor() if want == "auto" and surface in ("claude-code", "pax") else None
    if held is None:
        return None
    digest, left = hashlib.sha256(), held[0]
    with open(path, "rb") as f:
        while left > 0:
            block = f.read(min(BLOCK, left))
            if not block:
                return None  # shorter than what Kit read: rewritten
            digest.update(block)
            left -= len(block)
        if digest.hexdigest() != held[1]:
            return None
        rest = f.read()
    rest = rest[:rest.rfind(b"\n") + 1]  # whole lines; a part line waits for the next fire
    if not rest:
        return {}
    digest.update(rest)
    return {
        "surface": surface,
        "external_id": sid,
        "tail": rest.decode("utf-8", "replace"),
        "base_bytes": held[0],
        "base_sha256": held[1],
        "file_bytes": held[0] + len(rest),
        "file_sha256": digest.hexdigest(),
        "last_message_at": modified,
    }
def whole_payload():
    try:
        with open(path, "rb") as f:
            data = f.read()
    except Exception:
        data = b""
    payload = {
        "surface": surface,
        "external_id": sid,
        "transcript": data.decode("utf-8", "replace"),
        "scope": "work",
        "project": project or None,
        "started_at": born,
        "last_message_at": modified,
    }
    # Only a file that ends on a whole line can be carried on from.
    if data.endswith(b"\n"):
        payload.update(file_bytes=len(data), file_sha256=hashlib.sha256(data).hexdigest())
    return payload
try:
    payload = tail_payload()
except Exception:
    payload = None
if payload == {}:
    print("nothing")
    sys.exit(0)
mode = "tail" if payload else "whole"
with open(out, "w") as f:
    json.dump(payload or whole_payload(), f)
print(mode)
PYEOF
)"
PAYLOAD="$(mktemp "${TMPDIR:-/tmp}/kit-capture.XXXXXXXX")"
MODE="$("$PY" -c "$KIT_PAYLOAD_PY" "$TRANSCRIPT" "$SURFACE" "$SESSION_ID" "$PROJECT" "$PAYLOAD" auto 2>/dev/null)"
if [ "$MODE" = "nothing" ]; then
  rm -f "$PAYLOAD"
  receipt intentional_skip
  exit 0
fi

# Fire-and-forget: the host agent never waits on Kit. Pass values through the
# environment so a token with shell metacharacters can never break the command,
# and so the receipt's own arguments carry the same protection.
export KIT_PAYLOAD="$PAYLOAD" KIT_CAPTURE_MODE="$MODE" KIT_PY="$PY" \
       KIT_CAPTURE_TRANSCRIPT="$TRANSCRIPT" KIT_CAPTURE_PROJECT="$PROJECT" \
       KIT_CAPTURE_RECEIPT="$RECEIPT" \
       KIT_CAPTURE_HOOK="$HOOK_NAME" KIT_CAPTURE_EVENT="${EVENT:-unknown}" \
       KIT_CAPTURE_SURFACE="$SURFACE" KIT_CAPTURE_SESSION="$SESSION_ID" \
       KIT_CAPTURE_STARTED="$STARTED" KIT_CAPTURE_SCRIPT="${BASH_SOURCE[0]}" \
       KIT_CAPTURE_NOTICE_DIR="$([ -n "$ENV_FILE" ] && dirname "$ENV_FILE")"
nohup bash -c '
  HDR=()
  [ -n "$KIT_API_KEY" ] && HDR=(-H "Authorization: Bearer $KIT_API_KEY")
  # The status and the exit code are the receipt outcome. Without --fail curl
  # exits 0 on any HTTP answer, so both are needed: the exit says whether Kit
  # was reached, the status says what it said.
  BODY="$KIT_PAYLOAD.answer"
  ROUTE="/chat/sessions/import"
  [ "$KIT_CAPTURE_MODE" = "tail" ] && ROUTE="/chat/sessions/import/tail"
  STATUS=$(curl -sS -o "$BODY" -w "%{http_code}" -X POST "$KIT_API_URL$ROUTE" \
       -H "Content-Type: application/json" "${HDR[@]}" \
       --max-time 180 --data @"$KIT_PAYLOAD" 2>/dev/null); CURL_RC=$?
  # 409: Kit stored nothing and cannot take just the new part this time.
  if [ "$KIT_CAPTURE_MODE" = "tail" ] && [ "$STATUS" = "409" ]; then
    "$KIT_PY" -c "$KIT_PAYLOAD_PY" "$KIT_CAPTURE_TRANSCRIPT" "$KIT_CAPTURE_SURFACE" "$KIT_CAPTURE_SESSION" \
       "$KIT_CAPTURE_PROJECT" "$KIT_PAYLOAD" whole >/dev/null 2>&1
    STATUS=$(curl -sS -o "$BODY" -w "%{http_code}" -X POST "$KIT_API_URL/chat/sessions/import" \
         -H "Content-Type: application/json" "${HDR[@]}" \
         --max-time 180 --data @"$KIT_PAYLOAD" 2>/dev/null); CURL_RC=$?
  fi
  rm -f "$KIT_PAYLOAD"
  # The receipt Kit hands back says how many lines the pause kept out: a count
  # and nothing else. It is left beside the env file for the next prompt hook
  # to say once, and again only if the count changes.
  if [ -n "$KIT_CAPTURE_NOTICE_DIR" ] && [ -f "$BODY" ]; then
    /usr/bin/python3 - "$BODY" "$KIT_CAPTURE_NOTICE_DIR" "$KIT_CAPTURE_SURFACE" "$KIT_CAPTURE_SESSION" <<'"'"'NOTICE'"'"' >/dev/null 2>&1
import json, os, re, sys
body, folder, surface, sid = sys.argv[1:5]
try:
    with open(body) as f:
        n = int(json.load(f).get("paused_dropped") or 0)
except Exception:
    n = 0
safe = re.sub(r"[^A-Za-z0-9_.-]", "_", sid)[:80]
seen = os.path.join(folder, "pause-held-" + safe + ".count")
try:
    with open(seen) as f:
        before = int(f.read().strip() or 0)
except Exception:
    before = 0
if n > 0 and n != before:
    with open(seen, "w") as f:
        f.write(str(n))
    with open(os.path.join(folder, "pause-held-" + surface + ".notice"), "w") as f:
        f.write(str(n))
NOTICE
  fi
  rm -f "$BODY"
  if [ -f "$KIT_CAPTURE_RECEIPT" ]; then
    /usr/bin/python3 "$KIT_CAPTURE_RECEIPT" spool --hook "$KIT_CAPTURE_HOOK" \
      --event "$KIT_CAPTURE_EVENT" --surface "$KIT_CAPTURE_SURFACE" \
      --session "$KIT_CAPTURE_SESSION" --started "$KIT_CAPTURE_STARTED" \
      --script "$KIT_CAPTURE_SCRIPT" --curl-exit "$CURL_RC" \
      --http-status "$STATUS" >/dev/null 2>&1
  fi
  exit 0
' >/dev/null 2>&1 &
disown 2>/dev/null || true
exit 0
