"""Unit tests for ``mahavishnu.mcp.registry``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from structlog.testing import capture_logs
import yaml

from mahavishnu.core.errors import ConfigurationError, ValidationError
from mahavishnu.mcp.registry import load_registry

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def _minimal_servers_yaml() -> str:
    return """
servers:
  - name: alpha
    transport: http
    url: http://localhost:9001/mcp
    health:
      url: http://localhost:9001/health
      expect_status: 200
  - name: beta
    transport: stdio
    command: beta-mcp
    args: [--flag]
    env:
      BETA_TOKEN: x
  - name: gamma
    transport: http
    url: http://127.0.0.1:9002/mcp
    enabled_by_default: false
    harnesses: [claude-code]
"""


def _minimal_profiles_yaml() -> str:
    return """
profiles:
  core:
    description: Core servers
    servers: [alpha, beta]
"""


def _paths(tmp_path: Path, servers: str, profiles: str) -> tuple[Path, Path]:
    servers_path = _write(tmp_path / "servers.yaml", servers)
    profiles_path = _write(tmp_path / "profiles.yaml", profiles)
    return servers_path, profiles_path


def test_checked_in_registry_loads_and_logs() -> None:
    with capture_logs() as logs:
        registry = load_registry()

    assert len(registry.servers) == 21
    assert set(registry.profiles) == {"bodai-full", "web-dev"}
    bodai = {server.name for server in registry.servers_in_profile("bodai-full")}
    assert bodai == {
        "mahavishnu",
        "session-buddy",
        "crackerjack",
        "akosha",
        "oneiric",
    }
    web_dev = {server.name for server in registry.servers_in_profile("web-dev")}
    assert web_dev == {"chrome-devtools", "playwright", "fetch"}
    loaded = [entry for entry in logs if entry.get("event") == "registry.loaded"]
    assert len(loaded) == 1
    assert loaded[0]["servers"] == 21
    assert loaded[0]["profiles"] == 2
    assert loaded[0]["log_level"] == "info"


def test_checked_in_registry_covers_dot_mcp_json_once() -> None:
    dot_mcp = json.loads((REPO_ROOT / ".mcp.json").read_text(encoding="utf-8"))
    expected = set(dot_mcp["mcpServers"])
    raw = yaml.safe_load(
        (REPO_ROOT / "config" / "mcp" / "servers.yaml").read_text(encoding="utf-8")
    )
    names = [entry["name"] for entry in raw["servers"]]
    assert len(names) == len(set(names))
    for name in expected:
        assert names.count(name) == 1, f"{name} must appear exactly once"

    registry = load_registry()
    assert expected <= set(registry.servers)


def test_load_validates_and_resolves_profiles(tmp_path: Path) -> None:
    servers_path, profiles_path = _paths(
        tmp_path, _minimal_servers_yaml(), _minimal_profiles_yaml()
    )
    registry = load_registry(servers_path, profiles_path)

    assert list(registry.servers) == ["alpha", "beta", "gamma"]
    assert [server.name for server in registry.servers_in_profile("core")] == [
        "alpha",
        "beta",
    ]
    assert registry.profiles_for_server("alpha") == ["core"]
    assert registry.profiles_for_server("gamma") == []
    assert registry.servers["alpha"].health_url == "http://localhost:9001/health"
    assert registry.servers["alpha"].expected_health_status == 200
    assert registry.servers["beta"].health_url is None
    assert registry.servers["gamma"].expected_health_status is None
    assert registry.servers["gamma"].health_url == "http://127.0.0.1:9002/mcp"
    assert registry.servers["alpha"].allowed_in("anything") is True
    assert registry.servers["gamma"].allowed_in("claude-code") is True
    assert registry.servers["gamma"].allowed_in("codex-cli") is False


def test_unresolved_profile_member_raises_validation_error(tmp_path: Path) -> None:
    servers_path, profiles_path = _paths(
        tmp_path,
        _minimal_servers_yaml(),
        "profiles:\n  core:\n    servers: [alpha, missing]\n",
    )
    with pytest.raises(ValidationError) as exc_info:
        load_registry(servers_path, profiles_path)
    assert "missing" in str(exc_info.value)


def test_unknown_profile_lookup_raises(tmp_path: Path) -> None:
    servers_path, profiles_path = _paths(
        tmp_path, _minimal_servers_yaml(), _minimal_profiles_yaml()
    )
    registry = load_registry(servers_path, profiles_path)
    with pytest.raises(ValidationError):
        registry.servers_in_profile("nope")


def test_missing_registry_file_raises_configuration_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError):
        load_registry(tmp_path / "missing.yaml", tmp_path / "profiles.yaml")


def test_unparseable_yaml_raises_configuration_error(tmp_path: Path) -> None:
    servers_path, profiles_path = _paths(
        tmp_path, "servers: [unterminated\n", _minimal_profiles_yaml()
    )
    with pytest.raises(ConfigurationError):
        load_registry(servers_path, profiles_path)


def test_duplicate_profile_key_raises_configuration_error(tmp_path: Path) -> None:
    servers_path, profiles_path = _paths(
        tmp_path,
        _minimal_servers_yaml(),
        "profiles:\n  core:\n    servers: [alpha]\n  core:\n    servers: [beta]\n",
    )
    with pytest.raises(ConfigurationError):
        load_registry(servers_path, profiles_path)


def test_duplicate_server_name_raises_validation_error(tmp_path: Path) -> None:
    servers = (
        _minimal_servers_yaml()
        + """
  - name: alpha
    transport: http
    url: http://localhost:9003/mcp
"""
    )
    servers_path, profiles_path = _paths(tmp_path, servers, _minimal_profiles_yaml())
    with pytest.raises(ValidationError) as exc_info:
        load_registry(servers_path, profiles_path)
    assert "Duplicate" in str(exc_info.value)


@pytest.mark.parametrize(
    "entry",
    [
        "  - name: bad\n    transport: http\n    url: not-a-url\n",
        "  - name: bad\n    transport: http\n    url: ftp://localhost/mcp\n",
        (
            "  - name: bad\n    transport: http\n    url: http://localhost/mcp\n"
            "    health:\n      url: relative/health\n"
        ),
        "  - name: bad\n    transport: http\n",
        (
            "  - name: bad\n    transport: http\n    url: http://localhost/mcp\n"
            "    command: bad\n"
        ),
        "  - name: bad\n    transport: stdio\n",
        (
            "  - name: bad\n    transport: stdio\n    command: ok\n"
            "    url: http://localhost/mcp\n"
        ),
        (
            "  - name: bad\n    transport: stdio\n    command: ok\n"
            "    health:\n      expect_status: 200\n"
        ),
        "  - name: ' '\n    transport: stdio\n    command: ok\n",
        (
            "  - name: bad\n    transport: http\n    url: http://localhost/mcp\n"
            "    health:\n      expect_status: 999\n"
        ),
        (
            "  - name: bad\n    transport: http\n    url: http://localhost/mcp\n"
            "    unexpected: true\n"
        ),
    ],
)
def test_server_schema_rejections(tmp_path: Path, entry: str) -> None:
    servers_path, profiles_path = _paths(
        tmp_path,
        "servers:\n" + entry,
        "profiles:\n  core:\n    servers: [bad]\n",
    )
    with pytest.raises(ValidationError):
        load_registry(servers_path, profiles_path)


def test_profile_rejects_duplicate_members_and_extra_keys(tmp_path: Path) -> None:
    servers_path, profiles_path = _paths(
        tmp_path,
        _minimal_servers_yaml(),
        "profiles:\n  core:\n    servers: [alpha, alpha]\n",
    )
    with pytest.raises(ValidationError):
        load_registry(servers_path, profiles_path)

    servers_path, profiles_path = _paths(
        tmp_path,
        _minimal_servers_yaml(),
        "profiles:\n  core:\n    servers: [alpha]\n    extra: nope\n",
    )
    with pytest.raises(ValidationError):
        load_registry(servers_path, profiles_path)


def test_non_mapping_file_raises_validation_error(tmp_path: Path) -> None:
    servers_path, profiles_path = _paths(
        tmp_path, "- just\n- a list\n", _minimal_profiles_yaml()
    )
    with pytest.raises(ValidationError):
        load_registry(servers_path, profiles_path)
