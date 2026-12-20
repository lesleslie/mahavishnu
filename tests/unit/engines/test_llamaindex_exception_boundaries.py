"""Narrowed exception boundaries for the LlamaIndex adapter handlers."""

from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch

import httpx2 as httpx
import pytest

from mahavishnu.engines import llamaindex_adapter_impl as impl

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.skipif(
    not impl.LLAMAINDEX_AVAILABLE,
    reason="llama-index dependencies are not installed",
)


def _make_config(
    *,
    llm_model: str = "nomic-embed-text",
    metrics_enabled: bool = False,
) -> SimpleNamespace:
    return SimpleNamespace(
        llm_model=llm_model,
        llama_server_url="http://localhost:8081",
        opensearch_endpoint="http://localhost:9200",
        opensearch_index_name="mahavishnu_code",
        metrics_enabled=metrics_enabled,
    )


def _make_adapter() -> impl.LlamaIndexAdapter:
    adapter = impl.LlamaIndexAdapter.__new__(impl.LlamaIndexAdapter)
    adapter.config = _make_config()
    adapter.api_url = "http://localhost:8081"
    adapter._client = None
    adapter.indices = {}
    adapter.documents = {}
    adapter.vector_store = None
    adapter._vector_backend = "memory-implicit"
    adapter._embeddings_base_url = "http://localhost:8081/v1"
    adapter._llm_model = "some-model"
    adapter._init_fallback_instrumentation()
    return adapter


def _init_adapter(
    monkeypatch: pytest.MonkeyPatch, config: SimpleNamespace
) -> impl.LlamaIndexAdapter:
    monkeypatch.setattr(impl, "Settings", MagicMock())
    monkeypatch.setattr(impl, "OpenAIEmbedding", MagicMock())
    monkeypatch.setattr(impl, "OpenAILike", MagicMock())
    monkeypatch.setattr(impl, "SentenceSplitter", MagicMock())
    monkeypatch.setattr(
        impl.LlamaIndexAdapter, "_setup_vector_store", lambda self: None
    )
    monkeypatch.setattr(
        impl.LlamaIndexAdapter, "_init_otel_instrumentation", lambda self: None
    )
    return impl.LlamaIndexAdapter(config=config)


def test_model_discovery_http_error_uses_configured_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        impl, "_http_json_request", MagicMock(side_effect=httpx.ConnectError("down"))
    )

    adapter = _init_adapter(monkeypatch, _make_config(llm_model="qwen3.5"))

    assert adapter._llm_model == "qwen3.5"


def test_model_discovery_unexpected_error_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        impl, "_http_json_request", MagicMock(side_effect=NameError("bug"))
    )

    with pytest.raises(NameError):
        _init_adapter(monkeypatch, _make_config(llm_model="qwen3.5"))


def test_embedding_dim_mapping_payload_error_falls_back_to_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = _make_adapter()

    def _request(url: str, **kwargs: object) -> dict[str, object]:
        if url.endswith("/_mapping"):
            return {"index": []}
        return {"data": [{"embedding": [0.0] * 4}]}

    monkeypatch.setattr(impl, "_http_json_request", _request)

    assert adapter._resolve_embedding_dim("http://localhost:9200", "idx") == 4


def test_embedding_dim_mapping_http_error_falls_back_to_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = _make_adapter()

    def _request(url: str, **kwargs: object) -> dict[str, object]:
        if url.endswith("/_mapping"):
            raise httpx.ConnectError("mapping unavailable")
        return {"data": [{"embedding": [0.0] * 6}]}

    monkeypatch.setattr(impl, "_http_json_request", _request)

    assert adapter._resolve_embedding_dim("http://localhost:9200", "idx") == 6


def test_embedding_dim_probe_payload_error_returns_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = _make_adapter()

    def _request(url: str, **kwargs: object) -> dict[str, object]:
        if url.endswith("/_mapping"):
            raise httpx.ConnectError("mapping unavailable")
        return {"data": []}

    monkeypatch.setattr(impl, "_http_json_request", _request)

    assert adapter._resolve_embedding_dim("http://localhost:9200", "idx") == 768


def test_embedding_dim_unexpected_mapping_error_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = _make_adapter()
    monkeypatch.setattr(
        impl, "_http_json_request", MagicMock(side_effect=NameError("bug"))
    )

    with pytest.raises(NameError):
        adapter._resolve_embedding_dim("http://localhost:9200", "idx")


def test_embedding_dim_unexpected_probe_error_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = _make_adapter()

    def _request(url: str, **kwargs: object) -> dict[str, object]:
        if url.endswith("/_mapping"):
            raise httpx.ConnectError("mapping unavailable")
        raise NameError("bug")

    monkeypatch.setattr(impl, "_http_json_request", _request)

    with pytest.raises(NameError):
        adapter._resolve_embedding_dim("http://localhost:9200", "idx")


def test_open_persisted_index_value_error_returns_none() -> None:
    adapter = _make_adapter()
    adapter.vector_store = SimpleNamespace(stores_text=False)

    assert adapter._open_persisted_index() is None


def test_open_persisted_index_unexpected_error_propagates() -> None:
    pytest.importorskip("llama_index.core")
    from llama_index.core import StorageContext, VectorStoreIndex

    adapter = _make_adapter()
    adapter.vector_store = MagicMock()

    with (
        patch.object(StorageContext, "from_defaults", return_value=MagicMock()),
        patch.object(
            VectorStoreIndex, "from_vector_store", side_effect=NameError("bug")
        ),
        pytest.raises(NameError),
    ):
        adapter._open_persisted_index()


def test_vector_store_opensearch_error_falls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("llama_index.vector_stores.opensearch")
    opensearch_exceptions = pytest.importorskip("opensearchpy.exceptions")
    adapter = _make_adapter()
    monkeypatch.setattr(adapter, "_resolve_embedding_dim", MagicMock(return_value=4))
    monkeypatch.setattr(
        impl,
        "OpensearchVectorStore",
        MagicMock(side_effect=opensearch_exceptions.OpenSearchException("down")),
    )
    client_factory = MagicMock(return_value=MagicMock())
    monkeypatch.setattr(
        "llama_index.vector_stores.opensearch.OpensearchVectorClient", client_factory
    )

    with patch.dict(sys.modules, {"turbovec": None}):
        adapter._setup_vector_store()

    assert adapter._vector_backend == "memory-implicit"


def test_vector_store_unexpected_error_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("llama_index.vector_stores.opensearch")
    adapter = _make_adapter()
    monkeypatch.setattr(adapter, "_resolve_embedding_dim", MagicMock(return_value=4))
    monkeypatch.setattr(
        impl, "OpensearchVectorStore", MagicMock(side_effect=NameError("bug"))
    )
    monkeypatch.setattr(
        "llama_index.vector_stores.opensearch.OpensearchVectorClient",
        MagicMock(return_value=MagicMock()),
    )

    with pytest.raises(NameError):
        adapter._setup_vector_store()


def test_otel_init_runtime_error_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    if not hasattr(impl, "Resource"):
        pytest.skip("opentelemetry is not available")
    adapter = _make_adapter()
    adapter.config = _make_config(metrics_enabled=True)
    adapter.tracer = MagicMock()
    monkeypatch.setattr(impl, "OTEL_AVAILABLE", True)
    monkeypatch.setattr(
        impl.Resource, "create", MagicMock(side_effect=RuntimeError("no exporter"))
    )

    adapter._init_otel_instrumentation()

    assert isinstance(adapter.tracer, impl.MockTracer)
    assert isinstance(adapter.meter, impl.MockMeter)


def test_otel_init_unexpected_error_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if not hasattr(impl, "Resource"):
        pytest.skip("opentelemetry is not available")
    adapter = _make_adapter()
    adapter.config = _make_config(metrics_enabled=True)
    monkeypatch.setattr(impl, "OTEL_AVAILABLE", True)
    monkeypatch.setattr(
        impl.Resource, "create", MagicMock(side_effect=NameError("bug"))
    )

    with pytest.raises(NameError):
        adapter._init_otel_instrumentation()


def _patch_ingest_dependencies(
    monkeypatch: pytest.MonkeyPatch, load_side_effect: Exception
) -> None:
    analyzer = MagicMock()
    analyzer.nodes = {}
    analyzer.analyze_repository = AsyncMock(return_value={"total_nodes": 0})
    monkeypatch.setattr(impl, "CodeGraphAnalyzer", MagicMock(return_value=analyzer))
    reader = MagicMock()
    reader.load_data.side_effect = load_side_effect
    monkeypatch.setattr(impl, "SimpleDirectoryReader", MagicMock(return_value=reader))


@pytest.mark.asyncio
async def test_ingest_expected_error_returns_failed_result(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    adapter = _make_adapter()
    repo = tmp_path / "repo"
    repo.mkdir()
    _patch_ingest_dependencies(monkeypatch, OSError("read failed"))

    result = await adapter._ingest_repository(str(repo), {"id": "t1"})

    assert result["status"] == "failed"
    assert "read failed" in result["error"]
    assert result["error_code"]


@pytest.mark.asyncio
async def test_ingest_unexpected_error_propagates(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    adapter = _make_adapter()
    repo = tmp_path / "repo"
    repo.mkdir()
    _patch_ingest_dependencies(monkeypatch, NameError("bug"))

    ingest = impl.LlamaIndexAdapter._ingest_repository.__wrapped__

    with pytest.raises(NameError):
        await ingest(adapter, str(repo), {"id": "t1"})


@pytest.mark.asyncio
async def test_query_expected_error_returns_failed_result() -> None:
    adapter = _make_adapter()
    index = MagicMock()
    index.as_retriever.side_effect = ValueError("bad retrieval")
    adapter.indices["test_0"] = index

    result = await adapter._query_index(
        "/test/repo", {"query": "q", "index_id": "test_0"}
    )

    assert result["status"] == "failed"
    assert "bad retrieval" in result["error"]
    assert result["error_code"]


@pytest.mark.asyncio
async def test_query_unexpected_error_propagates() -> None:
    adapter = _make_adapter()
    index = MagicMock()
    index.as_retriever.side_effect = NameError("bug")
    adapter.indices["test_0"] = index

    query = impl.LlamaIndexAdapter._query_index.__wrapped__

    with pytest.raises(NameError):
        await query(adapter, "/test/repo", {"query": "q", "index_id": "test_0"})
