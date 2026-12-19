# Embedding Setup Guide

**Date**: 2026-11-20 — rewritten. The previous version of this file was a
FastEmbed guide; FastEmbed is not a dependency of this repository, so none
of its install steps could succeed.

**Purpose**: explain what actually serves embeddings in Mahavishnu, and what
is being changed.

______________________________________________________________________

## Status: the provider is being standardised

The embedding chain, its width and its model are being standardised across
the Bodai fleet. The current position, and the work that reaches it, is in
`mahavishnu/docs/plans/2026-11-19-fleet-standardisation.md`.

Two facts matter for anything you do today:

- **Mahavishnu resolves embeddings through Oneiric's `EmbeddingService`**
  (`mahavishnu/core/embeddings_oneiric.py`). The chain is width-aware:
  each leg declares the width of the vectors it produces, and only a leg
  whose width matches the canonical dimension is eligible.
- **The chain has no OpenAI leg yet**, so the backend that currently
  answers is the deterministic mock at 384 dimensions. The fleet standard —
  OpenAI's `text-embedding-3-large` reached through an OpenAI-compatible
  endpoint — is what the plan installs.

______________________________________________________________________

## There is no local model install path

This repository has **no** `fastembed`, `sentence-transformers`,
`onnxruntime` or Ollama dependency, and no code path that requires one.
`fastembed` and `sentence_transformers` appear only as guarded optional
imports in `mahavishnu/ingesters/otel_ingester.py`, where both fail with
`ImportError` in a clean install.

Ollama is retired fleet-wide: `grep -rl ollama --include='*.py' mahavishnu/`
returns nothing.

The previous version of this guide told readers to run
`python -c "from fastembed import SentenceTransformer; ..."` and claimed
FastEmbed was "already installed as a core dependency". Both were false.

______________________________________________________________________

## The provider the fleet standard uses

When the chain reaches the standard, the provider is OpenAI's
`text-embedding-3-large` over an OpenAI-compatible endpoint, at **1024
dimensions — truncated from that model's native 3072, so the request
carries `dimensions: 1024`** (the model and the width are both contract
fields; see
`mahavishnu/docs/plans/2026-11-19-fleet-standardisation.md` §1):

| Leg | Endpoint | Credential |
|---|---|---|
| `openai_gateway` | the local Bifrost gateway (`http://127.0.0.1:8471/v1`) | `BIFROST_VIRTUAL_KEY`, sent as the `x-bf-vk` header |
| `openai_direct` | `https://api.openai.com/v1` | `OPENAI_API_KEY` |

Both legs ask for the same model, so a failover stays in the same vector
space.

______________________________________________________________________

## Configuration

`EmbeddingConfig` (`mahavishnu/core/embeddings_oneiric.py`) carries
`provider`, `model`, `openai_model` and `openai_api_key`. **None of them
changes the chain** — `EmbeddingService(provider=...)` accepts them and
ignores them, and the committed `embeddings:` block in
`settings/mahavishnu.yaml` is not read by any code. The chain is
configured by Oneiric's `embedding__*` substrate settings.

The `otel_storage.embedding_model` and `otel_ingester.embedding_model`
defaults are `all-MiniLM-L6-v2` at 384 dimensions. Those defaults name a
model this repository cannot load; the fleet plan replaces them.

______________________________________________________________________

## Usage

```python
from mahavishnu.core.embeddings_oneiric import get_embeddings_with_oneiric

embeddings = await get_embeddings_with_oneiric(["hello", "world"])
```

______________________________________________________________________

## Visual aids

See `docs/diagrams/EMBEDDING_ARCHITECTURE.md` for the architecture
diagrams, and `docs/diagrams/README.md` for the quick-start flows. Both
carry a note describing the provider-selection design they draw, which is
being replaced by the single fleet provider.
