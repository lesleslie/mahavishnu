# Embedding System Architecture Diagrams

> **Status**: these diagrams describe the current embedding path:
> embeddings resolve through Oneiric's `EmbeddingService`, configured by
> `settings/embeddings.yaml`. The fleet standard is direct OpenAI
> `text-embedding-3-large` at 1024 dimensions, driven by Oneiric's shared
> `OpenAIEmbeddingAdapter` when `MAHAVISHNU_EMBEDDINGS_OPENAI_API_KEY` is
> set; without a credential the non-fleet probe legs are disabled and the
> deterministic mock fallback runs at 1024 dimensions. FastEmbed and
> Ollama are not dependencies, and the Bifrost gateway is retired. See
> `docs/EMBEDDINGS_SETUP_GUIDE.md` and
> `docs/plans/2026-11-19-fleet-standardisation.md`.

## 1. Overall Architecture

```mermaid
graph TB
    subgraph "Mahavishnu Application"
        APP[Mahavishnu App]
        CONFIG[EmbeddingConfig<br/>Oneiric Layered Loading]
    end

    subgraph "Embedding Service"
        SERVICE[EmbeddingService]
        ADAPTER[OneiricEmbeddingsAdapter]
    end

    subgraph "Backends"
        OPENAI[OpenAIEmbeddingAdapter<br/>☁️ text-embedding-3-large<br/>📐 1024 dimensions]
        MOCK[Oneiric probe chain<br/>🔒 mock fallback, 1024 dimensions<br/>no credential]
    end

    subgraph "Caching"
        CACHE[Embedding Cache<br/>Optional]
    end

    subgraph "MCP Integration"
        MCP[MCP Server Tools]
        CLIENT[MCP Clients<br/>Session-Buddy<br/>Akosha<br/>Crackerjack]
    end

    APP --> CONFIG
    APP --> SERVICE
    APP --> ADAPTER
    APP --> MCP

    CONFIG --> SERVICE
    CONFIG --> ADAPTER

    SERVICE --> OPENAI
    SERVICE --> MOCK

    ADAPTER --> SERVICE

    SERVICE --> CACHE

    MCP --> ADAPTER
    CLIENT --> MCP

    style OPENAI fill:#FFD700
    style MOCK fill:#90EE90
    style CONFIG fill:#DDA0DD
    style SERVICE fill:#F0E68C
```

______________________________________________________________________

## 2. Provider Selection Flowchart

```mermaid
flowchart TD
    START(["Need Embeddings"]) --> CRED{MAHAVISHNU_<br/>EMBEDDINGS_<br/>OPENAI_API_KEY<br/>set?}

    CRED -->|Yes| OPENAI["☁️ OpenAIEmbeddingAdapter<br/>text-embedding-3-large<br/>dimensions: 1024"]

    CRED -->|No| MOCK["🔒 Oneiric probe chain<br/>non-fleet legs disabled<br/>mock fallback, 1024 dimensions"]

    OPENAI --> END(["✅ Generate Embeddings"])
    MOCK --> END

    style OPENAI fill:#FFD700,stroke:#333,stroke-width:3px
    style MOCK fill:#90EE90,stroke:#333,stroke-width:3px
```

______________________________________________________________________

## 3. Oneiric Configuration Loading Pattern

```mermaid
flowchart TD
    START(["Load EmbeddingConfig"]) --> LAYER1{Layer 1:<br/>Default Values}

    LAYER1 -->|Apply| LAYER2{Layer 2:<br/>settings/mahavishnu.yaml}
    LAYER2 -->|File exists?| LOAD2["Load YAML Config"]
    LAYER2 -->|No file| SKIP2["Skip"]
    LAYER2 -->|Invalid| SKIP2

    LOAD2 --> LAYER3{Layer 3:<br/>settings/embeddings.yaml}
    SKIP2 --> LAYER3

    LAYER3 -->|File exists?| LOAD3["Load Embeddings Config"]
    LAYER3 -->|No file| SKIP3["Skip"]
    LAYER3 -->|Invalid| SKIP3

    LOAD3 --> LAYER4{Layer 4:<br/>settings/local.yaml}
    SKIP3 --> LAYER4

    LAYER4 -->|File exists?| LOAD4["Load Local Config"]
    LAYER4 -->|No file| SKIP4["Skip"]
    LAYER4 -->|Invalid| SKIP4

    LOAD4 --> LAYER5{Layer 5:<br/>Environment Variables}
    SKIP4 --> LAYER5

    LAYER5 -->|MAHAVISHNU_EMBEDDINGS_*<br/>Set?| LOAD5["Override from ENV"]
    LAYER5 -->|No ENV| SKIP5["Skip"]

    LOAD5 --> CONFIG["Final EmbeddingConfig"]
    SKIP5 --> CONFIG

    CONFIG --> VALIDATE{Validate<br/>Config}
    VALIDATE -->|Invalid| ERROR["❌ Config Error"]
    VALIDATE -->|Valid| RETURN(["✅ Return Config"])

    style LAYER1 fill:#E6E6FA
    style LAYER2 fill:#DDA0DD
    style LAYER3 fill:#DA70D6
    style LAYER4 fill:#BA55D3
    style LAYER5 fill:#BA55D3
    style CONFIG fill:#90EE90
    style ERROR fill:#FFB6C1
```

______________________________________________________________________

## 4. Embedding Generation Flow

```mermaid
sequenceDiagram
    participant User as User Code
    participant Config as EmbeddingConfig
    participant Service as EmbeddingService
    participant Provider as Backend<br/>(OpenAI / mock fallback)
    participant Cache as Optional Cache
    participant Storage as Model Storage

    User->>Config: get_embedding_config()
    Config-->>User: EmbeddingConfig

    User->>Service: embed(texts, config)
    activate Service

    Service->>Service: Check cache (if enabled)
    alt Cache Hit
        Cache-->>Service: Cached embeddings
        Service-->>User: EmbeddingResult
    else Cache Miss
        Service->>Provider: get_provider()
        Provider-->>Service: Provider Instance

        Service->>Provider: is_available()
        Provider-->>Service: True/False

        alt Provider Available
            Service->>Provider: embed(texts)
            activate Provider

            Provider->>Storage: Load model (lazy)
            Storage-->>Provider: Model

            Provider->>Provider: Generate embeddings

            Provider-->>Service: Embeddings
            deactivate Provider

            Service->>Cache: Store in cache (if enabled)
            Service-->>User: EmbeddingResult
        else Provider Unavailable
            Service->>Service: Try next backend
            Service->>Service: Fallback chain (mock at 1024)
        end
    end

    deactivate Service
```

______________________________________________________________________

## 5. Backend Latency

The earlier performance chart compared FastEmbed, Ollama and OpenAI
timings; those local backends are no longer part of this repository.
Embedding latency now follows the active leg:

- `openai`: one HTTP round trip to the OpenAI embeddings API per batch
- `mock`: in-process deterministic vector generation

______________________________________________________________________

## 6. Model Dimension Comparison

```mermaid
graph LR
    subgraph "Fleet Model"
        AI2[text-embedding-3-large<br/>3072 native → 1024 fleet width<br/>request sends dimensions: 1024<br/>⭐⭐⭐⭐ Best]
    end

    subgraph "Fallback"
        MOCK[Deterministic mock<br/>1024 dimensions<br/>no semantic quality]
    end

    style AI2 fill:#FFA500
    style MOCK fill:#90EE90
```

______________________________________________________________________

## 7. Setup Flowchart - Fleet OpenAI Embeddings

```mermaid
flowchart TD
    START(["Setup Embeddings"]) --> CRED{MAHAVISHNU_<br/>EMBEDDINGS_<br/>OPENAI_API_KEY<br/>set?}

    CRED -->|Yes| CONFIGURE["Configure settings/embeddings.yaml<br/>model: text-embedding-3-large<br/>dimensions: 1024"]
    CRED -->|No| MOCK["Deterministic mock fallback<br/>1024 dimensions"]

    CONFIGURE --> TEST["Test Embeddings<br/>python -c 'from mahavishnu.core.embeddings_oneiric import get_embeddings_with_oneiric'"]
    MOCK --> TEST

    TEST --> SUCCESS{✅ Embeddings<br/>Working?}

    SUCCESS -->|Yes| COMPLETE(["🎉 Setup Complete!"])
    SUCCESS -->|No| TROUBLE["Check Troubleshooting<br/>docs/EMBEDDINGS_SETUP_GUIDE.md"]

    TROUBLE --> COMPLETE

    style COMPLETE fill:#FFD700
```

______________________________________________________________________

## 8. Provider Feature Matrix

| Feature | `openai` | `mock` fallback |
|---------|----------|-----------------|
| Provider | Oneiric shared `OpenAIEmbeddingAdapter` | Oneiric probe chain |
| Model | `text-embedding-3-large` at 1024 dimensions | deterministic mock, 1024 wide |
| Credential | `MAHAVISHNU_EMBEDDINGS_OPENAI_API_KEY` | none |
| Quality | real semantic embeddings | no semantic signal |

______________________________________________________________________

## 9. MCP Integration Flow

```mermaid
sequenceDiagram
    participant Client as MCP Client<br/>(Session-Buddy/Akosha)
    participant Server as Mahavishnu<br/>MCP Server
    participant Tool as get_embeddings<br/>MCP Tool
    participant Adapter as OneiricEmbeddingsAdapter
    participant Service as EmbeddingService
    participant Provider as Backend<br/>(OpenAI / mock fallback)

    Client->>Server: tools/call
    activate Server

    Server->>Tool: get_embeddings(texts, provider, model)
    activate Tool

    Tool->>Adapter: EmbeddingConfig.load()
    activate Adapter
    Adapter-->>Tool: EmbeddingConfig
    deactivate Adapter

    Tool->>Adapter: adapter.embed(texts)
    activate Adapter

    Adapter->>Service: EmbeddingService(config)
    activate Service

    Service->>Provider: Get provider instance
    Provider-->>Service: Provider

    Service->>Provider: embed(texts)
    activate Provider
    Provider-->>Service: EmbeddingResult
    deactivate Provider

    Service-->>Adapter: embeddings
    deactivate Service

    Adapter-->>Tool: embeddings
    deactivate Adapter

    Tool-->>Server: {<br/>embeddings: [...],<br/>model: "...",<br/>provider: "...",<br/>dimension: 1024<br/>}
    deactivate Tool

    Server-->>Client: Response with embeddings
    deactivate Server
```

______________________________________________________________________

## Usage Instructions

### Rendering These Diagrams

1. **With Mermaid CLI**:

   ```bash
   npm install -g @mermaid-js/mermaid-cli
   mmdc -i docs/diagrams/EMBEDDING_ARCHITECTURE.md -o docs/diagrams/embedding-architecture.png
   ```

2. **With Mermaid Live Editor**:

   - Copy diagram code to https://mermaid.live
   - Export as PNG/SVG

3. **In Markdown (GitHub/GitLab)**:

   - Diagrams render automatically in supported Markdown viewers
   - Use fenced code blocks with `mermaid` language

4. **With Mermaid MCP Server**:

   ```bash
   # Generate diagram programmatically
   mahavishnu mcp call mermaid generate_mermaid_diagram \
     --diagram_type flowchart \
     --output docs/diagrams/architecture.png
   ```

### Including in Documentation

```markdown
# Your Documentation

## Architecture Overview

See ] for source.
```

______________________________________________________________________

**Last Updated**: 2026-12-21
**Format**: Mermaid v10+
**Status**: ✅ Ready to render
