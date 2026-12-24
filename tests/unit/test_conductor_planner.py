# tests/unit/test_conductor_planner.py
from __future__ import annotations

from datetime import UTC, datetime, timedelta
import logging

import pytest

from mahavishnu.core.capabilities import (
    Capability,
    CapabilityId,
    CapabilityKind,
    CapabilitySpec,
    CapabilityState,
    EngineId,
    EngineRegistration,
    ExecutionDAG,
    SelectorStrategy,
    TraceId,
    TypeSchema,
)
from mahavishnu.core.conductor import (
    plan,
    resolve,
    resolve_with_report,
    select_candidates,
)
from mahavishnu.core.errors import MahavishnuError


def _cap(
    cap_id: str,
    io_in: TypeSchema | None = None,
    io_out: TypeSchema | None = None,
    *,
    expires_at: datetime | None = None,
) -> Capability:
    return Capability(
        id=CapabilityId(cap_id),
        kind=CapabilityKind.ENGINE,
        description="",
        io_in=io_in or TypeSchema(),
        io_out=io_out or TypeSchema(),
        state=CapabilityState.DURABLE,
        expires_at=expires_at,
    )


def test_plan_compiles_one_node_per_required_capability() -> None:
    reg = EngineRegistration(
        engine_id=EngineId("prefect"),
        provides=[_cap("engine:durable-flow")],
    )
    spec = CapabilitySpec(requires=[CapabilityId("engine:durable-flow")], prompt="x")
    candidates = resolve(spec, [reg])
    dag = plan(spec, candidates, trace_id=TraceId("0" * 32))
    assert isinstance(dag, ExecutionDAG)
    assert len(dag.nodes) == 1
    assert dag.nodes[0].engine_id == EngineId("prefect")
    assert dag.nodes[0].strategy == SelectorStrategy.CAPABILITY_SCORE


def test_plan_emits_edges_when_io_matches() -> None:
    """If node A's io_out has a field that node B's io_in requires, plan emits an edge."""
    a_cap = _cap(
        "engine:rag-retrieve",
        io_out=TypeSchema(fields={"chunks": "list[str]"}),
    )
    b_cap = _cap(
        "engine:summarize",
        io_in=TypeSchema(fields={"chunks": "list[str]"}),
    )
    regs = [
        EngineRegistration(engine_id=EngineId("llamaindex"), provides=[a_cap]),
        EngineRegistration(engine_id=EngineId("prefect"), provides=[b_cap]),
    ]
    spec = CapabilitySpec(
        requires=[
            CapabilityId("engine:rag-retrieve"),
            CapabilityId("engine:summarize"),
        ],
        prompt="x",
    )
    candidates = resolve(spec, regs)
    dag = plan(spec, candidates, trace_id=TraceId("0" * 32))
    assert len(dag.edges) == 1
    assert dag.edges[0].via_field == "chunks"


def test_plan_raises_when_no_engine_provides_a_required_capability() -> None:
    spec = CapabilitySpec(
        requires=[CapabilityId("engine:durable-flow"), CapabilityId("engine:nope")],
        prompt="x",
    )
    regs = [
        EngineRegistration(
            engine_id=EngineId("prefect"),
            provides=[_cap("engine:durable-flow")],
        ),
    ]
    candidates = resolve(spec, regs)
    with pytest.raises(MahavishnuError):
        plan(spec, candidates, trace_id=TraceId("0" * 32))


def test_plan_error_names_retire_reason_when_capability_unavailable() -> None:
    expired = datetime.now(UTC) - timedelta(seconds=1)
    spec = CapabilitySpec(requires=[CapabilityId("engine:durable-flow")], prompt="x")
    regs = [
        EngineRegistration(
            engine_id=EngineId("prefect"),
            provides=[_cap("engine:durable-flow", expires_at=expired)],
        ),
    ]
    candidates, unavailable = resolve_with_report(spec, regs)
    with pytest.raises(MahavishnuError, match="expired"):
        plan(
            spec,
            candidates,
            trace_id=TraceId("0" * 32),
            unavailable=unavailable,
        )


def test_plan_records_effective_strategy_for_degraded_selector() -> None:
    reg = EngineRegistration(
        engine_id=EngineId("prefect"),
        provides=[_cap("engine:durable-flow")],
    )
    spec = CapabilitySpec(
        requires=[CapabilityId("engine:durable-flow")],
        prompt="x",
        selector=SelectorStrategy.LEAST_LOADED,
    )
    dag = plan(spec, resolve(spec, [reg]), trace_id=TraceId("0" * 32))
    assert dag.nodes[0].strategy == SelectorStrategy.CAPABILITY_SCORE


def test_select_candidates_raises_on_empty_list() -> None:
    """select_candidates([]) must raise rather than silently return None."""
    import pytest

    from mahavishnu.core.errors import MahavishnuError

    with pytest.raises(MahavishnuError):
        select_candidates([], SelectorStrategy.CAPABILITY_SCORE)


def test_select_candidates_random_picks_from_list() -> None:
    """RANDOM strategy selects one of the candidates (no determinism guaranteed)."""
    caps = [
        _cap("engine:rag-retrieve"),
        _cap("engine:rag-retrieve"),
        _cap("engine:rag-retrieve"),
    ]
    spec = CapabilitySpec(requires=[CapabilityId("engine:rag-retrieve")], prompt="x")
    regs = [EngineRegistration(engine_id=EngineId("prefect"), provides=caps)]
    candidates = resolve(spec, regs)
    assert len(candidates) == 3

    spec_random = CapabilitySpec(
        requires=[CapabilityId("engine:rag-retrieve")],
        prompt="x",
        selector=SelectorStrategy.RANDOM,
    )
    picked = select_candidates(candidates, spec_random.selector)
    assert picked.engine_id == EngineId("prefect")
    assert picked.capability_id == CapabilityId("engine:rag-retrieve")
    assert picked.capability == candidates[0].capability
    assert picked.strategy == SelectorStrategy.RANDOM


@pytest.mark.parametrize(
    "strategy",
    [
        SelectorStrategy.LEAST_LOADED,
        SelectorStrategy.ROUND_ROBIN,
        SelectorStrategy.AFFINITY,
    ],
)
def test_select_candidates_degrades_untracked_strategy_to_cost_max(
    strategy: SelectorStrategy,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """LEAST_LOADED/ROUND_ROBIN/AFFINITY degrade to CAPABILITY_SCORE."""
    caps = [
        _cap("engine:rag-retrieve"),
        _cap("engine:rag-retrieve"),
        _cap("engine:rag-retrieve"),
    ]
    spec = CapabilitySpec(requires=[CapabilityId("engine:rag-retrieve")], prompt="x")
    regs = [EngineRegistration(engine_id=EngineId("prefect"), provides=caps)]
    candidates = resolve(spec, regs)

    with caplog.at_level(logging.WARNING):
        picked = select_candidates(candidates, strategy)
    # All caps have identical cost_hint.estimated_seconds=1.0, so max keeps
    # the first candidate's fields (stable contract for ties).
    assert picked.engine_id == candidates[0].engine_id
    assert picked.capability == candidates[0].capability
    assert picked.strategy == SelectorStrategy.CAPABILITY_SCORE
    assert candidates[0].strategy is None
    assert strategy.value in caplog.text
    assert "degrading to capability_score" in caplog.text


def test_select_candidates_capability_score_records_strategy() -> None:
    spec = CapabilitySpec(requires=[CapabilityId("engine:rag-retrieve")], prompt="x")
    regs = [
        EngineRegistration(
            engine_id=EngineId("prefect"), provides=[_cap("engine:rag-retrieve")]
        )
    ]
    picked = select_candidates(resolve(spec, regs), SelectorStrategy.CAPABILITY_SCORE)
    assert picked.strategy == SelectorStrategy.CAPABILITY_SCORE
