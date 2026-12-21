# Semantic Embeddings Quick Start

## Prerequisites

```bash
# Install the embedding provider used by the generation script
uv pip install sentence-transformers
```

## Initialization

```bash
# Initialize database (one-time)
python scripts/init_learning_db.py --db-path data/learning.db

# Generate test data (optional)
python3 -c "
import duckdb
conn = duckdb.connect('data/learning.db')
# ... add test records
"
```

## Generate Embeddings

```bash
# Generate embeddings for all records
python scripts/generate_semantic_embeddings.py --db-path data/learning.db

# Regenerate all embeddings
python scripts/generate_semantic_embeddings.py --db-path data/learning.db --regenerate
```

## Test Semantic Search

```bash
# Test search with query
python scripts/generate_semantic_embeddings.py \
  --db-path data/learning.db \
  --test-search "database query optimization"
```

## Programmatic Usage

```python
import duckdb
from sentence_transformers import SentenceTransformer

# Setup
conn = duckdb.connect("data/learning.db")
conn.execute("INSTALL vss")
conn.execute("LOAD vss")

# Generate query embedding
embed_model = SentenceTransformer("all-MiniLM-L6-v2")
query_emb = embed_model.encode("your query", normalize_embeddings=True).tolist()

# Search
array_str = "[" + ",".join(str(x) for x in query_emb) + "]"
results = conn.execute(f"""
    SELECT task_description, list_cosine_similarity(embedding, '{array_str}'::FLOAT[]) as sim
    FROM executions
    WHERE embedding IS NOT NULL
    ORDER BY sim DESC
    LIMIT 10
""").fetchall()
```

## Performance

- **Search Time:** ~8-10ms
- **Embedding Time:** ~400ms
- **Accuracy:** 75-85% similarity
- **Dimensions:** 384 (`all-MiniLM-L6-v2`, the `generate_semantic_embeddings.py`
  default; the fleet embedding service resolves through Oneiric's client at
  1024 dimensions — see `EMBEDDINGS_SETUP_GUIDE.md`)

## Troubleshooting

**Embedding model not downloaded:**

```bash
# Pre-download model
python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('all-MiniLM-L6-v2')"
```

**Database not initialized:**

```bash
python scripts/init_learning_db.py --db-path data/learning.db
```

## Files

- `scripts/init_learning_db.py` - Database initialization
- `scripts/generate_semantic_embeddings.py` - Embedding generation
- ~~`docs/archive/completion-reports/SEMANTIC_EMBEDDINGS_COMPLETE.md` - Full documentation~~ (target removed in 2026-10-14 archive consolidation; the `docs/archive/` tree is untracked, so see `EMBEDDINGS_SETUP_GUIDE.md` for the current canonical reference)
