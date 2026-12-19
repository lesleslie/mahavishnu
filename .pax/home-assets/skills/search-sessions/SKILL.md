---
name: search-sessions
description: Use when searching Session-Buddy for past conversations or stored reflections. Use when user asks to find past solutions, search by meaning, or query session history with semantic embeddings.
---

# Search Sessions

## Available MCP Servers

| Server | Port | Context Mode | Relevant Tools | Default Timeout |
|--------|------|-------------|---------------|----------------|
| session-buddy | 8678 | full | mcp\_\_session-buddy\_\_session_buddy_search_conversations, mcp\_\_session-buddy\_\_session_buddy_search_entities | 30s |

Session-Buddy provides semantic search across stored conversations and reflections. This skill guides you through the three search tools and what each returns.

**Core principle:** Search by meaning, not keywords. Find what you meant, not just what you said.

## When to Use

**Use when:**

- Finding past solutions or approaches
- Searching by semantic similarity
- Cross-project knowledge discovery
- Reviewing session history
- Finding insights from previous work

**Don't use when:**

- Grepping for keywords (use simple text search)

## Search Types

**3 Search Modes:**

| Mode | Purpose | Latency | Best For |
|------|---------|---------|----------|
| **Quick Search** | Fast results from top matches | \<20ms | "I remember discussing X" |
| **Concept Search** | Semantic meaning search | \<50ms | "How do I..." queries |
| **Temporal Search** | Time-bounded search | \<30ms | "Last 30 days" |

## Quick Reference

```python
# Via Session-Buddy MCP server

# 1. Quick search
results = await mcp.call_tool("mcp__session-buddy__session_buddy_quick_search", {
    "query": "database connection pooling"
})

# 2. Concept search (semantic)
results = await mcp.call_tool("mcp__session-buddy__session_buddy_search_by_concept", {
    "concept": "async Rust shared state patterns"
})

# 3. Temporal search — time_expression is natural language ("last week", "last month")
results = await mcp.call_tool("mcp__session-buddy__session_buddy_search_temporal", {
    "time_expression": "last 90 days",
    "query": "authentication microservices"
})
```

## Implementation

### Step 1: Quick Search

**Fast top-N results:**

```python
results = await mcp.call_tool("mcp__session-buddy__session_buddy_quick_search", {
    "query": "database optimization",
    "limit": 5  # Top 5 results only
})
```

**Result format:** these tools return a markdown string, not JSON — a hit count, each
match's score and an excerpt, and a pointer to `session_buddy_get_more_results` for the
rest. Read the text; do not index it as an object.

**When to use:**

- You remember discussing something but not the exact context
- Want the fastest possible search
- Need quick reference, not comprehensive results

### Step 2: Concept Search (Semantic)

**Search by meaning:**

```python
results = await mcp.call_tool("mcp__session-buddy__session_buddy_search_by_concept", {
    "concept": "How do I handle async Rust borrowing errors?"
})
```

**How it works:**

1. Query converted to vector embedding (local ONNX, all-MiniLM-L6-v2)
2. Compared against all stored conversation embeddings
3. Results ranked by semantic similarity (cosine similarity)
4. Returns results above the similarity threshold (`min_score`, default 0.7)

**Example semantic matches:**

```python
# Query: "async Rust shared state"
# Matches (with similarity scores):
# - "Using Arc<T> for shared state in async tasks" (0.91)
# - "Rc vs Arc for thread safety" (0.87)
# - "Async Rust ownership and borrowing" (0.85)
# - "Database connection pooling" (0.42) - filtered out as too different
```

**Filtering options:** the search tools take `project` and `limit` as top-level
parameters; there is no `filters` object and no tag filter. `min_score` is a
`quick_search` parameter only.

```python
# Project-specific
results = await mcp.call_tool("mcp__session-buddy__session_buddy_search_by_concept", {
    "concept": "database optimization",
    "project": "auth-service"
})
```

### Step 3: Temporal Search

**Search by time range** — pass a natural-language window as `time_expression`;
the tool narrows the returned set rather than filtering on an exact timestamp.

```python
results = await mcp.call_tool("mcp__session-buddy__session_buddy_search_temporal", {
    "time_expression": "last 30 days",
    "query": "deployment issues"
})
```

## Search Strategies

### Strategy 1: Progressive Refinement

```python
# 1. Start broad
results = await mcp.call_tool("mcp__session-buddy__session_buddy_quick_search", {
    "query": "database"
})

# 2. Refine with semantic search
results = await mcp.call_tool("mcp__session-buddy__session_buddy_search_by_concept", {
    "concept": "PostgreSQL connection pooling optimization"
})

# 3. Filter by project
results = await mcp.call_tool("mcp__session-buddy__session_buddy_search_by_concept", {
    "concept": "PostgreSQL connection pooling optimization",
    "project": "auth-service"
})
```

## Common Mistakes

| Mistake | Symptom | Fix |
|---------|---------|-----|
| **Keyword search instead of semantic** | No results when different words used | Use concept search for meaning-based results |
| **Not using filters** | Too many results from unrelated projects | Filter by project, time range, or tags |
| **Ignoring dependency search** | Missing solutions in related projects | Enable `dependencies=true` for cross-project search |
| **Too-specific query** | No semantic matches | Use broader terms, then refine |
| **Not checking similarity scores** | Low-quality results accepted | Review similarity scores, filter >0.7 for high quality |

## Example Workflows

**Finding Past Solutions:**

```python
# User: "We're seeing the same JWT validation error"

# Search for past solutions
results = await mcp.call_tool("mcp__session-buddy__session_buddy_search_by_concept", {
    "concept": "JWT token validation error expired claims"
})

# results is a markdown string; read it for the excerpt
# "Use clock skew tolerance of 30 seconds when validating JWT exp claims"
```

**Cross-Project Discovery:**

```python
# User: "How did we handle the database migration in auth-service?"

results = await mcp.call_tool("mcp__session-buddy__session_buddy_search_by_concept", {
    "concept": "PostgreSQL migration blue-green deployment",
    "project": "auth-service"
})
```

**Learning New Pattern:**

```python
# User: "I want to understand async Rust patterns"

# Comprehensive search
results = await mcp.call_tool("mcp__session-buddy__session_buddy_search_by_concept", {
    "concept": "async Rust patterns Arc Send Sync shared state"
})
```

## Privacy & Performance

**100% Local Processing:**

- ✅ No external API calls
- ✅ Local ONNX embeddings (model set by `search.embedding_model` in settings)
- ✅ No data leaves your machine
- ✅ Search queries private

**Performance:**

- Quick search: \<20ms
- Concept search: \<50ms
- Temporal search: \<30ms
- Cross-project search: \<100ms

**Storage:**

- SQLite database: `.session_buddy/data.db`
- Typical size: 10-100MB for 1 year of sessions
- Embeddings compressed for efficiency

## Related Skills

- **REQUIRED:** Akosha - Cross-system aggregation and analytics

## Related Documentation

- [Session-Buddy README](https://github.com/lesleslie/session-buddy) - Complete documentation
- MCP Tools Spec (`docs/MCP_TOOLS_SPECIFICATION.md`) - Session-Buddy MCP tools
- Privacy Architecture (`docs/PRIVACY.md`) - Local embeddings, zero external calls
