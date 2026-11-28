"""Auth-gate enforcement for the ``mahavishnu_get_bodai_status`` MCP tool.

Source-inspection test: the ``@require_mcp_auth`` decorator cannot be
observed at runtime once FastMCP has wrapped the tool, so this module
asserts the invariant statically. If the decorator were removed from the
tool, this test fails.

The AST walk pairs the tool with both its ``@mcp.tool`` registration and a
``@require_mcp_auth(required_permission=Permission.READ_EVENT_BUS)``
decorator. Counting decorator applications alone would pass if a decorator
were moved onto the wrong function; the AST check would not.
"""

from __future__ import annotations

import ast
import inspect

import pytest

from mahavishnu.core.permissions import Permission
import mahavishnu.mcp.tools.bodai_activity_tools as bodai_activity_tools_module

TOOL_NAMES = ("mahavishnu_get_bodai_status",)


def _module_source() -> str:
    return inspect.getsource(bodai_activity_tools_module)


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

    def test_the_gate_asks_for_the_event_bus_permission(self) -> None:
        """The gate names ``Permission.READ_EVENT_BUS`` — not a wildcard."""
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
            assert permissions == ["READ_EVENT_BUS"], (
                f"{name} must require Permission.READ_EVENT_BUS, got {permissions}"
            )
            assert hasattr(Permission, "READ_EVENT_BUS")

    def test_the_tool_takes_a_user_id(self) -> None:
        """The decorator reads the caller's identity from a ``user_id`` argument."""
        functions = _tool_functions()
        for name in TOOL_NAMES:
            args = [arg.arg for arg in functions[name].args.args]
            assert "user_id" in args, f"{name} must accept a user_id argument"


@pytest.mark.unit
def test_the_permission_member_exists() -> None:
    """``READ_EVENT_BUS`` is a registered permission value."""
    assert Permission.READ_EVENT_BUS == "read_event_bus"
