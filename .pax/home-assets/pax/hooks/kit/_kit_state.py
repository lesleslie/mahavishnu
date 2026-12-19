#!/usr/bin/env python3
"""Kit's hooks stand down when Kit is not running, and keep nothing while capture is paused.

Shared by the bundled hooks beside it (kit-capture.sh, kit-wake-gate.sh,
kit-onboard-inject.sh, kit-recall-first.sh) and by the repository's own hooks
(scripts/hooks/pretool__require_wake.py, sessionstart__load_kit_context.sh).
Not a hook itself. Standard library only: it runs on the host's
/usr/bin/python3, beside whatever tool is being captured.

Whether Kit is running (14 October 2026, Beta B's report: after quitting Kit
the session-start hook and the wake gate still pushed every session to wake
it). A TCP connect to the port in the hook's env file, with a short timeout.
Anything but a connection that answers is "not running": refused, timed out,
no route, no env file. A hook that cannot reach Kit stands down quickly and
says nothing, rather than block a session or ask for a wake no one can answer.

Whether capture is paused (13 and 14 October 2026, api/services/capture_pause.py):
the person's own switch. Two places say so:
  - capture-pauses.json beside the env file, which the Mac app writes. It
    carries the app's view of the switch ("paused") and any pause or resume
    set from the menu bar while Kit was quit ("events"), which the app hands
    to Kit when it starts and then clears. It is read first, so a pause set
    while Kit is quit is honoured at once.
  - GET /capture/pause with the hook's key, remembered for a few seconds
    beside the env file so a burst of hooks asks once.
Either saying paused is paused. While paused, or while the app still holds
pauses Kit has not been told about, the capture hook sends nothing, and the
other hooks stop pushing wake and stop sending prompts. Kit still answers
when it is asked.

The per-conversation opt-out ("kit: off", #nokit) this file used to carry was
retired on 14 October 2026: pausing capture is the one way to keep something
out.

Command line, for the shell hooks:
  _kit_state.py reachable <env-file>   exit 0 running, 1 not running
  _kit_state.py paused <env-file>      exit 0 paused, 1 capturing, 2 cannot tell
  _kit_state.py hold <env-file>        exit 0 when nothing may be sent now
"""
from __future__ import annotations

import json
import os
import socket
import sys
import time
from datetime import datetime, timezone
from urllib.parse import urlparse

#: How long a hook waits to learn whether Kit is up. A Kit on this machine
#: answers a connect in well under a millisecond; anything slower is treated
#: as not running, so a quit Kit never costs a session more than this.
CONNECT_TIMEOUT = 0.4
PAUSE_CACHE_SECONDS = 10
HOST_PAUSES = "capture-pauses.json"


def env_value(env_file: str, name: str) -> str:
    """One value from a hook env file, or ""."""
    try:
        with open(env_file) as f:
            for line in f:
                key, _, value = line.strip().partition("=")
                key = key.strip()
                if key.startswith("export "):
                    key = key[len("export "):].strip()
                if key == name:
                    return value.strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


def api_url(env_file: str) -> str:
    """KIT_API_URL from a hook env file, or ""."""
    return env_value(env_file, "KIT_API_URL")


def api_key(env_file: str) -> str:
    """KIT_API_KEY from a hook env file, or the key in the file it names as
    KIT_API_KEY_FILE (the operator's own machine, which keeps one host key
    rather than a copy per tool), or ""."""
    key = env_value(env_file, "KIT_API_KEY")
    if key:
        return key
    path = env_value(env_file, "KIT_API_KEY_FILE")
    try:
        with open(os.path.expanduser(path)) as f:
            return f.read().strip()
    except (OSError, ValueError):
        return ""


def kit_running(env_file: str, timeout: float = CONNECT_TIMEOUT) -> bool:
    """True only when Kit's api port answers. Refused, timed out, no route,
    no env file or no address: not running."""
    return kit_running_at(api_url(env_file) if env_file else "", timeout)


def kit_running_at(url: str, timeout: float = CONNECT_TIMEOUT) -> bool:
    """kit_running for a caller that knows the address itself (the
    repository's own hooks read KIT_API_URL)."""
    if not url:
        return False
    parsed = urlparse(url)
    host = parsed.hostname
    if not host:
        return False
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except (OSError, ValueError):
        return False


# ── Pauses the Mac app holds ────────────────────────────────────────────────

def host_pauses_path(env_file: str) -> str:
    return os.path.join(os.path.dirname(env_file), HOST_PAUSES) if env_file else ""


def host_pauses(env_file: str) -> dict:
    """The Mac app's capture-pauses.json, or {} when there is none."""
    path = host_pauses_path(env_file)
    if not path:
        return {}
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _aware(text):
    try:
        dt = datetime.fromisoformat(str(text).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def host_paused(env_file: str) -> bool:
    """Whether the Mac app says capture is paused: its last word on the
    switch, or the newest pause or resume set from the menu while Kit was quit."""
    data = host_pauses(env_file)
    events = [e for e in data.get("events") or [] if isinstance(e, dict) and _aware(e.get("at"))]
    if events:
        newest = max(events, key=lambda e: _aware(e.get("at")))
        return bool(newest.get("paused"))
    return bool(data.get("paused"))


def host_unsynced(env_file: str) -> bool:
    """Whether the app holds pauses or resumes Kit has not been told about yet.
    Until it has, a transcript could straddle a pause Kit cannot see."""
    return bool(host_pauses(env_file).get("events"))


# ── The api's switch ────────────────────────────────────────────────────────

def api_paused(env_file: str, timeout: float = 0.6):
    """True while the api says capture is paused, False when it says it is
    on, None when it cannot be asked."""
    if not env_file:
        return None
    return api_paused_at(api_url(env_file), api_key(env_file),
                         os.path.join(os.path.dirname(env_file), "capture-pause.json"), timeout)


def api_paused_at(url: str, key: str, cache: str = "", timeout: float = 0.6):
    """api_paused for a caller that knows the address and key itself."""
    try:
        if cache and time.time() - os.path.getmtime(cache) < PAUSE_CACHE_SECONDS:
            with open(cache) as f:
                return bool(json.load(f)["paused"])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    if not url:
        return None
    import urllib.request
    req = urllib.request.Request(url.rstrip("/") + "/capture/pause",
                                 headers={"Authorization": "Bearer " + key} if key else {})
    import urllib.error
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            paused = bool(json.loads(resp.read(4096)).get("paused"))
    except urllib.error.HTTPError:
        # Kit answered, without the switch (an older Kit) or without letting
        # this key ask: it is running, and nothing says capture is paused.
        return False
    except Exception:
        return None
    if cache:
        try:
            with open(cache, "w") as f:
                json.dump({"paused": paused}, f)
        except OSError:
            pass
    return paused


def capture_paused(env_file: str):
    """True while capture is paused by either account, False when both say
    it is on, None when the app says nothing and the api cannot be asked."""
    if host_paused(env_file):
        return True
    return api_paused(env_file)


def hold_captures(env_file: str) -> bool:
    """Whether the capture hook must send nothing now: paused on the Mac, or
    pauses set while Kit was quit that Kit has not been told about."""
    return host_paused(env_file) or host_unsynced(env_file)


def main(argv) -> int:
    if len(argv) < 2:
        return 2
    cmd, args = argv[1], argv[2:]
    env_file = args[0] if args else ""
    if cmd == "reachable":
        return 0 if kit_running(env_file) else 1
    if cmd == "paused":
        state = capture_paused(env_file)
        return 0 if state else (1 if state is False else 2)
    if cmd == "hold":
        return 0 if hold_captures(env_file) else 1
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
