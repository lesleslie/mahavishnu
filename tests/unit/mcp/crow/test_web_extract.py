"""Tests for mahavishnu.mcp.crow.tools.web_extract.

ESCALATION: trafilatura is not in the dep tree. This implementation
uses a stdlib HTMLParser-based extractor that strips tags and returns
text. The function signature mirrors what a trafilatura-backed version
would expose so it can be swapped in once trafilatura is added.

The test suite focuses on:
- Happy path (HTML → text)
- SSRF guard (reuses validate_url — same security invariants)
- Extraction quality (text stripped of tags, whitespace collapsed)
- Max-length truncation
- Failure isolation (network errors return structured error, not raise)

Migrated from respx to httpx2.MockTransport via ``tests.unit.mcp.crow._http_mock``.
"""

from __future__ import annotations

import socket as _socket

import httpx2 as httpx
import pytest

from mahavishnu.mcp.crow.tools.web_extract import web_extract, web_extract_batch
from tests.unit.mcp.crow._http_mock import _mock_http_client
from tests.unit.mcp.crow.conftest import mock_settings

_TARGET = "mahavishnu.mcp.crow.tools.web_extract"

pytestmark = pytest.mark.req(["REQ-INGEST-002", "REQ-INGEST-005"])


# ---- happy path -------------------------------------------------------------


@pytest.mark.unit
async def test_web_extract_returns_text_from_html(tmp_path):
    async with _mock_http_client(
        {
            "https://example.com/": httpx.Response(
                200,
                text=(
                    "<html><body><article><h1>Title</h1>"
                    "<p>This is the main content of the page.</p>"
                    "</article></body></html>"
                ),
                headers={"content-type": "text/html"},
            )
        },
        target_module=_TARGET,
    ):
        result = await web_extract("https://example.com/", mock_settings(tmp_path))
    assert result["url"] == "https://example.com/"
    assert "Title" in result["content"]
    assert "main content" in result["content"]
    assert "<h1>" not in result["content"]
    assert "<p>" not in result["content"]


@pytest.mark.unit
async def test_web_extract_drops_navigation_and_ads(tmp_path):
    """nav, aside, footer, header, script, style are stripped to content."""
    async with _mock_http_client(
        {
            "https://example.com/": httpx.Response(
                200,
                text=(
                    "<html><body>"
                    "<nav>Skip to content</nav>"
                    "<script>analytics()</script>"
                    "<article><p>Real article content</p></article>"
                    "<aside>Sidebar ads</aside>"
                    "<footer>Footer junk</footer>"
                    "</body></html>"
                ),
                headers={"content-type": "text/html"},
            )
        },
        target_module=_TARGET,
    ):
        result = await web_extract("https://example.com/", mock_settings(tmp_path))
    assert "Real article content" in result["content"]
    assert "Skip to content" not in result["content"]
    assert "analytics()" not in result["content"]
    assert "Sidebar ads" not in result["content"]
    assert "Footer junk" not in result["content"]


@pytest.mark.unit
async def test_web_extract_max_length_truncates(tmp_path):
    text = "<html><body><p>" + ("long content " * 100) + "</p></body></html>"
    async with _mock_http_client(
        {
            "https://example.com/": httpx.Response(
                200, text=text, headers={"content-type": "text/html"}
            )
        },
        target_module=_TARGET,
    ):
        result = await web_extract(
            "https://example.com/", mock_settings(tmp_path), max_length=50
        )
    assert len(result["content"]) <= 50
    assert result["truncated"] is True


# ---- security ---------------------------------------------------------------


@pytest.mark.unit
async def test_web_extract_blocks_non_http_scheme(tmp_path):
    with pytest.raises(ValueError, match="Only http"):
        await web_extract("file:///etc/passwd", mock_settings(tmp_path))


@pytest.mark.unit
async def test_web_extract_blocks_ssrf(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "socket.getaddrinfo",
        lambda *_a, **_k: [(None, None, None, None, ("10.0.0.1", 0))],
    )
    with pytest.raises(PermissionError, match="SSRF"):
        await web_extract("http://internal/", mock_settings(tmp_path))


@pytest.mark.unit
async def test_web_extract_dns_failure_raises_value_error(tmp_path, monkeypatch):
    def _raise(*_a, **_k):
        raise _socket.gaierror("no such host")

    monkeypatch.setattr("socket.getaddrinfo", _raise)
    with pytest.raises(ValueError, match="DNS resolution failed"):
        await web_extract("http://nope.invalid/", mock_settings(tmp_path))


# ---- error reporting --------------------------------------------------------


@pytest.mark.unit
async def test_web_extract_returns_error_on_404(tmp_path):
    async with _mock_http_client(
        {
            "https://e.example/": httpx.Response(
                404, text="<html><body>Not found</body></html>"
            )
        },
        target_module=_TARGET,
    ):
        result = await web_extract("https://e.example/", mock_settings(tmp_path))
    assert result["error"] is not None
    assert "404" in result["error"]
    assert result["content"] == ""


@pytest.mark.unit
async def test_web_extract_returns_error_on_timeout(tmp_path):
    def fail_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("timeout")

    async with _mock_http_client(
        {"https://e.example/": fail_handler},
        target_module=_TARGET,
    ):
        result = await web_extract("https://e.example/", mock_settings(tmp_path))
    assert result["error"] is not None
    assert result["content"] == ""


# ---- redirect handling ------------------------------------------------------


@pytest.mark.unit
async def test_web_extract_follows_public_redirect(tmp_path):
    async with _mock_http_client(
        {
            "https://a.example/": httpx.Response(
                301, headers={"location": "https://b.example/final"}
            ),
            "https://b.example/final": httpx.Response(
                200,
                text=(
                    "<html><head><title>Final Page</title></head>"
                    "<body><p>Redirected content</p></body></html>"
                ),
                headers={"content-type": "text/html"},
            ),
        },
        target_module=_TARGET,
    ):
        result = await web_extract("https://a.example/", mock_settings(tmp_path))
    assert result["url"] == "https://a.example/"
    assert result["final_url"] == "https://b.example/final"
    assert result["status_code"] == 200
    assert "Redirected content" in result["content"]
    assert result["title"] == "Final Page"


@pytest.mark.unit
async def test_web_extract_resolves_relative_redirect_location(tmp_path):
    async with _mock_http_client(
        {
            "https://a.example/next": httpx.Response(
                200,
                text="<html><body><p>next page</p></body></html>",
                headers={"content-type": "text/html"},
            ),
            "https://a.example/start": httpx.Response(
                302, headers={"location": "/next"}
            ),
        },
        target_module=_TARGET,
    ):
        result = await web_extract("https://a.example/start", mock_settings(tmp_path))
    assert result["final_url"] == "https://a.example/next"
    assert result["status_code"] == 200
    assert result["error"] is None


@pytest.mark.unit
async def test_web_extract_blocks_redirect_to_private_hostname(tmp_path, monkeypatch):
    ips = {"a.example": "93.184.216.34", "internal.example": "10.0.0.1"}

    def _getaddrinfo(host, *_a, **_k):
        return [(None, None, None, None, (ips[host], 0))]

    monkeypatch.setattr(_socket, "getaddrinfo", _getaddrinfo)
    async with _mock_http_client(
        {
            "https://a.example/": httpx.Response(
                302, headers={"location": "http://internal.example/"}
            ),
        },
        target_module=_TARGET,
        stub_dns=False,
    ):
        with pytest.raises(PermissionError, match="SSRF"):
            await web_extract("https://a.example/", mock_settings(tmp_path))


@pytest.mark.unit
async def test_web_extract_blocks_redirect_to_file_scheme(tmp_path):
    async with _mock_http_client(
        {
            "https://a.example/": httpx.Response(
                302, headers={"location": "file:///etc/passwd"}
            ),
        },
        target_module=_TARGET,
    ):
        with pytest.raises(ValueError, match="Only http"):
            await web_extract("https://a.example/", mock_settings(tmp_path))


@pytest.mark.unit
async def test_web_extract_redirect_chain_exceeds_max_hops(tmp_path):
    async with _mock_http_client(
        {
            "https://r0.example/": httpx.Response(
                302, headers={"location": "https://r1.example/"}
            ),
            "https://r1.example/": httpx.Response(
                302, headers={"location": "https://r2.example/"}
            ),
            "https://r2.example/": httpx.Response(
                302, headers={"location": "https://r3.example/"}
            ),
        },
        target_module=_TARGET,
    ):
        with pytest.raises(RuntimeError, match="max_redirect_hops=2"):
            await web_extract(
                "https://r0.example/",
                mock_settings(tmp_path, max_redirect_hops=2),
            )


@pytest.mark.unit
async def test_web_extract_error_after_redirect_reports_final_url(tmp_path):
    async with _mock_http_client(
        {
            "https://a.example/missing": httpx.Response(
                404,
                text="<html><head><title>Gone</title></head></html>",
                headers={"content-type": "text/html"},
            ),
            "https://a.example/": httpx.Response(302, headers={"location": "/missing"}),
        },
        target_module=_TARGET,
    ):
        result = await web_extract("https://a.example/", mock_settings(tmp_path))
    assert result["url"] == "https://a.example/"
    assert result["final_url"] == "https://a.example/missing"
    assert result["title"] is None
    assert result["status_code"] == 404
    assert result["error"] is not None


# ---- title extraction -------------------------------------------------------


@pytest.mark.unit
async def test_web_extract_title_from_title_tag(tmp_path):
    async with _mock_http_client(
        {
            "https://example.com/": httpx.Response(
                200,
                text=(
                    "<html><head><title> Page Title </title>"
                    '<meta property="og:title" content="OG Title"></head>'
                    "<body><h1>Heading</h1><p>Body</p></body></html>"
                ),
                headers={"content-type": "text/html; charset=utf-8"},
            )
        },
        target_module=_TARGET,
    ):
        result = await web_extract("https://example.com/", mock_settings(tmp_path))
    assert result["title"] == "Page Title"


@pytest.mark.unit
async def test_web_extract_title_falls_back_to_og_title(tmp_path):
    async with _mock_http_client(
        {
            "https://example.com/": httpx.Response(
                200,
                text=(
                    '<html><head><meta property="og:title" content=" OG Title ">'
                    "</head><body><h1>Heading</h1><p>Body</p></body></html>"
                ),
                headers={"content-type": "text/html"},
            )
        },
        target_module=_TARGET,
    ):
        result = await web_extract("https://example.com/", mock_settings(tmp_path))
    assert result["title"] == "OG Title"


@pytest.mark.unit
async def test_web_extract_title_falls_back_to_h1(tmp_path):
    async with _mock_http_client(
        {
            "https://example.com/": httpx.Response(
                200,
                text="<html><body><h1> Heading One </h1><p>Body</p></body></html>",
                headers={"content-type": "text/html"},
            )
        },
        target_module=_TARGET,
    ):
        result = await web_extract("https://example.com/", mock_settings(tmp_path))
    assert result["title"] == "Heading One"


@pytest.mark.unit
async def test_web_extract_title_is_none_for_non_html(tmp_path):
    async with _mock_http_client(
        {
            "https://example.com/data.txt": httpx.Response(
                200,
                text="<title>Not HTML</title>plain text body",
                headers={"content-type": "text/plain"},
            )
        },
        target_module=_TARGET,
    ):
        result = await web_extract(
            "https://example.com/data.txt", mock_settings(tmp_path)
        )
    assert result["title"] is None
    assert result["final_url"] == "https://example.com/data.txt"


# ---- batch ------------------------------------------------------------------


@pytest.mark.unit
async def test_web_extract_batch_returns_list(tmp_path):
    async with _mock_http_client(
        {
            "https://a.example/": httpx.Response(
                200,
                text="<html><body><p>A</p></body></html>",
                headers={"content-type": "text/html"},
            ),
            "https://b.example/": httpx.Response(
                200,
                text="<html><body><p>B</p></body></html>",
                headers={"content-type": "text/html"},
            ),
        },
        target_module=_TARGET,
    ):
        results = await web_extract_batch(
            ["https://a.example/", "https://b.example/"], mock_settings(tmp_path)
        )
    assert len(results) == 2
    assert "A" in results[0]["content"]
    assert "B" in results[1]["content"]


# ---- narrowed fetch/extract boundaries --------------------------------------


@pytest.mark.unit
async def test_web_extract_returns_error_on_invalid_url(tmp_path):
    def fail_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.InvalidURL("bad url")

    async with _mock_http_client(
        {"https://e.example/": fail_handler}, target_module=_TARGET
    ):
        result = await web_extract("https://e.example/", mock_settings(tmp_path))
    assert result["error"] is not None
    assert result["content"] == ""


@pytest.mark.unit
async def test_web_extract_propagates_unexpected_fetch_error(tmp_path):
    def fail_handler(_request: httpx.Request) -> httpx.Response:
        raise KeyError("unexpected")

    async with _mock_http_client(
        {"https://e.example/": fail_handler}, target_module=_TARGET
    ):
        with pytest.raises(KeyError):
            await web_extract("https://e.example/", mock_settings(tmp_path))


@pytest.mark.unit
def test_stdlib_fallback_returns_stripped_html_when_parser_raises(monkeypatch):
    from mahavishnu.mcp.crow.tools import web_extract as we

    class _BoomParser:
        def feed(self, _html: str) -> None:
            raise AssertionError("pathological html")

    monkeypatch.setattr(we, "_ArticleExtractor", _BoomParser)
    assert we._stdlib_fallback("<p>hi</p>") == "hi"


@pytest.mark.unit
def test_selectolax_extract_returns_empty_when_parser_raises(monkeypatch):
    from selectolax.lexbor import SelectolaxError

    from mahavishnu.mcp.crow.tools import web_extract as we

    def _boom(_html: str):
        raise SelectolaxError("cannot parse")

    monkeypatch.setattr(we, "_SelectolaxParser", _boom)
    assert we._selectolax_extract("<p>hi</p>", "p") == ""


@pytest.mark.unit
def test_stdlib_fallback_propagates_unexpected_parser_error(monkeypatch):
    from mahavishnu.mcp.crow.tools import web_extract as we

    class _BoomParser:
        def feed(self, _html: str) -> None:
            raise KeyError("bug")

    monkeypatch.setattr(we, "_ArticleExtractor", _BoomParser)
    with pytest.raises(KeyError):
        we._stdlib_fallback("<p>hi</p>")


@pytest.mark.unit
def test_selectolax_extract_propagates_unexpected_parser_error(monkeypatch):
    from mahavishnu.mcp.crow.tools import web_extract as we

    def _boom(_html: str):
        raise KeyError("bug")

    monkeypatch.setattr(we, "_SelectolaxParser", _boom)
    with pytest.raises(KeyError):
        we._selectolax_extract("<p>hi</p>", "p")
