# Wire-format corpus

The request/response pairs the native gateway has to reproduce. Captured
from an Anthropic-format upstream with
`scripts/record_llm_corpus.py`, a disposable recording reverse proxy that
forwards every request through untouched and writes each exchange to disk
as it completes.

## Why a proxy

The retired gateway's log store kept the routing decision but never the
bodies: `content_hidden=1` on 55,544 of 55,580 recent rows, with
`raw_request` and `raw_response` empty throughout. The bodies are the
wire format, and the wire format is the thing the native gateway is
checked against. A proxy is the only way to get them.

## Format

One file per exchange, numbered from `0001.json` upward:

```json
{
  "request": {"method": "POST", "url": "...", "body": "..."},
  "request_headers": {"...": "..."},
  "response": {"status_code": 200, "headers": {"...": "..."}, "body": "..."},
  "sse": "the raw event-stream text"
}
```

- `request.body` and `response.body` are the bodies exactly as they went
  over the wire — not re-serialised. A re-serialised body is a different
  body, and the point of the corpus is that it can be replayed.
- `sse` holds the raw event-stream text for a streaming reply, and is the
  empty string for a non-streaming one. The same text is also in
  `response.body`, because the proxy tees the stream rather than choosing
  one or the other.
- `request_headers` are the headers the *client* sent, so `host` is the
  proxy's own address. `response.headers` are the headers the *upstream*
  sent, with `transfer-encoding` added for a streamed reply.

## Credentials

Credential-bearing header values are replaced with `<redacted>` before
the exchange is written: `authorization`, `x-api-key`, `cookie` and
anything whose name mentions a key, a token, a secret, a password or an
auth mechanism. The header *names* survive — that a request carried an
`authorization` header is part of the wire format — but the values do not.
The proxy forwards the real values upstream untouched; only the recording
is redacted.

## What is captured

| File | Shape | Carries |
|---|---|---|
| `0001.json` | streaming | a request with a tool definition; the SSE transcript with `message_start`, `content_block_start` and the `input_json` delta for the tool call |
| `0002.json` | non-streaming | the same request; the tool-use block whole, in a JSON body |
| `0003.json` | streaming | the follow-up: the assistant's `tool_use` block and the user's `tool_result` block, with the model's answer |

Together they are one full Anthropic tool round trip: request with tools,
response carrying `tool_use`, request carrying `tool_result`, response.

## Reproducing

```bash
python scripts/record_llm_corpus.py --listen 127.0.0.1:8472 \
    --upstream https://api.minimax.io/anthropic \
    --out docs/fixtures/llm-routing-corpus/wire-format
```

Point a client at `http://127.0.0.1:8472` instead of the upstream and
exercise it; every exchange lands in the output directory as it happens.
