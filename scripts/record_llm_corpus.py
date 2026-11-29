#!/usr/bin/env python3
"""Capture the LLM wire format with a disposable recording reverse proxy.

Usage:
    python scripts/record_llm_corpus.py --listen 127.0.0.1:8472 \\
        --upstream https://api.minimax.io/anthropic \\
        --out docs/fixtures/llm-routing-corpus/wire-format

The gateway's log store kept the routing decision but never the bodies:
``content_hidden=1`` on 55,544 of 55,580 recent rows, and
``raw_request`` / ``raw_response`` empty throughout. This proxy is the
only way to get them. It sits in front of an Anthropic-format upstream,
forwards every request through untouched, and writes each request and
response pair to disk as it goes.

Why a proxy and not a client wrapper: the thing that has to be captured
is the wire format itself -- the exact request body, the exact response
body, the exact SSE event text -- so that the native gateway can be
replayed against it and compared. A wrapper that builds its own requests
would capture the wrapper, not the format.

What is written, one file per exchange, named ``0001.json`` upward:

    {"request": {"method": ..., "url": ..., "body": ...},
     "request_headers": {...},
     "response": {"status_code": ..., "headers": {...}, "body": ...},
     "sse": "the raw event-stream text, empty for a non-streaming reply"}

The proxy is disposable by design: it holds no state, serves no routes of
its own, and answers exactly what the upstream answered.
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass, field
import json
from pathlib import Path
import signal
import sys
from typing import Any
from urllib.parse import urlsplit

import httpx2

#: Headers that describe one hop and must not be forwarded. RFC 9110
#: section 7.6.1.
HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",  # codespell:ignore -- RFC 9110's TE, not a typo
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)

#: The content type whose body is an event stream and therefore has to be
#: tee'd rather than buffered.
EVENT_STREAM = "text/event-stream"

#: No read timeout: the plan's own 4.2 measured the retired gateway turning
#: a slow upstream into a hard error (166 s average on failures against
#: 15.9 s on successes), and a recording proxy that repeats that failure
#: would lose the slow responses -- which are exactly the ones worth
#: capturing.
TIMEOUT = httpx2.Timeout(connect=30.0, read=None, write=None, pool=None)


#: Header names whose values are credentials. The proxy forwards them
#: upstream untouched -- only the *recording* is redacted -- because a
#: corpus written into a tracked fixture directory that carried a live
#: bearer token would be a credential leak into the repository.
REDACTED_HEADERS = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "x-api-key",
        "api-key",
        "cookie",
        "set-cookie",
    }
)

#: Substrings that mark a header name as credential-bearing. Anything
#: whose name mentions a key, a token, a secret, a password or an auth
#: mechanism is redacted, so a provider's bespoke header does not slip
#: through by not being on the list above.
REDACTED_SUBSTRINGS = ("key", "token", "secret", "password", "credential", "auth")

#: What a redacted header's value is replaced with.
REDACTION_MARKER = "<redacted>"


def redact_headers(headers: dict[str, str]) -> dict[str, str]:
    """Return the headers with every credential-bearing value replaced.

    The header names survive -- the corpus is about the wire format, and
    the fact that a request carried an ``authorization`` header is part of
    that -- but the value does not.
    """
    redacted: dict[str, str] = {}
    for name, value in headers.items():
        lowered = name.lower()
        if lowered in REDACTED_HEADERS or any(
            marker in lowered for marker in REDACTED_SUBSTRINGS
        ):
            redacted[name] = REDACTION_MARKER
        else:
            redacted[name] = value
    return redacted


@dataclass
class Recorder:
    """Writes each exchange to ``out_dir`` as it completes."""

    out_dir: Path
    count: int = 0
    _client: httpx2.AsyncClient | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        self.out_dir.mkdir(parents=True, exist_ok=True)

    async def client(self) -> httpx2.AsyncClient:
        """The shared upstream client, created on first use."""
        if self._client is None:
            self._client = httpx2.AsyncClient(timeout=TIMEOUT, follow_redirects=False)
        return self._client

    async def aclose(self) -> None:
        """Close the upstream client."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def write(
        self,
        *,
        method: str,
        url: str,
        request_headers: dict[str, str],
        request_body: bytes,
        status_code: int,
        response_headers: dict[str, str],
        response_body: bytes,
        sse: str,
    ) -> Path:
        """Write one exchange and return the file it landed in."""
        self.count += 1
        path = self.out_dir / f"{self.count:04d}.json"
        record: dict[str, Any] = {
            "request": {
                "method": method,
                "url": url,
                "body": request_body.decode("utf-8", errors="replace"),
            },
            "request_headers": request_headers,
            "response": {
                "status_code": status_code,
                "headers": response_headers,
                "body": response_body.decode("utf-8", errors="replace"),
            },
            "sse": sse,
        }
        path.write_text(
            json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return path


async def _read_request(
    reader: asyncio.StreamReader,
) -> tuple[str, str, str, dict[str, str], bytes] | None:
    """Read one HTTP/1.1 request off the wire.

    Returns:
        The method, path, version, headers and body, or ``None`` if the
        peer closed before sending a request line.
    """
    request_line = await reader.readline()
    if not request_line:
        return None
    parts = request_line.decode("latin-1").rstrip("\r\n").split(" ")
    if len(parts) != 3:
        return None
    method, path, version = parts

    headers: dict[str, str] = {}
    while True:
        line = await reader.readline()
        if not line or line in (b"\r\n", b"\n"):
            break
        name, _, value = line.decode("latin-1").rstrip("\r\n").partition(":")
        headers[name.strip().lower()] = value.strip()

    body = b""
    if "chunked" in headers.get("transfer-encoding", "").lower():
        while True:
            size_line = await reader.readline()
            if not size_line:
                break
            size = int(size_line.strip().split(b";")[0], 16)
            if size == 0:
                await reader.readline()
                break
            body += await reader.readexactly(size)
            await reader.readline()
    elif "content-length" in headers:
        length = int(headers["content-length"])
        if length:
            body = await reader.readexactly(length)
    return method, path, version, headers, body


def _status_line(response: httpx2.Response) -> bytes:
    """The status line for a response, in bytes."""
    return f"HTTP/1.1 {response.status_code} {response.reason_phrase}\r\n".encode(
        "latin-1"
    )


def _header_block(headers: dict[str, str]) -> bytes:
    """The header block, including the terminating blank line."""
    block = "".join(f"{name}: {value}\r\n" for name, value in headers.items())
    return block.encode("latin-1") + b"\r\n"


def _chunk(payload: bytes) -> bytes:
    """Encode one chunked-transfer-encoding frame."""
    return b"%x\r\n%s\r\n" % (len(payload), payload)


async def _handle(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    upstream: str,
    recorder: Recorder,
) -> None:
    """Forward one request upstream and record the exchange."""
    request = await _read_request(reader)
    if request is None:
        writer.close()
        return
    method, path, _version, headers, body = request

    parts = urlsplit(upstream)
    url = f"{upstream.rstrip('/')}{path}" if path.startswith("/") else path
    forward_headers = {
        name: value for name, value in headers.items() if name not in HOP_BY_HOP
    }
    forward_headers["host"] = parts.netloc

    client = await recorder.client()
    try:
        async with client.stream(
            method, url, content=body, headers=forward_headers
        ) as response:
            response_headers = {
                name: value
                for name, value in response.headers.items()
                if name not in HOP_BY_HOP
            }
            content_type = response.headers.get("content-type", "")
            is_event_stream = EVENT_STREAM in content_type

            if is_event_stream:
                # The body is an event stream: tee it. The client gets each
                # chunk as it arrives, and the recorder keeps the raw text.
                outgoing = dict(response_headers)
                outgoing["transfer-encoding"] = "chunked"
                outgoing.pop("content-length", None)
                writer.write(_status_line(response) + _header_block(outgoing))
                await writer.drain()
                collected: list[bytes] = []
                async for chunk in response.aiter_bytes():
                    collected.append(chunk)
                    writer.write(_chunk(chunk))
                    await writer.drain()
                writer.write(b"0\r\n\r\n")
                await writer.drain()
                response_body = b"".join(collected)
                sse = response_body.decode("utf-8", errors="replace")
                response_headers = outgoing
            else:
                response_body = await response.aread()
                outgoing = dict(response_headers)
                outgoing["content-length"] = str(len(response_body))
                writer.write(_status_line(response) + _header_block(outgoing))
                writer.write(response_body)
                await writer.drain()
                sse = ""

        recorder.write(
            method=method,
            url=url,
            request_headers=redact_headers(headers),
            request_body=body,
            status_code=response.status_code,
            response_headers=redact_headers(response_headers),
            response_body=response_body,
            sse=sse,
        )
    except httpx2.HTTPError as exc:
        # The upstream failed. Record what is known and answer the client
        # with a 502 rather than dropping the connection silently.
        recorder.write(
            method=method,
            url=url,
            request_headers=redact_headers(headers),
            request_body=body,
            status_code=502,
            response_headers={},
            response_body=str(exc).encode("utf-8"),
            sse="",
        )
        writer.write(b"HTTP/1.1 502 Bad Gateway\r\ncontent-length: 0\r\n\r\n")
        await writer.drain()
    finally:
        writer.close()


async def serve(listen: tuple[str, int], upstream: str, out_dir: Path) -> None:
    """Run the proxy until cancelled."""
    recorder = Recorder(out_dir=out_dir)
    server = await asyncio.start_server(
        lambda reader, writer: _handle(reader, writer, upstream, recorder),
        host=listen[0],
        port=listen[1],
    )
    print(
        json.dumps(
            {
                "event": "routing.corpus.proxy.listening",
                "listen": f"{listen[0]}:{listen[1]}",
                "upstream": upstream,
                "out": str(out_dir),
            },
            sort_keys=True,
        ),
        flush=True,
    )
    async with server:
        try:
            await server.serve_forever()
        finally:
            await recorder.aclose()


def _parse_listen(value: str) -> tuple[str, int]:
    """Split ``host:port`` into its two parts."""
    host, _, port = value.rpartition(":")
    if not host or not port:
        raise argparse.ArgumentTypeError(f"expected host:port, got {value!r}")
    try:
        return host, int(port)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"bad port in {value!r}") from exc


def main(argv: list[str] | None = None) -> int:
    """Entry point: run the recording proxy."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--listen",
        type=_parse_listen,
        required=True,
        help="host:port to listen on (e.g. 127.0.0.1:8472)",
    )
    parser.add_argument(
        "--upstream",
        required=True,
        help="Upstream base URL (e.g. https://api.minimax.io/anthropic)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Directory to write the captured exchanges into",
    )
    args = parser.parse_args(argv)

    try:
        asyncio.run(serve(args.listen, args.upstream, args.out))
    except KeyboardInterrupt:
        return 0
    except asyncio.CancelledError:
        return 0
    return 0


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    raise SystemExit(main())
