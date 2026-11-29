# FastEmbed Setup Guide

**Date**: 2026-02-03 (FastEmbed-only as of 2026-10-17)

**Purpose**: Set up FastEmbed for embeddings. llama-server (llama.cpp) is the only local HTTP provider.

**📊 Visual Aids Available**: See \] for comprehensive system diagrams.

______________________________________________________________________

## Quick Overview

### Architecture at a Glance

See `diagrams/EMBEDDING_ARCHITECTURE.md` for the canonical architecture diagram.

### Provider Selection Decision Tree

See `diagrams/EMBEDDING_ARCHITECTURE.md` for the canonical provider selection diagram.

______________________________________________________________________

## Quick Start

### Option 1: FastEmbed (Production) ⭐ RECOMMENDED

**Installation**:

```bash
# FastEmbed is already installed as a core dependency
# No additional installation needed!

# Verify it works
python -c "from fastembed import SentenceTransformer; print('✅ FastEmbed available')"
```

**Usage**:

```python
from mahavishnu.core.embeddings_oneiric import get_embeddings_with_oneiric

# Auto-load configuration from settings/mahavishnu.yaml
embeddings = await get_embeddings_with_oneiric(["hello", "world"])

print(f"Generated {len(embeddings)} embeddings")
print(f"Dimension: {len(embeddings[0])}")
```

**Configuration**:

```yaml
# In settings/mahavishnu.yaml
embeddings:
  provider: fastembed
  model: BAAI/bge-small-en-v1.5
  batch_size: 32
```

______________________________________________________________________

### Option 2: Cloud: OpenAI API (high quality)

**Installation**:

```bash
# Set OpenAI API key
export MAHAVISHNU_EMBEDDINGS_OPENAI_API_KEY=sk-...
```

**Usage**:

```yaml
# In settings/mahavishnu.yaml
embeddings:
  provider: openai
  model: text-embedding-3-large
```

```python
from mahavishnu.core.embeddings import EmbeddingProvider
from mahavishnu.core.embeddings_oneiric import (
    get_embeddings_with_oneiric,
    EmbeddingConfig,
)

config = EmbeddingConfig(provider=EmbeddingProvider.OPENAI)
embeddings = await get_embeddings_with_oneiric(["hello", "world"], config)
```

______________________________________________________________________

## Configuration Examples

### Oneiric Configuration Loading Pattern

Mahavishnu uses a **layered configuration loading** pattern (Oneiric):

See `diagrams/EMBEDDING_ARCHITECTURE.md` for the canonical layered-config diagram.

**Priority Order** (higher overrides lower):

1. ✅ **Environment Variables** (highest priority)
2. ✅ **settings/local.yaml** (local development)
3. ✅ **settings/mahavishnu.yaml** (committed defaults)
4. ✅ **Pydantic defaults** (fallback)

______________________________________________________________________

### Production: FastEmbed (default)

```yaml
# settings/mahavishnu.yaml
embeddings:
  provider: fastembed
  model: BAAI/bge-small-en-v1.5
  batch_size: 32
  enable_cache: true
```

### Development: FastEmbed (local, private)

```yaml
# settings/mahavishnu.yaml
embeddings:
  provider: fastembed
  model: BAAI/bge-small-en-v1.5
  batch_size: 32
```

### Cloud: OpenAI API (high quality)

```yaml
# settings/mahavishnu.yaml
embeddings:
  provider: openai
  model: text-embedding-3-large
  # Set API key via environment:
  # export MAHAVISHNU_EMBEDDINGS_OPENAI_API_KEY=sk-...
```

`text-embedding-3-large` is 3072-wide natively. The fleet's index width is
1024, reached by sending `dimensions: 1024` on the request — 3-large is
Matryoshka-trained, so it truncates to any width. A 3072-wide float32
vector exceeds pgvector's 2000-dimension index cap, so the row ingests
and then fails at `CREATE INDEX`. See
[`docs/plans/2026-11-19-fleet-standardisation.md`](plans/2026-11-19-fleet-standardisation.md).

______________________________________________________________________

## Programmatic Usage

### Basic Usage

```python
from mahavishnu.core.embeddings_oneiric import get_embeddings_with_oneiric

# Auto-load configuration from Oneiric
embeddings = await get_embeddings_with_oneiric(
    [
        "Hello world",
        "Mahavishnu MCP orchestrator",
    ]
)

print(f"Generated {len(embeddings)} embeddings of dimension {len(embeddings[0])}")
```

### With Specific Provider

```python
from mahavishnu.core.embeddings import EmbeddingProvider
from mahavishnu.core.embeddings_oneiric import (
    EmbeddingConfig,
    get_embeddings_with_oneiric,
)

# Use FastEmbed for development
config = EmbeddingConfig(
    provider=EmbeddingProvider.FASTEMBED,
    model="BAAI/bge-small-en-v1.5",
)

embeddings = await get_embeddings_with_oneiric(["hello"], config)
```

### Oneiric Adapter (for MCP Tools)

```python
from mahavishnu.core.embeddings_oneiric import OneiricEmbeddingsAdapter

# Initialize with config
adapter = OneiricEmbeddingsAdapter()

# Generate embeddings
embeddings = await adapter.embed(["Hello", "World"])

# Single text embedding
embedding = await adapter.embed_single("Hello World")

# Get provider info
info = adapter.get_provider_info()
print(f"Using: {info['provider']} with model {info['model']}")
```

______________________________________________________________________

## MCP Tool Integration

### Add Embeddings to MCP Server

```python
# In mahavishnu/mcp/server_core.py
from mahavishnu.core.embeddings_oneiric import mcp_tool_get_embeddings


@mcp.tool()
async def get_embeddings(
    texts: list[str],
    provider: str | None = None,
    model: str | None = None,
) -> dict:
    """Generate embeddings for texts using configured provider.

    Args:
        texts: List of text strings to embed
        provider: Override provider (fastembed, openai)
        model: Override model name

    Returns:
        Dictionary with embeddings and metadata
    """
    return await mcp_tool_get_embeddings(texts, provider, model)
```

### Usage from MCP Client

```bash
# Call the tool
mahavishnu mcp call get_embeddings \
    --texts '["Hello world", "Mahavishnu orchestrator"]' \
    --provider fastembed
```

______________________________________________________________________

## Model Comparison

### Model Dimensions & Quality Visualization

See `diagrams/EMBEDDING_ARCHITECTURE.md` for the canonical model dimension chart.

**� Dimension Guide:**

- **384-d**: Fastest, good for quick similarity matching
- **768-d**: Balanced speed/quality, good for most use cases
- **1024-d**: High quality, better for nuanced semantic search
- **1536-3072-d**: Best quality, ideal for complex reasoning tasks

### Comparison Table

| Model | Dimension | Speed | Quality | Best For |
|-------|-----------|-------|---------|----------|
| **FastEmbed** | | | | | |
| - BAAI/bge-small-en-v1.5 | 384 | ⭐⭐⭐ | ⭐⭐ | Production, fast |
| - BAAI/bge-base-en-v1.5 | 768 | ⭐⭐ | ⭐⭐⭐ | Better quality |
| - BAAI/bge-large-en-v1.5 | 1024 | ⭐ | ⭐⭐⭐⭐ | Best quality |
| **OpenAI** | | | | | |
| - text-embedding-3-small | 1536 | ⭐⭐⭐ | ⭐⭐⭐⭐ | Cheaper |
| - text-embedding-3-large | 3072 | ⭐ | ⭐⭐⭐⭐ | Fleet standard; request `dimensions: 1024` |

______________________________________________________________________

## Troubleshooting

### FastEmbed: Model Download Slow on First Use

**Issue**: First embedding generation is slow while downloading model

**Solution**: Pre-download model

```python
from fastembed import SentenceTransformer

# Download model during deployment
model = SentenceTransformer("BAAI/bge-small-en-v1.5")
# Model is now cached for future use
```

### OpenAI: API Key Not Found

**Issue**: OpenAI provider says API key not found

**Solution**: Set environment variable

```bash
export OPENAI_API_KEY=sk-...
export MAHAVISHNU_EMBEDDINGS_OPENAI_API_KEY=sk-...
```

______________________________________________________________________

## Performance Benchmarks

### Visual Performance Comparison

See `diagrams/EMBEDDING_ARCHITECTURE.md` for the canonical benchmark chart.

**📊 Key Insights:**

- 🟢 **FastEmbed**: Fastest local provider
- 🔵 **OpenAI**: Cloud-based, highest quality

### Detailed Benchmarks (Intel Mac x86_64)

On Intel Mac (x86_64):

| Provider | Init Time | First Embed | Subsequent | Batch (32) |
|----------|-----------|------------|------------|------------|
| **FastEmbed** | 0.5s | 50ms | 20ms | 600ms |
| **OpenAI** | 0s | 300ms | 250ms | 6s |

______________________________________________________________________

## Migration from sentence-transformers

### Before (incompatible)

```python
from sentence_transformers import SentenceTransformer

model = SentenceTransformer("all-MiniLM-L6-v2")
embeddings = model.encode(["hello", "world"])
```

### After (FastEmbed)

```python
from mahavishnu.core.embeddings_oneiric import get_embeddings_with_oneiric

embeddings = await get_embeddings_with_oneiric(["hello", "world"])
```

### After (FastEmbed)

```python
from mahavishnu.core.embeddings_oneiric import (
    get_embeddings_with_oneiric,
    EmbeddingConfig,
    EmbeddingProvider,
)

config = EmbeddingConfig(provider=EmbeddingProvider.FASTEMBED)
embeddings = await get_embeddings_with_oneiric(["hello", "world"], config)
```

______________________________________________________________________

## Environment Variables

All embedding configuration can be overridden via environment variables:

```bash
# Provider selection
export MAHAVISHNU_EMBEDDINGS_PROVIDER=fastembed
export MAHAVISHNU_EMBEDDINGS_MODEL=BAAI/bge-base-en-v1.5

# OpenAI
export MAHAVISHNU_EMBEDDINGS_OPENAI_API_KEY=sk-...
export MAHAVISHNU_EMBEDDINGS_OPENAI_MODEL=text-embedding-3-large

# Performance
export MAHAVISHNU_EMBEDDINGS_BATCH_SIZE=64
export MAHAVISHNU_EMBEDDINGS_ENABLE_CACHE=true
```

______________________________________________________________________

## Summary

✅ **FastEmbed**: Production-ready, cross-platform, fast
✅ **OpenAI**: Cloud-based, best quality, simple API

**Recommendation**: Use FastEmbed for production.

______________________________________________________________________

**Last Updated**: 2026-02-02
**Status**: ✅ Ready to use
