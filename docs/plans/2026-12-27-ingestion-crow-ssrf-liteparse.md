---
status: draft
role: implementation
kind: plan
date: 2026-12-27
last_reviewed: 2026-12-27
superseded_by:
blocks_on: []
topic: content-ingestion
title: "Ingestion hardening: Crow SSRF policy + web_extract fetch, then optional LiteParse PDF backend"
related: []
review:
  - 2026-12-27: lifecycle/overlap review — READY (indexes current; no blockers, supersession, or overlapping worktree/branch)
  - 2026-12-27: interface/acceptance review — REVISE; findings reconciled in this version
requirements:
  - id: REQ-INGEST-001
    title: "ContentIngester._validate_url delegates to Crow path_security with CGNAT and IPv4-mapped IPv6 coverage while preserving the ValueError contract"
  - id: REQ-INGEST-002
    title: "Crow web_extract re-validates every redirect hop and returns title and final_url"
  - id: REQ-INGEST-003
    title: "ContentIngester._fetch_url uses Crow web_extract by default, with explicit web_reader fallback on Crow unavailability and recorded fetcher metadata"
  - id: REQ-INGEST-004
    title: "ContentIngester._read_pdf supports an optional LiteParse backend (auto|pypdf|liteparse) with OCR off by default, thread offload, size/page/timeout caps, and parser metadata"
  - id: REQ-INGEST-005
    title: "Unit and tests/security coverage exists for SSRF ranges, redirect hops, fetcher selection/fallback, and LiteParse parsing"
---

# Ingestion hardening: Crow SSRF policy + web_extract fetch, then optional LiteParse PDF backend

**Spec:** none (evidence gathered 2026-12-27; see §4)

## 1. Outcome

`mahavishnu ingest url` and `ContentIngester.ingest_url()` fetch through the
Bodai Crow HTTP MCP server's `web_extract` tool (trace-aware extraction with
per-hop redirect validation) instead of the unhardened web_reader call, with a
loud, recorded fallback to web_reader when Crow is not running. The URL guard
in `content_ingester.py` is one policy shared with Crow (`path_security`), so
CGNAT and IPv4-mapped IPv6 addresses are blocked in both places.

`mahavishnu ingest file document.pdf` can use LiteParse (optional dependency)
for faster, higher-fidelity Markdown extraction (headings, tables, bounding
boxes), with pypdf remaining the default fallback when LiteParse is absent or
fails.

Success signal: the new tests pass; a manual `ingest url` against a public page
records `fetcher: "crow"` in `IngestionResult.metadata` (or
`fetcher: "web_reader"` with `fallback_used: true` when Crow is down); a manual
`ingest file` on a multi-page PDF records `pdf_parser: "liteparse"` with
markdown output, and falls back to pypdf when `pdf_parser="auto"` and the
package is absent.

## 2. Goals

1. Make `ContentIngester._validate_url` delegate address-range checks to
   `mahavishnu.mcp.crow.path_security` (one SSRF policy; adds CGNAT and
   IPv4-mapped IPv6) while keeping the existing `ValueError` contract.
2. Harden Crow's `web_extract`: follow redirects manually with per-hop
   `validate_url()` (as `web_fetch` does) and return `title` + `final_url`.
3. Make Crow `web_extract` the primary URL fetcher in `_fetch_url`, selectable
   via constructor and CLI, with a transport-only fallback to web_reader and
   fetcher/truncation metadata in `IngestionResult`.
4. Add an optional LiteParse PDF parser behind `_read_pdf` (`auto|pypdf|liteparse`),
   OCR off by default, offloaded to a worker thread, with file-size/page/timeout
   caps and parser metadata; pypdf remains the fallback.

## 3. Non-Goals

- No adoption of Scrapling, browser fetching, or stealth fetching (deferred;
  its `[fetchers]` extra adds ~342 MB plus browser binaries and ToS/SSRF
  concerns).
- No bounding-box/citation sidecar; `_chunk_text` has no page mapping, so only
  whole-document metadata is recorded.
- No new `ingestion:` settings group — the ingester is configured through its
  constructor and CLI flags (AGENTS.md: "There is no `ingestion:` settings
  group").
- No change to Crow server lifecycle/launch; the operator starts it per
  `docs/runbooks/BODAI_CROW_SERVER.md` §8. web_reader is not removed.
- No Markdown-aware chunking (headings/tables can still split mid-chunk).

## 4. Current Findings

- **Duplicated, weaker SSRF guard.**
  `mahavishnu/ingesters/content_ingester.py:54-78` defines `BLOCKED_IP_RANGES`
  (no CGNAT `100.64.0.0/10`, no IPv4-mapped-IPv6 coercion) and
  `BLOCKED_HOSTNAMES`; `_check_ip_ranges` (`:477-490`) checks raw addresses
  only; `_validate_url` (`:492-513`) checks scheme, hostname list, then those
  ranges. The repo's stronger policy is
  `mahavishnu/mcp/crow/path_security.py:31-56` (`_PRIVATE_NETS` incl. CGNAT and
  `::ffff:0:0/96`), `_is_blocked` (`:78-87`), `resolve_public_addresses`
  (`:90-125`), `validate_url` (`:128-135`), which raises `PermissionError` for
  blocked addresses and `ValueError` for scheme/DNS failures.
- **`_fetch_url` calls web_reader only.**
  `content_ingester.py:516-592` validates the URL once, then POSTs JSON-RPC to
  `web_reader_url` (default `http://localhost:8699/mcp`, tool
  `mcp__web_reader__webReader`) and returns `{text, title, url, metadata}`.
  `ContentIngester.__init__` (`:216-275`) accepts only `web_reader_url`; the
  HTTP client is created in `initialize` (`:332-335`) and closed in `close`
  (`:344-365`). `ingest_url` (`:819-940`) spreads `fetched["metadata"]` into
  `IngestionResult.metadata` (`:905-917`).
- **Crow `web_extract` exists and is registered on the 8693 MCP server.**
  `mahavishnu/mcp/crow/tools/web_extract.py:264-313` validates the initial URL,
  retrieves once with the shared `follow_redirects=False` client, and returns
  `ExtractResult` (`:52-59`: url, content, truncated, content_type, status_code,
  error, duration_ms). Unlike `web_fetch` (`mahavishnu/mcp/crow/tools/web_tools.py:135-192`,
  redirect loop at `:157-174` using `_REDIRECT_STATUSES` at `:62` and
  `settings.max_redirect_hops`), `web_extract` does **not** follow redirects
  (`client.get` at `:280`; a 3xx response is treated as success) and returns no
  `title` or `final_url`. It is registered via `register()` (`web_extract.py:345-361`) with
  `max_length: int = 5000` — too small for ingestion, so the caller must pass
  a larger value.
- **Crow endpoint/client plumbing.** Server factory `create_crow_server`
  (`mahavishnu/mcp/crow_server.py:172-175`), default bind `127.0.0.1:8693`
  (`mahavishnu/mcp/crow/settings.py:http_port`), client factory
  `create_crow_mcp_client` (`crow_server.py:54-105`), runbook launch command in
  `docs/runbooks/BODAI_CROW_SERVER.md:144-160` (no CLI entry point; the 8693
  server is not started by `mahavishnu mcp start`). `ContentIngester` already
  calls another MCP server via `CommonMCPClient` (`content_ingester.py:317-320`,
  `_store_in_akosha:611-690` with `unwrap_call_tool_result`), the pattern to
  follow for a Crow client.
- **Pre-existing CLI/factory mismatch and MCP call timeout (review findings).**
  `mahavishnu/cli/ingestion_cli.py:143-149` passes `output_dir=output_dir` to
  `create_content_ingester`, whose signature (`content_ingester.py:1206-1211`)
  accepts no `output_dir`, so `mahavishnu ingest url` raises `TypeError` today;
  the factory work in Phase 2 must forward `output_dir` (and the new options).
  `CommonMCPClient.call_tool(name, arguments, *, timeout=5.0)` defaults to a 5 s
  per-call timeout — the constructor's `timeout=30.0` does not change it — so
  the Crow extraction call must pass an explicit timeout.
- **PDF path.** `ingest_file` (`:942-1063`) branches on `ContentType.PDF` to
  `_read_pdf` (`:1065-1084`), a lazy `import pypdf` that runs synchronously on
  the event loop; parser errors are caught via `_document_parser_errors()`
  (`:108-129`, `lru_cache`). `_chunk_text` (`:430-467`) is character/space-based
  with no page awareness. Optional deps live in the `content-ingest` group
  (`pyproject.toml:462-480`, included in `dev` at `:257`) and need a creosote
  `exclude_deps` entry for lazy imports (`pyproject.toml:866-881`).
- **LiteParse smoke test (2026-12-27, scratch venv, Python 3.14.11).**
  `liteparse==2.26.0` installs as one 13 MiB `cp310-abi3` wheel (macOS arm64 +
  x86_64, Linux, Windows; venv 31 MB). `LiteParse(quiet=True, ocr_enabled=False,
  output_format="markdown").parse(path)` returns `ParseResult` with
  `pages[].markdown/.text/.text_items/.blocks/.complexity` and `outline`.
  15-page arXiv 1706.03762 (2.2 MB): 0.97–2.46 s, 42,322 chars of Markdown with
  headings and tables, per-item bboxes; pypdf on the same file: 6.47 s, 39,602
  chars of plain text. With default `ocr_enabled=True` a 1-page text PDF took
  4.3 s (3 s OCR stage) vs 0.024 s with `ocr_enabled=False`. `include_complexity`
  exposes `PageComplexityStats.needs_ocr`/`reasons`/`layout` for per-page OCR
  gating. `page.markdown` is only populated with `output_format="markdown"`.
- **Tests today.** `tests/unit/test_content_ingester.py` has `TestValidateUrl`
  (`:634-810`, expects `ValueError` messages "Blocked scheme", "Blocked
  hostname", "Blocked IP range", "DNS resolution failed"; imports
  `BLOCKED_IP_RANGES`/`BLOCKED_HOSTNAMES` at `:38-39` and asserts membership at
  `:2196-2226`), `TestFetchUrl` (`:814-995`, mocks
  `_web_reader_client.post`), and `TestReadPdf` (`:1690-1728`, mocks the
  `pypdf` import via `patch.dict(sys.modules, ...)`). Crow has
  `tests/unit/mcp/crow/test_web_extract.py` (uses
  `tests/unit/mcp/crow/_http_mock._mock_http_client`) and
  `test_web_tools.py` (redirect-hop SSRF tests). `tests/security/` has no
  ingestion/SSRF suite. `tests/unit/test_ingestion_cli.py` mocks
  `create_content_ingester`.

## 4.5 Requirements

Mirror of frontmatter: `REQ-INGEST-001` (shared SSRF policy),
`REQ-INGEST-002` (Crow web_extract redirects + title/final_url),
`REQ-INGEST-003` (Crow-backed `_fetch_url` + fallback + metadata),
`REQ-INGEST-004` (LiteParse optional PDF backend),
`REQ-INGEST-005` (tests + tests/security coverage).

## 5. Implementation Phases

### Phase 1: One SSRF policy — `_validate_url` delegates to Crow `path_security`

**Goal:** `ContentIngester._validate_url` applies the same address policy as
Crow's `validate_url`, with no duplicated range list.

**Tasks:**
1. In `mahavishnu/mcp/crow/path_security.py`, expose the range tuple publicly
   (`PRIVATE_NETS = tuple(_PRIVATE_NETS)`, keep `_PRIVATE_NETS` alias) so
   tests don't reach into a private name.
2. In `content_ingester.py`:
   - Import `resolve_public_addresses` from `mahavishnu.mcp.crow.path_security`
     (stdlib-only module; no circular import).
   - Keep the scheme check ("Blocked scheme: …"), missing-hostname check
     ("Invalid URL: no hostname", `:508-510`), and `_check_hostname_blocklist`
     (`:470-475`; keep `BLOCKED_HOSTNAMES`) ahead of DNS.
   - Replace the `BLOCKED_IP_RANGES` loop / `_check_ip_ranges` with
     `resolve_public_addresses(url)`; catch `PermissionError`/`TypeError` and
     re-raise `ValueError` preserving the "Blocked IP range" substring (existing
     callers/tests match `ValueError`), and catch `ValueError` from DNS
     failures to keep "DNS resolution failed" wording.
   - Remove `BLOCKED_IP_RANGES` and `_check_ip_ranges` (and now-unused
     `ipaddress`/`socket` imports) from `content_ingester.py`.
3. Update `tests/unit/test_content_ingester.py`:
   - `TestValidateUrl`: keep existing cases; add CGNAT `100.64.0.1`,
     IPv4-mapped IPv6 `::ffff:127.0.0.1`, IPv6 unspecified `::`, IPv4 multicast
     `224.0.0.1`, reserved `240.0.0.1` (mock `socket.getaddrinfo` as the
     existing tests do — note `resolve_public_addresses` calls
     `mahavishnu.mcp.crow.path_security.socket.getaddrinfo`, so patch that
     symbol). Also migrate the 11 existing
     `patch("mahavishnu.ingesters.content_ingester.socket.getaddrinfo")` targets
     in `TestValidateUrl` to the `path_security` module, since removing
     `_check_ip_ranges` drops the `socket` import from `content_ingester`.
   - Replace the `BLOCKED_IP_RANGES` membership assertions (`:2196-2226`) with
     assertions against `path_security.PRIVATE_NETS` (or behavioural tests
     only), keeping `BLOCKED_HOSTNAMES` assertions.
4. Add `tests/security/test_ingestion_ssrf.py` with direct `_validate_url`
   cases for scheme/hostname/DNS-range blocks so the security suite covers
   the ingestion guard.

**Exit criteria:** `TestValidateUrl` and the new security test pass; no
`BLOCKED_IP_RANGES`/`_check_ip_ranges` definitions remain in
`content_ingester.py`.

#### Integration Contract

- **Triggered from**: `ContentIngester._validate_url` called by
  `ContentIngester._fetch_url` (`mahavishnu/ingesters/content_ingester.py:530`)
  and by `ingest_url` via `_fetch_url`.
- **Returns to / updates**: Raises `ValueError` (blocked scheme/hostname/IP,
  DNS failure) before any network request; no persistent state.
- **Demonstrable by**:
  `uv run pytest tests/unit/test_content_ingester.py::TestValidateUrl tests/security/test_ingestion_ssrf.py -q --no-cov`.
- **Rollback signal**: new `ingestion_failed` log entries with
  `error` starting "Blocked IP range" for previously-accepted public URLs
  (would indicate an over-broad range), or any ingestion SSRF test failing.
- **Observability added**: no new signal (a validation error is a precondition
  failure); the existing `content_ingester.fetch_url` OTel span and
  `ingestion_failed` structured log (`structlog`, component
  `content_ingester`, landing in `LOG_DIR` per `mahavishnu/core/paths.py`)
  retain the validation error text.
- **Fulfils**: REQ-INGEST-001, REQ-INGEST-005.

### Phase 2: Crow `web_extract` — redirect hardening, title/final_url, and `_fetch_url` switch

**Goal:** `_fetch_url` calls Crow `web_extract` (8693) by default, with
web_reader as an explicit fallback; Crow extraction is safe across redirects
and returns a title.

**Tasks:**
1. **Crow `web_extract` hardening** (`mahavishnu/mcp/crow/tools/web_extract.py`):
   - Add `title: str | None` and `final_url: str` to `ExtractResult` (`:52-60`).
   - Replace the single `client.get` (`:270-271`) with the manual redirect loop
     modelled on `web_fetch` (`web_tools.py:155-177`): `client.get` (client is
     `follow_redirects=False`), on `_REDIRECT_STATUSES` resolve `location` with
     `urljoin`, call `validate_url(current_url)` for every hop, stop/raise when
     `settings.max_redirect_hops` is exceeded, and return `final_url`.
   - Extract `title` from the HTML (selectolax `<title>`, fall back to
     `meta[property="og:title"]`, then `<h1>`); keep it `None` on non-HTML.
   - Apply the same redirect loop to `web_extract_batch` via `web_extract`.
2. **Ingester `_fetch_url` switch** (`content_ingester.py`):
   - Constructor (`:216-275`): add `fetcher: Literal["crow", "web_reader"] = "crow"`,
     `crow_url: str = "http://localhost:8693/mcp"`, `max_fetch_chars: int =
     2_000_000`, and `fetch_timeout: float = 60.0`; keep `web_reader_url`.
     Document the default in the class docstring.
   - `initialize` (`:277-342`): create `self._crow_client =
     CommonMCPClient(base_url=self._crow_url, timeout=30.0)` (same pattern as
     `_akosha_client`); close it in `close()` (`:344-365`) via
     `await self._crow_client.aclose()` guarded by the same close-error
     handling as Akosha (`_AKOSHA_CLOSE_ERRORS`).
   - Split the existing web_reader body into `_fetch_url_via_web_reader(url)`
     unchanged; add `_fetch_url_via_crow(url)` that calls
     `self._crow_client.call_tool("web_extract", {"url": url, "max_length": self._max_fetch_chars}, timeout=self._fetch_timeout)`
     (explicit timeout — `CommonMCPClient.call_tool` defaults to 5.0 s),
     unwraps with `unwrap_call_tool_result`, rejects an in-band `error` or
     empty `content` with `RuntimeError`, and returns
     `{"text": payload["content"], "title": payload.get("title"), "url":
     payload.get("final_url") or url, "metadata": {"fetcher": "crow",
     "final_url": ..., "status_code": ..., "content_type": ...,
     "truncated": bool(...), "duration_ms": ...}}`.
   - `_fetch_url`: keep `_validate_url(url)` first. If `fetcher == "crow"`,
     try Crow; on transport/unavailability errors only
     (`MCPError`, `MCPServerError`, `httpx.HTTPError`, `OSError`,
     `ExceptionGroup`, or `_crow_client is None`) log
     `fetch_backend_fallback` warning and call `_fetch_url_via_web_reader`,
     adding `"fallback_used": True`. Never fall back for an SSRF `ValueError`
     or an in-band Crow extraction error. Record `"fetcher"` (actual backend)
     in metadata on both paths.
   - `ingest_url` already spreads metadata into `IngestionResult.metadata`
     (`:905-917`); add a structured log line `fetch_url` with `url`,
     `fetcher`, `final_url`, `truncated`, `elapsed_ms`.
3. **CLI/factory wiring**:
   - `create_content_ingester` (`:1206-1234`): accept and forward `output_dir`
     (fixes the existing `ingest url` `TypeError`), `fetcher`, `crow_url`,
     `max_fetch_chars`, `fetch_timeout`.
   - `mahavishnu/cli/ingestion_cli.py` (`ingest url` `:103-160`, `ingest batch`
     `:218-…`): add `--fetcher {crow,web_reader}` (default `crow`) and
     `--crow-url`; forward to the ingester; `ingest url` already passes
     `output_dir` and must keep working after the factory fix.
4. **Tests**:
   - `tests/unit/mcp/crow/test_web_extract.py`: redirect hop re-validation
     (public→public→private blocked; scheme change blocked; hop limit
     exceeded), `final_url` on a redirect chain, `title` from `<title>` /
     `og:title` / `<h1>`.
   - `tests/unit/test_content_ingester.py`: update `TestFetchUrl` web_reader
     cases to pass `fetcher="web_reader"`; add Crow cases with a fake
     `_crow_client` returning `ExtractResult`-shaped payloads (success,
     truncation flag, in-band error, empty content), fallback-on-Crow-down case,
     and the no-fallback-on-SSRF/error cases; assert metadata `fetcher` and that
     `call_tool` received the explicit `timeout` above the 5.0 s default (so a
     slow extraction does not fall back silently).
   - `tests/unit/test_ingestion_cli.py`: CLI flag pass-through (`--fetcher`,
     `--crow-url`) and assert `output_dir` reaches the ingester through
     `create_content_ingester`.
5. **Docs**: update `docs/runbooks/BODAI_CROW_SERVER.md` (web_extract now
   follows redirects with per-hop validation and returns title/final_url) and
   `docs/CLI_REFERENCE.md` (`mahavishnu ingest url --fetcher`).

**Exit criteria:** Crow web_extract and ingester tests pass; a live call to a
running Crow server yields extraction with `title` and `final_url`; with Crow
stopped, `ingest url` records `fetcher: "web_reader"` and `fallback_used:
true` and succeeds.

#### Integration Contract

- **Triggered from**: `mahavishnu ingest url --fetcher crow` (CLI) →
  `create_content_ingester(...).ingest_url` → `_fetch_url` →
  `CommonMCPClient.call_tool("web_extract")` on `http://localhost:8693/mcp`;
  and `mahavishnu.mcp.crow.tools.web_extract.web_extract` via the Crow MCP
  tool `web_extract`.
- **Returns to / updates**: `IngestionResult.metadata` gains `fetcher`,
  `final_url`, `status_code`, `content_type`, `truncated`, `fallback_used`;
  content is stored in Akosha via the existing `_store_in_akosha` path.
- **Demonstrable by**:
  `uv run pytest tests/unit/test_content_ingester.py::TestFetchUrl tests/unit/mcp/crow/test_web_extract.py -q --no-cov`,
  or a live `mahavishnu ingest url <public-url>` showing `fetcher: crow` in
  the result/metadata log.
- **Rollback signal**: flip `--fetcher web_reader` when more than 5
  `fetch_backend_fallback` warnings occur in 1 hour (or over 10% of
  `fetch_url` calls), or when `ingestion_failed` shows `crow web_extract error`
  for a real source.
- **Observability added**: structured `structlog` logs `fetch_url` (url,
  fetcher, final_url, truncated, elapsed_ms) and `fetch_backend_fallback`
  warning (logger `content_ingester`, landing in `LOG_DIR` per
  `mahavishnu/core/paths.py`), plus the existing `content_ingester.fetch_url`
  OTel span.
- **Fulfils**: REQ-INGEST-002, REQ-INGEST-003, REQ-INGEST-005.

### Phase 3: LiteParse optional PDF backend behind `_read_pdf`

**Goal:** `ContentIngester.ingest_file` can parse PDFs with LiteParse
(Markdown with headings/tables) when available, falling back to pypdf, with
OCR off by default and caps on untrusted input.

**Tasks:**
1. **Dependency** (`pyproject.toml`): add `"liteparse>=2.26.0"` to the
   `content-ingest` group (`:462-480`); add `"liteparse"` to
   `[tool.creosote].exclude_deps` (`:866-881`) because it is a lazy import;
   regenerate `uv.lock`.
2. **Parser selection** (`content_ingester.py`):
   - Constructor args: `pdf_parser: Literal["auto", "pypdf", "liteparse"] = "auto"`,
     `pdf_ocr_enabled: bool = False`, `max_pdf_bytes: int = 50 * 1024 * 1024`,
     `pdf_max_pages: int = 500`, `pdf_parse_timeout: float = 120.0`; forward
     through `create_content_ingester` and add `--pdf-parser {auto,pypdf,liteparse}`
     (and optionally `--pdf-ocr`) to `ingest file` in `ingestion_cli.py`
     (`:163-212`).
   - Extend `_read_pdf(file_path, meta: dict[str, Any] | None = None) -> str`
     (optional out-dict so existing direct callers keep receiving `str`):
     check `file_path.stat().st_size > max_pdf_bytes` → `ValueError`;
     if `pdf_parser` in ("auto", "liteparse"): lazy `import liteparse`;
     build `LiteParse(ocr_enabled=pdf_ocr_enabled, output_format="markdown",
     quiet=True, max_pages=pdf_max_pages, parse_timeout=pdf_parse_timeout,
     continue_on_page_error=True)` and call
     `await asyncio.to_thread(parser.parse, file_path)`;
     text = `"\n\n".join(page.markdown or page.text for page in result.pages).strip()`;
     populate `meta` with `pdf_parser="liteparse"`, `page_count`,
     `page_errors=len(result.page_errors)`, `parse_seconds`.
     On `ImportError`: explicit `liteparse` → `RuntimeError("liteparse not
     installed. Install with: uv pip install liteparse")`; `auto` → pypdf with
     a `pdf_parser_fallback` warning. On a LiteParse parse/timeout error:
     explicit → raise; `auto` → log `pdf_parser_fallback` warning and use
     pypdf.
     pypdf path: keep existing extraction, run it via `asyncio.to_thread`,
     record `pdf_parser="pypdf"` in `meta`.
   - `_document_parser_errors()` (`:108-129`): lazily append liteparse's
     `ParseError`, `ParseTimeoutError` so `ingest_file`'s catch tuple
     (`:1046-1052`) turns an explicit-parser failure into a failed
     `IngestionResult` instead of raising.
   - `ingest_file` (`:942-1063`): create a local `parse_meta: dict[str, Any]`,
     pass to `_read_pdf`, and include it in `IngestionResult.metadata`
     (`:1028-1032`) and the Akosha metadata dict (`:1003-1010`).
3. **Tests** (`tests/unit/test_content_ingester.py::TestReadPdf` pattern:
   `patch.dict(sys.modules, …)`):
   - fake `liteparse` module with `LiteParse` returning pages with `.markdown`
     /`.text`; assert Markdown join, `ocr_enabled=False` and
     `output_format="markdown"` passed; `auto` fallback on ImportError and on
     parse error; explicit `liteparse` ImportError message; file-size cap
     rejection; page-error metadata recorded in `ingest_file` result; parse
     runs off the event loop (`asyncio.to_thread` called/mocked).
   - `tests/unit/test_ingestion_cli.py`: `--pdf-parser` pass-through.
4. **Docs**: note the optional `content-ingest` install
   (`uv sync --group content-ingest`) and the flag in `docs/CLI_REFERENCE.md`.

**Exit criteria:** with `uv sync --group dev` (includes `content-ingest`),
`python -c "from liteparse import LiteParse"` succeeds; the new `TestReadPdf`
cases pass; `uv run pytest tests/unit/test_content_ingester.py -q --no-cov`
passes; `ingest_file` on a real multi-page PDF records `pdf_parser:
"liteparse"`.

#### Integration Contract

- **Triggered from**: `mahavishnu ingest file <path>.pdf [--pdf-parser …]` →
  `ContentIngester.ingest_file` (`content_ingester.py:942`) →
  `_read_pdf` (`:1065`) → `LiteParse.parse` (via `asyncio.to_thread`).
- **Returns to / updates**: extracted text feeds `_chunk_text`, `_store_in_akosha`,
  and `_index_in_crackerjack` as before; `IngestionResult.metadata` gains
  `pdf_parser`, `page_count`, `page_errors`, `parse_seconds`.
- **Demonstrable by**:
  `uv run pytest tests/unit/test_content_ingester.py::TestReadPdf -q --no-cov`
  plus a manual `ingest file` run showing `pdf_parser: "liteparse"` in the
  result metadata.
- **Rollback signal**: `pdf_parser_fallback` warnings (liteparse missing or
  failing), `file_ingestion_failed` entries for real PDFs, or parse timeouts —
  set `--pdf-parser pypdf` or revert the optional extra.
- **Observability added**: structured `structlog` log `pdf_parser_fallback`
  (path, reason, to; logger `content_ingester`, landing in `LOG_DIR`);
  `IngestionResult.metadata` records parser, page count, page errors, and parse
  seconds; existing `content_ingester.ingest_file` OTel span preserved.
- **Fulfils**: REQ-INGEST-004, REQ-INGEST-005.

## 6. Required Code Changes

- [ ] `mahavishnu/mcp/crow/path_security.py` — expose `PRIVATE_NETS` publicly
- [ ] `mahavishnu/ingesters/content_ingester.py` — shared SSRF guard; Crow
      `web_extract` fetcher + fallback + metadata; LiteParse `_read_pdf`
      backend + caps + metadata; `create_content_ingester` forwards `output_dir`
      and the new options
- [ ] `mahavishnu/mcp/crow/tools/web_extract.py` — redirect-hop validation,
      `title`, `final_url`
- [ ] `mahavishnu/cli/ingestion_cli.py` — `--fetcher`, `--crow-url`,
      `--pdf-parser`
- [ ] `pyproject.toml` — `liteparse>=2.26.0` in `content-ingest`, creosote
      `exclude_deps` entry; regenerate `uv.lock`
- [ ] `tests/unit/test_content_ingester.py` — validation, fetch, PDF tests
- [ ] `tests/unit/mcp/crow/test_web_extract.py` — redirect/title tests
- [ ] `tests/unit/test_ingestion_cli.py` — CLI flag pass-through
- [ ] `tests/security/test_ingestion_ssrf.py` — new ingestion SSRF suite
- [ ] `docs/runbooks/BODAI_CROW_SERVER.md`, `docs/CLI_REFERENCE.md` — behavioural
      notes and flags

## 7. Validation Matrix

| Command / check | Expected outcome | Evidence location |
|---|---|---|
| `uv run pytest tests/unit/test_content_ingester.py tests/unit/test_ingestion_cli.py tests/unit/mcp/crow/test_web_extract.py tests/unit/mcp/crow/test_web_tools.py tests/unit/mcp/crow/test_path_security.py -q --no-cov` | all pass | CI/local transcript |
| `uv run pytest tests/security/ -q --no-cov` | all pass incl. new `test_ingestion_ssrf.py` | CI/local transcript |
| `uv lock && uv sync --group dev` | lock resolves; liteparse importable in dev | `pyproject.toml`, `uv.lock` |
| `uv run ruff check mahavishnu tests` / `uv run ty check mahavishnu` | clean (ratchet `ty_max_errors_prod = 0`) | CI/local |
| `crackerjack run -v -f` | gate green | Crackerjack report |
| `python scripts/audit_requirements.py --dry-run` | no phantom requirement IDs; REQ-INGEST-* declared | audit output |
| `python scripts/regenerate_plan_index.py && python scripts/audit_doc_frontmatter.py` | index current; frontmatter valid | `docs/plans/PLAN_INDEX.md` |
| manual `mahavishnu ingest url <public-url>` with Crow running/stopped | metadata `fetcher: crow` / `fetcher: web_reader` + `fallback_used: true` | `IngestionResult` / logs |
| manual `mahavishnu ingest file <multi-page.pdf>` with LiteParse installed | metadata `pdf_parser: liteparse`, faster than pypdf baseline | `IngestionResult` / logs |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Crow 8693 server not running when `ingest url` runs (no CLI start) | medium | default `fetcher="crow"` falls back to web_reader on transport failure only; warning + `fallback_used` metadata; operator starts Crow per runbook |
| Crow `web_extract` change (redirect loop, new fields) alters existing tool consumers | low | additive `title`/`final_url` fields; return structured `ExtractResult.error` on hop limit as before on fetch errors; existing tests updated + redirect tests added |
| `resolve_public_addresses` raises `PermissionError` where callers/tests expect `ValueError` | medium | wrap `PermissionError` into `ValueError` preserving "Blocked IP range"; existing `TestValidateUrl` kept |
| LiteParse default OCR makes ingestion ~1000× slower | high if unset | `pdf_ocr_enabled=False` default pinned by test asserting the constructor arg |
| Untrusted PDF DoS against native parser | medium | optional extra only, file-size cap, `max_pages`, `parse_timeout`, `continue_on_page_error=True`, failed `IngestionResult` on error |
| LiteParse unavailable in lean installs | medium | `auto` falls back to pypdf; explicit `liteparse` raises with install hint |
| Markdown tables/headings split by character chunker | medium | accepted non-goal; metadata records parser; follow-up plan for heading-aware chunking |
| `uv lock` pulls liteparse into dev via `include-group = "content-ingest"` | low | single 13 MiB abi3 wheel, no transitive deps; verified install on Python 3.14.11 |

## 9. Decision Rule

This plan is "done enough" when Phase 1 and Phase 2 are shipped with tests and
the quality gate green, and Phase 3 ships as an optional backend whose `auto`
path is verified to fall back to pypdf. If scope must be cut, keep Phase 1
(shared SSRF policy) and Phase 2 (Crow `web_extract` fetch + fallback); cut
Phase 3 to `pypdf` only (no LiteParse dependency). Do not add Scrapling or
browser fetching under this plan.
