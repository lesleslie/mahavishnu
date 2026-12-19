#!/bin/bash
# Kit personal, the hard rules gate: the rules the operator typed, enforced.
#
# Ruling 7 kept the eighteen voice and soul-rule gates as operator tooling on
# this Kit's operator's own machine, and asked for something else for
# everybody else: a "Hard rules" section in settings whose contents are
# included in the gates that run against Kit's own output (backlog item 21).
# Those eighteen never execute on a descendant install, so this is where a
# descendant's own rule is enforced: the bundled pre-tool gate, the one gate
# an install inherits.
#
# A rule is a literal or a regex, never a sentence for a model to judge. A
# PreToolUse hook has about two seconds and nothing to spend them thinking
# with, so "no marketing tone" is a rule this gate cannot keep and will not
# pretend to.
#
# A rule may also name the gates it is for. This script is two of them, told
# apart by the tool: Kit's own tools are the pre-tool gate, and Write, Edit,
# MultiEdit and NotebookEdit are the file gate. A rule narrowed to the words
# Kit sends other people is skipped at both rather than refusing the operator's
# own tool calls all day.
#
# The two differ in what a rule that names nothing means. At the pre-tool gate
# it applies, which is what every rule written before the field existed means.
# At the file gate it does not: file content has to be asked for, because a
# pattern that reads well against a sentence reads badly against source, where
# a name is an import and a path long before it is a mention. On a descendant
# install this is the only gate that runs at all, so it is also the only place
# that operator's own files can be gated, which is why it exists.
#
# Wired as a PreToolUse hook on Claude Code by the Kit Personal app, beside the
# wake gate. The rules come from this install's own Kit and are cached next to
# the env file, so most tool calls cost no round trip at all.
#
# Fails open on everything: no env file, no key, no cache, a slow or
# unreachable Kit, a pattern that does not compile, a regex that will not
# finish. A gate whose content a person types is a gate that will eventually be
# wrong, and being wrong must cost a passed write rather than a dead session.
# KIT_HARD_RULES=0 in the environment disarms it.
#
# A refusal is reported back to this install's own Kit, so the settings pane can
# say a rule has fired rather than only promising that it would. That report is
# best effort like everything else here, and it runs after the refusal has been
# decided and cannot undo it.
#
# Usage: kit-hard-rules.sh <env-file>   (reads the hook JSON on stdin)
#
# The program is passed with -c, not on stdin: stdin is the hook's JSON, and a
# heredoc into `python3 -` would replace it and the gate would see no tool.
set -u
ENV_FILE="${1:-}"
# No env file means the app has not connected this surface yet, so there is no
# Kit to ask and nowhere to cache. Nothing to enforce.
[ -z "$ENV_FILE" ] && exit 0
[ ! -f "$ENV_FILE" ] && exit 0
# shellcheck disable=SC1090
. "$ENV_FILE"
KIT_API_URL="${KIT_API_URL:-http://127.0.0.1:8111}"
KIT_API_KEY="${KIT_API_KEY:-}"
export KIT_API_URL KIT_API_KEY
export KIT_HARD_RULES_CACHE="$(dirname "$ENV_FILE")/hard-rules.json"
PY=/usr/bin/python3
# Read the program with `read -d ''` rather than `$(cat <<...)`: the code-span
# pattern below is made of backticks, and inside a command substitution bash
# reads those as a substitution of its own and the script never parses.
read -r -d '' PROG <<'PYEOF' || true
import json, os, re, signal, sys, time, urllib.request

if os.environ.get("KIT_HARD_RULES", "1").strip().lower() in ("0", "false", "no", "off"):
    sys.exit(0)


# Nothing this gate does is worth a hung session. A slow read or a pattern that
# backtracks for ever expires into a pass, not a block.
def _fail_open(*_):
    sys.exit(0)


try:
    signal.signal(signal.SIGALRM, _fail_open)
    signal.alarm(5)
except Exception:
    pass

try:
    data = json.load(sys.stdin)
except Exception:
    sys.exit(0)

CACHE = os.environ.get("KIT_HARD_RULES_CACHE") or ""
TTL_S = 60          # how long a read of the rules is good for
MAX_RULES = 50      # the cap the settings pane enforces, honoured here too
MAX_PATTERN = 200
MAX_TEXT = 20000
CODE = re.compile(r"```.*?```|`[^`]*`", re.S)
# The gates that read these rules. A rule may name the gates it is for, so an
# operator can write "never say this to anybody else" without the same phrase
# refusing every tool call on their own machine.
#
# Three of these are never this script: "conversation", "push" and "outbound"
# all run inside the api. They are listed anyway, because a scope made only of
# names this script cannot read is read as no scope at all, so a rule an
# operator wrote for their phone alone would otherwise refuse every tool call
# here that mentioned the same phrase.
SURFACES = ("file", "pre-tool", "tool", "conversation", "push", "outbound")
# The gate a rule reaches only by naming it. Everywhere else a rule that named
# nothing applies; here it does not, because a pattern that reads well against
# a sentence reads badly against source, where a name is an import, a fixture
# and a path long before it is a mention. A prose gate over-applying costs one
# refusal the operator reads and switches off; this one over-applying costs
# every edit that mentions the phrase, which is a stopped session.
OPT_IN_SURFACES = ("file",)
# The tools that put words into a file. Bash is not among them on purpose: a
# shell command is the session's work rather than Kit's voice, which is where
# ruling 7 drew the line and this slice does not move it.
FILE_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
# What counts as the words going in. Not `old_string`, which is what is coming
# out: a rule against a phrase should never stop Kit deleting it. Not
# `file_path` either, because a rule is about what Kit wrote, not where.
WRITTEN_KEYS = ("content", "new_string", "new_source")

tool = str(data.get("tool_name") or "")
# Kit's own output means the words Kit writes through Kit's own tools, and a
# file this session is editing when a rule asked for that too. A shell command
# is neither, and the gates that scan those stay operator tooling (ruling 7).
if tool.startswith("mcp__"):
    THIS_SURFACE = "pre-tool"
elif tool in FILE_TOOLS:
    THIS_SURFACE = "file"
else:
    sys.exit(0)


def applies(rule):
    """Whether a rule is this gate's business.

    No surfaces named means every gate a rule reaches without asking, which is
    what every rule saved before a rule could say still means. A scope made only
    of names this build does not know reads as no scope rather than as no gate:
    this script is bundled with the app and can be older than the Kit it asks,
    so over-applying a rule it half understands costs a refusal the operator can
    see and switch off, where ignoring it would cost a rule that was never
    enforced and never said.

    Neither of those opens an opt-in gate. A name this build cannot read is not
    evidence that the operator asked for their file writes to be scanned, and
    guessing that they did is the one wrong answer nobody can work through.
    """
    named = rule.get("surfaces")
    known = (
        [s for s in named if isinstance(s, str) and s in SURFACES]
        if isinstance(named, list) else []
    )
    if not known:
        return THIS_SURFACE not in OPT_IN_SURFACES
    return THIS_SURFACE in known


def fetch():
    """Ask this install's own Kit for its rules.

    Returns None when it cannot be asked, so a stale cache beats no rules and
    an install that has never reached its Kit simply does not gate."""
    url = (os.environ.get("KIT_API_URL") or "").strip().rstrip("/")
    key = (os.environ.get("KIT_API_KEY") or "").strip()
    if not url or not key:
        return None
    try:
        req = urllib.request.Request(
            url + "/kit-config/hard-rules",
            headers={"Authorization": "Bearer " + key},
        )
        with urllib.request.urlopen(req, timeout=2.0) as r:
            body = json.loads(r.read().decode("utf-8", "replace"))
        got = body.get("rules")
        return got if isinstance(got, list) else []
    except Exception:
        return None


def report(rule_id, label):
    """Tell this install's own Kit that a rule just stopped a write.

    A gate that leaves no mark is a promise rather than a mechanism: without
    this, an operator cannot tell a rule that keeps catching things from a
    pattern with a typo in it that has never matched anything. It runs on the
    way to a refusal that has already been decided, so every failure here is
    swallowed: an unreachable Kit costs the count, never the gate.
    """
    url = (os.environ.get("KIT_API_URL") or "").strip().rstrip("/")
    key = (os.environ.get("KIT_API_KEY") or "").strip()
    if not url or not key or not rule_id:
        return
    try:
        body = json.dumps({
            "rule_id": rule_id, "label": label,
            "surface": THIS_SURFACE, "outcome": "refused",
        }).encode()
        req = urllib.request.Request(
            url + "/kit-config/hard-rules/hits", data=body, method="POST",
            headers={"Authorization": "Bearer " + key,
                     "Content-Type": "application/json"},
        )
        urllib.request.urlopen(req, timeout=2.0).close()
    except Exception:
        pass


def cached():
    try:
        with open(CACHE) as f:
            return json.load(f), os.path.getmtime(CACHE)
    except Exception:
        return None, 0.0


rules, mtime = cached()
if CACHE and (rules is None or (time.time() - mtime) > TTL_S):
    fresh = fetch()
    if fresh is not None:
        rules = fresh
        try:
            tmp = CACHE + ".tmp"
            with open(tmp, "w") as f:
                json.dump(fresh, f)
            os.chmod(tmp, 0o600)
            os.replace(tmp, CACHE)
        except OSError:
            pass
if not isinstance(rules, list) or not rules:
    sys.exit(0)


def strings(node, depth=0):
    if depth > 6:
        return
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from strings(value, depth + 1)
    elif isinstance(node, list):
        for value in node:
            yield from strings(value, depth + 1)


def written(node, depth=0):
    """The strings on their way into a file, and only those.

    A tool call to write a file carries the path, the words going in and, for an
    edit, the words coming out. Only the middle one is Kit writing. Scanning the
    path would refuse a file named after the phrase; scanning `old_string` would
    refuse Kit deleting it, which is the exact opposite of what a rule asks for.
    """
    if depth > 6:
        return
    if isinstance(node, dict):
        for key, value in node.items():
            if key in WRITTEN_KEYS:
                yield from strings(value, depth + 1)
            elif isinstance(value, (dict, list)):
                yield from written(value, depth + 1)
    elif isinstance(node, list):
        for value in node:
            yield from written(value, depth + 1)


given = data.get("tool_input") or {}
found = written(given) if THIS_SURFACE == "file" else strings(given)
text = "\n".join(found)[:MAX_TEXT]
# Code is the escape valve in every gate Kit already runs: a rule about how Kit
# writes has no business inside a fenced block or a backticked span.
text = CODE.sub(" ", text)
lowered = text.lower()

for rule in rules[:MAX_RULES]:
    if not isinstance(rule, dict) or rule.get("enabled") is False:
        continue
    if not applies(rule):
        continue
    pattern = str(rule.get("pattern") or "")[:MAX_PATTERN]
    if not pattern.strip():
        continue
    try:
        if rule.get("is_regex"):
            hit = re.search(pattern, text, re.I) is not None
        else:
            hit = pattern.lower() in lowered
    except Exception:
        # A pattern that will not compile is a rule this install cannot keep.
        # Stepping over it is honest; refusing every write would not be.
        continue
    if not hit:
        continue
    label = (str(rule.get("label") or "").strip() or pattern)[:120]
    # Which write was stopped, said plainly. An agent told only "this write"
    # after a file edit will retry the same edit; told it was the file content,
    # it changes the content. The rest of the sentence is the same either way,
    # because the way out is the same: rewrite it, or change the rule.
    what = (
        "what you are writing into this file"
        if THIS_SURFACE == "file" else "this write"
    )
    message = (
        'Hard rule "%s": %s matches a rule set under Hard rules in settings. '
        "Rewrite it, or change the rule there. Set KIT_HARD_RULES=0 to disarm for a "
        "session that cannot afford the gate.\n" % (label, what)
    )

    def _refuse(*_):
        sys.stderr.write(message)
        sys.exit(2)

    # The refusal is decided here, so the fail-open alarm must not outlive it.
    # Its handler exits 0, and a slow report expiring into a pass would turn a
    # rule that matched into a write that went through: the one way this gate
    # must never be wrong. Swap the handler for one that refuses, then say so.
    try:
        signal.signal(signal.SIGALRM, _refuse)
        signal.alarm(3)
    except Exception:
        pass
    report(str(rule.get("id") or "").strip()[:64], label)
    _refuse()
sys.exit(0)
PYEOF
exec "$PY" -c "$PROG"
