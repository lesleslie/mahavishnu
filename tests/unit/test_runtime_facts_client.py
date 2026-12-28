"""Unit tests for the ``CommonMCPClient`` runtime-facts push (Plan #16 Task 13).

``MahavishnuApp.report_runtime_facts`` must:

* resolve the ``mahavishnu`` service token once per batch
  (``resolve_service_token("mahavishnu")``);
* open exactly one ``CommonMCPClient`` session for the batch and close it;
* call ``oneiric_report_runtime`` with exactly the five arguments
  ``domain / key / provider / runtime_facts / caller_component`` and a
  per-call timeout — no JSON-RPC envelope, no raw ``tools/call`` POST;
* record a circuit-breaker failure on every consumed error channel
  (missing/unsafe token, session open, ``MCPError``, timeout, HTTP 5xx,
  connection, loopback guard, ``isError`` / ``success: false``) while
  staying fail-soft;
* keep pushing the remaining adapters after one adapter fails;
* log at most once per open circuit so the 5 s watcher cannot spam.

The tests patch the upstream ``mcp_common`` symbols rather than
``mahavishnu.core.app`` attributes: the production code imports them
inside the method, so the patch is what the method actually resolves.
"""

from __future__ import annotations

import ast
import asyncio
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, Self

from mcp.shared.exceptions import MCPError
from mcp_common.auth.exceptions import (
    LocalTokenFilePermissionError,
    LocalTokenNotFoundError,
)
from mcp_common.clients.common_mcp_client import (
    MCPClientConnectionError,
    MCPClientHTTPError,
    MCPClientTimeoutError,
)

from mahavishnu.core import app as app_module
from mahavishnu.core.app import MahavishnuApp
from mahavishnu.core.resilience import CircuitBreaker, CircuitState
from mahavishnu.core.runtime_facts import RuntimeFactsBuilder

if TYPE_CHECKING:
    import pytest

LOGGER_NAME = "mahavishnu.app.report_runtime_facts"
SENTINEL_TOKEN = "SENTINEL-TOKEN-DO-NOT-LOG"
URL_ENV_VAR = "MAHAVISHNU__ONBOARDING__ONEIRIC_URL"
TIMEOUT_ENV_VAR = "MAHAVISHNU__ONBOARDING__ONEIRIC_TIMEOUT_SECONDS"
REPORT_TOOL = "oneiric_report_runtime"
FIVE_ARGUMENTS = frozenset(
    {"domain", "key", "provider", "runtime_facts", "caller_component"}
)


class _StubAdapter:
    """Minimal stand-in for an ``OrchestratorAdapter``."""

    def __init__(self, key: str) -> None:
        self.provider = key
        self.version = "1.0.0"
        self.capabilities: Any = [f"{key}.execute"]
        self.enabled = True
        self.metadata: dict[str, Any] = {"adapter_key": key}


class _RecordingBreaker(CircuitBreaker):
    """Real breaker that counts the failures routed through it."""

    def __init__(self, *, threshold: int = 1, timeout: int = 60) -> None:
        super().__init__(threshold=threshold, timeout=timeout)
        self.recorded_failures = 0

    def record_failure(self) -> None:
        self.recorded_failures += 1
        super().record_failure()


class _FakeResult:
    """Minimal ``CallToolResult`` double understood by ``tool_result_payload``."""

    def __init__(
        self,
        *,
        is_error: bool = False,
        payload: dict[str, Any] | None = None,
    ) -> None:
        self.structured_content = {"success": True} if payload is None else payload
        self.is_error = is_error
        self.content: list[Any] = []


class _FakeClient:
    """Async context manager double for ``CommonMCPClient``."""

    def __init__(self, factory: _FakeClientFactory) -> None:
        self._factory = factory

    async def __aenter__(self) -> Self:
        self._factory.entered += 1
        if self._factory.enter_error is not None:
            raise self._factory.enter_error
        return self

    async def __aexit__(self, *exc_info: object) -> bool:
        self._factory.exited += 1
        return False

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        timeout: float | None = None,
    ) -> Any:
        self._factory.calls.append(
            {"name": name, "arguments": arguments, "timeout": timeout}
        )
        outcome = self._factory.on_call
        if callable(outcome):
            outcome = outcome(name, arguments)
        if isinstance(outcome, BaseException):
            raise outcome
        return _FakeResult() if outcome is None else outcome


class _FakeClientFactory:
    """Records construction, context entry/exit and every ``call_tool``."""

    def __init__(
        self,
        *,
        on_call: Any = None,
        enter_error: BaseException | None = None,
    ) -> None:
        self.constructions: list[dict[str, Any]] = []
        self.calls: list[dict[str, Any]] = []
        self.entered = 0
        self.exited = 0
        self.on_call = on_call
        self.enter_error = enter_error

    def __call__(
        self,
        base_url: str,
        timeout: float = 30.0,
        token: str | None = None,
    ) -> _FakeClient:
        self.constructions.append(
            {"base_url": base_url, "timeout": timeout, "token": token}
        )
        return _FakeClient(self)


def _install_token(
    monkeypatch: pytest.MonkeyPatch,
    *,
    token: str = SENTINEL_TOKEN,
    error: BaseException | None = None,
) -> list[str]:
    """Patch ``resolve_service_token``; return the components it was asked for."""
    components: list[str] = []

    def _resolve(component: str, **_kwargs: Any) -> str:
        components.append(component)
        if error is not None:
            raise error
        return token

    monkeypatch.setattr("mcp_common.auth.local_token.resolve_service_token", _resolve)
    return components


def _install_client(
    monkeypatch: pytest.MonkeyPatch,
    *,
    on_call: Any = None,
    enter_error: BaseException | None = None,
) -> _FakeClientFactory:
    """Patch ``CommonMCPClient`` with a recording factory."""
    factory = _FakeClientFactory(on_call=on_call, enter_error=enter_error)
    monkeypatch.setattr("mcp_common.clients.common_mcp_client.CommonMCPClient", factory)
    return factory


def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Drop the Oneiric URL/timeout overrides so defaults are deterministic."""
    monkeypatch.delenv(URL_ENV_VAR, raising=False)
    monkeypatch.delenv(TIMEOUT_ENV_VAR, raising=False)


def _two_adapters() -> dict[str, _StubAdapter]:
    return {"agno": _StubAdapter("agno"), "prefect": _StubAdapter("prefect")}


def _bare_app(
    adapters: dict[str, _StubAdapter], *, breaker: CircuitBreaker
) -> MahavishnuApp:
    """Construct a ``MahavishnuApp`` without running the full ``__init__``."""
    app = MahavishnuApp.__new__(MahavishnuApp)
    app.adapters = adapters
    app.runtime_facts_lock = asyncio.Lock()
    app.circuit_breaker = breaker
    return app


async def test_push_sends_five_arguments_with_token_and_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One token resolution, one session, five arguments, per-call timeout."""
    _clean_env(monkeypatch)
    components = _install_token(monkeypatch)
    factory = _install_client(monkeypatch)
    app = _bare_app(_two_adapters(), breaker=_RecordingBreaker(threshold=5))

    await app.report_runtime_facts()

    assert components == ["mahavishnu"]
    assert len(factory.constructions) == 1
    construction = factory.constructions[0]
    assert construction["token"] == SENTINEL_TOKEN
    assert construction["timeout"] == app.DEFAULT_PUSH_TIMEOUT_SECONDS
    assert factory.entered == 1
    assert factory.exited == 1

    assert [call["name"] for call in factory.calls] == [REPORT_TOOL, REPORT_TOOL]
    for call, key in zip(factory.calls, ("agno", "prefect"), strict=True):
        arguments = call["arguments"]
        assert set(arguments) == FIVE_ARGUMENTS
        assert "envelope" not in arguments
        assert arguments["domain"] == "engine"
        assert arguments["key"] == key
        assert arguments["provider"] == key
        assert arguments["caller_component"] == "mahavishnu"
        assert arguments["runtime_facts"]["source"] == "mahavishnu.adapters"
        assert call["timeout"] == app.DEFAULT_PUSH_TIMEOUT_SECONDS


async def test_missing_token_and_client_errors_trip_circuit_breaker_without_log_spam(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Every consumed error channel records a breaker failure, fail-soft."""
    channels: tuple[dict[str, Any], ...] = (
        {"label": "missing token", "token_error": LocalTokenNotFoundError("none")},
        {
            "label": "token permission",
            "token_error": LocalTokenFilePermissionError("unsafe"),
        },
        {
            "label": "session open",
            "enter_error": MCPClientConnectionError("refused"),
        },
        {
            "label": "loopback guard",
            "url": "http://oneiric.example.com/mcp",
            "real_client": True,
        },
        {"label": "mcp error", "on_call": MCPError(-32000, "boom")},
        {"label": "timeout", "on_call": MCPClientTimeoutError("timed out")},
        {
            "label": "http 5xx",
            "on_call": MCPClientHTTPError("server error", status_code=503),
        },
        {
            "label": "connection",
            "on_call": MCPClientConnectionError("connection closed"),
        },
        {"label": "isError result", "on_call": _FakeResult(is_error=True)},
        {"label": "success false", "on_call": _FakeResult(payload={"success": False})},
    )

    for channel in channels:
        label = channel["label"]
        with monkeypatch.context() as mp:
            _clean_env(mp)
            if "url" in channel:
                mp.setenv(URL_ENV_VAR, channel["url"])
            _install_token(mp, error=channel.get("token_error"))
            if not channel.get("real_client"):
                _install_client(
                    mp,
                    on_call=channel.get("on_call"),
                    enter_error=channel.get("enter_error"),
                )
            breaker = _RecordingBreaker(threshold=1)
            app = _bare_app(_two_adapters(), breaker=breaker)

            with caplog.at_level(logging.DEBUG, logger=LOGGER_NAME):
                await app.report_runtime_facts()

            assert breaker.recorded_failures == 1, label
            assert breaker.state is CircuitState.OPEN, label
            assert SENTINEL_TOKEN not in caplog.text, label

    # Watcher ticks against an already-open circuit must not spam the log.
    with monkeypatch.context() as mp:
        _clean_env(mp)
        _install_token(mp)
        factory = _install_client(mp)
        breaker = _RecordingBreaker(threshold=1)
        breaker.record_failure()
        app = _bare_app(_two_adapters(), breaker=breaker)

        caplog.clear()
        with caplog.at_level(logging.DEBUG, logger=LOGGER_NAME):
            for _ in range(3):
                await app.report_runtime_facts()

        records = [record for record in caplog.records if record.name == LOGGER_NAME]
        warnings = [record for record in records if record.levelno >= logging.WARNING]
        assert len(warnings) == 1
        assert len(records) == 1
        assert SENTINEL_TOKEN not in caplog.text
        assert factory.constructions == []
        assert factory.calls == []


async def test_partial_adapter_failure_continues_remaining_adapters(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A failing adapter is logged and recorded; the next adapter still pushes."""

    def _on_call(name: str, arguments: dict[str, Any]) -> Any:
        if arguments["key"] == "agno":
            return MCPError(-32000, "boom")
        return _FakeResult()

    _clean_env(monkeypatch)
    _install_token(monkeypatch)
    factory = _install_client(monkeypatch, on_call=_on_call)
    breaker = _RecordingBreaker(threshold=3)
    app = _bare_app(_two_adapters(), breaker=breaker)

    with caplog.at_level(logging.INFO, logger=LOGGER_NAME):
        await app.report_runtime_facts()

    assert [call["arguments"]["key"] for call in factory.calls] == ["agno", "prefect"]
    assert breaker.recorded_failures == 1
    assert "adapter=agno status=fail" in caplog.text
    assert "adapter=prefect status=ok" in caplog.text
    assert factory.exited == 1


def test_runtime_facts_builder_legacy_shape_unchanged() -> None:
    """``RuntimeFactsBuilder.build_all`` keeps the legacy wire shape."""
    app = _bare_app(_two_adapters(), breaker=_RecordingBreaker(threshold=3))

    payload = RuntimeFactsBuilder(app).build_all()

    assert set(payload) == {"adapters", "count", "available_names"}
    assert payload["count"] == 2
    assert sorted(payload["available_names"]) == ["agno", "prefect"]
    for row in payload["adapters"].values():
        assert set(row) == {"enabled", "health", "type", "features"}


def test_runtime_facts_builder_serializes_adapter_capability_flags() -> None:
    from mahavishnu.core.adapters_contract import AdapterCapabilities

    adapter = _StubAdapter("prefect")
    adapter.capabilities = AdapterCapabilities(
        can_deploy_flows=True,
        supports_multi_agent=True,
    )
    app = _bare_app({"prefect": adapter}, breaker=_RecordingBreaker(threshold=3))

    payload = RuntimeFactsBuilder(app).build_all()

    assert payload["adapters"]["prefect"]["features"] == [
        "can_deploy_flows",
        "supports_multi_agent",
    ]


async def test_rapid_repeated_pushes_open_and_close_client_sessions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two consecutive batches each enter and exit their own client session."""
    _clean_env(monkeypatch)
    _install_token(monkeypatch)
    factory = _install_client(monkeypatch)
    app = _bare_app(_two_adapters(), breaker=_RecordingBreaker(threshold=5))

    await app.report_runtime_facts()
    await app.report_runtime_facts()

    assert len(factory.constructions) == 2
    assert factory.entered == 2
    assert factory.exited == 2


def test_report_push_region_has_no_raw_jsonrpc_post() -> None:
    """``report_runtime_facts`` and ``_push`` carry no raw JSON-RPC transport."""
    source = Path(app_module.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    report = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.AsyncFunctionDef)
        and node.name == "report_runtime_facts"
    )
    push = next(
        node
        for node in ast.walk(report)
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "_push"
    )

    for node in (report, push):
        region = ast.get_source_segment(source, node)
        assert region is not None
        assert "tools/call" not in region
        assert "jsonrpc" not in region
        assert "httpx" not in region
        assert "envelope" not in region
        assert not any(
            isinstance(child, ast.Import | ast.ImportFrom)
            and any(alias.name.startswith("httpx") for alias in child.names)
            for child in ast.walk(node)
        )

    assert REPORT_TOOL in (ast.get_source_segment(source, push) or "")
