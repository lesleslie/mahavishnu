"""Tests for the embedding benchmark scripts' post-batch-7 contract.

The throughput and e2e benchmarks must not invent mock vectors: when the
resilient embedding client raises a typed source error (unavailable provider,
width mismatch), each script reports the failure explicitly and closes its
client instead of crashing mid-loop.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import types
from typing import Any

import pytest

import mahavishnu.core.resilient_embeddings as resilient

REPO_ROOT = Path(__file__).resolve().parents[3]


def _load_script(name: str) -> Any:
    """Import a script by path -- these live in scripts/, not the package."""
    path = REPO_ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


throughput = _load_script("embedding_throughput_benchmark")
e2e = _load_script("e2e_rag_benchmark")


def _install_failing_client(
    monkeypatch: pytest.MonkeyPatch,
    error_cls: type[Exception],
    message: str,
) -> list[Any]:
    """Replace the real client with one that raises a typed source error."""
    created: list[Any] = []

    class FailingClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self.closed = False
            created.append(self)

        async def generate_embedding(self, text: str, use_cache: bool = True) -> Any:
            raise error_cls(message)

        async def generate_batch_embeddings(
            self, texts: list[str], use_cache: bool = True
        ) -> list[Any]:
            raise error_cls(message)

        async def close(self) -> None:
            self.closed = True

    monkeypatch.setattr(resilient, "ResilientEmbeddingClient", FailingClient)
    return created


def _e2e_result(
    *,
    success_rate: float = 0.0,
    error_distribution: dict[str, int] | None = None,
) -> Any:
    return e2e.E2EBenchmarkResult(
        name="e2e_rag_pipeline",
        iterations=1,
        total_time_s=0.1,
        queries_per_second=0.0,
        avg_latency_ms=0.0,
        p50_latency_ms=0.0,
        p95_latency_ms=0.0,
        p99_latency_ms=0.0,
        success_rate=success_rate,
        strategy_distribution={"unknown": 1},
        stage_latencies={},
        error_distribution=error_distribution or {},
    )


def test_throughput_has_no_mock_benchmark_fallback() -> None:
    assert not hasattr(throughput, "_mock_benchmark")


async def test_single_embedding_reports_unavailable_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = _install_failing_client(
        monkeypatch,
        resilient.EmbeddingUnavailableError,
        "no embedding source succeeded",
    )

    with pytest.raises(
        throughput.BenchmarkUnavailableError,
        match="EmbeddingUnavailableError",
    ):
        await throughput.benchmark_single_embeddings(iterations=3)

    assert created
    assert created[0].closed


async def test_batch_embedding_reports_dimension_mismatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = _install_failing_client(
        monkeypatch,
        resilient.EmbeddingDimensionError,
        "dimension_mismatch: expected=1024, actual=384",
    )

    with pytest.raises(
        throughput.BenchmarkUnavailableError,
        match="EmbeddingDimensionError",
    ):
        await throughput.benchmark_batch_embeddings(batch_size=2, iterations=2)

    assert created
    assert created[0].closed


async def test_cache_benchmark_warmup_reports_unavailable_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = _install_failing_client(
        monkeypatch,
        resilient.EmbeddingUnavailableError,
        "no embedding source succeeded",
    )

    with pytest.raises(
        throughput.BenchmarkUnavailableError,
        match="cache_hit_rate warmup",
    ) as exc_info:
        await throughput.benchmark_cache_hit_rate(
            warmup_iterations=2, test_iterations=2
        )

    assert "EmbeddingUnavailableError" in str(exc_info.value)
    assert created
    assert created[0].closed


def test_throughput_main_returns_nonzero_when_provider_unavailable(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def fail_suite(**kwargs: Any) -> Any:
        raise throughput.BenchmarkUnavailableError("no embedding provider")

    monkeypatch.setattr(throughput, "run_full_benchmark", fail_suite)
    monkeypatch.setattr(sys, "argv", ["embedding_throughput_benchmark.py"])

    assert throughput.main() == 1
    assert "ERROR: no embedding provider" in capsys.readouterr().err


async def test_e2e_embedding_stage_reports_typed_error_without_mock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = _install_failing_client(
        monkeypatch,
        resilient.EmbeddingUnavailableError,
        "no embedding source succeeded",
    )

    result = await e2e.execute_rag_pipeline("What is authentication?")

    assert result.success is False
    assert result.error is not None
    assert "EmbeddingUnavailableError" in result.error
    stages = {stage.name: stage for stage in result.stages}
    embedding_stage = stages["embedding_generation"]
    assert embedding_stage.success is False
    assert embedding_stage.metadata["error_type"] == "EmbeddingUnavailableError"
    assert "source" not in embedding_stage.metadata
    assert created
    assert created[0].closed


async def test_e2e_run_aggregates_error_distribution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fail_pipeline(query: str) -> Any:
        return e2e.RAGPipelineResult(
            query=query,
            total_latency_ms=1.0,
            stages=[],
            strategy="unknown",
            success=False,
            error="embedding generation requires a working provider",
        )

    monkeypatch.setattr(e2e, "execute_rag_pipeline", fail_pipeline)

    result = await e2e.run_e2e_benchmark(iterations=2, concurrent=1)

    assert result.success_rate == 0
    assert result.error_distribution == {
        "embedding generation requires a working provider": 2
    }
    assert result.to_dict()["error_distribution"] == result.error_distribution


def test_e2e_report_surfaces_errors(capsys: pytest.CaptureFixture[str]) -> None:
    result = _e2e_result(error_distribution={"embedding unavailable": 1})

    e2e.print_e2e_report(result, {"qps": 500.0, "success_rate": 0.95})

    out = capsys.readouterr().out
    assert "Errors:" in out
    assert "embedding unavailable" in out


def test_e2e_main_returns_nonzero_when_no_query_completes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def fake_run(**kwargs: Any) -> Any:
        return _e2e_result(
            error_distribution={"EmbeddingUnavailableError: no source": 1}
        )

    monkeypatch.setattr(e2e, "run_e2e_benchmark", fake_run)
    monkeypatch.setattr(sys, "argv", ["e2e_rag_benchmark.py"])

    assert e2e.main() == 1
    assert "ERROR: no queries completed" in capsys.readouterr().err


def test_hnsw_benchmark_uses_standard_embedding_width(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if "duckdb" not in sys.modules:
        monkeypatch.setitem(sys.modules, "duckdb", types.ModuleType("duckdb"))

    hnsw = _load_script("hnsw_benchmark")

    assert hnsw.EMBEDDING_DIM == resilient.STANDARD_EMBEDDING_DIMENSION
    assert len(hnsw.generate_embedding("width check")) == hnsw.EMBEDDING_DIM
