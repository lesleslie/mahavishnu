"""Unit tests for mahavishnu.mcp.tool_versions.

The module exposes:
- ``TOOL_VERSIONS`` — dict mapping tool name -> semver string
- ``DEPRECATED_TOOLS`` — dict mapping deprecated tool name -> replacement
- ``get_tool_version(name)``
- ``get_all_tool_versions()``
- ``get_tool_deprecation(name)``
- ``is_tool_deprecated(name)``
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mahavishnu.mcp.tool_versions import (
    DEPRECATED_TOOLS,
    TOOL_VERSIONS,
    get_all_tool_versions,
    get_tool_deprecation,
    get_tool_version,
    is_tool_deprecated,
)

pytestmark = pytest.mark.unit


# =============================================================================
# Constants / Registry shape
# =============================================================================


class TestToolVersionsRegistry:
    """The TOOL_VERSIONS / DEPRECATED_TOOLS registries should be coherent."""

    def test_registry_is_non_empty_mapping(self):
        """The version registry should have many tools mapped."""
        assert isinstance(TOOL_VERSIONS, dict)
        assert len(TOOL_VERSIONS) > 50

    def test_all_values_are_semver_strings(self):
        """Every version value should look like a 3-part semver string."""
        for name, version in TOOL_VERSIONS.items():
            parts = version.split(".")
            assert len(parts) == 3, f"{name} has invalid version {version!r}"
            for p in parts:
                assert p.isdigit(), f"{name} version part {p!r} is not numeric"

    def test_every_tool_on_the_registered_full_surface_is_versioned(self):
        """Registry parity: a registered tool with no TOOL_VERSIONS entry fails.

        ``tests/fixtures/full/tool_names.json`` is the checked-in registered
        FULL surface. Nine tools were previously registered without a version
        (``mahavishnu_pool_route_execute``, ``mahavishnu_pool_spawn``,
        ``mahavishnu_pool_bootstrap``, ``mahavishnu_tasks_handoff_to_workflow``,
        ``mahavishnu_audit_health``, ``mahavishnu_cross_repo_search``,
        ``mahavishnu_dispatch_specialist``, ``mahavishnu_list_specialists``
        and ``mahavishnu_get_publish_url``); this test stops the class from
        growing again.
        """
        fixture = (
            Path(__file__).resolve().parents[2]
            / "tests"
            / "fixtures"
            / "full"
            / "tool_names.json"
        )
        registered = set(json.loads(fixture.read_text(encoding="utf-8")))

        missing = sorted(registered - set(TOOL_VERSIONS))

        assert not missing, f"Registered tools have no TOOL_VERSIONS entry: {missing}"

    def test_the_pool_lane_tools_are_versioned(self):
        """The Phase 5 pool-lane surface has an explicit version contract."""
        expected = {
            "mahavishnu_pool_route_execute": "1.1.0",
            "mahavishnu_pool_monitor": "1.1.0",
            "mahavishnu_pool_spawn": "1.0.0",
            "mahavishnu_pool_bootstrap": "1.0.0",
        }
        for name, version in expected.items():
            assert TOOL_VERSIONS[name] == version

    def test_known_tools_are_registered(self):
        """Several well-known tools should be present in the registry.

        Note: ``adapter_list`` (and the 6 other ``adapter_*`` tools) was
        removed in the Phase 2 migration to Oneiric substrate — see
        ``docs/plans/2026-10-12-adapter-registry-consolidation-to-
        oneiric.md``. Consumers now use ``mcp__oneiric__list_adapters``
        instead.
        """
        expected = {
            "mahavishnu_list_repos",
            "mahavishnu_trigger_workflow",
            "mahavishnu_pool_list",
            "mahavishnu_terminal_launch",
            "mahavishnu_treesitter_parse",
        }
        missing = expected - set(TOOL_VERSIONS)
        assert not missing, f"Missing tools in registry: {missing}"

    def test_deprecated_registry_is_mapping(self):
        """DEPRECATED_TOOLS is a dict of name -> optional replacement string."""
        assert isinstance(DEPRECATED_TOOLS, dict)
        # Each value should be either a string (replacement) or None
        for replacement in DEPRECATED_TOOLS.values():
            assert replacement is None or isinstance(replacement, str)


# =============================================================================
# get_tool_version
# =============================================================================


class TestGetToolVersion:
    """get_tool_version returns the semver string for a named tool."""

    def test_returns_version_for_known_tool(self):
        """A registered tool should return its semver string."""
        assert get_tool_version("mahavishnu_list_repos") == "1.0.0"

    def test_returns_monitoring_dashboard_v2(self):
        """get_monitoring_dashboard was bumped to v2.0.0."""
        assert get_tool_version("mahavishnu_get_monitoring_dashboard") == "2.0.0"

    def test_returns_heal_workflows_v3(self):
        """heal_workflows was bumped to v3.0.0 for its background contract."""
        assert get_tool_version("mahavishnu_heal_workflows") == "3.0.0"

    def test_returns_none_for_unknown_tool(self):
        """An unknown tool name should return None, not raise."""
        assert get_tool_version("totally_made_up_tool") is None
        assert get_tool_version("") is None


# =============================================================================
# get_all_tool_versions
# =============================================================================


class TestGetAllToolVersions:
    """get_all_tool_versions returns a copy of the full registry."""

    def test_returns_a_copy(self):
        """Mutating the returned dict should not affect the module constant."""
        snapshot = get_all_tool_versions()
        assert isinstance(snapshot, dict)
        snapshot["__mutated__"] = "1.0.0"
        assert "__mutated__" not in TOOL_VERSIONS

    def test_contents_match_module_constant(self):
        """Returned dict should match the module-level constant."""
        assert get_all_tool_versions() == TOOL_VERSIONS


# =============================================================================
# Deprecation helpers
# =============================================================================


class TestToolDeprecation:
    """get_tool_deprecation / is_tool_deprecated work as expected."""

    # req: REQ-GREENBASE-005 — deprecated-tool tests were removed because
    # this fleet no longer maintains a deprecation registry.

    def test_deprecation_registry_is_empty(self):
        """No tool is marked deprecated and no replacement is advertised.

        req: REQ-GREENBASE-005 — deprecation, legacy support and backwards
        compatibility are explicitly out of scope for this fleet, so the
        registry is empty. Pinning that keeps the policy from quietly
        creeping back in one entry at a time.
        """
        assert DEPRECATED_TOOLS == {}

    def test_non_deprecated_tool_returns_none(self):
        """A tool that is not deprecated should return None from get_tool_deprecation."""
        assert get_tool_deprecation("mahavishnu_list_repos") is None
        assert is_tool_deprecated("mahavishnu_list_repos") is False

    def test_unknown_tool_is_not_deprecated(self):
        """Unknown tools should not be flagged as deprecated."""
        assert is_tool_deprecated("not_a_real_tool") is False
        assert get_tool_deprecation("not_a_real_tool") is None
