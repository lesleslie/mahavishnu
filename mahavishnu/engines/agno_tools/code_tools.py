"""Code analysis tools for Agno agents.

These tools provide code analysis capabilities including complexity analysis,
semantic code search, and function signature extraction.

All tools use Agno's native @tool decorator for seamless integration.
The actual implementations are separate functions for testing.
"""

from __future__ import annotations

import ast
import logging
from typing import TYPE_CHECKING, Any

from agno.tools import tool

from mahavishnu.core.errors import AgnoError, ErrorCode
from mahavishnu.engines.agno_tools.file_tools import _validate_path

if TYPE_CHECKING:
    from pathlib import Path

logger = logging.getLogger(__name__)

#: Reading/parsing one Python file can fail on an unreadable or undecodable
#: file (``OSError``; ``UnicodeDecodeError`` is a ``ValueError``),
#: ``ast.parse`` rejecting the source with ``ValueError``, or a source too
#: deeply nested for the parser (``RecursionError``).
_ANALYZE_FILE_ERRORS: tuple[type[Exception], ...] = (
    OSError,
    ValueError,
    RecursionError,
)

#: Searching a file can hit the same read/decode failures and a path that
#: cannot be expressed relative to the search root (``ValueError``).
_SEARCH_FILE_ERRORS: tuple[type[Exception], ...] = (OSError, ValueError)


def _get_python_files(repo_path: Path) -> list[Path]:
    """Get all Python files in a repository.

    Args:
        repo_path: Path to the repository

    Returns:
        List of Python file paths
    """
    python_files = []
    blocked = {
        ".git",
        ".hg",
        ".svn",
        "__pycache__",
        "node_modules",
        ".venv",
        "venv",
        ".tox",
    }

    for path in repo_path.rglob("*.py"):
        if not any(blocked in str(path) for blocked in blocked):
            python_files.append(path)

    return python_files


def _count_loc(lines: list[str]) -> int:
    """Count lines of code (excluding blank lines and comments)."""
    loc = 0
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            loc += 1
    return loc


def _extract_imports(node: ast.Import | ast.ImportFrom, result: dict[str, Any]) -> None:
    """Append imported module names to ``result['imports']`` and bump the count."""
    if isinstance(node, ast.ImportFrom) and node.module:
        result["imports"].append(node.module)
    elif isinstance(node, ast.Import):
        for alias in node.names:
            result["imports"].append(alias.name)
    result["complexity"]["imports"] += 1


def _cyclomatic_complexity(node: ast.AST) -> int:
    """Compute a cyclomatic complexity estimate for an AST node."""
    complexity = 1
    for child in ast.walk(node):
        if isinstance(child, ast.If | ast.For | ast.While | ast.ExceptHandler):
            complexity += 1
        elif isinstance(child, ast.BoolOp):
            complexity += len(child.values) - 1
        elif isinstance(child, ast.comprehension):
            complexity += 1
            if child.ifs:
                complexity += len(child.ifs)
    return complexity


def _extract_function(
    node: ast.FunctionDef | ast.AsyncFunctionDef, result: dict[str, Any]
) -> None:
    """Extract one function definition into ``result`` and flag high complexity."""
    func_info = {
        "name": node.name,
        "line": node.lineno,
        "args": [arg.arg for arg in node.args.args],
        "decorators": [
            d.id if isinstance(d, ast.Name) else str(d) for d in node.decorator_list
        ],
        "is_async": isinstance(node, ast.AsyncFunctionDef),
        "docstring": ast.get_docstring(node) or "",
    }

    complexity = _cyclomatic_complexity(node)
    func_info["complexity"] = complexity

    if complexity > 10:
        result["issues"].append(
            {
                "type": "high_complexity",
                "location": f"{node.name}:{node.lineno}",
                "message": (
                    f"Function '{node.name}' has high cyclomatic complexity ({complexity})"
                ),
                "severity": "warning",
            }
        )

    result["functions"].append(func_info)
    result["complexity"]["functions"] += 1


def _extract_class(node: ast.ClassDef, result: dict[str, Any]) -> None:
    """Extract one class definition into ``result`` (including method names)."""
    class_info = {
        "name": node.name,
        "line": node.lineno,
        "bases": [
            base.id if isinstance(base, ast.Name) else str(base) for base in node.bases
        ],
        "methods": [],
        "docstring": ast.get_docstring(node) or "",
    }

    for item in node.body:
        if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef):
            class_info["methods"].append(item.name)

    result["classes"].append(class_info)
    result["complexity"]["classes"] += 1


def _record_syntax_error(
    file_path: Path, error: SyntaxError, result: dict[str, Any]
) -> None:
    """Append a SyntaxError issue to ``result``."""
    result["issues"].append(
        {
            "type": "syntax_error",
            "location": f"{file_path}:{error.lineno}",
            "message": str(error.msg),
            "severity": "error",
        }
    )


def _record_parse_error(
    file_path: Path, error: Exception, result: dict[str, Any]
) -> None:
    """Append a generic parse-error issue to ``result``."""
    result["issues"].append(
        {
            "type": "parse_error",
            "location": str(file_path),
            "message": str(error),
            "severity": "error",
        }
    )


def _walk_and_extract(tree: ast.AST, result: dict[str, Any]) -> None:
    """Walk ``tree`` and dispatch each node to the right extractor."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import | ast.ImportFrom):
            _extract_imports(node, result)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            _extract_function(node, result)
        elif isinstance(node, ast.ClassDef):
            _extract_class(node, result)


def _flag_large_file(file_path: Path, result: dict[str, Any]) -> None:
    """Add a large_file info issue when LOC exceeds 500."""
    if result["complexity"]["loc"] > 500:
        result["issues"].append(
            {
                "type": "large_file",
                "location": str(file_path),
                "message": f"File is large ({result['complexity']['loc']} LOC)",
                "severity": "info",
            }
        )


def _analyze_python_file(file_path: Path) -> dict[str, Any]:
    """Analyze a single Python file.

    Args:
        file_path: Path to the Python file

    Returns:
        Analysis results dict
    """
    result: dict[str, Any] = {
        "file": str(file_path),
        "functions": [],
        "classes": [],
        "imports": [],
        "complexity": {
            "lines": 0,
            "loc": 0,  # Lines of code (excluding comments/blanks)
            "functions": 0,
            "classes": 0,
            "imports": 0,
        },
        "issues": [],
    }

    try:
        content = file_path.read_text(encoding="utf-8")
        lines = content.splitlines()
        result["complexity"]["lines"] = len(lines)
        result["complexity"]["loc"] = _count_loc(lines)

        tree = ast.parse(content)
        _walk_and_extract(tree, result)
        _flag_large_file(file_path, result)

    except SyntaxError as e:
        _record_syntax_error(file_path, e, result)
    except _ANALYZE_FILE_ERRORS as e:
        _record_parse_error(file_path, e, result)

    return result


# ============================================================================
# Implementation Functions (for direct testing)
# ============================================================================


def _analyze_code_impl(file_path: str) -> dict[str, Any]:
    """Analyze code file for complexity and issues - implementation.

    Args:
        file_path: Path to the code file to analyze

    Returns:
        Dict with analysis results including:
        - functions: List of function info
        - classes: List of class info
        - imports: List of imported modules
        - complexity: Metrics (lines, loc, functions, classes, imports)
        - issues: List of detected issues

    Raises:
        AgnoError: If analysis fails
    """
    # ``_validate_path`` is the same defense-in-depth guard
    # ``_search_code_impl`` uses: it detects traversal in the raw input,
    # resolves symlinks and ``..``, refuses anything outside the allowed
    # base directories, and refuses the blocked ones. Without it an agent
    # could name any path on the host and have it read and analysed.
    path = _validate_path(file_path)

    if not path.exists():
        raise AgnoError(
            f"File not found: {file_path}",
            error_code=ErrorCode.AGNO_TOOL_EXECUTION_ERROR,
            details={"file_path": file_path},
        )

    if not path.is_file():
        raise AgnoError(
            f"Not a file: {file_path}",
            error_code=ErrorCode.AGNO_TOOL_EXECUTION_ERROR,
            details={"file_path": file_path},
        )

    # Currently only support Python
    if path.suffix != ".py":
        raise AgnoError(
            f"Only Python files are supported for analysis: {file_path}",
            error_code=ErrorCode.AGNO_TOOL_EXECUTION_ERROR,
            details={"file_path": file_path, "extension": path.suffix},
        )

    result = _analyze_python_file(path)
    logger.debug(f"Analyzed code: {file_path}")
    return result


def _search_code_impl(query: str, repo_path: str) -> list[dict[str, Any]]:
    """Search for code patterns in a repository - implementation.

    Args:
        query: Search query (keyword or pattern)
        repo_path: Path to the repository root, or to a single file
            within it

    Returns:
        List of matches with file, line number, and context

    Raises:
        AgnoError: If search fails, or the path is outside the
            configured allowed base directories
    """
    # ``_validate_path`` is the same defense-in-depth guard the file
    # tools use: raw-traversal detection, symlink-resolving
    # normalization, an allowed-base-directory check, and the blocked
    # sensitive-directory list. Without it this tool would let an agent
    # read any file on the host by naming it -- and the file-path case
    # below widened that to non-Python files too.
    path = _validate_path(repo_path)

    if not path.exists():
        raise AgnoError(
            f"Repository not found: {repo_path}",
            error_code=ErrorCode.AGNO_TOOL_EXECUTION_ERROR,
            details={"repo_path": repo_path},
        )

    if not path.is_dir():
        # The tool's contract is a *repository*, so a file path stays an
        # error -- but an agent routinely hands this tool a file it just
        # read instead of the repository root, and a bare "not a
        # directory" leaves it stuck. Name the directory to use so the
        # agent can recover on its next turn.
        hint = (
            f" Pass the containing directory ({path.parent}) instead."
            if path.is_file()
            else ""
        )
        raise AgnoError(
            f"Not a directory: {repo_path}.{hint}",
            error_code=ErrorCode.AGNO_TOOL_EXECUTION_ERROR,
            details={"repo_path": repo_path},
        )

    base = path
    files = _get_python_files(path)

    results = []
    query_lower = query.lower()

    # Search Python files
    for py_file in files:
        try:
            content = py_file.read_text(encoding="utf-8")
            lines = content.splitlines()

            for line_num, line in enumerate(lines, start=1):
                if query_lower in line.lower():
                    # Get context (surrounding lines)
                    context_start = max(0, line_num - 3)
                    context_end = min(len(lines), line_num + 2)
                    context = lines[context_start:context_end]

                    results.append(
                        {
                            "file": str(py_file.relative_to(base)),
                            "line": line_num,
                            "match": line.strip(),
                            "context": context,
                        }
                    )

        except _SEARCH_FILE_ERRORS as e:
            logger.debug(f"Error reading {py_file}: {e}")
            continue

    # Sort by file path
    results.sort(key=lambda x: (x["file"], x["line"]))

    logger.debug(f"Found {len(results)} matches for '{query}' in {repo_path}")
    return results


def _extract_ast_args(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> tuple[list, dict]:
    args: list[str] = []
    defaults: dict[str, str | None] = {}
    default_offset = len(node.args.args) - len(node.args.defaults)
    for i, arg in enumerate(node.args.args):
        args.append(arg.arg)
        if i >= default_offset:
            default = node.args.defaults[i - default_offset]
            defaults[arg.arg] = ast.unparse(default) if default else None
    if node.args.vararg:
        args.append(f"*{node.args.vararg.arg}")
    if node.args.kwarg:
        args.append(f"**{node.args.kwarg.arg}")
    return args, defaults


def _extract_ast_decorators(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    decorators = []
    for dec in node.decorator_list:
        if isinstance(dec, ast.Name):
            decorators.append(dec.id)
        elif isinstance(dec, ast.Attribute):
            decorators.append(ast.unparse(dec))
        else:
            decorators.append(str(dec))
    return decorators


def _get_function_signature_impl(file_path: str, function_name: str) -> dict[str, Any]:
    """Get function signature from a code file - implementation."""
    # Guarded for the same reason as ``_analyze_code_impl``: an agent-
    # reachable path argument must go through the traversal, symlink,
    # allowed-base-dir and blocked-path checks before it is read.
    path = _validate_path(file_path)

    if not path.exists():
        raise AgnoError(
            f"File not found: {file_path}",
            error_code=ErrorCode.AGNO_TOOL_EXECUTION_ERROR,
            details={"file_path": file_path},
        )
    if path.suffix != ".py":
        raise AgnoError(
            f"Only Python files are supported: {file_path}",
            error_code=ErrorCode.AGNO_TOOL_EXECUTION_ERROR,
            details={"file_path": file_path},
        )

    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
            and node.name == function_name
        ):
            args, defaults = _extract_ast_args(node)
            decorators = _extract_ast_decorators(node)
            return_annotation = ast.unparse(node.returns) if node.returns else None
            logger.debug(f"Extracted signature for {function_name} from {file_path}")
            return {
                "name": node.name,
                "args": args,
                "defaults": defaults,
                "return_annotation": return_annotation,
                "docstring": ast.get_docstring(node) or "",
                "decorators": decorators,
                "is_async": isinstance(node, ast.AsyncFunctionDef),
                "line": node.lineno,
            }

    raise AgnoError(
        f"Function '{function_name}' not found in {file_path}",
        error_code=ErrorCode.AGNO_TOOL_EXECUTION_ERROR,
        details={"file_path": file_path, "function_name": function_name},
    )


# ============================================================================
# Agno Tool Definitions
# ============================================================================


@tool(
    name="analyze_code",
    description="Analyze code for complexity, structure, and potential issues",
    instructions="Use this tool to analyze Python code files. Returns complexity metrics, function/class info, and issues.",
)
def analyze_code(file_path: str) -> dict[str, Any]:
    """Analyze code file for complexity and issues.

    Args:
        file_path: Path to the code file to analyze

    Returns:
        Dict with analysis results
    """
    return _analyze_code_impl(file_path)


@tool(
    name="search_code",
    description="Search for code patterns in a repository",
    instructions="Use this tool to search for code by pattern or keyword. Returns matching files and line numbers.",
)
def search_code(query: str, repo_path: str) -> list[dict[str, Any]]:
    """Search for code patterns in a repository.

    Args:
        query: Search query (keyword or pattern)
        repo_path: Path to the repository root

    Returns:
        List of matches with file, line number, and context
    """
    return _search_code_impl(query, repo_path)


@tool(
    name="get_function_signature",
    description="Get the signature of a function in a code file",
    instructions="Use this tool to extract function signatures including parameters, return type, and docstring.",
)
def get_function_signature(file_path: str, function_name: str) -> dict[str, Any]:
    """Get function signature from a code file.

    Args:
        file_path: Path to the code file
        function_name: Name of the function to extract

    Returns:
        Dict with function signature info
    """
    return _get_function_signature_impl(file_path, function_name)


__all__ = [
    # Implementation functions (for testing)
    "_analyze_code_impl",
    "_get_function_signature_impl",
    "_search_code_impl",
    # Agno tools (for agent use)
    "analyze_code",
    "get_function_signature",
    "search_code",
]
