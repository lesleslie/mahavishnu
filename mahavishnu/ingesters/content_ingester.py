"""Content ingestion pipeline for blogs, webpages, and books.

This module provides a unified interface for ingesting web content and documents
into Mahavishnu's knowledge ecosystem (Akosha, Crackerjack, Session-Buddy).

Architecture:
    1. Fetch content from URLs (webpages, blogs) or local files (PDFs, EPUBs)
    2. Extract and clean text content
    3. Generate embeddings using Mahavishnu's embedding service
    4. Store in Akosha knowledge graph with metadata
    5. Index in Crackerjack for semantic search
    6. Track ingestion history in Session-Buddy

Example:
    >>> from mahavishnu.ingesters.content_ingester import ContentIngester
    >>> ingester = ContentIngester()
    >>> await ingester.initialize()
    >>> result = await ingester.ingest_url("https://blog.example.com/post")
    >>> await ingester.close()
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from functools import lru_cache
import hashlib
from pathlib import Path
import time
from typing import Any, Literal, Self, TypedDict, cast
import urllib.parse

import httpx2 as httpx
from mcp.shared.exceptions import MCPError
from mcp_common.clients.common_mcp_client import CommonMCPClient
from mcp_common.exceptions import MCPServerError
import structlog

from ..core.embeddings import (
    EmbeddingProvider,
    EmbeddingService,
    EmbeddingServiceError,
    get_embedding_service,
)
from ..core.mcp_result import unwrap_call_tool_result
from ..core.observability import observe
from ..mcp.crow.path_security import resolve_public_addresses
from .quality_scorer import ContentQualityScorer
from .turboquant_compressor import TurboQuantCompressor

# Blocked hostnames for SSRF protection
BLOCKED_HOSTNAMES = [
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
    "metadata.google.internal",  # GCP metadata
    "metadata",  # Azure metadata
    "kubernetes.default",  # K8s internal
    "kubernetes.default.svc",  # K8s internal
]


__all__ = [
    "ContentIngester",
    "ContentType",
    "IngestionResult",
    "TurboQuantCompressionInfo",
    "create_content_ingester",
]


logger = structlog.get_logger()

#: Failures an Akosha client close can raise after a failed connect: the
#: session is left half-entered, so aclose surfaces ``AssertionError`` or the
#: anyio task group's ``CancelledError`` alongside the transport errors.
_AKOSHA_CLOSE_ERRORS: tuple[type[BaseException], ...] = (
    AssertionError,
    MCPError,
    MCPServerError,
    httpx.HTTPError,
    OSError,
    RuntimeError,
    ExceptionGroup,
    asyncio.CancelledError,
)

#: Failures of the Crow MCP transport that justify falling back to web_reader.
#: In-band Crow extraction errors are ``RuntimeError`` and deliberately not
#: listed: they must surface rather than silently switch backend.
_CROW_TRANSPORT_ERRORS: tuple[type[Exception], ...] = (
    MCPError,
    MCPServerError,
    httpx.HTTPError,
    OSError,
    ExceptionGroup,
)


def _parse_pdf_with_liteparse(
    file_path: Path,
    *,
    ocr_enabled: bool,
    max_pages: int,
    parse_timeout: float,
) -> tuple[str, int, int, float]:
    """Parse a PDF with LiteParse and return Markdown plus parse metadata.

    Synchronous; callers run it through ``asyncio.to_thread``. ``pool_size=1``
    is required whenever ``parse_timeout`` is set, and the parser is closed by
    its context manager so the worker pool does not abort interpreter
    shutdown.

    Returns:
        Tuple of (markdown text, page count, page error count, parse seconds).
    """
    import liteparse

    started = time.perf_counter()
    with liteparse.LiteParse(
        ocr_enabled=ocr_enabled,
        output_format="markdown",
        quiet=True,
        max_pages=max_pages,
        parse_timeout=parse_timeout,
        continue_on_page_error=True,
        pool_size=1,
    ) as parser:
        result = parser.parse(file_path)
    elapsed = time.perf_counter() - started

    pages = result.pages
    text = "\n\n".join((page.markdown or page.text or "") for page in pages).strip()
    page_errors = len(result.page_errors)
    return text, len(pages), page_errors, round(elapsed, 3)


def _read_pdf_with_pypdf(file_path: Path) -> str:
    """Extract text from a PDF with pypdf, the fallback parser.

    Synchronous; callers run it through ``asyncio.to_thread``.
    """
    import pypdf

    reader = pypdf.PdfReader(file_path)
    return "\n".join(page.extract_text() for page in reader.pages)


@lru_cache(maxsize=1)
def _document_parser_errors() -> tuple[type[Exception], ...]:
    """Exception types raised by the optional PDF and EPUB parsers.

    ``pypdf``, ``ebooklib`` and ``liteparse`` are lazy, optional dependencies,
    so their error bases are resolved on first use rather than at import time.
    A parser that is not installed contributes nothing: the readers already
    turn that case into a ``RuntimeError``.
    """
    errors: list[type[Exception]] = []
    try:
        from pypdf.errors import PyPdfError

        errors.append(PyPdfError)
    except ImportError:
        pass
    try:
        from ebooklib.epub import EpubException

        errors.append(EpubException)
    except ImportError:
        pass
    try:
        from liteparse import ParseError, ParseTimeoutError

        errors.extend((ParseError, ParseTimeoutError))
    except ImportError:
        pass
    return tuple(errors)


class ContentType(Enum):
    """Types of content that can be ingested."""

    WEBPAGE = "webpage"
    BLOG = "blog"
    PDF = "pdf"
    EPUB = "epub"
    MARKDOWN = "markdown"
    TEXT = "text"
    UNKNOWN = "unknown"


class TurboQuantCompressionInfo(TypedDict):
    """Compression statistics reported by TurboQuant for an ingestion run."""

    uncompressed_kb: float
    compressed_kb: float
    savings_kb: float
    ratio: float
    bits: int


@dataclass
class IngestionResult:
    """Result of content ingestion.

    Attributes:
        success: Whether ingestion succeeded
        content_type: Type of content ingested
        source: Source URL or file path
        title: Extracted title
        chunk_count: Number of chunks created
        embedding_dimension: Dimension of embeddings generated
        stored_in_akosha: Whether stored in Akosha knowledge graph
        indexed_in_crackerjack: Whether indexed in Crackerjack
        error: Error message if failed
        metadata: Additional metadata
    """

    success: bool
    content_type: ContentType
    source: str
    title: str | None = None
    chunk_count: int = 0
    embedding_dimension: int = 0
    stored_in_akosha: bool = False
    indexed_in_crackerjack: bool = False
    error: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    turboquant_compression: TurboQuantCompressionInfo | None = None

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for API responses."""
        return {
            "success": self.success,
            "content_type": self.content_type.value,
            "source": self.source,
            "title": self.title,
            "chunk_count": self.chunk_count,
            "embedding_dimension": self.embedding_dimension,
            "stored_in_akosha": self.stored_in_akosha,
            "indexed_in_crackerjack": self.indexed_in_crackerjack,
            "error": self.error,
            "metadata": self.metadata,
            "turboquant_compression": self.turboquant_compression,
        }


class ContentIngester:
    """Unified content ingestion pipeline.

    Web fetches use Crow's ``web_extract`` tool by default, with web_reader as
    the fallback backend.

    PDFs use LiteParse (Markdown output) when it is installed in ``auto``
    mode, with pypdf as the fallback; OCR is off by default.

    Integrates with:
    - Crow MCP server (``web_extract``) for fetching web content by default
    - web_reader MCP server as the fallback (or explicit ``fetcher="web_reader"``)
    - Akosha for embeddings and knowledge graph storage
    - Crackerjack for semantic file indexing
    - Session-Buddy for tracking ingestion history

    Example:
        >>> ingester = ContentIngester()
        >>> await ingester.initialize()
        >>> result = await ingester.ingest_url("https://example.com/blog")
        >>> print(result.to_dict())
    """

    def __init__(
        self,
        embedding_provider: EmbeddingProvider | None = None,
        chunk_size: int = 1000,
        chunk_overlap: int = 200,
        output_dir: str | Path = "ingested",
        akosha_url: str = "http://localhost:8682/mcp",
        crackerjack_url: str = "http://localhost:8676/mcp",
        session_buddy_url: str = "http://localhost:8678/mcp",
        web_reader_url: str = "http://localhost:8699/mcp",  # web_reader MCP port
        turboquant_bits: int | None = None,
        fetcher: Literal["crow", "web_reader"] = "crow",
        crow_url: str = "http://localhost:8693/mcp",
        max_fetch_chars: int = 2_000_000,
        fetch_timeout: float = 60.0,
        pdf_parser: Literal["auto", "pypdf", "liteparse"] = "auto",
        pdf_ocr_enabled: bool = False,
        max_pdf_bytes: int = 50 * 1024 * 1024,
        pdf_max_pages: int = 500,
        pdf_parse_timeout: float = 120.0,
    ):
        """Initialize content ingester.

        Web fetches use Crow ``web_extract`` by default, falling back to the
        web_reader MCP server on Crow transport failures.

        PDFs use LiteParse (Markdown output) when it is installed in ``auto``
        mode, with pypdf as the fallback; OCR is off by default.

        Args:
            embedding_provider: Preferred embedding provider (None for auto-selection)
            chunk_size: Maximum characters per chunk
            chunk_overlap: Character overlap between chunks
            output_dir: Directory to save ingested content
            akosha_url: Akosha MCP server URL
            crackerjack_url: Crackerjack MCP server URL
            session_buddy_url: Session-Buddy MCP server URL
            web_reader_url: web_reader MCP server URL
            turboquant_bits: Enable TurboQuant embedding compression (3 or 4 bits).
                None disables compression. 4 is recommended (8x ratio, 0.978 similarity).
            fetcher: Web fetch backend: ``"crow"`` (Crow web_extract, default)
                or ``"web_reader"``
            crow_url: Crow MCP server URL (used when fetcher is ``"crow"``)
            max_fetch_chars: Maximum characters requested from Crow web_extract
            fetch_timeout: Timeout in seconds for a Crow web_extract call
            pdf_parser: PDF parser: ``"auto"`` (LiteParse if installed, else
                pypdf; default), ``"pypdf"``, or ``"liteparse"``
            pdf_ocr_enabled: Enable OCR while parsing PDFs (slower; default off)
            max_pdf_bytes: Maximum PDF file size in bytes (default 50 MiB)
            pdf_max_pages: Maximum PDF pages parsed (default 500)
            pdf_parse_timeout: Timeout in seconds for a PDF parse (default 120)
        """
        if turboquant_bits is not None and turboquant_bits not in (3, 4):
            raise ValueError(
                f"turboquant_bits must be 3 or 4, got {turboquant_bits}. "
                "3 gives 10.7x ratio, 4 gives 8x ratio (recommended)."
            )
        if fetcher not in ("crow", "web_reader"):
            raise ValueError(f"fetcher must be 'crow' or 'web_reader', got {fetcher!r}")
        if max_fetch_chars <= 0:
            raise ValueError(f"max_fetch_chars must be positive, got {max_fetch_chars}")
        if fetch_timeout <= 0:
            raise ValueError(f"fetch_timeout must be positive, got {fetch_timeout}")
        if pdf_parser not in ("auto", "pypdf", "liteparse"):
            raise ValueError(
                "pdf_parser must be 'auto', 'pypdf', or 'liteparse', "
                f"got {pdf_parser!r}"
            )
        if max_pdf_bytes <= 0:
            raise ValueError(f"max_pdf_bytes must be positive, got {max_pdf_bytes}")
        if pdf_max_pages <= 0:
            raise ValueError(f"pdf_max_pages must be positive, got {pdf_max_pages}")
        if pdf_parse_timeout <= 0:
            raise ValueError(
                f"pdf_parse_timeout must be positive, got {pdf_parse_timeout}"
            )
        self._embedding_provider = embedding_provider
        self._chunk_size = chunk_size
        self._chunk_overlap = chunk_overlap
        self._output_dir = Path(output_dir)
        self._output_dir.mkdir(parents=True, exist_ok=True)
        self._turboquant_bits = turboquant_bits
        self._fetcher = fetcher
        self._max_fetch_chars = max_fetch_chars
        self._fetch_timeout = fetch_timeout
        self._pdf_parser = pdf_parser
        self._pdf_ocr_enabled = pdf_ocr_enabled
        self._max_pdf_bytes = max_pdf_bytes
        self._pdf_max_pages = pdf_max_pages
        self._pdf_parse_timeout = pdf_parse_timeout

        # One scorer for the ingester, so the drift statistics cover the
        # whole ingestion run rather than one document.
        self._quality_scorer = ContentQualityScorer()

        # MCP server URLs
        self._akosha_url = akosha_url
        self._crackerjack_url = crackerjack_url
        self._session_buddy_url = session_buddy_url
        self._web_reader_url = web_reader_url
        self._crow_url = crow_url

        # Embedding service (lazy initialized)
        self._embedding_service: EmbeddingService | None = None

        # Akosha and Crow use the shared MCP client; the others use HTTP clients
        self._akosha_client: CommonMCPClient | None = None
        self._crow_client: CommonMCPClient | None = None
        self._crackerjack_client: httpx.AsyncClient | None = None
        self._session_buddy_client: httpx.AsyncClient | None = None
        self._web_reader_client: httpx.AsyncClient | None = None

        self._compressor: TurboQuantCompressor | None = None
        self._initialized = False
        self._log = logger.bind(component="content_ingester")

    async def initialize(self) -> None:
        """Initialize the ingester and connect to MCP servers.

        Raises:
            RuntimeError: If initialization fails
        """
        if self._initialized:
            return

        self._log.info(
            "initializing_content_ingester",
            chunk_size=self._chunk_size,
            chunk_overlap=self._chunk_overlap,
            output_dir=str(self._output_dir),
        )

        try:
            # Initialize embedding service
            if self._embedding_service is None:
                # ``get_embedding_service`` is the singleton factory and
                # no longer accepts a provider argument — backend selection
                # happens inside ``EmbeddingService.initialize()`` via the
                # oneiric probe chain. ``self._embedding_provider`` is kept
                # on the instance for API compatibility but is unused.
                self._embedding_service = get_embedding_service()

            # Initialize TurboQuant compressor if requested
            if self._turboquant_bits is not None and self._compressor is None:
                self._compressor = TurboQuantCompressor(bits=self._turboquant_bits)
                if self._compressor.available:
                    self._log.info(
                        "turboquant_enabled",
                        bits=self._turboquant_bits,
                        ratio=self._compressor.compression_ratio,
                    )
                else:
                    self._log.warning(
                        "turboquant_unavailable",
                        hint="Install with: uv pip install turboquant-pro",
                    )

            # Create MCP/HTTP clients for MCP servers
            timeout = httpx.Timeout(30.0, connect=10.0)
            if self._akosha_client is None:
                self._akosha_client = CommonMCPClient(
                    base_url=self._akosha_url, timeout=30.0
                )
            if self._crow_client is None:
                self._crow_client = CommonMCPClient(
                    base_url=self._crow_url, timeout=30.0
                )
            if self._crackerjack_client is None:
                self._crackerjack_client = httpx.AsyncClient(
                    base_url=self._crackerjack_url, timeout=timeout
                )
            if self._session_buddy_client is None:
                self._session_buddy_client = httpx.AsyncClient(
                    base_url=self._session_buddy_url, timeout=timeout
                )
            if self._web_reader_client is None:
                self._web_reader_client = httpx.AsyncClient(
                    base_url=self._web_reader_url, timeout=timeout
                )

            self._initialized = True
            self._log.info("content_ingester_initialized")

        except Exception as e:  # Initialization wraps any backing-service failure into a RuntimeError so callers see a stable type
            self._log.error("initialization_failed", error=str(e))
            raise RuntimeError(f"Failed to initialize ContentIngester: {e}") from e

    async def close(self) -> None:
        """Close all connections."""
        if self._akosha_client:
            try:
                await self._akosha_client.aclose()
            except _AKOSHA_CLOSE_ERRORS as exc:
                # A failed MCP connect leaves the session half-entered, so
                # aclose raises CancelledError/AssertionError; close must not abort.
                self._log.warning("akosha_client_close_failed", error=str(exc))
        if self._crow_client:
            try:
                await self._crow_client.aclose()
            except _AKOSHA_CLOSE_ERRORS as exc:
                self._log.warning("crow_client_close_failed", error=str(exc))
        if self._crackerjack_client:
            await self._crackerjack_client.aclose()
        if self._session_buddy_client:
            await self._session_buddy_client.aclose()
        if self._web_reader_client:
            await self._web_reader_client.aclose()

        self._initialized = False
        self._log.info("content_ingester_closed")

    async def __aenter__(self) -> Self:
        """Async context manager entry."""
        await self.initialize()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        """Async context manager exit."""
        await self.close()

    def _make_tq_info(self, chunk_count: int) -> TurboQuantCompressionInfo | None:
        """Build TurboQuant compression stats for an ingestion result.

        Returns None when the compressor is absent or unavailable, so callers
        can unconditionally pass the return value to IngestionResult.
        """
        if not (self._compressor and self._compressor.available):
            return None
        try:
            savings = self._compressor.estimate_savings(chunk_count)
            return TurboQuantCompressionInfo(
                uncompressed_kb=savings["uncompressed_kb"],
                compressed_kb=savings["compressed_kb"],
                savings_kb=savings["savings_kb"],
                ratio=savings["ratio"],
                bits=self._compressor.bits,
            )
        except (ArithmeticError, KeyError, TypeError) as e:
            # Compression metrics are optional; ingestion proceeds without them.
            self._log.warning("turboquant_estimate_failed", error=str(e))
            return None

    @observe(span_name="content_ingester.detect_content_type")
    def _detect_content_type(self, source: str) -> ContentType:
        """Detect content type from source URL or file path.

        Args:
            source: URL or file path

        Returns:
            Detected content type
        """
        # Check if URL
        if source.startswith(("http://", "https://")):
            parsed = urllib.parse.urlparse(source)

            # Blog detection patterns
            blog_patterns = ["/blog/", "/post/", "/article/", "/news/", "/posts/"]
            if any(pattern in parsed.path.lower() for pattern in blog_patterns):
                return ContentType.BLOG

            return ContentType.WEBPAGE

        # File detection
        path = Path(source)
        suffix = path.suffix.lower()
        if suffix == ".pdf":
            return ContentType.PDF
        if suffix == ".epub":
            return ContentType.EPUB
        if suffix in [".md", ".markdown"]:
            return ContentType.MARKDOWN
        if suffix in [".txt", ".text"]:
            return ContentType.TEXT

        return ContentType.UNKNOWN

    @observe(span_name="content_ingester.chunk_text")
    def _chunk_text(self, text: str) -> list[str]:
        """Split text into overlapping chunks.

        Args:
            text: Text to chunk

        Returns:
            List of text chunks
        """
        if not text:
            return []

        chunks = []
        start = 0
        text_len = len(text)

        while start < text_len:
            end = start + self._chunk_size

            # Try to break at word boundary
            if end < text_len:
                # Find last space in chunk
                last_space = text.rfind(" ", start, end)
                if last_space != -1:
                    end = last_space + 1

            chunk = text[start:end].strip()
            if chunk:
                chunks.append(chunk)

            # Move start with overlap
            start = end - self._chunk_overlap

            # Ensure progress
            if start <= 0:
                start = end

        return chunks

    @staticmethod
    def _check_hostname_blocklist(hostname: str) -> None:
        hostname_lower = hostname.lower()
        for blocked in BLOCKED_HOSTNAMES:
            if hostname_lower == blocked or hostname_lower.endswith(f".{blocked}"):
                raise ValueError(f"Blocked hostname: {hostname}")

    # req: REQ-INGEST-001
    def _validate_url(self, url: str) -> None:
        """Validate URL for SSRF protection.

        The address policy is shared with the crow server's SSRF guard
        (``mahavishnu.mcp.crow.path_security``).

        Args:
            url: URL to validate

        Raises:
            ValueError: If URL is blocked, invalid, or fails DNS resolution
        """
        parsed = urllib.parse.urlparse(url)

        if parsed.scheme not in ("http", "https"):
            raise ValueError(
                f"Blocked scheme: {parsed.scheme}. Only http and https are allowed."
            )

        hostname = parsed.hostname
        if not hostname:
            raise ValueError("Invalid URL: no hostname")

        self._check_hostname_blocklist(hostname)
        # Accessing ``parsed.port`` validates it (raises ValueError when out
        # of range), preserving the previous guard's behaviour.
        _ = parsed.port
        try:
            resolve_public_addresses(url)
        except (PermissionError, TypeError) as exc:
            raise ValueError(f"Blocked IP range: {exc}") from exc

    async def _fetch_url_via_web_reader(self, url: str) -> dict[str, Any]:
        """Fetch content from URL using web_reader MCP server.

        Args:
            url: URL to fetch

        Returns:
            Dictionary with content and metadata

        Raises:
            RuntimeError: If fetch fails
            ValueError: If URL is blocked (SSRF protection)
        """
        # SSRF protection: validate URL before fetching
        self._validate_url(url)

        if not self._web_reader_client:
            raise RuntimeError("Ingester not initialized")

        try:
            response = await self._web_reader_client.post(
                "/",
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": "mcp__web_reader__webReader",
                        "arguments": {
                            "url": url,
                            "return_format": "markdown",
                            "retain_images": False,
                            "with_links_summary": True,
                        },
                    },
                },
            )

            if response.status_code != 200:
                raise RuntimeError(f"web_reader error: {response.status_code}")

            data = response.json()

            if "error" in data:
                raise RuntimeError(f"web_reader error: {data['error']}")

            # Extract content from response
            result = data.get("result", {})
            content_list = result if isinstance(result, list) else [result]

            if not content_list:
                raise RuntimeError("No content returned from web_reader")

            # Get first result
            first_result = content_list[0]

            # Extract text content
            text = first_result.get("text", "")
            metadata = first_result.get("metadata", {})

            # Extract title
            title = (
                metadata.get("title")
                or metadata.get("og:title")
                or metadata.get("twitter:title")
            )

            return {
                "text": text,
                "title": title,
                "url": url,
                "metadata": {
                    **metadata,
                    "fetcher": "web_reader",
                    "final_url": metadata.get("final_url", url),
                    "status_code": metadata.get("status_code"),
                    "content_type": metadata.get("content_type", ""),
                    "truncated": bool(metadata.get("truncated", False)),
                    "fallback_used": False,
                },
            }

        except Exception as e:  # URL fetch wraps any fetcher/parser failure into a RuntimeError so callers see a stable error type
            self._log.error("fetch_failed", url=url, error=str(e))
            raise RuntimeError(f"Failed to fetch URL {url}: {e}") from e

    async def _fetch_url_via_crow(self, url: str) -> dict[str, Any]:
        """Fetch content from URL using the Crow ``web_extract`` tool.

        Args:
            url: URL to fetch

        Returns:
            Dictionary with content and metadata

        Raises:
            RuntimeError: If the Crow client is not initialized or Crow
                returns an in-band error or empty content
        """
        if self._crow_client is None:
            raise RuntimeError("Crow client not initialized")

        result = await self._crow_client.call_tool(
            "web_extract",
            {"url": url, "max_length": self._max_fetch_chars},
            timeout=self._fetch_timeout,
        )
        payload = unwrap_call_tool_result(result)
        if not isinstance(payload, dict):
            raise RuntimeError(  # noqa: TRY004 — Crow payload contract is RuntimeError
                "crow web_extract error: unexpected payload"
            )
        if payload.get("error"):
            raise RuntimeError(f"crow web_extract error: {payload['error']}")

        content = payload.get("content") or ""
        if not content:
            raise RuntimeError("crow web_extract error: empty content")

        final_url = payload.get("final_url") or url
        return {
            "text": content,
            "title": payload.get("title"),
            "url": final_url,
            "metadata": {
                "fetcher": "crow",
                "final_url": final_url,
                "status_code": payload.get("status_code"),
                "content_type": payload.get("content_type", ""),
                "truncated": bool(payload.get("truncated", False)),
                "duration_ms": payload.get("duration_ms", 0),
                "fallback_used": False,
            },
        }

    # req: REQ-INGEST-003
    @observe(span_name="content_ingester.fetch_url")
    async def _fetch_url(self, url: str) -> dict[str, Any]:
        """Fetch content from URL, using Crow ``web_extract`` by default.

        With ``fetcher="crow"`` (the default) content is fetched through
        Crow's ``web_extract`` tool, falling back to the web_reader MCP
        server on Crow transport failures. URL validation failures and
        in-band Crow extraction errors do not fall back.

        Args:
            url: URL to fetch

        Returns:
            Dictionary with content and metadata

        Raises:
            RuntimeError: If fetch fails
            ValueError: If URL is blocked (SSRF protection)
        """
        # SSRF protection: validate URL before fetching
        self._validate_url(url)

        start = time.perf_counter()
        if self._fetcher == "crow":
            if self._crow_client is None:
                self._log.warning(
                    "fetch_backend_fallback",
                    url=url,
                    error="crow_client_not_initialized",
                )
                fetched = await self._fetch_url_via_web_reader(url)
                fetched["metadata"] = {
                    **fetched.get("metadata", {}),
                    "fallback_used": True,
                }
            else:
                try:
                    fetched = await self._fetch_url_via_crow(url)
                except _CROW_TRANSPORT_ERRORS as exc:
                    self._log.warning("fetch_backend_fallback", url=url, error=str(exc))
                    fetched = await self._fetch_url_via_web_reader(url)
                    fetched["metadata"] = {
                        **fetched.get("metadata", {}),
                        "fallback_used": True,
                    }
        else:
            fetched = await self._fetch_url_via_web_reader(url)

        metadata = fetched.get("metadata", {})
        self._log.info(
            "fetch_url",
            url=url,
            fetcher=metadata.get("fetcher"),
            final_url=metadata.get("final_url", fetched.get("url", url)),
            truncated=metadata.get("truncated", False),
            elapsed_ms=int((time.perf_counter() - start) * 1000),
        )
        return fetched

    @observe(span_name="content_ingester.generate_embeddings")
    async def _generate_embeddings(self, texts: list[str]) -> list[list[float]]:
        """Generate embeddings for texts.

        Args:
            texts: List of text strings

        Returns:
            List of embedding vectors
        """
        if not self._embedding_service:
            raise RuntimeError("Ingester not initialized")

        result = await self._embedding_service.embed(texts)
        return result.embeddings

    @observe(span_name="content_ingester.store_in_akosha")
    async def _store_in_akosha(
        self,
        content: str,
        metadata: dict[str, Any],
    ) -> bool:
        """Store content in Akosha knowledge graph.

        Args:
            content: Text content to store
            metadata: Metadata dictionary

        Returns:
            True if Akosha reports ``status == "stored"``.

        Akosha rows are stored with ``source="mahavishnu"`` (the
        ``system_id`` used by ``akosha_search_all_systems``); the original
        URL or file path is kept as ``original_id``.
        """
        if not self._akosha_client:
            return False

        try:
            # Generate embedding
            embeddings = await self._generate_embeddings([content])
            embedding = embeddings[0] if embeddings else []

            # Store memory with embedding
            original_source = str(metadata.get("source", ""))
            memory_id = (
                "content_"
                + hashlib.sha256(f"{original_source}:{content}".encode()).hexdigest()[
                    :24
                ]
            )
            akosha_metadata = dict(metadata)
            akosha_metadata["source"] = "mahavishnu"
            if original_source:
                akosha_metadata.setdefault("original_id", original_source)
            try:
                result = await self._akosha_client.call_tool(
                    "akosha_store_memory",
                    {
                        "memory_id": memory_id,
                        "text": content,
                        "embedding": embedding,
                        "metadata": akosha_metadata,
                    },
                )
                payload = unwrap_call_tool_result(result)
            except asyncio.CancelledError as exc:
                # CommonMCPClient's anyio task group raises CancelledError
                # while unwinding a failed connection (unreachable Akosha).
                # Named explicitly (merge_review_dispatcher precedent): the
                # boundary treats it as an outage so storage degrades to
                # False; genuine cancellation during embedding still propagates.
                self._log.warning("akosha_store_failed", error=str(exc))
                return False
            if not isinstance(payload, dict) or payload.get("status") != "stored":
                self._log.warning(
                    "akosha_store_failed",
                    status=payload.get("status") if isinstance(payload, dict) else None,
                    error=payload.get("error")
                    if isinstance(payload, dict)
                    else payload,
                )
                return False
            return True

        except (
            MCPError,
            MCPServerError,
            httpx.HTTPError,
            OSError,
            RuntimeError,
            ValueError,
            KeyError,
            ExceptionGroup,
        ) as e:
            self._log.warning("akosha_store_failed", error=str(e))
            return False

    @observe(span_name="content_ingester.index_in_crackerjack")
    async def _index_in_crackerjack(self, file_path: str) -> bool:
        """Index file in Crackerjack for semantic search.

        Args:
            file_path: Path to file to index

        Returns:
            True if successful
        """
        if not self._crackerjack_client:
            return False

        try:
            response = await self._crackerjack_client.post(
                "/",
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": "mcp__crackerjack__crackerjack_index_file_semantic",
                        "arguments": {"file_path": file_path},
                    },
                },
            )

            result = response.json()

            if "error" in result:
                self._log.warning("crackerjack_index_error", error=result["error"])
                return False

            return response.status_code == 200

        except (httpx.HTTPError, OSError, ValueError, KeyError, RuntimeError) as e:
            self._log.warning("crackerjack_index_failed", error=str(e))
            return False

    @observe(span_name="content_ingester.track_in_session_buddy")
    async def _track_in_session_buddy(
        self,
        source: str,
        content_type: ContentType,
        title: str | None = None,
    ) -> bool:
        """Track ingestion in Session-Buddy.

        Args:
            source: Source URL or file path
            content_type: Type of content
            title: Content title

        Returns:
            True if successful
        """
        if not self._session_buddy_client:
            return False

        try:
            response = await self._session_buddy_client.post(
                "/",
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": "mcp__session-buddy__session_buddy_store_reflection",
                        "arguments": {
                            "content": f"Ingested {content_type.value}: {title or source}",
                            "category": "content-ingestion",
                            "tags": [content_type.value, "ingested"],
                        },
                    },
                },
            )

            return response.status_code == 200

        except (httpx.HTTPError, OSError, ValueError, KeyError) as e:
            self._log.warning("session_buddy_track_failed", error=str(e))
            return False

    def _score_quality(self, text: str, content_id: str) -> dict[str, Any] | None:
        """Score the content and report what the scorer measured.

        Quality scoring is an observation, not a gate. The report travels
        with the content so an operator can see what was ingested, and
        nothing is rejected on the strength of it: the weights behind
        the overall score are calibrated against a corpus of ten
        labelled samples, which is a direction and not a calibration.

        Scoring is best-effort. ``score_relevance`` raises when
        ``textblob`` is absent, and textblob lives in an optional
        dependency group, so a deployment without that group must still
        ingest.

        Args:
            text: The content to score.
            content_id: An identifier for the content, used in the report.

        Returns:
            The report, or ``None`` when it could not be produced.
        """
        try:
            report = self._quality_scorer.score(text, content_id=content_id)
        except (RuntimeError, ValueError, LookupError) as exc:
            # RuntimeError: textblob absent; LookupError: textblob corpus missing.
            # A scoring failure must not stop ingestion.
            self._log.warning("quality_scoring_unavailable", error=str(exc))
            return None

        quality = {
            "score": report.score,
            "metrics": {metric.name: metric.score for metric in report.metrics},
            "issues": list(report.issues),
            "suggestions": list(report.suggestions),
        }
        self._log.info(
            "content_scored",
            content_id=content_id,
            score=report.score,
            relevance=quality["metrics"].get("relevance"),
        )
        return quality

    @observe(span_name="content_ingester.ingest_url")
    async def ingest_url(self, url: str) -> IngestionResult:
        """Ingest content from a URL.

        Args:
            url: URL to ingest

        Returns:
            IngestionResult with details

        Example:
            >>> result = await ingester.ingest_url("https://blog.example.com/post")
            >>> print(result.success)
        """
        if not self._initialized:
            await self.initialize()

        content_type = self._detect_content_type(url)

        self._log.info(
            "ingesting_url",
            url=url,
            content_type=content_type.value,
        )

        try:
            # Fetch content
            fetched = await self._fetch_url(url)
            text = fetched["text"]
            title = fetched.get("title")
            metadata = fetched.get("metadata", {})

            if not text:
                return IngestionResult(
                    success=False,
                    content_type=content_type,
                    source=url,
                    error="No content extracted",
                )

            # Chunk content
            chunks = self._chunk_text(text)

            # Generate embeddings for chunks
            embeddings = await self._generate_embeddings(chunks)

            tq_info = self._make_tq_info(len(embeddings)) if embeddings else None

            # Score the content. The report is recorded, not enforced.
            quality = self._score_quality(text, content_id=url)

            # Save to file
            safe_title = "".join(
                c if c.isalnum() or c in (" ", "-", "_") else "_"
                for c in (title or "untitled")
            )
            output_path = self._output_dir / f"{safe_title[:100]}.md"
            output_path.write_text(text, encoding="utf-8")

            # Store in Akosha (full content)
            stored_in_akosha = await self._store_in_akosha(
                content=text,
                metadata={
                    "source": url,
                    "title": title,
                    "content_type": content_type.value,
                    "chunk_count": len(chunks),
                    "quality": quality,
                    "ingested_at": datetime.now(UTC).isoformat(),
                },
            )

            # Index in Crackerjack
            indexed_in_crackerjack = await self._index_in_crackerjack(str(output_path))

            # Track in Session-Buddy
            await self._track_in_session_buddy(url, content_type, title)

            result = IngestionResult(
                success=True,
                content_type=content_type,
                source=url,
                title=title,
                chunk_count=len(chunks),
                embedding_dimension=len(embeddings[0]) if embeddings else 0,
                stored_in_akosha=stored_in_akosha,
                indexed_in_crackerjack=indexed_in_crackerjack,
                metadata={
                    "output_path": str(output_path),
                    "word_count": len(text.split()),
                    "char_count": len(text),
                    "quality": quality,
                    **metadata,
                },
                turboquant_compression=tq_info,
            )

            self._log.info(
                "ingestion_complete",
                url=url,
                title=title,
                chunk_count=len(chunks),
                akosha=stored_in_akosha,
                crackerjack=indexed_in_crackerjack,
            )

            return result

        except (
            EmbeddingServiceError,
            RuntimeError,
            ValueError,
            OSError,
        ) as e:
            # Fetch/SSRF/embedding/output-write failures become a failed result.
            self._log.error("ingestion_failed", url=url, error=str(e))
            return IngestionResult(
                success=False,
                content_type=content_type,
                source=url,
                error=str(e),
            )

    @observe(span_name="content_ingester.ingest_file")
    async def ingest_file(self, file_path: str | Path) -> IngestionResult:
        """Ingest content from a local file.

        Args:
            file_path: Path to file

        Returns:
            IngestionResult with details

        Example:
            >>> result = await ingester.ingest_file("document.pdf")
        """
        if not self._initialized:
            await self.initialize()

        file_path = Path(file_path)
        content_type = self._detect_content_type(str(file_path))

        self._log.info(
            "ingesting_file",
            file_path=str(file_path),
            content_type=content_type.value,
        )

        parse_meta: dict[str, Any] = {}

        try:
            # Read file based on type
            if content_type == ContentType.PDF:
                text = await self._read_pdf(file_path, parse_meta)
            elif content_type == ContentType.EPUB:
                text = await self._read_epub(file_path)
            elif content_type in (ContentType.MARKDOWN, ContentType.TEXT):
                text = file_path.read_text(encoding="utf-8")
            else:
                # Try reading as text
                text = file_path.read_text(encoding="utf-8")

            if not text:
                return IngestionResult(
                    success=False,
                    content_type=content_type,
                    source=str(file_path),
                    error="No content extracted",
                )

            # Extract title from filename
            title = file_path.stem

            # Chunk content
            chunks = self._chunk_text(text)

            # Generate embeddings
            embeddings = await self._generate_embeddings(chunks)

            tq_info_file = self._make_tq_info(len(embeddings)) if embeddings else None

            # Score the content. The report is recorded, not enforced.
            quality = self._score_quality(text, content_id=str(file_path))

            # Store in Akosha
            stored_in_akosha = await self._store_in_akosha(
                content=text,
                metadata={
                    "source": str(file_path),
                    "title": title,
                    "content_type": content_type.value,
                    "chunk_count": len(chunks),
                    "quality": quality,
                    "ingested_at": datetime.now(UTC).isoformat(),
                    **parse_meta,
                },
            )

            # Index in Crackerjack
            indexed_in_crackerjack = await self._index_in_crackerjack(str(file_path))

            # Track in Session-Buddy
            await self._track_in_session_buddy(str(file_path), content_type, title)

            result = IngestionResult(
                success=True,
                content_type=content_type,
                source=str(file_path),
                title=title,
                chunk_count=len(chunks),
                embedding_dimension=len(embeddings[0]) if embeddings else 0,
                stored_in_akosha=stored_in_akosha,
                indexed_in_crackerjack=indexed_in_crackerjack,
                metadata={
                    "word_count": len(text.split()),
                    "char_count": len(text),
                    "quality": quality,
                    **parse_meta,
                },
                turboquant_compression=tq_info_file,
            )

            self._log.info(
                "file_ingestion_complete",
                file_path=str(file_path),
                chunk_count=len(chunks),
                akosha=stored_in_akosha,
                crackerjack=indexed_in_crackerjack,
            )

            return result

        except (
            EmbeddingServiceError,
            RuntimeError,
            ValueError,
            OSError,
            KeyError,
            *_document_parser_errors(),
        ) as e:
            # Read/parse/embedding failures become a failed result.
            self._log.error(
                "file_ingestion_failed", file_path=str(file_path), error=str(e)
            )
            return IngestionResult(
                success=False,
                content_type=content_type,
                source=str(file_path),
                error=str(e),
            )

    # req: REQ-INGEST-004
    async def _read_pdf(
        self, file_path: Path, meta: dict[str, Any] | None = None
    ) -> str:
        """Extract text from PDF file.

        Uses LiteParse (Markdown output) when it is installed and the parser
        is ``"auto"`` or ``"liteparse"``; in ``"auto"`` mode a missing install
        or a LiteParse parse error falls back to pypdf. OCR is off by default
        and untrusted input is capped by ``max_pdf_bytes``, ``pdf_max_pages``
        and ``pdf_parse_timeout``.

        Args:
            file_path: Path to PDF file
            meta: Optional out-dict populated with parser metadata
                (``pdf_parser``, plus ``page_count``, ``page_errors`` and
                ``parse_seconds`` for LiteParse)

        Returns:
            Extracted text

        Raises:
            ValueError: If the file exceeds ``max_pdf_bytes``
            RuntimeError: If the selected parser is not installed
        """
        if file_path.exists():
            size = file_path.stat().st_size
            if size > self._max_pdf_bytes:
                raise ValueError(
                    f"PDF file size {size} exceeds max_pdf_bytes={self._max_pdf_bytes}"
                )

        if self._pdf_parser in ("auto", "liteparse"):
            try:
                import liteparse
            except ImportError:
                if self._pdf_parser == "liteparse":
                    raise RuntimeError(
                        "liteparse not installed. "
                        "Install with: uv pip install liteparse"
                    ) from None
                self._log.warning(
                    "pdf_parser_fallback",
                    path=str(file_path),
                    reason="liteparse_not_installed",
                    to="pypdf",
                )
            else:
                try:
                    (
                        text,
                        page_count,
                        page_errors,
                        parse_seconds,
                    ) = await asyncio.to_thread(
                        _parse_pdf_with_liteparse,
                        file_path,
                        ocr_enabled=self._pdf_ocr_enabled,
                        max_pages=self._pdf_max_pages,
                        parse_timeout=self._pdf_parse_timeout,
                    )
                except (liteparse.ParseError, liteparse.ParseTimeoutError) as exc:
                    if self._pdf_parser == "liteparse":
                        raise
                    self._log.warning(
                        "pdf_parser_fallback",
                        path=str(file_path),
                        reason=str(exc),
                        to="pypdf",
                    )
                else:
                    if meta is not None:
                        meta.update(
                            {
                                "pdf_parser": "liteparse",
                                "page_count": page_count,
                                "page_errors": page_errors,
                                "parse_seconds": parse_seconds,
                            }
                        )
                    return text

        try:
            text = await asyncio.to_thread(_read_pdf_with_pypdf, file_path)
        except ImportError:
            raise RuntimeError(
                "pypdf not installed. Install with: uv pip install pypdf"
            ) from None
        if meta is not None:
            meta["pdf_parser"] = "pypdf"
        return text

    async def _read_epub(self, file_path: Path) -> str:
        """Extract text from EPUB file.

        Args:
            file_path: Path to EPUB file

        Returns:
            Extracted text
        """
        try:
            from ebooklib import ITEM_DOCUMENT, epub

            book = epub.read_epub(str(file_path))
            chapters = []

            for item in book.get_items():
                if item.get_type() == ITEM_DOCUMENT:
                    raw_content = item.get_content()
                    # Extract text from HTML (simplified)
                    import re

                    # ``get_content()`` yields bytes for some item types and
                    # str for others. Calling ``.decode()`` on a str raises
                    # AttributeError, so narrow before decoding.
                    text_source = (
                        raw_content.decode("utf-8")
                        if isinstance(raw_content, bytes)
                        else raw_content
                    )
                    text = re.sub(r"<[^>]+>", "", text_source)
                    chapters.append(text)

            return "\n\n".join(chapters)

        except ImportError:
            raise RuntimeError(
                "ebooklib not installed. Install with: uv pip install ebooklib"
            ) from None

    def get_quality_drift(
        self,
        baseline_mean: float | None = None,
        baseline_variance: float | None = None,
    ) -> dict[str, Any]:
        """The quality drift across the documents this ingester scored.

        The ingester holds one scorer for its whole run, so the scorer's
        history covers every document it ingested. With a baseline, the
        drift is measured against it; without one, the raw statistics
        are returned.

        Args:
            baseline_mean: The mean score the corpus is expected to
                average. None means there is no baseline to measure
                against.
            baseline_variance: The variance the corpus is expected to
                have. None means the variance is not checked.

        Returns:
            The drift statistics, or the drift verdict against a
            baseline.
        """
        if baseline_mean is None:
            return self._quality_scorer.get_drift_stats()
        return self._quality_scorer.check_drift(baseline_mean, baseline_variance or 0.0)

    @observe(span_name="content_ingester.batch_ingest")
    async def batch_ingest_urls(self, urls: list[str]) -> list[IngestionResult]:
        """Ingest multiple URLs in parallel.

        Args:
            urls: List of URLs to ingest

        Returns:
            List of IngestionResults

        Example:
            >>> urls = ["https://blog1.com", "https://blog2.com"]
            >>> results = await ingester.batch_ingest_urls(urls)
            >>> print([r.success for r in results])
        """
        if not self._initialized:
            await self.initialize()

        self._log.info("batch_ingest_start", count=len(urls))

        tasks = [self.ingest_url(url) for url in urls]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        # Convert exceptions to failed results
        final_results = []
        for url, result in zip(urls, results, strict=False):
            if isinstance(result, Exception):
                final_results.append(
                    IngestionResult(
                        success=False,
                        content_type=ContentType.UNKNOWN,
                        source=url,
                        error=str(result),
                    )
                )
            else:
                final_results.append(cast("IngestionResult", result))

        success_count = sum(1 for r in final_results if r.success)
        self._log.info("batch_ingest_complete", success=success_count, total=len(urls))

        # The scorer saw every document this batch ingested, so the
        # batch can say how the quality of what it brought in moved.
        drift = self.get_quality_drift()
        self._log.info(
            "batch_ingest_quality_drift",
            documents=drift.get("count", 0),
            mean=drift.get("mean", 0.0),
        )

        return final_results


@lru_cache(maxsize=512)
def create_content_ingester(
    embedding_provider: EmbeddingProvider | None = None,
    chunk_size: int = 1000,
    chunk_overlap: int = 200,
    turboquant_bits: int | None = None,
    output_dir: str | Path = "ingested",
    fetcher: Literal["crow", "web_reader"] = "crow",
    crow_url: str = "http://localhost:8693/mcp",
    max_fetch_chars: int = 2_000_000,
    fetch_timeout: float = 60.0,
    pdf_parser: Literal["auto", "pypdf", "liteparse"] = "auto",
    pdf_ocr_enabled: bool = False,
    max_pdf_bytes: int = 50 * 1024 * 1024,
    pdf_max_pages: int = 500,
    pdf_parse_timeout: float = 120.0,
) -> ContentIngester:
    """Create or get cached content ingester instance.

    Args:
        embedding_provider: Preferred embedding provider
        chunk_size: Maximum characters per chunk
        chunk_overlap: Character overlap between chunks
        turboquant_bits: Enable TurboQuant compression (3 or 4). None disables.
        output_dir: Directory to save ingested content
        fetcher: Web fetch backend: ``"crow"`` (Crow web_extract, default) or
            ``"web_reader"``
        crow_url: Crow MCP server URL (used when fetcher is ``"crow"``)
        max_fetch_chars: Maximum characters requested from Crow web_extract
        fetch_timeout: Timeout in seconds for a Crow web_extract call
        pdf_parser: PDF parser: ``"auto"`` (LiteParse if installed, else pypdf),
            ``"pypdf"``, or ``"liteparse"``
        pdf_ocr_enabled: Enable OCR while parsing PDFs (slower; default off)
        max_pdf_bytes: Maximum PDF file size in bytes
        pdf_max_pages: Maximum PDF pages parsed
        pdf_parse_timeout: Timeout in seconds for a PDF parse

    Returns:
        ContentIngester instance (cached)

    Example:
        >>> ingester = create_content_ingester(turboquant_bits=4)
        >>> await ingester.initialize()
        >>> result = await ingester.ingest_url("https://example.com")
        >>> print(result.turboquant_compression)
    """
    return ContentIngester(
        embedding_provider=embedding_provider,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        output_dir=output_dir,
        turboquant_bits=turboquant_bits,
        fetcher=fetcher,
        crow_url=crow_url,
        max_fetch_chars=max_fetch_chars,
        fetch_timeout=fetch_timeout,
        pdf_parser=pdf_parser,
        pdf_ocr_enabled=pdf_ocr_enabled,
        max_pdf_bytes=max_pdf_bytes,
        pdf_max_pages=pdf_max_pages,
        pdf_parse_timeout=pdf_parse_timeout,
    )
