"""Unit tests for ``mahavishnu.mcp.pax_config``."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from mahavishnu.core.errors import ConfigurationError, ValidationError
from mahavishnu.mcp.pax_config import (
    PaxConfig,
    PaxHttpServer,
    PaxStdioServer,
    load_pax_config,
    load_profiles_state,
    pax_entry_for_server,
    resolve_pax_target,
    serialize_pax_config,
    validate_pax_config,
)
from mahavishnu.mcp.registry import McpServer

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.unit


def test_http_entry_never_copies_registry_env_and_preserves_url_verbatim() -> None:
    server = McpServer(
        name="alpha",
        transport="http",
        url="https://example.test:8443/mcp?x=1",
        env={"FOO": "bar"},
        headers={"X-Test": "1"},
    )

    entry = pax_entry_for_server(server)

    assert isinstance(entry, PaxHttpServer)
    data = entry.model_dump(mode="json", exclude_none=True)
    assert data == {
        "type": "http",
        "url": "https://example.test:8443/mcp?x=1",
        "headers": {"X-Test": "1"},
    }
    assert "env" not in data


def test_http_entry_rejects_env_in_pax_config() -> None:
    with pytest.raises(ConfigurationError):
        validate_pax_config(
            {
                "servers": {
                    "alpha": {
                        "type": "http",
                        "url": "http://localhost:9001/mcp",
                        "env": {"FOO": "bar"},
                    }
                }
            }
        )


@pytest.mark.parametrize(
    "name",
    ["1bad", "-bad", "bad_name", "bad name", "a" * 65],
)
def test_server_name_regex_rejected(name: str) -> None:
    with pytest.raises(ConfigurationError):
        validate_pax_config(
            {"servers": {name: {"type": "http", "url": "http://localhost:9001/mcp"}}}
        )


def test_unknown_entry_field_rejected() -> None:
    with pytest.raises(ConfigurationError):
        validate_pax_config(
            {
                "servers": {
                    "alpha": {
                        "type": "http",
                        "url": "http://localhost:9001/mcp",
                        "unexpected": True,
                    }
                }
            }
        )


def test_stdio_entry_preserves_pax_only_options() -> None:
    existing = PaxStdioServer(
        type="stdio",
        command="old-mcp",
        description="desc",
        timeout=30.0,
        defer_loading=False,
        cwd="/tmp/work",
    )
    server = McpServer(
        name="beta",
        transport="stdio",
        command="beta-mcp",
        args=["--flag"],
        env={"BETA_TOKEN": "${BETA_TOKEN}"},
    )

    entry = pax_entry_for_server(server, existing)

    assert isinstance(entry, PaxStdioServer)
    data = entry.model_dump(mode="json", exclude_none=True)
    assert data == {
        "type": "stdio",
        "command": "beta-mcp",
        "args": ["--flag"],
        "env": {"BETA_TOKEN": "${BETA_TOKEN}"},
        "cwd": "/tmp/work",
        "description": "desc",
        "timeout": 30.0,
        "defer_loading": False,
    }


def test_http_entry_preserves_description_timeout_and_defer_loading() -> None:
    existing = PaxHttpServer(
        type="http",
        url="http://localhost:9001/mcp",
        description="desc",
        timeout=12.5,
        defer_loading=True,
    )
    server = McpServer(name="alpha", transport="http", url="http://localhost:9001/mcp")

    entry = pax_entry_for_server(server, existing)

    assert isinstance(entry, PaxHttpServer)
    assert entry.description == "desc"
    assert entry.timeout == 12.5
    assert entry.defer_loading is True


def test_serialize_preserves_trusted_projects_and_round_trips() -> None:
    config = PaxConfig.model_validate(
        {
            "servers": {
                "alpha": {
                    "type": "http",
                    "url": "http://localhost:9001/mcp",
                },
                "runpod": {
                    "type": "http",
                    "url": "https://mcp.getrunpod.io/mcp",
                    "headers": {"Authorization": "Bearer ${RUNPOD_KEY}"},
                },
            },
            "trusted_projects": {
                "/repo/.pax/mcp_servers.json": "abc123",
            },
        }
    )

    text = serialize_pax_config(config)
    loaded = validate_pax_config(json.loads(text))

    assert loaded == config
    assert loaded.trusted_projects == {"/repo/.pax/mcp_servers.json": "abc123"}
    assert json.loads(text)["servers"]["alpha"]["url"] == "http://localhost:9001/mcp"


def test_missing_config_is_empty_and_invalid_config_raises(tmp_path: Path) -> None:
    assert load_pax_config(tmp_path / "missing.json") == PaxConfig()

    bad = tmp_path / "mcp_servers.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        load_pax_config(bad)

    bad.write_text('{"servers": {"alpha": {"type": "http"}}}', encoding="utf-8")
    with pytest.raises(ConfigurationError):
        load_pax_config(bad)


def test_resolve_target_paths(tmp_path: Path) -> None:
    project = tmp_path / "repo"
    home = tmp_path / "home"

    assert resolve_pax_target(scope="project", project_dir=project) == (
        project / ".pax" / "mcp_servers.json"
    )
    assert resolve_pax_target(scope="user", home=home) == (
        home / ".config" / "pydantic-ai-pax" / "mcp.json"
    )
    assert resolve_pax_target(
        scope="user", home=home, xdg_config_home=tmp_path / "xdg"
    ) == (tmp_path / "xdg" / "pydantic-ai-pax" / "mcp.json")
    with pytest.raises(ValidationError):
        resolve_pax_target(scope="global", project_dir=project)


def test_profiles_state_loads_missing_and_rejects_corrupt(tmp_path: Path) -> None:
    state_file = tmp_path / "pax_profiles.json"
    assert load_profiles_state(state_file).targets == {}

    state_file.write_text("{broken", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        load_profiles_state(state_file)
