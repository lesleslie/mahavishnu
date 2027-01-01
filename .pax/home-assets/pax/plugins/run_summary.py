"""Summarize each `run_code` call and shell command instead of printing their raw text.

The plugin asks the model to open every `run_code` snippet with a
`# Purpose: ...` comment, and shows that sentence in the tool-call header where
Pax otherwise prints the start of the code. When the comment is absent, a
leading comment or docstring is used, and failing that, the literal tool calls
in the snippet name what it does, as in
`running pytest -q; searching for "Popen" in repos`. A snippet with no tools and
no leading prose keeps Pax's default header.

For `shell` tools, a `# Purpose:` comment (or else a reading of the command's
simple steps, as in `reading lines 3470-3550 of …/_docs/reference.md;
searching for "list_tasks" in …/pydantic_ai_pax/ui +2`) replaces Pax's
multi-line shell header. A heredoc command (`<<`) is summarized too, from its
`# Purpose:` comment or its command line (`running a Python heredoc`), never
its body; with `display.tool_output` on, the command's output shows under the
summary. This also covers `shell` calls nested inside `run_code`, which code
mode renders as their own lines.

Task briefs passed to `delegate_task` are asked to open with a `Purpose:` line,
which the Penny launcher shows in the task row in place of the full brief.
Questions from a sub-agent's `ask_parent` are asked to open with a `Question:`
line, which the Penny launcher shows in place of the full question; without
one, it falls back to the question's first sentence.

Long summaries are kept whole: they wrap onto continuation lines under the
summary column instead of being clipped to the terminal width or a character
count.

The summary is drawn in the `detailed` and `grouped` tool-call styles, and by
delegated tasks' renderers. In `compact` mode Pax hides the enclosing `run_code`
header when the snippet calls tools, so only snippets without nested calls get
this line there; shell summaries are left to compact mode's own folding.
A sandbox child call is indented two spaces under its enclosing `run_code` header
when Pax keeps that header, and stays at the left margin when Pax drops it.

A call's shell output and result row sit under its header at the same indent:
the output body two spaces past the header, aligned with the result row's text,
and the result row at the header's indent. Both hold at the parent level and
for a sandbox child indented under a shown `run_code` header.

For a delegated task, its direct tool calls get the same summary lines Pax
draws in the main transcript: `read_file` and `list_files` name the path and
line range they inspect, `shell` gets its command summary, and other tools
show their arguments. `edit_file` and `write_file` show their path and then
their diff, rendered like Pax's own diff rows (`write_file`'s diff comes from
its change request). `delegate_task`, `ask_parent` and the other task and
question tools keep the lifecycle rows Pax already shows for them.

In a delegated task's transcript, each tool header and diff gutter also
carries the task's 8-character `[id]` and hashed accent when the theme
provides `task_accent`; `PENNY_TASK_ATTRIBUTION=0` restores the plain rows.
"""

# Implements: REQ-PAXATTR-002, REQ-PAXATTR-004

from __future__ import annotations

import ast
import os
import re
import shlex
from typing import TYPE_CHECKING

from pydantic_ai import AgentStreamEvent, FunctionToolCallEvent
from pydantic_ai.capabilities import AgentCapability, Capability
from pydantic_ai_harness.file_system import (
    FileChangeRequestedEvent,
    FileEditedEvent,
    FileWrittenEvent,
)
from pydantic_ai_harness.shell import CommandStartedEvent
from pydantic_ai_pax.plugins import NoSettings, Plugin, PluginHost, TaskProgress
from pydantic_ai_pax.ui.rendering import theme
from rich.console import Console, ConsoleOptions, Group, RenderableType, RenderResult
from rich.text import Text

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

TOOL_COLORS: dict[str, str] = {
    "run_code": "bold #3B66FF",
    "shell": "bold #A06BFF",
    "read_file": f"bold {theme.SUCCESS}",
    "file_info": f"bold {theme.SUCCESS}",
    "list_directory": f"bold {theme.SUCCESS}",
    "list_files": f"bold {theme.SUCCESS}",
    "find_files": f"bold {theme.SUCCESS}",
    "search_files": f"bold {theme.SUCCESS}",
    "grep": f"bold {theme.SUCCESS}",
    "edit_file": "bold #FF9E2E",
    "write_file": "bold #FF9E2E",
    "read_pax_docs": f"bold {theme.THINKING}",
    "search_pax_docs": f"bold {theme.THINKING}",
    "load_capability": f"bold {theme.THINKING}",
}
"""Colour of each tool family's name: a theme role or a hex colour."""
DEFAULT_TOOL_COLOR = theme.ACCENT
"""Colour for every other tool this plugin heads, matching the built-in headers."""

PURPOSE_INSTRUCTIONS = (
    "Begin every run_code snippet with a comment on its first line in exactly this form: "
    '"# Purpose: <one short sentence, present participle, saying what the snippet is doing and why>". '
    "The user sees that sentence as the snippet's title in place of its code, so write it for them; "
    "without it they see only a summary of the tools the snippet calls. "
    "When a shell command chains several steps or uses long paths, put the same first-line "
    '"# Purpose: ..." comment in the command; the shell ignores it. '
    'When you call delegate_task, begin the task with a first line "Purpose: <one short sentence, '
    'present participle, saying what the child is doing and why>"; the task row shows that '
    "line as its summary in place of the whole brief. "
    'When you call ask_parent, begin the question with a line "Question: <one short sentence, '
    'saying what you need from the parent and why>"; the question row shows that line as its '
    "summary in place of the whole question."
)
"""Added to the agent's instructions so new snippets explain themselves in the header."""

_PURPOSE_RE = re.compile(
    r"^[ \t]*#[ \t]*(?:purpose|goal|summary|task)[ \t]*[:\-–—][ \t]*(.+?)[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)
_PURPOSE_WORD_RE = re.compile(
    r"^(?:purpose|goal|summary|task)[ \t]*[:\-–—][ \t]*", re.IGNORECASE
)
_DIRECTIVE_RE = re.compile(
    r"^(noqa|type:|fmt:|pragma|ruff|pyright|mypy|coding[:=\s]|-\*-|!|shellcheck|nosec)",
    re.IGNORECASE,
)
_TOOL_RE = re.compile(
    r"\b("
    r"read_file|write_file|edit_file|create_directory|list_directory|list_files|file_info|"
    r"find_files|search_files|grep|shell|start_command|check_command|stop_command|"
    r"read_pax_docs|search_pax_docs|load_capability"
    r")\s*\("
)
_TOOL_NAMES = frozenset(
    {
        "read_file",
        "write_file",
        "edit_file",
        "create_directory",
        "list_directory",
        "list_files",
        "file_info",
        "find_files",
        "search_files",
        "grep",
        "shell",
        "start_command",
        "check_command",
        "stop_command",
        "read_pax_docs",
        "search_pax_docs",
        "load_capability",
    }
)
_DOC_TOOL_NAMES = frozenset({"read_pax_docs", "search_pax_docs", "load_capability"})
_NO_GENERIC_WRAP = _TOOL_NAMES | frozenset(
    {
        "ask_user_question",
        "delegate_task",
        "list_tasks",
        "check_task",
        "message_task",
        "answer_task",
        "cancel_task",
        "ask_parent",
    }
)
"""Tools with Pax display of their own (file tools, shell, tasks, questions) left on the default header."""
_TASK_LIFECYCLE_TOOLS = frozenset(
    {
        "ask_user_question",
        "delegate_task",
        "list_tasks",
        "check_task",
        "message_task",
        "answer_task",
        "cancel_task",
        "ask_parent",
    }
)
"""Task and question tools whose rows Pax draws for a delegated task, so a call gets no summary line."""
_DIFF_TOOL_NAMES = frozenset({"edit_file", "write_file"})
"""File-writing tools whose summary line is followed by the diff drawn from their file event."""
_PYTHON_NAMES = frozenset(
    {
        "abs",
        "all",
        "any",
        "ascii",
        "bin",
        "bool",
        "bytearray",
        "bytes",
        "callable",
        "chr",
        "classmethod",
        "complex",
        "dict",
        "dir",
        "divmod",
        "enumerate",
        "filter",
        "float",
        "format",
        "frozenset",
        "getattr",
        "globals",
        "hasattr",
        "hash",
        "hex",
        "id",
        "input",
        "int",
        "isinstance",
        "issubclass",
        "iter",
        "len",
        "list",
        "locals",
        "map",
        "max",
        "min",
        "next",
        "object",
        "oct",
        "open",
        "ord",
        "pow",
        "print",
        "property",
        "range",
        "repr",
        "reversed",
        "round",
        "set",
        "setattr",
        "slice",
        "sorted",
        "staticmethod",
        "str",
        "sum",
        "super",
        "tuple",
        "type",
        "vars",
        "zip",
    }
)
"""Python builtins a snippet may call that are not tools."""
_GREP_VALUE_FLAGS = frozenset(
    {
        "-e",
        "--regexp",
        "-f",
        "--file",
        "-A",
        "-B",
        "-C",
        "--after-context",
        "--before-context",
        "--context",
        "-m",
        "--max-count",
        "-g",
        "--glob",
        "-t",
        "--type",
        "--include",
        "--exclude",
        "--exclude-dir",
        "-d",
        "--directories",
    }
)
_SHELL_NOISE = frozenset(
    {
        "echo",
        "printf",
        "true",
        "false",
        ":",
        "set",
        "export",
        "unset",
        "cd",
        "source",
        ".",
        "trap",
        "if",
        "then",
        "elif",
        "else",
        "fi",
        "for",
        "while",
        "until",
        "do",
        "done",
        "case",
        "esac",
        "function",
        "return",
    }
)


def _clean(text: str) -> str:
    """One terminal-safe line; summaries wrap in the header rather than being cut here."""
    return " ".join(
        "".join(
            char if char.isprintable() or char in "\t\n" else " " for char in text
        ).split()
    )


def _clip(text: str, limit: int) -> str:
    """`text` cleaned and clipped to `limit` characters."""
    line = _clean(text)
    return line if len(line) <= limit else f"{line[: limit - 1].rstrip()}…"


def _basename(path: str) -> str:
    """The last path component, without a trailing slash."""
    stripped = path.rstrip("/")
    return stripped.rsplit("/", 1)[-1] or path


def _short_path(path: str, limit: int = 36) -> str:
    """`path`, or its last two components when a long path exceeds `limit`."""
    stripped = path.strip().rstrip("/")
    if not stripped:
        return "."
    if len(stripped) <= limit:
        return stripped
    parts = [part for part in stripped.split("/") if part]
    if len(parts) >= 2:
        return f"…/{parts[-2]}/{parts[-1]}"
    return f"…/{parts[-1]}"


def _purpose_comment(code: str) -> str | None:
    """An explicit `# Purpose:` comment anywhere in the snippet."""
    match = _PURPOSE_RE.search(code)
    return _clean(match.group(1)) if match else None


def _leading_comment(code: str) -> str | None:
    """The first comment before any code, ignoring shebangs and tool directives."""
    for line in code.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if not stripped.startswith("#"):
            return None
        text = stripped.lstrip("#").strip()
        if not text or _DIRECTIVE_RE.match(text):
            continue
        return _clean(_PURPOSE_WORD_RE.sub("", text))
    return None


def _docstring(code: str) -> str | None:
    """The first line of a leading docstring, with a `Purpose:` label removed."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return None
    first = tree.body[0] if tree.body else None
    if (
        isinstance(first, ast.Expr)
        and isinstance(first.value, ast.Constant)
        and isinstance(first.value.value, str)
    ):
        lines = first.value.value.strip().splitlines()
        if lines:
            return _clean(_PURPOSE_WORD_RE.sub("", lines[0].strip()))
    return None


def _call_name(func: ast.expr) -> str | None:
    """The bare name of a called function, or the attribute of a method call."""
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


class _CallVisitor(ast.NodeVisitor):
    """Collect literal-argument calls to the tools `run_code` exposes, in source order."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, str], list[str]]] = []

    def visit_Call(self, node: ast.Call) -> None:
        name = _call_name(node.func)
        bare = isinstance(node.func, ast.Name)
        if name in _TOOL_NAMES or (
            bare and name is not None and name not in _PYTHON_NAMES
        ):
            kwargs = {
                keyword.arg: keyword.value.value
                for keyword in node.keywords
                if keyword.arg is not None
                and isinstance(keyword.value, ast.Constant)
                and isinstance(keyword.value.value, str)
            }
            positional = [
                argument.value
                for argument in node.args
                if isinstance(argument, ast.Constant)
                and isinstance(argument.value, str)
            ]
            self.calls.append((name, kwargs, positional))
        self.generic_visit(node)


def _action(name: str, kwargs: dict[str, str], positional: list[str]) -> str:
    """A short phrase for one tool call, using a literal argument when the snippet has one."""
    first = positional[0] if positional else None
    path = (
        kwargs.get("path")
        or kwargs.get("file_path")
        or kwargs.get("directory")
        or kwargs.get("root")
    )
    if name in ("shell", "start_command", "check_command", "stop_command"):
        command = kwargs.get("command") or first
        if command:
            verb = (
                "checking"
                if name == "check_command"
                else "stopping"
                if name == "stop_command"
                else "running"
            )
            return f"{verb} `{_clip(command.splitlines()[0], 60)}`"
        return "running a shell command"
    if name in ("grep", "search_files"):
        pattern = kwargs.get("pattern") or kwargs.get("query") or first
        if pattern:
            where = f" in {_clip(path, 30)}" if path else ""
            return f'searching for "{_clip(pattern, 40)}"{where}'
        return "searching files"
    if name == "find_files":
        pattern = kwargs.get("pattern") or kwargs.get("glob") or first
        return (
            f'finding files matching "{_clip(pattern, 40)}"'
            if pattern
            else "finding files"
        )
    if name in ("list_files", "list_directory"):
        return f"listing {_clip(path, 40)}" if path else "listing files"
    if name in ("read_file", "file_info"):
        target = path or first
        return f"reading {_clip(target, 50)}" if target else "reading files"
    if name in ("write_file", "edit_file"):
        target = path or first
        return f"writing {_clip(target, 50)}" if target else "writing files"
    if name == "create_directory":
        return f"creating {_clip(path, 40)}" if path else "creating a directory"
    if name == "read_pax_docs":
        target = kwargs.get("path") or first
        return (
            f'reading Pax docs for "{_clip(target, 40)}"'
            if target
            else "reading Pax docs"
        )
    if name == "search_pax_docs":
        query = kwargs.get("query") or first
        return (
            f'searching Pax docs for "{_clip(query, 60)}"'
            if query
            else "searching Pax docs"
        )
    if name == "load_capability":
        target = kwargs.get("id") or first
        return (
            f"loading the {_clip(target, 40)} capability"
            if target
            else "loading a capability"
        )
    if name in _TOOL_NAMES:
        return name
    argument = next(iter(kwargs.values()), first)
    if argument:
        return f'calling {name} with "{_clip(argument, 40)}"'
    return f"calling {name}"


def _tool_summary(code: str) -> str | None:
    """What the snippet's literal tool calls do, or a count when the snippet cannot be parsed."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        counts: dict[str, int] = {}
        for match in _TOOL_RE.finditer(code):
            counts[match.group(1)] = counts.get(match.group(1), 0) + 1
        return ", ".join(f"{count}× {name}" for name, count in counts.items()) or None
    visitor = _CallVisitor()
    visitor.visit(tree)
    actions = list(
        dict.fromkeys(
            _action(name, kwargs, positional)
            for name, kwargs, positional in visitor.calls
        )
    )
    if not actions:
        return None
    summary = "; ".join(actions[:3])
    if len(actions) > 3:
        summary += f"; +{len(actions) - 3} more"
    return summary


def _summarize(code: str) -> str | None:
    """The snippet's stated purpose, or else what its tool calls do; `None` when it shows neither."""
    if not code.strip():
        return None
    if purpose := _purpose_comment(code):
        return purpose
    if purpose := _leading_comment(code):
        return purpose
    if purpose := _docstring(code):
        return purpose
    if summary := _tool_summary(code):
        return _clean(summary)
    first_line = next((line.strip() for line in code.splitlines() if line.strip()), "")
    return _clean(first_line) if first_line else None


def _strip_shell_comments(command: str) -> str:
    """Drop whole-line shell comments so fallback parsing sees commands only."""
    return "\n".join(
        line for line in command.splitlines() if not line.lstrip().startswith("#")
    )


_HEREDOC_RE = re.compile(
    r"<<(?P<dash>-?)\s*(?P<quote>['\"]?)(?P<marker>[A-Za-z_][A-Za-z0-9_]*)(?P=quote)"
)
"""A heredoc redirection: `<<`, optional `-`, and its quoted or bare `marker`."""
_REDIRECT_RE = re.compile(r"^\d*(?:<<<|>>?|<<?|<>|>&|<&|&>>?)")
"""A shell redirection operator, alone or attached to its target (`>file`, `2>&1`, `&>out`)."""


def _heredoc_matches(line: str) -> list[re.Match[str]]:
    """The heredoc redirections in `line`, ignoring any `<<` inside quotes."""
    matches: list[re.Match[str]] = []
    quote: str | None = None
    escaped = False
    index = 0
    while index < len(line):
        char = line[index]
        if escaped:
            escaped = False
            index += 1
            continue
        if char == "\\" and quote != "'":
            escaped = True
            index += 1
            continue
        if quote is not None:
            if char == quote:
                quote = None
            index += 1
            continue
        if char in ('"', "'"):
            quote = char
            index += 1
            continue
        if line.startswith("<<", index) and not line.startswith("<<<", index):
            match = _HEREDOC_RE.match(line, index)
            if match is not None:
                matches.append(match)
                index = match.end()
                continue
        index += 1
    return matches


def _strip_heredocs(command: str) -> str:
    """`command` without heredoc bodies or `<<MARKER` redirections, so only its commands remain."""
    kept: list[str] = []
    pending: list[tuple[str, bool]] = []
    for line in command.splitlines():
        if pending:
            marker, strip_tabs = pending[0]
            candidate = line.lstrip("\t") if strip_tabs else line
            if candidate.rstrip("\r") == marker:
                pending.pop(0)
            continue
        matches = _heredoc_matches(line)
        if not matches:
            kept.append(line)
            continue
        for match in reversed(matches):
            line = line[: match.start()] + line[match.end() :]
        kept.append(line)
        pending.extend(
            (match.group("marker"), bool(match.group("dash"))) for match in matches
        )
    return "\n".join(kept)


def _strip_redirects(tokens: list[str]) -> list[str]:
    """Drop redirection operators and their targets, so a command's own words form its action."""
    kept: list[str] = []
    skip_target = False
    for token in tokens:
        if skip_target:
            skip_target = False
            continue
        if token in (">", ">>", "<", "<<", "<<<", "<>", "&>", "&>>"):
            skip_target = True
            continue
        if _REDIRECT_RE.match(token):
            continue
        kept.append(token)
    return kept


def _split_unquoted(text: str, operators: tuple[str, ...]) -> list[str]:
    """Split `text` on any of `operators` outside quotes; a backslash escapes the next character."""
    ordered = sorted(operators, key=len, reverse=True)
    parts: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    escaped = False
    index = 0
    while index < len(text):
        char = text[index]
        if escaped:
            buf.append(char)
            escaped = False
            index += 1
            continue
        if char == "\\" and quote != "'":
            buf.append(char)
            escaped = True
            index += 1
            continue
        if quote is not None:
            buf.append(char)
            if char == quote:
                quote = None
            index += 1
            continue
        if char in ('"', "'"):
            quote = char
            buf.append(char)
            index += 1
            continue
        operator = next((op for op in ordered if text.startswith(op, index)), None)
        if operator is not None:
            parts.append("".join(buf))
            buf = []
            index += len(operator)
            continue
        buf.append(char)
        index += 1
    parts.append("".join(buf))
    return [part.strip() for part in parts if part.strip()]


def _shell_tokens(simple: str) -> list[str]:
    """Tokenize one simple shell command, falling back to whitespace split when quoting is malformed."""
    try:
        return shlex.split(simple, posix=True)
    except ValueError:
        return simple.split()


def _sed_action(args: list[str]) -> str:
    """What a `sed` invocation reads or edits."""
    script: str | None = None
    paths: list[str] = []
    index = 0
    while index < len(args):
        arg = args[index]
        if arg in ("-e", "--expression") and index + 1 < len(args):
            script = args[index + 1]
            index += 2
            continue
        if arg in ("-f", "--file") and index + 1 < len(args):
            index += 2
            continue
        if arg.startswith("-"):
            index += 1
            continue
        if script is None:
            script = arg
        else:
            paths.append(arg)
        index += 1
    target = f" of {_short_path(paths[0])}" if paths else ""
    if script and (match := re.fullmatch(r"(\d+)(?:,(\d+))?p", script)):
        start, end = match.groups()
        span = f"lines {start}-{end}" if end else f"line {start}"
        return f"reading {span}{target}"
    if script and script.startswith("s"):
        return f"editing {_short_path(paths[0])}" if paths else "editing text"
    return f"viewing {_short_path(paths[0])}" if paths else "viewing text"


def _grep_action(args: list[str]) -> str:
    """What a `grep` or `rg` invocation searches for and where."""
    pattern: str | None = None
    paths: list[str] = []
    index = 0
    while index < len(args):
        arg = args[index]
        if arg in ("-e", "--regexp") and index + 1 < len(args):
            if pattern is None:
                pattern = args[index + 1]
            index += 2
            continue
        if arg in _GREP_VALUE_FLAGS and index + 1 < len(args):
            index += 2
            continue
        if arg.startswith("-"):
            index += 1
            continue
        if pattern is None:
            pattern = arg
        else:
            paths.append(arg)
        index += 1
    if pattern is None:
        return "searching files"
    where = ""
    if paths:
        where = f" in {_short_path(paths[0], 30)}"
        if len(paths) > 1:
            where += f" +{len(paths) - 1}"
    return f'searching for "{_clip(pattern, 40)}"{where}'


def _head_tail_action(which: str, args: list[str]) -> str:
    """What a `head` or `tail` invocation reads."""
    count: str | None = None
    paths: list[str] = []
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == "-n" and index + 1 < len(args):
            count = args[index + 1]
            index += 2
            continue
        if arg.startswith("-n") and len(arg) > 2:
            count = arg[2:]
            index += 1
            continue
        if re.fullmatch(r"-\d+", arg):
            count = arg[1:]
            index += 1
            continue
        if arg in ("-c", "--bytes") and index + 1 < len(args):
            index += 2
            continue
        if arg.startswith("-") and arg != "-":
            index += 1
            continue
        paths.append(arg)
        index += 1
    where = f" of {_short_path(paths[0])}" if paths else ""
    if count:
        return f"reading {which} {count} lines{where}"
    return f"reading {which} lines{where}"


def _git_action(args: list[str]) -> str:
    """What a `git` invocation does."""
    index = 0
    while index < len(args) and args[index].startswith("-"):
        if args[index] in ("-C", "-c", "--git-dir", "--work-tree") and index + 1 < len(
            args
        ):
            index += 2
        else:
            index += 1
    if index >= len(args):
        return "checking git status"
    sub = args[index]
    verbs = {
        "status": "checking git status",
        "diff": "viewing git diff",
        "log": "reading git log",
        "show": "viewing git show",
        "branch": "checking git branches",
        "add": "staging changes",
        "commit": "committing changes",
        "push": "pushing commits",
        "pull": "pulling commits",
        "fetch": "fetching git updates",
        "stash": "stashing changes",
        "remote": "reading git remotes",
        "rev-parse": "checking the git revision",
    }
    return verbs.get(sub, f"running git {sub}")


def _simple_command_action(tokens: list[str]) -> str | None:
    """A short phrase for one simple command, or `None` for noise such as `echo`."""
    tokens = _strip_redirects(tokens)
    while tokens and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", tokens[0]):
        tokens = tokens[1:]
    while tokens:
        head = tokens[0]
        if head in ("env", "command", "time", "exec", "nohup"):
            rest = tokens[1:]
            while rest and rest[0].startswith("-"):
                rest = rest[1:]
            tokens = rest
            continue
        if head == "uv" and len(tokens) > 1 and tokens[1] == "run":
            rest = tokens[2:]
            while rest and rest[0].startswith("-"):
                option = rest.pop(0)
                if (
                    option
                    in (
                        "--group",
                        "--with",
                        "--python",
                        "-p",
                        "--directory",
                        "--project",
                    )
                    and rest
                ):
                    rest.pop(0)
            tokens = rest
            continue
        break
    if not tokens:
        return None
    name = _basename(tokens[0])
    args = tokens[1:]
    if name in _SHELL_NOISE:
        return None
    if name == "sed":
        return _sed_action(args)
    if name in ("grep", "egrep", "fgrep", "rg", "ag"):
        return _grep_action(args)
    if name in ("cat", "bat", "less", "more"):
        paths = [arg for arg in args if not arg.startswith("-")]
        return f"reading {_short_path(paths[0])}" if paths else "reading files"
    if name in ("head", "tail"):
        return _head_tail_action("first" if name == "head" else "last", args)
    if name in ("ls", "tree"):
        paths = [arg for arg in args if not arg.startswith("-")]
        return f"listing {_short_path(paths[0])}" if paths else "listing files"
    if name == "find":
        for flag in ("-name", "-iname", "-path"):
            if flag in args and args.index(flag) + 1 < len(args):
                return (
                    f'finding files matching "{_clip(args[args.index(flag) + 1], 40)}"'
                )
        return "finding files"
    if name == "git":
        return _git_action(args)
    if name in ("pytest", "py.test"):
        target = next((arg for arg in args if not arg.startswith("-")), None)
        return (
            f"running pytest {_short_path(target, 40)}" if target else "running pytest"
        )
    if name in ("python", "python3") or re.fullmatch(r"python3\.\d+", name):
        if "-c" in args:
            return "running a Python one-liner"
        script = next((arg for arg in args if not arg.startswith("-")), None)
        if script:
            return f"running {_short_path(script, 40)}"
        return "running a Python heredoc" if "-" in args else "running Python"
    if name in ("node", "bun", "deno"):
        script = next((arg for arg in args if not arg.startswith("-")), None)
        return f"running {_short_path(script, 40)}" if script else f"running {name}"
    if name in ("ruff", "mypy", "pyright", "ty"):
        sub = next((arg for arg in args if not arg.startswith("-")), None)
        return f"running {name} {sub}" if sub else f"running {name}"
    if name == "wc":
        paths = [arg for arg in args if not arg.startswith("-")]
        return f"counting {_short_path(paths[0])}" if paths else "counting lines"
    if name == "mkdir":
        paths = [arg for arg in args if not arg.startswith("-")]
        return f"creating {_short_path(paths[0])}" if paths else "creating a directory"
    return f"running {name}"


def _shell_actions(command: str) -> list[str]:
    """The distinct steps a shell command performs, from its simple commands in order."""
    actions: list[str] = []
    for chain in _split_unquoted(
        _strip_shell_comments(command), (";", "&&", "||", "\n")
    ):
        for simple in _split_unquoted(chain, ("|",)):
            simple = simple.strip().strip("()").strip()
            if not simple:
                continue
            action = _simple_command_action(_shell_tokens(simple))
            if action is not None:
                actions.append(action)
                break
    return list(dict.fromkeys(actions))


def _shell_summary(command: str) -> str | None:
    """A shell command's purpose comment or its steps; `None` to keep Pax's default header.

    A heredoc command's body is never read as shell steps; its `# Purpose:` comment (which may
    sit inside the body) or its command line is summarized instead.
    """
    if purpose := _purpose_comment(command):
        return purpose
    if purpose := _leading_comment(command):
        return purpose
    actions = _shell_actions(_strip_heredocs(command))
    if not actions:
        return None
    summary = "; ".join(actions[:3])
    if len(actions) > 3:
        summary += f"; +{len(actions) - 3} more"
    return _clean(summary)


NESTED_INDENT = "  "
"""Two spaces of indent for a tool called from inside `run_code`."""

NESTED_CALL = re.compile(r"\A(?P<parent>.+)__(?:spec_)?\d+\Z")
"""A sandbox child call's id: its parent `run_code` call's id, then `__<n>` or `__spec_<n>`."""


def _parent_call_id(tool_call_id: str | None) -> str | None:
    """The `run_code` call a sandbox child call came from, parsed from its id."""
    if not tool_call_id:
        return None
    match = NESTED_CALL.match(tool_call_id)
    return match.group("parent") if match else None


def _call_indent(tool_call_id: str | None, *, shown_parents: Collection[str]) -> str:
    """Two spaces of indent when the sandbox child's enclosing `run_code` header is shown."""
    parent = _parent_call_id(tool_call_id)
    return NESTED_INDENT if parent and parent in shown_parents else ""


def _task_attribution_enabled() -> bool:
    """Whether delegated-task rows show the task [id] and accent (`PENNY_TASK_ATTRIBUTION=0` disables)."""
    return os.environ.get("PENNY_TASK_ATTRIBUTION") != "0"


class _ToolHeader:
    """A tool call row: muted marker, coloured name, muted summary, wrapped under the summary."""

    _penny_header = True
    """Tells the Penny launcher this header's dot can pulse and settle with its call."""

    def __init__(
        self,
        name: str,
        summary: str,
        indent: str = "",
        *,
        task_tag: str | None = None,
        task_style: str | None = None,
    ) -> None:
        self.name = name
        self.summary = summary
        self.indent = indent
        self.task_tag = task_tag
        self.task_style = task_style
        self.dot_style: str | None = None
        """A Rich style for the marker, set by the launcher while the call runs; `None` keeps it muted."""

    def __rich_console__(
        self, console: Console, options: ConsoleOptions
    ) -> RenderResult:
        muted = theme.color(theme.MUTED)
        prefix = Text(
            f"{self.indent}● ", style=self.dot_style or self.task_style or muted
        )
        prefix.append(
            self.name,
            style=theme.color(TOOL_COLORS.get(self.name, DEFAULT_TOOL_COLOR)),
        )
        if self.task_tag:
            prefix.append(" [", style=muted)
            prefix.append(self.task_tag, style=self.task_style or muted)
            prefix.append("]", style=muted)
        if not self.summary:
            yield prefix
            return
        prefix.append(" · ", style=muted)
        indent = Text(" " * prefix.cell_len)
        floor = 1 if self.task_tag else 20
        width = max(options.max_width - prefix.cell_len, floor)
        lines = Text(self.summary, style=muted).wrap(
            console, width, overflow="fold", no_wrap=False
        )
        for index, line in enumerate(lines):
            row = prefix.copy() if index == 0 else indent.copy()
            row.append(line.plain.rstrip(), style=muted)
            yield row


def _header(
    name: str,
    summary: str,
    indent: str = "",
    *,
    task_tag: str | None = None,
    task_style: str | None = None,
) -> RenderableType:
    """A tool call row that wraps long summaries instead of clipping them."""
    return _ToolHeader(name, summary, indent, task_tag=task_tag, task_style=task_style)


def _args_summary(event: FunctionToolCallEvent) -> str | None:
    """A direct tool call's arguments, joined for a wrapped header."""
    parts: list[str] = []
    for key, value in event.part.args_as_dict().items():
        if isinstance(value, str):
            text = value.replace('"', '\\"')
            parts.append(f'{key}="{_clip(text, 120)}"')
        elif isinstance(value, bool):
            parts.append(f"{key}={str(value).lower()}")
        elif isinstance(value, (int, float)):
            parts.append(f"{key}={value}")
    return _clean(", ".join(parts)) if parts else None


def _summary_for(
    event: AgentStreamEvent, *, shown_parents: Collection[str]
) -> RenderableType | None:
    """A header replacing a tool call's clipped row, or `None` to keep the default."""
    if not isinstance(event, FunctionToolCallEvent):
        return None
    indent = _call_indent(event.part.tool_call_id, shown_parents=shown_parents)
    if event.part.tool_name in _DOC_TOOL_NAMES:
        summary = _args_summary(event)
        return (
            _header(event.part.tool_name, summary, indent)
            if summary is not None
            else None
        )
    if event.part.tool_name == "run_code":
        return _run_code_summary(event, shown_parents=shown_parents)
    if (
        type(event) is not FunctionToolCallEvent
        or event.part.tool_name in _NO_GENERIC_WRAP
    ):
        return None
    summary = _args_summary(event)
    return (
        _header(event.part.tool_name, summary, indent) if summary is not None else None
    )


def _run_code_summary(
    event: FunctionToolCallEvent,
    *,
    shown_parents: Collection[str],
    task_tag: str | None = None,
    task_style: str | None = None,
) -> RenderableType | None:
    code = event.part.args_as_dict().get("code")
    if not isinstance(code, str):
        return None
    summary = _summarize(code)
    return (
        _header(
            "run_code",
            summary,
            _call_indent(event.part.tool_call_id, shown_parents=shown_parents),
            task_tag=task_tag,
            task_style=task_style,
        )
        if summary is not None
        else None
    )


def _inspection_summary(event: FunctionToolCallEvent) -> str | None:
    """What a `read_file` or `list_files` call reads or lists, as Pax's own header shows it."""
    args = event.part.args_as_dict()
    path = args.get("path")
    if event.part.tool_name == "read_file":
        if not isinstance(path, str) or not path:
            return None
        offset = args.get("offset", 1)
        if not isinstance(offset, int) or isinstance(offset, bool) or offset < 1:
            offset = 1
        limit = args.get("limit")
        details = ""
        if isinstance(limit, int) and not isinstance(limit, bool):
            details = f" lines {offset}-{offset + min(limit, 2000) - 1}"
        elif offset > 1:
            details = f" from line {offset}"
        return _clean(f"{path}{details}")
    parts = [path if isinstance(path, str) and path else "."]
    glob = args.get("glob")
    if isinstance(glob, str) and glob:
        parts.append(glob)
    if args.get("recursive") is False:
        parts.append("not recursive")
    limit = args.get("limit")
    if isinstance(limit, int) and not isinstance(limit, bool):
        parts.append(f"first {limit}")
    return _clean(" ".join(parts))


def _task_call_summary(
    event: FunctionToolCallEvent,
    *,
    shown_parents: Collection[str],
    task_tag: str | None = None,
    task_style: str | None = None,
) -> RenderableType | None:
    """A delegated task's direct tool call, drawn as the summary line Pax shows in the main transcript."""
    name = event.part.tool_name
    indent = _call_indent(event.part.tool_call_id, shown_parents=shown_parents)
    style = {"task_tag": task_tag, "task_style": task_style}
    if name == "run_code":
        return _run_code_summary(
            event, shown_parents=shown_parents, task_tag=task_tag, task_style=task_style
        )
    if name in _DOC_TOOL_NAMES:
        summary = _args_summary(event)
        return _header(name, summary, indent, **style) if summary is not None else None
    if name in _TASK_LIFECYCLE_TOOLS:
        return None
    if name in _DIFF_TOOL_NAMES:
        path = event.part.args_as_dict().get("path")
        return (
            _header(name, _clean(path), indent, **style)
            if isinstance(path, str) and path
            else None
        )
    if name == "shell":
        command = event.part.args_as_dict().get("command")
        if not isinstance(command, str) or not command.strip():
            return None
        summary = _shell_summary(command) or _clip(command.splitlines()[0], 80)
        return _header("shell", summary, indent, **style)
    if name in ("read_file", "list_files"):
        summary = _inspection_summary(event)
        return _header(name, summary, indent, **style) if summary else None
    summary = _args_summary(event)
    return _header(name, summary, indent, **style) if summary is not None else None


def _terminal_safe(text: str) -> str:
    """`text` with every control character made inert, keeping newlines and tabs."""
    return "".join(
        char if char.isprintable() or char in "\n\t" else " " for char in text
    )


class _ToolDiff:
    """A file tool's diff drawn like Pax's own diff rows, with a note when the event was clipped."""

    def __init__(
        self, diff: str, *, truncated: bool = False, task_style: str | None = None
    ) -> None:
        self.diff = diff
        self.truncated = truncated
        self.task_style = task_style

    def _gutter(self, body: Text) -> Text:
        """Prefix one row with the task's 1-cell accent gutter; an over-long row folds, never crops."""
        row = Text("▎", style=self.task_style) + body
        row.no_wrap = False
        row.overflow = "fold"
        return row

    def __rich_console__(
        self, console: Console, options: ConsoleOptions
    ) -> RenderResult:
        safe_diff = _terminal_safe(self.diff).rstrip("\n")
        if safe_diff:
            width = (
                max(options.max_width - 1, 1) if self.task_style else options.max_width
            )
            rendered = theme.diff_renderer(width=width).render(safe_diff)
            if rendered and self.task_style:
                lines = rendered.split("\n")
                if lines and lines[-1] == "":
                    lines.pop()
                for line in lines:
                    yield self._gutter(Text.from_ansi(line))
            elif rendered:
                yield Text.from_ansi(rendered)
        if self.truncated:
            note = Text("Diff truncated.", style=theme.color(theme.MUTED))
            yield self._gutter(note) if self.task_style else note


_HEADER_INDENTS: dict[str, str] = {}
"""The indent each shown call's header used, so its rows and output align under it."""

_SHELL_COMMANDS: dict[str, str] = {}
"""The command each shell call runs, so its expanded output can be syntax-highlighted."""


def _store_shell_command(call_id: str | None, command: object) -> None:
    if not call_id or not isinstance(command, str) or not command:
        return
    _SHELL_COMMANDS[call_id] = command
    while len(_SHELL_COMMANDS) > 256:
        _SHELL_COMMANDS.pop(next(iter(_SHELL_COMMANDS)))


def _remember_shell_command(event: FunctionToolCallEvent) -> None:
    if event.part.tool_name != "shell":
        return
    _store_shell_command(
        event.part.tool_call_id, event.part.args_as_dict().get("command")
    )


def _shell_command(tool_call_id: str | None) -> str | None:
    """The command a shell call ran, for choosing its output's lexer."""
    return _SHELL_COMMANDS.get(tool_call_id) if tool_call_id else None


def _remember_header_indent(
    event: AgentStreamEvent, renderable: RenderableType | None
) -> None:
    """Record the indent a call's header used; its result row and output read it back."""
    if not isinstance(renderable, _ToolHeader):
        return
    if not isinstance(event, FunctionToolCallEvent):
        return
    call_id = event.part.tool_call_id
    if not call_id:
        return
    _HEADER_INDENTS[call_id] = renderable.indent
    while len(_HEADER_INDENTS) > 256:
        _HEADER_INDENTS.pop(next(iter(_HEADER_INDENTS)))


def _row_indent(tool_call_id: str | None) -> str:
    """The indent a call's result row sits at: its shown header's indent, or none."""
    if not tool_call_id:
        return ""
    return _HEADER_INDENTS.get(tool_call_id, "")


def _body_indent(tool_call_id: str | None) -> str:
    """The indent a call's output body sits at, aligned with its result row's text."""
    return _row_indent(tool_call_id) + NESTED_INDENT


def install_tool_output() -> None:
    """Indent shell output and result rows under their call's header.

    Pax prints a shell command's output at the left margin and its result row two
    cells in, so neither sits at the indent a sandbox child's header uses. The
    patches read the indent `_remember_header_indent` recorded for the call: the
    output body goes two spaces past the header (aligned with the result row's text,
    and with Ctrl+O's expanded output) and the result row goes at the header's
    indent, at the parent level and under a shown `run_code` child alike.
    """
    from functools import partial

    from pydantic_ai_pax.ui.prompt.prompt_surface import PromptSurface
    import pydantic_ai_pax.ui.rendering.tool_output as tool_output_module
    from pydantic_ai_pax.ui.rendering.tool_output import (
        EXPAND_HINT,
        ToolOutput,
        color_system,
        render_to_ansi,
        shell_text,
        terminal_text,
    )
    from rich.ansi import AnsiDecoder

    def draw_row(
        console: Console,
        *,
        text: str,
        role: str,
        label: str = "",
        log: str | None = None,
        hint: bool = False,
        indent: str = "",
    ) -> None:
        """`tool_output.draw_result_row` with the call's indent before the marker."""
        muted = theme.color(theme.MUTED)
        row = Text(indent, style=muted)
        row.append("  ⎿ ", style=muted)
        row.append(terminal_text(text, keep=""), style=theme.color(role))
        if label:
            row.append(f' · {terminal_text(label, keep="")}', style=muted)
        if hint and row.cell_len + len(EXPAND_HINT) + 3 <= console.width:
            row.append(f" · {EXPAND_HINT}", style=muted)
        if log is None:
            console.print(row, overflow="ellipsis", no_wrap=True)
        else:
            row.truncate(console.width, overflow="ellipsis")
            console.print(
                row + Text(f' · log {terminal_text(log, keep="")}', style=muted)
            )

    def print_expanded(
        console: Console,
        output: str,
        *,
        limit: int | None = None,
        indent: str = "",
        command: str | None = None,
    ) -> None:
        """`tool_output.print_expanded_shell`, indented under the call's result row."""
        helper = getattr(tool_output_module, "_penny_print_expanded_shell", None)
        if callable(helper):
            helper(
                console,
                output,
                limit=limit,
                command=command,
                indent=indent + NESTED_INDENT,
            )
            return
        lines = output.removesuffix("\n").split("\n")
        decoder = AnsiDecoder()
        muted = theme.color(theme.MUTED)
        lead = indent + NESTED_INDENT
        for line in lines[:limit]:
            console.print(
                Text(lead) + shell_text(line.removesuffix("\r"), decoder),
                style=muted,
                no_wrap=True,
                overflow="ignore",
                crop=False,
            )
        if limit is not None and len(lines) > limit:
            console.print(
                Text(f"{lead}… +{len(lines) - limit} more lines", style=muted),
                no_wrap=True,
            )

    def row_ansi(
        *,
        source: str,
        width: int,
        draw,
        colors,
        expanded: bool,
        indent: str = "",
        command: str | None = None,
    ) -> str:
        """`tool_output._row_ansi` passing the call's row indent to its expanded output."""

        def draw_row_and_output(console: Console) -> None:
            draw(console, hint=not expanded and bool(source))
            if expanded and source:
                print_expanded(console, source, indent=indent, command=command)

        return render_to_ansi(draw_row_and_output, width=width, colors=colors)

    def _row(self, tool_call_id, text, *, role, log=None, name="", expandable=False):
        """Print one result row indented under its call's header."""
        indent = _row_indent(tool_call_id)
        under_header = (
            self._blank_owed and tool_call_id is not None and self._owed == tool_call_id
        )
        if not under_header:
            self.separate()
        label = "" if under_header else self._labels.get(tool_call_id, name)
        draw = partial(
            draw_row, text=text, role=role, label=label, log=log, indent=indent
        )
        self._blank_owed = False
        self._owed = None
        surface = self.console.file
        if not (
            expandable
            and self.console.is_terminal
            and isinstance(surface, PromptSurface)
        ):
            draw(self.console, hint=False)
            return None
        colors = color_system(self.console)
        collapsed = partial(
            row_ansi, draw=draw, colors=colors, expanded=False, indent=indent
        )
        command = _shell_command(tool_call_id)
        expanded = partial(
            row_ansi,
            draw=draw,
            colors=colors,
            expanded=True,
            indent=indent,
            command=command,
        )
        block = surface.markdown(
            render=collapsed, width=self.console.width, expanded=expanded
        )
        block.write(collapsed(source="", width=self.console.width))
        return block

    def _shell_line(self, tool_call_id, preview, raw_line=None):
        """Print one shell output line indented under its call's header."""
        if not (self._blank_owed and self._owed == tool_call_id):
            # Output under another call's header starts its own block.
            self.separate()
        line = shell_text(
            preview.pending if raw_line is None else raw_line, preview.decoder
        )
        row = Text(_body_indent(tool_call_id))
        row.append_text(line)
        preview.cut = preview.cut or row.cell_len > self.console.width
        self.console.print(
            row,
            style=theme.color(theme.MUTED),
            markup=False,
            highlight=False,
            overflow="ellipsis",
            no_wrap=True,
        )
        preview.pending = ""
        preview.completed_lines += 1

    ToolOutput._row = _row
    ToolOutput._shell_line = _shell_line


class RunSummary(Plugin):
    """Show what each `run_code` snippet or shell command is for, in place of its raw text."""

    def __init__(self, host: PluginHost[None], settings: NoSettings) -> None:
        super().__init__(host, settings)
        self._shell_calls: set[str] = set()
        """Shell calls whose header this plugin drew, so their `CommandStartedEvent` is swallowed."""
        self._shown_run_codes: set[str] = set()
        """`run_code` calls Pax kept a header for, so their sandbox children indent under it."""
        self._changes: dict[str, FileChangeRequestedEvent] = {}
        """Each delegated task's proposed file write, so its diff prints when the file is written."""
        install_tool_output()

    def get_capabilities(self) -> Sequence[AgentCapability[None]]:
        return (Capability[None](instructions=PURPOSE_INSTRUCTIONS),)

    def _setting(self, key: str) -> object:
        """A Pax setting's effective value, or `None` when the host has no settings."""
        try:
            return self.host.setting(key)
        except KeyError:
            return None

    def _compact(self) -> bool:
        return self._setting("display.transcript") == "compact"

    def _suppress_shell_started(self) -> bool:
        """Whether Pax's own shell header would print on `CommandStartedEvent` (detailed mode)."""
        return not self._compact() and self._setting("display.tool_calls") != "grouped"

    def _remember_run_code(self, event: AgentStreamEvent) -> None:
        """Record a `run_code` call Pax shows a header for; an eager snippet drops its wrapper event."""
        if (
            isinstance(event, FunctionToolCallEvent)
            and event.part.tool_name == "run_code"
            and event.part.tool_call_id
        ):
            self._shown_run_codes.add(event.part.tool_call_id)
            if len(self._shown_run_codes) > 256:
                self._shown_run_codes.pop()

    def _shell_call(self, event: FunctionToolCallEvent) -> RenderableType | None:
        call_id = event.part.tool_call_id
        _remember_shell_command(event)
        if self._compact():
            return None
        command = event.part.args_as_dict().get("command")
        if not isinstance(command, str):
            return None
        summary = _shell_summary(command)
        if summary is None:
            return None
        if call_id:
            self._shell_calls.add(call_id)
            if len(self._shell_calls) > 256:
                self._shell_calls.pop()
        return _header(
            "shell",
            summary,
            _call_indent(call_id, shown_parents=self._shown_run_codes),
        )

    def _shell_started(self, event: CommandStartedEvent) -> RenderableType | None:
        call_id = event.tool_call_id
        _store_shell_command(call_id, getattr(event, "command", None))
        if not call_id or call_id not in self._shell_calls:
            return None
        self._shell_calls.discard(call_id)
        return Group() if self._suppress_shell_started() else None

    def render(self, event: AgentStreamEvent) -> RenderableType | None:
        self._remember_run_code(event)
        if isinstance(event, FunctionToolCallEvent):
            _remember_shell_command(event)
        if isinstance(event, CommandStartedEvent):
            return self._shell_started(event)
        if isinstance(event, FunctionToolCallEvent) and event.part.tool_name == "shell":
            renderable = self._shell_call(event)
        else:
            renderable = _summary_for(event, shown_parents=self._shown_run_codes)
        _remember_header_indent(event, renderable)
        return renderable

    def _remember_change(self, event: FileChangeRequestedEvent) -> None:
        """Keep a delegated task's write request so its diff prints with the file event."""
        if not event.tool_call_id or event.operation != "write":
            return
        self._changes[event.tool_call_id] = event
        while len(self._changes) > 256:
            self._changes.pop(next(iter(self._changes)))

    def _take_write(self, event: FileWrittenEvent) -> FileChangeRequestedEvent | None:
        """The uncancelled write request for `event`, if one was recorded."""
        change = (
            self._changes.pop(event.tool_call_id, None) if event.tool_call_id else None
        )
        if (
            change is None
            or change.cancelled
            or change.path != event.path
            or change.root_dir != event.root_dir
        ):
            return None
        return change

    def _task_diff(
        self, diff: str, *, truncated: bool, task_style: str | None = None
    ) -> RenderableType | None:
        return (
            _ToolDiff(diff, truncated=truncated, task_style=task_style)
            if diff.strip() or truncated
            else None
        )

    def _task_style_for(self, event: TaskProgress) -> tuple[str | None, str | None]:
        """The task's `[id]` tag and accent style, or `(None, None)` when unattributed."""
        if not _task_attribution_enabled():
            return None, None
        task = getattr(event, "task", None)
        task_id = getattr(task, "id", None)
        if not task_id:
            return None, None
        accent = getattr(theme, "task_accent", None)
        style = accent(task_id) if callable(accent) else theme.color(theme.MUTED)
        return str(task_id)[:8], style

    def render_task(self, event: TaskProgress) -> RenderableType | None:
        inner = event.event
        task_tag, task_style = self._task_style_for(event)
        if isinstance(inner, FileChangeRequestedEvent):
            self._remember_change(inner)
            return None
        if isinstance(inner, FileEditedEvent):
            return self._task_diff(
                inner.diff, truncated=inner.truncated, task_style=task_style
            )
        if isinstance(inner, FileWrittenEvent):
            change = self._take_write(inner)
            if change is None:
                return None
            return self._task_diff(
                change.diff, truncated=change.truncated, task_style=task_style
            )
        if isinstance(inner, FunctionToolCallEvent):
            self._remember_run_code(inner)
            _remember_shell_command(inner)
            renderable = _task_call_summary(
                inner,
                shown_parents=self._shown_run_codes,
                task_tag=task_tag,
                task_style=task_style,
            )
            _remember_header_indent(inner, renderable)
            return renderable
        return None
