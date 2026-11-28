"""Registration guard for the event-bus activity tool group.

Two dispatch surfaces exist in this server and **both** must know about a
new group:

* ``mahavishnu/mcp/tools/profiles.py`` — the canonical W0 path. A group is
  registered by appearing in ``FULL_REGISTRATIONS`` (the tier list) and in
  ``REGISTRATION_MAP`` (the name → callable map).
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
    """The group is FULL-tier, so it must be in ``FULL_REGISTRATIONS``."""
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


def test_the_group_is_not_in_the_standard_tier_list() -> None:
    """The group is FULL-only — ``FULL_REGISTRATIONS`` is a superset.

    Asserting membership in the FULL tier says nothing on its own about
    which tier the group sits in, so the STANDARD tier is asserted
    separately.
    """
    from mahavishnu.mcp.tools.profiles import STANDARD_REGISTRATIONS

    assert _GROUP not in STANDARD_REGISTRATIONS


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
