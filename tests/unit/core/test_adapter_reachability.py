"""Reachability and routability assertions for registered adapters.

Every adapter with a registration path must be reachable from at least one
routing chain, and the runtime must filter chains and selection to the
adapters that are actually registered (and not withdrawn from routing).
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

from pydantic import ValidationError
import pytest

from mahavishnu.core import (
    bootstrap,
    health_aggregator,
    routing,
    task_router,
    workflow_execution,
)
from mahavishnu.core.config import MahavishnuSettings
from mahavishnu.core.metrics_schema import AdapterType, TaskType
from mahavishnu.core.workflow import state as workflow_state

#: AdapterType members that must appear in both routing tables. ``pydantic_ai``
#: now has a bootstrap registration path, gated by
#: ``adapters.pydantic_ai_enabled``, but no routing entry yet: its entry-point
#: decision belongs to the pydantic-ai adoption plan, Phase J task 12.
REGISTERED_ADAPTERS = frozenset(
    {
        AdapterType.PREFECT,
        AdapterType.LLAMAINDEX,
        AdapterType.AGNO,
        AdapterType.HATCHET,
        AdapterType.WORKER,
    }
)


def _settings(**adapter_fields: object) -> MahavishnuSettings:
    return MahavishnuSettings(
        server_name="Reachability Test",
        observability_enabled=False,
        terminal_enabled=False,
        pools={"enabled": False},
        workers={"enabled": True},
        otel_storage={"enabled": False},
        adapters=adapter_fields,
    )


def _routable_app(
    adapters: dict[str, object],
    routing_disabled: list[str] | None = None,
) -> SimpleNamespace:
    config = SimpleNamespace(
        adapters=SimpleNamespace(routing_disabled=routing_disabled or [])
    )
    return SimpleNamespace(config=config, adapters=adapters)


@pytest.mark.req(["REQ-C01"])
def test_every_registered_adapter_appears_in_both_routing_tables() -> None:
    routing_chains = set().union(*routing.TaskRouter.DEFAULT_FALLBACK_CHAINS.values())
    preference_chains = set().union(
        *task_router.TaskRouter.TASK_PREFERENCE_ORDERS.values()
    )

    for adapter in REGISTERED_ADAPTERS:
        assert adapter in routing_chains, f"{adapter.value} missing from routing.py"
        assert adapter in preference_chains, (
            f"{adapter.value} missing from task_router.py"
        )

    assert (
        routing.TaskRouter.DEFAULT_FALLBACK_CHAINS
        == task_router.TaskRouter.TASK_PREFERENCE_ORDERS
    )


@pytest.mark.req(["REQ-C01"])
def test_worker_follows_model_engines_for_ai_task_and_leads_cli_task() -> None:
    chain = routing.TaskRouter.DEFAULT_FALLBACK_CHAINS[TaskType.AI_TASK]
    assert AdapterType.WORKER in chain
    for engine in (AdapterType.AGNO, AdapterType.LLAMAINDEX, AdapterType.PREFECT):
        assert chain.index(AdapterType.WORKER) > chain.index(engine)

    cli_chain = routing.TaskRouter.DEFAULT_FALLBACK_CHAINS[TaskType.CLI_TASK]
    assert cli_chain[0] is AdapterType.WORKER

    preference = task_router.TaskRouter.TASK_PREFERENCE_ORDERS
    assert preference[TaskType.CLI_TASK][0] is AdapterType.WORKER
    ai_preference = preference[TaskType.AI_TASK]
    assert ai_preference.index(AdapterType.WORKER) > ai_preference.index(
        AdapterType.AGNO
    )


@pytest.mark.req(["REQ-C01"])
def test_hatchet_joins_workflow_shaped_chains() -> None:
    for task_type in (
        TaskType.WORKFLOW,
        TaskType.BATCH_TASK,
        TaskType.CRITICAL_TASK,
    ):
        chain = routing.TaskRouter.DEFAULT_FALLBACK_CHAINS[task_type]
        assert AdapterType.HATCHET in chain
        assert chain.index(AdapterType.PREFECT) < chain.index(AdapterType.HATCHET)


@pytest.mark.req(["REQ-C01"])
def test_registration_follows_enable_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    class _StubAdapter:
        def __init__(self, config: object) -> None:
            self.config = config

    monkeypatch.setattr(bootstrap, "_import_adapter_class", lambda name: _StubAdapter)

    enabled = _settings(hatchet_enabled=True)
    app = SimpleNamespace(
        config=enabled,
        adapters={},
    )
    logger = logging.getLogger(__name__)
    classes = bootstrap._collect_adapter_classes(app, logger)
    bootstrap._instantiate_adapters(app, classes, logger)

    assert set(app.adapters) == {
        "prefect",
        "llamaindex",
        "agno",
        "hatchet",
        "worker",
    }
    assert workflow_execution.routable_adapter_types(app) == REGISTERED_ADAPTERS

    worker_only = _settings(
        prefect_enabled=False,
        llamaindex_enabled=False,
        agno_enabled=False,
        hatchet_enabled=False,
    )
    worker_app = SimpleNamespace(config=worker_only, adapters={})
    worker_classes = bootstrap._collect_adapter_classes(worker_app, logger)
    assert set(worker_classes) == {"worker"}


@pytest.mark.req(["REQ-C01"])
def test_pydantic_ai_registers_only_when_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``adapters.pydantic_ai_enabled`` gates bootstrap registration."""

    class _StubAdapter:
        def __init__(self, config: object) -> None:
            self.config = config

    monkeypatch.setattr(bootstrap, "_import_adapter_class", lambda name: _StubAdapter)
    logger = logging.getLogger(__name__)

    off_app = SimpleNamespace(config=_settings(pydantic_ai_enabled=False), adapters={})
    assert "pydantic_ai" not in bootstrap._collect_adapter_classes(off_app, logger)

    on_app = SimpleNamespace(config=_settings(pydantic_ai_enabled=True), adapters={})
    assert "pydantic_ai" in bootstrap._collect_adapter_classes(on_app, logger)


@pytest.mark.req(["REQ-C01"])
def test_routing_disabled_rejects_unknown_adapter_name() -> None:
    with pytest.raises(ValidationError):
        _settings(routing_disabled=["not-an-adapter"])


@pytest.mark.req(["REQ-C01"])
def test_routing_disabled_withdraws_without_unregistering() -> None:
    config = _settings(hatchet_enabled=True, routing_disabled=["hatchet"])
    app = SimpleNamespace(
        config=config,
        adapters={"prefect": object(), "hatchet": object(), "worker": object()},
    )

    routable = workflow_execution.routable_adapter_types(app)
    assert routable == {AdapterType.PREFECT, AdapterType.WORKER}
    # Registration and the health feed's config-level count are unchanged.
    assert set(app.adapters) == {"prefect", "hatchet", "worker"}
    assert health_aggregator._enabled_adapter_count(config) == 5
    assert (
        health_aggregator._enabled_adapter_count(_settings(hatchet_enabled=True)) == 5
    )

    chain = routing.TaskRouter().generate_fallback_chain(
        TaskType.WORKFLOW, registered=routable
    )
    assert chain == [AdapterType.PREFECT]


@pytest.mark.req(["REQ-C01"])
@pytest.mark.asyncio
async def test_select_adapter_respects_registered_and_routing_disabled() -> None:
    app = _routable_app(
        {"prefect": object(), "hatchet": object()},
        routing_disabled=["prefect"],
    )
    registered = workflow_execution.routable_adapter_types(app)
    router = routing.TaskRouter()

    selected = await router.select_adapter(TaskType.WORKFLOW, registered=registered)
    assert selected is AdapterType.HATCHET

    with pytest.raises(ValueError, match="No routable adapter available"):
        await router.select_adapter(TaskType.WORKFLOW, registered=set())


@pytest.mark.req(["REQ-C01"])
@pytest.mark.asyncio
async def test_fallback_chain_ignores_unregistered_members_without_errors() -> None:
    class _FallbackApp:
        def __init__(self) -> None:
            self.config = SimpleNamespace(adapters=SimpleNamespace(routing_disabled=[]))
            self.adapters = {"prefect": object()}
            self.executed: list[str] = []
            self._persist_workflow_start = MagicMock()
            self._persist_workflow_end = MagicMock()

        async def execute_workflow_parallel(
            self, *, task: dict[str, object], adapter_name: str, repos: list[str]
        ) -> dict[str, object]:
            self.executed.append(adapter_name)
            return {"status": "completed"}

    app = _FallbackApp()
    result = await workflow_execution.execute_workflow_with_fallback(
        app, {"type": "ai_task"}, []
    )

    assert result["success"] is True
    assert result["adapter_used"] == "prefect"
    assert result["fallback_chain"] == ["prefect"]
    assert result["errors"] == []
    assert app.executed == ["prefect"]


@pytest.mark.req(["REQ-C01"])
@pytest.mark.asyncio
async def test_prepare_execution_rejects_routing_disabled_adapter() -> None:
    from mahavishnu.core.errors import ValidationError as MahavishnuValidationError

    app = _routable_app({"prefect": object()}, routing_disabled=["prefect"])

    with pytest.raises(MahavishnuValidationError, match="withdrawn from routing"):
        await workflow_execution.prepare_execution(app, "prefect", {}, [], None)


@pytest.mark.req(["REQ-C01"])
@pytest.mark.asyncio
async def test_fallback_with_no_routable_adapters_reports_reason() -> None:
    class _EmptyApp:
        def __init__(self) -> None:
            self.config = SimpleNamespace(
                adapters=SimpleNamespace(routing_disabled=["prefect"])
            )
            self.adapters = {"prefect": object()}
            self._persist_workflow_start = MagicMock()
            self._persist_workflow_end = MagicMock()

        async def execute_workflow_parallel(self, **_kwargs: object) -> object:
            raise AssertionError("no adapter should execute when none is routable")

    app = _EmptyApp()
    result = await workflow_execution.execute_workflow_with_fallback(
        app, {"type": "ai_task"}, []
    )

    assert result["success"] is False
    assert result["fallback_chain"] == []
    assert result["errors"][0][0] == "routing"
    assert "No routable adapter available" in result["errors"][0][1]
    app._persist_workflow_end.assert_called_once()


@pytest.mark.req(["REQ-C01"])
@pytest.mark.asyncio
async def test_non_fallback_routing_rejects_fully_disabled_registry() -> None:
    app = _routable_app({"prefect": object()}, routing_disabled=["prefect"])
    app.execute_workflow_parallel = MagicMock()

    with pytest.raises(ValueError, match="No routable adapter available"):
        await workflow_execution.execute_workflow_with_routing(
            app,
            {"type": "workflow"},
            [],
            enable_fallback=False,
        )
    app.execute_workflow_parallel.assert_not_called()


@pytest.mark.req(["REQ-C01"])
@pytest.mark.asyncio
async def test_cli_task_classification_and_analysis(tmp_path) -> None:
    assert routing.TaskRouter().classify_intent("run this shell command") is (
        TaskType.CLI_TASK
    )

    router = task_router.TaskRouter(
        adapter_registry=task_router.AdapterManager(),
        state_manager=workflow_state.StateManager(state_dir=tmp_path),
    )
    analysis = await router.analyze_task({"task_type": "cli_task"})
    assert analysis["task_type"] == "cli_task"
    assert analysis["recommended_adapter"] is AdapterType.WORKER
    assert ", CLI" in analysis["analysis"]
    assert task_router.CapabilityRouter.TASK_CAPABILITY_REQUIREMENTS[
        TaskType.CLI_TASK
    ] == ["tool_use", "monitor_execution"]
