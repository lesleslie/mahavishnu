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
`docs/plans/2026-11-19-fleet-standardisation.md`.

Two facts matter for anything you do today:

- **Mahavishnu resolves embeddings through Oneiric's `EmbeddingService`**
  (`mahavishnu/core/embeddings.py`, configured by
  `mahavishnu/core/embeddings_oneiric.py`). The local `EmbeddingService`
  wires Mahavishnu's layered `EmbeddingConfig` into Oneiric's settings.
- **With an OpenAI credential configured**
  (`MAHAVISHNU_EMBEDDINGS_OPENAI_API_KEY`), that configuration drives
  Oneiric's shared `OpenAIEmbeddingAdapter` with the fleet model and
  width: `text-embedding-3-large` at **1024 dimensions**. Without a
  credential, the non-fleet probe legs are disabled and the deterministic
  mock fallback runs at 1024 dimensions.

______________________________________________________________________

## There is no local model install path

This repository has **no** `fastembed`, `onnxruntime` or Ollama
dependency, and no code path that requires one. `sentence_transformers`
appears only as a guarded optional import in
`mahavishnu/ingesters/otel_ingester.py`, where it fails with `ImportError`
in a clean install. The always-unavailable `fastembed` leg that used to
live in the OTel ingester has been removed.

Ollama is retired fleet-wide: `grep -rl ollama --include='*.py' mahavishnu/`
returns nothing.

The previous version of this guide told readers to run
`python -c "from fastembed import SentenceTransformer; ..."` and claimed
FastEmbed was "already installed as a core dependency". Both were false.

______________________________________________________________________

## The provider the fleet standard uses

The fleet standard is OpenAI's `text-embedding-3-large` at **1024
dimensions — truncated from that model's native 3072, so the request
carries `dimensions: 1024`** (the model and the width are both contract
fields; see
`docs/plans/2026-11-19-fleet-standardisation.md` §1). The
direct OpenAI leg is the live one; the retired Bifrost gateway is gone.

| Leg | Endpoint | Credential |
|---|---|---|
| `openai_direct` | `https://api.openai.com/v1` | `MAHAVISHNU_EMBEDDINGS_OPENAI_API_KEY` |

______________________________________________________________________

## Configuration

`EmbeddingConfig` (`mahavishnu/core/embeddings_oneiric.py`) carries the
fleet fields:

- `model` — `text-embedding-3-large`
- `dimensions` — `1024`
- `openai_api_key` — optional credential
- `batch_size` — `32`

It is layered in order from model defaults, `settings/mahavishnu.yaml`,
`settings/embeddings.yaml` (`embeddings:` section), `settings/local.yaml`,
and `MAHAVISHNU_EMBEDDINGS_*` environment variables. Paths resolve from
the repository, not the process working directory.

These fields are live: `model`, `dimensions`, `batch_size` and
`openai_api_key` map onto Oneiric's `OpenAIEmbeddingSettings`, and
`dimensions` also sets the deterministic mock fallback width via
Oneiric's `EmbeddingSettings.mock_dimension`. Non-fleet probe legs
(`llama_cpp`, `minimax`, `model2vec`) are disabled by default so a
no-credential fallback cannot return a non-1024 width; any probed leg
whose width differs from the fleet width is rejected in favour of the
mock fallback. The old dead fields `provider`, `openai_model` and
`enable_cache` have been removed; `--provider` on the ingestion CLI is
accepted for backward compatibility and ignored.

The `otel_ingester.embedding_model` default in
`settings/mahavishnu.yaml` is `all-MiniLM-L6-v2` at 384 dimensions.
That default names a model this repository cannot load; the fleet plan
replaces it.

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
