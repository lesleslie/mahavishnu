# Content Ingestion with Mahavishnu

Complete guide for ingesting blogs, webpages, and books into your knowledge ecosystem.

## Overview

Mahavishnu's content ingestion pipeline integrates with your existing MCP servers to:

1. **Fetch** content from URLs or local files
2. **Extract** and clean text from webpages, PDFs, EPUBs
3. **Generate** embeddings with the fleet Oneiric client
   (`text-embedding-3-large`, 1024 dimensions)
4. **Store** in Akosha knowledge graph with semantic search
5. **Index** in Crackerjack for similarity search
6. **Track** ingestion history in Session-Buddy

## Installation

Install with ingestion extras:

```bash
# Install with content ingestion support
uv pip install -e ".[ingestion]"

# Or install specific dependencies
uv pip install pypdf ebooklib
```

## Quick Start

### Ingest a Blog Post

```bash
# Embeddings resolve through the fleet oneiric configuration
# (text-embedding-3-large at 1024 dimensions when a credential is set)
mahavishnu ingest url https://blog.example.com/post
```

### Ingest a PDF Book

```bash
# Ingest a PDF document
mahavishnu ingest file documents/report.pdf

# Ingest an EPUB ebook
mahavishnu ingest file library/book.epub
```

### Batch Ingestion

```bash
# Create a file with URLs (one per line)
cat > urls.txt << EOF
https://blog1.example.com/post1
https://blog2.example.com/post2
https://docs.example.com/guide
EOF

# Ingest all URLs in parallel
mahavishnu ingest batch urls.txt

# Use 10 parallel workers
mahavishnu ingest batch urls.txt --parallel 10
```

## CLI Commands

### `ingest url`

Ingest content from a URL.

```bash
mahavishnu ingest url <URL> [OPTIONS]
```

**Options:**

- `--provider, -p`: Deprecated provider hint (accepted and ignored)
- `--chunk-size, -c`: Maximum characters per chunk (default: 1000)
- `--chunk-overlap, -o`: Character overlap between chunks (default: 200)
- `--output, -d`: Output directory (default: "ingested")

### `ingest file`

Ingest content from a local file.

```bash
mahavishnu ingest file <PATH> [OPTIONS]
```

**Supported Formats:**

- PDF (`.pdf`)
- EPUB (`.epub`)
- Markdown (`.md`, `.markdown`)
- Text (`.txt`, `.text`)

**Options:**

- `--provider, -p`: Deprecated provider hint (ignored)
- `--chunk-size, -c`: Maximum characters per chunk
- `--chunk-overlap, -o`: Character overlap between chunks

### `ingest batch`

Ingest multiple URLs from a file.

```bash
mahavishnu ingest batch <FILE> [OPTIONS]
```

**Options:**

- `--provider, -p`: Deprecated provider hint (ignored)
- `--parallel, -n`: Number of parallel ingestions (default: 5)

### `ingest stats`

Show ingestion system status.

```bash
mahavishnu ingest stats
```

## Python API Usage

### Basic Ingestion

```python
import asyncio
from mahavishnu.ingesters.content_ingester import ContentIngester


async def main():
    # Create ingester
    ingester = ContentIngester()

    async with ingester:
        # Ingest a URL
        result = await ingester.ingest_url("https://blog.example.com/post")

        if result.success:
            print(f"Ingested: {result.title}")
            print(f"Chunks: {result.chunk_count}")
        else:
            print(f"Failed: {result.error}")


asyncio.run(main())
```

### Batch Ingestion

```python
import asyncio
from mahavishnu.ingesters.content_ingester import ContentIngester


async def main():
    urls = [
        "https://blog1.com/post1",
        "https://blog2.com/post2",
        "https://blog3.com/post3",
    ]

    ingester = ContentIngester()

    async with ingester:
        # Ingest all URLs in parallel
        results = await ingester.batch_ingest_urls(urls)

        # Report results
        for result in results:
            if result.success:
                print(f"✅ {result.title}")
            else:
                print(f"❌ {result.source}: {result.error}")


asyncio.run(main())
```

### Custom Configuration

```python
from mahavishnu.ingesters.content_ingester import ContentIngester

# Custom chunking for technical documentation
ingester = ContentIngester(
    chunk_size=2000,  # Larger chunks for detailed content
    chunk_overlap=400,  # More overlap for context
    output_dir="knowledge_base",  # Custom output directory
)

async with ingester:
    result = await ingester.ingest_file("technical_guide.pdf")
```

## Architecture

### Content Flow

```
┌─────────────┐    ┌──────────────┐    ┌─────────────┐
│   Source     │───>│  Ingester    │───>│  Chunks      │
│  URL/File    │    │  (async)     │    │  (overlap)   │
└─────────────┘    └──────────────┘    └──────┬──────┘
                                              │
                                              v
┌─────────────────────────────────────────────────────────────────────────┐
│                                                             │
│  ┌──────────────┐    ┌─────────────┐    ┌──────────────┐│
│  │  Embeddings  │───>│    Akosha   │    │ Crackerjack  ││
│  │  (vectors)   │    │  (KG+search) │    │  (semantic)   ││
│  └──────────────┘    └─────────────┘    └──────────────┘│
│                                                             │
│  ┌──────────────┐                                           │
│  │Session-Buddy│                                           │
│  │  (tracking)  │                                           │
│  └──────────────┘                                           │
└─────────────────────────────────────────────────────────────────────────┘
```

### Integration Points

| Component | Purpose | MCP Server |
|-----------|---------|-------------|
| **Web Reader** | Fetch web content, convert to markdown | web_reader (localhost:8699) |
| **Akosha** | Generate embeddings, store in knowledge graph | akosha (localhost:8682) |
| **Crackerjack** | Index files for semantic search | crackerjack (localhost:8676) |
| **Session-Buddy** | Track ingestion history | session-buddy (localhost:8678) |

## Embedding Providers

Embedding backend selection is automatic: the fleet Oneiric embedding
configuration (`settings/embeddings.yaml`) selects the backend. There is no
provider selection on the ingestion CLI — `--provider` is accepted as a
deprecated, ignored hint.

### OpenAI (fleet standard)

- **Model:** `text-embedding-3-large`, requested at 1024 dimensions
- **Credential:** `MAHAVISHNU_EMBEDDINGS_OPENAI_API_KEY`
- **Provider name:** `openai` (Oneiric shared OpenAI embedding client)

### Mock fallback

Without an OpenAI credential the non-fleet probe legs (`llama_cpp`,
`minimax`, `model2vec`) are disabled and the deterministic mock fallback
runs at 1024 dimensions. Akosha's centralized embedding service is a
separate MCP provider used by the OTel trace ingester, not by content
ingestion.

## Chunking Strategy

Content is automatically split into overlapping chunks for optimal semantic search:

### Default Settings

- **Chunk size:** 1000 characters
- **Overlap:** 200 characters
- **Word boundary aware:** Splits at spaces when possible

### Custom Chunking

```bash
# Large documents (2000 chars, 400 overlap)
mahavishnu ingest url https://docs.example.com/long-doc \
  --chunk-size 2000 --chunk-overlap 400

# Small fragments (500 chars, 100 overlap)
mahavishnu ingest url https://blog.example.com \
  --chunk-size 500 --chunk-overlap 100
```

## Tips

### 1. Batch Processing

Process multiple URLs in parallel for faster ingestion:

```bash
# Use parallel flag
mahavishnu ingest batch urls.txt --parallel 10
```

### 2. Embedding Configuration

- **Embeddings:** set `MAHAVISHNU_EMBEDDINGS_OPENAI_API_KEY` to use the
  fleet OpenAI client (`text-embedding-3-large` at 1024 dimensions)
- **Fallback:** without a credential, the deterministic mock runs at 1024
  dimensions

### 3. Chunk Sizing

- **Technical docs:** Larger chunks (2000-3000 chars)
- **Blog posts:** Default (1000 chars)
- **Short articles:** Smaller chunks (500-800 chars)

### 4. Troubleshooting

If ingestion fails:

```bash
# Check MCP servers are running
mahavishnu mcp health

# Check ingestion stats
mahavishnu ingest stats

# View detailed logs
export RUST_LOG=debug
mahavishnu ingest url https://example.com
```

## Examples

See the `examples/` directory for complete working examples:

- `examples/web_ingestion_example.py` - Ingest blog posts
- `examples/book_ingestion_example.py` - Ingest PDF/EPUB books
- `examples/cli_ingestion_examples.sh` - CLI command examples

Run examples:

```bash
# Web ingestion example
python examples/web_ingestion_example.py

# Book ingestion example
python examples/book_ingestion_example.py

# CLI examples
./examples/cli_ingestion_examples.sh
```

## Searching Ingested Content

Once ingested, content is searchable through:

### Akosha Semantic Search

```python
# Via MCP tool
results = await mcp.call_tool(
    "mcp__akosha__akosha_search_all_systems", {"query": "machine learning best practices"}
)
```

### Crackerjack File Search

```python
# Via MCP tool
results = await mcp.call_tool(
    "mcp__crackerjack__crackerjack_search_semantic",
    {"query": "RAG pipeline architecture", "max_results": 10, "min_similarity": 0.7},
)
```

## Configuration

### MCP Server URLs

Content ingester connects to MCP servers at default ports:

| Server | Default URL | Configurable |
|---------|--------------|---------------|
| Akosha | http://localhost:8682/mcp | Yes |
| Crackerjack | http://localhost:8676/mcp | Yes |
| Session-Buddy | http://localhost:8678/mcp | Yes |
| Web Reader | http://localhost:8699/mcp | Yes |

To customize, create a custom ingester:

```python
from mahavishnu.ingesters.content_ingester import ContentIngester

ingester = ContentIngester(
    akosha_url="http://custom-akosha:8682/mcp",
    crackerjack_url="http://custom-crackerjack:8676/mcp",
    # ... other settings
)
```

## Performance

### Benchmarks

| Content Type | Avg Time | Throughput |
|-------------|-----------|-------------|
| Blog post (1000 words) | ~3s | ~20 posts/min |
| PDF book (100 pages) | ~15s | ~4 books/min |
| Batch (50 URLs) | ~45s | ~66 URLs/min |

Performance depends on:

- Embedding backend (OpenAI API when a credential is set; mock fallback
  otherwise)
- Network latency (for URLs)
- Document size
- Parallel worker count

## Troubleshooting

### MCP Server Not Running

```
RuntimeError: Failed to initialize ContentIngester: Connection refused
```

**Solution:** Start MCP servers

```bash
# Start Akosha
akosha mcp start

# Start Crackerjack
crackerjack mcp start

# Start Session-Buddy
session-buddy mcp start
```

### Embedding Provider Not Available

```
EmbeddingServiceError: ...
```

**Solution:** Set the fleet OpenAI embedding credential (or accept the
deterministic mock fallback):

```bash
# Fleet OpenAI embedding credential
export MAHAVISHNU_EMBEDDINGS_OPENAI_API_KEY="sk-..."
```

### File Not Found

```
❌ File not found: documents/report.pdf
```

**Solution:** Check file path

```bash
# Use absolute path
mahavishnu ingest file /full/path/to/report.pdf

# Or relative from current directory
mahavishnu ingest file ./documents/report.pdf
```

## Next Steps

After ingesting content:

1. **Search semantically** across all ingested content
2. **Build RAG pipelines** using Akosha knowledge graph
3. **Create embeddings** for your own documents
4. **Query knowledge** with natural language

See [MCP_TOOLS_SPECIFICATION.md](../mcp/MCP_TOOLS_SPECIFICATION.md) for complete tool reference.
