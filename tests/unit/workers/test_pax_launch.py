"""Verify the Oneiric catalogue adapter against the released resolver."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

import pytest

from mahavishnu.workers.pax_launch import resolve_catalogue_pax_model, resolve_pax_model


@pytest.fixture
def catalogue_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "routing.yaml"
    path.write_text(
        """routing:
  fallback_chain: [minimax-openai]
  providers:
    minimax-openai:
      models: {test: canary-model}
      task_routing: {general: canary-model, fallback: canary-model}
"""
    )
    monkeypatch.setenv("ONEIRIC_CONFIG", str(path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv("MINIMAX_BASE_URL", raising=False)
    monkeypatch.setenv("MINIMAX_API_KEY", "synthetic-test-key")
    return path


def test_catalogue_model_is_qualified_for_pax(catalogue_path: Path) -> None:
    assert resolve_catalogue_pax_model("hello") == "minimax:canary-model"


@pytest.mark.parametrize(
    "change",
    [
        "      enabled: false\n",
        "      base_url: https://example.com/v1\n",
        "      api_key_env: UNSET_PAX_TEST_KEY\n",
    ],
)
def test_pax_refuses_unusable_connection(catalogue_path: Path, change: str) -> None:
    catalogue_path.write_text(catalogue_path.read_text() + change)
    assert resolve_catalogue_pax_model("hello") is None


def test_invalid_catalogue_refuses_without_logging_input(
    catalogue_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    catalogue_path.write_text("routing: {providers: fixture-sensitive-input")
    assert resolve_catalogue_pax_model("hello") is None
    assert "pax_routing_config_invalid" in caplog.text
    assert "fixture-sensitive-input" not in caplog.text


def test_explicit_model_bypasses_catalogue(catalogue_path: Path) -> None:
    catalogue_path.write_text("not a settings mapping")
    assert (
        resolve_pax_model("hello", "custom:model", resolve_catalogue_pax_model)
        == "custom:model"
    )


def _profile(tmp_path: Path, name: str = "profile") -> tuple[Path, Path]:
    """A profile root and the settings database inside it, policy plugin and all."""
    root = tmp_path / name
    (root / "plugins").mkdir(parents=True)
    (root / "plugins" / "mahavishnu_worker_policy.py").write_text("", encoding="utf-8")
    database = root / "config.db"
    database.touch()
    return root, database


def test_pax_home_must_be_an_existing_absolute_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mahavishnu.core.errors import ValidationError
    from mahavishnu.workers.pax_launch import require_pax_home

    monkeypatch.delenv("MAHAVISHNU_PAX_HOME", raising=False)
    with pytest.raises(ValidationError, match="MAHAVISHNU_PAX_HOME"):
        require_pax_home()

    monkeypatch.setenv("MAHAVISHNU_PAX_HOME", str(tmp_path / "missing"))
    with pytest.raises(ValidationError, match="MAHAVISHNU_PAX_HOME"):
        require_pax_home()

    root, _ = _profile(tmp_path)
    monkeypatch.setenv("MAHAVISHNU_PAX_HOME", str(root))
    assert require_pax_home() == str(root.resolve())


def test_pax_database_must_live_inside_the_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mahavishnu.core.errors import ValidationError
    from mahavishnu.workers.pax_launch import require_pax_database

    root, database = _profile(tmp_path)
    monkeypatch.setenv("MAHAVISHNU_PAX_HOME", str(root))
    monkeypatch.setenv("MAHAVISHNU_PAX_DATABASE", str(database))
    assert require_pax_database() == str(database.resolve())

    outside = tmp_path / "outside.db"
    outside.touch()
    monkeypatch.setenv("MAHAVISHNU_PAX_DATABASE", str(outside))
    with pytest.raises(ValidationError, match="inside MAHAVISHNU_PAX_HOME"):
        require_pax_database()


def test_pax_database_must_carry_the_policy_plugin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the policy plugin in the derived folder, read-only never applies."""
    from mahavishnu.core.errors import ValidationError
    from mahavishnu.workers.pax_launch import require_pax_database

    root = tmp_path / "profile"
    root.mkdir()
    database = root / "config.db"
    database.touch()
    monkeypatch.setenv("MAHAVISHNU_PAX_HOME", str(root))
    monkeypatch.setenv("MAHAVISHNU_PAX_DATABASE", str(database))
    with pytest.raises(ValidationError, match="mahavishnu_worker_policy"):
        require_pax_database()

    (root / "plugins").mkdir()
    (root / "plugins" / "mahavishnu_worker_policy.py").write_text("", encoding="utf-8")
    assert require_pax_database() == str(database.resolve())
