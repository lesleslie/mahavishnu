# Data Ingestion Pipelines

## Content Ingestion

Ingest web content, blogs, and books into the knowledge ecosystem.

**Ingester**: `mahavishnu/ingesters/content_ingester.py`

**Supported Types**:

- Webpages (delegated to `web_reader` MCP server on port 8699)
- Blogs (RSS/Atom feeds)
- Books (PDF via pypdf, EPUB via ebooklib)

**Quality Evaluation**: `mahavishnu/ingesters/quality_scorer.py`

- Scores for readability, technical depth, completeness and relevance,
  on a 0.0–1.0 scale
- Reports `technical_precision` — the share of a document's code
  blocks that parse — when the document carries code that can be
  measured
- Every ingested document is scored, and the report travels with the
  content into Akosha metadata and into the ingestion result
- **Nothing is rejected on the strength of the score.** The weights are
  calibrated against a corpus of ten human-labelled samples, which is a
  direction and not a calibration — see
  [`data/ml/CORPUS_STATE.md`](../../data/ml/CORPUS_STATE.md)

### Quality Drift

An ingestion run scores every document it ingests, so it knows the
distribution of what it brought in. `mahavishnu ingest batch` reports
that distribution — the number of documents scored, their mean score,
the variance and the range — and `ContentIngester.get_quality_drift()`
returns the same figures to a caller that wants them in code.

Pass a baseline and the run says whether the distribution has moved
away from it: the mean dropping more than 0.10, or the variance
exceeding 1.5x the baseline, is reported as drift.

### Usage

```bash
mahavishnu ingest url "https://example.com"
mahavishnu ingest file ~/Documents/book.pdf
mahavishnu ingest batch urls.txt
mahavishnu ingest batch urls.txt --baseline-mean 0.7
mahavishnu ingest stats
```

The ingester takes its configuration from its constructor
(`create_content_ingester` in `mahavishnu/ingesters/content_ingester.py`),
not from a settings group — there is no `ingestion:` block in
`settings/mahavishnu.yaml`.

## OpenTelemetry Trace Ingestion

Ingest and semantically search OpenTelemetry traces.

**Ingester**: `mahavishnu/ingesters/otel_ingester.py`

**Storage Options**:

- **DuckDB** — Zero-dependency, in-memory or file-based
- **PostgreSQL + pgvector** — Production, persistent, vector similarity

Embeds trace spans through the Akosha embedding backend (`akosha`, the
default centralized service via MCP; optional `sentence_transformers`, or
a `text_only` fallback) for semantic search.

### Usage

```python
from mahavishnu.ingesters import OtelIngester

otel = OtelIngester()
await otel.initialize(storage_type="duckdb")  # or "postgresql"
await otel.ingest_trace(trace_data)
results = await otel.search_traces("error handling")
await otel.close()
```

See `examples/otel_ingester_example.py` for runnable example.
