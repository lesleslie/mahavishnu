"""Static check: no ``Any`` in the event-bus tool's I/O.

The "No ``Any``" rule in ``CLAUDE.md`` is aimed at *tool inputs and
orchestration state*: an untyped parameter or return makes the JSON shape
invisible to static analysis, so a missing or extra key is only found at
runtime.

Scope note — this module checks the **tool's** signature (parameters and
return annotation), not every literal in the file. The house
``register_*_tools(mcp, rbac_manager: Any | None = None)`` signature uses
``Any`` for the registration plumbing, which is not a tool input; every
sibling module in ``mahavishnu/mcp/tools/`` uses that same signature. The
jot module can afford a whole-file scan because it has no ``register_*``
function at all.
"""

from __future__ import annotations

import asyncio
import inspect
from typing import Any

import pytest

from mahavishnu.mcp.tools import bodai_activity_tools

TOOL_NAMES = ("mahavishnu_get_bodai_status",)


@pytest.mark.parametrize("tool_name", TOOL_NAMES)
def test_tool_signature_has_no_any(tool_name: str) -> None:
    """No ``Any`` in the tool's parameters or return type.

    The tool is an inline closure inside ``register_bodai_activity_tools``,
    so it is never a module attribute. It has to be reached through the
    registered surface — otherwise this test degenerates into a grep
    for the function's name and never inspects a signature at all.
    """
    from fastmcp import FastMCP

    from mahavishnu.mcp.tools.bodai_activity_tools import (
        register_bodai_activity_tools,
    )

    async def _registered() -> Any:
        mcp = FastMCP(name="test-no-any")
        register_bodai_activity_tools(mcp)
        return next(t for t in await mcp.list_tools() if t.name == tool_name)

    tool = asyncio.run(_registered())

    sig = inspect.signature(tool.fn)
    assert sig.parameters, "the tool must declare parameters"
    for name, param in sig.parameters.items():
        if param.annotation is inspect.Parameter.empty:
            pytest.fail(f"{tool_name}: parameter {name!r} has no annotation")
        if "Any" in str(param.annotation):
            pytest.fail(f"{tool_name}: parameter {name!r} annotated with Any")
    if sig.return_annotation is inspect.Signature.empty:
        pytest.fail(f"{tool_name}: missing return annotation")
    if "Any" in str(sig.return_annotation):
        pytest.fail(
            f"{tool_name}: return type annotated with Any: {sig.return_annotation}"
        )


def test_the_return_typed_dict_declares_the_denial_envelope() -> None:
    """The declared output schema admits the auth gate's denial keys.

    FastMCP projects a tool's return value onto its declared schema. The
    gate answers a denial with ``status`` / ``error`` / ``error_code``,
    so a schema without them would strip the envelope. ``NotRequired``
    keys are excluded from ``__required_keys__``, so they are checked
    against the full hint set instead.
    """
    from typing import get_type_hints

    hints = get_type_hints(bodai_activity_tools.BodaiActivityDict)
    for key in ("status", "error_code"):
        assert key in hints, f"BodaiActivityDict must declare {key!r}"
        assert "Any" not in str(hints[key]), f"{key} must not be Any"


def test_tool_return_type_is_a_typeddict() -> None:
    """The tool's return shape is a TypedDict, so the keys are checked."""
    from typing import get_type_hints

    hints = get_type_hints(bodai_activity_tools.collect_bodai_activity)
    return_type = hints["return"]
    # A TypedDict is a plain class at runtime, not a generic alias, so
    # ``get_origin`` returns None. ``__required_keys__`` is the marker.
    assert hasattr(return_type, "__required_keys__"), (
        "collect_bodai_activity must return a TypedDict"
    )


def test_the_output_schema_makes_the_denial_keys_optional() -> None:
    """The served output schema does not require the denial keys.

    ``typing.TypedDict.__required_keys__`` cannot be the lens here: under
    ``from __future__ import annotations`` the annotations are strings and
    ``NotRequired`` is not honoured, so every key looks required. The
    schema FastMCP actually serves is the contract that matters, and it
    is built by pydantic, which does honour ``NotRequired``.
    """
    import asyncio

    from fastmcp import FastMCP

    from mahavishnu.mcp.tools.bodai_activity_tools import (
        register_bodai_activity_tools,
    )

    async def _schema() -> dict[str, Any]:
        mcp = FastMCP(name="test-output-schema")
        register_bodai_activity_tools(mcp)
        tool = next(
            t for t in await mcp.list_tools() if t.name == "mahavishnu_get_bodai_status"
        )
        return tool.output_schema

    schema = asyncio.run(_schema())

    assert set(schema["required"]) == {
        "sources",
        "envelope_count",
        "bus_reachable",
    }
    assert {"status", "error_code"} <= set(schema["properties"])


def test_no_any_in_the_tool_i_o_types() -> None:
    """The TypedDict projections carry no ``Any``."""
    from typing import get_type_hints

    for name in ("BodaiEventDict", "SourceActivityDict", "BodaiActivityDict"):
        typed_dict = getattr(bodai_activity_tools, name)
        hints = get_type_hints(typed_dict)
        for field, field_type in hints.items():
            assert "Any" not in str(field_type), (
                f"{name}.{field} is annotated with Any: {field_type}"
            )
