"""Tests for the LLM wire-format recording proxy."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import socket
import sys

import httpx2
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from record_llm_corpus import (
    Recorder,
    _is_inside_repo,
    _output_location_error,
    serve,
)

#: This repository's root. A capture written inside it is a candidate for
#: commit, which is why the proxy refuses that without an acknowledgement.
REPO_ROOT = Path(__file__).resolve().parents[2]

#: The two events the stub upstream answers with. The raw text has to
#: survive the proxy byte for byte -- the corpus exists to be replayed
#: against, and a re-serialised event stream is a different event stream.
SSE_EVENTS = (
    'event: message_start\ndata: {"type":"message_start","message":{"id":"msg_1"}}\n\n'
    'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,'
    '"delta":{"type":"tool_use","name":"bash"}}\n\n'
    'event: message_stop\ndata: {"type":"message_stop"}\n\n'
)

REQUEST_BODY = json.dumps(
    {
        "model": "DeepSeek-Flash",
        "max_tokens": 64,
        "messages": [{"role": "user", "content": "say hello"}],
        "tools": [{"name": "bash", "description": "run a command"}],
    }
)


def _free_port() -> int:
    """Pick a port the OS says is free right now."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


#: The headers the stub upstream was actually given, so a test can check
#: that the proxy forwards credentials intact even though it records them
#: redacted.
RECEIVED_HEADERS: list[dict[str, str]] = []


async def _stub_upstream(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter
) -> None:
    """Answer every request with a three-event stream."""
    while True:
        request_line = await reader.readline()
        if not request_line:
            writer.close()
            return
        received: dict[str, str] = {}
        length = 0
        while True:
            line = await reader.readline()
            if not line or line in (b"\r\n", b"\n"):
                break
            name, _, value = line.decode("latin-1").partition(":")
            received[name.strip().lower()] = value.strip()
            if name.strip().lower() == "content-length":
                length = int(value.strip())
        if length:
            await reader.readexactly(length)
        RECEIVED_HEADERS.append(received)

        payload = SSE_EVENTS.encode("utf-8")
        writer.write(
            b"HTTP/1.1 200 OK\r\n"
            b"content-type: text/event-stream\r\n"
            b"transfer-encoding: chunked\r\n\r\n"
        )
        # Two chunks, so the tee is exercised across more than one read.
        writer.write(
            b"%x\r\n%s\r\n" % (len(payload) // 2, payload[: len(payload) // 2])
        )
        writer.write(
            b"%x\r\n%s\r\n"
            % (len(payload) - len(payload) // 2, payload[len(payload) // 2 :])
        )
        writer.write(b"0\r\n\r\n")
        await writer.drain()


@pytest.fixture
async def proxy_and_upstream(tmp_path: Path):
    """Run a stub upstream and a proxy in front of it.

    Yields:
        The proxy's base URL and the directory it records into.
    """
    RECEIVED_HEADERS.clear()
    upstream_port = _free_port()
    upstream_server = await asyncio.start_server(
        _stub_upstream, host="127.0.0.1", port=upstream_port
    )
    proxy_port = _free_port()
    out_dir = tmp_path / "wire-format"
    task = asyncio.create_task(
        serve(
            ("127.0.0.1", proxy_port),
            f"http://127.0.0.1:{upstream_port}",
            out_dir,
        )
    )
    # Give the proxy a moment to bind before a client connects to it.
    for _ in range(100):
        await asyncio.sleep(0.01)
        with socket.socket() as sock:
            if sock.connect_ex(("127.0.0.1", proxy_port)) == 0:
                break
    try:
        yield f"http://127.0.0.1:{proxy_port}", out_dir
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        upstream_server.close()
        await upstream_server.wait_closed()


async def test_proxy_records_a_request_and_streams_the_response(
    proxy_and_upstream,
) -> None:
    """A captured pair must contain the request body and the SSE transcript."""
    base_url, out_dir = proxy_and_upstream

    async with httpx2.AsyncClient(timeout=httpx2.Timeout(30.0)) as client:
        async with client.stream(
            "POST",
            f"{base_url}/v1/messages",
            content=REQUEST_BODY.encode("utf-8"),
            headers={"content-type": "application/json"},
        ) as response:
            assert response.status_code == 200
            assert response.headers["content-type"] == "text/event-stream"
            received = b"".join([chunk async for chunk in response.aiter_bytes()])

    # The client saw the stream unaltered.
    assert received.decode("utf-8") == SSE_EVENTS

    captured = sorted(out_dir.glob("*.json"))
    assert len(captured) == 1
    record = json.loads(captured[0].read_text(encoding="utf-8"))

    assert record["request"]["method"] == "POST"
    assert record["request"]["url"].endswith("/v1/messages")
    assert record["request"]["body"] == REQUEST_BODY
    assert record["request_headers"]["content-type"] == "application/json"

    assert record["response"]["status_code"] == 200
    assert record["response"]["headers"]["content-type"] == "text/event-stream"

    # The raw event text, not a re-serialised version of it.
    assert record["sse"] == SSE_EVENTS
    assert record["response"]["body"] == SSE_EVENTS


async def test_the_recorded_pair_is_json_shaped(proxy_and_upstream) -> None:
    """The file on disk carries the four keys the corpus format names."""
    base_url, out_dir = proxy_and_upstream

    async with httpx2.AsyncClient(timeout=httpx2.Timeout(30.0)) as client:
        async with client.stream(
            "POST",
            f"{base_url}/v1/messages",
            content=REQUEST_BODY.encode("utf-8"),
            headers={"content-type": "application/json"},
        ) as response:
            await response.aread()

    record = json.loads(next(out_dir.glob("*.json")).read_text(encoding="utf-8"))
    assert set(record) == {"request", "request_headers", "response", "sse"}
    assert set(record["request"]) == {"method", "url", "body"}
    assert set(record["response"]) == {"status_code", "headers", "body"}


async def test_each_exchange_gets_its_own_file(proxy_and_upstream) -> None:
    """Two requests are two files, numbered in order."""
    base_url, out_dir = proxy_and_upstream

    async with httpx2.AsyncClient(timeout=httpx2.Timeout(30.0)) as client:
        for _ in range(2):
            async with client.stream(
                "POST",
                f"{base_url}/v1/messages",
                content=REQUEST_BODY.encode("utf-8"),
                headers={"content-type": "application/json"},
            ) as response:
                await response.aread()

    captured = sorted(out_dir.glob("*.json"))
    assert [path.name for path in captured] == ["0001.json", "0002.json"]


async def test_credentials_are_redacted_in_the_recording_but_forwarded_intact(
    proxy_and_upstream,
) -> None:
    """A live token must not reach the corpus, and must still authenticate."""
    base_url, out_dir = proxy_and_upstream
    RECEIVED_HEADERS.clear()
    secret = "Bearer sk-ant-do-not-commit-me"

    async with httpx2.AsyncClient(timeout=httpx2.Timeout(30.0)) as client:
        async with client.stream(
            "POST",
            f"{base_url}/v1/messages",
            content=REQUEST_BODY.encode("utf-8"),
            headers={
                "content-type": "application/json",
                "authorization": secret,
                "x-api-key": "sk-another-secret",
            },
        ) as response:
            await response.aread()

    # The upstream saw the real credentials -- the proxy forwards them.
    forwarded = RECEIVED_HEADERS[-1]
    assert forwarded["authorization"] == secret
    assert forwarded["x-api-key"] == "sk-another-secret"

    # The corpus does not.
    record = json.loads(next(out_dir.glob("*.json")).read_text(encoding="utf-8"))
    assert record["request_headers"]["authorization"] == "<redacted>"
    assert record["request_headers"]["x-api-key"] == "<redacted>"
    assert secret not in json.dumps(record)
    assert "sk-another-secret" not in json.dumps(record)
    # A header that is not a credential survives.
    assert record["request_headers"]["content-type"] == "application/json"


async def test_an_absolute_form_target_is_refused(proxy_and_upstream) -> None:
    """A target naming another host must never be forwarded."""
    base_url, _out_dir = proxy_and_upstream
    host, port = base_url.removeprefix("http://").split(":")
    RECEIVED_HEADERS.clear()

    reader, writer = await asyncio.open_connection(host, int(port))
    writer.write(
        b"GET http://elsewhere.example/steal HTTP/1.1\r\n"
        b"Host: elsewhere.example\r\n\r\n"
    )
    await writer.drain()
    status_line = await reader.readline()
    writer.close()

    assert b"400" in status_line
    # The upstream never saw it.
    assert RECEIVED_HEADERS == []


async def test_a_network_path_target_is_refused(proxy_and_upstream) -> None:
    """``//host/path`` names a host too, and is refused the same way."""
    base_url, _out_dir = proxy_and_upstream
    host, port = base_url.removeprefix("http://").split(":")
    RECEIVED_HEADERS.clear()

    reader, writer = await asyncio.open_connection(host, int(port))
    writer.write(b"GET //elsewhere.example/steal HTTP/1.1\r\nHost: x\r\n\r\n")
    await writer.drain()
    status_line = await reader.readline()
    writer.close()

    assert b"400" in status_line
    assert RECEIVED_HEADERS == []


async def test_every_query_value_is_redacted(proxy_and_upstream) -> None:
    """No query value reaches the corpus, whatever the parameter is called.

    A name-based check is not a check: the upstream chooses the name, and
    a name can be percent-encoded to slip past one.
    """
    base_url, out_dir = proxy_and_upstream
    query = "api_key=secret-one&api%5Fke%79=secret-two&jwt=secret-three&plain=x"

    async with httpx2.AsyncClient(timeout=httpx2.Timeout(30.0)) as client:
        async with client.stream(
            "POST",
            f"{base_url}/v1/messages?{query}",
            content=REQUEST_BODY.encode("utf-8"),
            headers={"content-type": "application/json"},
        ) as response:
            await response.aread()

    record = json.loads(next(out_dir.glob("*.json")).read_text(encoding="utf-8"))
    recorded = json.dumps(record)
    for secret in ("secret-one", "secret-two", "secret-three"):
        assert secret not in recorded
    # The names survive -- they describe the request, not the credential.
    assert "api_key=" in record["request"]["url"]
    assert "api%5Fke%79=" in record["request"]["url"]
    assert "jwt=" in record["request"]["url"]
    # Every value goes, including the one that looks harmless.
    assert record["request"]["url"].count("<redacted>") == 4


async def test_the_output_directory_and_files_are_private(proxy_and_upstream) -> None:
    """A corpus that can carry live traffic is not world-readable."""
    base_url, out_dir = proxy_and_upstream

    async with httpx2.AsyncClient(timeout=httpx2.Timeout(30.0)) as client:
        async with client.stream(
            "POST",
            f"{base_url}/v1/messages",
            content=REQUEST_BODY.encode("utf-8"),
            headers={"content-type": "application/json"},
        ) as response:
            await response.aread()

    captured = next(out_dir.glob("*.json"))
    assert oct(out_dir.stat().st_mode)[-3:] == "700"
    assert oct(captured.stat().st_mode)[-3:] == "600"
    # No temporary file is left behind.
    assert list(out_dir.glob("*.tmp")) == []


def test_an_existing_loose_output_directory_is_made_private(tmp_path: Path) -> None:
    """A directory left over from an earlier run is repaired, not trusted.

    ``mkdir(mode=...)`` cannot change the mode of a directory that
    already exists, so a capture directory that was created loosely by
    something else would stay readable. The recorder forces it back.
    """
    out_dir = tmp_path / "corpus"
    out_dir.mkdir()
    os.chmod(out_dir, 0o755)

    Recorder(out_dir=out_dir)

    assert oct(out_dir.stat().st_mode)[-3:] == "700"


def test_a_capture_inside_the_repository_is_refused_without_acknowledgement() -> None:
    """A capture that lands in the tracked tree needs a deliberate choice."""
    inside = REPO_ROOT / "docs" / "fixtures" / "capture-under-test"

    assert _is_inside_repo(inside)
    refusal = _output_location_error(inside, acknowledged=False)
    assert refusal is not None
    assert "--acknowledge-synthetic-traffic" in refusal


def test_the_acknowledgement_lets_the_capture_proceed() -> None:
    """Confirming the traffic is synthetic is what unblocks it."""
    inside = REPO_ROOT / "docs" / "fixtures" / "capture-under-test"

    assert _output_location_error(inside, acknowledged=True) is None


def test_a_capture_outside_the_repository_needs_no_acknowledgement(
    tmp_path: Path,
) -> None:
    """A private directory outside the repository is the documented home."""
    assert not _is_inside_repo(tmp_path)
    assert _output_location_error(tmp_path, acknowledged=False) is None


def test_the_refusal_stops_the_proxy_before_it_serves() -> None:
    """The guard runs before anything binds a port."""
    from record_llm_corpus import main

    inside = REPO_ROOT / "docs" / "fixtures" / "capture-under-test"
    with pytest.raises(SystemExit) as excinfo:
        main(
            [
                "--listen",
                "127.0.0.1:1",
                "--upstream",
                "https://example.invalid",
                "--out",
                str(inside),
            ]
        )
    assert excinfo.value.code == 2
