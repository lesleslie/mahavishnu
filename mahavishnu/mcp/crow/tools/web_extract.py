"""Web extract tools for the Bodai crow HTTP MCP server.

Extraction pipeline (Plan 1 Tasks 7-9 escalation):

1. **Primary**: ``trafilatura.extract()`` — F1=0.937 readability extractor
   that drops navigation/footer/aside/script/style and returns the main
   article body.
2. **CSS-selector fallback**: ``selectolax.lexbor.LexborHTMLParser`` with a CSS
   selector — 30x faster than bs4. Used when trafilatura returns empty
   (e.g. minimal pages, single-section docs).
3. **Near-duplicate detection**: ``rapidfuzz.process.extract`` over the
   extracted paragraphs to flag duplicates (C++-backed, ~40x faster
   than pure-Python difflib).

The previous stdlib ``html.parser.HTMLParser`` fallback remains as a
last-resort path so the function never raises on pathological HTML — it
returns a stripped raw string instead.

``web_extract(url, settings, max_length)`` — fetch and return the
article's text content along with its ``title`` and ``final_url``. Follows
redirects manually (the shared client is ``follow_redirects=False``),
calling ``validate_url`` on every hop so an open redirect or DNS rebind
cannot land on a private address. Returns ``title: None`` for non-HTML.

``web_extract_batch(urls, settings, max_length)`` — bounded-concurrency
fan-out, per-URL failure capture in-band; delegates each URL to
``web_extract`` so it inherits the same redirect validation.
"""

from __future__ import annotations

import asyncio
from html.parser import HTMLParser
import re
from typing import TYPE_CHECKING, Any, TypedDict
from urllib.parse import urljoin

import httpx2
from rapidfuzz import fuzz, process
from selectolax.lexbor import (
    LexborHTMLParser as _SelectolaxParser,
)
from selectolax.lexbor import (
    SelectolaxError,
)

from mahavishnu.mcp.crow.client import get_http_client
from mahavishnu.mcp.crow.path_security import validate_url

if TYPE_CHECKING:
    from fastmcp import FastMCP
    from mcp_common.profiles.standard import StandardServer

    from mahavishnu.mcp.crow.settings import CrowSettings


class ExtractResult(TypedDict):
    url: str
    final_url: str
    title: str | None
    content: str
    truncated: bool
    content_type: str
    status_code: int | None
    error: str | None
    duration_ms: int


_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


# Tags whose contents should be dropped entirely (script/style).
_DROP_TAGS = frozenset({"script", "style", "noscript"})
# Block tags whose presence typically surrounds "main content".
_BLOCK_TAGS = frozenset(
    {"p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "br", "article", "section"}
)
# Tags that mark regions we want to exclude from extraction.
_SKIP_REGIONS = frozenset({"nav", "aside", "footer", "header", "form", "button"})

_WS_RE = re.compile(r"[ \t\f\v]+")
_NL_RE = re.compile(r"\n{2,}")


#: What constructing the selectolax parser can raise: a malformed or
#: oversized document (``SelectolaxError``/``ValueError``), a non-str/bytes
#: input (``TypeError``), or an internal NULL document (``RuntimeError``).
_SELECTOLAX_ERRORS: tuple[type[Exception], ...] = (
    SelectolaxError,
    TypeError,
    ValueError,
    RuntimeError,
)

#: What the stdlib ``HTMLParser`` fallback can raise on pathological HTML:
#: its own internal invariant assertions (``AssertionError``) and a
#: non-string input (``TypeError``).
_HTML_PARSER_ERRORS: tuple[type[Exception], ...] = (AssertionError, TypeError)

#: What the HTTP fetch can raise: any transport, status or decode failure
#: (``httpx2.HTTPError``), a malformed URL (``httpx2.InvalidURL``), raw
#: socket I/O (``OSError``), or a closed client / stream protocol failure
#: (``RuntimeError``; ``httpx2.StreamError`` is a ``RuntimeError``).
_FETCH_ERRORS: tuple[type[Exception], ...] = (
    httpx2.HTTPError,
    httpx2.InvalidURL,
    OSError,
    RuntimeError,
)


def _trafilatura_extract(html: str) -> str:
    """Primary extraction via trafilatura. Returns visible article text
    or an empty string if trafilatura finds no main content.
    """
    extracted = trafilatura_extract_lib(html, output_format="markdown")
    return extracted or ""


def _selectolax_extract(html: str, selector: str) -> str:
    """CSS-selector extraction via selectolax. Returns concatenated text
    of all elements matching ``selector`` (one chunk per element, joined
    by newlines). Returns an empty string when nothing matches.
    """
    try:
        tree = _SelectolaxParser(html)
    except _SELECTOLAX_ERRORS:  # parser rejected the HTML
        return ""
    matches = tree.css(selector)
    if not matches:
        return ""
    chunks = [m.text(separator=" ", strip=True) for m in matches]
    return "\n\n".join(chunk for chunk in chunks if chunk)


def _find_near_duplicates(
    paragraphs: list[str], threshold: float = 85.0
) -> list[tuple[int, int]]:
    """Find near-duplicate paragraph pairs using rapidfuzz.

    For each paragraph, compare against all others via ``fuzz.ratio``;
    emit a pair ``(i, j)`` when score >= threshold. O(n^2) but n is
    usually small (article paragraphs); rapidfuzz makes the inner loop
    cheap.

    Returns a list of index pairs (sorted ascending). Duplicates of the
    same paragraph are returned only once.
    """
    seen: set[tuple[int, int]] = set()
    for i, query in enumerate(paragraphs):
        # extract returns list of (match_text, score, index) tuples
        results = process.extract(
            query,
            paragraphs,
            scorer=fuzz.ratio,
            score_cutoff=threshold,
            limit=None,
        )
        for _match_text, score, j in results:
            if j <= i:
                continue  # dedupe pairs (avoid (1,0) and (0,1))
            if j == i:
                continue  # ignore self-match
            if score >= threshold:
                seen.add((i, j))
    return sorted(seen)


class _ArticleExtractor(HTMLParser):
    """Last-resort stdlib fallback. Used only when both trafilatura and
    selectolax return empty — kept to guarantee a non-None string
    response on pathological HTML.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._chunks: list[str] = []
        self._skip_depth = 0
        self._drop_depth = 0
        self._skip_region_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        ltag = tag.lower()
        if ltag in _DROP_TAGS:
            self._drop_depth += 1
            return
        if ltag in _SKIP_REGIONS:
            self._skip_region_depth += 1
            return
        if ltag in _BLOCK_TAGS:
            self._chunks.append("\n")
            return

    def handle_endtag(self, tag: str) -> None:
        ltag = tag.lower()
        if ltag in _DROP_TAGS:
            self._drop_depth = max(0, self._drop_depth - 1)
            return
        if ltag in _SKIP_REGIONS:
            self._skip_region_depth = max(0, self._skip_region_depth - 1)
            return
        if ltag in _BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._drop_depth or self._skip_region_depth:
            return
        self._chunks.append(data)


def _stdlib_fallback(html: str) -> str:
    parser = _ArticleExtractor()
    try:
        parser.feed(html)
        parser.close()
    except _HTML_PARSER_ERRORS:  # fall back to stripped raw HTML
        return re.sub(r"<[^>]+>", "", html)
    text = "".join(parser._chunks)
    text = _WS_RE.sub(" ", text)
    text = _NL_RE.sub("\n\n", text)
    return text.strip()


def _extract_title(html: str) -> str | None:
    """Extract a page title: ``<title>``, then ``og:title``, then ``<h1>``.

    Returns ``None`` when the document has none of these or the parser
    rejects the HTML.
    """
    try:
        tree = _SelectolaxParser(html)
        title_node = tree.css_first("title")
        if title_node is not None:
            text = (title_node.text(strip=True) or "").strip()
            if text:
                return text
        og_node = tree.css_first('meta[property="og:title"]')
        if og_node is not None:
            content = og_node.attributes.get("content")
            if content and content.strip():
                return content.strip()
        h1_node = tree.css_first("h1")
        if h1_node is not None:
            text = (h1_node.text(strip=True) or "").strip()
            if text:
                return text
    except _SELECTOLAX_ERRORS:  # parser rejected the HTML
        return None
    return None


def _extract_page(html: str, content_type: str) -> tuple[str, str | None]:
    """Extract article text and (for HTML only) the page title."""
    title = _extract_title(html) if "html" in content_type.lower() else None
    return _extract_article(html), title


def _extract_article(html: str) -> str:
    """3-tier extraction: selectolax (article) -> trafilatura -> stdlib.

    The pipeline prefers a focused structural selector (``article`` /
    ``main``) when one exists in the document, because that produces
    cleaner output on small/minimal pages where trafilatura's heuristic
    cannot distinguish article content from nav/footer. Trafilatura
    handles the long-form / unknown-structure case. Stdlib fallback
    guarantees a non-empty string on pathological HTML.
    """
    # Tier 1: structural selectors - tightest fit on documents with
    # explicit article/main containers.
    for selector in ("article", "main", '[role="main"]'):
        text = _selectolax_extract(html, selector)
        if text:
            return text
    # Tier 2: trafilatura readability extractor - long-form docs and
    # unknown structures.
    text = _trafilatura_extract(html)
    if text:
        return text
    # Tier 3: paragraph-level selector - covers prose without article tags.
    text = _selectolax_extract(html, "p")
    if text:
        return text
    return _stdlib_fallback(html)


# Lazy import so the module loads even when trafilatura is missing
# during a partial install (e.g. dependency resolution failure).
def _ensure_trafilatura() -> None:
    """Raise ImportError with a clear message if trafilatura is missing."""
    import importlib.util

    if importlib.util.find_spec("trafilatura") is None:
        raise ImportError(
            "trafilatura is required for web_extract; install with "
            "`uv pip install 'trafilatura~=2.1'`"
        )


# Module-level alias to keep test imports stable. Mirrors the subset of
# trafilatura.extract() we actually use; only ``output_format`` is forwarded.
def trafilatura_extract_lib(html: str, output_format: str = "txt") -> str | None:
    _ensure_trafilatura()
    import trafilatura as _t

    return _t.extract(html, output_format=output_format)


# req: REQ-INGEST-002
async def web_extract(
    url: str,
    settings: CrowSettings,
    max_length: int = 5000,
) -> ExtractResult:
    """Fetch ``url`` and return its article text, title and ``final_url``.

    Raises ``ValueError`` / ``PermissionError`` from ``validate_url``
    before any HTTP call and on every redirect hop, and ``RuntimeError``
    when the redirect chain exceeds ``settings.max_redirect_hops``.
    """
    import time

    validate_url(url)
    client = get_http_client()
    t0 = time.perf_counter()
    current_url = url
    hops = 0
    while True:
        try:
            resp = await client.get(current_url, headers={"Accept": "text/html,*/*"})
        except _FETCH_ERRORS as exc:  # surfaced as a structured ExtractResult
            return ExtractResult(
                url=url,
                final_url=current_url,
                title=None,
                content="",
                truncated=False,
                content_type="",
                status_code=None,
                error=str(exc),
                duration_ms=int((time.perf_counter() - t0) * 1000),
            )
        if resp.status_code not in _REDIRECT_STATUSES:
            break
        location = resp.headers.get("location", "")
        if not location:
            break
        if hops >= settings.max_redirect_hops:
            raise RuntimeError(
                f"redirect chain exceeded max_redirect_hops={settings.max_redirect_hops}"
            )
        current_url = urljoin(current_url, location)
        # CRITICAL: re-validate every hop, outside the except block above so
        # SSRF blocks propagate instead of becoming an in-band error.
        validate_url(current_url)
        hops += 1
    elapsed = int((time.perf_counter() - t0) * 1000)
    content_type = resp.headers.get("content-type", "")
    if resp.status_code >= 400:
        return ExtractResult(
            url=url,
            final_url=current_url,
            title=None,
            content="",
            truncated=False,
            content_type=content_type,
            status_code=resp.status_code,
            error=f"HTTP {resp.status_code}",
            duration_ms=elapsed,
        )
    body, title = await asyncio.to_thread(_extract_page, resp.text, content_type)
    truncated = len(body) > max_length
    chunk = body[:max_length]
    return ExtractResult(
        url=url,
        final_url=current_url,
        title=title,
        content=chunk,
        truncated=truncated,
        content_type=content_type,
        status_code=resp.status_code,
        error=None,
        duration_ms=elapsed,
    )


async def web_extract_batch(
    urls: list[str],
    settings: CrowSettings,
    max_length: int = 5000,
    max_concurrent: int | None = None,
) -> list[ExtractResult]:
    """Fetch and extract multiple URLs concurrently."""
    concurrency = (
        max_concurrent
        if max_concurrent is not None
        else settings.max_concurrent_fetches
    )
    sem = asyncio.Semaphore(concurrency)

    async def extract_one(u: str) -> ExtractResult:
        async with sem:
            return await web_extract(u, settings, max_length)

    return list(await asyncio.gather(*(extract_one(u) for u in urls)))


def _tool_decorator(server: FastMCP | StandardServer) -> Any:
    """Return the tool decorator appropriate for this server."""
    fastmcp = getattr(server, "fastmcp", None)
    if fastmcp is not None:
        return fastmcp.tool
    return server.tool


def register(server: FastMCP | StandardServer, settings: CrowSettings) -> None:
    """Register web_extract and web_extract_batch on ``server``."""
    deco = _tool_decorator(server)

    @deco()
    async def web_extract(url: str, max_length: int = 5000) -> ExtractResult:
        """(HTTP, for pool workers and CLI) - Fetch and extract article."""
        return await _web_extract_impl(url, settings, max_length)

    @deco()
    async def web_extract_batch(
        urls: list[str],
        max_length: int = 5000,
        max_concurrent: int | None = None,
    ) -> list[ExtractResult]:
        """(HTTP, for pool workers and CLI) - Bounded-concurrent extract."""
        return await _web_extract_batch_impl(urls, settings, max_length, max_concurrent)


_web_extract_impl = web_extract
_web_extract_batch_impl = web_extract_batch


__all__ = [
    "ExtractResult",
    "_extract_article",
    "_extract_title",
    "_find_near_duplicates",
    "_selectolax_extract",
    "_trafilatura_extract",
    "register",
    "web_extract",
    "web_extract_batch",
]
