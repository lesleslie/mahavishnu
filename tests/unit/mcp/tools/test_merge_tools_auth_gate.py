"""Auth-gate enforcement for the ``mahavishnu_merge_to_main`` MCP tool.

Source-inspection test: the ``@require_mcp_auth`` decorator cannot be
observed at runtime once FastMCP has wrapped the tool, so this module
asserts the invariant statically.

The gate names ``Permission.EXECUTE_MERGE_PIPELINE``. That permission
documents the capability — it does not authorise it, because the
caller's identity is a caller-supplied argument. The tool's *absence* of
a push parameter is the actual defence, and ``test_merge_tools.py`` pins
that.
"""

from __future__ import annotations

import ast
import inspect

import pytest

from mahavishnu.core.permissions import Permission
import mahavishnu.mcp.tools.merge_tools as merge_tools_module

TOOL_NAMES = ("mahavishnu_merge_to_main",)


def _module_source() -> str:
    return inspect.getsource(merge_tools_module)


def _tool_functions() -> dict[str, ast.AsyncFunctionDef]:
    tree = ast.parse(_module_source())
    return {
        node.name: node
        for node in ast.walk(tree)
        if isinstance(node, ast.AsyncFunctionDef) and node.name in TOOL_NAMES
    }


def _decorator_names(node: ast.AsyncFunctionDef) -> list[str]:
    names: list[str] = []
    for dec in node.decorator_list:
        target = dec.func if isinstance(dec, ast.Call) else dec
        if isinstance(target, ast.Name):
            names.append(target.id)
        elif isinstance(target, ast.Attribute):
            names.append(target.attr)
    return names


class TestAuthGate:
    def test_the_tool_is_defined_exactly_once(self) -> None:
        """Raw source contract: the tool is defined once."""
        source = _module_source()
        for name in TOOL_NAMES:
            assert source.count(f"async def {name}") == 1, (
                f"{name} not defined exactly once"
            )

    def test_the_tool_carries_require_mcp_auth(self) -> None:
        """The tool is gated by the auth decorator."""
        functions = _tool_functions()
        for name in TOOL_NAMES:
            assert name in functions, f"{name} not found in module AST"
            decorators = _decorator_names(functions[name])
            assert "mcp" in decorators or "tool" in decorators, (
                f"{name} must be registered with @mcp.tool()"
            )
            assert "require_mcp_auth" in decorators, (
                f"{name} must carry @require_mcp_auth"
            )

    def test_the_gate_asks_for_the_merge_permission(self) -> None:
        """The gate names ``Permission.EXECUTE_MERGE_PIPELINE``."""
        functions = _tool_functions()
        for name in TOOL_NAMES:
            node = functions[name]
            permissions: list[str] = []
            for dec in node.decorator_list:
                if not isinstance(dec, ast.Call):
                    continue
                func = dec.func
                if not (isinstance(func, ast.Name) and func.id == "require_mcp_auth"):
                    continue
                for keyword in dec.keywords:
                    if keyword.arg != "required_permission":
                        continue
                    value = keyword.value
                    if isinstance(value, ast.Attribute):
                        permissions.append(value.attr)
            assert permissions == ["EXECUTE_MERGE_PIPELINE"], (
                f"{name} must require Permission.EXECUTE_MERGE_PIPELINE, "
                f"got {permissions}"
            )
            assert hasattr(Permission, "EXECUTE_MERGE_PIPELINE")

    def test_the_tool_takes_a_user_id(self) -> None:
        """The decorator reads the caller's identity from a ``user_id`` argument."""
        functions = _tool_functions()
        for name in TOOL_NAMES:
            args = [arg.arg for arg in functions[name].args.args]
            assert "user_id" in args, f"{name} must accept a user_id argument"


@pytest.mark.unit
def test_the_permission_member_exists() -> None:
    """``EXECUTE_MERGE_PIPELINE`` is a registered permission value."""
    assert Permission.EXECUTE_MERGE_PIPELINE == "execute_merge_pipeline"
