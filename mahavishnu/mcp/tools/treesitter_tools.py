"""MCP tools for tree-sitter - real-time analysis focused.

These tools provide fast, cached code analysis for Mahavishnu's
orchestration workflows. Unlike Session-Buddy's storage-focused tools,
these focus on real-time parsing with content-hash caching.

Tools:
- mahavishnu_treesitter_parse: Parse a file with caching
- mahavishnu_treesitter_extract_symbols: Extract symbols from parsed file
- mahavishnu_treesitter_find_usages: Find symbol usages (planned)
- mahavishnu_treesitter_query: Custom tree-sitter queries (planned)
- mahavishnu_treesitter_batch_analyze: Analyze multiple files
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from mcp_common.fastmcp import FastMCP

logger = logging.getLogger(__name__)

#: Failures of reading one candidate file while grepping for symbol usages:
#: filesystem errors (``OSError``) and undecodable file contents
#: (``UnicodeDecodeError``, a ``ValueError`` subclass). Unexpected errors
#: propagate.
_USAGE_READ_ERRORS: tuple[type[Exception], ...] = (OSError, UnicodeDecodeError)

# Global parser instance (shared cache)
_parser: Any = None


def _get_parser():
    """Get or create the global parser instance."""
    global _parser
    if _parser is None:
        from mcp_common.parsing.tree_sitter import TreeSitterParser

        _parser = TreeSitterParser()
    return _parser


def _ensure_grammar_loaded(language: str) -> bool:
    """Ensure grammar is loaded for the given language."""
    from mcp_common.parsing.tree_sitter import SupportedLanguage, ensure_language_loaded

    try:
        lang = SupportedLanguage(language.lower())
        return ensure_language_loaded(lang)
    except ValueError:
        return False


def _resolve_search_directory(search_directory: str | None, path: Path) -> Path:
    """Resolve the directory to search for usages.

    Defaults to the definition file's own directory.
    """
    return Path(search_directory) if search_directory else path.parent


def _locate_symbol(result: Any, symbol_name: str) -> tuple[bool, Any]:
    """Locate ``symbol_name`` among the parsed symbols.

    Returns ``(found, symbol)``; ``symbol`` is ``None`` when the name
    is absent.
    """
    for symbol in result.symbols:
        if symbol.name == symbol_name:
            return True, symbol
    return False, None


def _search_extension_for_language(lang: Any) -> str:
    """Return the file extension to search for the detected language."""
    extensions = {
        "python": ".py",
        "go": ".go",
        "javascript": ".js",
        "typescript": ".ts",
    }
    return extensions.get(lang.value, ".py")


def _collect_symbol_usages(
    search_dir: Path,
    path: Path,
    symbol_name: str,
    ext: str,
) -> list[dict[str, Any]]:
    """Grep the search directory for the lines that mention the symbol."""
    usages: list[dict[str, Any]] = []
    for candidate in search_dir.glob(f"**/*{ext}"):
        if candidate == path:
            continue
        try:
            content = candidate.read_text()
            if symbol_name in content:
                # Find line numbers
                for i, line in enumerate(content.split("\n"), 1):
                    if symbol_name in line:
                        usages.append(
                            {
                                "file": str(candidate),
                                "line": i,
                                "context": line.strip()[:80],
                            }
                        )
        except _USAGE_READ_ERRORS as e:  # unreadable/undecodable file; skip
            logger.debug("Tree-sitter pattern match skipped: %s", e)
            continue
    return usages


def _build_find_usages_result(
    path: Path,
    symbol: Any,
    symbol_name: str,
    usages: list[dict[str, Any]],
) -> dict[str, Any]:
    """Assemble the find-usages success payload."""
    return {
        "success": True,
        "symbol_name": symbol_name,
        "definition": {
            "file": str(path),
            "line_start": symbol.line_start if symbol else None,
            "line_end": symbol.line_end if symbol else None,
            "kind": symbol.kind.value if symbol else None,
        }
        if symbol
        else None,
        "usages": usages[:50],  # Limit results
        "total_usages": len(usages),
    }


def register_treesitter_tools(mcp: FastMCP) -> None:
    """Register 5 tree-sitter tools for Mahavishnu.

    Structural C901 suppression: FastMCP's ``@mcp.tool()`` decorator
    requires each tool function to be defined inline so it can introspect
    the function name and signature for the MCP tool schema. The 5 tools
    registered here are intentionally kept inline; the complexity is the
    cost of the FastMCP API contract, not bad code.

    Args:
        mcp: FastMCP server instance
    """

    @mcp.tool()
    async def mahavishnu_treesitter_parse(
        file_path: str,
        language: str | None = None,
    ) -> dict[str, Any]:
        """Parse a source code file with caching."""
        from mcp_common.parsing.tree_sitter import SupportedLanguage

        try:
            parser = _get_parser()
            path = Path(file_path)

            # Determine language
            if language:
                try:
                    lang = SupportedLanguage(language.lower())
                except ValueError:
                    lang = SupportedLanguage.UNKNOWN
            else:
                lang = parser.detect_language(path)

            # Load grammar if needed
            if lang != SupportedLanguage.UNKNOWN:
                _ensure_grammar_loaded(lang.value)

            # Parse the file
            result = await parser.parse_file(path, language=lang)

            return {
                "success": result.success,
                "file_path": result.file_path,
                "language": result.language.value,
                "symbols_count": len(result.symbols),
                "imports_count": len(result.imports),
                "relationships_count": len(result.relationships),
                "parse_time_ms": round(result.parse_time_ms, 2),
                "from_cache": result.from_cache,
                "error_node_count": result.error_node_count,
                "error": result.error,
            }

        except Exception as e:  # MCP tool error handler — broad catch is the documented contract  # noqa: BLE001, RUF100
            logger.error(f"Failed to parse file: {e}")
            return {
                "success": False,
                "file_path": file_path,
                "error": str(e),
            }

    @mcp.tool()
    async def mahavishnu_treesitter_extract_symbols(
        file_path: str,
        symbol_kinds: list[str] | None = None,
    ) -> dict[str, Any]:
        """Extract symbols from a parsed file."""
        from mcp_common.parsing.tree_sitter import SupportedLanguage

        try:
            parser = _get_parser()
            path = Path(file_path)
            lang = parser.detect_language(path)

            if lang != SupportedLanguage.UNKNOWN:
                _ensure_grammar_loaded(lang.value)

            result = await parser.parse_file(path)

            # Filter symbols
            symbols = result.symbols
            if symbol_kinds:
                symbols = [s for s in symbols if s.kind.value in symbol_kinds]

            return {
                "success": result.success,
                "file_path": file_path,
                "language": result.language.value,
                "total_symbols": len(result.symbols),
                "filtered_symbols": len(symbols),
                "symbols": [
                    {
                        "name": s.name,
                        "kind": s.kind.value,
                        "line_start": s.line_start,
                        "line_end": s.line_end,
                        "column_start": s.column_start,
                        "column_end": s.column_end,
                        "signature": s.signature,
                        "docstring": s.docstring[:100] + "..."
                        if s.docstring and len(s.docstring) > 100
                        else s.docstring,
                        "modifiers": list(s.modifiers),
                        "parameters": [
                            {"name": p.get("name", ""), "type": p.get("type", "")}
                            for p in s.parameters
                        ],
                        "return_type": s.return_type,
                        "parent": s.parent_context,
                    }
                    for s in symbols
                ],
                "from_cache": result.from_cache,
                "error": result.error,
            }

        except Exception as e:  # MCP tool error handler — broad catch is the documented contract  # noqa: BLE001, RUF100
            logger.error(f"Failed to extract symbols: {e}")
            return {
                "success": False,
                "file_path": file_path,
                "error": str(e),
                "symbols": [],
            }

    @mcp.tool()
    async def mahavishnu_treesitter_find_usages(
        file_path: str,
        symbol_name: str,
        search_directory: str | None = None,
    ) -> dict[str, Any]:
        """Find usages of a symbol across files."""
        try:
            parser = _get_parser()
            path = Path(file_path)

            # Determine search directory
            search_dir = _resolve_search_directory(search_directory, path)

            # Parse the definition file first
            result = await parser.parse_file(path)
            if not result.success:
                return {
                    "success": False,
                    "error": f"Failed to parse definition file: {result.error}",
                    "symbol_name": symbol_name,
                }

            # Find the symbol in the definition
            symbol_found, symbol = _locate_symbol(result, symbol_name)
            if not symbol_found:
                return {
                    "success": True,
                    "symbol_name": symbol_name,
                    "definition": None,
                    "usages": [],
                    "message": f"Symbol '{symbol_name}' not found in {file_path}",
                }

            # Get files to search based on language
            ext = _search_extension_for_language(parser.detect_language(path))

            # Search for usages (basic implementation - grep for symbol name)
            usages = _collect_symbol_usages(search_dir, path, symbol_name, ext)

            return _build_find_usages_result(path, symbol, symbol_name, usages)

        except Exception as e:  # MCP tool error handler — broad catch is the documented contract  # noqa: BLE001, RUF100
            logger.error(f"Failed to find usages: {e}")
            return {
                "success": False,
                "symbol_name": symbol_name,
                "error": str(e),
                "usages": [],
            }

    @mcp.tool()
    async def mahavishnu_treesitter_query(
        file_path: str,
        query: str,
    ) -> dict[str, Any]:
        """Run a custom tree-sitter query (S-expression format)."""
        try:
            parser = _get_parser()
            path = Path(file_path)
            lang = parser.detect_language(path)

            if lang.value == "unknown":
                return {
                    "success": False,
                    "error": "Unknown language",
                    "matches": [],
                }

            _ensure_grammar_loaded(lang.value)

            result = await parser.parse_file(path)
            if not result.success:
                return {
                    "success": False,
                    "error": result.error,
                    "matches": [],
                }

            # Basic query implementation
            # For now, return a message that custom queries need full implementation
            return {
                "success": True,
                "file_path": file_path,
                "query": query,
                "matches": [],
                "message": "Custom tree-sitter queries require direct tree-sitter API access",
                "tip": "Use mahavishnu_treesitter_extract_symbols with symbol_kinds filter instead",
            }

        except Exception as e:  # MCP tool error handler — broad catch is the documented contract  # noqa: BLE001, RUF100
            logger.error(f"Failed to run query: {e}")
            return {
                "success": False,
                "file_path": file_path,
                "query": query,
                "error": str(e),
                "matches": [],
            }

    @mcp.tool()
    async def mahavishnu_treesitter_batch_analyze(
        directory: str,
        file_pattern: str = "**/*.py",
        max_files: int = 100,
    ) -> dict[str, Any]:
        """Batch analyze multiple files in a directory."""
        try:
            parser = _get_parser()
            dir_path = Path(directory)
            files = list(dir_path.glob(file_pattern))[:max_files]

            results = []
            total_symbols = 0
            total_imports = 0
            cache_hits = 0
            errors = []

            for file_path in files:
                if not file_path.is_file():
                    continue

                try:
                    result = await parser.parse_file(file_path)
                    total_symbols += len(result.symbols)
                    total_imports += len(result.imports)
                    if result.from_cache:
                        cache_hits += 1

                    results.append(
                        {
                            "file": str(file_path.relative_to(dir_path)),
                            "symbols": len(result.symbols),
                            "imports": len(result.imports),
                            "cached": result.from_cache,
                            "parse_time_ms": round(result.parse_time_ms, 2),
                            "error_nodes": result.error_node_count,
                        }
                    )

                    if not result.success:
                        errors.append(
                            {
                                "file": str(file_path.relative_to(dir_path)),
                                "error": result.error,
                            }
                        )

                except Exception as e:  # per-file parse may raise any IO/parser error; recorded and skipped  # MCP tool error handler — broad catch is the documented contract  # noqa: BLE001, RUF100
                    errors.append(
                        {
                            "file": str(file_path.relative_to(dir_path)),
                            "error": str(e),
                        }
                    )

            # Get cache stats
            cache_stats = parser.get_cache_stats()

            return {
                "success": True,
                "directory": str(dir_path),
                "file_pattern": file_pattern,
                "files_analyzed": len(results),
                "total_symbols": total_symbols,
                "total_imports": total_imports,
                "cache_hit_rate": cache_stats.get("hit_rate", 0),
                "cache_hits": cache_hits,
                "results": results,
                "errors": errors[:10],  # Limit error list
                "error_count": len(errors),
            }

        except Exception as e:  # MCP tool error handler — broad catch is the documented contract  # noqa: BLE001, RUF100
            logger.error(f"Failed to batch analyze: {e}")
            return {
                "success": False,
                "directory": directory,
                "error": str(e),
                "results": [],
            }

    @mcp.tool()
    async def mahavishnu_treesitter_cache_stats() -> dict[str, Any]:
        """Get cache statistics for the tree-sitter parser."""
        try:
            parser = _get_parser()
            stats = parser.get_cache_stats()
            return {
                "success": True,
                **stats,
            }
        except Exception as e:  # MCP tool error handler — broad catch is the documented contract  # noqa: BLE001, RUF100
            return {
                "success": False,
                "error": str(e),
            }

    @mcp.tool()
    async def mahavishnu_treesitter_clear_cache() -> dict[str, Any]:
        """Clear the tree-sitter parse cache."""
        try:
            parser = _get_parser()
            count = parser.clear_cache()
            return {
                "success": True,
                "entries_cleared": count,
            }
        except Exception as e:  # MCP tool error handler — broad catch is the documented contract  # noqa: BLE001, RUF100
            return {
                "success": False,
                "error": str(e),
            }
