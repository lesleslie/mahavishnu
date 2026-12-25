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

    assert len(registry.servers) == 30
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
    assert loaded[0]["servers"] == 30
    assert loaded[0]["profiles"] == 2
    assert loaded[0]["log_level"] == "info"


def test_checked_in_registry_launcher_and_tool_profiles() -> None:
    registry = load_registry()

    for name in ("mahavishnu", "session-buddy", "crackerjack", "akosha"):
        assert registry.servers[name].tool_profile == "standard"

    launcher_names = {
        name for name, server in registry.servers.items() if server.launcher
    }
    assert len(launcher_names) == 23
    assert {
        "mermaid",
        "n8n",
        "opera-cloud",
        "porkbun-dns",
        "porkbun-domain",
        "raindropio",
        "synxis-crs",
        "synxis-pms",
        "unifi",
    } <= launcher_names
    non_launcher = {
        "crow",
        "minimax-coding-plan",
        "pycharm",
        "tavily",
        "chrome-devtools",
        "playwright",
        "fetch",
    }
    assert launcher_names.isdisjoint(non_launcher)

    mailgun = registry.servers["mailgun-mcp"]
    assert mailgun.launcher is not None
    assert mailgun.launcher_service == "mailgun"
    assert mailgun.launcher.module == "mailgun_mcp"
    assert mailgun.launcher.checkout == "mailgun-mcp"
    assert mailgun.launcher_port == 3039

    oneiric = registry.servers["oneiric"]
    assert oneiric.launcher is not None
    assert oneiric.launcher.priority == 1
    assert oneiric.launcher.process_type == "Standard"

    raindropio = registry.servers["raindropio"]
    assert raindropio.launcher is not None
    assert raindropio.launcher.process_type == "Standard"
    assert raindropio.launcher_port == 3034

    mermaid = registry.servers["mermaid"]
    assert mermaid.url == "http://localhost:3033/mcp"
    assert mermaid.health is None
    assert mermaid.launcher is not None
    assert mermaid.launcher.module == "mermaid_mcp"


def test_checked_in_registry_covers_dot_mcp_json_sample_once() -> None:
    dot_mcp = json.loads((REPO_ROOT / ".mcp.json.sample").read_text(encoding="utf-8"))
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


def test_launcher_defaults_and_server_properties(tmp_path: Path) -> None:
    servers = """
servers:
  - name: alpha
    transport: http
    url: http://localhost:9001/mcp
    env:
      ALPHA_TOOL_PROFILE: standard
    launcher:
      module: alpha_mcp
  - name: beta
    transport: stdio
    command: beta-mcp
  - name: gamma
    transport: http
    url: http://127.0.0.1:9002/mcp
    launcher:
      service: gamma-svc
      module: gamma_mcp
      priority: 1
      process_type: Standard
      checkout: gamma
"""
    servers_path, profiles_path = _paths(tmp_path, servers, _minimal_profiles_yaml())
    registry = load_registry(servers_path, profiles_path)

    alpha = registry.servers["alpha"]
    assert alpha.launcher is not None
    assert alpha.launcher.priority == 3
    assert alpha.launcher.process_type == "Background"
    assert alpha.launcher.service is None
    assert alpha.launcher.checkout is None
    assert alpha.launcher_service == "alpha"
    assert alpha.launcher_port == 9001
    assert alpha.tool_profile == "standard"

    beta = registry.servers["beta"]
    assert beta.launcher is None
    assert beta.launcher_service == "beta"
    assert beta.launcher_port is None
    assert beta.tool_profile is None

    gamma = registry.servers["gamma"]
    assert gamma.launcher is not None
    assert gamma.launcher_service == "gamma-svc"
    assert gamma.launcher_port == 9002
    assert gamma.tool_profile is None


@pytest.mark.parametrize(
    "entry",
    [
        (
            "  - name: bad\n    transport: stdio\n    command: ok\n"
            "    launcher:\n      module: bad_mcp\n"
        ),
        (
            "  - name: bad\n    transport: http\n    url: http://localhost/mcp\n"
            "    launcher:\n      module: bad_mcp\n"
        ),
        (
            "  - name: bad\n    transport: http\n"
            "    url: http://localhost:notaport/mcp\n"
            "    launcher:\n      module: bad_mcp\n"
        ),
        (
            "  - name: bad\n    transport: http\n"
            "    url: http://localhost:9100/mcp\n"
            "    launcher:\n      module: ' '\n"
        ),
        (
            "  - name: bad\n    transport: http\n"
            "    url: http://localhost:9100/mcp\n"
            "    launcher:\n      priority: 2\n"
        ),
        (
            "  - name: bad\n    transport: http\n"
            "    url: http://localhost:9100/mcp\n"
            "    launcher:\n      module: bad_mcp\n      service: ' '\n"
        ),
        (
            "  - name: bad\n    transport: http\n"
            "    url: http://localhost:9100/mcp\n"
            "    launcher:\n      module: bad_mcp\n      priority: 4\n"
        ),
        (
            "  - name: bad\n    transport: http\n"
            "    url: http://localhost:9100/mcp\n"
            "    launcher:\n      module: bad_mcp\n"
            "      process_type: Interactive\n"
        ),
        (
            "  - name: bad\n    transport: http\n"
            "    url: http://localhost:9100/mcp\n"
            "    launcher:\n      module: bad_mcp\n      extra: nope\n"
        ),
    ],
)
def test_launcher_schema_rejections(tmp_path: Path, entry: str) -> None:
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
