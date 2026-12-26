from __future__ import annotations

from types import SimpleNamespace

from click.testing import CliRunner
import pytest

from mahavishnu.a2a.client import A2AResult
from mahavishnu.core.config import A2AAgentEntry, A2ASettings
from mahavishnu.core.errors import ErrorCode, MahavishnuError


def _settings(*, agents: list[A2AAgentEntry] | None = None) -> SimpleNamespace:
    return SimpleNamespace(a2a=A2ASettings(agents=agents or []))


@pytest.mark.unit
def test_a2a_subcommands_wired_in_main_cli() -> None:
    from mahavishnu._main_cli import app

    registered = {grp.name for grp in app.registered_groups if grp.name}
    assert "a2a" in registered


@pytest.mark.unit
def test_a2a_agents_lists_registered_agents(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mahavishnu._main_cli import app

    agents = [
        A2AAgentEntry(
            name="pax",
            url="http://127.0.0.1:8695",
            description="sidecar",
            api_key_env="PAX_A2A_TOKEN",
        )
    ]
    monkeypatch.setattr(
        "mahavishnu.cli.a2a_cli.get_settings", lambda: _settings(agents=agents)
    )
    result = CliRunner().invoke(app, ["a2a", "agents"])
    assert result.exit_code == 0, result.output
    assert "pax" in result.output
    assert "http://127.0.0.1:8695" in result.output


@pytest.mark.unit
def test_a2a_agents_reports_empty_registry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mahavishnu._main_cli import app

    monkeypatch.setattr("mahavishnu.cli.a2a_cli.get_settings", lambda: _settings())
    result = CliRunner().invoke(app, ["a2a", "agents"])
    assert result.exit_code == 0, result.output
    assert "No A2A agents registered" in result.output


@pytest.mark.unit
def test_a2a_send_prints_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    from mahavishnu._main_cli import app
    from mahavishnu.a2a.client import A2AClient

    seen: list[tuple[str, str, str | None]] = []

    async def fake_send(
        self: A2AClient,
        agent: str,
        prompt: str,
        *,
        context_id: str | None = None,
        task_id: str | None = None,
    ) -> A2AResult:
        seen.append((agent, prompt, context_id))
        return A2AResult(
            agent=agent,
            task_id="t1",
            context_id=context_id or "c1",
            state="completed",
            text="sidecar answer",
        )

    agents = [A2AAgentEntry(name="pax", url="http://127.0.0.1:8695")]
    monkeypatch.setattr(
        "mahavishnu.cli.a2a_cli.get_settings", lambda: _settings(agents=agents)
    )
    monkeypatch.setattr(A2AClient, "send_task", fake_send)
    result = CliRunner().invoke(
        app, ["a2a", "send", "pax", "hello", "--context-id", "ctx-1"]
    )
    assert result.exit_code == 0, result.output
    assert "sidecar answer" in result.output
    assert seen == [("pax", "hello", "ctx-1")]


@pytest.mark.unit
def test_a2a_send_reports_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    from mahavishnu._main_cli import app
    from mahavishnu.a2a.client import A2AClient

    async def fake_send(self: A2AClient, *args: object, **kwargs: object) -> A2AResult:
        raise MahavishnuError(
            "A2A agent 'ghost' is not registered",
            error_code=ErrorCode.A2A_AGENT_NOT_FOUND,
        )

    monkeypatch.setattr("mahavishnu.cli.a2a_cli.get_settings", lambda: _settings())
    monkeypatch.setattr(A2AClient, "send_task", fake_send)
    result = CliRunner().invoke(app, ["a2a", "send", "ghost", "hi"])
    assert result.exit_code == 1
    assert "not registered" in result.output
