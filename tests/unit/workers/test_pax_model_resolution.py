"""terminal-pax model resolution on the WorkerManager -> ShellWorker path.

``mahavishnu workers execute -t terminal-pax`` has no ``--model`` flag, so it
reaches ``ShellWorker`` with no explicit model. Before the catalogue resolver
was threaded through, ``resolve_pax_model`` had nothing to fall back to and
the command always failed with "needs an explicit model or a usable model
route", while the pool and MCP-tool paths (which hold a resolver) worked.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any

import pytest

from mahavishnu.core.errors import ValidationError
from mahavishnu.workers import shell_backend
from mahavishnu.workers.manager import WorkerManager
from mahavishnu.workers.pax_launch import (
    PAX_WORKER_TYPE,
    resolve_catalogue_pax_model,
)
from mahavishnu.workers.registry import get_worker_config
from mahavishnu.workers.shell_backend import ShellWorker

_ROUTED_MODEL = "minimax:MiniMax-M3.1-Flash"
_PROMPT = "summarise the repository layout"


class _FakeTerminalManager:
    """Records the launch so a test can read the env the worker resolved."""

    def __init__(self) -> None:
        self.env_overrides: dict[str, str] = {}
        self.launched = 0

    async def launch_sessions(
        self,
        command: str,
        count: int,
        worker_type: str,
        env_overrides: dict[str, str] | None = None,
    ) -> list[str]:
        self.launched += 1
        self.env_overrides = dict(env_overrides or {})
        return ["sess-1"]


class _RecordingResolver:
    """A resolver double that records the prompts it was asked to route."""

    def __init__(self, result: str | None) -> None:
        self.result = result
        self.prompts: list[str] = []

    def __call__(self, prompt: str) -> str | None:
        self.prompts.append(prompt)
        return self.result


@pytest.fixture(autouse=True)
def _pax_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stand in for the installed Pax executable, database and profile."""
    monkeypatch.setattr(shell_backend, "require_pax_executable", lambda: "/bin/pax")
    monkeypatch.setattr(shell_backend, "require_pax_database", lambda: "/tmp/pax.db")
    monkeypatch.setattr(shell_backend, "require_pax_home", lambda: "/tmp/pax-home")


def _pax_worker(
    terminal: _FakeTerminalManager,
    *,
    model: str | None = None,
    resolver: Any = None,
) -> ShellWorker:
    config = get_worker_config(PAX_WORKER_TYPE)
    assert config is not None
    return ShellWorker(
        config=config,
        terminal_manager=terminal,  # ty: ignore[invalid-argument-type]
        model=model,
        pax_model_resolver=resolver,
    )


async def test_shell_worker_without_model_resolves_through_catalogue() -> None:
    terminal = _FakeTerminalManager()
    resolver = _RecordingResolver(_ROUTED_MODEL)

    await _pax_worker(terminal, resolver=resolver).start(prompt=_PROMPT)

    assert resolver.prompts == [_PROMPT]
    assert terminal.env_overrides["MAHAVISHNU_PAX_MODEL"] == _ROUTED_MODEL


async def test_explicit_model_wins_over_catalogue_route() -> None:
    terminal = _FakeTerminalManager()
    resolver = _RecordingResolver(_ROUTED_MODEL)

    worker = _pax_worker(terminal, model="minimax:explicit", resolver=resolver)
    await worker.start(prompt=_PROMPT)

    assert resolver.prompts == []
    assert terminal.env_overrides["MAHAVISHNU_PAX_MODEL"] == "minimax:explicit"


async def test_unroutable_prompt_still_refuses_instead_of_picking_a_model() -> None:
    terminal = _FakeTerminalManager()
    resolver = _RecordingResolver(None)

    with pytest.raises(ValidationError, match="explicit model or a usable model route"):
        await _pax_worker(terminal, resolver=resolver).start(prompt=_PROMPT)

    assert resolver.prompts == [_PROMPT]
    assert terminal.launched == 0


async def test_no_resolver_and_no_model_still_refuses() -> None:
    terminal = _FakeTerminalManager()

    with pytest.raises(ValidationError, match="explicit model or a usable model route"):
        await _pax_worker(terminal).start(prompt=_PROMPT)

    assert terminal.launched == 0


def _manager(resolver: Any = ...) -> WorkerManager:
    terminal: Any = _FakeTerminalManager()
    manager = (
        WorkerManager(terminal_manager=terminal)
        if resolver is ...
        else WorkerManager(terminal_manager=terminal, pax_model_resolver=resolver)
    )
    # Static env/tool checks depend on the host, not on model routing.
    manager._validate_required_env = lambda worker_type: None
    manager._validate_required_tool = lambda worker_type: None
    return manager


async def test_manager_hands_its_resolver_to_pax_workers() -> None:
    resolver = _RecordingResolver(_ROUTED_MODEL)
    manager = _manager(resolver)

    worker = manager._create_worker(PAX_WORKER_TYPE)
    assert isinstance(worker, ShellWorker)
    await worker.start(prompt=_PROMPT)

    assert resolver.prompts == [_PROMPT]
    terminal = manager.terminal_manager
    assert terminal.env_overrides["MAHAVISHNU_PAX_MODEL"] == _ROUTED_MODEL  # ty: ignore[missing-attribute]


async def test_manager_refuses_when_its_resolver_finds_no_route() -> None:
    manager = _manager(_RecordingResolver(None))

    worker = manager._create_worker(PAX_WORKER_TYPE)

    with pytest.raises(ValidationError, match="explicit model or a usable model route"):
        await worker.start(prompt=_PROMPT)


async def test_manager_explicit_model_kwarg_wins_over_resolver() -> None:
    resolver = _RecordingResolver(_ROUTED_MODEL)
    manager = _manager(resolver)

    worker = manager._create_worker(PAX_WORKER_TYPE, model="minimax:explicit")
    await worker.start(prompt=_PROMPT)

    assert resolver.prompts == []
    terminal = manager.terminal_manager
    assert terminal.env_overrides["MAHAVISHNU_PAX_MODEL"] == "minimax:explicit"  # ty: ignore[missing-attribute]


def test_manager_defaults_to_the_catalogue_resolver() -> None:
    """The CLI builds a bare WorkerManager, so the default must be the route."""
    assert _manager()._pax_model_resolver is resolve_catalogue_pax_model


class _FakeKey:
    def __init__(self, value: str) -> None:
        self._value = value

    def get_secret_value(self) -> str:
        return self._value


def _stub_catalogue_routes(
    monkeypatch: pytest.MonkeyPatch, routes: dict[str, str]
) -> list[str]:
    from oneiric import routing

    tasks: list[str] = []
    monkeypatch.setattr(routing, "load_catalogue", lambda: object())

    def resolve_task_model(task: str, catalogue: Any) -> str | None:
        tasks.append(task)
        return routes.get(str(task).upper())

    monkeypatch.setattr(routing, "resolve_task_model", resolve_task_model)
    provider = SimpleNamespace(
        name="minimax-openai",
        base_url="https://api.minimax.io/v1",
        api_key=_FakeKey("test-key"),
    )
    monkeypatch.setattr(
        routing,
        "resolve_provider",
        lambda model, surface, catalogue: provider,
    )
    monkeypatch.setenv("MINIMAX_API_KEY", "test-key")
    monkeypatch.delenv("MINIMAX_BASE_URL", raising=False)
    return tasks


def test_unmatched_prompt_resolves_to_the_fallback_route(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    tasks = _stub_catalogue_routes(
        monkeypatch,
        {"FALLBACK": "MiniMax-M4", "GENERAL": "MiniMax-M3.1-Flash"},
    )
    with caplog.at_level(logging.INFO, logger="mahavishnu.workers.pax_launch"):
        model = resolve_catalogue_pax_model("tidy the thing up")
    assert model == "minimax:MiniMax-M4"
    assert tasks == ["FALLBACK"]
    assert "source=keyword-unmatched" in caplog.text


def test_matched_prompt_keeps_its_category_route(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    tasks = _stub_catalogue_routes(
        monkeypatch,
        {
            "CODE_GENERATION": "MiniMax-M4",
            "FALLBACK": "MiniMax-M3.1-Flash",
            "GENERAL": "MiniMax-M3.1-Flash",
        },
    )
    with caplog.at_level(logging.INFO, logger="mahavishnu.workers.pax_launch"):
        model = resolve_catalogue_pax_model("write a function to sort a list")
    assert model == "minimax:MiniMax-M4"
    assert tasks == ["code_generation"]
    assert "source=keyword" in caplog.text
