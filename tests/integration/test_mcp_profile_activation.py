"""Integration round trip for Pax MCP profile activation (Phase 3)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from prometheus_client import REGISTRY as PROM_REGISTRY
import pytest
from structlog.testing import capture_logs
from typer.testing import CliRunner

from mahavishnu.cli import mcp_cli
from mahavishnu.cli.mcp_cli import mcp_app
from mahavishnu.core import paths as core_paths
from mahavishnu.core.errors import ConfigurationError, ValidationError
from mahavishnu.mcp.pax_config import (
    activate_profile,
    load_pax_config,
    load_profiles_state,
    sync_active_profile,
)
from mahavishnu.mcp.registry import McpRegistry, load_registry

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.integration

runner = CliRunner()

SERVERS_YAML = """
servers:
  - name: alpha
    transport: http
    url: http://localhost:9911/mcp
    env:
      ALPHA_TOOL_PROFILE: full
  - name: beta
    transport: stdio
    command: beta-mcp
    args: ["--flag"]
    env:
      BETA_TOKEN: "${BETA_TOKEN}"
  - name: gamma
    transport: http
    url: http://localhost:9912/mcp
  - name: delta
    transport: stdio
    command: delta-mcp
"""

PROFILES_YAML = """
profiles:
  core:
    description: Core
    servers: [alpha, beta]
  web:
    description: Web
    servers: [gamma, delta]
"""

UNOWNED_ENTRY = {
    "type": "http",
    "url": "https://custom.example.test/mcp",
    "description": "unowned custom server",
}


def _registry(tmp_path: Path) -> McpRegistry:
    servers = tmp_path / "servers.yaml"
    profiles = tmp_path / "profiles.yaml"
    servers.write_text(SERVERS_YAML, encoding="utf-8")
    profiles.write_text(PROFILES_YAML, encoding="utf-8")
    return load_registry(servers, profiles)


def _project(tmp_path: Path) -> Path:
    project = tmp_path / "repo"
    (project / ".pax").mkdir(parents=True)
    return project


def _write_target(project: Path, servers: dict[str, object]) -> Path:
    target = project / ".pax" / "mcp_servers.json"
    target.write_text(
        json.dumps({"servers": servers}, indent=2) + "\n", encoding="utf-8"
    )
    return target


def _metric_value(profile: str) -> float:
    value = PROM_REGISTRY.get_sample_value(
        "mcp_config_writes_total", {"client": "pax", "profile": profile}
    )
    return value or 0.0


@pytest.mark.req(["REQ-MCP-004", "REQ-MCP-005"])
def test_profile_round_trip_preserves_urls_and_unowned_entries(
    tmp_path: Path,
) -> None:
    registry = _registry(tmp_path)
    project = _project(tmp_path)
    state_file = tmp_path / "state" / "mcp" / "pax_profiles.json"
    target = _write_target(
        project,
        {
            "alpha": {
                "type": "http",
                "url": "http://old-host:1/mcp",
                "description": "keep me",
                "timeout": 15.0,
            },
            "custom": UNOWNED_ENTRY,
        },
    )

    result = activate_profile(
        "core",
        registry=registry,
        scope="project",
        project_dir=project,
        state_file=state_file,
    )

    assert result.changed is True
    assert result.diff.added == ["beta"]
    assert result.diff.updated == ["alpha"]
    assert result.diff.removed == []
    written = json.loads(target.read_text(encoding="utf-8"))
    assert set(written["servers"]) == {"alpha", "beta", "custom"}
    assert written["servers"]["alpha"]["url"] == "http://localhost:9911/mcp"
    assert written["servers"]["alpha"]["description"] == "keep me"
    assert written["servers"]["alpha"]["timeout"] == 15.0
    assert "env" not in written["servers"]["alpha"]
    assert written["servers"]["beta"]["command"] == "beta-mcp"
    assert written["servers"]["beta"]["env"] == {"BETA_TOKEN": "${BETA_TOKEN}"}
    assert written["servers"]["custom"] == UNOWNED_ENTRY
    assert (project / ".pax" / "mcp_servers.json.bak").is_file()
    assert load_pax_config(target).servers["alpha"].url == "http://localhost:9911/mcp"

    state = load_profiles_state(state_file)
    entry = state.targets[str(target.resolve())]
    assert entry.profile == "core"
    assert entry.managed_servers == ["alpha", "beta"]
    assert entry.target == str(target.resolve())

    profile_membership = {server.name for server in registry.servers_in_profile("core")}
    assert set(written["servers"]) & set(registry.servers) == profile_membership


@pytest.mark.req(["REQ-MCP-004", "REQ-MCP-005"])
def test_switching_profile_removes_previous_members_only(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    project = _project(tmp_path)
    state_file = tmp_path / "state" / "mcp" / "pax_profiles.json"
    target = _write_target(project, {"custom": UNOWNED_ENTRY})

    activate_profile(
        "core",
        registry=registry,
        project_dir=project,
        state_file=state_file,
    )
    first_text = target.read_text(encoding="utf-8")

    result = activate_profile(
        "web",
        registry=registry,
        project_dir=project,
        state_file=state_file,
    )

    assert result.changed is True
    assert result.diff.removed == ["alpha", "beta"]
    assert result.diff.added == ["delta", "gamma"]
    written = json.loads(target.read_text(encoding="utf-8"))
    assert set(written["servers"]) == {"custom", "delta", "gamma"}
    assert written["servers"]["custom"] == UNOWNED_ENTRY
    backup = project / ".pax" / "mcp_servers.json.bak"
    assert backup.is_file()
    assert backup.read_text(encoding="utf-8") == first_text


@pytest.mark.req(["REQ-MCP-004", "REQ-MCP-005"])
def test_dry_run_writes_nothing_and_does_not_increment(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    project = _project(tmp_path)
    state_file = tmp_path / "state" / "mcp" / "pax_profiles.json"
    target = _write_target(project, {"custom": UNOWNED_ENTRY})
    before_text = target.read_text(encoding="utf-8")
    metric_before = _metric_value("core")

    with capture_logs() as logs:
        result = activate_profile(
            "core",
            registry=registry,
            project_dir=project,
            state_file=state_file,
            dry_run=True,
        )

    assert result.changed is True
    assert result.diff.added == ["alpha", "beta"]
    assert result.backup_path is None
    assert result.diff.render()
    assert target.read_text(encoding="utf-8") == before_text
    assert not (project / ".pax" / "mcp_servers.json.bak").exists()
    assert not state_file.exists()
    assert _metric_value("core") == metric_before
    assert not any(entry.get("event") == "mcp.config.written" for entry in logs)


@pytest.mark.req(["REQ-MCP-004", "REQ-MCP-005"])
def test_sync_is_idempotent_and_reapplies_after_drift(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    project = _project(tmp_path)
    state_file = tmp_path / "state" / "mcp" / "pax_profiles.json"
    target = _write_target(project, {"custom": UNOWNED_ENTRY})

    activate_profile(
        "core", registry=registry, project_dir=project, state_file=state_file
    )
    text_after_use = target.read_text(encoding="utf-8")
    backup = project / ".pax" / "mcp_servers.json.bak"
    backup_mtime = backup.stat().st_mtime_ns

    synced = sync_active_profile(
        registry=registry, project_dir=project, state_file=state_file
    )

    assert synced.changed is False
    assert synced.diff.is_empty
    assert synced.backup_path is None
    assert target.read_text(encoding="utf-8") == text_after_use
    assert backup.stat().st_mtime_ns == backup_mtime

    drifted = json.loads(text_after_use)
    drifted["servers"].pop("beta")
    target.write_text(json.dumps(drifted, indent=2) + "\n", encoding="utf-8")

    repaired = sync_active_profile(
        registry=registry, project_dir=project, state_file=state_file
    )

    assert repaired.changed is True
    assert repaired.diff.added == ["beta"]
    repaired_data = json.loads(target.read_text(encoding="utf-8"))
    assert set(repaired_data["servers"]) == {"alpha", "beta", "custom"}


@pytest.mark.req(["REQ-MCP-004", "REQ-MCP-005"])
def test_sync_without_active_profile_errors(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    project = _project(tmp_path)
    state_file = tmp_path / "state" / "mcp" / "pax_profiles.json"

    with pytest.raises(ConfigurationError) as exc_info:
        sync_active_profile(
            registry=registry, project_dir=project, state_file=state_file
        )
    assert "No active MCP profile" in str(exc_info.value)
    assert not (project / ".pax" / "mcp_servers.json").exists()


@pytest.mark.req(["REQ-MCP-004", "REQ-MCP-005"])
def test_log_event_and_metric_increment_on_real_write_only(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    project = _project(tmp_path)
    state_file = tmp_path / "state" / "mcp" / "pax_profiles.json"
    metric_before = _metric_value("core")

    with capture_logs() as logs:
        activate_profile(
            "core", registry=registry, project_dir=project, state_file=state_file
        )

    assert _metric_value("core") == metric_before + 1
    written_events = [
        entry for entry in logs if entry.get("event") == "mcp.config.written"
    ]
    assert len(written_events) == 1
    event = written_events[0]
    assert event["client"] == "pax"
    assert event["profile"] == "core"
    assert event["servers_added"] == ["alpha", "beta"]
    assert event["servers_removed"] == []

    # No-op use writes no config and does not increment.
    metric_after_first = _metric_value("core")
    with capture_logs() as noop_logs:
        noop = activate_profile(
            "core", registry=registry, project_dir=project, state_file=state_file
        )
    assert noop.changed is False
    assert _metric_value("core") == metric_after_first
    assert not any(entry.get("event") == "mcp.config.written" for entry in noop_logs)


@pytest.mark.req(["REQ-MCP-004", "REQ-MCP-005"])
def test_invalid_profile_config_and_symlink_fail_without_writing(
    tmp_path: Path,
) -> None:
    registry = _registry(tmp_path)
    project = _project(tmp_path)
    state_file = tmp_path / "state" / "mcp" / "pax_profiles.json"
    target = project / ".pax" / "mcp_servers.json"

    with pytest.raises(ValidationError):
        activate_profile(
            "missing",
            registry=registry,
            project_dir=project,
            state_file=state_file,
        )
    assert not target.exists()
    assert not state_file.exists()

    target.write_text("{not json", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        activate_profile(
            "core", registry=registry, project_dir=project, state_file=state_file
        )
    assert target.read_text(encoding="utf-8") == "{not json"
    assert not (project / ".pax" / "mcp_servers.json.bak").exists()

    target.write_text(
        json.dumps(
            {
                "servers": {
                    "alpha": {
                        "type": "http",
                        "url": "http://localhost:9911/mcp",
                        "env": {"BAD": "yes"},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ConfigurationError):
        activate_profile(
            "core", registry=registry, project_dir=project, state_file=state_file
        )
    assert not (project / ".pax" / "mcp_servers.json.bak").exists()

    target.unlink()
    other = tmp_path / "elsewhere.json"
    other.write_text('{"servers": {}}\n', encoding="utf-8")
    target.symlink_to(other)
    with pytest.raises(ConfigurationError):
        activate_profile(
            "core", registry=registry, project_dir=project, state_file=state_file
        )
    assert json.loads(other.read_text(encoding="utf-8")) == {"servers": {}}
    assert not state_file.exists()

    target.unlink()
    target.parent.rmdir()
    target.parent.symlink_to(tmp_path / "real-pax-dir")
    with pytest.raises(ConfigurationError):
        activate_profile(
            "core", registry=registry, project_dir=project, state_file=state_file
        )
    assert not state_file.exists()


@pytest.mark.req(["REQ-MCP-004", "REQ-MCP-005"])
def test_unowned_invalid_entries_and_unknown_top_level_keys_are_preserved(
    tmp_path: Path,
) -> None:
    registry = _registry(tmp_path)
    project = _project(tmp_path)
    state_file = tmp_path / "state" / "mcp" / "pax_profiles.json"
    foreign_entry = {
        "type": "http",
        "url": "https://foreign.example.test/mcp",
        "unexpected_field": True,
    }
    target = _write_target(
        project,
        {
            "session_buddy": foreign_entry,
            "alpha": {"type": "http", "url": "http://old-host:1/mcp"},
        },
    )
    raw = json.loads(target.read_text(encoding="utf-8"))
    raw["unknown_top_level"] = {"keep": True}
    target.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")

    activate_profile(
        "core",
        registry=registry,
        project_dir=project,
        state_file=state_file,
    )

    written = json.loads(target.read_text(encoding="utf-8"))
    assert written["servers"]["session_buddy"] == foreign_entry
    assert written["servers"]["alpha"]["url"] == "http://localhost:9911/mcp"
    assert written["servers"]["beta"]["command"] == "beta-mcp"
    assert written["unknown_top_level"] == {"keep": True}


@pytest.mark.req(["REQ-MCP-004", "REQ-MCP-005"])
def test_user_scope_preserves_trusted_projects_and_unowned_servers(
    tmp_path: Path,
) -> None:
    registry = _registry(tmp_path)
    home = tmp_path / "home"
    user_config = home / ".config" / "pydantic-ai-pax" / "mcp.json"
    user_config.parent.mkdir(parents=True)
    trusted = {"/repo/.pax/mcp_servers.json": "digest-abc"}
    user_config.write_text(
        json.dumps(
            {
                "servers": {"runpod": UNOWNED_ENTRY},
                "trusted_projects": trusted,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    state_file = tmp_path / "state" / "mcp" / "pax_profiles.json"

    result = activate_profile(
        "core",
        registry=registry,
        scope="user",
        project_dir=tmp_path / "repo",
        state_file=state_file,
        home=home,
        xdg_config_home="",
    )

    assert result.target == user_config.resolve()
    written = json.loads(user_config.read_text(encoding="utf-8"))
    assert written["trusted_projects"] == trusted
    assert set(written["servers"]) == {"runpod", "alpha", "beta"}
    assert written["servers"]["runpod"] == UNOWNED_ENTRY
    assert (user_config.parent / "mcp.json.bak").is_file()
    assert str(user_config.resolve()) in load_profiles_state(state_file).targets


@pytest.mark.req(["REQ-MCP-004", "REQ-MCP-005"])
def test_cli_rejects_non_pax_client_without_writing(
    tmp_path: Path, monkeypatch
) -> None:
    project = tmp_path / "repo"
    project.mkdir()
    monkeypatch.setattr(core_paths, "STATE_DIR", tmp_path / "state")
    monkeypatch.chdir(project)

    result = runner.invoke(mcp_app, ["use", "web-dev", "--client", "codex"])

    assert result.exit_code == 1
    assert "only 'pax' is supported" in result.output
    assert not (project / ".pax").exists()
    assert not (tmp_path / "state").exists()


@pytest.mark.req(["REQ-MCP-003", "REQ-MCP-004", "REQ-MCP-005"])
def test_pax_only_list_detection_reads_pax_configs(tmp_path: Path) -> None:
    home = tmp_path / "home"
    project = tmp_path / "repo"
    (home / ".config" / "pydantic-ai-pax").mkdir(parents=True)
    (project / ".pax").mkdir(parents=True)
    (home / ".config" / "pydantic-ai-pax" / "mcp.json").write_text(
        json.dumps({"servers": {"alpha": {"type": "http", "url": "http://a"}}}),
        encoding="utf-8",
    )
    (project / ".pax" / "mcp_servers.json").write_text(
        json.dumps({"servers": {"beta": {"type": "stdio", "command": "beta"}}}),
        encoding="utf-8",
    )
    (project / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"gamma": {"type": "http", "url": "http://g"}}}),
        encoding="utf-8",
    )

    state = mcp_cli.detect_pax_config(
        home=home, project_dir=project, xdg_config_home=""
    )

    assert state.configured_servers == frozenset({"alpha", "beta", "gamma"})
    assert len(state.existing_paths) == 3
