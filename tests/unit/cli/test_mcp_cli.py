"""Unit tests for ``mahavishnu.cli.mcp_cli`` and its registry CLI commands."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import re
from typing import Self
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from structlog.testing import capture_logs
from typer.testing import CliRunner

from mahavishnu.cli import mcp_cli
from mahavishnu.cli.mcp_cli import (
    PaxConfigState,
    ProbeResult,
    detect_pax_config,
    echo_registry_status,
    mcp_app,
    probe_registry,
    probe_tool_counts,
)
from mahavishnu.core import paths as core_paths
from mahavishnu.core.errors import ValidationError
from mahavishnu.mcp.registry import load_registry

pytestmark = pytest.mark.unit

runner = CliRunner()


def _tmp_registry(tmp_path: Path) -> object:
    servers = tmp_path / "servers.yaml"
    servers.write_text(
        """
servers:
  - name: alpha
    transport: http
    url: http://localhost:9911/mcp
    health:
      url: http://localhost:9911/health
      expect_status: 200
    env:
      ALPHA_TOOL_PROFILE: standard
  - name: beta
    transport: stdio
    command: beta-mcp
  - name: gamma
    transport: http
    url: http://localhost:9912/mcp
    enabled_by_default: false
    harnesses: [claude-code]
""",
        encoding="utf-8",
    )
    profiles = tmp_path / "profiles.yaml"
    profiles.write_text(
        "profiles:\n  core:\n    description: Core\n    servers: [alpha, beta]\n",
        encoding="utf-8",
    )
    return load_registry(servers, profiles)


# ---------------------------------------------------------------------------
# mcp list / profile commands
# ---------------------------------------------------------------------------


def test_mcp_list_prints_urls_profiles_and_pax_state(monkeypatch) -> None:
    state = PaxConfigState(
        config_paths=(Path("/tmp/mcp.json"),),
        existing_paths=(Path("/tmp/mcp.json"),),
        configured_servers=frozenset({"mahavishnu"}),
    )
    monkeypatch.setattr(mcp_cli, "detect_pax_config", lambda **_: state)

    result = runner.invoke(mcp_app, ["list"])

    assert result.exit_code == 0, result.output
    assert "PAX" in result.output
    assert "http://localhost:8680/mcp" in result.output
    assert "mahavishnu" in result.output
    assert "bodai-full" in result.output
    assert "crow" in result.output
    assert "crow-mcp" in result.output
    lines = result.output.splitlines()
    mahavishnu_line = next(line for line in lines if line.startswith("mahavishnu"))
    crow_line = next(line for line in lines if line.startswith("crow "))
    assert mahavishnu_line.split()[-1] == "yes"
    assert crow_line.split()[-1] == "no"


def test_mcp_list_handles_no_pax_config(monkeypatch) -> None:
    monkeypatch.setattr(
        mcp_cli,
        "detect_pax_config",
        lambda **_: PaxConfigState(
            config_paths=(Path("/tmp/mcp.json"),),
            existing_paths=(),
            configured_servers=frozenset(),
        ),
    )
    result = runner.invoke(mcp_app, ["list"])
    assert result.exit_code == 0, result.output
    assert "mahavishnu" in result.output


def test_mcp_profile_list_and_show() -> None:
    listed = runner.invoke(mcp_app, ["profile", "list"])
    assert listed.exit_code == 0, listed.output
    assert "bodai-full" in listed.output
    assert "web-dev" in listed.output

    shown = runner.invoke(mcp_app, ["profile", "show", "web-dev"])
    assert shown.exit_code == 0, shown.output
    assert "Profile: web-dev" in shown.output
    assert "chrome-devtools" in shown.output
    assert "chrome-devtools-mcp" in shown.output


def test_mcp_profile_show_unknown_exits_nonzero() -> None:
    result = runner.invoke(mcp_app, ["profile", "show", "nope"])
    assert result.exit_code == 1
    assert "Unknown MCP profile" in result.output


def test_mcp_list_exits_nonzero_on_registry_failure(monkeypatch) -> None:
    def _fail(*_args, **_kwargs):
        raise ValidationError("broken registry")

    monkeypatch.setattr(mcp_cli, "load_registry", _fail)
    result = runner.invoke(mcp_app, ["list"])
    assert result.exit_code == 1
    assert "broken registry" in result.output


def test_mcp_list_prints_tool_profile_column(monkeypatch) -> None:
    monkeypatch.setattr(
        mcp_cli,
        "detect_pax_config",
        lambda **_: PaxConfigState((), (), frozenset({"mahavishnu"})),
    )
    result = runner.invoke(mcp_app, ["list"])
    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    header = next(line for line in lines if line.startswith("NAME"))
    assert "TOOL_PROFILE" in header
    assert header.split()[-1] == "PAX"
    mahavishnu_line = next(line for line in lines if line.startswith("mahavishnu"))
    crow_line = next(line for line in lines if line.startswith("crow "))
    assert mahavishnu_line.split()[-2] == "standard"
    assert mahavishnu_line.split()[-1] == "yes"
    assert crow_line.split()[-2] == "-"
    assert crow_line.split()[-1] == "no"


def test_mcp_list_tools_probes_and_renders_column(monkeypatch) -> None:
    monkeypatch.setattr(
        mcp_cli,
        "detect_pax_config",
        lambda **_: PaxConfigState((), (), frozenset({"mahavishnu"})),
    )
    calls: list[tuple[str, ...]] = []

    async def _fake_counts(registry, *, timeout=2.0):
        del timeout
        calls.append(tuple(registry.servers))
        return {
            name: (109 if name == "mahavishnu" else None) for name in registry.servers
        }

    monkeypatch.setattr(mcp_cli, "probe_tool_counts", _fake_counts)
    result = runner.invoke(mcp_app, ["list", "--tools"])
    assert result.exit_code == 0, result.output
    assert calls == [tuple(load_registry().servers)]
    lines = result.output.splitlines()
    header = next(line for line in lines if line.startswith("NAME"))
    header_fields = header.split()
    assert "TOOLS" in header_fields
    assert header_fields[-1] == "PAX"
    assert header_fields.index("TOOLS") < header_fields.index("PAX")
    mahavishnu_line = next(line for line in lines if line.startswith("mahavishnu"))
    crow_line = next(line for line in lines if line.startswith("crow "))
    assert mahavishnu_line.split()[-3:] == ["standard", "109", "yes"]
    assert crow_line.split()[-2:] == ["-", "no"]


def test_probe_tool_counts_probes_http_and_logs_failure(
    tmp_path: Path, monkeypatch
) -> None:
    registry = _tmp_registry(tmp_path)

    async def _fake_list(url: str) -> int:
        if url == "http://localhost:9911/mcp":
            return 42
        raise OSError("connection refused")

    monkeypatch.setattr(mcp_cli, "_list_tool_count", _fake_list)
    with capture_logs() as logs:
        counts = asyncio.run(probe_tool_counts(registry))

    assert counts == {"alpha": 42, "beta": None, "gamma": None}
    failures = [
        entry for entry in logs if entry.get("event") == "mcp.tools.probe_failed"
    ]
    assert any(entry["server"] == "gamma" for entry in failures)
    assert not any(entry["server"] == "beta" for entry in failures)


def _launcher_registry(tmp_path: Path) -> object:
    servers = tmp_path / "launcher_servers.yaml"
    servers.write_text(
        """
servers:
  - name: alpha
    transport: http
    url: http://localhost:9911/mcp
    env:
      ALPHA_TOOL_PROFILE: standard
    launcher:
      module: alpha_mcp
      priority: 2
      process_type: Standard
  - name: beta
    transport: http
    url: http://127.0.0.1:9912/mcp
    env:
      BETA_TOKEN: x
    launcher:
      service: beta-svc
      module: beta_mcp
      checkout: beta-checkout
  - name: gamma
    transport: stdio
    command: gamma-mcp
    env:
      GAMMA_TOKEN: secret
""",
        encoding="utf-8",
    )
    profiles = tmp_path / "launcher_profiles.yaml"
    profiles.write_text(
        """
profiles:
  core:
    servers: [alpha]
""",
        encoding="utf-8",
    )
    return load_registry(servers, profiles)


def test_mcp_launcher_views_and_env(tmp_path: Path, monkeypatch) -> None:
    registry = _launcher_registry(tmp_path)
    monkeypatch.setattr(mcp_cli, "load_registry", lambda *_a, **_k: registry)

    ctl = runner.invoke(mcp_app, ["launcher", "--view", "ctl"])
    assert ctl.exit_code == 0, ctl.output
    ctl_lines = ctl.output.splitlines()
    assert "alpha:alpha_mcp:9911:2:Standard:" in ctl_lines
    assert "beta-svc:beta_mcp:9912:3:Background:beta-checkout" in ctl_lines
    assert not any(line.startswith("gamma") for line in ctl_lines)

    default_view = runner.invoke(mcp_app, ["launcher"])
    assert default_view.exit_code == 0, default_view.output
    assert "alpha:alpha_mcp:9911:2:Standard:" in default_view.output.splitlines()

    supervisor = runner.invoke(mcp_app, ["launcher", "--view", "supervisor"])
    assert supervisor.exit_code == 0, supervisor.output
    sup_lines = supervisor.output.splitlines()
    assert "alpha:9911:2:standard" in sup_lines
    assert "beta-svc:9912:3:-" in sup_lines
    assert not any(line.startswith("gamma") for line in sup_lines)

    by_name = runner.invoke(mcp_app, ["launcher", "--view", "env", "--server", "gamma"])
    assert by_name.exit_code == 0, by_name.output
    assert by_name.output.strip() == "GAMMA_TOKEN=secret"

    by_service = runner.invoke(
        mcp_app, ["launcher", "--view", "env", "--server", "beta-svc"]
    )
    assert by_service.exit_code == 0, by_service.output
    assert by_service.output.strip() == "BETA_TOKEN=x"

    all_env = runner.invoke(mcp_app, ["launcher", "--view", "env"])
    assert all_env.exit_code == 0, all_env.output
    assert all_env.output.splitlines() == [
        "alpha:ALPHA_TOOL_PROFILE=standard",
        "beta-svc:BETA_TOKEN=x",
    ]


def test_mcp_launcher_views_write_only_contract_rows_to_stdout() -> None:
    ctl = runner.invoke(mcp_app, ["launcher", "--view", "ctl"])
    assert ctl.exit_code == 0, ctl.output
    ctl_lines = ctl.stdout.splitlines()
    assert ctl_lines
    for line in ctl_lines:
        assert re.fullmatch(
            r"[^:\s]+:[^:\s]+:\d+:[1-3]:(Background|Standard):\S*", line
        ), line
    assert "mahavishnu:mahavishnu:8680:2:Standard:" in ctl_lines

    supervisor = runner.invoke(mcp_app, ["launcher", "--view", "supervisor"])
    assert supervisor.exit_code == 0, supervisor.output
    sup_lines = supervisor.stdout.splitlines()
    assert sup_lines
    for line in sup_lines:
        assert re.fullmatch(r"[^:\s]+:\d+:[1-3]:\S+", line), line
    assert "mahavishnu:8680:2:standard" in sup_lines

    env = runner.invoke(
        mcp_app, ["launcher", "--view", "env", "--server", "mahavishnu"]
    )
    assert env.exit_code == 0, env.output
    env_lines = env.stdout.splitlines()
    assert env_lines == ["MAHAVISHNU_TOOL_PROFILE=standard"]
    for line in env_lines:
        assert re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", line), line

    bulk_env = runner.invoke(mcp_app, ["launcher", "--view", "env"])
    assert bulk_env.exit_code == 0, bulk_env.output
    bulk_lines = bulk_env.stdout.splitlines()
    assert "mahavishnu:MAHAVISHNU_TOOL_PROFILE=standard" in bulk_lines
    for line in bulk_lines:
        assert re.fullmatch(r"[^:\s]+:[A-Za-z_][A-Za-z0-9_]*=.*", line), line


def test_mcp_launcher_env_errors_and_invalid_view(tmp_path: Path, monkeypatch) -> None:
    registry = _launcher_registry(tmp_path)
    monkeypatch.setattr(mcp_cli, "load_registry", lambda *_a, **_k: registry)

    unknown = runner.invoke(mcp_app, ["launcher", "--view", "env", "--server", "nope"])
    assert unknown.exit_code == 1
    assert "Unknown launcher server" in unknown.output

    invalid = runner.invoke(mcp_app, ["launcher", "--view", "other"])
    assert invalid.exit_code == 1
    assert "Unknown launcher view" in invalid.output


# ---------------------------------------------------------------------------
# status probe
# ---------------------------------------------------------------------------


class _FakeResponse:
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code


class _FakeAsyncClient:
    def __init__(self, responses: dict[str, object]) -> None:
        self._responses = responses

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_args: object) -> bool:
        return False

    async def get(self, url: str, timeout: float | None = None) -> _FakeResponse:
        del timeout
        outcome = self._responses[url]
        if isinstance(outcome, Exception):
            raise outcome
        return _FakeResponse(int(outcome))


def test_probe_registry_reports_reachability_and_logs(
    tmp_path: Path, monkeypatch
) -> None:
    registry = _tmp_registry(tmp_path)
    responses = {
        "http://localhost:9911/health": 200,
        "http://localhost:9912/mcp": 503,
    }
    monkeypatch.setattr(
        mcp_cli.httpx,
        "AsyncClient",
        lambda **_kwargs: _FakeAsyncClient(responses),
    )
    monkeypatch.setattr(mcp_cli.shutil, "which", lambda command: "/usr/bin/beta-mcp")

    with capture_logs() as logs:
        results = asyncio.run(probe_registry(registry))

    by_name = {result.server: result for result in results}
    assert by_name["alpha"].reachable is True
    assert by_name["alpha"].detail == "HTTP 200"
    assert by_name["alpha"].tool_profile == "standard"
    assert by_name["beta"].reachable is True
    assert by_name["beta"].detail == "/usr/bin/beta-mcp"
    assert by_name["beta"].tool_profile is None
    assert by_name["gamma"].reachable is False
    probes = [entry for entry in logs if entry.get("event") == "mcp.status.probe"]
    assert len(probes) == 3
    assert {entry["server"] for entry in probes} == {"alpha", "beta", "gamma"}
    for entry in probes:
        assert "reachable" in entry
        assert "latency_ms" in entry
        assert "tool_profile" in entry
    alpha_probe = next(entry for entry in probes if entry["server"] == "alpha")
    assert alpha_probe["tool_profile"] == "standard"


def test_probe_registry_handles_http_error_and_missing_command(
    tmp_path: Path, monkeypatch
) -> None:
    registry = _tmp_registry(tmp_path)
    responses = {
        "http://localhost:9911/health": OSError("connection refused"),
        "http://localhost:9912/mcp": 200,
    }
    monkeypatch.setattr(
        mcp_cli.httpx,
        "AsyncClient",
        lambda **_kwargs: _FakeAsyncClient(responses),
    )
    monkeypatch.setattr(mcp_cli.shutil, "which", lambda command: None)

    with capture_logs() as logs:
        results = asyncio.run(probe_registry(registry))

    by_name = {result.server: result for result in results}
    assert by_name["alpha"].reachable is False
    assert "OSError" in by_name["alpha"].detail
    assert by_name["beta"].reachable is False
    assert "command not found" in by_name["beta"].detail
    assert by_name["gamma"].reachable is True
    assert any(event.get("event") == "mcp.status.probe_failed" for event in logs)


def test_echo_registry_status_renders_table(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    registry = _tmp_registry(tmp_path)
    results = [
        ProbeResult(
            "alpha", "http", "http://localhost:9911/mcp", True, 1.2, "HTTP 200"
        ),
        ProbeResult("beta", "stdio", "beta-mcp", False, 0.1, "command not found"),
    ]
    monkeypatch.setattr(mcp_cli, "probe_registry", AsyncMock(return_value=results))
    monkeypatch.setattr(
        mcp_cli,
        "detect_pax_config",
        lambda **_: PaxConfigState((), (), frozenset({"alpha"})),
    )

    rendered = asyncio.run(echo_registry_status(registry=registry))

    output = capsys.readouterr().out
    assert [result.server for result in rendered] == ["alpha", "beta"]
    assert "MCP registry health:" in output
    assert "REACHABLE" in output
    assert "PAX" in output
    assert "Reachable: 1/2" in output
    assert "HTTP 200" in output
    assert "command not found" in output


def test_mcp_status_command_keeps_legacy_output_and_adds_registry_table(
    monkeypatch,
) -> None:
    from mahavishnu import _main_cli

    results = [
        ProbeResult(
            "mahavishnu", "http", "http://localhost:8680/mcp", True, 2.5, "HTTP 200"
        )
    ]
    monkeypatch.setattr(mcp_cli, "probe_registry", AsyncMock(return_value=results))
    monkeypatch.setattr(
        mcp_cli,
        "detect_pax_config",
        lambda **_: PaxConfigState((), (), frozenset({"mahavishnu"})),
    )
    config = MagicMock()
    config.terminal.enabled = False
    maha = MagicMock()
    maha.config = config
    with (
        patch("mahavishnu._main_cli.MahavishnuApp", return_value=maha),
        patch("mahavishnu.mcp.server_core.FastMCPServer"),
    ):
        result = runner.invoke(_main_cli.app, ["mcp", "status"])

    assert result.exit_code == 0, result.output
    assert "Terminal Management: disabled" in result.output
    assert "To start the server, run" in result.output
    assert "MCP registry health:" in result.output
    assert "REACHABLE" in result.output
    assert "mahavishnu" in result.output
    assert "1/1" in result.output


def test_mcp_status_survives_legacy_bootstrap_failure(monkeypatch) -> None:
    from mahavishnu import _main_cli
    from mahavishnu.core.errors import ConfigurationError

    results = [
        ProbeResult(
            "mahavishnu", "http", "http://localhost:8680/mcp", True, 1.0, "HTTP 200"
        )
    ]
    monkeypatch.setattr(mcp_cli, "probe_registry", AsyncMock(return_value=results))
    monkeypatch.setattr(
        mcp_cli,
        "detect_pax_config",
        lambda **_: PaxConfigState((), (), frozenset()),
    )
    with (
        patch(
            "mahavishnu._main_cli.MahavishnuApp",
            side_effect=ConfigurationError("no local settings"),
        ),
        patch("mahavishnu.mcp.server_core.FastMCPServer"),
    ):
        result = runner.invoke(_main_cli.app, ["mcp", "status"])

    assert result.exit_code == 0, result.output
    assert "Legacy MCP server status unavailable" in result.output
    assert "MCP registry health:" in result.output
    assert "1/1" in result.output


# ---------------------------------------------------------------------------
# Pax config detection
# ---------------------------------------------------------------------------


def test_detect_pax_config_reads_user_project_files(tmp_path: Path) -> None:
    home = tmp_path / "home"
    project = tmp_path / "project"
    (home / ".config" / "pydantic-ai-pax").mkdir(parents=True)
    (project / ".pax").mkdir(parents=True)

    (home / ".config" / "pydantic-ai-pax" / "mcp.json").write_text(
        json.dumps({"servers": {"tavily": {}}, "trusted_projects": {}}),
        encoding="utf-8",
    )
    (project / ".pax" / "mcp_servers.json").write_text(
        json.dumps({"servers": {"mahavishnu": {}}}), encoding="utf-8"
    )
    (project / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"crow": {}}}), encoding="utf-8"
    )

    state = detect_pax_config(home=home, project_dir=project, xdg_config_home="")

    assert state.configured_servers == frozenset({"tavily", "mahavishnu", "crow"})
    assert len(state.existing_paths) == 3
    assert len(state.config_paths) == 3


def test_detect_pax_config_honours_xdg_config_home(tmp_path: Path) -> None:
    xdg = tmp_path / "xdg"
    (xdg / "pydantic-ai-pax").mkdir(parents=True)
    (xdg / "pydantic-ai-pax" / "mcp.json").write_text(
        json.dumps({"servers": {"alpha": {}}}), encoding="utf-8"
    )

    state = detect_pax_config(
        home=tmp_path / "home",
        project_dir=tmp_path / "project",
        xdg_config_home=str(xdg),
    )

    assert state.configured_servers == frozenset({"alpha"})
    assert state.config_paths[0] == xdg / "pydantic-ai-pax" / "mcp.json"


def test_detect_pax_config_unreadable_file_logs_and_continues(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    project = tmp_path / "project"
    (project / ".pax").mkdir(parents=True)
    (project / ".pax" / "mcp_servers.json").write_text("{not json", encoding="utf-8")

    with capture_logs() as logs:
        state = detect_pax_config(home=home, project_dir=project, xdg_config_home="")

    assert state.configured_servers == frozenset()
    assert any(entry.get("event") == "mcp.pax.config_unreadable" for entry in logs)


# ---------------------------------------------------------------------------
# use / sync commands
# ---------------------------------------------------------------------------


def _isolate_activation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    project = tmp_path / "repo"
    project.mkdir()
    state_dir = tmp_path / "state"
    monkeypatch.setattr(core_paths, "STATE_DIR", state_dir)
    monkeypatch.chdir(project)
    return project


@pytest.mark.req(["REQ-MCP-004", "REQ-MCP-005"])
def test_mcp_use_dry_run_and_write(tmp_path: Path, monkeypatch) -> None:
    project = _isolate_activation(tmp_path, monkeypatch)

    dry = runner.invoke(mcp_app, ["use", "web-dev", "--dry-run"])
    assert dry.exit_code == 0, dry.output
    assert "+ chrome-devtools" in dry.output
    assert "+ playwright" in dry.output
    assert "+ fetch" in dry.output
    assert "Dry run: no files written." in dry.output
    assert not (project / ".pax" / "mcp_servers.json").exists()
    assert not (tmp_path / "state").exists()

    applied = runner.invoke(mcp_app, ["use", "web-dev"])
    assert applied.exit_code == 0, applied.output
    assert "Wrote" in applied.output
    assert "/mcp trust accept" in applied.output
    written = json.loads(
        (project / ".pax" / "mcp_servers.json").read_text(encoding="utf-8")
    )
    assert set(written["servers"]) == {"chrome-devtools", "playwright", "fetch"}
    assert written["servers"]["playwright"] == {
        "type": "stdio",
        "command": "npx",
        "args": ["-y", "@playwright/mcp@latest"],
    }

    again = runner.invoke(mcp_app, ["use", "web-dev"])
    assert again.exit_code == 0, again.output
    assert "No entry changes." in again.output
    assert "No config changes" in again.output


@pytest.mark.req(["REQ-MCP-004", "REQ-MCP-005"])
def test_mcp_use_user_scope_honours_xdg_config_home(
    tmp_path: Path, monkeypatch
) -> None:
    project = _isolate_activation(tmp_path, monkeypatch)
    home = tmp_path / "home"
    home.mkdir()
    xdg = tmp_path / "xdg"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))

    result = runner.invoke(mcp_app, ["use", "web-dev", "--scope", "user"])

    assert result.exit_code == 0, result.output
    target = xdg / "pydantic-ai-pax" / "mcp.json"
    assert target.is_file()
    assert not (home / ".config" / "pydantic-ai-pax" / "mcp.json").exists()
    state = detect_pax_config(home=home, project_dir=project)
    assert {"chrome-devtools", "playwright", "fetch"} <= state.configured_servers


@pytest.mark.req(["REQ-MCP-004", "REQ-MCP-005"])
def test_mcp_use_invalid_registry_server_name_exits_cleanly(
    tmp_path: Path, monkeypatch
) -> None:
    project = _isolate_activation(tmp_path, monkeypatch)
    servers = tmp_path / "bad_servers.yaml"
    servers.write_text(
        "servers:\n"
        "  - name: session_buddy\n"
        "    transport: http\n"
        "    url: http://localhost:9911/mcp\n",
        encoding="utf-8",
    )
    profiles = tmp_path / "bad_profiles.yaml"
    profiles.write_text(
        "profiles:\n  core:\n    description: Core\n    servers: [session_buddy]\n",
        encoding="utf-8",
    )
    registry = load_registry(servers, profiles)
    monkeypatch.setattr(mcp_cli, "_load_registry_or_exit", lambda: registry)

    result = runner.invoke(mcp_app, ["use", "core"])

    assert result.exit_code == 1
    assert "Invalid Pax server name" in result.output
    assert "Traceback" not in result.output
    assert not (project / ".pax").exists()


@pytest.mark.req(["REQ-MCP-004", "REQ-MCP-005"])
def test_mcp_sync_without_state_exits_nonzero(tmp_path: Path, monkeypatch) -> None:
    _isolate_activation(tmp_path, monkeypatch)
    result = runner.invoke(mcp_app, ["sync"])
    assert result.exit_code == 1
    assert "No active MCP profile" in result.output


def test_mcp_use_rejects_non_pax_client(tmp_path: Path, monkeypatch) -> None:
    project = _isolate_activation(tmp_path, monkeypatch)
    result = runner.invoke(mcp_app, ["use", "web-dev", "--client", "claude-code"])
    assert result.exit_code == 1
    assert "only 'pax' is supported" in result.output
    assert not (project / ".pax").exists()


def test_mcp_use_rejects_unknown_profile(tmp_path: Path, monkeypatch) -> None:
    project = _isolate_activation(tmp_path, monkeypatch)
    result = runner.invoke(mcp_app, ["use", "nope"])
    assert result.exit_code == 1
    assert "Unknown MCP profile" in result.output
    assert not (project / ".pax").exists()


def test_mcp_use_rejects_unknown_scope(tmp_path: Path, monkeypatch) -> None:
    _isolate_activation(tmp_path, monkeypatch)
    result = runner.invoke(mcp_app, ["use", "web-dev", "--scope", "global"])
    assert result.exit_code == 1
    assert "Unknown MCP scope" in result.output
