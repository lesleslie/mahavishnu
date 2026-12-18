"""Tests for the ``MAHAVISHNU_*`` env-var overlay on nested settings fields.

The overlay used to assume flat sub-configs, so a variable naming a field
below the top section (``MAHAVISHNU_A2A__CARD__NAME``) was mis-assigned, and
one that could not be coerced (``MAHAVISHNU_A2A__CARD=not-a-model``) raised
out of pydantic-settings and killed the whole settings load.

Reference: ``mahavishnu/core/config.py`` (``_mahavishnu_env_overlay``,
``_merge_env_overlay``, ``_FailSoftEnvSettingsSource``).
"""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING

import pytest

from mahavishnu.core.config import (
    MahavishnuSettings,
    _mahavishnu_env_overlay,
    _merge_env_overlay,
    get_settings,
    reset_settings,
)

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def _hermetic_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Strip ambient MAHAVISHNU_* vars and point XDG at an empty directory."""
    for key in list(os.environ):
        if key.startswith("MAHAVISHNU_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    reset_settings()
    yield
    reset_settings()


def _loaded() -> MahavishnuSettings:
    reset_settings()
    return get_settings()


class TestValidNestedVars:
    def test_two_level_var_takes_effect(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MAHAVISHNU_A2A__CARD__NAME", "Probe Agent")

        assert _loaded().a2a.card.name == "Probe Agent"
        assert MahavishnuSettings().a2a.card.name == "Probe Agent"

    def test_three_level_var_lands_at_full_depth(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Not ``a2a["card__capabilities__streaming"]``: the split must reach
        # the leaf, and the camelCase field must match case-insensitively.
        monkeypatch.setenv("MAHAVISHNU_A2A__CARD__CAPABILITIES__STREAMING", "false")
        monkeypatch.setenv(
            "MAHAVISHNU_A2A__CARD__CAPABILITIES__PUSHNOTIFICATIONS", "true"
        )

        assert _mahavishnu_env_overlay()["a2a"]["card"]["capabilities"] == {
            "streaming": "false",
            "pushNotifications": "true",
        }
        caps = _loaded().a2a.card.capabilities
        assert caps.streaming is False
        assert caps.pushNotifications is True

    def test_json_object_for_a_model_field_is_decoded(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("MAHAVISHNU_A2A__CARD", '{"name": "Json Card"}')

        assert _loaded().a2a.card.name == "Json Card"

    def test_deeper_var_refines_whole_section_json(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(
            "MAHAVISHNU_A2A__CARD", '{"name": "Json Card", "description": "d"}'
        )
        monkeypatch.setenv("MAHAVISHNU_A2A__CARD__NAME", "Override")

        card = _loaded().a2a.card
        assert (card.name, card.description) == ("Override", "d")


class TestMappingOfModels:
    """``fleet_services.endpoints`` is ``dict[str, ServiceEndpointConfig]``.

    The segment after ``ENDPOINTS`` is a map key (a component name), not a
    field of the value model, so it must not be dropped as undeclared.
    """

    def test_endpoint_var_lands_under_its_key(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setenv(
            "MAHAVISHNU_FLEET_SERVICES__ENDPOINTS__ACME__URL", "http://acme.invalid:9"
        )

        with caplog.at_level(logging.WARNING, logger="mahavishnu.core.config"):
            overlay = _mahavishnu_env_overlay()
        assert overlay == {
            "fleet_services": {"endpoints": {"acme": {"url": "http://acme.invalid:9"}}}
        }
        assert "ACME" not in caplog.text
        # The factory is the path that honours this variable (as on main);
        # a bare construction only has to survive it.
        assert _loaded().fleet_services.endpoints["acme"].url == (
            "http://acme.invalid:9"
        )
        assert MahavishnuSettings().fleet_services is not None

    def test_endpoint_var_does_not_clobber_other_endpoints(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        baseline = dict(_loaded().fleet_services.endpoints)
        assert baseline, "expected default fleet endpoints to compare against"
        monkeypatch.setenv(
            "MAHAVISHNU_FLEET_SERVICES__ENDPOINTS__ACME__URL", "http://acme.invalid:9"
        )

        endpoints = _loaded().fleet_services.endpoints

        assert endpoints["acme"].url == "http://acme.invalid:9"
        for name, endpoint in baseline.items():
            assert endpoints[name] == endpoint

    def test_overriding_an_existing_endpoint_keeps_its_siblings(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        baseline = _loaded().fleet_services.endpoints
        name, original = next(iter(baseline.items()))
        monkeypatch.setenv(
            f"MAHAVISHNU_FLEET_SERVICES__ENDPOINTS__{name.upper()}__URL",
            "http://override.invalid:9",
        )

        endpoint = _loaded().fleet_services.endpoints[name]

        assert endpoint.url == "http://override.invalid:9"
        assert endpoint.model_dump(exclude={"url"}) == original.model_dump(
            exclude={"url"}
        )

    @pytest.mark.parametrize(
        ("name", "value"),
        [
            ("MAHAVISHNU_FLEET_SERVICES__ENDPOINTS__ACME__NOPE", "x"),
            ("MAHAVISHNU_FLEET_SERVICES__ENDPOINTS__ACME", "not-json"),
            ("MAHAVISHNU_FLEET_SERVICES__ENDPOINTS", "[1, 2]"),
        ],
    )
    def test_bad_endpoint_var_does_not_crash_the_load(
        self, monkeypatch: pytest.MonkeyPatch, name: str, value: str
    ) -> None:
        monkeypatch.setenv(name, value)

        for settings in (_loaded(), MahavishnuSettings()):
            assert settings.fleet_services is not None


class TestInvalidNestedVarsFailSoft:
    @pytest.mark.parametrize(
        ("name", "value"),
        [
            ("MAHAVISHNU_A2A__CARD", "not-a-model"),
            ("MAHAVISHNU_A2A__CARD", "[1, 2]"),
            ("MAHAVISHNU_A2A__CARD__COMPONENT_NAME", "probe"),
            ("MAHAVISHNU_A2A__CARD__CAPABILITIES__NOPE", "x"),
            ("MAHAVISHNU_A2A__CARD__SKILLS", "not-json"),
            ("MAHAVISHNU_A2A__ENABLED__DEEPER", "x"),
            ("MAHAVISHNU_A2A__CARD____NAME", "empty-segment"),
        ],
    )
    def test_bad_var_does_not_crash_the_load(
        self, monkeypatch: pytest.MonkeyPatch, name: str, value: str
    ) -> None:
        # ``a2a`` is ``None`` unless something sets it, so enable it to give
        # the bad variable a section to damage.
        monkeypatch.setenv("MAHAVISHNU_A2A__ENABLED", "true")
        monkeypatch.setenv(name, value)

        # Both entry points: the factory (overlay path) and a bare
        # construction (pydantic-settings' own env source).
        for settings in (_loaded(), MahavishnuSettings()):
            assert settings.a2a.enabled is True
            assert settings.a2a.card.name == "Mahavishnu"

    def test_bad_var_is_dropped_with_a_warning_that_hides_the_value(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setenv("MAHAVISHNU_A2A__CARD", "super-secret-not-a-model")

        with caplog.at_level(logging.WARNING, logger="mahavishnu.core.config"):
            _mahavishnu_env_overlay()

        assert "MAHAVISHNU_A2A__CARD" in caplog.text
        assert "super-secret-not-a-model" not in caplog.text

    def test_good_siblings_survive_a_bad_var(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("MAHAVISHNU_A2A__CARD", "not-a-model")
        monkeypatch.setenv("MAHAVISHNU_A2A__ENABLED", "true")
        monkeypatch.setenv("MAHAVISHNU_A2A__CARD__DESCRIPTION", "kept")

        for settings in (_loaded(), MahavishnuSettings()):
            assert settings.a2a.enabled is True
            assert settings.a2a.card.description == "kept"


class TestPrecedenceAndSiblings:
    def test_env_overrides_only_its_key_and_keeps_yaml_siblings(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        xdg_dir = tmp_path / "xdg" / "mahavishnu"
        xdg_dir.mkdir(parents=True)
        (xdg_dir / "config.yaml").write_text(
            "a2a:\n"
            "  component_name: from-yaml\n"
            "  card:\n"
            "    name: yaml-name\n"
            "    description: yaml-description\n"
            "    capabilities:\n"
            "      streaming: false\n"
        )
        monkeypatch.setenv("MAHAVISHNU_A2A__CARD__NAME", "env-name")
        monkeypatch.setenv(
            "MAHAVISHNU_A2A__CARD__CAPABILITIES__PUSHNOTIFICATIONS", "true"
        )

        s = _loaded()

        assert s.a2a.card.name == "env-name"  # env beats YAML
        assert s.a2a.card.description == "yaml-description"  # sibling kept
        assert s.a2a.component_name == "from-yaml"  # outer sibling kept
        assert s.a2a.card.capabilities.streaming is False  # YAML leaf kept
        assert s.a2a.card.capabilities.pushNotifications is True

    def test_merge_is_recursive_and_does_not_mutate_the_overlay(self) -> None:
        merged = {"a2a": {"card": {"name": "y", "description": "d"}, "enabled": True}}
        overlay = {"a2a": {"card": {"name": "e"}}, "log_level": "DEBUG"}

        _merge_env_overlay(merged, overlay)

        assert merged == {
            "a2a": {"card": {"name": "e", "description": "d"}, "enabled": True},
            "log_level": "DEBUG",
        }
        assert overlay == {"a2a": {"card": {"name": "e"}}, "log_level": "DEBUG"}


class TestFlatBehaviourUnchanged:
    def test_flat_top_level_var(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MAHAVISHNU_LOG_LEVEL", "DEBUG")

        assert _mahavishnu_env_overlay() == {"log_level": "DEBUG"}
        assert _loaded().log_level == "DEBUG"

    def test_one_level_section_var(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MAHAVISHNU_OPENSEARCH__ENDPOINT", "env-host:9200")

        assert _mahavishnu_env_overlay() == {
            "opensearch": {"endpoint": "env-host:9200"}
        }
        assert "env-host:9200" in _loaded().opensearch.endpoint

    def test_undeclared_top_level_names_are_ignored_silently(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setenv("MAHAVISHNU_NOT_A_SETTING", "x")
        monkeypatch.setenv("MAHAVISHNU_NOT_A_SECTION__KEY", "x")

        with caplog.at_level(logging.WARNING, logger="mahavishnu.core.config"):
            assert _mahavishnu_env_overlay() == {}
        assert caplog.text == ""

    def test_non_prefixed_vars_are_ignored(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("OTHER_LOG_LEVEL", "DEBUG")

        assert _mahavishnu_env_overlay() == {}
