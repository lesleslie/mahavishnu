"""Registration guard for the event-bus activity tool group.

Two dispatch surfaces exist in this server and **both** must know about a
new group:

* ``mahavishnu/mcp/tools/profiles.py`` — the canonical W0 path. A group is
  registered by appearing in its tier list (``STANDARD_REGISTRATIONS`` and
  the ``FULL_REGISTRATIONS`` superset) and in ``REGISTRATION_MAP`` (the
  name → callable map).
* ``mahavishnu/mcp/bootstrap.py`` — the legacy path. A profile-gated group
  is registered by appearing in ``_OPTIONAL_TOOL_BLOCKS``.

A group wired on only one of them is silently absent at runtime, depending
on which path the server took at startup. These tests pin both.
"""

from __future__ import annotations

import pytest

from mahavishnu.mcp.bootstrap import _OPTIONAL_TOOL_BLOCKS
from mahavishnu.mcp.tools.profiles import (
    FULL_REGISTRATIONS,
    MAHAVISHNU_MANDATORY_GROUPS,
    REGISTRATION_MAP,
)

pytestmark = pytest.mark.unit

_GROUP = "_register_bodai_activity_tools"


def test_the_group_is_in_the_full_tier_list() -> None:
    """FULL is the top tier (a superset of STANDARD), so the group is there."""
    assert _GROUP in FULL_REGISTRATIONS


def test_the_group_is_in_the_registration_map() -> None:
    """Every string in a tier list must resolve through ``REGISTRATION_MAP``."""
    assert _GROUP in REGISTRATION_MAP


def test_the_registration_map_entry_registers_this_group(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The map's *value* must be this group's registrar.

    Asserting the key alone is not enough: repointing the entry at a
    different registrar keeps the key and passes the check above, while
    the activity tool never registers and the group is invisible at
    runtime.
    """
    from types import SimpleNamespace

    from mahavishnu.mcp.tools import profiles

    recorded: list[object] = []
    monkeypatch.setattr(
        profiles,
        "_register_bodai_activity_tools",
        lambda server: recorded.append(server),
    )

    sentinel = object()
    profiles.REGISTRATION_MAP[_GROUP](SimpleNamespace(_mhv_server=sentinel))

    assert recorded == [sentinel]


def test_the_group_is_in_the_standard_tier_list() -> None:
    """The group is STANDARD-tier — Penny's constellation layout calls it.

    Asserting membership in the FULL tier says nothing on its own about
    which tier the group sits in (FULL is a superset), so the STANDARD
    tier is asserted separately. The running server uses the standard
    profile, so this tool must be reachable there.
    """
    from mahavishnu.mcp.tools.profiles import STANDARD_REGISTRATIONS

    assert _GROUP in STANDARD_REGISTRATIONS


def test_the_group_is_not_in_the_minimal_tier_list() -> None:
    """MINIMAL is asserted by exact equality elsewhere — stay out of it."""
    from mahavishnu.mcp.tools.profiles import MINIMAL_REGISTRATIONS

    assert _GROUP not in MINIMAL_REGISTRATIONS


def test_the_group_is_not_mandatory() -> None:
    """The group is profile-gated, so it is not in the always-on set."""
    assert _GROUP not in MAHAVISHNU_MANDATORY_GROUPS


def test_the_legacy_path_knows_the_group() -> None:
    """The legacy dispatcher must know the group too, or it is absent."""
    block_names = {name for name, _block in _OPTIONAL_TOOL_BLOCKS}
    assert _GROUP in block_names


def test_every_registration_map_entry_resolves() -> None:
    """``REGISTRATION_MAP`` and ``MAHAVISHNU_MANDATORY_GROUPS`` must agree."""
    missing = MAHAVISHNU_MANDATORY_GROUPS - set(REGISTRATION_MAP)
    assert not missing, f"mandatory groups missing from REGISTRATION_MAP: {missing}"


def test_every_full_tier_entry_resolves() -> None:
    """Every group in the FULL tier must resolve through the map."""
    missing = set(FULL_REGISTRATIONS) - set(REGISTRATION_MAP)
    assert not missing, f"FULL tier entries missing from REGISTRATION_MAP: {missing}"


def test_every_standard_tier_entry_resolves() -> None:
    """Every group in the STANDARD tier must resolve through the map."""
    from mahavishnu.mcp.tools.profiles import STANDARD_REGISTRATIONS

    missing = set(STANDARD_REGISTRATIONS) - set(REGISTRATION_MAP)
    assert not missing, (
        f"STANDARD tier entries missing from REGISTRATION_MAP: {missing}"
    )


@pytest.mark.asyncio
async def test_standard_profile_serves_the_tool_and_minimal_does_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Applying the standard profile registers the tool name; minimal omits it."""
    from mcp_common.fastmcp import FastMCP
    from mcp_common.tools.dispatch import _apply_tool_profile

    from mahavishnu.mcp.tools.bodai_activity_tools import (
        register_bodai_activity_tools,
    )
    from mahavishnu.mcp.tools.profiles import (
        PROFILE_REGISTRATIONS,
        settings_yaml_loader,
    )

    async def _run_profile(profile: str) -> tuple[set[str], set[str]]:
        monkeypatch.setenv("MAHAVISHNU_TOOL_PROFILE", profile)
        mcp = FastMCP(name=f"bodai-activity-profile-{profile}")
        requested: list[str] = []

        def _make(name: str):
            def _register(server: FastMCP) -> None:
                requested.append(name)
                if name == _GROUP:
                    register_bodai_activity_tools(server)

            return _register

        group_names = {
            name for group in PROFILE_REGISTRATIONS.values() for name in group
        } | set(MAHAVISHNU_MANDATORY_GROUPS)
        await _apply_tool_profile(
            mcp,
            profile_env_var="MAHAVISHNU_TOOL_PROFILE",
            registrations=PROFILE_REGISTRATIONS,
            registration_map={name: _make(name) for name in group_names},
            register_all_fn=None,
            mandatory_groups=MAHAVISHNU_MANDATORY_GROUPS,
            yaml_loader=settings_yaml_loader,
        )
        tool_names = {tool.name for tool in await mcp.list_tools()}
        return set(requested), tool_names

    minimal_groups, minimal_tools = await _run_profile("minimal")
    assert _GROUP not in minimal_groups
    assert "mahavishnu_get_bodai_status" not in minimal_tools

    standard_groups, standard_tools = await _run_profile("standard")
    assert _GROUP in standard_groups
    assert "mahavishnu_get_bodai_status" in standard_tools


@pytest.mark.asyncio
async def test_legacy_profile_dispatch_registers_the_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The legacy optional-block path honours the group's STANDARD tier."""
    from types import SimpleNamespace

    from mcp_common.fastmcp import FastMCP

    from mahavishnu.mcp import bootstrap

    mcp = FastMCP(name="bodai-activity-legacy-profile")
    server = SimpleNamespace(
        server=mcp,
        app=SimpleNamespace(rbac_manager=None),
    )
    monkeypatch.setattr(bootstrap, "_register_durable_webhooks_block", lambda _s: None)
    monkeypatch.setattr(bootstrap, "_register_a2a_routes_block", lambda _s: None)

    await bootstrap._register_optional_tools(server, {_GROUP})
    names = {tool.name for tool in await mcp.list_tools()}
    assert "mahavishnu_get_bodai_status" in names
