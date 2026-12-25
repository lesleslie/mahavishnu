"""One content-free receipt per hook fire, spooled locally and shipped in batches.

Backlog item 15. The audit this serves has to say, per hook and per surface,
how often a hook fires and what happened when it did, and until this file
existed there was no instrument that could. Hooks fail silent by contract
("broken Kit must never break Claude Code"), and that contract has hidden two
known incidents: roughly 58 percent of capture fires lost to curl timeouts
before the fire-and-forget rewrite, and every capture 401ing silently for an
hour on 29 August 2026. Five of the twenty hooks wrote a per-fire log that
nothing aggregated; the other fifteen wrote nothing at all, so for them a hook
that never fired, one that fired and deliberately skipped, and one that fired
and could not reach Kit all arrived at the audit as the same silence.

**What a receipt holds.** The hook's registered name and a short hash of its
script, the surface, the lifecycle event, a hashed session, when the hook's
registration was last written, when it fired, when it finished, how long that
took, an outcome from the fixed taxonomy below, and for a gate whether it
allowed or blocked. That is the whole vocabulary. `build()` takes named scalars
and no payload, so there is no parameter through which a transcript, a prompt,
a file's contents, a key or a raw session id could arrive.

**The taxonomy.** Every fire ends in exactly one of these:

  success                the hook did its job (a gate that examined and allowed,
                         a capture whose upload was accepted)
  intentional_skip       the hook fired and chose not to act: a gate on a tool
                         it does not cover, a throttled Stop, an undersized
                         transcript, a disarmed gate
  missing_input          the hook needed something the host did not provide: a
                         transcript path that does not resolve, no session id
  invalid_payload        the host's JSON could not be read, or Kit refused the
                         upload as malformed (400, 413, 422)
  authentication_failed  Kit answered 401 or 403
  api_unreachable        Kit could not be reached at all
  api_error              Kit was reached and failed (5xx)
  timeout                Kit did not answer inside the hook's budget
  local_spooled          the hook could not deliver and kept its payload for a
                         later replay. Reserved: the first build spools no
                         transcript content, so no hook emits it yet, and the
                         plan says so.

`api_error` is the one value the plan's list did not carry, and it is here
because folding a 500 into `api_unreachable` sends an operator to check the
network when the api is up and failing, and folding it into `success` is the
silent success this item exists to kill.

**Spool first, ship later.** A hook fire writes one small file into a directory
only its owner can read (0700, files 0600) and returns; that costs one file
write and no network, so a receipt can never slow a tool call or hold a turn.
`ship()` posts what has accumulated to Kit in batches and deletes what Kit
acknowledged. Each receipt carries an id minted at fire time and Kit stores an
id at most once, so a batch re-sent because the emitter never saw the answer
lands as duplicates rather than as twice the traffic, and replaying the same
spool twice produces no second row. A ship is launched, detached, from a hook
fire when enough receipts are waiting or enough time has passed; it fails fast
and quietly when Kit is down, and the spool waits. Retention is bounded so a
Kit that is down for a month costs a bounded amount of disk: nothing older
than seven days is kept, and nothing over ten megabytes.

**Where the spool lives.** Under the owner's home. With no `HOME` there is
nowhere a per-user 0700 directory is allowed to be, and inventing one under the
working directory or a shared temp would put a receipt somewhere another
account could read it, so a hook with no home leaves no receipt. That is
privacy over coverage, and it is the rule for any synthetic environment too.
`KIT_HOOK_RECEIPTS=0` switches the instrument off; `KIT_HOOK_RECEIPTS_DIR`
moves the spool; `KIT_HOOK_RECEIPTS_SHIP=0` stops a fire launching a ship.

**Two homes, one file.** This module is the emitter for the repository hooks
in this directory and for the hooks an install carries: `build-app.sh` copies
this exact file into the app's bundled hook resources and the installer lays it
down beside `kit-capture.sh`, so an install and the operator's checkout speak
one receipt vocabulary. Writing a second inline emitter for the bundled side
would be exactly the drift this item exists to kill, so nothing here may take
a dependency on the repository being present.

Standard library only, like every sibling in this directory: the hooks run
under a bare `/usr/bin/python3` with no path into `api/`.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid

OUTCOMES = (
    "success",
    "intentional_skip",
    "missing_input",
    "invalid_payload",
    "authentication_failed",
    "api_unreachable",
    "api_error",
    "timeout",
    "local_spooled",
)
VERDICTS = ("allowed", "blocked")
#: The events whose hooks decide something, so a fire on one of them carries a
#: verdict and a fire on any other carries None. Read by `_lib.report`, which is
#: where a gate's exit code becomes allowed or blocked.
GATE_EVENTS = ("PreToolUse", "Stop")

SHIP_PATH = "/observability/hook-receipts"
SHIP_BATCH = 500
SHIP_TIMEOUT_S = 3.0
# A ship is launched from a fire when this many receipts are waiting, but never
# more often than SHIP_BACKLOG_EVERY_S while they wait, so a Kit that is down
# costs one fast failure every half minute rather than one per tool call.
SHIP_WHEN_PENDING = 25
SHIP_BACKLOG_EVERY_S = 30
SHIP_EVERY_S = 600

SPOOL_MAX_AGE_S = 7 * 24 * 3600
SPOOL_MAX_BYTES = 10 * 1024 * 1024
_MARKER = ".last-ship"

# A session hash is a grouping key, not an identifier to look anyone up by.
# Same shape as services/tool_use_ledger.hash_session on the api side.
_SESSION_HASH_CHARS = 32
_VERSION_CHARS = 12

# Where a surface's registration is written, for configured_at. More than one
# file per surface where more than one thing registers a hook there: the
# repository gates live in ~/.claude/settings.json, the bundled fleet hooks in
# each surface's own config file, and codex carries the notify capture in
# config.toml beside the hooks.json an install writes. All four hook-capable
# surfaces are here, because this emitter now ships inside an install as well
# as sitting in the checkout, and a receipt from a gemini hook saying nothing
# about its own registration would be this item's fault twice over.
_REGISTRATION = {
    "claude-code": (os.path.join(".claude", "settings.json"),),
    "codex": (os.path.join(".codex", "hooks.json"), os.path.join(".codex", "config.toml")),
    "gemini": (os.path.join(".gemini", "settings.json"),),
    "qwen": (os.path.join(".qwen", "settings.json"),),
    "pax": (),
}

_OFF = ("0", "false", "no", "off")


def enabled() -> bool:
    return os.environ.get("KIT_HOOK_RECEIPTS", "1").strip().lower() not in _OFF


def spool_dir() -> str | None:
    explicit = (os.environ.get("KIT_HOOK_RECEIPTS_DIR") or "").strip()
    if explicit:
        return explicit
    home = (os.environ.get("HOME") or "").strip()
    if not home:
        return None
    return os.path.join(home, ".config", "pydantic-ai-pax", "hooks", "state", "kit-hook-receipts")


def hash_session(session_id) -> str | None:
    key = str(session_id or "").strip()
    if not key:
        return None
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:_SESSION_HASH_CHARS]


def script_version(path) -> str | None:
    """A short hash of the script that fired, following the legacy symlink to
    the real file, so a receipt says which version of a gate it came from."""
    if not path:
        return None
    try:
        with open(os.path.realpath(str(path)), "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()[:_VERSION_CHARS]
    except OSError:
        return None


def configured_at(surface) -> str | None:
    """When this surface's registration was last written, or None.

    The newest of the files that register a hook on this surface, because the
    question is when this registration last changed and a stale second file
    must not answer for a fresh first one. None where the surface registers
    nowhere this emitter knows, or where no such file is on disk; None is the
    honest answer there and is not the same as a registration at epoch zero.
    """
    home = (os.environ.get("HOME") or "").strip()
    if not home:
        return None
    written = []
    for rel in _REGISTRATION.get(surface) or ():
        try:
            written.append(os.path.getmtime(os.path.join(home, rel)))
        except OSError:
            continue
    return _iso(max(written)) if written else None


def _iso(epoch: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(epoch)) + f".{int((epoch % 1) * 1000):03d}Z"


def _label(value, limit: int = 64) -> str:
    cleaned = "".join(ch for ch in str(value or "").strip() if ch.isalnum() or ch in "_.-")
    return cleaned[:limit] or "unknown"


def _event(value) -> str:
    cleaned = "".join(ch for ch in str(value or "").strip() if ch.isalnum() or ch in "_-")
    return cleaned[:32] or "unknown"


def build(
    hook,
    event,
    outcome,
    *,
    surface="claude-code",
    session_id=None,
    started=None,
    verdict=None,
    script=None,
    source="repository",
    now=None,
) -> dict:
    """The whole receipt, from named scalars. There is no argument here a
    caller could hang a payload on, which is the structural half of the
    promise that no content is stored."""
    ended = float(now if now is not None else time.time())
    fired = float(started) if started else ended
    if fired > ended:
        fired = ended
    if outcome not in OUTCOMES:
        outcome = "invalid_payload"
    if verdict not in VERDICTS:
        verdict = None
    surface_label = _label(surface, 32).lower()
    return {
        "receipt_id": uuid.uuid4().hex,
        "hook": _label(hook),
        "hook_version": script_version(script),
        "source": source if source in ("repository", "operator") else "repository",
        "surface": surface_label,
        "event": _event(event),
        "session_hash": hash_session(session_id),
        "configured_at": configured_at(surface_label),
        "fired_at": _iso(fired),
        "ended_at": _iso(ended),
        "duration_ms": max(0, int((ended - fired) * 1000)),
        "outcome": outcome,
        "verdict": verdict,
    }


def spool(hook, event, outcome, **kwargs) -> str | None:
    """Leave one receipt on disk and return its path, or None when there is
    nowhere allowed to leave it. Never raises: this is called on the way out
    of every hook, and a receipt that can raise there is a receipt that can
    cost a tool call its verdict."""
    try:
        if not enabled():
            return None
        directory = spool_dir()
        if not directory:
            return None
        os.makedirs(directory, mode=0o700, exist_ok=True)
        os.chmod(directory, 0o700)
        receipt = build(hook, event, outcome, **kwargs)
        # Named by the moment it was written, to the millisecond, so a
        # listing is the order the receipts were left in; fired_at is only
        # whole seconds where a shell hook read the clock.
        stamp = receipt["ended_at"].replace("-", "").replace(":", "").replace(".", "").rstrip("Z")
        name = f"{stamp}-{receipt['receipt_id']}.json"
        final = os.path.join(directory, name)
        tmp = os.path.join(directory, f".{name}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(receipt, fh, separators=(",", ":"))
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        os.replace(tmp, final)
        _maybe_ship(directory)
        return final
    except Exception:  # noqa: BLE001 - background_task: receipt write is best-effort and must never fail a hook
        return None


def _receipt_files(directory: str) -> list[str]:
    try:
        names = os.listdir(directory)
    except OSError:
        return []
    return sorted(n for n in names if n.endswith(".json") and not n.startswith("."))


def _touch(path: str) -> None:
    try:
        with open(path, "a", encoding="utf-8"):
            pass
        os.utime(path, None)
        os.chmod(path, 0o600)
    except OSError:
        pass


def _maybe_ship(directory: str) -> None:
    """Launch a detached ship when one is due. The marker is touched before
    the launch so a burst of fires launches one ship, not one each."""
    if os.environ.get("KIT_HOOK_RECEIPTS_SHIP", "1").strip().lower() in _OFF:
        return
    marker = os.path.join(directory, _MARKER)
    try:
        age = time.time() - os.path.getmtime(marker)
    except OSError:
        age = None
    pending = len(_receipt_files(directory))
    due = (
        age is None
        or age > SHIP_EVERY_S
        or (pending >= SHIP_WHEN_PENDING and age > SHIP_BACKLOG_EVERY_S)
    )
    if not due:
        return
    _touch(marker)
    with contextlib.suppress(OSError):
        subprocess.Popen(
            [sys.executable or "python3", os.path.abspath(__file__), "ship"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )


def classify_failure(exc) -> str:
    """The outcome an exception from urllib means. One reading, shared by the
    hooks that post to Kit themselves and by the shipper."""
    if isinstance(exc, urllib.error.HTTPError):
        return classify_http(exc.code)
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return "timeout"
    if isinstance(exc, urllib.error.URLError):
        reason = getattr(exc, "reason", None)
        if isinstance(reason, (socket.timeout, TimeoutError)):
            return "timeout"
        if "timed out" in str(reason or "").lower():
            return "timeout"
        return "api_unreachable"
    if isinstance(exc, OSError):
        return "api_unreachable"
    return "api_error"


def classify_http(status) -> str:
    """The outcome an HTTP status means, once the request got an answer."""
    try:
        code = int(status)
    except (TypeError, ValueError):
        return "api_unreachable"
    if 200 <= code < 300:
        return "success"
    if code in (401, 403):
        return "authentication_failed"
    if code in (400, 413, 422):
        return "invalid_payload"
    if code == 0:
        return "api_unreachable"
    return "api_error"


def classify_curl(exit_code, status) -> str:
    """The outcome a curl run means. Without --fail, curl exits 0 on any HTTP
    answer, so a non-zero exit is transport: 28 is its timeout, the rest mean
    Kit was never reached."""
    try:
        rc = int(exit_code)
    except (TypeError, ValueError):
        rc = 1
    if rc == 28:
        return "timeout"
    if rc != 0:
        return "api_unreachable"
    return classify_http(status)


def _kit_key() -> str | None:
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from _kit_key import host_key

        return host_key()
    except Exception:  # noqa: BLE001 - background_task: key lookup falls back to env var on any failure
        return (os.environ.get("KIT_API_KEY") or "").strip() or None


def retention(directory: str) -> int:
    """Drop what is too old, then what is too much, oldest first. Returns how
    many receipts were dropped. Bounded disk is the promise; a receipt dropped
    here was one Kit never acknowledged, and the rollup's coverage figures are
    where that loss shows."""
    dropped = 0
    now = time.time()
    entries = []
    for name in _receipt_files(directory):
        path = os.path.join(directory, name)
        try:
            st = os.stat(path)
        except OSError:
            continue
        if now - st.st_mtime > SPOOL_MAX_AGE_S:
            try:
                os.unlink(path)
                dropped += 1
            except OSError:
                pass
            continue
        entries.append((name, st.st_size))
    total = sum(size for _, size in entries)
    for name, size in entries:
        if total <= SPOOL_MAX_BYTES:
            break
        try:
            os.unlink(os.path.join(directory, name))
            dropped += 1
            total -= size
        except OSError:
            pass
    return dropped


def ship(base_url=None, key=None, timeout=SHIP_TIMEOUT_S) -> dict:
    """Post the spool to Kit and delete what it acknowledged.

    Stops at the first batch Kit did not take and leaves the rest for next
    time: a refused credential or an unreachable api does not fix itself by
    retrying inside one run, and the marker keeps the next attempt a while
    away. A receipt Kit rejected as malformed is deleted too; re-sending it
    will never help, and it is counted so the refusal is visible.
    """
    result = {"accepted": 0, "duplicates": 0, "rejected": 0, "dropped": 0, "kept": 0, "stopped": None}
    directory = spool_dir()
    if not directory or not os.path.isdir(directory):
        return result
    result["dropped"] = retention(directory)
    base = (base_url or os.environ.get("KIT_API_URL") or "http://localhost:8100").rstrip("/")
    key = key or _kit_key()
    files = _receipt_files(directory)
    for start in range(0, len(files), SHIP_BATCH):
        batch = files[start:start + SHIP_BATCH]
        receipts, names = [], []
        for name in batch:
            path = os.path.join(directory, name)
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    receipt = json.load(fh)
            except (OSError, ValueError):
                receipt = None
            if not isinstance(receipt, dict):
                try:
                    os.unlink(path)
                    result["dropped"] += 1
                except OSError:
                    pass
                continue
            receipts.append(receipt)
            names.append(name)
        if not receipts:
            continue
        body = json.dumps({"receipts": receipts}).encode("utf-8")
        req = urllib.request.Request(
            base + SHIP_PATH, data=body, method="POST",
            headers={"Content-Type": "application/json"},
        )
        if key:
            req.add_header("Authorization", f"Bearer {key}")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                answer = json.load(resp)
        except Exception as exc:  # noqa: BLE001 - every failure is an outcome
            result["stopped"] = classify_failure(exc)
            break
        if not isinstance(answer, dict):
            answer = {}
        for name in names:
            try:
                os.unlink(os.path.join(directory, name))
            except OSError:
                pass
        for field in ("accepted", "duplicates", "rejected"):
            try:
                result[field] += int(answer.get(field) or 0)
            except (TypeError, ValueError):
                pass
    result["kept"] = len(_receipt_files(directory))
    _touch(os.path.join(directory, _MARKER))
    return result


def _cli(argv: list[str]) -> int:
    """`spool` and `ship` for the shell hooks. Writes nothing to stdout on
    `spool`, because a hook's stdout is the host's to parse."""
    import argparse

    parser = argparse.ArgumentParser(prog="_receipt.py", add_help=True)
    sub = parser.add_subparsers(dest="command")
    sp = sub.add_parser("spool")
    sp.add_argument("--hook", required=True)
    sp.add_argument("--event", required=True)
    sp.add_argument("--outcome", default=None)
    sp.add_argument("--surface", default="claude-code")
    sp.add_argument("--session", default=None)
    sp.add_argument("--started", default=None)
    sp.add_argument("--verdict", default=None)
    sp.add_argument("--script", default=None)
    sp.add_argument("--curl-exit", default=None)
    sp.add_argument("--http-status", default=None)
    sh = sub.add_parser("ship")
    sh.add_argument("--url", default=None)
    sh.add_argument("--timeout", type=float, default=SHIP_TIMEOUT_S)
    cl = sub.add_parser("classify")
    cl.add_argument("--curl-exit", default=None)
    cl.add_argument("--http-status", default=None)
    args = parser.parse_args(argv)

    if args.command == "spool":
        outcome = args.outcome
        if not outcome and (args.curl_exit is not None or args.http_status is not None):
            outcome = classify_curl(args.curl_exit, args.http_status)
        started = None
        if args.started:
            try:
                started = float(args.started)
            except ValueError:
                started = None
        spool(
            args.hook, args.event, outcome or "invalid_payload",
            surface=args.surface, session_id=args.session, started=started,
            verdict=args.verdict, script=args.script,
        )
        return 0
    if args.command == "ship":
        print(json.dumps(ship(base_url=args.url, timeout=args.timeout)))
        return 0
    if args.command == "classify":
        print(classify_curl(args.curl_exit, args.http_status))
        return 0
    parser.print_help(sys.stderr)
    return 0


if __name__ == "__main__":
    # A receipt must never be the reason a hook fails, so every way out of
    # here is exit 0, including an argument this parser did not understand.
    with contextlib.suppress(SystemExit, Exception):
        _cli(sys.argv[1:])
    sys.exit(0)
