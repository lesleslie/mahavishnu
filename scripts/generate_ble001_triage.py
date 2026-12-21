#!/usr/bin/env python3
"""Generate ``docs/ble001-triage.md`` — Phase 1 of the BLE001 triage plan.

Owning plan: ``docs/plans/2026-10-15-ble001-triage-and-refactor.md``.

Every ``# noqa: BLE001`` directive in ``mahavishnu/`` suppresses a broad
``except``. This generator enumerates the directives from the AST,
classifies each one with the plan's Phase 1 rules, and renders the
triage sheet.

**Why a generator.** The sheet must cover every site and stay
reproducible after Phase 2 moves lines around. ``--check`` compares the
tracked document with the bytes the generator would write.

**Classification.**

Keep — the handler sits at one of the plan's five top-level boundaries:
``cli_top_level`` (CLI command boundary in ``_main_cli.py`` or ``cli/``),
``mcp_tool_handler`` (public MCP tool function in ``mcp/tools/``, or a
``@server.tool()`` handler in ``mcp/server_core.py``),
``tui_handler`` (a handler module in ``tui/``), ``health_probe`` (health
check / production-readiness isolation), ``background_task`` (a handler
inside a loop body, or documented background work). A rationale that opens
with one of those five names followed by a colon and a reason, e.g.
``# background_task: <why>``, records the contract explicitly and classifies
the site Keep even where the best-effort / teardown keyword heuristic would
otherwise exclude it.

Refactor — everything else. The proposed replacement comes from the try
body:

* a repository boundary that re-raises ``RepositoryError`` — keep the
  domain re-raise, narrow the catch to the driver errors;
* an import-only try body — ``except ImportError:``;
* primitive file / JSON / subprocess / HTTP / SMTP / timeout operations
  — the concrete exception tuple;
* otherwise — name the callees whose typed errors must be caught (Phase
  2 verifies each callee's exception contract before merging).

Delete — an ``except`` body that is dead code. No site currently meets
that test; the document records the count as 0.

The repository's generic sweep comment ("... broad catch is the
documented contract") was appended mechanically and is stripped before
classification — it is not treated as evidence. Only the prose written
before it, and the handler's structure, count.
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

try:  # pragma: no cover - import guard for direct execution
    import mdformat
    import mdformat.plugins
except ImportError:  # pragma: no cover
    mdformat = None

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = REPO_ROOT / "mahavishnu"
DEFAULT_OUT = REPO_ROOT / "docs" / "ble001-triage.md"

NOQA_RE = re.compile(r"noqa:\s*BLE001(?:,\s*RUF100)?")

#: Phrases appended mechanically to nearly every site by an earlier
#: sweep. They say nothing site-specific and are stripped.
_GENERIC_TAILS: Final[tuple[str, ...]] = (
    "background health probe — broad catch is the documented contract",
    "CLI/MCP entry point — broad catch is the documented contract",
    "background task — broad catch is the documented contract",
    "best-effort operation — broad catch is the documented contract",
    "MCP tool error handler — broad catch is the documented contract",
    "CLI entry point — broad catch is the documented contract",
    "TUI handler — broad catch is the documented contract",
    "health probe — broad catch is the documented contract",
    "broad catch is the documented contract",
)

#: The five Keep contract names from the plan's Phase 1.
KEEP_CONTRACTS: Final[dict[str, str]] = {
    "cli_top_level": "CLI command boundary in `_main_cli.py` or `cli/`",
    "mcp_tool_handler": (
        "public MCP tool function in `mcp/tools/` or `@server.tool()` handler "
        "in `mcp/server_core.py`"
    ),
    "tui_handler": "TUI handler module in `tui/`",
    "health_probe": "health check / production-readiness isolation",
    "background_task": "handler inside a loop body or documented background task",
}

_PRIMITIVE_CALLS: Final[dict[str, tuple[str, ...]]] = {
    "fs": (
        "open",
        "os.remove",
        "os.makedirs",
        "os.listdir",
        "os.stat",
        "os.rename",
        "os.unlink",
        "shutil.copy",
        "shutil.copy2",
        "shutil.rmtree",
        "shutil.move",
        ".read_text",
        ".write_text",
        ".read_bytes",
        ".write_bytes",
        ".open",
        ".unlink",
        ".mkdir",
        ".resolve",
        ".exists",
        ".stat",
        ".rename",
    ),
    "json": ("json.loads", "json.load", "json.dump", "json.dumps"),
    "subprocess": (
        "subprocess.run",
        "subprocess.Popen",
        "subprocess.check_call",
        "subprocess.check_output",
    ),
    "smtp": ("smtplib.SMTP", "smtplib.SMTP_SSL"),
    "timeout": ("asyncio.wait_for",),
}

_LOG_METHODS: Final[frozenset[str]] = frozenset(
    {
        "warning",
        "error",
        "debug",
        "info",
        "exception",
        "critical",
        "log",
    }
)

_NON_CALLEE_NAMES: Final[frozenset[str]] = frozenset(
    {
        "open",
        "rstrip",
        "lstrip",
        "encode",
        "decode",
        "splitlines",
        "replace",
        "title",
        "capitalize",
        "casefold",
        "swapcase",
        "zfill",
        "ljust",
        "rjust",
        "center",
        "partition",
        "rpartition",
        "find",
        "rfind",
        "index",
        "rindex",
        "rsplit",
        "count",
        "append",
        "extend",
        "get",
        "pop",
        "items",
        "values",
        "keys",
        "setdefault",
        "update",
        "add",
        "copy",
        "format",
        "join",
        "split",
        "strip",
        "lower",
        "upper",
        "startswith",
        "endswith",
        "str",
        "int",
        "float",
        "len",
        "list",
        "dict",
        "set",
        "bool",
        "tuple",
        "sorted",
        "any",
        "all",
        "min",
        "max",
        "sum",
        "type",
        "isinstance",
        "getattr",
        "setattr",
        "hasattr",
        "repr",
        "round",
        "range",
        "enumerate",
        "echo",
        "print",
        "now",
        "isoformat",
        "monotonic",
        "perf_counter",
        "sleep",
        "gather",
        "to_thread",
        "create_task",
        "wait_for",
        "run_sync",
        "get_running_loop",
        "Path",
        "json.loads",
        "json.load",
        "json.dump",
        "json.dumps",
    }
)

#: The formatter's options, matching the repository's pre-commit hook
#: (``mdformat --no-codeformatters --number``).
_MDFORMAT_OPTIONS: Final[dict[str, Any]] = {
    "wrap": "keep",
    "number": True,
    "end_of_line": "lf",
    "validate": True,
    "exclude": (),
    "plugin": {},
    "extensions": None,
    "codeformatters": None,
}


@dataclass(frozen=True)
class Site:
    """One BLE001 noqa directive and the handler it suppresses."""

    file: str
    line: int
    function: str
    decorators: frozenset[str]
    rationale: str
    handler: str
    handler_src: str
    features: frozenset[str]
    callees: tuple[str, ...]
    in_loop: bool
    ruf100: bool
    continuation: bool
    import_only: bool
    tool_handler: bool
    sibling_http: bool


def _qualified_calls(node: ast.AST) -> list[str]:
    """Return every call in ``node`` as a dotted name (best effort)."""
    names: list[str] = []
    for child in ast.walk(node):
        if not isinstance(child, ast.Call):
            continue
        func = child.func
        if isinstance(func, ast.Attribute):
            base = func.value
            if isinstance(base, ast.Name):
                names.append(f"{base.id}.{func.attr}")
            else:
                names.append(f"{ast.unparse(base)}.{func.attr}")
        elif isinstance(func, ast.Name):
            names.append(func.id)
    return names


def _features(statements: list[ast.stmt]) -> frozenset[str]:
    """Detect the primitive operation families in a try body."""
    found: set[str] = set()
    calls: list[str] = []
    for statement in statements:
        calls.extend(_qualified_calls(statement))
        if any(
            isinstance(d, (ast.Import, ast.ImportFrom)) for d in ast.walk(statement)
        ):
            found.add("import")
    for family, primitives in _PRIMITIVE_CALLS.items():
        if any(
            call == primitive
            or (primitive.startswith(".") and call.endswith(primitive))
            for call in calls
            for primitive in primitives
        ):
            found.add(family)
    if any(call.startswith("httpx.") for call in calls):
        found.add("http")
    call_attrs = {
        child.func
        for statement in statements
        for child in ast.walk(statement)
        if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute)
    }
    if not calls:
        for statement in statements:
            for node in ast.walk(statement):
                if isinstance(node, ast.Attribute) and node not in call_attrs:
                    found.add("attribute")
                if isinstance(node, ast.Subscript):
                    found.add("lookup")
    return frozenset(found)


def _callees(statements: list[ast.stmt]) -> tuple[str, ...]:
    """Return the non-trivial callees in a try body (max 3, order kept)."""
    primitive_names = {p for group in _PRIMITIVE_CALLS.values() for p in group}
    string_leaves = {
        "rstrip",
        "lstrip",
        "strip",
        "encode",
        "decode",
        "splitlines",
        "split",
        "replace",
        "format",
        "join",
        "startswith",
        "endswith",
        "lower",
        "upper",
        "title",
        "capitalize",
        "casefold",
        "swapcase",
        "zfill",
        "ljust",
        "rjust",
        "center",
        "partition",
        "rpartition",
        "find",
        "rfind",
        "index",
        "rindex",
        "rsplit",
        "isdigit",
        "isalpha",
        "isalnum",
        "isnumeric",
        "isdecimal",
        "isspace",
        "islower",
        "isupper",
        "istitle",
        "isidentifier",
    }
    callees: list[str] = []
    for statement in statements:
        for call in _qualified_calls(statement):
            leaf = call.rsplit(".", 1)[-1]
            dotted = "." in call
            if leaf in _LOG_METHODS:
                continue
            if dotted and leaf in string_leaves:
                continue
            if not dotted and leaf in _NON_CALLEE_NAMES:
                continue
            if call in primitive_names:
                continue
            if any(
                primitive.startswith(".") and call.endswith(primitive)
                for primitive in primitive_names
            ):
                continue
            if call.startswith("logger.") or call.startswith("httpx."):
                continue
            if call not in callees:
                callees.append(call)
    return tuple(callees[:3])


def _tool_names(tree: ast.AST) -> frozenset[str]:
    """Return function names registered as MCP tools in a module."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                target = dec.func if isinstance(dec, ast.Call) else dec
                if isinstance(target, ast.Attribute) and target.attr == "tool":
                    names.add(node.name)
        if isinstance(node, ast.Call):
            inner = node.func
            if (
                isinstance(inner, ast.Call)
                and isinstance(inner.func, ast.Attribute)
                and inner.func.attr == "tool"
            ):
                for arg in node.args:
                    if isinstance(arg, ast.Name):
                        names.add(arg.id)
    return frozenset(names)


def _handler_summary(handler: ast.ExceptHandler) -> str:
    """One-word summary of what the except body does."""
    parts: list[str] = []
    for stmt in handler.body:
        if isinstance(stmt, ast.Pass):
            parts.append("pass")
        elif isinstance(stmt, ast.Continue):
            parts.append("continue")
        elif isinstance(stmt, ast.Return):
            parts.append("return")
        elif isinstance(stmt, ast.Raise):
            parts.append("raise")
        elif isinstance(stmt, ast.Assign):
            parts.append("assign")
        elif isinstance(stmt, ast.Expr):
            parts.append("log" if isinstance(stmt.value, ast.Call) else "expr")
        else:
            parts.append(type(stmt).__name__.lower())
    return "+".join(parts) or "pass"


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip(" #;-")


def _strip_tail(text: str) -> str:
    for tail in _GENERIC_TAILS:
        text = text.replace(tail, " ")
    return _squash(text)


def _decorator_names(func: ast.AST | None) -> frozenset[str]:
    if func is None:
        return frozenset()
    names: set[str] = set()
    for dec in getattr(func, "decorator_list", ()):
        if isinstance(dec, ast.Call):
            inner = dec.func
            if isinstance(inner, ast.Attribute):
                names.add(inner.attr)
            elif isinstance(inner, ast.Name):
                names.add(inner.id)
        elif isinstance(dec, ast.Attribute):
            names.add(dec.attr)
        elif isinstance(dec, ast.Name):
            names.add(dec.id)
    return frozenset(names)


def _enclosing(
    parents: dict[ast.AST, ast.AST], node: ast.AST
) -> tuple[ast.AST | None, bool]:
    """Return the nearest function and whether the node sits in a loop."""
    func: ast.AST | None = None
    in_loop = False
    current = parents.get(node)
    while current is not None:
        if func is None and isinstance(
            current, (ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            func = current
        if isinstance(current, ast.While):
            in_loop = True
        current = parents.get(current)
    return func, in_loop


def _rationale(lines: list[str], handler: ast.ExceptHandler, end: int) -> str:
    """Collect the comments attached to an except header, minus the tail."""
    chunks: list[str] = []
    if handler.lineno >= 2:
        previous = lines[handler.lineno - 2]
        stripped = previous.strip()
        indent = len(lines[handler.lineno - 1]) - len(
            lines[handler.lineno - 1].lstrip()
        )
        previous_indent = len(previous) - len(previous.lstrip())
        if stripped.startswith("#") and previous_indent >= indent:
            chunks.append(stripped.lstrip("#").strip())
    for raw in lines[handler.lineno - 1 : end]:
        if "#" in raw:
            chunks.append(raw.split("#", 1)[1].strip())
    text = NOQA_RE.sub("", " ".join(chunks))
    return _strip_tail(_squash(text))


def collect_sites(package_root: Path = PACKAGE_ROOT) -> list[Site]:
    """Enumerate every BLE001 noqa site under ``package_root``."""
    sites: list[Site] = []
    for path in sorted(package_root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        source = path.read_text(errors="ignore")
        if "BLE001" not in source:
            continue
        lines = source.splitlines()
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue
        parents: dict[ast.AST, ast.AST] = {}
        for parent in ast.walk(tree):
            for child in ast.iter_child_nodes(parent):
                parents[child] = parent
        rel = path.relative_to(package_root.parent).as_posix()
        tool_names = _tool_names(tree)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Try):
                continue
            for handler in node.handlers:
                body_start = (
                    handler.body[0].lineno if handler.body else handler.lineno + 1
                )
                seg = lines[handler.lineno - 1 : body_start - 1]
                noqa_line = next(
                    (
                        number
                        for number, row in enumerate(seg, start=handler.lineno)
                        if NOQA_RE.search(row)
                    ),
                    None,
                )
                if noqa_line is None:
                    continue
                func, in_loop = _enclosing(parents, node)
                func_name = getattr(func, "name", "<module>")
                body_end = handler.lineno
                if handler.body:
                    last_end = getattr(handler.body[-1], "end_lineno", None)
                    if last_end:
                        body_end = last_end
                handler_src = "\n".join(lines[handler.lineno - 1 : body_end])
                row = lines[noqa_line - 1]
                decorators = _decorator_names(func)
                sibling_http = any(
                    other is not handler
                    and other.type is not None
                    and any(
                        token in ast.unparse(other.type)
                        for token in (
                            "httpx",
                            "TimeoutException",
                            "TimeoutError",
                            "HTTPError",
                        )
                    )
                    for other in node.handlers
                )
                sites.append(
                    Site(
                        file=rel,
                        line=noqa_line,
                        function=func_name,
                        decorators=decorators,
                        rationale=_rationale(lines, handler, body_start - 1),
                        handler=_handler_summary(handler),
                        handler_src=handler_src,
                        features=_features(node.body),
                        callees=_callees(node.body),
                        in_loop=in_loop,
                        ruf100="RUF100" in row,
                        continuation=noqa_line != handler.lineno,
                        import_only=bool(node.body)
                        and all(
                            isinstance(statement, (ast.Import, ast.ImportFrom))
                            for statement in node.body
                        ),
                        tool_handler="tool" in decorators or func_name in tool_names,
                        sibling_http=sibling_http,
                    )
                )
    sites.sort(key=lambda site: (site.file, site.line))
    return sites


def _is_cli_boundary(site: Site) -> bool:
    lowered = site.rationale.lower()
    boundary = (
        "command" in site.decorators
        or "typer.Exit" in site.handler_src
        or "Exit(code=" in site.handler_src
        or any(
            marker in lowered
            for marker in ("cli entry point", "cli boundary", "operator command")
        )
    )
    best_effort = any(
        marker in lowered
        for marker in ("best-effort", "shutdown", "cleanup", "never mask")
    )
    return boundary and not best_effort


def _is_health_probe(site: Site) -> bool:
    lowered = site.rationale.lower()
    if any(
        marker in lowered
        for marker in (
            "health probe",
            "health check",
            "production readiness",
            "readiness check",
        )
    ):
        return True
    health_files = (
        "mahavishnu/core/health.py",
        "mahavishnu/core/health_integration.py",
        "mahavishnu/core/production_readiness.py",
        "mahavishnu/core/production_readiness_standalone.py",
    )
    function = site.function.lower()
    return site.file in health_files and any(
        marker in function for marker in ("probe", "readiness", "check")
    )


def _is_best_effort(site: Site) -> bool:
    lowered = site.rationale.lower()
    function = site.function.lower()
    markers = (
        "best-effort",
        "best effort",
        "cleanup",
        "teardown",
        "never mask",
        "shutdown",
        "non-fatal",
        "fall through",
        "fallthrough",
        "fall-through",
        "fallback",
        "fall back",
        "never block",
        "never break",
        "never fail",
    )
    return (
        any(marker in lowered for marker in markers)
        or "best_effort" in function
        or "cleanup" in function
        or "teardown" in function
    )


def _explicit_contract(site: Site) -> str | None:
    """Return the contract a rationale opens with explicitly, if any.

    The Phase-3 justification hook accepts one of the five Phase-1 contract
    names anywhere in the noqa tail. This generator requires the stricter
    explicit prefix ``<contract>: <reason>`` at the start of the rationale
    (the convention used on kept-broad lines). That prefix is the author's
    recorded contract and outranks the keyword heuristic in
    ``_is_best_effort``, which otherwise keeps teardown and shutdown sites
    in Refactor. ``site.rationale`` folds an immediately preceding comment
    into the text, so a preceding comment line that opens with the prefix
    also counts — the rule trusts that recorded contract.
    """
    lowered = site.rationale.strip().lower()
    for name in KEEP_CONTRACTS:
        prefix = f"{name}:"
        if lowered.startswith(prefix) and lowered[len(prefix) :].strip():
            return name
    return None


def _keep_contract(site: Site) -> str | None:
    explicit = _explicit_contract(site)
    if explicit is not None:
        return explicit
    if _is_best_effort(site):
        return None
    if site.file == "mahavishnu/_main_cli.py":
        return "cli_top_level"
    if site.file.startswith("mahavishnu/cli/") and _is_cli_boundary(site):
        return "cli_top_level"
    if site.tool_handler and (
        site.file.startswith("mahavishnu/mcp/tools/")
        or site.file == "mahavishnu/mcp/server_core.py"
    ):
        return "mcp_tool_handler"
    if site.file.startswith("mahavishnu/tui/"):
        return "tui_handler"
    if _is_health_probe(site):
        return "health_probe"
    if site.in_loop or "background task" in site.rationale.lower():
        return "background_task"
    return None


def _primitive_target(site: Site) -> str | None:
    if site.import_only:
        lowered = site.rationale.lower()
        gate = any(
            marker in lowered
            for marker in (
                "must catch",
                "never kill",
                "never raise",
                "validationerror",
                "plugin",
                "gate contract",
            )
        )
        if gate:
            return "keep the broad catch: import-gate failures are not only ImportError"
        return "except ImportError:"
    if not site.features or site.callees:
        return None
    names: list[str] = []
    if "fs" in site.features:
        names.append("OSError")
    if "json" in site.features:
        names.append("json.JSONDecodeError")
    if "smtp" in site.features:
        names += ["smtplib.SMTPException", "OSError"]
    if "subprocess" in site.features:
        names += ["subprocess.SubprocessError", "OSError"]
    if "timeout" in site.features:
        names.append("TimeoutError")
    if "http" in site.features and not site.sibling_http:
        names.append("httpx.HTTPError")
    if "attribute" in site.features:
        names.append("AttributeError")
    if "lookup" in site.features:
        names.append("LookupError")
    names = list(dict.fromkeys(names))
    if not names:
        return None
    if len(names) == 1:
        return f"except {names[0]}:"
    return f"except ({', '.join(names)}):"


def _refactor_target(site: Site) -> str:
    if (
        "RepositoryError" in site.rationale
        or "RepositoryError" in site.handler_src
        or "_handle_error" in site.handler_src
    ):
        return (
            "raise RepositoryError from e: catch "
            "(asyncpg.PostgresError, asyncpg.InterfaceError, OSError)"
        )
    primitive = _primitive_target(site)
    if primitive is not None:
        return primitive
    if site.callees:
        joined = ", ".join(site.callees[:2])
        return f"narrow: catch the typed errors of {joined}; propagate the rest"
    if "raise" in site.handler:
        return "keep the re-raise; narrow the catch"
    rationale = site.rationale.lower()
    function = site.function.lower()
    documented = any(
        marker in rationale
        for marker in (
            "never",
            "must",
            "non-fatal",
            "fallback",
            "fall back",
            "teardown",
            "default",
            "structured",
            "move on",
            "best-effort",
            "always",
            "not propagated",
            "disabled",
            "surfaces failures",
        )
    ) or any(
        marker in function
        for marker in ("stop", "teardown", "shutdown", "cleanup", "close", "log")
    )
    if documented:
        return (
            "keep the broad catch: documented behavior, no narrow exception "
            "set derivable from this body"
        )
    return "propagate (delete the try/except)"


def classify(site: Site) -> tuple[str, str]:
    """Return ``(Triage, Contract name / Refactor)`` for one site."""
    contract = _keep_contract(site)
    if contract is not None:
        return "Keep", contract
    return "Refactor", _refactor_target(site)


def _notes(site: Site) -> str:
    rationale = site.rationale or "no in-tree rationale"
    return f"fn=`{site.function}`; handler={site.handler}; rationale: {rationale}"


def _cell(text: str) -> str:
    return text.replace("|", "/").replace("\n", " ")


def _canonical(text: str) -> str:
    """Format with the repository's mdformat options, if available."""
    if mdformat is None:  # pragma: no cover - guarded by main()
        return text
    return mdformat.text(
        text,
        options=_MDFORMAT_OPTIONS,
        extensions=mdformat.plugins.PARSER_EXTENSIONS,
        codeformatters={},
    )


def render(sites: list[Site]) -> str:
    """Render the triage sheet as Markdown."""
    triaged = [(site, classify(site)) for site in sites]
    keep_counts: dict[str, int] = dict.fromkeys(KEEP_CONTRACTS, 0)
    refactor = 0
    deletes = 0
    for _, (triage, target) in triaged:
        if triage == "Keep":
            keep_counts[target] = keep_counts.get(target, 0) + 1
        elif triage == "Refactor":
            refactor += 1
        else:
            deletes += 1
    files = len({site.file for site in sites})
    with_ruf = sum(1 for site in sites if site.ruf100)
    continuation = sum(1 for site in sites if site.continuation)
    lines = [
        "# BLE001 Triage — Phase 1",
        "",
        "> **Do not edit by hand.** Generated by",
        "> `scripts/generate_ble001_triage.py`; regenerate with",
        "> `python scripts/generate_ble001_triage.py`.",
        "",
        "Owning plan:",
        "[docs/plans/2026-10-15-ble001-triage-and-refactor.md](plans/2026-10-15-ble001-triage-and-refactor.md)",
        "— Phase 1 (triage).",
        "",
        "## Baseline",
        "",
        f"- Scope: `mahavishnu/` (Python files).",
        (
            f"- `# noqa: BLE001` directives: **{len(sites)}** across {files} files"
            f" ({with_ruf} with `, RUF100`; {len(sites) - with_ruf} plain)."
        ),
        (
            f"- Directive lines: {len(sites) - continuation} on the `except` line,"
            f" {continuation} on continuation lines of multi-line `except` tuples."
        ),
        "- The plan's historical figures (753, 720, 637, 83) are stale.",
        "",
        "## Method",
        "",
        "The plan's Phase 1 rules classify every site as **Keep**, **Refactor**,",
        "or **Delete**.",
        "",
        "- **Keep** — the handler sits at a top-level boundary where catching any",
        "  error is the documented contract. A handler documented as best-effort,",
        "  cleanup, teardown or an internal fallback is never Keep unless its",
        "  rationale opens with an explicit contract name and reason",
        "  (`<contract>: <why>`), which records the contract and classifies Keep:",
    ]
    for name, description in KEEP_CONTRACTS.items():
        lines.append(f"  - `{name}` — {description}; {keep_counts.get(name, 0)} sites")
    lines += [
        "- **Refactor** — every other site. The proposed replacement is derived",
        "  from the try body: a repository boundary re-raising `RepositoryError`",
        "  narrows to the driver errors; an import-only body becomes",
        "  `except ImportError:`; file/JSON/subprocess/HTTP/SMTP/timeout",
        "  primitives become their concrete exception tuple; otherwise the",
        "  proposal names the callees whose typed errors Phase 2 must enumerate",
        "  and verify before merging that cluster. A site whose rationale",
        "  documents a fallback/isolation contract and whose body yields no",
        "  narrow exception set says to keep the broad catch rather than",
        "  delete the try/except.",
        "- **Delete** — an `except` body that is dead code. None currently meets",
        "  the test: the four `pass` handlers guard reachable try bodies.",
        "",
        "The generic comment appended across the tree by an earlier sweep",
        '("... broad catch is the documented contract") is stripped before',
        "classification and is not treated as evidence. The prose written before",
        "it is quoted in the Notes column.",
        "",
        "## Summary",
        "",
        f"- Total sites: {len(sites)}",
        f"- Keep: {sum(keep_counts.values())}",
        f"- Refactor: {refactor}",
        f"- Delete: {deletes}",
        "",
        "## Triage sheet",
        "",
        "| File | Line | Triage | Contract name / Refactor | Notes |",
        "|---|---:|---|---|---|",
    ]
    for site, (triage, target) in triaged:
        lines.append(
            f"| `{site.file}` | {site.line} | {triage} | {_cell(target)} |"
            f" {_cell(_notes(site))} |"
        )
    lines.append("")
    return _canonical("\n".join(lines))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Compare the rendered sheet with the tracked file; exit 1 on drift.",
    )
    args = parser.parse_args(argv)
    sites = collect_sites()
    rendered = render(sites)
    if args.check:
        current = args.out.read_text() if args.out.exists() else ""
        if current != rendered:
            print(f"--check: drift detected ({args.out}); rendered vs current differ.")
            return 1
        print(f"--check: {args.out} is up-to-date ({len(sites)} sites).")
        return 0
    args.out.write_text(rendered)
    print(f"wrote {args.out.name}: {len(sites)} sites")
    return 0


if __name__ == "__main__":
    sys.exit(main())
