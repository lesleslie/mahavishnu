"""Tests for `mahavishnu.engines.load_engine_registrations`.

Task 2.7.1 of the worker-registry-capability-refactor plan: the conductor
needs a single entry point to load engine `provides` lists without each
callsite importing engine modules directly. Also verifies that engines
listed in `settings.engines.disabled` are skipped and that pydantic_ai is
silently skipped when the optional `ai` dependency group is missing.
"""

from __future__ import annotations

import importlib
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pytest

from mahavishnu.core.config import MahavishnuSettings
from mahavishnu.engines import load_engine_registrations

_PYDANTIC_AI_MOD = "mahavishnu.agents.pydantic_ai"


def test_every_engine_location_has_a_bootstrap_registration_path() -> None:
    """``_ENGINE_LOCATIONS`` must not advertise an adapter dispatch cannot register."""
    from mahavishnu.core import bootstrap
    from mahavishnu.engines import _ENGINE_LOCATIONS

    for engine_id, _import_path, _class_name, _init_kwargs in _ENGINE_LOCATIONS:
        assert bootstrap._import_adapter_class(engine_id) is not None, engine_id


def test_load_engine_registrations_returns_enabled_only() -> None:
    s = MahavishnuSettings.model_validate(
        {
            "engines": {"disabled": ["hatchet"]},
        }
    )
    regs = load_engine_registrations(s)
    ids = {r.engine_id for r in regs}
    assert "hatchet" not in ids
    assert "prefect" in ids


def test_load_engine_registrations_populates_provides() -> None:
    s = MahavishnuSettings()
    regs = load_engine_registrations(s)
    prefect = next(r for r in regs if r.engine_id == "prefect")
    cap_ids = {c.id for c in prefect.provides}
    assert "engine:durable-flow" in cap_ids


def test_load_engine_registrations_skips_pydantic_ai_when_ai_dep_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When the `ai` dependency group isn't installed, pydantic_ai is silently skipped."""
    # ``load_engine_registrations`` resolves each engine with
    # ``importlib.import_module``, which never routes through
    # ``builtins.__import__`` -- and since the module moved to
    # ``mahavishnu.agents``, no package initialiser in the chain imports it
    # with an ``import`` statement either. ``None`` in ``sys.modules`` is the
    # interpreter's own "this module cannot be imported" signal, so
    # ``import_module`` raises ImportError for this one path.
    #
    # ``mahavishnu/adapters/__init__.py`` still imports the module eagerly,
    # so load that package first: with the leaf blocked, a later import of
    # any ``mahavishnu.adapters.*`` engine would fail on the package
    # initialiser rather than on the engine itself.
    importlib.import_module("mahavishnu.adapters")
    monkeypatch.setitem(sys.modules, _PYDANTIC_AI_MOD, None)
    s = MahavishnuSettings()
    regs = load_engine_registrations(s)
    ids = {r.engine_id for r in regs}
    assert "pydantic_ai" not in ids
    assert "prefect" in ids  # others still load
