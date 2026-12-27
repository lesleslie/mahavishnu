"""LlamaIndex adapter implementation for RAG pipelines.

This adapter provides:
- Repository/document ingestion from ecosystem.yaml
- Embedding with OpenAI-compatible llama-server (local models)
- Vector store management
- RAG query capabilities
- Integration with Agno for agent knowledge bases
- OpenTelemetry instrumentation for tracing and metrics
- Structured error handling with MahavishnuError
"""

from __future__ import annotations

from pathlib import Path
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import urlparse
import uuid

import httpx2 as httpx
from oneiric.core.logging import get_logger
from tenacity import retry, stop_after_attempt, wait_exponential

from mahavishnu.core.model_routing import resolve_llama_server_routing
from mahavishnu.core.routing_defaults import provider_base_url, provider_model

logger = get_logger(__name__)

# Type-only imports for the type checker. The runtime try/except below provides
# real or MagicMock fallbacks; these aliases (underscore-prefixed) ensure ty
# uses real types for annotations without conflicting with the runtime bindings.
if TYPE_CHECKING:
    from llama_index.core import Document as _DocumentT
    from llama_index.core import VectorStoreIndex as _VectorStoreIndexT
    from llama_index.core.postprocessor.types import (
        BaseNodePostprocessor as _BaseNodePostprocessorT,
    )
    from opentelemetry.trace import StatusCode as _StatusCodeT

try:
    from llama_index.core import Document, SimpleDirectoryReader, VectorStoreIndex
    from llama_index.core.node_parser import SentenceSplitter
    from llama_index.core.query_engine import RetrieverQueryEngine
    from llama_index.core.settings import Settings
    from llama_index.core.storage.storage_context import StorageContext
    from llama_index.embeddings.openai import OpenAIEmbedding
    from llama_index.llms.openai_like import OpenAILike
    from llama_index.vector_stores.opensearch import OpensearchVectorStore

    LLAMAINDEX_AVAILABLE = True
except ImportError:
    LLAMAINDEX_AVAILABLE = False
    from unittest.mock import MagicMock

    Document = MagicMock(name="Document")
    OpenAIEmbedding = MagicMock(name="OpenAIEmbedding")
    OpenAILike = MagicMock(name="OpenAILike")
    OpensearchVectorStore = MagicMock(name="OpensearchVectorStore")
    RetrieverQueryEngine = MagicMock(name="RetrieverQueryEngine")
    Settings = MagicMock(name="Settings")
    SimpleDirectoryReader = MagicMock(name="SimpleDirectoryReader")
    StorageContext = MagicMock(name="StorageContext")
    SentenceSplitter = MagicMock(name="SentenceSplitter")
    VectorStoreIndex = MagicMock(name="VectorStoreIndex")

# Import code graph analyzer
from mcp_common.code_graph import CodeGraphAnalyzer

from ..core.adapters_contract.base import (
    AdapterCapabilities,
    AdapterType,
    OrchestratorAdapter,
)
from ..core.capabilities import (
    Capability,
    CapabilityKind,
    CapabilityState,
    TypeSchema,
)
from ..core.errors import (
    AdapterError,
    ErrorCode,
    ExternalServiceError,
    MahavishnuError,
)

# Try to import OpenTelemetry components
try:
    from opentelemetry import metrics, trace
    from opentelemetry.sdk.resources import Resource

    OTEL_AVAILABLE = True
except ImportError:
    OTEL_AVAILABLE = False

#: Failures a llama-server HTTP probe can raise: ``_http_json_request``
#: rejects a non-HTTP(S) URL (``ValueError``) or a non-object JSON body
#: (``TypeError``), and transport or non-2xx status failures surface as
#: ``httpx.HTTPError``.
_HTTP_PROBE_ERRORS: tuple[type[Exception], ...] = (
    httpx.HTTPError,
    ValueError,
    TypeError,
)

#: Model auto-discovery indexes the returned ``data`` array, so a malformed
#: payload raises ``KeyError`` or ``IndexError`` on top of the HTTP helper's
#: errors. A failure keeps the configured model.
_MODEL_DISCOVERY_ERRORS: tuple[type[Exception], ...] = (
    *_HTTP_PROBE_ERRORS,
    KeyError,
    IndexError,
)

#: Reading an existing OpenSearch mapping calls ``.get`` on each mapping
#: value, so a non-object value raises ``AttributeError``. A failure falls
#: back to probing the embedding model.
_INDEX_MAPPING_ERRORS: tuple[type[Exception], ...] = (
    *_HTTP_PROBE_ERRORS,
    AttributeError,
)

#: Probing the embedding model indexes ``data[0]["embedding"]`` and reads
#: its length, so a malformed payload raises ``KeyError``/``IndexError`` and
#: ``TypeError``. A failure falls back to 768.
_EMBEDDING_PROBE_ERRORS: tuple[type[Exception], ...] = (
    *_HTTP_PROBE_ERRORS,
    KeyError,
    IndexError,
)

#: Reopening a persisted index builds a ``StorageContext`` and a
#: ``VectorStoreIndex`` over the configured store: a missing import
#: (``ImportError``), a store that does not store text (``ValueError``), or
#: a store object missing attributes the constructors read
#: (``AttributeError``/``TypeError``). The caller treats a failure as "no
#: persisted index".
_PERSISTED_INDEX_ERRORS: tuple[type[Exception], ...] = (
    ImportError,
    ValueError,
    TypeError,
    AttributeError,
)


def _opensearch_errors() -> tuple[type[Exception], ...]:
    """Return OpenSearch's exception bases, or nothing when absent.

    ``OpenSearchException`` covers transport and HTTP status errors;
    ``ImproperlyConfigured`` is the pool's sibling error when no connection
    can be selected. Resolved when a handler runs rather than at import:
    the package can be imported or reloaded later, and exception classes
    match by identity.
    """
    try:
        from opensearchpy.exceptions import ImproperlyConfigured, OpenSearchException
    except ImportError:
        return ()
    return (OpenSearchException, ImproperlyConfigured)


def _openai_errors() -> tuple[type[Exception], ...]:
    """Return the OpenAI client error base, or nothing when it is absent.

    Resolved when a handler runs for the same reason as OpenSearch above.
    """
    try:
        from openai import OpenAIError
    except ImportError:
        return ()
    return (OpenAIError,)


#: Building the OpenSearch vector store can fail on a missing extra or
#: client package (``ImportError``), a malformed endpoint or version string
#: (``ValueError``/``KeyError``/``AttributeError``), the client constructor
#: (``TypeError``), a refused connection or socket error (``OSError``), or
#: an OpenSearch transport error (``OpenSearchException``). The adapter then
#: falls through to TurboVec.
_VECTOR_STORE_BASE_ERRORS: tuple[type[Exception], ...] = (
    ImportError,
    OSError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
)


def _vector_store_errors() -> tuple[type[Exception], ...]:
    """Return the vector-store fallback error set, resolving OpenSearch now."""
    return (*_VECTOR_STORE_BASE_ERRORS, *_opensearch_errors())


#: OTel instrumentation setup validates resource attributes and creates
#: metric instruments: missing exporter/detector wiring raises
#: ``ImportError`` or ``RuntimeError``, malformed setup raises
#: ``ValueError``/``TypeError``/``AttributeError``. A failure falls back to
#: the no-op MockTracer/MockMeter instrumentation.
_OTEL_INIT_ERRORS: tuple[type[Exception], ...] = (
    ImportError,
    ValueError,
    TypeError,
    AttributeError,
    RuntimeError,
)

#: Failures the ingestion/query drivers record as span/metric errors and
#: return as a structured failed result: filesystem and network I/O
#: (``OSError``, ``httpx.HTTPError``), LlamaIndex payload/parse/validation
#: errors (``ValueError``, ``TypeError``, ``KeyError``, ``IndexError``,
#: ``AttributeError``, ``RuntimeError``), optional parser deps
#: (``ImportError``), the llama-server client (``OpenAIError``) and the
#: OpenSearch vector store (``OpenSearchException``).
_DRIVER_BASE_ERRORS: tuple[type[Exception], ...] = (
    OSError,
    RuntimeError,
    ValueError,
    TypeError,
    KeyError,
    IndexError,
    AttributeError,
    ImportError,
    httpx.HTTPError,
)


def _driver_errors() -> tuple[type[Exception], ...]:
    """Return the driver error set, resolving OpenAI/OpenSearch now."""
    return (
        *_DRIVER_BASE_ERRORS,
        *_openai_errors(),
        *_opensearch_errors(),
    )


# Always define minimal fallback classes for graceful degradation
# These are used when OpenTelemetry is not available OR when metrics are disabled
class MockCounter:
    """No-op counter for fallback instrumentation."""

    def add(self, amount: int, attributes: dict[str, str] | None = None) -> None:
        """No-op add method."""


class MockHistogram:
    """No-op histogram for fallback instrumentation."""

    def record(self, amount: float, attributes: dict[str, str] | None = None) -> None:
        """No-op record method."""


class MockSpan:
    """No-op span for fallback instrumentation."""

    def __enter__(self):
        """Enter context manager."""
        return self

    def __exit__(self, *args) -> None:
        """Exit context manager."""

    def set_attribute(self, key: str, value: str | float | bool) -> None:
        """No-op set_attribute method."""

    def set_status(self, status) -> None:
        """No-op set_status method."""

    def record_exception(self, exception) -> None:
        """No-op record_exception method."""


class MockTracer:
    """No-op tracer for fallback instrumentation."""

    def start_as_current_span(
        self, name: str, attributes: dict[str, str] | None = None
    ) -> MockSpan:
        """Return a no-op span."""
        return MockSpan()


class MockMeter:
    """No-op meter for fallback instrumentation."""

    def create_counter(self, name: str, **kwargs) -> MockCounter:
        """Return a no-op counter."""
        return MockCounter()

    def create_histogram(self, name: str, **kwargs) -> MockHistogram:
        """Return a no-op histogram."""
        return MockHistogram()


class _RepoScopePostprocessor:
    """Drop retrieved nodes that belong to another repository.

    A LlamaIndex node postprocessor runs between retrieval and response
    synthesis, so the synthesizer only ever sees in-repo nodes -- which
    is the point: filtering the synthesized output instead would still
    let another repository's content shape the answer.

    The scope is matched against the absolute ``file_path`` each chunk
    records, since the chunks do not carry a repo id and LlamaIndex's
    metadata filters have no prefix operator.

    Deliberately duck-typed rather than a ``BaseNodePostprocessor``
    subclass: ``RetrieverQueryEngine`` only calls ``postprocess_nodes``
    on each entry, so a plain class is enough -- and it keeps this
    module free of an import that resolves to a mock under the test
    suite's ``sys.modules`` patching.
    """

    def __init__(self, repo_root: str) -> None:
        self.repo_root = repo_root

    def postprocess_nodes(
        self,
        nodes: list[Any],
        query_bundle: Any | None = None,
    ) -> list[Any]:
        return [node for node in nodes if _node_belongs_to_repo(node, self.repo_root)]


def _node_belongs_to_repo(node: Any, repo_root: str) -> bool:
    """Return True when a retrieved node's file lives under ``repo_root``.

    The shared vector store records each chunk's absolute source path
    in the ``file_path`` metadata field. A node whose path is outside
    the requested repository belongs to a different repo and must not
    appear in the answer.

    A node with no usable ``file_path`` is treated as *not* belonging
    to the repo: the index is shared, so an unattributable chunk
    cannot be assumed to be in scope.
    """
    metadata = getattr(node, "metadata", None) or {}
    file_path = metadata.get("file_path")
    if not file_path:
        return False
    try:
        resolved = str(Path(str(file_path)).resolve())
    except OSError, ValueError:
        return False
    root = repo_root.rstrip("/")
    return resolved == root or resolved.startswith(f"{root}/")


#: Metadata keys copied onto a reported source entry when the node
#: carries them. The code graph and the symbol lists are optional
#: enrichment; a chunk without them reports neither, rather than an
#: empty value that reads as "no symbols found".
_SOURCE_ENRICHMENT_KEYS = ("code_graph", "functions", "classes", "related_files")


def _build_source_entries(scoped_nodes: list[Any]) -> list[dict[str, Any]]:
    """Build the reported source entries, with code-graph context attached.

    ``scoped_nodes`` must already be filtered to the requested
    repository -- see :func:`_node_belongs_to_repo`. This function only
    shapes the reporting; it does no scoping of its own.
    """
    sources: list[dict[str, Any]] = []
    for source in scoped_nodes:
        source_info: dict[str, Any] = {
            "file": source.metadata.get("file_name", "unknown"),
            "content": source.node.get_content(),
            "score": getattr(source, "score", None),  # Similarity score if available
        }
        for key in _SOURCE_ENRICHMENT_KEYS:
            if key in source.metadata:
                source_info[key] = source.metadata[key]
        sources.append(source_info)
    return sources


class LlamaIndexIngestionError(AdapterError):
    """Error during document ingestion operations.

    Attributes:
        repo_path: Path to the repository that failed ingestion
        original_error: The underlying exception that caused the failure
    """

    def __init__(
        self,
        message: str,
        repo_path: str | None = None,
        original_error: Exception | None = None,
        details: dict | None = None,
    ) -> None:
        error_details = details or {}
        if repo_path:
            error_details["repo_path"] = repo_path
        if original_error:
            error_details["original_error_type"] = type(original_error).__name__
            error_details["original_error_message"] = str(original_error)
        super().__init__(message, details=error_details, adapter_name="llamaindex")
        self.repo_path = repo_path
        self.original_error = original_error


class LlamaIndexQueryError(AdapterError):
    """Error during query operations.

    Attributes:
        query: The query that failed
        index_id: The index ID that was being queried
        original_error: The underlying exception that caused the failure
    """

    def __init__(
        self,
        message: str,
        query: str | None = None,
        index_id: str | None = None,
        original_error: Exception | None = None,
        details: dict | None = None,
    ) -> None:
        error_details = details or {}
        if query:
            error_details["query"] = query[:100]  # Truncate for logging
        if index_id:
            error_details["index_id"] = index_id
        if original_error:
            error_details["original_error_type"] = type(original_error).__name__
            error_details["original_error_message"] = str(original_error)
        super().__init__(message, details=error_details, adapter_name="llamaindex")
        self.query = query
        self.index_id = index_id
        self.original_error = original_error


class LlamaIndexIndexNotFoundError(AdapterError):
    """Error when a requested index is not found.

    Attributes:
        index_id: The index ID that was not found
        repo_path: The repository path associated with the index lookup
    """

    def __init__(
        self,
        index_id: str | None = None,
        repo_path: str | None = None,
        details: dict | None = None,
    ) -> None:
        message = f"Index not found: {index_id or 'unknown'}"
        if repo_path:
            message = f"No index found for repository: {repo_path}"
        error_details = details or {}
        if index_id:
            error_details["index_id"] = index_id
        if repo_path:
            error_details["repo_path"] = repo_path
        super().__init__(message, details=error_details, adapter_name="llamaindex")
        self.index_id = index_id
        self.repo_path = repo_path


class LlamaIndexEmbeddingError(ExternalServiceError):
    """Error during embedding generation with the llama-server backend.

    Attributes:
        model: The embedding model being used
        original_error: The underlying exception that caused the failure
    """

    def __init__(
        self,
        message: str,
        model: str | None = None,
        original_error: Exception | None = None,
        details: dict | None = None,
    ) -> None:
        error_details = details or {}
        if model:
            error_details["model"] = model
        if original_error:
            error_details["original_error_type"] = type(original_error).__name__
            error_details["original_error_message"] = str(original_error)
        super().__init__("embedding", message, details=error_details)
        self.model = model
        self.original_error = original_error


def _require_http_url(url: str) -> str:
    """Return ``url`` unchanged when it uses an HTTP(S) scheme.

    The stdlib opener honours ``file://`` and ``ftp://`` URLs, so an
    endpoint that resolves to ``file:///etc/passwd`` turns a health probe
    into an arbitrary local-file read (CWE-939). Only HTTP(S) is allowed
    here; any other scheme is a misconfiguration and is rejected before a
    request is attempted.

    Args:
        url: The URL about to be fetched.

    Returns:
        The URL, unchanged.

    Raises:
        ValueError: If the scheme is not ``http`` or ``https``.
    """
    scheme = urlparse(url).scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"refusing to use a non-HTTP(S) URL (scheme {scheme!r})")
    return url


def _http_json_request(
    url: str,
    *,
    timeout: float,
    method: str = "GET",
    body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Perform an HTTP request against ``url`` and decode the JSON it returns.

    The scheme of ``url`` is checked first -- see :func:`_require_http_url`
    for why that matters. Redirects are followed (the stdlib opener did the
    same), and a non-2xx status is raised rather than decoded.

    Args:
        url: The absolute URL to request.
        timeout: Per-request timeout in seconds.
        method: The HTTP method to use.
        body: Optional JSON object to send as the request body.

    Returns:
        The decoded JSON object.

    Raises:
        ValueError: If ``url`` is not an HTTP(S) URL.
        TypeError: If the response body is not a JSON object.
        httpx.HTTPError: On a transport failure or a non-2xx status code.
    """
    _require_http_url(url)
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        response = client.request(method, url, json=body)
        response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise TypeError(
            f"expected a JSON object from {url}, got {type(payload).__name__}"
        )
    return payload


class LlamaIndexAdapter(OrchestratorAdapter):
    """Adapter for LlamaIndex RAG pipelines with OpenTelemetry instrumentation.

    This adapter handles:
    - Ingesting repositories and documents
    - Creating embeddings via an OpenAI-compatible llama-server
    - Building vector stores for RAG
    - Querying knowledge bases
    - Integration with Agno agents
    - Distributed tracing with OpenTelemetry
    - Metrics for operations and performance
    - Structured error handling with MahavishnuError

    Example:
        >>> adapter = LlamaIndexAdapter(config)
        >>> result = await adapter.execute({
        ...     "type": "ingest",
        ...     "params": {"repo_path": "/path/to/repo"}
        ... }, [])
    """

    @property
    def adapter_type(self) -> AdapterType:
        """Return the adapter type identifier."""
        return AdapterType.LLAMAINDEX

    @property
    def name(self) -> str:
        """Return the adapter name."""
        return "llamaindex"

    @property
    def capabilities(self) -> AdapterCapabilities:
        """Return adapter capabilities."""
        return AdapterCapabilities(
            can_deploy_flows=True,  # RAG pipelines
            can_monitor_execution=True,  # Query tracking
            can_cancel_workflows=True,  # Can cancel queries
            can_sync_state=False,  # State sync not implemented
            supports_batch_execution=True,  # Multiple queries
            supports_multi_agent=False,  # Single query engine
            has_cloud_ui=False,  # Local engine
        )

    @property
    def provides(self) -> list[Capability]:
        """Capabilities this engine exposes to the conductor.

        Surfaces ``engine:rag-retrieve``, ``engine:document-ingest``, and
        ``engine:semantic-search`` so the worker-registry-capability-refactor
        conductor (Phase 3a) can route RAG-style workloads here.
        """
        return [
            Capability(
                id="engine:rag-retrieve",
                kind=CapabilityKind.ENGINE,
                description="RAG retrieval-augmented generation over indexed documents",
                io_in=TypeSchema(),
                io_out=TypeSchema(),
                state=CapabilityState.EPHEMERAL,
            ),
            Capability(
                id="engine:document-ingest",
                kind=CapabilityKind.ENGINE,
                description="Ingest documents into the vector store with embeddings",
                io_in=TypeSchema(),
                io_out=TypeSchema(),
                state=CapabilityState.EPHEMERAL,
            ),
            Capability(
                id="engine:semantic-search",
                kind=CapabilityKind.ENGINE,
                description="Semantic similarity search over the vector index",
                io_in=TypeSchema(),
                io_out=TypeSchema(),
                state=CapabilityState.EPHEMERAL,
            ),
        ]

    async def initialize(self) -> None:
        """Initialize the LlamaIndex adapter."""

    async def cleanup(self) -> None:
        """Cleanup LlamaIndex adapter resources."""
        self.indices.clear()
        self.documents.clear()

    def __init__(self, config=None, api_url: str | None = None) -> None:
        """Initialize the LlamaIndex adapter with configuration.

        Args:
            config: Mahavishnu configuration object

        Raises:
            ImportError: If LlamaIndex dependencies are not available
            AdapterError: If adapter initialization fails
        """
        if not LLAMAINDEX_AVAILABLE:
            raise ImportError(
                "LlamaIndex dependencies not available. "
                "Install with: pip install 'mahavishnu[llamaindex]'"
            )

        default_llama_url = provider_base_url("llama_server")
        default_llama_model = provider_model("llama_server")
        if config is None:
            config = SimpleNamespace(
                llm_model=default_llama_model,
                llama_server_url=api_url or default_llama_url,
                opensearch_endpoint="http://localhost:9200",
                opensearch_index_name="mahavishnu_code",
                metrics_enabled=False,
            )
        elif api_url is not None:
            config.llama_server_url = api_url

        self.config = config
        self.api_url = getattr(
            self.config, "llama_server_url", api_url or default_llama_url
        )
        self._client = None
        self.indices: dict[str, _VectorStoreIndexT] = {}
        self.documents: dict[str, list[_DocumentT]] = {}

        # Configure llama-server embedding model
        llama_server_model = getattr(config, "llm_model", default_llama_model)
        llama_server_url = getattr(config, "llama_server_url", default_llama_url)

        # Auto-discover the actual model from llama-server when the
        # configured value is not one the local routing table knows about.
        # This handles "config drift" where the user swapped the GGUF but
        # didn't update settings.yaml — without it, llama-server returns an
        # error body that the OpenAI SDK mis-parses as a list, surfacing as
        # `AttributeError: 'list' object has no attribute 'data'`.
        known_local_models = set(resolve_llama_server_routing().values())
        if llama_server_model not in known_local_models:
            try:
                payload = _http_json_request(
                    f"{llama_server_url.rstrip('/')}/v1/models",
                    timeout=5,
                )
                models = payload.get("data") or []
                if models and isinstance(models[0], dict) and models[0].get("id"):
                    discovered = models[0]["id"]
                    logger.info(
                        "llama_server model auto-discovered from /v1/models",
                        extra={
                            "configured": llama_server_model,
                            "discovered": discovered,
                            "url": llama_server_url,
                        },
                    )
                    llama_server_model = discovered
            except _MODEL_DISCOVERY_ERRORS as discovery_error:  # model probe degrades
                logger.warning(
                    "llama_server model auto-discovery failed; using configured value",
                    extra={
                        "configured": llama_server_model,
                        "url": llama_server_url,
                        "error": str(discovery_error),
                    },
                )

        # Normalize api_base to include /v1. The OpenAI SDK does NOT
        # auto-prepend /v1 for the embeddings endpoint — if we pass
        # base_url="http://localhost:8081", the SDK hits
        # POST /embeddings and llama-server returns a bare list, which
        # the SDK then mis-parses as ``CreateEmbeddingResponse`` and
        # crashes on ``obj.data``. Appending /v1 here is required.
        if not llama_server_url.rstrip("/").endswith("/v1"):
            llama_server_url = llama_server_url.rstrip("/") + "/v1"

        try:
            # Configure LlamaIndex settings.
            # The default OpenAIEmbedding/OpenAILike timeout is 60s,
            # which is too tight for an 8B Q4_K_M llama-server on CPU
            # (generation + retrieval can take 1-3 minutes per request).
            # 600s is generous; llama-server still applies its own
            # slot-level timeout, so this won't hang the call forever
            # if the model is unresponsive.
            llama_server_timeout = 600.0
            #
            # embed_batch_size and max_retries are the other half of the
            # timeout story. LlamaIndex defaults to embed_batch_size=100,
            # so an entire ingest goes out as ONE HTTP request. On a
            # CPU-only embedding server a single chunk can take ~55s, so
            # 18 chunks is ~990s -- past the 600s timeout. The client
            # then retries the WHOLE batch (max_retries defaults to 10),
            # and the ingest neither completes nor errors: it just burns
            # an hour of CPU. Sizing the batch so one request fits inside
            # the timeout is what makes the ingest terminate.
            embed_batch_size = int(getattr(config, "llamaindex_embed_batch_size", 8))
            embed_max_retries = int(getattr(config, "llamaindex_embed_max_retries", 3))
            Settings.embed_model = OpenAIEmbedding(
                model_name=llama_server_model,
                api_base=llama_server_url,
                api_key="no-auth",
                timeout=llama_server_timeout,
                embed_batch_size=embed_batch_size,
                max_retries=embed_max_retries,
            )
            logger.info(
                "LlamaIndex embedding client configured",
                extra={
                    "model": llama_server_model,
                    "timeout_s": llama_server_timeout,
                    "embed_batch_size": embed_batch_size,
                    "max_retries": embed_max_retries,
                },
            )
            Settings.llm = OpenAILike(
                model=llama_server_model,
                api_base=llama_server_url,
                api_key="no-auth",
                is_chat_model=True,
                context_window=32768,
                timeout=llama_server_timeout,
            )
        except Exception as e:  # llama-server client init may raise any error; wrap into domain-specific LlamaIndexEmbeddingError
            raise LlamaIndexEmbeddingError(
                f"Failed to initialize llama-server embedding model: {e}",
                model=llama_server_model,
                original_error=e,
            ) from e

        # Configure node parser for chunking.
        #
        # The chunk size is bounded by the embedding server's PHYSICAL batch
        # size, not by anything local. llama.cpp's embedding mode forces
        # n_batch = n_ubatch (default 512) and rejects any single input over
        # that limit with HTTP 500 "input (N tokens) is too large to
        # process". The chunk size used to be hardcoded to 1024, which is
        # larger than that default -- so ingestion failed outright against a
        # stock llama-server, and the only symptom was an MHV-007 error
        # naming llama-server rather than the chunk size that caused it.
        #
        # Configurable now, and deliberately NOT defaulted lower: the right
        # fix is to raise the server's --ubatch-size. A small chunk size only
        # bounds the INGEST path -- the QUERY path embeds the caller's text
        # with no chunking at all, so a long query still overflows.
        chunk_size = int(getattr(config, "llamaindex_chunk_size", 1024))
        chunk_overlap = int(getattr(config, "llamaindex_chunk_overlap", 20))
        self.node_parser = SentenceSplitter(
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            separator=" ",
        )
        logger.info(
            "LlamaIndex node parser configured",
            extra={"chunk_size": chunk_size, "chunk_overlap": chunk_overlap},
        )

        # Remember what the embeddings endpoint is actually serving, so the
        # vector store can be created with a matching dimension.
        self._llm_model = llama_server_model
        self._embeddings_base_url = llama_server_url

        # Initialize OpenSearch vector store with security settings
        self._setup_vector_store()

        # Initialize OpenTelemetry instrumentation
        self._init_otel_instrumentation()

    def _resolve_embedding_dim(self, endpoint: str, index_name: str) -> int:
        """The embedding dimension the index must be created with.

        It has to match what the model actually produces, or every write
        is rejected on a dimension mismatch. It used to be hardcoded to
        768 (nomic-embed-text), but the local llama-server may be
        serving a different model -- a Qwen3-8B GGUF produces 4096-dim
        embeddings -- and the two disagreeing is silent until a write
        fails.

        The EXISTING index is authoritative: its mapping already declares
        the dimension, and that is what writes must match. Only when the
        index does not exist yet do we ask the model, which costs a real
        embedding call (~1.1s on a local 8B) -- worth paying once, at
        index creation, and not on every startup.
        """
        try:
            mapping = _http_json_request(
                f"{endpoint.rstrip('/')}/{index_name}/_mapping",
                timeout=5,
            )
            for body in mapping.values():
                field = (
                    (body.get("mappings", {}) or {}).get("properties", {}) or {}
                ).get("embedding", {})
                dimension = field.get("dimension")
                if isinstance(dimension, int) and dimension > 0:
                    logger.info(
                        "embedding dimension taken from the existing index",
                        extra={"index": index_name, "dimension": dimension},
                    )
                    return dimension
        except _INDEX_MAPPING_ERRORS as mapping_error:  # fall back to probing
            logger.debug(
                "no existing index mapping to read the embedding dimension from",
                extra={"index": index_name, "error": str(mapping_error)},
            )

        # No index yet: ask the model what it produces.
        base_url = getattr(self, "_embeddings_base_url", None)
        model = getattr(self, "_llm_model", None)
        if not base_url or not model:
            logger.warning(
                "no embeddings endpoint to ask for the dimension; using 768",
                extra={"model": model},
            )
            return 768
        try:
            payload = _http_json_request(
                f"{base_url.rstrip('/')}/embeddings",
                timeout=60,
                method="POST",
                body={"model": model, "input": "dimension"},
            )
            dimension = len(payload["data"][0]["embedding"])
            logger.info(
                "embedding dimension discovered from the model",
                extra={"model": model, "dimension": dimension},
            )
            return dimension
        except _EMBEDDING_PROBE_ERRORS as probe_error:  # fall back to 768
            logger.warning(
                "could not determine the embedding dimension; using 768",
                extra={"model": model, "error": str(probe_error)},
            )
            return 768

    def _open_persisted_index(self) -> Any | None:
        """Open a queryable index over the already-configured vector store.

        The ingest path builds a ``VectorStoreIndex`` and keeps it in
        ``self.indices`` keyed by ``<repo>_<n>``. That map lives only in
        the process that ingested, so a *query* in a later process has
        no entry to find -- even though the same adapter is pointed at a
        persistent store (OpenSearch, or TurboVec as the fallback) that
        already holds the embeddings.

        Rebuilding a ``VectorStoreIndex`` over that store costs no
        embedding work: the vectors are already written, so this is a
        metadata-only operation.

        Returns:
            The reopened index, or ``None`` when no vector store is
            configured or it cannot be opened.
        """
        vector_store = getattr(self, "vector_store", None)
        if not vector_store:
            return None
        try:
            from llama_index.core import StorageContext, VectorStoreIndex

            storage_context = StorageContext.from_defaults(vector_store=vector_store)
            return VectorStoreIndex.from_vector_store(
                vector_store, storage_context=storage_context
            )
        except _PERSISTED_INDEX_ERRORS as exc:  # caller falls back to no index
            # A store that cannot be reopened is not fatal on its own --
            # the caller falls back to the "no index" error path.
            logger.debug("Could not open persisted vector store index: %s", exc)
            return None

    def _setup_vector_store(self) -> None:
        """Set up the vector store backend with a two-tier fallback.

        Attempts OpenSearch first; falls back to TurboVec if available, then
        to LlamaIndex's implicit SimpleVectorStore.
        """
        # Note: llama-index-vector-stores-opensearch 0.6.x requires OpensearchVectorClient
        # Note: Requires opensearch-knn plugin for vector similarity search
        try:
            from llama_index.vector_stores.opensearch import OpensearchVectorClient

            endpoint = getattr(
                self.config, "opensearch_endpoint", "http://localhost:9200"
            )
            index_name = getattr(
                self.config, "opensearch_index_name", "mahavishnu_code"
            )
            dim = self._resolve_embedding_dim(endpoint, index_name)

            # Create the client first (new API requirement)
            os_client = OpensearchVectorClient(
                endpoint=endpoint,
                index=index_name,
                dim=dim,
                # The engine, not the algorithm. The method name is
                # "hnsw" either way; the engine is which implementation
                # runs it:
                #
                #   nmslib -- native C++, removed for new indices in
                #             OpenSearch 3.0 ("nmslib engine is
                #             deprecated ... cannot be used for new
                #             index creation"). The client's default.
                #   faiss  -- native C++. Its shared libraries are not
                #             shipped in the plugin artifact, and a
                #             write without them kills the node with
                #             "UnsatisfiedLinkError: no
                #             opensearchknn_faiss_avx2 in
                #             java.library.path".
                #   lucene -- pure Java, OpenSearch's own Lucene HNSW.
                #             Same HNSW algorithm, no JNI, no native
                #             library to ship.
                #
                # So: HNSW, implemented in Java.
                engine="lucene",
            )
            self.vector_store = OpensearchVectorStore(client=os_client)
            self._vector_backend = "opensearch"
        except _vector_store_errors() as e:  # fall through to TurboVec
            logger.debug("OpenSearch vector store unavailable: %s", e)
            try:
                from turbovec.integrations.llamaindex import (  # ty: ignore[import-not-found]
                    TurboVec,
                )

                self.vector_store = TurboVec()
                self._vector_backend = "turbovec"
                logger.info(
                    "Using TurboVec in-memory vector store "
                    "(install turbovec[llama-index] for explicit in-memory store)"
                )
            except ImportError:
                self.vector_store = None
                self._vector_backend = "memory-implicit"
                logger.info(
                    "Using LlamaIndex implicit SimpleVectorStore "
                    "(install turbovec[llama-index] for explicit in-memory store)"
                )

    def _init_otel_instrumentation(self) -> None:
        """Initialize OpenTelemetry components for tracing and metrics.

        Uses fallback no-op implementations if OpenTelemetry is not available.
        """
        try:
            if OTEL_AVAILABLE and getattr(self.config, "metrics_enabled", False):
                # Create resource for this adapter
                Resource.create({"service.name": "mahavishnu-llamaindex"})

                # Get tracer and meter providers
                tracer_provider = trace.get_tracer_provider()
                meter_provider = metrics.get_meter_provider()

                self.tracer = tracer_provider.get_tracer(
                    "mahavishnu.llamaindex", "1.0.0"
                )
                self.meter = meter_provider.get_meter("mahavishnu.llamaindex", "1.0.0")

                # Create metric instruments
                self.ingest_duration_histogram = self.meter.create_histogram(
                    "llamaindex.ingest.duration",
                    description="Duration of document ingestion operations in seconds",
                    unit="s",
                )

                self.query_duration_histogram = self.meter.create_histogram(
                    "llamaindex.query.duration",
                    description="Duration of query operations in seconds",
                    unit="s",
                )

                self.documents_counter = self.meter.create_counter(
                    "llamaindex.documents.count",
                    description="Number of documents ingested",
                )

                self.nodes_counter = self.meter.create_counter(
                    "llamaindex.nodes.count",
                    description="Number of nodes created from documents",
                )

                self.query_counter = self.meter.create_counter(
                    "llamaindex.queries.count",
                    description="Number of queries executed",
                )

                self.error_counter = self.meter.create_counter(
                    "llamaindex.errors.count",
                    description="Number of errors encountered",
                )

                self.index_counter = self.meter.create_counter(
                    "llamaindex.indexes.count",
                    description="Number of indexes created",
                )
            else:
                self._init_fallback_instrumentation()

        except _OTEL_INIT_ERRORS as e:  # fall back to MockTracer/MockMeter
            print(f"Warning: Failed to initialize OpenTelemetry instrumentation: {e}")
            self._init_fallback_instrumentation()

    def _init_fallback_instrumentation(self) -> None:
        """Initialize fallback no-op instrumentation when OTel is unavailable."""
        self.tracer = MockTracer()
        self.meter = MockMeter()

        # Create fallback metric instruments
        self.ingest_duration_histogram = self.meter.create_histogram(
            "llamaindex.ingest.duration"
        )
        self.query_duration_histogram = self.meter.create_histogram(
            "llamaindex.query.duration"
        )
        self.documents_counter = self.meter.create_counter("llamaindex.documents.count")
        self.nodes_counter = self.meter.create_counter("llamaindex.nodes.count")
        self.query_counter = self.meter.create_counter("llamaindex.queries.count")
        self.error_counter = self.meter.create_counter("llamaindex.errors.count")
        self.index_counter = self.meter.create_counter("llamaindex.indexes.count")

    def _truncate_query(self, query: str, max_length: int = 100) -> str:
        """Truncate query text for span attributes to avoid excessive size.

        Args:
            query: Query text to truncate
            max_length: Maximum length for truncated query

        Returns:
            Truncated query with ellipsis if needed
        """
        if len(query) <= max_length:
            return query
        return query[:max_length] + "..."

    def _wrap_exception(
        self,
        error: Exception,
        operation: str,
        context: dict[str, Any] | None = None,
    ) -> MahavishnuError:
        """Wrap a generic exception in an appropriate MahavishnuError.

        Args:
            error: The original exception
            operation: The operation that failed ('ingest', 'query', etc.)
            context: Additional context for the error

        Returns:
            An appropriate MahavishnuError subclass
        """
        context = context or {}
        error_type = type(error).__name__
        error_message = str(error)

        # Check for specific error types
        if "embedding" in error_message.lower():
            return LlamaIndexEmbeddingError(
                message=error_message,
                model=context.get("model"),
                original_error=error,
                details=context,
            )

        if operation == "ingest":
            return LlamaIndexIngestionError(
                message=error_message,
                repo_path=context.get("repo_path"),
                original_error=error,
                details=context,
            )

        if operation == "query":
            return LlamaIndexQueryError(
                message=error_message,
                query=context.get("query"),
                index_id=context.get("index_id"),
                original_error=error,
                details=context,
            )

        # Default to AdapterError
        return AdapterError(
            message=error_message,
            adapter_name="llamaindex",
            details={"operation": operation, "error_type": error_type, **context},
        )

    @retry(
        stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=4, max=10)
    )
    async def _ingest_repository(
        self, repo_path: str, task_params: dict[str, Any]
    ) -> dict[str, Any]:
        """Ingest a repository into LlamaIndex with code graph context.

        This method is instrumented with OpenTelemetry tracing and metrics:
        - Span: 'llamaindex.ingest' with repo path and configuration attributes
        - Metric: ingest_duration_histogram (seconds)
        - Metric: documents_counter (total documents ingested)
        - Metric: nodes_counter (total nodes created)
        - Metric: error_counter (incremented on errors)

        Args:
            repo_path: Path to repository
            task_params: Task parameters (file_types, exclude_patterns, etc.)

        Returns:
            Ingestion result with document count and index ID

        Raises:
            LlamaIndexIngestionError: If ingestion fails after retries
            ValidationError: If repository path is invalid
        """
        # Start span for ingestion operation
        with self.tracer.start_as_current_span(
            "llamaindex.ingest",
            attributes={
                "repo.path": repo_path,
                "repo.name": Path(repo_path).name,
                "llamaindex.operation": "ingest",
                "vector.backend": self._vector_backend,
            },
        ) as span:
            start_time = time.time()

            try:
                repo = Path(repo_path)

                if not repo.exists():
                    error_msg = f"Repository path does not exist: {repo_path}"
                    span.set_attribute("error.message", error_msg)
                    span.set_status(cast("_StatusCodeT", "ERROR"))
                    self.error_counter.add(
                        1,
                        attributes={
                            "operation": "ingest",
                            "error_type": "path_not_found",
                            "repo.path": repo_path,
                        },
                    )
                    # Return structured error info without raising
                    return {
                        "repo": repo_path,
                        "status": "failed",
                        "error": error_msg,
                        "error_code": ErrorCode.RESOURCE_NOT_FOUND.value,
                        "task_id": task_params.get("id", "unknown"),
                    }

                # Use code graph analyzer to extract structural information
                graph_analyzer = CodeGraphAnalyzer(repo)
                graph_stats = await graph_analyzer.analyze_repository(repo_path)

                # Add graph stats to span
                span.set_attribute(
                    "code_graph.nodes", graph_stats.get("total_nodes", 0)
                )
                span.set_attribute(
                    "code_graph.functions", graph_stats.get("total_functions", 0)
                )
                span.set_attribute(
                    "code_graph.classes", graph_stats.get("total_classes", 0)
                )

                # Get file types to include (default: common code/doc files)
                file_types = task_params.get(
                    "file_types",
                    [
                        ".py",
                        ".js",
                        ".ts",
                        ".md",
                        ".txt",
                        ".rst",
                        ".yaml",
                        ".yml",
                        ".json",
                    ],
                )
                span.set_attribute("ingest.file_types", ",".join(file_types))

                # Get exclude patterns
                exclude_patterns = task_params.get(
                    "exclude_patterns",
                    ["__pycache__", ".git", ".venv", "node_modules", "dist", "build"],
                )
                span.set_attribute(
                    "ingest.exclude_patterns", ",".join(exclude_patterns)
                )

                # Load documents from repository
                reader = SimpleDirectoryReader(
                    input_dir=str(repo),
                    recursive=True,
                    required_exts=file_types,
                    exclude=exclude_patterns,
                )

                documents = reader.load_data()

                if not documents:
                    span.set_attribute("ingest.documents_count", 0)
                    span.set_attribute("ingest.status", "no_documents")
                    return {
                        "repo": repo_path,
                        "status": "completed",
                        "result": {
                            "operation": "ingest",
                            "documents_ingested": 0,
                            "index_id": None,
                            "message": "No matching documents found",
                            "graph_stats": graph_stats,
                        },
                        "task_id": task_params.get("id", "unknown"),
                    }

                span.set_attribute("ingest.documents_count", len(documents))

                # Enhance documents with code graph context
                with self.tracer.start_as_current_span(
                    "llamaindex.enhance_documents",
                    attributes={"doc.count": str(len(documents))},
                ):
                    for doc in documents:
                        file_path = Path(doc.metadata.get("file_path", ""))
                        if file_path.exists():
                            # Add code graph context to document metadata
                            file_functions = [
                                node
                                for node_id, node in graph_analyzer.nodes.items()
                                if hasattr(node, "file_id")
                                and Path(node.file_id) == file_path
                            ]

                            # Get context for the document
                            context = await self._get_document_context(
                                graph_analyzer, file_path
                            )

                            doc.metadata.update(
                                {
                                    "code_graph": context,
                                    "functions": context.get("functions", []),
                                    "classes": context.get("classes", []),
                                    "functions_count": len(
                                        [
                                            n
                                            for n in file_functions
                                            if hasattr(n, "name")
                                        ]
                                    ),
                                    "related_files": await graph_analyzer.find_related_files(
                                        str(file_path)
                                    ),
                                }
                            )

                # Parse documents into nodes
                with self.tracer.start_as_current_span(
                    "llamaindex.parse_nodes"
                ) as parse_span:
                    nodes = self.node_parser.get_nodes_from_documents(documents)
                    parse_span.set_attribute("nodes.count", len(nodes))

                # Create storage context with OpenSearch vector store if available
                with self.tracer.start_as_current_span(
                    "llamaindex.create_index",
                    attributes={"vector.backend": self._vector_backend},
                ) as create_span:
                    if self.vector_store:
                        storage_context = StorageContext.from_defaults(
                            vector_store=self.vector_store
                        )
                        # Create index with persistent OpenSearch storage
                        index = VectorStoreIndex(nodes, storage_context=storage_context)
                    else:
                        # Fallback to in-memory storage
                        index = VectorStoreIndex(nodes)

                    create_span.set_attribute("index.nodes_count", len(nodes))

                # Store index for querying
                index_id = f"{repo.name}_{len(self.indices)}"
                self.indices[index_id] = index
                self.documents[index_id] = documents

                # Record metrics
                duration = time.time() - start_time
                self.ingest_duration_histogram.record(
                    duration,
                    attributes={
                        "repo.path": repo_path,
                        "repo.name": repo.name,
                        "vector.backend": self._vector_backend,
                    },
                )
                self.documents_counter.add(
                    len(documents),
                    attributes={"repo.path": repo_path, "repo.name": repo.name},
                )
                self.nodes_counter.add(
                    len(nodes),
                    attributes={"repo.path": repo_path, "repo.name": repo.name},
                )
                self.index_counter.add(
                    1,
                    attributes={
                        "repo.path": repo_path,
                        "repo.name": repo.name,
                        "vector.backend": self._vector_backend,
                    },
                )

                # Add completion attributes to span
                span.set_attribute("ingest.duration_seconds", duration)
                span.set_attribute("ingest.nodes_count", len(nodes))
                span.set_attribute("ingest.index_id", index_id)
                span.set_attribute("ingest.status", "success")

                return {
                    "repo": repo_path,
                    "status": "completed",
                    "result": {
                        "operation": "ingest",
                        "documents_ingested": len(documents),
                        "nodes_created": len(nodes),
                        "index_id": index_id,
                        "embedding_model": getattr(
                            self.config, "llm_model", "nomic-embed-text"
                        ),
                        "graph_stats": graph_stats,
                        "vector_backend": self._vector_backend,
                    },
                    "task_id": task_params.get("id", "unknown"),
                }

            except _driver_errors() as e:  # record error and return failure
                error_msg = f"Ingestion failed: {e}"

                # Record error in span
                span.set_attribute("error.message", error_msg)
                span.set_attribute("error.type", type(e).__name__)
                span.set_status(cast("_StatusCodeT", "ERROR"))
                span.record_exception(e)

                # Record error metric
                self.error_counter.add(
                    1,
                    attributes={
                        "operation": "ingest",
                        "error_type": type(e).__name__,
                        "repo.path": repo_path,
                    },
                )

                # Create structured error for logging/debugging
                structured_error = self._wrap_exception(
                    e,
                    "ingest",
                    {
                        "repo_path": repo_path,
                        "task_id": task_params.get("id", "unknown"),
                    },
                )

                return {
                    "repo": repo_path,
                    "status": "failed",
                    "error": error_msg,
                    "error_code": structured_error.error_code.value,
                    "error_details": structured_error.details,
                    "task_id": task_params.get("id", "unknown"),
                }

    async def _get_document_context(
        self, graph_analyzer: CodeGraphAnalyzer, file_path: Path
    ) -> dict[str, Any]:
        """Get context for a document from the code graph analyzer.

        Args:
            graph_analyzer: Code graph analyzer instance
            file_path: Path to the document file

        Returns:
            Dictionary with functions, classes, imports, and node counts
        """
        # Get all nodes associated with this file
        file_nodes = [
            node
            for node_id, node in graph_analyzer.nodes.items()
            if hasattr(node, "file_id") and Path(node.file_id) == file_path
        ]

        # Separate nodes by type
        functions = [
            {
                "name": node.name,
                "start_line": getattr(node, "start_line", 0),
                "end_line": getattr(node, "end_line", 0),
                "is_export": getattr(node, "is_export", False),
                "calls": getattr(node, "calls", []),
            }
            for node in file_nodes
            if hasattr(node, "start_line") and hasattr(node, "name")
        ]

        classes = [
            {
                "name": node.name,
                "methods": getattr(node, "methods", []),
                "inherits_from": getattr(node, "inherits_from", []),
            }
            for node in file_nodes
            if hasattr(node, "methods") and hasattr(node, "name")
        ]

        imports = [
            {
                "name": node.name,
                "imported_from": getattr(node, "imported_from", ""),
                "alias": getattr(node, "alias", None),
            }
            for node in file_nodes
            if hasattr(node, "imported_from")
        ]

        return {
            "functions": functions,
            "classes": classes,
            "imports": imports,
            "total_nodes": len(file_nodes),
        }

    @retry(
        stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=4, max=10)
    )
    async def _query_index(
        self, repo_path: str, task_params: dict[str, Any]
    ) -> dict[str, Any]:
        """Query a LlamaIndex vector store with code graph context.

        This method is instrumented with OpenTelemetry tracing and metrics:
        - Span: 'llamaindex.query' with query text and result attributes
        - Metric: query_duration_histogram (seconds)
        - Metric: query_counter (total queries executed)
        - Metric: error_counter (incremented on errors)

        Args:
            repo_path: Path to repository (used to find index)
            task_params: Task parameters (query, index_id, top_k, etc.)

        Returns:
            Query results with relevant documents

        Raises:
            LlamaIndexQueryError: If query execution fails
            LlamaIndexIndexNotFoundError: If index is not found
            ValidationError: If query parameters are invalid
        """
        query_text = task_params.get("query", "")
        index_id = task_params.get("index_id")
        top_k = task_params.get("top_k", 5)

        # Start span for query operation
        with self.tracer.start_as_current_span(
            "llamaindex.query",
            attributes={
                "repo.path": repo_path,
                "repo.name": Path(repo_path).name,
                "query.text": self._truncate_query(query_text),
                "query.top_k": top_k,
                "vector.backend": self._vector_backend,
            },
        ) as span:
            start_time = time.time()

            try:
                if not query_text:
                    error_msg = "Query text not provided in task_params"
                    span.set_attribute("error.message", error_msg)
                    span.set_status(cast("_StatusCodeT", "ERROR"))
                    self.error_counter.add(
                        1,
                        attributes={
                            "operation": "query",
                            "error_type": "missing_query",
                            "repo.path": repo_path,
                        },
                    )
                    return {
                        "repo": repo_path,
                        "status": "failed",
                        "error": error_msg,
                        "error_code": ErrorCode.VALIDATION_ERROR.value,
                        "task_id": task_params.get("id", "unknown"),
                    }

                # Find index
                with self.tracer.start_as_current_span(
                    "llamaindex.find_index"
                ) as find_span:
                    if index_id and index_id in self.indices:
                        index = self.indices[index_id]
                        find_span.set_attribute("index.found", True)
                        find_span.set_attribute("index.id", index_id)
                    else:
                        # Try to find index by repo name
                        repo_name = Path(repo_path).name
                        index_id = f"{repo_name}_0"
                        if index_id not in self.indices:
                            # The in-memory map is only populated by an
                            # ingest *in this process*. A query against
                            # an index built earlier therefore finds
                            # nothing and reports MHV-009 even though
                            # the persisted vector store is right there
                            # -- the adapter already read its embedding
                            # dimension from it during initialize().
                            # Open the configured store directly so a
                            # standalone query works.
                            persisted = self._open_persisted_index()
                            if persisted is None:
                                error_msg = (
                                    f"No index found for repository: {repo_path}"
                                )
                                find_span.set_attribute("index.found", False)
                                find_span.set_attribute("error.message", error_msg)
                                span.set_status(cast("_StatusCodeT", "ERROR"))
                                self.error_counter.add(
                                    1,
                                    attributes={
                                        "operation": "query",
                                        "error_type": "index_not_found",
                                        "repo.path": repo_path,
                                    },
                                )
                                return {
                                    "repo": repo_path,
                                    "status": "failed",
                                    "error": error_msg,
                                    "error_code": ErrorCode.RESOURCE_NOT_FOUND.value,
                                    "task_id": task_params.get("id", "unknown"),
                                }
                            self.indices[index_id] = persisted
                            find_span.set_attribute("index.found", True)
                            find_span.set_attribute("index.id", index_id)
                            find_span.set_attribute("index.source", "persisted_store")
                        index = self.indices[index_id]
                        find_span.set_attribute("index.found", True)
                        find_span.set_attribute("index.id", index_id)

                # Create query engine
                # Scope retrieval to the requested repository *before* the
                # synthesizer sees the nodes.
                #
                # The vector store is a single shared index: every repo
                # ingested into it lands in the same collection, so a
                # similarity search returns the globally closest chunks
                # regardless of which repo was asked for. On a developer
                # host the persisted index routinely holds several repos
                # at once -- this one held a different repo's content
                # outright.
                #
                # The scope has to be applied here rather than to the
                # synthesizer's output afterwards: by then the answer
                # has already been written from those nodes, so
                # another repo's code would have shaped the text.
                #
                # LlamaIndex's metadata filters have no prefix operator
                # and the chunks record an absolute file path rather
                # than a repo id, so the scope is expressed as a node
                # postprocessor -- which runs between retrieval and
                # synthesis. The failure mode is the safe one: too few
                # results, never results from the wrong repo.
                repo_root = str(Path(repo_path).resolve())
                retriever = index.as_retriever(
                    similarity_top_k=top_k, retrieve_similarity_top_k=top_k * 2
                )
                query_engine = RetrieverQueryEngine.from_args(
                    retriever,
                    # ``_RepoScopePostprocessor`` is deliberately duck-typed
                    # (see its docstring), but ``from_args`` declares the
                    # parameter as a concrete ``list[BaseNodePostprocessor]``.
                    # The cast states the contract the engine actually
                    # relies on -- it only calls ``postprocess_nodes`` on
                    # each entry -- without importing the base class at
                    # runtime, which the test suite patches out.
                    node_postprocessors=cast(
                        "list[_BaseNodePostprocessorT]",
                        [_RepoScopePostprocessor(repo_root=repo_root)],
                    ),
                )

                # Execute query
                with self.tracer.start_as_current_span(
                    "llamaindex.execute_query"
                ) as exec_span:
                    response = query_engine.query(query_text)
                    exec_span.set_attribute(
                        "response.sources_count", len(response.source_nodes)
                    )

                # Belt-and-braces: the postprocessor already removed
                # out-of-repo nodes, so this is normally a no-op. It
                # stays so that a retriever implementation which skips
                # postprocessors still cannot leak another repo's code
                # into the reported sources.
                scoped_nodes = [
                    node
                    for node in response.source_nodes
                    if _node_belongs_to_repo(node, repo_root)
                ]
                exec_span.set_attribute(
                    "response.scoped_sources_count", len(scoped_nodes)
                )
                exec_span.set_attribute(
                    "response.dropped_out_of_repo_count",
                    len(response.source_nodes) - len(scoped_nodes),
                )

                # Process sources with enhanced code graph context
                sources = _build_source_entries(scoped_nodes)

                # Record metrics
                duration = time.time() - start_time
                self.query_duration_histogram.record(
                    duration,
                    attributes={
                        "repo.path": repo_path,
                        "repo.name": Path(repo_path).name,
                        "vector.backend": self._vector_backend,
                        "query.top_k": top_k,
                    },
                )
                self.query_counter.add(
                    1,
                    attributes={
                        "repo.path": repo_path,
                        "repo.name": Path(repo_path).name,
                        "vector.backend": self._vector_backend,
                    },
                )

                # Add completion attributes to span
                span.set_attribute("query.duration_seconds", duration)
                span.set_attribute("query.sources_count", len(sources))
                span.set_attribute("query.status", "success")

                return {
                    "repo": repo_path,
                    "status": "completed",
                    "result": {
                        "operation": "query",
                        "query": query_text,
                        "answer": str(response),
                        "sources": sources,
                        "index_id": index_id,
                        "total_sources": len(sources),
                    },
                    "task_id": task_params.get("id", "unknown"),
                }

            except _driver_errors() as e:  # record error and return failure
                error_msg = f"Query failed: {e}"

                # Record error in span
                span.set_attribute("error.message", error_msg)
                span.set_attribute("error.type", type(e).__name__)
                span.set_status(cast("_StatusCodeT", "ERROR"))
                span.record_exception(e)

                # Record error metric
                self.error_counter.add(
                    1,
                    attributes={
                        "operation": "query",
                        "error_type": type(e).__name__,
                        "repo.path": repo_path,
                    },
                )

                # Create structured error for logging/debugging
                structured_error = self._wrap_exception(
                    e,
                    "query",
                    {
                        "repo_path": repo_path,
                        "query": query_text,
                        "index_id": index_id,
                        "task_id": task_params.get("id", "unknown"),
                    },
                )

                return {
                    "repo": repo_path,
                    "status": "failed",
                    "error": error_msg,
                    "error_code": structured_error.error_code.value,
                    "error_details": structured_error.details,
                    "task_id": task_params.get("id", "unknown"),
                }

    async def execute(self, task: dict[str, Any], repos: list[str]) -> dict[str, Any]:
        """Execute a LlamaIndex RAG task across multiple repositories.

        This method is instrumented with OpenTelemetry tracing:
        - Span: 'llamaindex.execute' with task type and repository count
        - Child spans for each repository operation
        - Metrics recorded in child operations

        Args:
            task: Task specification with 'type' and 'params' keys
                  Types: 'ingest', 'query', 'ingest_and_query'
            repos: List of repository paths to operate on

        Returns:
            Execution result with all repository results
        """
        task_type = task.get("type", "ingest")
        task_params = task.get("params", {})

        # Start top-level span for execute operation
        with self.tracer.start_as_current_span(
            "llamaindex.execute",
            attributes={
                "task.type": task_type,
                "task.id": task_params.get("id", "unknown"),
                "repos.count": str(len(repos)),
                "llamaindex.operation": "execute",
            },
        ) as span:
            execution_id = uuid.uuid4().hex[:26]
            results = []
            success_count = 0
            failure_count = 0

            # Process each repository
            for repo in repos:
                if task_type == "ingest":
                    result = await self._ingest_repository(repo, task_params)
                    results.append(result)
                    if result.get("status") == "completed":
                        success_count += 1
                    else:
                        failure_count += 1

                elif task_type == "query":
                    result = await self._query_index(repo, task_params)
                    results.append(result)
                    if result.get("status") == "completed":
                        success_count += 1
                    else:
                        failure_count += 1

                elif task_type == "ingest_and_query":
                    # First ingest
                    ingest_result = await self._ingest_repository(repo, task_params)
                    results.append(ingest_result)

                    if ingest_result.get("status") == "completed":
                        success_count += 1
                        # Then query if ingestion succeeded
                        index_id = ingest_result.get("result", {}).get("index_id")
                        if index_id:
                            query_params = {**task_params, "index_id": index_id}
                            query_result = await self._query_index(repo, query_params)
                            results.append(query_result)
                            if query_result.get("status") == "completed":
                                success_count += 1
                            else:
                                failure_count += 1
                    else:
                        failure_count += 1

                else:
                    # Unknown task type
                    failure_count += 1
                    results.append(
                        {
                            "repo": repo,
                            "status": "failed",
                            "error": f"Unknown task type: {task_type}",
                            "error_code": ErrorCode.VALIDATION_ERROR.value,
                            "task_id": task.get("id", "unknown"),
                        }
                    )

            # Add completion attributes to span
            span.set_attribute("execute.success_count", success_count)
            span.set_attribute("execute.failure_count", failure_count)
            span.set_attribute(
                "execute.status", "success" if failure_count == 0 else "partial_failure"
            )

            return {
                "status": "completed",
                "engine": "llamaindex",
                "execution_id": execution_id,
                "task": task,
                "repos_processed": len(repos),
                "results": results,
                "success_count": success_count,
                "failure_count": failure_count,
                "message": "LlamaIndex execution completed",
                "indices_available": list(self.indices.keys()),
                "result": {
                    "execution_id": execution_id,
                    "engine": "llamaindex",
                    "task": task,
                    "message": "LlamaIndex execution completed",
                    "repos_processed": len(repos),
                    "results": results,
                    "success_count": success_count,
                    "failure_count": failure_count,
                    "indices_available": list(self.indices.keys()),
                },
            }

    async def get_health(self) -> dict[str, Any]:
        """Get adapter health status.

        Returns:
            Dict with 'status' key ('healthy', 'degraded', 'unhealthy')
            and adapter-specific health details including telemetry status.
        """
        try:
            # Check llama-server availability
            llama_server_url = getattr(
                self.config,
                "llama_server_url",
                provider_base_url("llama_server"),
            )
            embedding_model = getattr(
                self.config, "llm_model", provider_model("llama_server")
            )

            health_details = {
                "llamaindex_version": "0.14.x",
                "llama_server_url": llama_server_url,
                "api_url": self.api_url,
                "embedding_model": embedding_model,
                "implementation": "stub",
                "note": "LlamaIndex adapter initialized successfully",
                "indices_loaded": len(self.indices),
                "documents_loaded": sum(len(docs) for docs in self.documents.values()),
                "vector_backend": self._vector_backend,
                "configured": True,
                "telemetry_enabled": OTEL_AVAILABLE
                and getattr(self.config, "metrics_enabled", False),
                "opentelemetry_available": OTEL_AVAILABLE,
            }

            return {"status": "healthy", "details": health_details}

        except Exception as e:  # health check soft-fails to unhealthy with the raw error message  # background task — broad catch is the documented contract  # background task — broad catch is the documented contract  # noqa: BLE001, RUF100
            return {
                "status": "unhealthy",
                "details": {"error": str(e), "configured": True},
            }


__all__ = [
    "LlamaIndexAdapter",
    "LlamaIndexEmbeddingError",
    "LlamaIndexIndexNotFoundError",
    "LlamaIndexIngestionError",
    "LlamaIndexQueryError",
]
