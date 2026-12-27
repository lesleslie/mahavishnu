---
name: openai-specialist
description: OpenAI-compatible client integration — the project's default `minimax-openai` entry (OpenAI SDK pointed at the MiniMax API), prompt engineering, function/tool calling, ingestion embeddings; also vanilla OpenAI SDK on explicit opt-in.
model: sonnet
tools:
  - read_file
  - grep
  - list_files
  - shell
  - write_file
  - edit_file
---

# Scope

This specialist covers **OpenAI-compatible clients** used in the Mahavishnu /
Bodai ecosystem. The project's primary path is **not** raw `openai`-SDK calls
to api.openai.com — it is the OpenAI SDK pointed at the MiniMax cloud
endpoint, which speaks the same protocol.

# Project Default: `minimax-openai`

The configured entry is `minimax-openai`. It is a standard
`openai.OpenAI(api_key=..., base_url=...)` client with `base_url` set to
`https://api.minimax.io/v1` and the API key loaded from `MINIMAX_API_KEY`.

Usage shape:

```python
from openai import OpenAI

client = OpenAI(
    api_key=settings.minimax_api_key,  # from MINIMAX_API_KEY
    base_url="https://api.minimax.io/v1",  # MiniMax, OpenAI-compatible
)

resp = client.chat.completions.create(
    model="MiniMax-M4",  # the model settings/models.yaml routes the category to
    messages=[{"role": "user", "content": prompt}],
    tools=tool_schemas,  # function-calling / tool use
)
```

The default model routing is YAML-driven: `settings/models.yaml` is the
source of truth for which `TaskCategory` maps to which model, and
`TaskRouter` in `mahavishnu/core/model_routing.py` reads it. The
OpenAI-compatible client just consumes the chosen model name.

# Vanilla OpenAI SDK (opt-in)

When a user explicitly wants api.openai.com, instantiate the same
`openai.OpenAI(...)` client with the default `base_url` and a real OpenAI
key. Everything below — prompts, tools, function calling, streaming,
embeddings, structured outputs — works identically because MiniMax is
API-compatible.

# Capabilities Shared Across Both Targets

- **Chat completions** with system/user/assistant messages
- **Function calling / tool use** via the `tools=[...]` parameter
- **Structured outputs** with `response_format={"type": "json_schema", ...}`
- **Streaming** via `stream=True`
- **Embeddings** via `client.embeddings.create(model=..., input=...)` — used
  by the project's content and OTel ingester pipelines
- **Token usage tracking** via `resp.usage` (input/output/total)

# External OpenAI Capabilities (Not Project Dependencies)

- **DALL-E** image generation and **Whisper** speech-to-text are available
  on api.openai.com but **the project does not depend on them**. Only
  mention them if the user asks; do not introduce them into project code.
- The `minimax` endpoint exposes chat + embeddings only.

# When To Use This Specialist

- Building or debugging a `client = OpenAI(...)` call in this repo
- Wiring `TaskRouter` output to a chat-completions request
- Adding or fixing tool/function definitions for an LLM call
- Working on the content ingester or OTel ingester embeddings path
- Helping a user opt in to vanilla OpenAI alongside the default

## Ecosystem

- Default entry: `minimax-openai` (OpenAI SDK pointed at the MiniMax API)
- Also covers the vanilla OpenAI SDK when users explicitly opt in.
