"""Mahavishnu orchestration adapters package.

Provides the package-level adapter surface that is still consumed by the repo:
Pydantic-AI. Prefect, Agno, and LlamaIndex remain available through their
canonical implementation modules.

pgvector is not here: Mahavishnu's fork was deleted when the OTel ingester
moved to Oneiric's registered adapter
(``oneiric.adapters.vector.pgvector.PgvectorAdapter``).
"""

from mahavishnu.agents.pydantic_ai import (
    AgentResult,
    AgentStatus,
    FallbackStrategy,
    MCPToolConfig,
    ModelConfig,
    PydanticAIAdapter,
    PydanticAISettings,
)

__all__ = [
    "AgentResult",
    "AgentStatus",
    "FallbackStrategy",
    "MCPToolConfig",
    "ModelConfig",
    "PydanticAIAdapter",
    "PydanticAISettings",
]
