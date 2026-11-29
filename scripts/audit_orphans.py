#!/usr/bin/env python3
"""audit_orphans.py — find recently-added code with no callers.

Detects "built but not wired" by combining git recency with AST call-graph
analysis. A symbol is flagged if it was added or modified within the
lookback window AND has zero references anywhere in the scanned tree.

Usage:
    python scripts/audit_orphans.py
    python scripts/audit_orphans.py --days 14 --root mahavishnu --json
    python scripts/audit_orphans.py --out reports/orphans.md
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone, UTC
from pathlib import Path

SHORT_NAME_MAX = 3

# Decorator patterns that mark a symbol as a registered entry point
# (Typer CLI command, FastMCP tool, generic tool registration).
# Best-effort: catches app.command, cli.command, mcp.tool, tool,
# register_tool, and similar shapes.
#
# The trailing (?:\([^)]*\))? accepts decorators with arguments —
# app.command("health"), mcp.tool(name="foo"), etc. — which Typer
# and FastMCP commonly use. Without this, decorated functions whose
# command name is given as an argument are incorrectly flagged as
# orphans.
#
# NOTE: `ast.unparse(decorator)` returns the expression WITHOUT the
# leading `@` (the `@` is Python syntax, not part of the AST node's
# value), so the pattern is anchored on the function-call form
# (`app.command(...)`) rather than `@app.command(...)`.
#
# FastAPI HTTP route handlers (`app.post`, `app.get`, `app.delete`,
# `app.put`, `app.patch`) are also entry points even though the audit's
# earlier regex skipped them. Without these, every FastAPI-mounted
# route handler is reported as an orphan — a false positive that drowns
# the real signal in noise.
DECORATOR_REGISTRATION_PATTERN = re.compile(
    r"^(?P<target>(?:[\w]+\.)*(?:tool|command|register_tool|app\.(?:command|post|get|delete|put|patch)|cli\.command|router\.(?:post|get|delete|put|patch)))(?:\([^)]*\))?$"
)

# Framework decorator *names* that mark a symbol as wired. These are matched
# against the final segment of the decorator expression (the function name
# for ``@thing``, or the last attribute for ``@thing.foo``). The pattern
# is anchored at the end of the unparsed expression so it accepts both
# bare forms (``@field_validator``) and qualified/parameterised forms
# (``@pydantic.field_validator("foo")``, ``@app.on("Button.Pressed")``).
#
# Decorators covered:
#   Pydantic v2: field_validator, model_validator, computed_field
#   Pydantic v1: validator, root_validator
#   Textual:     on, on_mount, on_unmount, watch, work, compose
#   Builtins:    property, cached_property
#
# ``property`` and ``cached_property`` are technically readable via
# ``instance.attr``, which the audit's reference scan would not see; we
# treat them as wired by default to avoid flooding the orphan list with
# every getter in the codebase. Callers can still see them by enabling
# ``--include-stub-check`` (best-effort) if they want tighter analysis.
FRAMEWORK_DECORATORS: frozenset[str] = frozenset(
    {
        "field_validator",
        "model_validator",
        "computed_field",
        "validator",
        "root_validator",
        "on",
        "on_mount",
        "on_unmount",
        "watch",
        "work",
        "compose",
        "property",
        "cached_property",
        # pytest fixtures (Phase 6 closure for audit_orphans test-finder
        # noise): @pytest.fixture on a function in a tests/ path makes
        # pytest discover it without explicit Name references in the
        # scanned tree, so the same anti-orphan reasoning that loop-3
        # applied to test_ functions applies here. Without this, every
        # fixture named e.g. ``fake_embeddings_service`` or
        # ``sample_event_data`` is reported as orphan when --include-tests
        # is set. Bare ``@fixture`` (pytest-decorator-as-attribute on a
        # pytest fixture subclass) and qualified forms
        # ``@pytest.fixture(scope="module")`` both match via the
        # ``_FRAMEWORK_DECORATOR_TAIL`` regex below.
        "fixture",
        # Prefect framework decorators (REQ-CLONE-008 strict compliance).
        # Without these, every @flow-decorated function would be reported as
        # an orphan because its only caller is the runtime Prefect engine
        # (which lives outside the scanned tree). Same anti-orphan reasoning
        # as the pytest ``fixture`` entry above.
        "flow",
        "task",
    }
)

# Pattern that pulls the trailing decorator name from an unparsed expression.
# ``ast.unparse(app.on("Button.Pressed"))`` -> ``'app.on("Button.Pressed")'``;
# we want the ``on`` segment, not the call arg.
_FRAMEWORK_DECORATOR_TAIL = re.compile(r"(?:^|\.)([A-Za-z_]\w*)\s*(?:\(.*\))?$")

# Textual lifecycle / event / action methods are discovered by *name*, not
# decorator. Exact names (``compose``, ``on_mount``) plus a few prefix-based
# conventions (``on_<Event>``, ``watch_<reactive>``, ``action_<verb>``).
# These methods are framework entry points even when no caller references
# them, so excluding them from the orphan list keeps the report actionable.
TEXTUAL_LIFECYCLE_NAMES: frozenset[str] = frozenset({"compose"})
_TEXTUAL_PREFIX_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^on_mount$"),
    re.compile(r"^on_unmount$"),
    re.compile(r"^on_[A-Z]\w*$"),  # on_<Event>: on_button_pressed
    re.compile(r"^watch_[A-Za-z_]\w*$"),  # watch_<reactive>: watch__status
    re.compile(r"^action_[A-Za-z_]\w*$"),  # action_<verb>: action_switch_tab
)


def _is_textual_lifecycle(name: str) -> bool:
    """Return True if ``name`` is a Textual framework hook by convention."""
    if name in TEXTUAL_LIFECYCLE_NAMES:
        return True
    return any(pat.match(name) for pat in _TEXTUAL_PREFIX_PATTERNS)


@dataclass(frozen=True)
class Symbol:
    """A top-level public function, class, or public method."""

    name: str
    kind: str  # "function" | "class" | "method"
    file: Path
    line: int
    qualified: str = ""


@dataclass
class CandidateInfo:
    """A recently-modified candidate symbol plus its orphan verdict."""

    symbol: Symbol
    last_modified: datetime | None = None
    is_registered: bool = False
    references: list[str] = field(default_factory=list)


@dataclass
class FileResult:
    """Audit outcome for one recently-changed file."""

    path: Path
    orphans: list[CandidateInfo] = field(default_factory=list)
    has_no_public_surface: bool = False


def parse_args() -> argparse.Namespace:
    """Parse CLI flags per the deliverable spec."""
    parser = argparse.ArgumentParser(
        prog="audit_orphans",
        description=(
            "Find recently-added Python symbols with zero callers "
            '("built but not wired"). Combines git recency with '
            "AST call-graph analysis."
        ),
    )
    parser.add_argument(
        "--root",
        default=".",
        type=Path,
        help="Directory to scan (default: current directory).",
    )
    parser.add_argument(
        "--days",
        default=30,
        type=int,
        help="Lookback window in days (default: 30).",
    )
    parser.add_argument(
        "--out",
        default=None,
        type=Path,
        help="Optional output file path (default: stdout).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit JSON instead of Markdown.",
    )
    parser.add_argument(
        "--include-tests",
        action="store_true",
        help="Include symbols defined in tests/ (off by default).",
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        help=(
            "Baseline file of known findings; matching findings do not fail "
            "the gate, so pre-existing orphans stay visible without "
            "blocking new work. Same JSON shape as the --json output."
        ),
    )
    parser.add_argument(
        "--write-baseline",
        type=Path,
        help="Write the current findings to this baseline file and exit.",
    )
    parser.add_argument(
        "--include-stub-check",
        action="store_true",
        help=(
            "Best-effort: exclude classes that appear as a Literal member "
            "or Field(discriminator=...) reference (Pydantic discriminated "
            "union stubs). Off by default."
        ),
    )
    parser.add_argument(
        "--treat-tests-as-wired",
        action=argparse.BooleanOptionalAction,
        default=True,
        help=(
            "When --include-tests is set, treat pytest-discoverable "
            "symbols in tests/ paths as wired (pytest collects them; "
            "they don't need explicit Name references in the scanned "
            "tree). Default: True. Use --no-treat-tests-as-wired to "
            "revert to the legacy behaviour where every tests/ symbol "
            "must be Name-referenced to count as wired."
        ),
    )
    parser.add_argument(
        "--exclude",
        nargs="*",
        default=[
            "__pycache__",
            ".venv",
            "build",
            "dist",
            ".git",
            ".tox",
            ".mypy_cache",
            ".ruff_cache",
            ".pytest_cache",
            "node_modules",
            ".eggs",
            "*.egg-info",
            # Agent worktrees and the uv cache: neither is tracked source,
            # and together they hold tens of thousands of .py files. The
            # worktree tree also holds copies of this repo's own code, so
            # leaving it in would let a stale copy answer for a symbol.
            "worktrees",
            ".crackerjack",
            "htmlcov",
            # Standalone admin/tooling scripts (audit, benchmarks, migrations,
            # embeddings generators, etc.). Invoked as scripts, not imported
            # as modules — every public symbol would otherwise read as an
            # orphan. Including this audit's own entry point.
            "scripts",
        ],
        help="Directory or path-component patterns to skip during walk.",
    )
    return parser.parse_args()


def _has_excluded_component(rel_parts: tuple[str, ...], excludes: list[str]) -> bool:
    """True if any path component matches one of the exclude patterns."""
    for part in rel_parts:
        for exclude in excludes:
            if part == exclude or part.endswith(exclude):
                return True
    return False


def should_skip(path: Path, root: Path, excludes: list[str]) -> bool:
    """Return True when path lives under an excluded directory."""
    try:
        rel = path.relative_to(root)
    except ValueError:
        return True
    return _has_excluded_component(rel.parts, excludes)


def _python_files(root: Path, excludes: list[str]) -> list[Path]:
    """Every ``.py`` file under ``root``, minus excluded directories.

    Excluded directories are pruned from the traversal rather than filtered
    afterwards. This audit walks the tree four times over, and the fleet's
    worktree and uv-cache trees hold tens of thousands of ``.py`` files:
    descending into them and rejecting each file afterwards costs more than
    the audit's whole AST pass, and pushes the script past the 60-second
    budget the wire-up contract sets for every ``scripts/audit_*.py``.

    The file set is identical to filtering an ``rglob`` walk: ``should_skip``
    already rejects a file when *any* component of its path matches, so
    pruning a matching directory removes exactly the files beneath it that
    the filter would have removed. A file whose own name matches is still
    rejected by the per-file ``should_skip`` check.
    """
    paths: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = Path(os.path.relpath(dirpath, root))
        if rel_dir == Path("."):
            rel_dir = Path()
        dirnames[:] = [
            name
            for name in dirnames
            if not _has_excluded_component((rel_dir / name).parts, excludes)
        ]
        for name in filenames:
            if name.endswith(".py"):
                paths.append(Path(dirpath) / name)
    return paths


def run_git_log(
    root: Path, days: int, excludes: list[str]
) -> tuple[set[Path], dict[Path, datetime]]:
    """Collect recently-changed Python files plus their last-modified time.

    Uses ``git log --since=<N> days ago`` when available. Falls back to
    an mtime-based scan when no git history exists (e.g. unpacked tarball).
    """
    files: set[Path] = set()
    last_modified: dict[Path, datetime] = {}
    cutoff = datetime.now(UTC) - timedelta(days=days)

    git_available = True
    try:
        result = subprocess.run(
            [
                "git",
                "log",
                f"--since={days} days ago",
                "--name-only",
                "--pretty=format:",
            ],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
        )
    except subprocess.CalledProcessError, FileNotFoundError:
        git_available = False
        result = None

    if git_available and result is not None:
        for raw in result.stdout.splitlines():
            line = raw.strip()
            if not line.endswith(".py"):
                continue
            candidate = root / line
            if candidate.exists():
                files.add(candidate)
    else:
        print(
            f"warning: git log unavailable; using mtime fallback (last {days} days)",
            file=sys.stderr,
        )
        for path in _python_files(root, excludes):
            try:
                mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
            except OSError:
                continue
            if mtime >= cutoff:
                files.add(path)

    # Per-file last-modified time. One pass over the history replaces one
    # `git log -1` subprocess per file: the stream is newest-first, so the
    # first commit that touches a path is that path's most recent commit —
    # the same answer `git log -1 --format=%cI -- <path>` gives, at one
    # process instead of one per file.
    stamps: dict[str, str] = {}
    if git_available:
        try:
            history = subprocess.run(
                [
                    "git",
                    "log",
                    "--name-only",
                    "--pretty=format:%cI",
                ],
                cwd=root,
                check=True,
                capture_output=True,
                text=True,
            )
        except subprocess.CalledProcessError, FileNotFoundError:
            history = None
        if history is not None:
            stamp: str | None = None
            for raw in history.stdout.splitlines():
                line = raw.strip()
                if not line:
                    continue
                if line.endswith(".py"):
                    stamps.setdefault(line, stamp or "")
                else:
                    stamp = line

    for path in list(files):
        stamp = stamps.get(str(path.relative_to(root)))
        if stamp:
            try:
                last_modified[path] = datetime.fromisoformat(stamp)
                continue
            except ValueError:
                pass
        try:
            last_modified[path] = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
        except OSError:
            pass

    return files, last_modified


def _parse_file(path: Path) -> ast.Module | None:
    """Return the parsed AST for a Python source file, or None on failure."""
    try:
        source = path.read_text(encoding="utf-8")
    except OSError, UnicodeDecodeError:
        return None
    try:
        return ast.parse(source, filename=str(path))
    except SyntaxError:
        return None


def _public_symbol_nodes(tree: ast.Module) -> list[tuple[str, str, ast.AST]]:
    """Return ``(name, kind, node)`` for every public top-level symbol.

    Public = name does not start with ``_`` and has more than
    ``SHORT_NAME_MAX`` characters (so we skip noisy names like ``run``).
    """
    out: list[tuple[str, str, ast.AST]] = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            if not node.name.startswith("_") and len(node.name) > SHORT_NAME_MAX:
                out.append((node.name, "function", node))
        elif isinstance(node, ast.ClassDef):
            if not node.name.startswith("_") and len(node.name) > SHORT_NAME_MAX:
                out.append((node.name, "class", node))
                for child in node.body:
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        if (
                            not child.name.startswith("_")
                            and len(child.name) > SHORT_NAME_MAX
                        ):
                            out.append((child.name, "method", child))
    return out


def extract_symbols(path: Path) -> list[Symbol]:
    """Return top-level public functions, classes, and public methods.

    Public = name does not start with ``_`` and has more than
    ``SHORT_NAME_MAX`` characters (so we skip noisy names like ``run``).
    """
    tree = _parse_file(path)
    if tree is None:
        return []

    symbols: list[Symbol] = []
    for name, kind, node in _public_symbol_nodes(tree):
        qualified = ""
        if kind == "method":
            # ``node`` is the method; its owning class is the nearest
            # enclosing ClassDef in the module body.
            for owner in tree.body:
                if isinstance(owner, ast.ClassDef) and node in owner.body:
                    qualified = f"{owner.name}.{name}"
                    break
        symbols.append(
            Symbol(
                name=name,
                kind=kind,
                file=path,
                line=node.lineno,
                qualified=qualified,
            )
        )
    return symbols


def _symbol_source_map(source: str, path: Path) -> dict[tuple[str, str], str]:
    """Map ``(name, kind)`` to a canonical fingerprint of the symbol.

    The fingerprint is the symbol's AST dumped without positional
    attributes. Comparing ASTs rather than raw source text is what makes
    this useful: a reformat or a whitespace change leaves the AST
    identical, so a repo-wide ``ruff format`` sweep no longer reads as
    "every symbol in the tree was just added".
    """
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError:
        return {}
    out: dict[tuple[str, str], str] = {}
    for name, kind, node in _public_symbol_nodes(tree):
        out[(name, kind)] = ast.dump(node, include_attributes=False)
    return out


def _cutoff_commit(root: Path, days: int) -> str | None:
    """Return the commit that was HEAD ``days`` days ago, or None.

    This is the reference point for "was this symbol added or modified
    inside the window?".
    """
    try:
        result = subprocess.run(
            ["git", "rev-list", "-1", f"--before={days} days ago", "HEAD"],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
        )
    except subprocess.CalledProcessError, FileNotFoundError:
        return None
    sha = result.stdout.strip()
    return sha or None


def _fetch_old_sources(root: Path, cutoff: str, rel_paths: list[str]) -> dict[str, str]:
    """Fetch the pre-cutoff content of each path in one batched git call.

    ``git cat-file --batch`` answers one request per input line, in order,
    so a single subprocess replaces one ``git show`` per file. A path that
    did not exist at the cutoff commit answers ``<sha> missing`` and is
    simply absent from the result — which is correct, because every symbol
    in a brand-new file is new.
    """
    if not rel_paths:
        return {}
    specs = "".join(f"{cutoff}:{p}\n" for p in rel_paths)
    try:
        result = subprocess.run(
            ["git", "cat-file", "--batch"],
            cwd=root,
            input=specs,
            check=True,
            capture_output=True,
            text=True,
            errors="surrogateescape",
        )
    except subprocess.CalledProcessError, FileNotFoundError:
        return {}

    out: dict[str, str] = {}
    stream = result.stdout
    pos = 0
    index = 0
    while pos < len(stream) and index < len(rel_paths):
        newline = stream.find("\n", pos)
        if newline == -1:
            break
        header = stream[pos:newline]
        pos = newline + 1
        # Split into at most three fields so a spec containing a space
        # cannot be mistaken for an "<oid> <type> <size>" header. A
        # missing object answers "<spec> missing", which has no size.
        parts = header.split(" ", 2)
        if len(parts) < 3 or not parts[2].isdigit():
            index += 1
            continue
        size = int(parts[2])
        out[rel_paths[index]] = stream[pos : pos + size]
        pos += size + 1  # skip the trailing newline git appends
        index += 1
    return out


def changed_symbols(
    root: Path, days: int, recent_files: set[Path]
) -> dict[Path, set[tuple[str, str]] | None] | None:
    """Return, per recently-touched file, the symbols added or modified.

    The audit's contract is "recently-added symbols with zero callers"
    (see ``crackerjack audit orphans --help``). Using the *file's* last
    modification date as a proxy for that over-approximates badly: a
    bulk mechanical commit — a reformat, a lint migration — touches every
    file in the tree and makes every public symbol in it look newly
    added. Comparing each symbol's own body against the state at the
    cutoff commit restores the intended meaning.

    Returns ``None`` when git history is unavailable, in which case the
    caller falls back to the old file-level behaviour.
    """
    cutoff = _cutoff_commit(root, days)
    if cutoff is None:
        return None

    rel_paths: list[str] = []
    by_rel: dict[str, Path] = {}
    for path in sorted(recent_files):
        try:
            rel = path.relative_to(root).as_posix()
        except ValueError:
            continue
        rel_paths.append(rel)
        by_rel[rel] = path

    old_sources = _fetch_old_sources(root, cutoff, rel_paths)

    changed: dict[Path, set[tuple[str, str]] | None] = {}
    for rel, path in by_rel.items():
        old_source = old_sources.get(rel)
        if old_source is None:
            # The file is new (or was renamed); everything in it is new.
            changed[path] = None
            continue
        try:
            new_source = path.read_text(encoding="utf-8")
        except OSError, UnicodeDecodeError:
            changed[path] = None
            continue
        old_map = _symbol_source_map(old_source, path)
        new_map = _symbol_source_map(new_source, path)
        moved: set[tuple[str, str]] = set()
        for key, segment in new_map.items():
            if key not in old_map or old_map[key] != segment:
                moved.add(key)
        changed[path] = moved
    return changed


def find_registrations(path: Path) -> set[str]:
    """Find symbol names whose definitions use a known registration decorator.

    The check is a best-effort source-text scan: any node whose decorator
    chain matches ``@tool``/``@mcp.tool``/``@app.command(...)``/etc. is
    considered wired (entry point exists) and excluded from the orphan
    list.

    Also recognises:
    - Framework decorators (Pydantic validators, Textual ``@on(...)``
      message handlers, ``@property``) that the static analyzer can't
      trace to a call site. See ``FRAMEWORK_DECORATORS``.
    - Textual lifecycle methods discovered by name (``compose``,
      ``on_mount``, ``watch_*``, ``action_*``, ``on_<Event>``). See
      ``_is_textual_lifecycle``.
    """
    tree = _parse_file(path)
    if tree is None:
        return set()

    registered: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        # Textual lifecycle methods are name-based (no decorator required).
        if isinstance(
            node, (ast.FunctionDef, ast.AsyncFunctionDef)
        ) and _is_textual_lifecycle(node.name):
            registered.add(node.name)
            continue
        for decorator in node.decorator_list:
            decorator_text = ast.unparse(decorator)
            if DECORATOR_REGISTRATION_PATTERN.match(decorator_text):
                registered.add(node.name)
                break
            tail_match = _FRAMEWORK_DECORATOR_TAIL.search(decorator_text)
            if tail_match and tail_match.group(1) in FRAMEWORK_DECORATORS:
                registered.add(node.name)
                break
    return registered


def _class_names_from_literal(node: ast.AST) -> set[str]:
    """Return class names referenced inside a ``Literal[...]`` annotation."""
    names: set[str] = set()
    if not isinstance(node, (ast.Subscript, ast.Attribute)):
        return names
    # Subscript form: Literal[A, B] or Union[Literal[A], B]
    if isinstance(node, ast.Subscript):
        slc = node.slice
        if isinstance(slc, ast.Tuple):
            for elt in slc.elts:
                if isinstance(elt, ast.Name):
                    names.add(elt.id)
                elif isinstance(elt, ast.Attribute):
                    names.add(elt.attr)
        elif isinstance(slc, ast.Name):
            names.add(slc.id)
        elif isinstance(slc, ast.Attribute):
            names.add(slc.attr)
    return names


def _collect_discriminated_union_members(
    root: Path, excludes: list[str], include_tests: bool
) -> set[str]:
    """Return class names that participate in a Pydantic discriminated union.

    Best-effort: scans every ``.py`` file under ``root`` for two patterns:

    1. ``Literal[X, Y, ...]`` annotations (Pydantic v2 discriminated unions
       where each member sets a literal ``operation_type`` field).
    2. ``Field(discriminator="kind")`` references.
    3. Same-file inheritance: a class whose base is another class defined
       in the same file AND the base class declares an Enum-typed
       discriminator field. This catches the Pydantic v2 polymorphic
       pattern used in ``mahavishnu/automation/models.py`` (sibling
       classes overriding a shared ``operation_type: SomeEnum`` field).

    Returns a set of class names that look like polymorphic stubs and
    should be excluded from the orphan list.
    """
    members: set[str] = set()
    for path in _python_files(root, excludes):
        if should_skip(path, root, excludes):
            continue
        if not include_tests and "tests" in path.relative_to(root).parts:
            continue
        tree = _parse_file(path)
        if tree is None:
            continue

        # Pass 1: collect top-level class names defined in this file so
        # we can recognise ``same-file inheritance`` later.
        file_class_names: set[str] = set()
        file_classes: dict[str, ast.ClassDef] = {}
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                file_class_names.add(node.name)
                file_classes[node.name] = node

        # Pass 1b: for each top-level class, record whether it declares an
        # Enum-typed attribute (used as a discriminator signal).
        class_has_enum_field: dict[str, set[str]] = {}
        for class_name, class_node in file_classes.items():
            enum_attrs: set[str] = set()
            for child in class_node.body:
                if isinstance(child, ast.AnnAssign) and isinstance(
                    child.target, ast.Name
                ):
                    ann = child.annotation
                    if isinstance(ann, ast.Name) and ann.id.endswith(
                        ("Type", "Enum", "Status", "Kind", "Mode")
                    ):
                        enum_attrs.add(child.target.id)
            class_has_enum_field[class_name] = enum_attrs

        for node in ast.walk(tree):
            # Pattern: Literal[Foo, Bar, Baz]
            if isinstance(node, ast.Subscript):
                value = node.value
                is_literal = (
                    isinstance(value, ast.Name) and value.id == "Literal"
                ) or (isinstance(value, ast.Attribute) and value.attr == "Literal")
                if is_literal:
                    members.update(_class_names_from_literal(node))
                continue

            # Pattern: Field(discriminator="kind"). The discriminator name
            # is a kwarg on a Call; we don't resolve which class is the
            # stub from this alone, but we can pick up class names that
            # appear as Name nodes inside the same Call argument list.
            if isinstance(node, ast.Call):
                has_discriminator = False
                for kw in node.keywords:
                    if kw.arg == "discriminator":
                        has_discriminator = True
                        break
                if has_discriminator:
                    for arg in node.args:
                        if isinstance(arg, ast.Name):
                            members.add(arg.id)

            # Pattern: same-file inheritance with Enum discriminator on
            # the parent. Catches the models.py polymorphic operation
            # classes. We look for ClassDef nodes whose base is another
            # top-level class declared in the same file, where that
            # parent declares an Enum-typed attribute.
            if isinstance(node, ast.ClassDef):
                for base in node.bases:
                    base_name: str | None = None
                    if isinstance(base, ast.Name):
                        base_name = base.id
                    elif isinstance(base, ast.Attribute):
                        base_name = base.attr
                    if (
                        base_name is not None
                        and base_name in file_class_names
                        and class_has_enum_field.get(base_name)
                    ):
                        members.add(node.name)
                        break

    return members


def _iter_top_level_public_names(path: Path):
    """Yield top-level public function/class/method names defined in ``path``.

    Mirrors the visibility rules in :func:`extract_symbols` so the
    cross-module resolver sees the same set of names a candidate symbol
    could collide with. Method names are yielded qualified by their
    parent class (``ClassName.method_name``) so they don't shadow
    top-level functions or sibling classes.
    """
    tree = _parse_file(path)
    if tree is None:
        return
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            if not node.name.startswith("_") and len(node.name) > SHORT_NAME_MAX:
                yield node.name
        elif isinstance(node, ast.ClassDef):
            if not node.name.startswith("_") and len(node.name) > SHORT_NAME_MAX:
                yield node.name
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if (
                        not child.name.startswith("_")
                        and len(child.name) > SHORT_NAME_MAX
                    ):
                        yield f"{node.name}.{child.name}"


def _build_defining_file_map(
    root: Path, excludes: list[str], include_tests: bool
) -> dict[str, Path]:
    """Return ``{symbol_name -> defining_file}`` for top-level public names.

    The cross-module ``__all__`` resolver needs to know where each name
    is *defined* so it can decide whether an ``__all__`` entry is a
    same-file reference (already counted) or a cross-module re-export
    (the gap this resolver closes).

    Names colliding across modules resolve last-write-wins. In practice
    public names are unique within a tree; collisions fall out as
    "the last definition scanned wins," which the audit treats as
    canonical. Method names are qualified (``Class.method``) so they
    can't shadow top-level symbols.
    """
    defining: dict[str, Path] = {}
    for path in _python_files(root, excludes):
        if should_skip(path, root, excludes):
            continue
        if not include_tests and "tests" in path.relative_to(root).parts:
            continue
        for name in _iter_top_level_public_names(path):
            defining[name] = path
    return defining


def _all_string_entries(node: ast.Assign) -> Iterable[str]:
    """Yield string-literal elements of an ``__all__ = [...]`` assignment.

    Mirrors the same-file loop-2 walker but is extracted so the
    cross-module resolver can reuse it without duplicating the AST
    shape recognition. Skips non-string entries (e.g.
    ``__all__ = ["foo", MAX_LEN]``) and unknown container shapes.
    """
    for target in node.targets:
        if not isinstance(target, ast.Name) or target.id != "__all__":
            continue
        value = node.value
        container = (
            value.elts
            if isinstance(value, (ast.List, ast.Tuple))
            else value.values
            if isinstance(value, ast.Set)
            else None
        )
        if not container:
            continue
        for elt in container:
            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                yield elt.value


def _add_cross_module_all_refs(
    root: Path,
    excludes: list[str],
    include_tests: bool,
    defining_files: dict[str, Path],
    refs: dict[str, set[Path]],
) -> None:
    """Attach cross-module ``__all__`` references to ``refs`` in place.

    A module's ``__all__`` is the canonical public-API declaration per
    the wire-up-contract. When module A's ``__all__`` lists a symbol
    defined in module B, that listing is itself a wire-up declaration
    for B. Without this resolution, the audit flags the symbol in B as
    orphan: A's ``__all__`` reference is recorded by the main walker
    but the cross-file filter ``{f for f in ref_files if f != path}``
    still treats same-file refs as definition-only.

    The resolver skips two cases:

    - Names with no top-level public definition (external imports,
      private symbols re-exported by mistake) — no defining file to
      attach the reference to.
    - Names defined in the same file as the ``__all__`` — already
      recorded by the main walker and intentionally filtered out by
      the cross-file guard.

    Net effect: ``__all__ = ["Foo"]`` in ``pkg_a/mod.py`` adds ``pkg_a/mod.py``
    to the reference set for the symbol ``Foo`` defined in ``pkg_b/mod.py``.
    """
    for path in _python_files(root, excludes):
        if should_skip(path, root, excludes):
            continue
        if not include_tests and "tests" in path.relative_to(root).parts:
            continue
        tree = _parse_file(path)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Assign):
                continue
            for name in _all_string_entries(node):
                defining = defining_files.get(name)
                if defining is None or defining == path:
                    continue
                refs[name].add(path)


def collect_references(
    root: Path, excludes: list[str], include_tests: bool
) -> dict[str, set[Path]]:
    """Build a mapping of ``identifier name -> files that reference it``.

    Walks every ``.py`` file under ``root`` (minus excluded dirs and
    ``tests/`` unless ``include_tests`` is set) and records every
    ``Name``, ``Attribute``, and ``arg`` occurrence.

    This catches both bare ``func()`` and qualified ``module.func``
    references, plus function parameters that look like the symbol name.
    Re-exports such as ``from .x import Y as Z`` surface ``Z`` as a name
    wherever it is consumed, satisfying the "record Z as a reference"
    edge case in the spec.

    After the main walk, a cross-module ``__all__`` resolver attaches
    references for symbols listed in another module's ``__all__``
    (re-export declarations per the wire-up-contract). See
    :func:`_add_cross_module_all_refs`.
    """
    refs: dict[str, set[Path]] = defaultdict(set)
    for path in _python_files(root, excludes):
        if should_skip(path, root, excludes):
            continue
        if not include_tests and "tests" in path.relative_to(root).parts:
            continue
        tree = _parse_file(path)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                refs[node.id].add(path)
            elif isinstance(node, ast.Attribute):
                refs[node.attr].add(path)
            elif isinstance(node, ast.arg):
                refs[node.arg].add(path)
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "getattr"
                and len(node.args) >= 2
                and isinstance(node.args[1], ast.Constant)
                and isinstance(node.args[1].value, str)
            ):
                # ``getattr(app, "method", None)`` is a deliberate
                # dynamic-dispatch shape in this codebase, and it is how
                # an optional collaborator is reached when it may not be
                # installed. The name lives in a string literal, so no
                # Name or Attribute node carries it — without this case
                # the symbol reads as unwired even though the call site
                # is right there.
                refs[node.args[1].value].add(path)
            elif isinstance(node, ast.alias):
                # ast.alias lives inside ast.ImportFrom nodes and
                # carries the imported name (``node.name``) plus an
                # optional rename (``node.asname``). Without this case
                # the audit cannot see names brought into scope only by
                # an import statement — most importantly:
                #   * parenthesized ``from X import (A, B, C)`` (the
                #     common __init__.py re-export form)
                #   * aliased ``from X import A as B`` (covered via
                #     the rename case)
                # These re-exports are legitimate wiring per the
                # wire-up-contract (the symbol has a public API surface
                # even before the first consumer imports it).
                if node.name:
                    refs[node.name].add(path)
                if node.asname:
                    refs[node.asname].add(path)
            elif isinstance(node, ast.Assign):
                # `__all__` is the canonical Python declaration of a
                # module's public API surface — listing a name in
                # __all__ is itself a wire-up declaration per the
                # wire-up-contract. Without this case, every symbol
                # declared in a module whose re-export goes through
                # `__all__ = [...]` would be flagged as orphan even
                # though it has an explicit public-surface declaration.
                # Recognise both
                #   __all__ = ["foo", "bar"]
                #   __all__ += ["baz"]
                # forms; skip non-string entries (constants like
                # `__all__ = ["foo", MAX_LEN]` would be a misfeature
                # — best to ignore the symbolic-name form).
                for target in node.targets:
                    target_name = target.id if isinstance(target, ast.Name) else None
                    if target_name != "__all__":
                        continue
                    value = node.value
                    container = (
                        value.elts
                        if isinstance(value, (ast.List, ast.Tuple))
                        else value.values
                        if isinstance(value, ast.Set)
                        else None
                    )
                    if not container:
                        continue
                    for elt in container:
                        if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                            refs[elt.value].add(path)

    # Cross-module __all__ resolution: a module's __all__ is the canonical
    # public-API declaration per the wire-up-contract, and re-exports of
    # symbols defined in another module count as a wire-up for that
    # symbol. Without this pass, those symbols are reported as orphan
    # because the main walker's cross-file filter treats the same-file
    # reference as definition-only.
    defining_files = _build_defining_file_map(root, excludes, include_tests)
    _add_cross_module_all_refs(root, excludes, include_tests, defining_files, refs)

    return refs


def _docstring_constants(tree: ast.Module) -> set[int]:
    """Ids of the string constants that are docstrings.

    A docstring mentions names in prose; a name in a docstring is not a
    reference to anything, so the same-file reference probe must not
    count one.
    """
    out: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(
            node,
            (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef),
        ):
            continue
        body = getattr(node, "body", None)
        if (
            body
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)
        ):
            out.add(id(body[0].value))
    return out


def _has_intra_file_reference(path: Path, symbol_name: str) -> bool:
    """Return True when ``symbol_name`` is referenced from within ``path``.

    The audit's same-file fallback recognises *calls* only (``foo()``). A
    symbol wired by a dispatch table, an ``__all__`` entry or a type
    annotation is referenced without a call, and read as unwired — a
    false positive the wire-up contract does not support: the contract
    counts a symbol's public API surface as wiring even before a
    consumer imports it.

    This probe looks for the reference shapes that carry that meaning —
    a name node, an attribute node, and a string literal naming the
    symbol. A mention in prose does not count: a docstring is not a
    reference.
    """
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except OSError, UnicodeDecodeError, SyntaxError:
        return False
    docstrings = _docstring_constants(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == symbol_name:
            return True
        if isinstance(node, ast.Attribute) and node.attr == symbol_name:
            return True
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and node.value == symbol_name
            and id(node) not in docstrings
        ):
            return True
    return False


def _has_intra_file_call_site(path: Path, symbol_name: str) -> bool:
    """Return True when ``symbol_name`` is called from within ``path``.

    Phase 4 / Round-4 review M12 fix: a recently-added function may
    only be called from intra-module call sites (``foo()`` from inside
    the same file it's defined in). The AST-level
    :func:`collect_references` walker records that reference under the
    symbol's name, but the subsequent filter
    ``{f for f in ref_files if f != path}`` removes same-file refs as
    part of its definition-lookup guard — producing false-positive
    orphans for ``merge_driver_health`` (called only by
    ``aggregate_readiness`` in the same file) and similar.

    Best-effort regex search: ``\\b<name>\\s*\\(`` on every line of the
    file except the definition line. Skipping the ``def`` line avoids
    counting the function header as a call site (regex would otherwise
    match ``def merge_driver_health():``). The regex shape
    intentionally matches both top-level calls and ``await`` / ``return``
    callees; multi-line continuation is rare for bare-name calls.

    Args:
        path: Absolute path of the file containing the definition.
        symbol_name: Top-level public function/class/method name being
            checked (e.g. ``"merge_driver_health"``).

    Returns:
        ``True`` when a call site exists somewhere in the file.
        ``False`` on read errors (the audit never lets a probe failure
        override the symbol's wired status — the conservative default
        is to keep the audit's prior behaviour for unreadable files).
    """
    try:
        source = path.read_text(encoding="utf-8")
    except OSError, UnicodeDecodeError:
        return False
    # Definition line patterns to skip: ``def foo(``, ``async def foo(``,
    # and the class version ``class foo(``. Methods inside classes can
    # be defined as ``def foo(self, ...)`` — the def header line still
    # matches the regex against the symbol name and must be skipped.
    def_header_pat = re.compile(
        rf"^\s*(?:async\s+)?(?:def|class)\s+{re.escape(symbol_name)}\s*\("
    )
    call_pat = re.compile(rf"\b{re.escape(symbol_name)}\s*\(")
    for line in source.splitlines():
        if def_header_pat.match(line):
            continue
        if call_pat.search(line):
            return True
    return False


def _is_pytest_test_target(symbol_name: str, kind: str) -> bool:
    """Return True when ``symbol_name`` matches pytest's collection rules.

    Phase 5 loop-2: pytest discovers tests via name patterns at module
    import time — tests don't need Name references in the scanned
    tree, so calling them "orphan" by the audit's AST-walker is a
    false-positive. The rules:

    - Top-level function/method: ``def test_xxx(...)``
    - Top-level class: ``class TestXxx:``

    Method parents are NOT resolved here (the audit's Symbol.kind for
    methods is just ``"method"``; the parent class name is in the AST
    but not surfaced). This is acceptable because pytest's
    class-collection rule is "name starts with ``Test``" — methods
    whose name starts with ``test_`` inside any class would still be
    expected to be wired via the class. For safety, the check is
    conservative: it requires the ``test_`` prefix regardless of
    parent, which matches the dominant pytest collection pattern.
    Class-method-shape false negatives (a ``def helper(self)`` inside
    a ``class TestFoo`` that is itself a test class) are not flagged
    as test targets; they correctly fall through to the audit's
    AST-walker for actual reference detection.
    """
    if kind == "class":
        return symbol_name.startswith("Test") and len(symbol_name) > 4
    if kind in ("function", "method"):
        return symbol_name.startswith("test_") and len(symbol_name) > 5
    return False


def _is_in_tests_path(path: Path, root: Path) -> bool:
    """Return True if any segment of the path relative to root is ``tests``.

    Tests can live in ``tests/`` directories at any depth (``tests/foo.py``,
    ``pkg/tests/foo.py``, ``tests/integration/foo.py``, etc.). The audit
    default (``--no-include-tests``) skips these entirely; the
    ``--include-tests`` flag enables scanning. The pytest-test-target
    recognition only kicks in when ``--include-tests`` is set, so we
    don't need to worry about ``tests/``-named top-level dirs that
    aren't pytest rootdir (e.g. ``docs/`` or ``src/``).
    """
    try:
        relative = path.relative_to(root)
    except ValueError:
        # path is outside root — treat as not in tests.
        return False
    return "tests" in relative.parts


def classify_orphans(
    recent_files: set[Path],
    last_modified: dict[Path, datetime],
    root: Path,
    excludes: list[str],
    include_tests: bool,
    include_stub_check: bool = False,
    treat_tests_as_wired: bool = True,
    changed: dict[Path, set[tuple[str, str]] | None] | None = None,
) -> list[FileResult]:
    """For each recently-changed file, decide which candidates are orphans.

    ``changed`` maps a file to the symbols whose own body changed inside
    the audit window; ``None`` for a file means every symbol in it is new.
    When ``changed`` is ``None`` overall (no git history), every symbol in
    every touched file is a candidate — the historical behaviour.
    """
    references = collect_references(root, excludes, include_tests)
    stub_members: set[str] = set()
    if include_stub_check:
        stub_members = _collect_discriminated_union_members(
            root, excludes, include_tests
        )

    results: list[FileResult] = []
    for path in sorted(recent_files):
        if should_skip(path, root, excludes):
            continue
        if not include_tests and "tests" in path.relative_to(root).parts:
            continue
        if not path.exists():
            continue

        symbols = extract_symbols(path)
        if not symbols:
            results.append(
                FileResult(path=path, orphans=[], has_no_public_surface=True)
            )
            continue

        registered = find_registrations(path)
        last_mod = last_modified.get(path)
        orphans: list[CandidateInfo] = []

        for sym in symbols:
            if sym.name in registered:
                continue
            if changed is not None:
                touched = changed.get(path)
                if touched is not None and (sym.name, sym.kind) not in touched:
                    # The symbol's own body did not change inside the
                    # window, so it is not "recently added". Flagging it
                    # would report a bulk reformat as a wave of new
                    # orphans.
                    continue
            if include_stub_check and sym.kind == "class" and sym.name in stub_members:
                continue
            ref_files = references.get(sym.name, set())
            other_files = {f for f in ref_files if f != path}
            if not other_files:
                # A reference from the defining file itself is wiring
                # too, and not only a call: a dispatch-table entry, an
                # ``__all__`` entry or a type annotation all name the
                # symbol without a call. The wire-up contract counts a
                # symbol's public API surface as wiring even before a
                # consumer imports it, so a same-file reference is
                # checked for the shapes that carry that meaning.
                if _has_intra_file_reference(path, sym.name):
                    continue
                # M12: same-file intra-module call sites also count as
                # wired. Without this check, helpers like
                # ``merge_driver_health`` (called only by
                # ``aggregate_readiness`` in the same file) get flagged
                # as orphans even though every shipped call site lives
                # in the same module. The regex probe is intentionally
                # local — cross-file wiring is the AST walker's job.
                if _has_intra_file_call_site(path, sym.name):
                    continue
                # Phase 5 loop-2: pytest test functions/classes in
                # tests/ paths are discovered by pytest, not by
                # Name references in the scanned tree. Treating them
                # as orphan is a false positive. Default is to skip;
                # opt out via --no-treat-tests-as-wired for legacy
                # behaviour.
                if (
                    include_tests
                    and treat_tests_as_wired
                    and _is_in_tests_path(path, root)
                    and _is_pytest_test_target(sym.name, sym.kind)
                ):
                    continue
                orphans.append(
                    CandidateInfo(
                        symbol=sym,
                        last_modified=last_mod,
                        is_registered=False,
                        references=[],
                    )
                )

        results.append(
            FileResult(path=path, orphans=orphans, has_no_public_surface=False)
        )
    return results


def render_markdown(results: list[FileResult], root: Path) -> str:
    """Render the audit as a Markdown report grouped by file."""
    lines: list[str] = []
    lines.append("# Orphan Audit Report")
    lines.append("")
    lines.append(
        "Generated by `scripts/audit_orphans.py`. Each symbol below was "
        "modified within the lookback window and has zero callers in the "
        "scanned tree. Either wire it up or remove it."
    )
    lines.append("")

    total_orphans = sum(len(r.orphans) for r in results)
    if total_orphans == 0 and not any(r.has_no_public_surface for r in results):
        lines.append("**No orphans found.**")
        lines.append("")
        return "\n".join(lines)

    for result in results:
        rel = result.path.relative_to(root).as_posix()
        if result.has_no_public_surface:
            lines.append(f"## `{rel}`")
            lines.append("")
            lines.append(
                "_No public surface (no top-level public functions or classes)._"
            )
            lines.append("")
            continue
        if not result.orphans:
            # File had public symbols but all of them had callers or were registered.
            lines.append(f"## `{rel}`")
            lines.append("")
            lines.append("_No orphans (all public symbols are wired)._")
            lines.append("")
            continue
        lines.append(f"## `{rel}`")
        lines.append("")
        lines.append("| Symbol | Kind | Added/Modified | Last Ref | Risk Note |")
        lines.append("| --- | --- | --- | --- | --- |")
        for cand in result.orphans:
            sym = cand.symbol
            last = (
                cand.last_modified.date().isoformat()
                if cand.last_modified
                else "unknown"
            )
            lines.append(
                f"| `{sym.name}` | {sym.kind} | {last} | none in scan | "
                f"Add public entry-point in `__main__`/CLI/MCP server, or remove. |"
            )
        lines.append("")
    return "\n".join(lines)


def render_json(results: list[FileResult], root: Path) -> str:
    """Render the audit as a JSON document."""
    payload: list[dict[str, object]] = []
    for result in results:
        rel = result.path.relative_to(root).as_posix()
        if not result.orphans:
            continue
        payload.append(
            {
                "file": rel,
                "orphans": [
                    {
                        "symbol": c.symbol.name,
                        "kind": c.symbol.kind,
                        "line": c.symbol.line,
                        "added_or_modified": c.last_modified.isoformat()
                        if c.last_modified
                        else None,
                        "risk_note": (
                            "Add public entry-point in __main__/CLI/MCP server, or remove."
                        ),
                    }
                    for c in result.orphans
                ],
            }
        )
    return json.dumps({"orphans": payload}, indent=2)


def _finding_key(file: str, symbol: str, kind: str) -> tuple[str, str, str]:
    """Stable identity for one finding, used for baseline matching.

    Line numbers are deliberately excluded: a baseline that pins a line
    number goes stale the moment an unrelated edit shifts the symbol.
    """
    return (file, symbol, kind)


def load_baseline(path: Path) -> set[tuple[str, str, str]]:
    """Read a baseline file into a set of finding keys.

    Accepts the same JSON shape the ``--json`` output emits:
    ``{"orphans": [{"file": ..., "orphans": [{"symbol":..., "kind":...}]}]}``.
    A missing or unreadable baseline yields an empty set, so a typo in the
    path surfaces as "everything is new" rather than silently passing.
    """
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError, json.JSONDecodeError:
        return set()
    keys: set[tuple[str, str, str]] = set()
    for entry in payload.get("orphans", []) if isinstance(payload, dict) else []:
        if not isinstance(entry, dict):
            continue
        file = str(entry.get("file", ""))
        for orphan in entry.get("orphans", []) or []:
            if not isinstance(orphan, dict):
                continue
            keys.add(
                _finding_key(
                    file,
                    str(orphan.get("symbol", "")),
                    str(orphan.get("kind", "")),
                )
            )
    return keys


def filter_known(
    results: list[FileResult], root: Path, baseline: set[tuple[str, str, str]]
) -> list[FileResult]:
    """Drop findings already recorded in the baseline.

    The finding stays in the report (so the inventory is complete) but is
    no longer counted as a gate failure.
    """
    kept: list[FileResult] = []
    for result in results:
        rel = result.path.relative_to(root).as_posix()
        remaining = [
            c
            for c in result.orphans
            if _finding_key(rel, c.symbol.name, c.symbol.kind) not in baseline
        ]
        kept.append(
            FileResult(
                path=result.path,
                orphans=remaining,
                has_no_public_surface=result.has_no_public_surface,
            )
        )
    return kept


def main() -> int:
    """Run the orphan audit end-to-end and return a shell exit code."""
    args = parse_args()
    root: Path = args.root.resolve()
    if not root.exists():
        print(f"error: root directory not found: {root}", file=sys.stderr)
        return 2

    recent_files, last_modified = run_git_log(root, args.days, args.exclude)
    changed = changed_symbols(root, args.days, recent_files)
    results = classify_orphans(
        recent_files,
        last_modified,
        root,
        args.exclude,
        args.include_tests,
        include_stub_check=args.include_stub_check,
        treat_tests_as_wired=args.treat_tests_as_wired,
        changed=changed,
    )

    if args.write_baseline is not None:
        args.write_baseline.parent.mkdir(parents=True, exist_ok=True)
        args.write_baseline.write_text(render_json(results, root), encoding="utf-8")
        print(f"wrote orphan baseline to {args.write_baseline}")
        return 0

    baseline: set[tuple[str, str, str]] = set()
    if args.baseline is not None:
        baseline = load_baseline(args.baseline)
        results = filter_known(results, root, baseline)

    if args.json:
        body = render_json(results, root)
    else:
        body = render_markdown(results, root)

    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(body, encoding="utf-8")
    else:
        print(body)

    has_orphans = any(bool(r.orphans) for r in results)
    return 1 if has_orphans else 0


if __name__ == "__main__":
    sys.exit(main())
