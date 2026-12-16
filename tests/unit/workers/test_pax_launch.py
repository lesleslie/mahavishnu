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
      task_routing: {general: canary-model}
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
