"""Tests for the tool-alias inventory generator.

# Implements: REQ-MCPTD-008

The generator's interesting behaviour is its *resolution* rule: a markdown
reference names a namespace (``mcp__mahavishnu__``) while the registered
name carries the component prefix (``mahavishnu_pool_route_execute``).
Getting that rule wrong in either direction produces a false defect or a
missed one, and both look like a working tool.
"""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from check_mcp_tool_surface import Surface, ToolRecord
from generate_tool_alias_inventory import (
    Reference,
    discover_tools_contracts,
    render,
    resolves,
    scan_markdown,
)


def _surface(**tools: list[str]) -> Surface:
    """A Surface serving the given tool names per server."""
    surface = Surface()
    for server, names in tools.items():
        surface.tools[server] = [
            ToolRecord(
                name=name,
                description="d",
                signature="",
                server=server,
            )
            for name in names
        ]
    return surface


class TestResolution:
    """A reference resolves against the server it names."""

    def test_a_bare_name_resolves(self) -> None:
        surface = _surface(mahavishnu=["discover_tools", "get_health"])
        assert resolves(Reference("mahavishnu", "get_health", "", 0), surface)

    def test_a_component_prefixed_name_resolves(self) -> None:
        surface = _surface(mahavishnu=["mahavishnu_pool_route_execute"])
        assert resolves(Reference("mahavishnu", "pool_route_execute", "", 0), surface)

    def test_an_unknown_tool_does_not_resolve(self) -> None:
        surface = _surface(mahavishnu=["mahavishnu_pool_route_execute"])
        assert not resolves(Reference("mahavishnu", "pool_execute", "", 0), surface)

    def test_a_tool_on_another_server_does_not_resolve(self) -> None:
        surface = _surface(mahavishnu=["mahavishnu_pool_route_execute"])
        assert not resolves(Reference("akosha", "pool_route_execute", "", 0), surface)

    def test_an_unreachable_server_resolves_nothing(self) -> None:
        surface = _surface(mahavishnu=["get_health"])
        assert not resolves(Reference("oneiric", "oneiric_get_adapter", "", 0), surface)

    def test_the_prefix_is_per_component(self) -> None:
        surface = _surface(akosha=["akosha_search_code_patterns"])
        assert resolves(Reference("akosha", "search_code_patterns", "", 0), surface)
        assert not resolves(
            Reference("akosha", "mahavishnu_search_code_patterns", "", 0), surface
        )


class TestContracts:
    """Each server's discover_tools shape is classified."""

    def test_the_envelope_is_recognised(self) -> None:
        surface = _surface(mahavishnu=["discover_tools"])
        surface.tools["mahavishnu"][0].signature = "capability:null|query:null"
        assert discover_tools_contracts(surface)["mahavishnu"] == (
            "envelope (query, capability)"
        )

    def test_the_list_shape_is_recognised(self) -> None:
        surface = _surface(akosha=["discover_tools"])
        surface.tools["akosha"][0].signature = "query:null"
        assert discover_tools_contracts(surface)["akosha"] == "list (query)"

    def test_a_server_without_the_tool_is_reported(self) -> None:
        surface = _surface(oneiric=["oneiric_get_adapter"])
        assert discover_tools_contracts(surface)["oneiric"] == "not served"


class TestScan:
    """The corpus scan finds references and their line numbers."""

    def test_a_reference_is_found_with_its_line(self, tmp_path: Path) -> None:
        (tmp_path / "acme").mkdir()
        (tmp_path / "acme" / ".claude").mkdir()
        skills = tmp_path / "acme" / ".claude" / "skills"
        skills.mkdir()
        (skills / "SKILL.md").write_text(
            "intro\n\nmcp__mahavishnu__mahavishnu_pool_route_execute(prompt='x')\n",
            encoding="utf-8",
        )
        scan = scan_markdown(tmp_path)
        assert len(scan.references) == 1
        assert scan.references[0].server == "mahavishnu"
        assert scan.references[0].tool == "mahavishnu_pool_route_execute"
        assert scan.references[0].line == 3

    def test_a_component_without_claude_is_skipped(self, tmp_path: Path) -> None:
        (tmp_path / "acme").mkdir()
        (tmp_path / "acme" / "README.md").write_text(
            "mcp__mahavishnu__get_health", encoding="utf-8"
        )
        assert scan_markdown(tmp_path).references == []


class TestRender:
    """The rendered document reports broken references and nothing else."""

    def _document(self, surface: Surface, scan) -> str:
        return render(surface, scan, "test", "2026-11-28")

    def test_a_broken_reference_is_reported(self, tmp_path: Path) -> None:
        surface = _surface(mahavishnu=["get_health"])
        scan = scan_markdown(tmp_path)
        scan.references.append(Reference("mahavishnu", "pool_execute", "a/b.md", 7))
        document = self._document(surface, scan)
        assert "mcp__mahavishnu__pool_execute" in document
        assert "broken_references: 1" in document

    def test_a_resolved_reference_is_not_reported(self, tmp_path: Path) -> None:
        surface = _surface(mahavishnu=["mahavishnu_pool_route_execute"])
        scan = scan_markdown(tmp_path)
        scan.references.append(
            Reference("mahavishnu", "pool_route_execute", "a/b.md", 7)
        )
        document = self._document(surface, scan)
        assert "broken_references: 0" in document
        assert "None. Every tool named in the estate is served." in document

    def test_an_unreferenced_tool_is_information_not_a_defect(
        self, tmp_path: Path
    ) -> None:
        surface = _surface(mahavishnu=["get_health", "get_liveness"])
        document = self._document(surface, scan_markdown(tmp_path))
        assert "broken_references: 0" in document
        assert "Informational." in document

    def test_a_missing_fleet_root_is_an_error(self) -> None:
        with pytest.raises(FileNotFoundError):
            scan_markdown(Path("/nonexistent"))
