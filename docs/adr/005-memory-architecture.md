---
status: complete
role: superseded
kind: decision
date: 2026-07-16
last_reviewed: 2026-11-28
superseded_by: docs/adr/020-bodai-ecosystem-memory-architecture.md
blocks_on: []
decision_date: 2025-01-24
topic: memory-architecture
---

# ADR 005: Unified Memory Architecture (Historical)

**Status:** Historical — superseded by [ADR 020](020-bodai-ecosystem-memory-architecture.md)

<!-- legacy status: **Status:** Accepted — superseded by 2026-09-09 audit -->

**Historical** as of 2026-11-10. The proposed `MahavishnuMemoryIntegration` class was never implemented; the unified memory story was actually built from `mahavishnu.workers.memory`, `mahavishnu.pools.memory_aggregator`, Session-Buddy reflection storage, Akosha, and Oneiric rather than a single façade. The replacement architecture and ownership boundaries are defined in ADR 020.

<!-- legacy status: **Status:** Accepted — see YAML frontmatter -->

**Date:** 2025-01-24
**Deciders:** @les
**Technical Story:** [Link to issue/discussion]

## Context

Mahavishnu is a global orchestrator package that manages workflows across multiple repositories. As the system evolved, we identified several memory-related needs:

1. **Agent Memory**: High-volume agent conversations, tool usage, reasoning traces
2. **RAG Knowledge Base**: Vector embeddings for semantic search across codebases
3. **Workflow History**: Execution logs and orchestration patterns
4. **Cross-Project Learning**: Share insights across related projects
5. **Session Context**: Maintain context across development sessions
   The existing implementation had basic session checkpoint integration but lacked:

- Unified search across memory systems
- Persistent agent memory storage
- Cross-project knowledge sharing
- Scalable vector operations for RAG

## Decision

We will implement a **unified memory architecture** that integrates three specialized storage backends:

### 1. Session-Buddy Integration (Project Memory + Global Intelligence)

**What:**

- Use Session-Buddy's Reflection Database (DuckDB-based)
- Create dedicated collections for Mahavishnu
- Leverage Session-Buddy's cross-project intelligence features
  **Why:**
- **Already integrated**: Session-Buddy MCP server is available and configured
- **Proven architecture**: Reflection Database with ONNX embeddings works well
- **Cross-project features**: Automatic dependency-aware search and knowledge sharing
- **Automatic insights capture**: Extracts learnings from `★ Insight ─────` patterns
- **Privacy-first**: 100% local processing, no external APIs
  **Collections:**

```python
collection_name="mahavishnu_project"
  - Workflow executions
  - Orchestration patterns
  - Adapter health metrics
collection_name="mahavishnu_global"
  - Cross-project orchestration insights
  - Best practices
  - Solutions discoverable by related projects
```

### 2. Durable KV Store + PostgreSQL (Agent Memory)

**What:**

- Use the durable key-value store with a PostgreSQL backend for agent-specific memory
- Store high-volume agent data (conversations, tool usage, reasoning traces)
- Provide PostgreSQL-backed persistent storage with replication support
  **Why:**
- **Scalability**: the durable key-value store is optimized for agent workloads, handles high-frequency operations
- **Persistence**: PostgreSQL provides durable, scalable storage with replication
- **Vector operations**: Built-in similarity search for agent memory
- **Separation of concerns**: Agent-specific data separated from project memory
- **Performance**: PostgreSQL connection pooling for concurrent access
  **Use Cases:**
- Agent conversation tracking (Agno adapter)
- Tool usage history and results
- Reasoning traces and decision processes
- Agent context window management

### 3. LlamaIndex + Durable KV Store (RAG Knowledge Base)

**What:**

- Use LlamaIndex for RAG pipelines with the durable key-value store as vector store backend
- Ingest repositories and documents with FastEmbed embeddings
- Provide large-scale semantic search capabilities
  **Why:**
- **Purpose-built**: LlamaIndex optimized for RAG and vector operations
- **FastEmbed integration**: Local embeddings (all-MiniLM-L6-v2), no external APIs
- **Durable KV backend**: Persistent vector storage in PostgreSQL
- **Advanced retrieval**: Hybrid search, re-ranking, filters
- **Large-scale**: Handles millions of documents efficiently
  **Use Cases:**
- Repository/document ingestion
- Code chunking and embeddings
- Semantic search for knowledge retrieval
- Agent knowledge base integration

### Unified Memory Service

**What:**

- Create `MahavishnuMemoryIntegration` class as single interface
- Provide unified search across all memory systems
- Implement bidirectional memory sharing protocols
- Automatic deduplication and result merging
  **Why:**
- **Developer experience**: Single API for all memory operations
- **Transparency**: Developers don't need to know where data is stored
- **Optimization**: Intelligent result merging and ranking
- **Flexibility**: Easy to add new memory backends

## Architecture Diagram

### System Overview

```mermaid
graph TB
    subgraph "Mahavishnu Application Layer"
        APP[Orchestrators & Agents]
        SERVICE[Memory Integration Service]
    end
    subgraph "Memory Storage Backends"
        AGENTDB[Durable KV + pgvector<br/>🤖 Agent Memory]
        RAG[LlamaIndex + Durable KV<br/>📚 RAG Knowledge Base]
        BUDDY[Session-Buddy<br/>🧠 Reflection DB]
    end
    subgraph "Data Flow"
        QUERY[Unified Query]
        DEDUP[Deduplication & Merging]
        RESULTS[Merged Results]
    end
    APP --> SERVICE
    SERVICE --> QUERY
    QUERY --> AGENTDB
    QUERY --> RAG
    QUERY --> BUDDY
    AGENTDB --> DEDUP
    RAG --> DEDUP
    BUDDY --> DEDUP
    DEDUP --> RESULTS
    RESULTS --> APP
    style SERVICE fill:#FFD700,stroke:#333,stroke-width:3px
    style AGENTDB fill:#90EE90
    style RAG fill:#87CEEB
    style BUDDY fill:#DDA0DD
    style DEDUP fill:#FFA500
```

### Component Details (removed decorative diagram)

## Consequences

### Positive

- **✅ Leverages existing infrastructure**: Session-Buddy already available and proven
- **✅ Scales for production**: the durable key-value store + PostgreSQL handles high-volume operations
- **✅ Optimized workloads**: Each system does what it's best at
- **✅ Unified developer experience**: Single API for all memory operations
- **✅ Cross-project intelligence**: Session-Buddy's unique features fully utilized
- **✅ Privacy-first**: All processing local, no external API dependencies
- **✅ Future-proof**: Modular design allows adding/swapping backends

### Negative

- **❌ Complexity**: More complex than single-system memory (justified by benefits)
- **❌ Multiple dependencies**: Requires PostgreSQL, the durable key-value store, Session-Buddy, LlamaIndex
- **❌ Migration effort**: Need to set up all backends and configure integration
- **❌ Operational overhead**: More systems to monitor and maintain

### Mitigations

- **Clear architecture**: Well-documented separation of concerns
- **Phased rollout**: Implement incrementally to validate each component
- **Comprehensive testing**: Unit, integration, and performance tests
- **Monitoring**: Unified health checks and metrics across all systems
- **Documentation**: Extensive documentation for setup and troubleshooting

## Alternatives Considered

### Alternative 1: Session-Buddy Only

**Approach:** Use Session-Buddy's Reflection Database for all memory storage
**Pros:**

- Simpler architecture (single system)
- Already integrated and proven
- Cross-project features built-in
  **Cons:**
- Not optimized for high-volume agent operations
- LlamaIndex would need custom vector store adapter
- No agent-specific features in the durable key-value store
  **Decision:** Rejected because Session-Buddy's DuckDB may not scale for high-frequency agent operations and large-scale RAG workloads.

### Alternative 2: Durable KV Store Only

**Approach:** Use the durable key-value store for all memory storage
**Pros:**

- Single system to manage
- PostgreSQL backend provides persistence and scalability
- The durable key-value store is optimized for agent workloads
  **Cons:**
- Loses Session-Buddy's cross-project intelligence features
- Loses automatic insights capture
- Would need to reimplement Session-Buddy features
  **Decision:** Rejected because losing Session-Buddy's unique cross-project capabilities would be a significant regression.

### Alternative 3: Custom Memory System

**Approach:** Build custom memory system from scratch
**Pros:**

- Complete control over architecture
- Can optimize for Mahavishnu-specific needs
  **Cons:**
- Reinventing the wheel (Session-Buddy and the durable key-value store already exist)
- High development and maintenance cost
- Risk of building inferior solution
  **Decision:** Rejected because existing solutions (Session-Buddy, the durable key-value store) are well-designed and proven.

## Implementation Plan

### Implementation Timeline (removed decorative gantt)

### Phase 1: Core Memory Integration (Foundation)

- Create `MahavishnuMemoryIntegration` class
- Set up Session-Buddy collections
- Add the durable key-value store + PostgreSQL
- Implement basic unified search

### Phase 2: LlamaIndex + Durable KV Backend

- Update `llamaindex_adapter.py` with the durable key-value backend
- Create RAG ingestion workflows
- Implement unified search including RAG results

### Phase 3: Cross-Project Integration

- Register Mahavishnu with Session-Buddy project groups
- Define dependencies from repos.yaml
- Enable cross-project search

### Phase 4: Advanced Features

- Implement memory sharing protocols
- Create knowledge graph visualization
- Add memory synchronization service

### Phase 5: Testing & Documentation

- Comprehensive test suite (>80% coverage)
- Performance benchmarks
- Complete documentation
- Usage examples
  **Estimated Timeline:** 10-14 days total

## Configuration

### Memory Service Settings

```yaml
# settings/mahavishnu.yaml
memory_service:
  enabled: true
  enable_rag_search: true
  enable_agent_memory: true
  enable_reflection_search: true
  enable_cross_system_sharing: true
  sync_interval_minutes: 5
durable_store:
  enabled: true
  postgres_url: "postgresql://localhost:5432/durable_store"
  embedding_dimension: 1536
  connection_pool_size: 10
llamaindex:
  enabled: true
  fastembed_base_url: "http://localhost:11434"
  llm_model: "all-MiniLM-L6-v2"
  chunk_size: 1024
  chunk_overlap: 20
  vector_store_backend: "durable_store"
```

## Success Metrics

### Performance Targets

- **Unified Search Latency**: \<500ms for 20 results
- **Memory Store Latency**: \<100ms per operation
- **Concurrent Operations**: Support 100+ concurrent stores
- **Cross-Project Search**: \<1s for dependency-aware results

### Quality Targets

- **Test Coverage**: >80% across all memory modules
- **Deduplication Accuracy**: >99% duplicate detection
- **Search Relevance**: >0.8 average relevance score
- **Uptime**: >99.9% for all memory systems

## References

- [Session-Buddy Documentation](https://github.com/lesleslie/session-buddy) - Project memory and cross-project intelligence
- [LlamaIndex Documentation](https://docs.llamaindex.ai) - RAG pipelines and vector operations
- Durable KV store documentation - Agent memory storage (verify availability)
- [ADR 004: Adapter Architecture](./004-adapter-architecture.md) - Previous architecture decisions

## Related Decisions

- [ADR 001: Use Oneiric](./001-use-oneiric.md) - Configuration and logging framework
- [ADR 002: MCP-First Design](./002-mcp-first-design.md) - MCP server architecture
- [ADR 003: Error Handling Strategy](./003-error-handling-strategy.md) - Error handling patterns
- [ADR 004: Adapter Architecture](./004-adapter-architecture.md) - Multi-adapter support

______________________________________________________________________

**Document Version:** 1.0
**Last Updated:** 2025-01-24
**Status:** Historical — superseded by [ADR 020](020-bodai-ecosystem-memory-architecture.md) (as of 2026-09-09)
