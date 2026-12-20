"""Core configuration module for Mahavishnu using Oneiric patterns.

This module provides type-safe configuration management using Pydantic models,
following Oneiric's configuration loading patterns with layered Configuration
support (defaults -> committed YAML -> local YAML -> environment variables).

Architecture:
    - Nested Pydantic models group related configuration
    - Each config group is a separate BaseModel with `extra = "forbid"`
    - Environment variables use MAHAVISHNU_{GROUP}__{FIELD} format
    - YAML files use nested structure matching the model hierarchy
"""

from __future__ import annotations

import collections.abc
from enum import StrEnum
import json
import logging
import os
from pathlib import Path
import types
from typing import Any, Literal, Union, get_args, get_origin
from urllib.parse import urlsplit

from oneiric.adapters.observability.settings import (
    OTelStorageSettings as _OneiricOTelStorageSettings,
)
from oneiric.core.substrate_settings import SubstrateSettings
from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_settings import (
    BaseSettings,
    EnvSettingsSource,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

from ..terminal.config import TerminalSettings

# EvalSettings is the nested model for the model-evaluation feature.
# Imported at module load time (no cycle: eval.settings imports pydantic
# only, and defers its own import of this module into the function body).
from .eval.settings import EvalSettings

# TaskCategory is referenced by ConcurrencyLimitsSettings.by_category below.
# Imported at module load time (no risk of cycles; model_routing has no
# dependency on this module).
from .model_routing import TaskCategory

logger = logging.getLogger(__name__)


# ============================================================================
# Substrate mirror-field helpers (Plan 2 Phase E2)
# ============================================================================
#
# Phase E1 (oneiric commit ``bde290e``) shipped ``OneiricSettings.substrate``
# — a single ``BaseSettings`` container that every Bodai component binds
# against. Env vars of the form
# ``ONEIRIC__SUBSTRATE__<DOUBLE-UNDERSCORE-FIELD>`` resolve to
# ``settings.substrate.<double-underscore-field>`` via the
# ``_SubstrateEnvSource`` walk in ``oneiric.core._sources``.
#
# Phase E2 adopts that substrate for the four namespaces
# ``pool / telemetry / retry / auth`` on the Mahavishnu side. Per the
# atomic per-file rule (no half-state: never both local default AND
# substrate), the three mirror fields on ``MahavishnuSettings`` below
# (``pool_workers_per_instance``, ``retry_max_attempts``,
# ``auth_enabled``) are sourced *exclusively* from the substrate env
# var — no hardcoded local default is allowed to compete.
#
# The helpers below read the substrate env var directly from
# ``os.environ`` and fall back to ``SubstrateSettings()``'s own
# declared default. This avoids any recursive call into
# ``oneiric.core.config.load_settings`` (which would deadlock during
# ``MahavishnuSettings`` construction) while keeping the values
# identical to what ``settings.substrate`` would return after
# Oneiric's loader runs.
#
# Reference: ``docs/plans/2026-09-27-shared-bodai-substrate-phase-e2.md``
# §2.3 (Mahavishnu scope) and §5.5 (warm/cold/embedding out of scope
# for Mahavishnu).


def _substrate_int(env_suffix: str, default: int) -> int:
    """Read ``ONEIRIC__SUBSTRATE__<ENV_SUFFIX>`` as int, falling back to ``default``.

    Args:
        env_suffix: Suffix appended to ``ONEIRIC__SUBSTRATE__`` (e.g.
            ``"POOL__WORKERS_PER_INSTANCE"``). Case-insensitive on read.
        default: Value to return when the env var is unset or
            unparsable. Matches ``SubstrateSettings``'s own default
            for the corresponding field so the mirror cannot drift
            from the substrate.
    """
    key = f"ONEIRIC__SUBSTRATE__{env_suffix}"
    raw = os.environ.get(key)
    if raw is None:
        return default
    try:
        return int(raw)
    except TypeError, ValueError:
        return default


def _substrate_bool(env_suffix: str, default: bool) -> bool:
    """Read ``ONEIRIC__SUBSTRATE__<ENV_SUFFIX>`` as bool, falling back to ``default``.

    Accepts the same truthy/falsy spellings pydantic-settings would:
    ``true/1/yes/on`` → ``True``; ``false/0/no/off`` → ``False``.
    Unknown spellings return ``default``.
    """
    key = f"ONEIRIC__SUBSTRATE__{env_suffix}"
    raw = os.environ.get(key)
    if raw is None:
        return default
    lowered = raw.strip().lower()
    if lowered in {"true", "1", "yes", "on"}:
        return True
    if lowered in {"false", "0", "no", "off"}:
        return False
    return default


# ============================================================================
# Agno Adapter Configuration (Phase 1)
# ============================================================================


class LLMProvider(StrEnum):
    """Supported LLM providers for Agno agents."""

    ANTHROPIC = "anthropic"
    OPENAI = "openai"
    MINIMAX = "minimax"
    LLAMA_SERVER = "llama_server"


#: Default model identifier per LLM provider.
#:
#: ``AgnoLLMConfig.model_id`` is *provider-scoped*: ``MiniMax-M4`` is
#: meaningless to llama-server and the local Qwen id is meaningless to the
#: MiniMax API (its endpoint rejects unknown model names). A single shared
#: default therefore cannot serve a provider chain, so the default is
#: derived from the provider instead.
#:
#: The llama-server entry matches the repo-wide Qwen3 8B label
#: (``core.model_routing.DEFAULT_LLAMA_SERVER_ROUTING`` and
#: ``settings/models.yaml`` ``llama_server.task_routing``). llama.cpp
#: ignores the id when a single model is loaded, so this is a label
#: rather than a selector. The Bifrost gateway is *not* indifferent to
#: the label: it resolves a request against the key's model allowlist
#: before the call is made, so the configured Qwen id has to be on that
#: allowlist too. It is -- see the ``llama-server-local`` key in
#: ``config/bifrost/config.template.json``.
#:
#: The Anthropic and OpenAI entries track the model families the
#: gateway actually serves (Claude 5, GPT-5.4). They are the *direct*
#: provider defaults; a gateway-routed request substitutes
#: :data:`GATEWAY_ANTHROPIC_MODEL_ID` or the gateway's own id.
PROVIDER_DEFAULT_MODEL: dict[LLMProvider, str] = {
    LLMProvider.MINIMAX: "MiniMax-M4",
    LLMProvider.ANTHROPIC: "claude-sonnet-5-5",
    LLMProvider.OPENAI: "gpt-5.4",
    LLMProvider.LLAMA_SERVER: "qwen3-8b-q4_k_m",
}

#: Model id for the Anthropic provider when the endpoint resolves through
#: the Bifrost gateway.
#:
#: The gateway's ``minimax-anthropic`` provider is a *custom*
#: Anthropic-protocol provider backed by MiniMax
#: (``config/bifrost/config.template.json``), so its model catalogue is
#: MiniMax's — no ``claude-*`` id is served by it. The gateway-prefixed id
#: matches the pattern the repo already uses for the Qwen worker
#: (``zai-openai/glm-5-turbo``).
#:
#: The provider id must be the *custom* provider's name, not the base type:
#: a config entry named after a standard provider (``anthropic``) is dropped
#: by the gateway's config-store import, and the gateway then answers
#: ``failed to get config for provider anthropic: not found``.
#:
#: There is no real Anthropic API key in this deployment, so the gateway's
#: Anthropic surface is the only Anthropic-protocol backend available.
GATEWAY_ANTHROPIC_MODEL_ID = "minimax-anthropic/MiniMax-M3"


def default_model_for(provider: LLMProvider) -> str:
    """Return the default model identifier for ``provider``.

    Args:
        provider: The LLM provider to look up.

    Returns:
        The provider's default model id. Falls back to the MiniMax default
        for a provider with no explicit entry.
    """
    return PROVIDER_DEFAULT_MODEL.get(
        provider, PROVIDER_DEFAULT_MODEL[LLMProvider.MINIMAX]
    )


class MemoryBackend(StrEnum):
    """Memory backend storage types for Agno agents."""

    SQLITE = "sqlite"
    POSTGRES = "postgres"
    NONE = "none"


class AgnoLLMConfig(BaseModel):
    """LLM provider configuration for Agno agents.

    Configuration can be set via:
    1. settings/mahavishnu.yaml under agno.llm
    2. settings/local.yaml
    3. Environment variables: MAHAVISHNU_AGNO__LLM__PROVIDER, etc.

    Example YAML:
        agno:
          llm:
            provider: minimax
            model_id: MiniMax-M3
            fallback_providers: [llama_server]
            temperature: 0.7
    """

    provider: LLMProvider = Field(
        default=LLMProvider.MINIMAX,
        description="LLM provider (anthropic, openai, minimax, llama_server)",
    )
    model_id: str = Field(
        default=PROVIDER_DEFAULT_MODEL[LLMProvider.MINIMAX],
        description=(
            "Model identifier for the selected provider (e.g., claude-sonnet-5-5, "
            "gpt-5.4, and qwen3-8b-q4_k_m). Defaults to the provider's own model "
            "when not set explicitly."
        ),
    )
    api_key_env: str | None = Field(
        default=None,
        description="Environment variable name for API key",
    )
    base_url: str | None = Field(
        default=None,
        description=(
            "Base URL override for the provider. None means each provider "
            "resolves its own endpoint: llama-server uses "
            "http://localhost:8081, cloud providers use the Bifrost gateway "
            "when it is routed and their public API otherwise."
        ),
    )
    fallback_providers: list[LLMProvider] = Field(
        default_factory=list,
        description=(
            "Ordered providers to try when the primary provider is unavailable. "
            "The first available provider wins. Empty by default: the shipped "
            "settings/mahavishnu.yaml sets an empty chain on purpose (the "
            "fleet is cloud-only), and the local llama-server provider is not "
            "part of the default chain. An operator who wants a local "
            "fallback configures it explicitly here or in the YAML."
        ),
    )
    temperature: float = Field(
        default=0.7,
        ge=0.0,
        le=2.0,
        description="Sampling temperature",
    )
    max_tokens: int = Field(
        default=4096,
        ge=1,
        le=128000,
        description="Maximum tokens per response",
    )

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def _default_api_key_env(self) -> AgnoLLMConfig:
        """Default ``api_key_env`` to the provider's standard env var.

        Without this, ``api_key_env=None`` would silently fall through
        to ``os.getenv(None)`` (which raises ``TypeError``) if any
        downstream call ever passed ``None`` as the literal
        ``default_env``. The adapter's existing
        ``LLMProviderFactory._get_api_key`` call sites pass non-None
        literal defaults, so today this is a defensive guard — it
        makes the field self-explanatory and prevents future callers
        from re-introducing the same trap.

        llama_server is excluded because it runs locally with no API key.
        """
        if self.api_key_env is not None:
            return self
        default_env = {
            LLMProvider.ANTHROPIC: "ANTHROPIC_API_KEY",
            LLMProvider.OPENAI: "OPENAI_API_KEY",
            LLMProvider.MINIMAX: "MINIMAX_API_KEY",
            LLMProvider.LLAMA_SERVER: None,  # local, no key required
        }.get(self.provider)
        if default_env is not None:
            object.__setattr__(self, "api_key_env", default_env)
        return self

    @model_validator(mode="after")
    def _default_model_id(self) -> AgnoLLMConfig:
        """Resolve ``model_id`` from the provider when the operator did not pin one.

        ``model_id`` is provider-scoped, so a shared default would send
        ``MiniMax-M3`` to llama-server (or the local Qwen id to the MiniMax API,
        which rejects unknown model names). When the model id is left
        unset, it is derived from ``provider`` instead.

        ``model_fields_set`` distinguishes "operator pinned a model id"
        from "the default was used", so an explicit value always survives
        re-validation — the same pattern as :meth:`_default_api_key_env`.
        """
        if "model_id" not in self.model_fields_set:
            object.__setattr__(self, "model_id", default_model_for(self.provider))
        return self


class AgnoMemoryConfig(BaseModel):
    """Memory and storage configuration for Agno agents.

    Memory allows agents to retain context across conversations.

    Example YAML:
        agno:
          memory:
            enabled: true
            backend: sqlite
            db_path: data/agno.db
            num_history_runs: 10
    """

    enabled: bool = Field(default=True, description="Enable agent memory")
    backend: MemoryBackend = Field(
        default=MemoryBackend.NONE,
        description="Memory backend storage type",
    )
    db_path: str = Field(
        default="data/agno.db",
        description="SQLite database path (for sqlite backend)",
    )
    connection_string: str | None = Field(
        default=None,
        description="PostgreSQL connection string (set via env)",
    )
    num_history_runs: int = Field(
        default=10,
        ge=0,
        le=100,
        description="Number of historical runs to retain",
    )

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def validate_postgres_backend(self) -> AgnoMemoryConfig:
        """Cross-field guard: postgres backend requires a connection string.

        Implemented as ``@model_validator(mode="after")`` rather than
        ``@field_validator("connection_string")`` because pydantic v2 does
        NOT run per-field validators when the field is omitted from input —
        which means a postgres backend configured without an explicit
        ``connection_string`` would silently pass validation. The model-level
        validator runs after all fields are populated and catches the
        omission.
        """
        if self.backend == MemoryBackend.POSTGRES and not self.connection_string:
            raise ValueError(
                "connection_string must be set via MAHAVISHNU_AGNO__MEMORY__CONNECTION_STRING "
                "when using postgres backend"
            )
        return self


class AgnoToolsConfig(BaseModel):
    """Tool integration configuration for Agno agents.

    Tools allow agents to interact with external systems via MCP.

    Example YAML:
        agno:
          tools:
            mcp_server_url: http://localhost:8677/mcp
            mcp_transport: sse
            enabled_tools:
              - search_code
              - read_file
              - write_file
    """

    mcp_server_url: str = Field(
        default="http://localhost:8680/mcp",
        description="Mahavishnu MCP server URL for native tool integration",
    )
    # 2026-10-05: flipped default ``"sse"`` → ``"streamable-http"``.
    # The Agno SDK (3.1.1) emits ``WARNING SSE as a standalone
    # transport is deprecated and will be removed in a future
    # release. Please use Streamable HTTP instead.`` whenever
    # ``MCPTools(transport="sse")`` is constructed. ``streamable-http``
    # is one of the Literal["stdio","sse","streamable-http"] values
    # accepted by ``MCPToolsRegistry.initialize`` (line 327 of
    # engines/agno_adapter_impl.py), so the wiring is already in
    # place. Override per-env via
    # ``MAHAVISHNU_AGNO__TOOLS__MCP_TRANSPORT=streamable-http``
    # (or revert to "sse" if a downstream consumer breaks).
    mcp_transport: str = Field(
        default="streamable-http",
        description="MCP transport protocol (streamable-http, sse, stdio)",
    )
    enabled_tools: list[str] = Field(
        default_factory=lambda: [
            "search_code",
            "read_file",
            "write_file",
            "mahavishnu_list_repos",
            "get_repo_info",
            "run_command",
        ],
        description="List of enabled MCP tools",
    )
    tool_timeout_seconds: int = Field(
        default=60,
        ge=5,
        le=600,
        description="Tool execution timeout in seconds",
    )
    enable_native_tools: bool = Field(
        default=True,
        description="Enable native Agno tools (file operations, code analysis)",
    )

    model_config = ConfigDict(extra="forbid")


class AgnoAdapterConfig(BaseModel):
    """Complete Agno adapter configuration.

    Agno provides multi-agent AI orchestration capabilities.

    Configuration can be set via:
    1. settings/mahavishnu.yaml under agno:
    2. settings/local.yaml
    3. Environment variables: MAHAVISHNU_AGNO__ENABLED, etc.

    Example YAML:
        agno:
          enabled: true
          llm:
            provider: minimax
            model_id: MiniMax-M3
            fallback_providers: [llama_server]
          memory:
            enabled: true
            backend: sqlite
          tools:
            mcp_server_url: http://localhost:8677/mcp
          default_timeout_seconds: 300
          max_concurrent_agents: 5

    Example Environment Variables:
        MAHAVISHNU_AGNO__ENABLED=true
        MAHAVISHNU_AGNO__LLM__PROVIDER=anthropic
        MAHAVISHNU_AGNO__LLM__MODEL_ID=claude-sonnet-5-5
    """

    enabled: bool = Field(default=True, description="Enable Agno adapter")

    llm: AgnoLLMConfig = Field(
        default_factory=AgnoLLMConfig,
        description="LLM provider configuration",
    )

    memory: AgnoMemoryConfig = Field(
        default_factory=AgnoMemoryConfig,
        description="Memory and storage configuration",
    )

    tools: AgnoToolsConfig = Field(
        default_factory=AgnoToolsConfig,
        description="Tool integration configuration",
    )

    teams_config_path: str = Field(
        default="settings/agno_teams",
        description="Path to team configuration files",
    )

    default_timeout_seconds: int = Field(
        default=300,
        ge=30,
        le=3600,
        description="Default agent execution timeout",
    )

    max_concurrent_agents: int = Field(
        default=5,
        ge=1,
        le=50,
        description="Maximum concurrent agent executions",
    )

    telemetry_enabled: bool = Field(
        default=True,
        description="Enable OpenTelemetry instrumentation",
    )

    model_config = ConfigDict(extra="forbid")


# ============================================================================
# Existing Configuration Classes
# ============================================================================


class PrefectConfig(BaseModel):
    """Prefect adapter configuration for workflow orchestration.

    Configuration can be set via:
    1. settings/mahavishnu.yaml (committed)
    2. settings/local.yaml (gitignored, local dev)
    3. Environment variables: MAHAVISHNU_PREFECT__API_URL, etc.

    Example YAML:
        prefect:
          enabled: true
          api_url: "http://localhost:4200"
          work_pool: "default"
          timeout_seconds: 300

    Example Environment Variables:
        MAHAVISHNU_PREFECT__API_URL="http://localhost:4200"
        MAHAVISHNU_PREFECT__API_KEY="pnu_xxxxxxxxxxxxx"
    """

    enabled: bool = Field(
        default=True,
        description="Enable Prefect adapter for workflow orchestration",
    )
    api_url: str = Field(
        default="http://localhost:4200",
        description="Prefect API URL (Server or Cloud)",
    )
    api_key: str | None = Field(
        default=None,
        description="Prefect API key (required for Prefect Cloud)",
    )
    workspace: str | None = Field(
        default=None,
        description="Prefect Cloud workspace (format: account/workspace)",
    )
    work_pool: str = Field(
        default="default",
        description="Default work pool for flow execution",
    )
    timeout_seconds: int = Field(
        default=300,
        ge=10,
        le=3600,
        description="Default timeout for API operations (10-3600)",
    )
    max_retries: int = Field(
        default=3,
        ge=0,
        le=10,
        description="Maximum retry attempts for failed operations",
    )
    retry_delay_seconds: float = Field(
        default=1.0,
        ge=0.1,
        le=60.0,
        description="Base delay between retries (exponential backoff)",
    )
    enable_telemetry: bool = Field(
        default=True,
        description="Enable OpenTelemetry instrumentation",
    )
    sync_interval_seconds: int = Field(
        default=60,
        ge=10,
        le=600,
        description="Interval for state synchronization (10-600)",
    )
    webhook_secret: str | None = Field(
        default=None,
        description="Secret for validating Prefect webhooks",
    )

    @model_validator(mode="after")
    def validate_cloud_config(self) -> PrefectConfig:
        """Validate configuration for Prefect Cloud.

        Ensures API key is provided when workspace is specified,
        as Prefect Cloud requires authentication.

        Returns:
            Validated PrefectConfig instance

        Raises:
            ValueError: If workspace is set but api_key is missing
        """
        if self.workspace and not self.api_key:
            raise ValueError(
                "api_key must be set when workspace is specified. "
                "Set via MAHAVISHNU_PREFECT__API_KEY environment variable."
            )
        return self

    model_config = ConfigDict(extra="forbid")


class PoolConfig(BaseModel):
    """Pool management configuration for multi-pool orchestration."""

    enabled: bool = Field(
        default=True,
        description="Enable pool management for multi-pool orchestration",
    )
    default_type: str = Field(
        default="mahavishnu",
        description="Default pool type (mahavishnu, session-buddy, runpod)",
    )
    routing_strategy: str = Field(
        default="least_loaded",
        description="Pool selection strategy (round_robin, least_loaded, random, affinity)",
    )
    # ADR-014 server-side authorization for the specific-pool selectors
    # (AFFINITY, PEER_AFFINITY). The pools a caller may pin: names or
    # ids, and ["*"] means every currently-registered pool.
    #
    # This is a SERVER-SIDE policy. It is deliberately NOT keyed on any
    # wire-supplied value: `caller_kind` is quota attribution only
    # (ADR-014), so a caller that chose its own authorization bucket
    # would be choosing its own permissions. The env var
    # MAHAVISHNU_PEER_AFFINITY_ALLOWLIST (comma-separated) overrides
    # this value — see docs/adr/014-honcho-peer-model-routing-precedence.md.
    #
    # None (the default) means no specific-pool authorization is
    # declared: the router refuses to honour a pinned pool and falls back
    # to its own LEAST_LOADED choice. That is the fail-closed default.
    #
    # This is a PIN gate: it names the pools a caller may choose, and
    # does not restrict where the server routes. A pool the server chose
    # is not the caller's choice.
    #
    # Implements: REQ-POLICY-003
    caller_pool_allowlist: list[str] | None = Field(
        default=None,
        description=(
            "Server-side pools a caller may pin with the affinity "
            "selectors. Pool names or ids; ['*'] means every registered "
            "pool. None means no pinned pool is authorized. Env var: "
            "MAHAVISHNU_PEER_AFFINITY_ALLOWLIST."
        ),
    )
    min_workers: int = Field(
        default=1,
        ge=1,
        le=10,
        description="Default minimum workers per pool",
    )
    max_workers: int = Field(
        default=10,
        ge=1,
        le=100,
        description="Default maximum workers per pool",
    )
    memory_aggregation_enabled: bool = Field(
        default=True,
        description="Enable memory aggregation across pools",
    )
    memory_sync_interval: int = Field(
        default=60,
        ge=10,
        le=600,
        description="Memory sync interval in seconds (10-600)",
    )
    # Tier 1 Phase 4: per-pool queueing model. REQ-002.
    # Default `True` after Phase 3 validation passed. Phase 4
    # staged rollout: per-environment opt-out via
    # settings/local.yaml or env var
    # MAHAVISHNU_POOLS__QUEUEING_ENABLED=false during the first
    # 7-day monitoring window.
    queueing_enabled: bool = Field(
        default=True,
        description="Enable M/M/c wait-time scoring as an additive routing signal (Phase 4 default-on)",
    )
    queueing_warmup_min_observations: int = Field(
        default=100,
        ge=10,
        le=10000,
        description="Minimum observations before the M/M/c model is fit (warmup window)",
    )
    queueing_warmup_min_seconds: float = Field(
        default=600.0,
        ge=10.0,
        le=86400.0,
        description="Wall-clock seconds before a refit is forced (warmup cadence)",
    )
    session_buddy_url: str = Field(
        default="http://localhost:8678/mcp",
        description="Session-Buddy MCP server URL for delegated pools",
    )
    akosha_url: str = Field(
        default="http://localhost:8682/mcp",
        description="Akosha MCP server URL for cross-pool analytics",
    )
    auto_spawn: bool = Field(
        default=False,
        description="When True, the first mahavishnu_pool_route_execute call with an empty registry spawns a default pool before routing. Default-off; opt-in via settings/local.yaml.",
    )
    auto_spawn_type: str = Field(
        default="mahavishnu",
        description="Pool type to auto-spawn (mahavishnu, session-buddy, runpod). Only the 'mahavishnu' type honors auto_spawn_min/max_workers; other types have substrate-fixed sizing.",
    )
    auto_spawn_min_workers: int = Field(
        default=1,
        ge=1,
        le=10,
        description="Minimum workers for the auto-spawned mahavishnu pool. Ignored when auto_spawn_type is not 'mahavishnu'.",
    )
    auto_spawn_max_workers: int = Field(
        default=3,
        ge=1,
        le=100,
        description="Maximum workers for the auto-spawned mahavishnu pool. Ignored when auto_spawn_type is not 'mahavishnu'.",
    )

    # Validators — fail-fast on misconfig at settings-load time.
    # We deliberately use a validator (not a Literal type) because the
    # registry of valid pool types is loaded from mahavishnu.pools._registry
    # (a runtime import that Pydantic v2 Literal can't express).
    @field_validator("auto_spawn_type")
    @classmethod
    def _validate_auto_spawn_type(cls, v: str) -> str:
        """Reject unknown pool types at config-load time with a clear message.

        The validator is eager (Pydantic v2 runs it on instantiation), so
        ``Settings(...)`` raises ValueError BEFORE the MCP server binds its
        port. This is intentional — the user should see the config error
        at startup, not as an opaque substrate error at first dispatch.

        The pools registry import is wrapped in try/except so a settings-only
        consumer (CLI subcommands, test fixtures) doesn't need the full
        pools package to instantiate PoolConfig. If the registry is
        unavailable we skip validation and let downstream callers surface
        the real error at the call site.
        """
        try:
            from mahavishnu.pools._registry import list_pool_types
        except Exception:  # Config validator — registry import failures fall through to "accept the value", letting the call site surface a real error  # background task — broad catch is the documented contract  # noqa: BLE001, RUF100
            return v
        if v not in list_pool_types():
            raise ValueError(
                f"pools.auto_spawn_type={v!r} is not a registered pool type. "
                f"Supported: {', '.join(sorted(list_pool_types()))}"
            )
        return v

    model_config = ConfigDict(extra="forbid")


class ChangepointConfig(BaseModel):
    """Tier 1 Phase 6/8: change-point detector on observability metrics.

    Top-level ``changepoint:`` block (matches ``pi_pool:``, ``runpod_pool:``,
    ``caller_quota:``, ``verification:``, ``worktree_providers:`` precedent)
    so the env-var name documented in the runbook
    (``MAHAVISHNU_CHANGEPOINT__<FIELD>``) actually binds.

    Env var override: ``MAHAVISHNU_CHANGEPOINT__<FIELD>``.

    Req: REQ-005 (CUSUM/Page-Hinkley change-point detection),
    REQ-006 (3-sigma reference detector), REQ-009 (continuous metric
    sample stream via MetricSampler).
    """

    enabled: bool = Field(
        # Phase 6 ships with default OFF; Phase 8 promotes to True.
        # The committed settings/mahavishnu.yaml carries
        # `enabled: true` (the Phase 8 promotion), but a fresh
        # operator that deletes the YAML line gets the safe default.
        default=False,
        description="Enable CUSUM/Page-Hinkley change-point detector on observability metrics (Phase 6 default OFF; flip to true in Phase 8 promotion)",
    )
    target_metric: str = Field(
        default="pool_queue_depth",
        description="Metric name to monitor for change-point detection",
    )
    detector: Literal["cusum", "page_hinkley", "two_stage"] = Field(
        default="cusum",
        description="Detector family: single (cusum/page_hinkley) or two_stage (warn+confirm)",
    )
    slack: float = Field(
        default=0.25,
        ge=0.0,
        le=5.0,
        description="CUSUM slack (k) in standard deviation units; 0.25σ for two-sided CUSUM",
    )
    threshold: float = Field(
        # CAL-1 (round-2 review): empirically tuned for ARL_0 ~10,000
        # on a Gaussian(0, 1) stream with slack=0.25 two-sided CUSUM.
        # The previous default of 8.0 produced ARL_0 ~333 (~30x too
        # sensitive). At threshold=14.0 the sweep shows:
        #   - median ARL_0 ~ 7,162 (vs spec's ~10,000 aspiration)
        #   - mean fires / 10,080 samples ~ 1.64 (well within the §7
        #     v3.1 gate of <= 2)
        #   - median latency on a 0.5-σ shift ~ 50 samples (vs spec's
        #     aspirational <= 30)
        # The §1 latency and §7 FP gates are mathematically in tension
        # for a single two-sided CUSUM — raising threshold to improve
        # ARL_0 makes the 0.5-σ latency worse. We optimize for the §7
        # gate (which gates the rollout playbook) over the §1 latency
        # aspiration. Operators needing tighter 0.5-σ detection should
        # run a parallel Page-Hinkley detector.
        default=14.0,
        gt=0.0,
        le=100.0,
        description="CUSUM/Page-Hinkley decision interval (h); default 14.0 (empirically tuned for ARL_0 ~7,200 on Gaussian(0,1))",
    )
    warn_threshold: float = Field(
        default=8.0,
        gt=0.0,
        le=50.0,
        description="Threshold for the warning detector (only used when detector == 'two_stage'); lower = faster warnings, more noise",
    )
    confirm_threshold: float = Field(
        default=14.0,
        gt=0.0,
        le=50.0,
        description="Threshold for the confirm detector (only used when detector == 'two_stage'); higher = fewer confirmed alerts, slower",
    )
    confirm_window_samples: int = Field(
        default=100,
        gt=0,
        le=10_000,
        description="Max samples between warning and confirmation; if exceeded the state resets to idle",
    )
    reference_detector: str = Field(
        default="three_sigma",
        description="Reference detector running in parallel: 'three_sigma' or 'none'",
    )
    sampler_cadence_seconds: float = Field(
        default=60.0,
        ge=1.0,
        le=3600.0,
        description="MetricSampler tick cadence in seconds (default 60 matches fitness_analyzer TTL)",
    )
    target_mean: float = Field(
        default=0.0,
        description=(
            "In-control process mean for the target metric. "
            "Default 0.0 is only valid for normalized/residual metrics. "
            "For raw counts like 'pool_queue_depth' operators MUST set this "
            "to the steady-state value (e.g. 4.0 for a typical workload) or "
            "the detector will accumulate on baseline traffic and fire "
            "within ~30 samples. See docs/runbooks/MAHAVISHNU_DRIFT_DETECTION.md."
        ),
    )
    target_mean_auto: bool = Field(
        default=False,
        description=(
            "When True, override target_mean with a rolling mean of the "
            "last `target_mean_auto_window` samples after the sampler has "
            "warmed up. Useful when the in-control mean drifts slowly. "
            "Setting both target_mean and target_mean_auto=True falls back "
            "to the explicit value until the auto window fills."
        ),
    )
    target_mean_auto_window: int = Field(
        default=60,
        ge=10,
        le=7200,
        description=(
            "Number of recent samples used to derive target_mean when "
            "target_mean_auto=True (default 60 ≈ 1h at 60s cadence)."
        ),
    )

    model_config = ConfigDict(extra="forbid")


class PiPoolSettings(BaseModel):
    """Configuration for the Pi coding-agent pool (D1).

    Mounted as the top-level ``pi_pool`` sibling on :class:`MahavishnuSettings`.
    Env var override pattern: ``MAHAVISHNU_PI_POOL__<FIELD>``.

    Security: the ``npx_command`` is intentionally narrow — see
    ``_npx_command_allowlist`` and the docs/feature-tracking entry for
    the threat model. The runtime env-stripping denylist (in
    :class:`mahavishnu.pools.pi_pool`) excludes every parent environment
    key whose name starts with ``MAHAVISHNU_``, ``MINIMAX_``, ``ZAI_``,
    ``AKOSHA_``, ``SESSION_BUDDY_``, ``BIFROST_``, or
    ``ONEIRIC_``.

    Req: REQ-PI-001 (npx-command allowlist),
    REQ-PI-003 (env-stripping contract).
    """

    npx_command: tuple[str, ...] = Field(
        default=("npx", "-y", "@earendil-works/pi-coding-agent"),
        description=(
            "Literal-constrained. Must contain 'npx' and the "
            "@earendil-works/pi-coding-agent package. The agent is invoked "
            "as a one-shot CLI: each execute_task spawns one subprocess "
            "with the prompt as a positional arg. Override via env var "
            "MAHAVISHNU_PI_POOL__NPX_COMMAND (comma-separated) to pin a "
            "specific version (e.g. 'npx,-y,@earendil-works/"
            "pi-coding-agent@1.3.0')."
        ),
    )
    enabled: bool = Field(
        default=False,
        description="Enable Pi pool type. Off by default — opt-in per environment.",
    )
    # NOTE (2026-09-27 audit): ``rpc_timeout_seconds``, ``default_model``,
    # ``probe_timeout_seconds``, ``heartbeat_interval_seconds``,
    # ``recipe_path``, ``env_allowlist``, and ``pinned_version`` had no
    # consumer in the Bodai ecosystem — the Pi pool runtime uses
    # hardcoded constants. Kept ``enabled`` (master toggle) and
    # ``npx_command`` (consumed by ``_npx_command_allowlist`` validator
    # and the per-task subprocess launcher). Removed.

    model_config = ConfigDict(extra="forbid")

    # NOTE (2026-09-27 audit): ``_env_allowlist_denylist`` validator was
    # removed along with the ``env_allowlist`` field — there is no longer
    # any user-configurable env-stripping knob to validate. The runtime
    # denylist in ``mahavishnu.pools.pi_pool._FORBIDDEN_ENV_PREFIXES``
    # still applies (REQ-BIFROST-014).

    @model_validator(mode="after")
    def _npx_command_allowlist(self) -> PiPoolSettings:
        """Reject arbitrary-binary NPX invocations.

        Req: REQ-PI-001
        """  # req: REQ-PI-001
        cmd = list(self.npx_command)
        if not cmd:
            from .errors import ConfigurationError

            raise ConfigurationError(
                "pi_pool.npx_command must be a non-empty sequence",
            )
        if cmd[0] not in {"npx", "/usr/local/bin/npx", "/usr/bin/env"}:
            from .errors import ConfigurationError

            raise ConfigurationError(
                f"pi_pool.npx_command[0] must be npx, /usr/bin/env, or "
                f"/usr/local/bin/npx; got {cmd[0]!r}. "
                f"Refusing to start PiPool to prevent arbitrary-binary execution."
            )
        # /usr/bin/env is only safe when it wraps npx directly — otherwise
        # ``/usr/bin/env sh -c 'evil' <pkg>`` would bypass the validator
        # because ``asyncio.create_subprocess_exec`` does not shell-interpret
        # argv. If env is used, the next argv element must be ``npx``.
        if cmd[0] == "/usr/bin/env" and len(cmd) >= 2 and cmd[1] != "npx":
            from .errors import ConfigurationError

            raise ConfigurationError(
                f"pi_pool.npx_command[1] must be 'npx' when cmd[0] is "
                f"'/usr/bin/env' (got {cmd[1]!r}). '/usr/bin/env <other>' would "
                f"spawn <other> directly and bypass the binary allowlist."
            )
        # Belt-and-suspenders: reject any argv that contains a shell-interpreter
        # binary or a shell-flag, even if it slipped through cmd[0]. Catches
        # ``npx sh -c 'evil'`` style attempts via ``npx_command`` overrides.
        # We only reject the specific shell-bypass shapes — not arbitrary
        # ``-flag`` arguments, since npx legitimately takes ``-y``, the
        # package name, the prompt (positional), etc.
        _FORBIDDEN_SHELL_BINARIES: frozenset[str] = frozenset(
            {"sh", "bash", "zsh", "fish", "dash", "ksh", "csh", "tcsh"}
        )
        _FORBIDDEN_SHELL_FLAGS: frozenset[str] = frozenset({"-c", "-i"})
        for idx, arg in enumerate(cmd):
            if idx == 0:
                continue
            base = arg.split("=", 1)[0]
            if arg in _FORBIDDEN_SHELL_BINARIES or base in _FORBIDDEN_SHELL_FLAGS:
                from .errors import ConfigurationError

                raise ConfigurationError(
                    f"pi_pool.npx_command[{idx}] = {arg!r} is a shell-binary or "
                    f"shell-flag and is not permitted in the argv. Refusing to "
                    f"start PiPool to prevent shell injection."
                )
        if "@earendil-works/pi-coding-agent" not in " ".join(cmd):
            from .errors import ConfigurationError

            raise ConfigurationError(
                "pi_pool.npx_command must reference @earendil-works/pi-coding-agent"
            )
        return self


class HNSWIndexConfig(BaseModel):
    """HNSW index configuration for high-performance vector search.

    HNSW (Hierarchical Navigable Small World) is an approximate nearest
    neighbor search algorithm optimized for high-dimensional vectors.

    Performance Targets:
    - 10K+ queries per second with proper tuning
    - ~10-20ms query latency (vs ~100ms for exact search)

    Configuration can be set via:
    1. settings/mahavishnu.yaml under otel_storage.hnsw
    2. settings/local.yaml
    3. Environment variables: MAHAVISHNU_OTEL_STORAGE__HNSW__M, etc.

    Example YAML:
        otel_storage:
          enabled: true
          hnsw:
            m: 16
            ef_construction: 64
            ef_search: 40
    """

    m: int = Field(
        default=16,
        ge=4,
        le=48,
        description="Number of bi-directional links per node (4-48, higher = better recall, more memory)",
    )
    ef_construction: int = Field(
        default=64,
        ge=16,
        le=256,
        description="Search depth during index construction (16-256, higher = better index quality, slower build)",
    )
    ef_search: int = Field(
        default=40,
        ge=10,
        le=200,
        description="Search depth during queries (10-200, higher = better recall, slower search)",
    )

    model_config = ConfigDict(extra="forbid")


class OTelStorageConfig(_OneiricOTelStorageSettings):
    """OpenTelemetry trace storage with PostgreSQL + pgvector.

    Inherits the canonical connection-string / embedding / batching /
    circuit-breaker fields from
    ``oneiric.adapters.observability.settings.OTelStorageSettings`` (the
    upstream Bodai shared settings) and layers on three mahavishnu-only
    extensions:

      - ``enabled`` feature toggle (OTel storage is opt-in here; oneiric
        assumes the caller always wires a pgvector adapter and has no
        concept of "off")
      - ``cache_size`` default + upper bound bumped to 10K / 100K (vs
        oneiric's 1K / 10K) to match the higher-throughput Mahavishnu
        workload
      - ``hnsw`` HNSW index tuning block for 10K+ QPS vector search
        (oneiric has no high-QPS path)

    The ``connection_string`` default is also overridden to ``""`` (vs
    oneiric's insecure ``postgres:postgres@localhost`` literal) so a
    fresh ``OTelStorageConfig()`` instantiation does not leak a known
    credential. ``enabled=False`` plus the overridden default means the
    stricter security validator below only fires when the operator has
    actually opted in.

    The ``validate_connection_string`` field validator is also overridden
    to enforce mahavishnu's stricter ruleset on top of oneiric's basic
    ``postgresql://`` scheme check:
      - non-empty when ``enabled=True``
      - rejection of common default credentials
        (``postgres:postgres``, ``postgres:password``, ``admin:admin``,
        ``root:root``, ``test:test``, bare ``password@``)
      - structural checks for ``@`` separator and database-name segment
    """

    # Override oneiric's insecure default. Operators opt-in explicitly
    # via ``enabled=True`` + connection string; ``enabled=False`` keeps
    # the empty default valid.
    connection_string: str = Field(
        default="",
        description=(
            "PostgreSQL connection string for OTel trace storage. "
            "Required if ``enabled=True``; set via "
            "MAHAVISHNU_OTEL_STORAGE__CONNECTION_STRING."
        ),
    )

    # Override cache_size default + upper bound to keep the higher
    # in-memory cache capacity Mahavishnu has shipped since the
    # ``(increased from 1000)`` field note.
    cache_size: int = Field(
        default=10000,
        ge=100,
        le=100000,
        description="Maximum number of embeddings to cache in memory (increased from 1000)",
    )

    # Mahavishnu-only fields (no upstream equivalent).
    enabled: bool = Field(
        default=False,
        description="Enable OTel trace storage with PostgreSQL + pgvector",
    )
    hnsw: HNSWIndexConfig = Field(
        default_factory=HNSWIndexConfig,
        description="HNSW index configuration for high-performance vector search",
    )

    @field_validator("connection_string")
    @classmethod
    def validate_connection_string(cls, v: str) -> str:
        """Validate OTel storage connection string for security and format.

        Stricter than oneiric's base check (which only verifies the
        ``postgresql://`` scheme prefix). Adds:

        SECURITY CHECKS:
        - Rejects default credentials (e.g., "password@", "postgres:postgres@")
        - Validates postgresql:// or postgres:// scheme
        - Structural checks for ``@`` separator and database name

        The cross-field ``enabled => non-empty connection_string`` gate
        is enforced separately by ``_validate_enabled_requires_connection``
        below. ``field_validator`` cannot reliably depend on
        ``info.data["enabled"]`` because oneiric's parent class
        declares ``connection_string`` first, so this validator runs
        before ``enabled`` is bound.

        Args:
            v: Connection string value

        Returns:
            Validated connection string

        Raises:
            ValueError: If validation fails
        """
        # Allow empty (enabled-gating is done at the model level)
        if not v:
            return v

        # Check for default/insecure credentials
        insecure_patterns = [
            "password@",  # Default password
            "postgres:postgres@",  # Username=password
            "postgres:password@",  # Explicit default
            "admin:admin@",  # Another common default
            "root:root@",  # Common default
            "test:test@",  # Test credentials
        ]

        v_lower = v.lower()
        for pattern in insecure_patterns:
            if pattern in v_lower:
                raise ValueError(
                    f"connection_string contains insecure default credentials: '{pattern}'. "
                    f"Please use a strong, unique password. Set via MAHAVISHNU_OTEL_STORAGE__CONNECTION_STRING "
                    f"environment variable."
                )

        # Validate connection string format
        if not v.startswith(("postgresql://", "postgres://")):
            raise ValueError(
                f"connection_string must use postgresql:// or postgres:// scheme. Got: {v[:30]}..."
            )

        # Basic structure validation (scheme://user:pass@host:port/db)
        if v.count("@") < 1:
            raise ValueError(
                "connection_string missing '@' separator. "
                "Expected format: postgresql://user:password@host:port/database"
            )

        if (
            v.count("/") < 3
        ):  # postgresql:// is 2 slashes, need at least one more for database
            raise ValueError(
                "connection_string missing database name. "
                "Expected format: postgresql://user:password@host:port/database"
            )

        return v

    @model_validator(mode="after")
    def _validate_enabled_requires_connection(self) -> OTelStorageConfig:
        """Cross-field gate: ``enabled=True`` requires a non-empty connection string.

        Run as a model-level (post-field) validator so both ``enabled``
        and ``connection_string`` are bound. A pure ``field_validator``
        cannot enforce this reliably because oneiric's parent class
        declares ``connection_string`` first, so the per-field validator
        fires before ``enabled`` is in ``info.data``.
        """
        if self.enabled and not self.connection_string:
            raise ValueError(
                "connection_string must be set via MAHAVISHNU_OTEL_STORAGE__CONNECTION_STRING "
                "environment variable when enabled is true"
            )
        return self

    model_config = SettingsConfigDict(extra="forbid")


class OTelIngesterConfig(BaseModel):
    """OpenTelemetry trace ingester using Akosha HotStore (DuckDB) or pgvector.

    Configuration can be set via:
    1. settings/mahavishnu.yaml under otel_ingester
    2. settings/local.yaml
    3. Environment variables: MAHAVISHNU__OTEL_INGESTER__STORAGE__TYPE, etc.
    """

    enabled: bool = Field(
        default=False,
        description="Enable OTel trace ingester with Akosha HotStore (DuckDB)",
    )
    hot_store_path: str | None = Field(
        default=None,
        description=(
            "DuckDB database path for OTel ingester. "
            "Uses XDG-compliant path under user data dir by default (~/.local/share/mahavishnu/). "
            "Set ':memory:' for in-memory storage, or an explicit path for a specific location."
        ),
    )
    storage_type: str = Field(
        default="duckdb",
        description=(
            "Storage backend type: 'duckdb' (default, :memory: or file) or 'postgresql' (pgvector). "
            "Set via MAHAVISHNU__OTEL_INGESTER__STORAGE__TYPE"
        ),
    )
    # 2026-09-29: re-introduced. Required when ``storage_type='postgresql'``;
    # read by ``create_otel_ingester()`` in otel_ingester.py. XDG-activatable
    # via ``otel_ingester.pg_url`` in ~/.config/mahavishnu/local.yaml
    # (Oneiric loader picks this up via the standard layered config path).
    # The historical ``MAHAVISHNU__OTEL_INGESTER__STORAGE__PG_URL`` env var
    # continues to work as a fallback for callers that haven't migrated.
    pg_url: str | None = Field(
        default=None,
        description=(
            "PostgreSQL DSN for pgvector storage when storage_type='postgresql'. "
            "Set via ~/.config/mahavishnu/local.yaml under otel_ingester.pg_url "
            "(XDG), or the MAHAVISHNU__OTEL_INGESTER__STORAGE__PG_URL env var "
            "(legacy fallback)."
        ),
    )
    embedding_model: str = Field(
        default="all-MiniLM-L6-v2",
        description="Sentence transformer model for OTel ingester embeddings",
    )
    cache_size: int = Field(
        default=1000,
        ge=100,
        le=10000,
        description="Maximum number of embeddings to cache in memory",
    )
    similarity_threshold: float = Field(
        default=0.7,
        ge=0.0,
        le=1.0,
        description="Minimum similarity score for semantic search",
    )
    turboquant_bits: int | None = Field(
        default=4,
        description=(
            "TurboQuant embedding cache compression bits (3 or 4). "
            "4 gives 8x RAM reduction with 0.978 cosine similarity. "
            "Set to null to disable. Requires turboquant-pro package."
        ),
    )

    @field_validator("turboquant_bits")
    @classmethod
    def _validate_turboquant_bits(cls, v: int | None) -> int | None:
        if v is not None and v not in (3, 4):
            raise ValueError(f"turboquant_bits must be 3 or 4, got {v}")
        return v

    @field_validator("storage_type")
    @classmethod
    def _validate_storage_type(cls, v: str) -> str:
        if v not in ("duckdb", "postgresql"):
            raise ValueError(f"storage_type must be 'duckdb' or 'postgresql', got {v}")
        return v

    model_config = ConfigDict(extra="forbid")


class OpenSearchConfig(BaseModel):
    """OpenSearch configuration for vector storage and observability."""

    endpoint: str = Field(
        default="https://localhost:9200",
        description="OpenSearch endpoint for vector storage and observability",
    )
    index_name: str = Field(
        default="mahavishnu_code",
        description="OpenSearch index name for code vectors",
    )
    verify_certs: bool = Field(
        default=True,
        description="Verify SSL certificates for OpenSearch connection",
    )
    ca_certs: str | None = Field(
        default=None,
        description="Path to CA certificate file for OpenSearch",
    )
    use_ssl: bool = Field(
        default=True,
        description="Use SSL for OpenSearch connection",
    )
    ssl_assert_hostname: bool = Field(
        default=True,
        description="Assert hostname for OpenSearch SSL connection",
    )
    ssl_show_warn: bool = Field(
        default=True,
        description="Show SSL warnings for OpenSearch connection",
    )

    model_config = ConfigDict(extra="forbid")


class DLQConfig(BaseModel):
    """Dead Letter Queue configuration.

    Controls fail-closed behavior for the DLQ when OpenSearch is unreachable.
    By default, the DLQ silently falls back to a per-process in-memory queue
    (preserves the original back-compat behavior).
    """

    fail_on_opensearch_unavailable: bool = Field(
        default=False,
        description=(
            "When True, the DLQ raises instead of silently dropping tasks "
            "to in-memory storage when OpenSearch is unreachable. Recommended "
            "for multi-node production deployments."
        ),
    )

    max_size: int = Field(
        default=10000,
        description=(
            "Maximum number of failed tasks the DLQ holds in memory. When the "
            "queue is full, ``enqueue`` raises ``ValueError``. Per-process; "
            "the canonical durable copy lives in OpenSearch."
        ),
    )

    model_config = ConfigDict(extra="forbid")


class AuthConfig(BaseModel):
    """Authentication configuration for JWT tokens."""

    enabled: bool = Field(
        default=False,
        description="Enable JWT authentication",
    )
    secret: str | None = Field(
        default=None,
        description="JWT secret (must be set via environment if auth enabled)",
    )
    algorithm: str = Field(
        default="HS256",
        description="JWT algorithm (HS256 or RS256)",
    )
    expire_minutes: int = Field(
        default=60,
        ge=5,
        le=1440,
        description="JWT token expiration in minutes (5-1440)",
    )

    @model_validator(mode="after")
    def validate_secret(self) -> AuthConfig:
        """Validate auth secret is set if auth is enabled."""
        if self.enabled and not self.secret:
            raise ValueError(
                "secret must be set via MAHAVISHNU_AUTH__SECRET "
                "environment variable when enabled is true"
            )
        return self

    model_config = ConfigDict(extra="forbid")


class IdentityConfig(BaseModel):
    """Which identity channel the MCP auth gate trusts.

    Two modes, and the difference is the whole point:

    ``claimed``
        The gate authorises the ``user_id`` the caller sent in the
        tool-call arguments. This is mahavishnu's historical behaviour
        and the default. It is *not* an authentication: any client that
        can reach the server can name an existing principal and pass
        the RBAC lookup.

    ``verified``
        The gate authorises only the principal a **bound credential**
        names — the fleet credential, the per-process self-call token,
        or a declared principal's own credential. The caller's
        ``user_id`` argument is ignored, and a request that presents no
        credential is denied.

    See ``docs/decisions/2026-12-04-verified-identity-channel.md`` for
    the rule and ``docs/plans/2026-12-05-verified-identity-channel.md``
    for the rollout.
    """

    mode: Literal["claimed", "verified"] = Field(
        default="claimed",
        description=(
            "Whether the MCP gate trusts a claimed name or a verified "
            "principal. Env var: MAHAVISHNU_IDENTITY__MODE"
        ),
    )

    model_config = ConfigDict(extra="forbid")


class SubscriptionAuthConfig(BaseModel):
    """Subscription-based authentication configuration (e.g., Claude Code)."""

    enabled: bool = Field(
        default=False,
        description="Enable subscription-based authentication",
    )
    secret: str | None = Field(
        default=None,
        description="Subscription auth secret (must be set via environment if enabled)",
    )
    algorithm: str = Field(
        default="HS256",
        description="Subscription auth algorithm (HS256 or RS256)",
    )
    expire_minutes: int = Field(
        default=60,
        ge=5,
        le=1440,
        description="Subscription token expiration in minutes (5-1440)",
    )

    @model_validator(mode="after")
    def validate_secret(self) -> SubscriptionAuthConfig:
        """Validate subscription auth secret is set if enabled."""
        if self.enabled and not self.secret:
            raise ValueError(
                "secret must be set via MAHAVISHNU_SUBSCRIPTION_AUTH__SECRET "
                "environment variable when enabled is true"
            )
        return self

    model_config = ConfigDict(extra="forbid")


class SessionBuddyPollingConfig(BaseModel):
    """Session-Buddy telemetry polling configuration."""

    enabled: bool = Field(
        default=False,
        description="Enable Session-Buddy telemetry polling",
    )
    endpoint: str = Field(
        default="http://localhost:8678/mcp",
        description="Session-Buddy MCP server URL for polling",
    )
    interval_seconds: int = Field(
        default=30,
        ge=5,
        le=600,
        description="Polling interval in seconds (5-600)",
    )
    timeout_seconds: int = Field(
        default=10,
        ge=1,
        le=60,
        description="HTTP timeout for MCP calls in seconds (1-60)",
    )
    max_retries: int = Field(
        default=3,
        ge=1,
        le=10,
        description="Maximum retry attempts for failed MCP calls (1-10)",
    )
    retry_delay_seconds: int = Field(
        default=5,
        ge=1,
        le=60,
        description="Base retry delay in seconds (1-60)",
    )
    circuit_breaker_threshold: int = Field(
        default=5,
        ge=1,
        le=20,
        description="Consecutive failures before circuit breaker opens (1-20)",
    )
    metrics_to_collect: list[str] = Field(
        default_factory=lambda: [
            "get_activity_summary",
            "get_workflow_metrics",
            "get_session_analytics",
            "get_performance_metrics",
        ],
        description="List of MCP tools to poll for metrics",
    )

    model_config = ConfigDict(extra="forbid")


class QualityControlConfig(BaseModel):
    """Quality control configuration for Crackerjack QC.

    Default behavior: QC is OFF, because the Crackerjack service is rarely
    reachable in test/dev environments and the dependency-health gate will
    block any workflow execution when QC is enabled but the service is
    unreachable (``MH``V-306 ExternalServiceError).

    Production deployments should set ``enabled: true`` in
    ``settings/mahavishnu.yaml`` or via
    ``MAHAVISHNU_QC__ENABLED=true``. Settings/local.yaml and the
    ``execute_workflow()`` entry point accept the explicit override
    ``app.config.qc.enabled = True`` too.
    """

    enabled: bool = Field(
        default=False,
        description="Enable Crackerjack QC (default OFF — opt-in for production)",
    )
    min_score: int = Field(
        default=80,
        ge=0,
        le=100,
        description="Minimum QC score threshold (0-100)",
    )
    checks: list[str] = Field(
        default_factory=lambda: ["linting", "type_checking", "security_scan"],
        description="List of QC checks to perform",
    )
    crackerjack_url: str = Field(
        default="http://localhost:8676/mcp",
        description="Crackerjack MCP server URL",
    )

    model_config = ConfigDict(extra="forbid")


class SessionConfig(BaseModel):
    """Session management configuration."""

    enabled: bool = Field(
        default=True,
        description="Enable Session-Buddy checkpoints",
    )
    checkpoint_interval: int = Field(
        default=60,
        ge=10,
        le=600,
        description="Checkpoint interval in seconds (10-600)",
    )

    model_config = ConfigDict(extra="forbid")


class ResilienceConfig(BaseModel):
    """Resilience configuration for retries and circuit breakers."""

    retry_max_attempts: int = Field(
        default=3,
        ge=1,
        le=10,
        description="Maximum retry attempts (1-10)",
    )
    retry_base_delay: float = Field(
        default=1.0,
        ge=0.1,
        le=60.0,
        description="Base retry delay in seconds (0.1-60)",
    )
    circuit_breaker_threshold: int = Field(
        default=5,
        ge=1,
        le=100,
        description="Consecutive failures before circuit opens (1-100)",
    )
    timeout_per_repo: int = Field(
        default=300,
        ge=30,
        le=3600,
        description="Timeout per repo in seconds (30-3600)",
    )

    model_config = ConfigDict(extra="forbid")


class ObservabilityConfig(BaseModel):
    """Observability configuration for metrics and tracing."""

    metrics_enabled: bool = Field(
        default=False,
        description=(
            "Enable OpenTelemetry metric export. Off by default because "
            "export is a deployment choice, not a capability one. Metrics "
            "and traces have SEPARATE destinations -- metrics go to "
            "observability.otlp_metrics_endpoint (Alloy, :14318), traces "
            "to observability.otlp_endpoint (the substrate, :4318) -- "
            "because the substrate's OTLP/HTTP listener serves /v1/traces "
            "only. Instruments still record in-process -- this gates export, "
            "not collection. Flip on when a deployment wants its series "
            "exported."
        ),
    )
    tracing_enabled: bool = Field(
        default=True,
        description="Enable distributed tracing",
    )
    # REQ-TSQ-007 (docs/plans/2026-09-26-tool-surface-quality.md): independent
    # flag so the tool-call enrichment layer can be on even when OTel tracing
    # is off. Phase 2's audit_top_tool_calls.py needs the per-tool signal
    # regardless of whether spans are being exported.
    tool_enrichment_enabled: bool = Field(
        default=False,
        description=(
            "Enable the local tool-call span enrichment layer "
            "(task_class, selector, outcome, duration_ms). Independent of "
            "tracing_enabled so Phase 2's top-N enumeration can run with "
            "OTel tracing disabled. Requires the FastMCP telemetry middleware "
            "to be installed (gated on tracing_enabled)."
        ),
    )
    otlp_endpoint: str = Field(
        default="http://localhost:4318",
        description=(
            "OTLP/HTTP endpoint for TRACES. Points at the substrate "
            "receiver, which persists spans into ``spans_substrate``. "
            "HTTP is not a preference: this process forks (git, tmux, "
            "workers), and the OTLP/gRPC exporter loads grpcio, whose "
            "background threads make every fork produce a child that dies "
            "with SIGILL on macOS. See "
            "docs/decisions/2026-11-16-no-grpc-in-forking-processes.md."
        ),
    )
    otlp_metrics_endpoint: str = Field(
        default="http://localhost:14318",
        description=(
            "OTLP/HTTP endpoint for METRICS. Points at Alloy, which "
            "exports the series to prometheus on :12345 for Grafana. "
            "Separate from otlp_endpoint because the substrate's OTLP/HTTP "
            "listener serves /v1/traces only."
        ),
    )
    # R3-L2 (round-4 observability review): the field was claimed in
    # the runbook and code but never declared on ObservabilityConfig.
    # extra: forbid caused the env-var override to raise ValidationError
    # at startup, leaving operators with the broken repo-relative
    # default. Declaring the field with default=None makes the override
    # actually work.
    drift_runbook_url: str | None = Field(
        default=None,
        description=(
            "Override the absolute URL emitted on the "
            "mahavishnu.observability.drift_detected OTel span as "
            "the runbook_url attribute. Default is the repo-relative "
            "path 'docs/runbooks/MAHAVISHNU_DRIFT_DETECTION.md' (works "
            "for offline / local-only deployments). Set to an absolute "
            "https:// URL in production so on-call operators can follow "
            "the link from a trace viewer at 3 a.m. Env var override: "
            "MAHAVISHNU_OBSERVABILITY__DRIFT_RUNBOOK_URL."
        ),
    )

    model_config = ConfigDict(extra="forbid")


class MonitoringConfig(BaseModel):
    """Monitoring configuration for routing metrics and alerting."""

    routing_metrics_port: int = Field(
        default=9091,
        ge=1024,
        le=65535,
        description="Deprecated dedicated routing metrics port kept for compatibility during migration",
    )
    routing_metrics_enabled: bool = Field(
        default=True,
        description="Enable routing metrics registration on the shared /metrics endpoint",
    )

    model_config = ConfigDict(extra="forbid")


# ============================================================================
# A2A (Agent-to-Agent) Protocol Configuration
# ============================================================================


class A2ACapabilitiesSettings(BaseModel):
    """Capabilities advertised in our outbound A2A agent card."""

    model_config = ConfigDict(extra="forbid")

    streaming: bool = True
    pushNotifications: bool = False


class A2ACardSettings(BaseModel):
    """Fields used to build the /.well-known/agent.json response."""

    model_config = ConfigDict(extra="forbid")

    name: str = "Mahavishnu"
    description: str = "Bodai ecosystem orchestrator"
    version: str = ""  # empty → _get_version() consulted at request time
    capabilities: A2ACapabilitiesSettings = A2ACapabilitiesSettings()
    skills: list[dict[str, str]] = []

    @field_validator("skills")
    @classmethod
    def _validate_skills(cls, v: list[dict[str, str]]) -> list[dict[str, str]]:
        required = {"id", "name", "description"}
        for i, skill in enumerate(v):
            missing = required - set(skill.keys())
            if missing:
                raise ValueError(f"skill[{i}] missing required keys: {missing}")
        return v


class A2AAgentEntry(BaseModel):
    """One entry in the outbound agent registry (from settings/mahavishnu.yaml)."""

    model_config = ConfigDict(extra="forbid")

    name: str
    url: str
    description: str = ""
    api_key_env: str | None = None  # env var name; resolved to actual value at runtime

    @field_validator("url")
    @classmethod
    def _validate_url_scheme(cls, v: str) -> str:
        from urllib.parse import urlparse

        scheme = urlparse(v).scheme
        if scheme not in ("http", "https"):
            raise ValueError(
                f"A2A agent URL must use http or https, got scheme {scheme!r}"
            )
        return v


class A2ASettings(BaseModel):
    """Top-level A2A configuration block."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    component_name: str = Field(
        default="a2a",
        description=(
            "Identifier used by ``build_execute_fn`` in log lines. Mirror "
            "field of the same name on ``ACPSettings`` so the factory's "
            "caller_label discovery works for both protocols."
        ),
    )
    require_auth: bool = Field(
        default=True,
        description=(
            "Require Bearer token on /tasks/send and /tasks/sendSubscribe. "
            "Token is sourced from auth.secret. Set False only for trusted-network deployments."
        ),
    )
    task_timeout_seconds: float = Field(
        default=600.0,
        ge=5.0,
        le=3600.0,
        description="Maximum seconds to wait for execute_fn on /tasks/sendSubscribe before timing out.",
    )
    execute_fn_timeout_seconds: float = Field(
        default=600.0,
        ge=5.0,
        le=3600.0,
        description=(
            "Maximum seconds for the central ``build_execute_fn`` factory "
            "to await the underlying executor. Phase 1.5 centralizes this "
            "knob; A2A and ACP both read from this field on their settings."
        ),
    )
    card: A2ACardSettings = A2ACardSettings()
    agents: list[A2AAgentEntry] = []


class ACPSettings(BaseModel):
    """ACP (Agent Client Protocol) settings — stdio JSON-RPC 2.0 dispatcher.

    Configured under ``MahavishnuSettings.acp`` (or ``settings.local.yaml``).
    The dispatcher reads this at module-level ``serve()`` startup; missing
    fields default to the historical values that the Phase 2 dispatcher
    shipped with (600 s execute timeout, 16 concurrent sessions).

    ``component_name`` exists so the factory's structured log lines can
    identify which protocol emitted a given execute_fn timeout.

    ``app`` is a runtime injection point: an ACP CLI can construct a
    ``MahavishnuApp`` (or any object exposing ``.execute(payload)``) and
    attach it via ``ACPSettings(app=shim)`` so ``build_execute_fn`` wires
    real work instead of the echo stub. ``exclude=True`` keeps the
    runtime object out of ``model_dump()`` output — it is never a
    configuration value sourced from YAML or env vars.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    component_name: str = Field(
        default="acp",
        description="Identifier used by ``build_execute_fn`` in log lines.",
    )
    execute_fn_timeout_seconds: float = Field(
        default=600.0,
        ge=5.0,
        le=3600.0,
        description=(
            "Maximum seconds for ``build_execute_fn`` to await the underlying executor. "
            "Mirrors ``A2ASettings.execute_fn_timeout_seconds``."
        ),
    )
    session_timeout_seconds: float = Field(
        default=600.0,
        ge=5.0,
        le=3600.0,
        description=(
            "Per-``session/prompt`` timeout enforced by the dispatcher via "
            "``asyncio.wait_for``. Independent of the executor-level timeout "
            "above — the smaller of the two wins when both apply."
        ),
    )
    max_concurrent_sessions: int = Field(
        default=16,
        ge=1,
        le=1024,
        description="Session cap above which ``-32004`` is returned.",
    )
    app: Any = Field(
        default=None,
        exclude=True,
        description=(
            "Runtime injection point — a duck-typed object exposing "
            "``.execute(payload: dict) -> Awaitable[Any]`` that the factory "
            "wraps with the configured timeout. Defaults to None, which "
            "falls back to the echo stub. The ACP CLI attaches a "
            "``MahavishnuApp``-backed shim here in production; tests attach "
            "a mock. Excluded from serialization (never a config value)."
        ),
    )


class CallerQuotaConfig(BaseModel):
    """Per-caller_kind fixed-window quota for ``pool_route_execute``."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(
        default=True,
        description="Enforce caller-kind quotas on dispatch",
    )
    default: int = Field(
        default=60,
        ge=1,
        le=10000,
        description="Default quota per caller_kind per window",
    )
    window_seconds: int = Field(
        default=60,
        ge=60,
        le=86400,
        description="Rolling quota window in seconds",
    )


class PersistenceConfig(BaseModel):
    """Storage-consolidation PostgreSQL connection settings."""

    model_config = ConfigDict(extra="forbid")

    postgres_url: str = Field(
        default="",
        description=(
            "PostgreSQL connection URL for metrics persistence. Set via "
            "MAHAVISHNU_PERSISTENCE__POSTGRES_URL."
        ),
    )


class ContainerSettings(BaseModel):
    """Runtime discovery and socket settings for the container worker."""

    runtime: str | None = Field(
        default=None,
        description="Container runtime to use; null = auto-detect (orbstack > docker > podman)",
    )
    # NOTE (2026-09-27 audit): ``socket_path`` had no consumer in the
    # Bodai ecosystem — the container worker uses auto-discovered socket
    # paths (``runtime`` is the toggle). Removed.


class WorkerConfig(BaseModel):
    """Worker orchestration configuration for headless AI execution."""

    enabled: bool = Field(
        default=True,
        description="Enable worker orchestration for headless AI execution",
    )
    max_concurrent: int = Field(
        default=10,
        ge=1,
        le=100,
        description="Maximum number of concurrent workers (1-100)",
    )
    permission_modes: dict[str, str] = Field(
        default_factory=dict,
        description=(
            "Per-worker-type override of the agent's approval/sandbox mode, "
            "e.g. {'terminal-claude': 'plan'}. The value is substituted into "
            "the registry command at spawn time and validated against the "
            "allowlist for that CLI (see workers.registry.PERMISSION_MODES). "
            "Types not listed here keep the registry default."
        ),
    )

    model_config = ConfigDict(extra="forbid")


_CAPABILITY_ID_PATTERN = r"^[a-z]+:[a-z0-9._-]+$"


class WorkerEntry(BaseModel):
    """One worker registration, loaded from ``settings/mahavishnu.yaml:worker_registry.entries[]``."""

    model_config = ConfigDict(extra="forbid")
    worker_type: str
    name: str = ""  # default empty so the field is optional in YAML
    description: str = ""
    command_argv: list[str] = Field(default_factory=list)
    completion_markers: list[str] = Field(default_factory=list)
    provides: list[str] = Field(default_factory=list)  # CapabilityId strings
    tags: list[str] = Field(default_factory=list)
    requires_tool: str | None = None
    required_env: list[str] = Field(default_factory=list)
    auth_kind: str = "none"
    runtime_kind: str = "shell"
    one_shot: bool = False
    default_timeout: int = 300

    @field_validator("provides")
    @classmethod
    def _validate_provides(cls, v: list[str]) -> list[str]:
        import re

        pat = re.compile(_CAPABILITY_ID_PATTERN)
        for cap_id in v:
            if not pat.match(cap_id):
                raise ValueError(
                    f"provides entry {cap_id!r} does not match {_CAPABILITY_ID_PATTERN!r}"
                )
        return v

    @field_validator("worker_type")
    @classmethod
    def _validate_worker_type(cls, v: str) -> str:
        if not v:
            raise ValueError("worker_type must be non-empty")
        return v


class WorkerRegistryConfig(BaseModel):
    """Loaded from ``worker_registry:`` block in ``settings/mahavishnu.yaml``.

    Each entry corresponds to one terminal-* worker type. The keys
    here are the SAME string keys as the legacy ``WORKER_REGISTRY``,
    so this is a drop-in replacement.

    NOTE: The name is ``worker_registry`` (not ``workers``) because
    ``MahavishnuSettings.workers`` is already taken by the runtime
    WorkerConfig block at :2263 of core/config.py.
    """

    model_config = ConfigDict(extra="forbid")
    entries: list[WorkerEntry] = Field(default_factory=list)


class AdapterConfig(BaseModel):
    """Orchestration adapter configuration."""

    prefect_enabled: bool = Field(
        default=True,
        description="Enable Prefect adapter for high-level orchestration",
    )
    llamaindex_enabled: bool = Field(
        default=True,
        description="Enable LlamaIndex adapter for RAG and knowledge bases",
    )
    agno_enabled: bool = Field(
        default=True,
        description="Enable Agno adapter for agent-based workflows",
    )
    hatchet_enabled: bool = Field(
        default=False,
        description="Enable Hatchet adapter for durable event-driven agent loops",
    )

    model_config = ConfigDict(extra="forbid")


class HatchetConfig(BaseModel):
    """Hatchet workflow engine configuration.

    Configuration can be set via:
    1. settings/mahavishnu.yaml under hatchet:
    2. settings/local.yaml
    3. Environment variables: MAHAVISHNU_HATCHET__SERVER_URL, etc.

    Example YAML:
        hatchet:
          server_url: "localhost:7077"
          namespace: "mahavishnu"
          poll_interval_seconds: 2.0
          task_timeout_seconds: 300
    """

    server_url: str = Field(
        default="localhost:7077",
        description="Hatchet gRPC server address (host:port)",
    )
    namespace: str = Field(
        default="mahavishnu",
        description="Hatchet namespace for workflow isolation",
    )
    poll_interval_seconds: float = Field(
        default=2.0,
        ge=0.1,
        le=60.0,
        description="Polling interval when waiting for run completion",
    )
    task_timeout_seconds: int = Field(
        default=300,
        ge=10,
        le=3600,
        description="Maximum seconds to wait for a single Hatchet task",
    )
    use_embedded: bool = Field(
        default=False,
        description=(
            "Run Hatchet's embedded engine in-process instead of connecting to "
            "a server. The embedded engine needs neither Docker nor an API "
            "token, and issues its own address and token at startup, so it "
            "is the self-contained local path."
        ),
    )

    model_config = ConfigDict(extra="forbid")


class LLMConfig(BaseModel):
    """LLM configuration for LlamaIndex and Agno."""

    model: str = Field(
        default="qwen3-8b-q4_k_m",
        description="LLM model name (e.g., qwen3-8b-q4_k_m, llama2)",
    )
    base_url: str = Field(
        default="http://localhost:8081",
        description="Base URL for llama-server (llama.cpp) or custom OpenAI-compatible endpoints",
    )

    model_config = ConfigDict(extra="forbid")


class AdapterRegistryConfig(BaseModel):
    """Adapter registry configuration for security and discovery control.

    Configuration can be set via:
    1. settings/mahavishnu.yaml under adapter_registry:
    2. settings/local.yaml
    3. Environment variables: MAHAVISHNU_ADAPTER_REGISTRY__ENABLED, etc.

    Example YAML:
        adapter_registry:
          enabled: true
          allowlist_patterns:
            - "mahavishnu.adapters.*"
            - "mahavishnu.engines.*"
          verify_signatures: false
          reject_unsigned: false
    """

    enabled: bool = Field(
        default=True,
        description="Enable hybrid adapter registry with Oneiric discovery",
    )
    allowlist_patterns: list[str] = Field(
        default_factory=lambda: [
            "mahavishnu.adapters.*",
            "mahavishnu.engines.*",
        ],
        description="Allowed adapter module patterns (security filter)",
    )
    verify_signatures: bool = Field(
        default=False,
        description="Verify adapter signatures (future security feature)",
    )
    reject_unsigned: bool = Field(
        default=False,
        description="Reject unsigned adapters in production mode",
    )
    cache_ttl_seconds: int = Field(
        default=300,
        ge=0,
        le=3600,
        description="Adapter metadata cache TTL (0 to disable)",
    )
    discovery_timeout_seconds: int = Field(
        default=30,
        ge=5,
        le=120,
        description="Timeout for adapter discovery operations",
    )

    model_config = ConfigDict(extra="forbid")


class OneiricMCPConfig(BaseModel):
    """MCP adapter registry integration configuration.

    The old Oneiric MCP gRPC registry was absorbed into Oneiric's canonical
    FastMCP adapter-registry tools, served by the Oneiric MCP server. The
    class name is retained for settings compatibility with existing
    ``oneiric_mcp`` config blocks.
    """

    enabled: bool = Field(
        default=False,
        description="Enable MCP adapter registry discovery",
    )
    base_url: str = Field(
        default="http://localhost:8681/mcp",
        description="Oneiric MCP server base URL for adapter registry tools",
    )
    timeout_sec: int = Field(
        default=30,
        ge=5,
        le=120,
        description="MCP MCP request timeout in seconds (5-120)",
    )
    cache_ttl_sec: int = Field(
        default=300,
        ge=0,
        le=3600,
        description="Adapter list cache TTL in seconds (0 to disable, default: 300)",
    )
    token: str | None = Field(
        default=None,
        description="Optional bearer token for MCP MCP when authentication is enabled",
    )
    circuit_breaker_threshold: int = Field(
        default=3,
        ge=1,
        le=10,
        description="Adapter failures before circuit breaker opens (1-10)",
    )
    circuit_breaker_duration_sec: int = Field(
        default=300,
        ge=60,
        le=3600,
        description="Seconds to block adapter after circuit breaker opens (60-3600)",
    )

    model_config = ConfigDict(extra="forbid")


# ============================================================================
# Goal-Driven Teams Configuration
# ============================================================================


class FallbackStrategy(StrEnum):
    """Fallback strategy when goal parsing fails."""

    SIMPLE = "simple"  # Use simple keyword extraction
    REJECT = "reject"  # Reject the goal with error
    DEFAULT_TEAM = "default_team"  # Use a default team configuration


class GoalParsingConfig(BaseModel):
    """Goal parsing configuration for Goal-Driven Teams.

    Configuration can be set via:
    1. settings/mahavishnu.yaml under goal_teams.goal_parsing
    2. settings/local.yaml
    3. Environment variables: MAHAVISHNU_GOAL_TEAMS__GOAL_PARSING__MIN_LENGTH, etc.

    Example YAML:
        goal_teams:
          goal_parsing:
            min_length: 10
            max_length: 2000
            fallback_strategy: simple
    """

    min_length: int = Field(
        default=10,
        ge=1,
        le=100,
        description="Minimum goal length in characters",
    )
    max_length: int = Field(
        default=2000,
        ge=100,
        le=10000,
        description="Maximum goal length in characters",
    )
    fallback_strategy: FallbackStrategy = Field(
        default=FallbackStrategy.SIMPLE,
        description="Fallback strategy when goal parsing fails",
    )

    model_config = ConfigDict(extra="forbid")


class GoalTeamsLimitsConfig(BaseModel):
    """Limits configuration for Goal-Driven Teams.

    Configuration can be set via:
    1. settings/mahavishnu.yaml under goal_teams.limits
    2. settings/local.yaml
    3. Environment variables: MAHAVISHNU_GOAL_TEAMS__LIMITS__MAX_TEAMS_PER_USER, etc.

    Example YAML:
        goal_teams:
          limits:
            max_teams_per_user: 10
            team_ttl_hours: 24
            max_concurrent_executions: 5
    """

    max_teams_per_user: int = Field(
        default=10,
        ge=1,
        le=100,
        description="Maximum active teams per user",
    )
    team_ttl_hours: int = Field(
        default=24,
        ge=0,
        le=168,
        description="Team time-to-live in hours (0 for no expiry, max 1 week)",
    )
    max_concurrent_executions: int = Field(
        default=5,
        ge=1,
        le=50,
        description="Maximum concurrent team executions",
    )

    model_config = ConfigDict(extra="forbid")


class EventBridgeConfig(BaseModel):
    """Operator toggle for the Oneiric EventBridge publisher.

    The publisher module (``mahavishnu.core.events.mahavishnu_publisher``)
    accepts an injected ``publisher``. This settings class controls
    whether a publisher is constructed at app startup and wired into
    the WebSocketServer's ``_event_publisher`` slot.

    Mirrors ``akosha.config.EventBridgeConfig`` and
    ``crackerjack.config.EventBridgeSettings``. Defaults are conservative
    (enabled=False, dry_run=True) so existing installs see no behavior
    change until operators opt in.

    Production wiring is opt-in: the publisher is constructed only when
    ``enabled=True``. With ``dry_run=True``, the envelope is logged but
    not transmitted; set ``dry_run=False`` to actually emit events.
    """

    enabled: bool = Field(
        default=False,
        description="Master toggle for the Mahavishnu-side EventBridge publisher.",
    )
    endpoint: str = Field(
        default="",
        description=(
            "Optional: external EventBridge ingestion URL. Empty means use "
            "the in-process Oneiric EventBridge default transport."
        ),
    )
    dry_run: bool = Field(
        default=True,
        description=(
            "When True, envelopes are logged but not transmitted. Operators "
            "must explicitly set dry_run=False to actually emit events."
        ),
    )


class GoalTeamsFeatureFlags(BaseModel):
    """Feature flags for Goal-Driven Teams.

    These flags control access to various Goal-Driven Teams features
    and can be configured via settings/mahavishnu.yaml.

    Configuration can be set via:
    1. settings/mahavishnu.yaml under goal_teams.feature_flags
    2. settings/local.yaml
    3. Environment variables: MAHAVISHNU_GOAL_TEAMS__FEATURE_FLAGS__MCP_TOOLS_ENABLED, etc.

    Example YAML:
        goal_teams:
          enabled: true  # Master switch
          feature_flags:
            mcp_tools_enabled: true
            cli_commands_enabled: true
            llm_fallback_enabled: true
            websocket_broadcasts_enabled: true
            prometheus_metrics_enabled: true
            learning_system_enabled: false
            auto_mode_selection_enabled: true
            custom_skills_enabled: false
    """

    # Core feature flags
    mcp_tools_enabled: bool = Field(
        default=True,
        description="Enable MCP tools for goal-driven teams",
    )
    cli_commands_enabled: bool = Field(
        default=True,
        description="Enable CLI commands for goal-driven teams",
    )

    # Advanced feature flags
    llm_fallback_enabled: bool = Field(
        default=True,
        description="Enable LLM fallback for goal parsing when pattern matching fails",
    )
    websocket_broadcasts_enabled: bool = Field(
        default=True,
        description="Enable WebSocket broadcasts for team events",
    )
    eventbridge: EventBridgeConfig = Field(
        default_factory=EventBridgeConfig,
        description=(
            "Oneiric EventBridge publisher settings. When enabled=True "
            "and dry_run=False, an EventBridgePublisher is constructed "
            "at app startup and wired into the workflow broadcast path."
        ),
    )
    prometheus_metrics_enabled: bool = Field(
        default=True,
        description="Enable Prometheus metrics for team monitoring",
    )

    # Experimental features
    learning_system_enabled: bool = Field(
        default=False,
        description="Enable learning system (Phase 3 feature)",
    )
    auto_mode_selection_enabled: bool = Field(
        default=True,
        description="Enable automatic mode selection based on goal analysis",
    )
    custom_skills_enabled: bool = Field(
        default=False,
        description="Enable custom skills for team creation",
    )

    model_config = ConfigDict(extra="forbid")


class GoalTeamsConfig(BaseModel):
    """Goal-Driven Teams configuration.

    Goal-Driven Teams allow users to specify natural language goals
    that are automatically parsed and routed to appropriate teams.

    Configuration can be set via:
    1. settings/mahavishnu.yaml under goal_teams:
    2. settings/local.yaml
    3. Environment variables: MAHAVISHNU_GOAL_TEAMS__ENABLED, etc.

    Example YAML:
        goal_teams:
          enabled: true
          feature_flags:
            mcp_tools_enabled: true
            cli_commands_enabled: true
            llm_fallback_enabled: true

    Example Environment Variables:
        MAHAVISHNU_GOAL_TEAMS__ENABLED=true
        MAHAVISHNU_GOAL_TEAMS__FEATURE_FLAGS__MCP_TOOLS_ENABLED=true
    """

    enabled: bool = Field(
        default=False,
        description="Enable Goal-Driven Teams feature",
    )

    feature_flags: GoalTeamsFeatureFlags = Field(
        default_factory=GoalTeamsFeatureFlags,
        description="Feature flags for controlling access to Goal-Driven Teams features",
    )

    model_config = ConfigDict(extra="forbid")


# ============================================================================
# Learning Pipeline Configuration (Phase 1B)
# ============================================================================


class LearningConfig(BaseModel):
    """Review-gated learning pipeline configuration.

    Controls the observe→store→retrieve→synthesize→review→activate pipeline
    that enables Mahavishnu to learn from successful task executions.

    Configuration can be set via:
    1. settings/mahavishnu.yaml under learning:
    2. settings/local.yaml
    3. Environment variables: MAHAVISHNU_LEARNING__ENABLED, etc.

    Example YAML:
        learning:
          enabled: true
          collection_interval_seconds: 300
          max_evidence_per_cycle: 50
          synthesis_min_evidence: 5
          retention_days: 90
    """

    enabled: bool = Field(
        default=False,
        description="Enable the review-gated learning pipeline",
    )
    collection_interval_seconds: int = Field(
        default=300,
        ge=60,
        le=3600,
        description="Seconds between evidence collection cycles (60-3600)",
    )
    max_evidence_per_cycle: int = Field(
        default=50,
        ge=1,
        le=500,
        description="Maximum evidence items collected per cycle (rate limiting)",
    )
    synthesis_min_evidence: int = Field(
        default=5,
        ge=1,
        le=100,
        description="Minimum evidence count before attempting skill synthesis",
    )
    retention_days: int = Field(
        default=90,
        ge=1,
        le=365,
        description="Days to retain raw evidence before cleanup (1-365)",
    )
    max_drafts_per_cycle: int = Field(
        default=3,
        ge=1,
        le=20,
        description="Maximum skill drafts synthesized per cycle",
    )
    store_timeout_seconds: int = Field(
        default=10,
        ge=1,
        le=60,
        description="Timeout for Session-Buddy evidence storage calls",
    )
    retrieve_timeout_seconds: int = Field(
        default=15,
        ge=1,
        le=60,
        description="Timeout for Akosha evidence retrieval calls",
    )

    model_config = ConfigDict(extra="forbid")


# ============================================================================
# Health Check Configuration
# ============================================================================


class DependencyConfig(BaseModel):
    """Configuration for a service dependency.

    Dependencies are checked on startup using health endpoints.
    The system uses exponential backoff for retries.

    Example YAML:
        dependencies:
          session_buddy:
            host: "localhost"
            port: 8678
            required: true
            timeout_seconds: 30
          mcp:
            host: "localhost"
            port: 8680
            required: false
            timeout_seconds: 10

    Example Environment Variables:
        MAHAVISHNU_HEALTH__DEPENDENCIES__SESSION_BUDDY__HOST=localhost
        MAHAVISHNU_HEALTH__DEPENDENCIES__SESSION_BUDDY__PORT=8678
    """

    host: str = Field(
        default="localhost",
        description="Hostname or IP address of the dependency",
    )
    port: int = Field(
        default=8080,
        ge=1,
        le=65535,
        description="Port number for the health endpoint",
    )
    required: bool = Field(
        default=True,
        description="Whether startup should fail if this dependency is unavailable",
    )
    timeout_seconds: int = Field(
        default=30,
        ge=1,
        le=300,
        description="Maximum time to wait for this dependency (1-300 seconds)",
    )
    use_tls: bool = Field(
        default=False,
        description="Use HTTPS for health checks",
    )

    model_config = ConfigDict(extra="forbid")


class HealthConfig(BaseModel):
    """Health check system configuration.

    Provides configuration for health endpoints and dependency waiting.

    Example YAML:
        health:
          enabled: true
          check_timeout_seconds: 5
          retry_base_delay_seconds: 1.0
          retry_max_delay_seconds: 16.0
          dependencies:
            session_buddy:
              host: "localhost"
              port: 8678
              required: true
            akosha:
              host: "localhost"
              port: 8682
              required: false
            mcp:
              host: "localhost"
              port: 8680
              required: false

    Example Environment Variables:
        MAHAVISHNU_HEALTH__ENABLED=true
        MAHAVISHNU_HEALTH__CHECK_TIMEOUT_SECONDS=5
    """

    enabled: bool = Field(
        default=True,
        description="Enable health check system",
    )
    check_timeout_seconds: int = Field(
        default=5,
        ge=1,
        le=60,
        description="Timeout for individual health check requests (1-60 seconds)",
    )
    retry_base_delay_seconds: float = Field(
        default=1.0,
        ge=0.1,
        le=10.0,
        description="Base delay for exponential backoff retries",
    )
    retry_max_delay_seconds: float = Field(
        default=16.0,
        ge=1.0,
        le=60.0,
        description="Maximum delay between retries",
    )
    dependencies: dict[str, DependencyConfig] = Field(
        default_factory=dict,
        description="Service dependencies to check on startup",
    )

    model_config = ConfigDict(extra="forbid")


class MCPStatePersistenceConfig(BaseModel):
    """Configuration for MCP-backed durable state persistence.

    Controls whether workflow lifecycle events, pool state, and routing
    decisions are persisted to MCP for recovery after restart.

    Example YAML:
        mcp_state:
          enabled: true
          flush_interval_seconds: 60
          max_routing_buffer_age_seconds: 3600

    Example Environment Variables:
        MAHAVISHNU_MCP_STATE__ENABLED=true
        MAHAVISHNU_MCP_STATE__FLUSH_INTERVAL_SECONDS=30
    """

    enabled: bool = Field(
        default=True,
        description="Enable MCP state persistence (no-op if MCP is unreachable)",
    )
    flush_interval_seconds: int = Field(
        default=60,
        ge=10,
        le=3600,
        description="Interval between periodic routing buffer flushes to MCP",
    )
    max_routing_buffer_age_seconds: int = Field(
        default=3600,
        ge=60,
        description="Maximum age of routing decisions retained in MCP",
    )

    model_config = ConfigDict(extra="forbid")


class IntegrationConfig(BaseModel):
    """Feature flags for external platform integrations.

    These flags control whether specific integration features are enabled,
    allowing for safe rollout and easy rollback without code changes.

    Example YAML:
        integrations:
          pydantic_ai_enabled: true

    Example Environment Variables:
        MAHAVISHNU_INTEGRATIONS__PYDANTIC_AI_ENABLED=true

    Created: 2026-04-02
    Related: docs/plans/PRE_IMPLEMENTATION_CHECKLIST.md (P1-8)
    """

    pydantic_ai_enabled: bool = Field(
        default=False,
        description="Enable Pydantic AI integration for structured agent outputs",
    )

    model_config = ConfigDict(extra="forbid")


class DistillSettings(BaseModel):
    """Distilled Workflows pipeline configuration (Plan 5).

    Plan 5 audit H4 introduced a source provenance gate that runs
    before the synthesizer. The gate requires a configured
    MAHAVISHNU_PUBLISHER_ALLOWLIST so the distiller can reject
    sessions whose originating run record is either external or
    unattributed. Without this configuration the distiller falls
    back to bootstrap mode (warn + audit; allow any reviewer
    identity on a trusted-source record).

    Attributes:
        publisher_allowlist: Path to a newline-delimited allowlist
            file, OR an inline comma-separated list. Read at distiller
            invocation time. None triggers bootstrap mode.
        evidence_threshold: Minimum tool-call count to admit a
            candidate session.
        require_reviewer: When True (default), a session without a
            reviewer identity is rejected regardless of bootstrap mode.
            Production deployments should leave this on.

    Example YAML (settings/mahavishnu.yaml):

        distill:
            publisher_allowlist: settings/distill_publishers.txt
            evidence_threshold: 3
            require_reviewer: true

    Example Environment Variables:

        MAHAVISHNU_DISTILL__PUBLISHER_ALLOWLIST=/etc/mahavishnu/publishers.txt
        MAHAVISHNU_DISTILL__EVIDENCE_THRESHOLD=5
        MAHAVISHNU_DISTILL__REQUIRE_REVIEWER=true

    The ``MAHAVISHNU_PUBLISHER_ALLOWLIST`` environment variable is
    also accepted directly (read by ``ReviewerIdentity.from_env`` in
    ``mahavishnu.distill.reviewer``). When both are configured the
    env var wins; the YAML entry is a convenience for ops.
    """

    publisher_allowlist: str | None = Field(
        default=None,
        description=(
            "Path to a newline-delimited allowlist file, OR an inline "
            "comma-separated list. None triggers bootstrap mode (any "
            "reviewer identity on a trusted-source record is accepted, "
            "with a WARNING + audit log entry)."
        ),
    )
    evidence_threshold: int = Field(
        default=3,
        ge=1,
        description="Minimum tool-call count to admit a candidate session.",
    )
    require_reviewer: bool = Field(
        default=True,
        description=(
            "When True (default), a session without a reviewer identity "
            "is rejected regardless of bootstrap mode. Production "
            "deployments should leave this on."
        ),
    )

    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------------
# Worktree storage + isolation settings (C-1 prep — pre 1.0 no-backcompat)
# Replaces the previous multi-backend storage hierarchy. C-8 reads every
# field on this model.
# ---------------------------------------------------------------------------


class WorktreeStorageSettings(BaseModel):
    """Worktree storage + isolation settings.

    Per the no-backcompat policy, the spec's original ``worktree_isolation:``
    settings are CONSOLIDATED into this existing ``worktree_storage:`` section
    (no sibling). C-8 reads every field on this model.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    # NOTE (2026-09-27 audit): ``default_isolation``, ``base_branch``, and
    # ``cleanup_grace_seconds`` had no consumer in the Bodai ecosystem — the
    # worktree subsystem uses its own constants/defaults. Removed.
    storage_root: str | None = None  # None = $XDG_DATA_HOME/mahavishnu/worktrees/
    max_concurrent: int = Field(default=5, ge=1, le=100)
    ttl_seconds: int = Field(default=86_400, ge=60)


class IdempotencySettings(BaseModel):
    """Idempotency layer on ``mahavishnu_pool_route_execute``.

    Per round-4 security finding, default ``fail_mode`` is ``closed``
    (rejected dispatch on DB outage) not ``open`` (proceed silently).
    Operations teams can override via env var post-C-1.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    fail_mode: Literal["open", "closed"] = "closed"
    storage_backend: Literal["event_store", "session_buddy"] = "event_store"
    # NOTE (2026-09-27 audit): ``default_ttl_seconds`` and
    # ``pending_timeout_seconds`` had no consumer in the Bodai ecosystem —
    # the idempotency layer's TTL semantics were scaffolded but the
    # downstream dispatcher never consulted them. Removed.


class WebhookIntakeSettings(BaseModel):
    """C-10 simplified ecosystem intake.

    Reduced surface vs original spec: no HMAC, no nonce, no DLQ,
    no per-source secrets. Source allowlist is the union of the
    hardcoded ``ALLOWED_SOURCES`` constant in
    ``mahavishnu/webhooks/ecosystem_intake.py`` and the operator-extended
    ``allowed_sources`` set on this settings object.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    # NOTE (2026-09-27 audit): ``bind_host``, ``bind_port``, and
    # ``tls_required`` had no consumer in the Bodai ecosystem — the webhook
    # intake module binds via its own constants, not via these settings.
    # Scaffolded for an intake service that didn't ship. Removed.
    max_payload_size_bytes: int = Field(default=1_048_576, ge=1024)
    allowed_sources: frozenset[str] = Field(default_factory=frozenset)


class ConcurrencyLimitsSettings(BaseModel):
    """Per-TaskCategory concurrency gate (C-9).

    Per round-4 security finding: this gate is per-process.
    With N workers, effective limit is N x spec.limit.
    Documented in ``docs/runbooks/CONCURRENCY_LIMIT_STORM.md``.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    default: int | None = None  # None = unlimited
    by_category: dict[TaskCategory, ConcurrencyLimitSpec] = Field(default_factory=dict)

    @field_validator("by_category", mode="before")
    @classmethod
    def _coerce_string_keys_to_task_category(
        cls, value: object
    ) -> dict[TaskCategory, ConcurrencyLimitSpec]:
        """Coerce string keys to ``TaskCategory`` enum members.

        YAML and JSON config layers deliver string keys (``"CODE_GENERATION": ...``);
        Python call sites and tests may pass enum keys directly. Both must work.

        YAML keys are upper-snake (the canonical config style); enum values are
        lower-snake (``code_generation``). We map both the upper-snake name and
        the lower-snake value to the enum member.
        """
        if value is None:
            return {}
        if not isinstance(value, dict):
            return value  # ty: ignore[invalid-explicit-return]
        # Build lookup: {upper-name, lower-value} -> TaskCategory member
        alias_to_member: dict[str, TaskCategory] = {}
        for member in TaskCategory:
            alias_to_member[member.name] = member  # e.g. "CODE_GENERATION"
            alias_to_member[str(member.value)] = member  # e.g. "code_generation"
        coerced: dict[TaskCategory, ConcurrencyLimitSpec] = {}
        for key, spec in value.items():
            if isinstance(key, TaskCategory):
                coerced[key] = spec
                continue
            member = alias_to_member.get(str(key))
            if member is None:
                raise ValueError(
                    f"Unknown TaskCategory in concurrency_limits.by_category: {key!r}. "
                    f"Valid: {sorted(alias_to_member)}"
                )
            coerced[member] = spec
        return coerced


class ConcurrencyLimitSpec(BaseModel):
    """Per-category limit (referenced from ``by_category`` map)."""

    model_config = ConfigDict(extra="forbid")

    concurrency_limit: int | None = None
    global_override: bool = False
    refill_rate_per_second: float = Field(default=1.0, ge=0.0)


class MarkdownBoardSettings(BaseModel):
    """C-11 markdown board watcher — scoped to our jot files per niche filter."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    watcher_lag_seconds: float = Field(default=30.0, ge=1.0)
    state_sidecar_suffix: str = ".state.json"
    # NOTE (2026-09-27 audit): ``default_path``, ``path_resolution``,
    # ``watcher_debounce_seconds``, and ``section_mapping`` had no consumer
    # in the Bodai ecosystem — the markdown board watcher was scaffolded
    # but not shipped. Kept ``enabled``, ``watcher_lag_seconds``, and
    # ``state_sidecar_suffix`` for forward compatibility.


class WorktreeCacheSettings(BaseModel):
    """Multi-tier cache config for worktree operations (ADR §3, §18 Phase 2).

    Consumed by ``mahavishnu.core.worktree_providers.cache.WorktreeCache``.
    Defaults target the canonical L1 (in-process memory) + L2
    (Redis at localhost:6379/1) split. Serverless deployments should
    override ``l2_enabled=False`` and rely on L1 only.
    """

    model_config = ConfigDict(extra="forbid")

    l1_enabled: bool = Field(default=True, description="Enable L1 (memory) tier.")
    l1_max_entries: int = Field(default=1024, ge=1, le=10000)
    l1_ttl_seconds: float = Field(default=600.0, ge=0.0)

    l2_enabled: bool = Field(default=True, description="Enable L2 (Redis) tier.")
    l2_url: str | None = Field(
        default=None,
        repr=False,
        exclude=True,
        description="Full Redis URL (overrides host/port). May contain credentials; excluded from repr/dumps.",
    )
    l2_host: str = Field(default="localhost")
    l2_port: int = Field(default=6379, ge=1, le=65535)
    l2_db: int = Field(default=1, ge=0)
    l2_ttl_seconds: int = Field(default=86400, ge=0)
    l2_password: str | None = Field(
        default=None,
        repr=False,
        exclude=True,
        description="Redis AUTH password. Excluded from repr/dumps.",
    )
    l2_ssl: bool = Field(default=False)

    key_prefix: str = Field(
        default="mahavishnu:worktree-cache:",
        description="Canonical Redis key prefix for worktree cache entries.",
    )
    # NOTE (2026-09-27 audit): ``default_ttl_seconds`` had no consumer in
    # the Bodai ecosystem — the worktree cache uses per-tier TTLs
    # (l1_ttl_seconds, l2_ttl_seconds) directly. Removed.


class EnginesConfig(BaseModel):
    """Per-engine enablement toggles (Task 2.7.1).

    Engines listed in ``disabled`` are skipped by
    ``mahavishnu.engines.load_engine_registrations`` so the conductor
    never surfaces their ``provides`` lists.
    """

    model_config = ConfigDict(extra="forbid")
    disabled: list[str] = Field(default_factory=list)


class JotSurfacingSettings(BaseModel):
    """Ambient surfacing config (spec §5.8). Surfacing injects relevant
    jots into Claude's context as `additionalContext` at SessionStart
    and after PostToolUse events.
    """

    enabled: bool = True
    # NOTE (2026-09-27 audit): ``session_start``, ``tool_result``,
    # ``throttle_ms``, ``lexical_threshold``, ``semantic_threshold``,
    # ``semantic_enabled``, ``semantic_max_jots``, ``max_results``, and
    # ``short_context_min_tokens`` had no consumer in the Bodai ecosystem —
    # surfacing scaffolded knobs without an implementation reading them.
    # Only ``enabled`` is wired. Removed.


class JotRetrySettings(BaseModel):
    """Drain retry policy (spec §5.8, §6.4). Max 2 attempts total."""

    max_attempts: int = 2
    # NOTE (2026-09-27 audit): ``backoff_seconds`` had no consumer in the
    # Bodai ecosystem — JotRetrySettings is referenced via the now-removed
    # JotDrainSettings, so its only consumer was the deleted drain
    # subsystem. Kept ``max_attempts`` for forward compatibility.


class JotSettings(BaseModel):
    """Top-level jot config (spec §5.8). Nested under MahavishnuSettings.jot."""

    surfacing: JotSurfacingSettings = Field(default_factory=JotSurfacingSettings)
    # NOTE (2026-09-27 audit): ``JotDrainSettings`` and
    # ``JotReconcilerSettings`` were entirely DEAD — the drain dispatch
    # subsystem was scaffolded but never wired. Removed both classes
    # and the ``drain`` field on ``JotSettings``. Re-add when drain ships.


class TaskOrphanSweeperSettings(BaseModel):
    """Task-orphan sweeper configuration (T9, v1.1 Bodai task system).

    The sweeper re-links tasks whose handoff back-link to session-buddy
    failed: it reads ``task.handoff_orphan`` events off a Redis stream
    and re-links them through session-buddy's ``tasks_link_workflow``.

    This block was DEAD config until 2026-11-21. It named the stream,
    the consumer group, the read window and the batch size, but no
    code path read it — the sweeper was constructed from its
    constructor defaults, and those defaults happened to match this
    YAML exactly. The block therefore looked honoured while editing
    any of it changed nothing at runtime.
    """

    enabled: bool = Field(
        default=True,
        description="Run the orphan sweeper as a background task.",
    )
    stream: str = Field(
        default="bodai:events",
        description="Redis stream the sweeper reads orphan events from.",
    )
    consumer_group: str = Field(
        default="bodai-task-orphan-sweeper",
        description="Consumer group the sweeper reads under.",
    )
    block_ms: int = Field(
        default=5000,
        ge=0,
        description="Blocking read window in milliseconds.",
    )
    count: int = Field(
        default=10,
        ge=1,
        description="Maximum messages to read per pass.",
    )

    model_config = ConfigDict(extra="forbid")


# ============================================================================
# Fleet health endpoints (public YAML key: ``services``)
# ============================================================================
#
# The public YAML key is ``services:``, which Oneiric already declares for
# its own registry schema. The block therefore never reaches
# ``MahavishnuSettings`` through the ordinary extras path; ``get_settings``
# copies Oneiric's ``services`` layer extras onto the internal field below
# (the explicit alias mapping the plan's risk table calls for).


def _is_probeable_url(url: str) -> bool:
    """Whether the health probe may fetch this url.

    The probe GETs ``<url>/health`` over HTTP, so three things disqualify
    a url:

    - a scheme other than ``http``/``https``. The probe speaks HTTP;
      ``file://`` and friends are not things it can fetch, and accepting
      them would only move the failure to probe time.
    - no host. ``http://`` alone is not a place to fetch from.
    - embedded credentials (``http://user:pass@host``). The probe would
      send them, and a settings file is the wrong place for a secret.

    This is a shape check, not an allowlist of hosts, and the difference
    matters. The url comes from the operator's own configuration -- the
    committed ``services:`` block, the gitignored local one, or the
    process's environment -- and nothing that arrives at request time
    reaches it: no tool takes a url, and no tool writes the block. An
    allowlist would have to name every fleet component's address, and
    every one of them runs on loopback by design.
    """
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    if not parsed.hostname:
        return False
    return not (parsed.username or parsed.password)


class ServiceEndpointConfig(BaseModel):
    """One fleet component's health endpoint.

    ``url`` is the component's BASE url (``http://localhost:8678``), not its
    MCP url (``http://localhost:8678/mcp``): the ecosystem status report
    appends ``/health`` and GETs it, so an MCP url would probe
    ``/mcp/health`` and 404.
    """

    url: str = Field(
        default="",
        description="Base url of the component's HTTP server (no /mcp, no /health).",
    )
    required: bool = Field(
        default=False,
        description="A required component that cannot be reached degrades the fleet.",
    )
    timeout_s: float = Field(
        default=5.0,
        gt=0,
        description="Seconds the health probe may take before it is a timeout.",
    )

    model_config = ConfigDict(extra="forbid")

    @field_validator("url")
    @classmethod
    def _must_be_a_probeable_url(cls, value: str) -> str:
        """Hold the invariant on the model, so every path to it holds it.

        An endpoint the probe cannot fetch is invalid, and an invalid
        endpoint is dropped by the loader with a warning -- a typo in one
        endpoint cannot take the whole settings load down.
        """
        if value and not _is_probeable_url(value):
            raise ValueError(
                "url must be an http(s) url with a host and no embedded credentials"
            )
        return value


class FleetServicesConfig(BaseModel):
    """Health endpoints for the fleet components this process reports on."""

    endpoints: dict[str, ServiceEndpointConfig] = Field(
        default_factory=dict,
        description="Fleet component name -> the endpoint its health is read from.",
    )

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _drop_unusable_endpoints(cls, data: Any) -> Any:
        """Repair the shape the env overlay produces, and drop what it cannot.

        Two jobs, one place:

        - The env overlay splits an env var's leaf only once, so
          ``MAHAVISHNU_FLEET_SERVICES__ENDPOINTS__probe__URL`` arrives
          as ``{"endpoints__probe__url": "http://..."}``. The strict
          model rejects that shape, and the rejection escapes the
          loader, so the leaf is folded into ``endpoints.<name>.<field>``
          here. Both spellings then configure the same endpoint.
        - An operator typo must not take the whole settings load down
          with it: the loader falls back to an env-only configuration
          when a sub-config raises, which would silently drop every
          other YAML value as well. Unknown keys are dropped, and an
          endpoint that still does not validate is skipped with a
          warning.

        An endpoint without a url is kept in the settings, but the
        builder leaves it out of the report: a component with no
        endpoint is not a component whose health can be read.
        """
        if not isinstance(data, dict):
            return data
        endpoints = data.get("endpoints")
        endpoint_map: dict[str, Any] = (
            dict(endpoints) if isinstance(endpoints, dict) else {}
        )
        for key, value in data.items():
            if key == "endpoints":
                continue
            parts = key.lower().split("__")
            if len(parts) == 3 and parts[0] == "endpoints":
                endpoint = endpoint_map.setdefault(parts[1], {})
                if isinstance(endpoint, dict):
                    endpoint[parts[2]] = value
                continue
            logger.warning("fleet_services: ignoring unknown key %r", key)
        usable: dict[str, Any] = {}
        for name, raw in endpoint_map.items():
            if isinstance(raw, ServiceEndpointConfig):
                usable[name] = raw
                continue
            if not isinstance(raw, dict):
                logger.warning("fleet_services: endpoint %r is not a mapping", name)
                continue
            cleaned = _filter_subconfig_keys(
                raw,
                ServiceEndpointConfig,
                section=f"services.endpoints.{name}",
                warn=False,
            )
            try:
                usable[name] = ServiceEndpointConfig.model_validate(cleaned)
            except ValidationError:
                logger.warning("fleet_services: endpoint %r is invalid", name)
        return {"endpoints": usable}


#: The fleet's health endpoints as BASE urls. Mirrors the ``services:``
#: block in ``settings/mahavishnu.yaml``; the drift guard in
#: ``tests/unit/test_ecosystem_status_services.py`` keeps the two in step.
DEFAULT_FLEET_SERVICES: dict[str, dict[str, Any]] = {
    "mahavishnu": {
        "url": "http://localhost:8680",
        "required": False,
        "timeout_s": 5.0,
    },
    "session-buddy": {
        "url": "http://localhost:8678",
        "required": True,
        "timeout_s": 5.0,
    },
    "akosha": {
        "url": "http://localhost:8682",
        "required": False,
        "timeout_s": 5.0,
    },
    "crackerjack": {
        "url": "http://localhost:8676",
        "required": False,
        "timeout_s": 5.0,
    },
    "oneiric": {
        "url": "http://localhost:8681",
        "required": False,
        "timeout_s": 5.0,
    },
}


def default_fleet_services() -> FleetServicesConfig:
    """Build the default fleet endpoints (fresh instances on every call)."""
    return FleetServicesConfig(
        endpoints={
            name: ServiceEndpointConfig(**endpoint)
            for name, endpoint in DEFAULT_FLEET_SERVICES.items()
        }
    )


class MahavishnuSettings(BaseSettings):
    """Mahavishnu configuration extending MCPServerSettings.

    Configuration loading order (later overrides earlier):
    1. Default values (below)
    2. settings/mahavishnu.yaml (committed to git)
    3. settings/local.yaml (gitignored, for development)
    4. Environment variables: MAHAVISHNU_{GROUP}__{FIELD}

    Example YAML (settings/mahavishnu.yaml):
        server_name: "Mahavishnu Orchestrator"
        log_level: INFO
        repos_path: settings/ecosystem.yaml
        pools:
            enabled: true
            default_type: mahavishnu
        auth:
            enabled: true
            secret: your-secret-key
        agno:
            enabled: true
            llm:
                provider: minimax
                model_id: MiniMax-M3
                fallback_providers: [llama_server]

    Example Environment Variables:
        MAHAVISHNU_POOLS__ENABLED=true
        MAHAVISHNU_OTEL_STORAGE__CONNECTION_STRING=postgresql://...
        MAHAVISHNU_AUTH__SECRET=your-secret-key
        MAHAVISHNU_AGNO__LLM__PROVIDER=anthropic
    """

    model_config = SettingsConfigDict(
        env_prefix="MAHAVISHNU_",
        env_nested_delimiter="__",
        extra="allow",
    )

    # ===== Top-Level Configuration =====

    # Application settings
    server_name: str = Field(
        default="Mahavishnu Orchestrator",
        description="Application server name",
    )
    debug: bool = Field(
        default=False,
        description="Enable debug mode",
    )
    otel_metrics_enabled: bool = Field(
        default=False,
        description=(
            "Enable OTLP metric export. Off by default because export is a "
            "deployment choice, not a capability one: the substrate "
            "receiver on :4317 implements MetricsService as well as "
            "TraceService, so metrics and traces share one endpoint. "
            "Traces still export independently. Instruments still record "
            "in-process -- this gates export, not collection. "
            "This flag and `observability.metrics_enabled` are an OR: "
            "either one turns export on. "
            "TOP-LEVEL on purpose: the `observability` key belongs to "
            "oneiric's own OTelStorageSettings, which does not declare "
            "`metrics_enabled`, and oneiric's project settings share the "
            "MAHAVISHNU_ env prefix -- so MAHAVISHNU_OBSERVABILITY__* lands "
            "in oneiric's model rather than in this one. That schema is "
            "extra='allow' today, so the nested key does work; it was "
            "extra='forbid' in oneiric 0.33.0, and while it was, the "
            "`observability` key raised ValidationError inside "
            "OneiricSettings and discarded the ENTIRE XDG layer -- every "
            "CLI command failed with MHV-001. A top-level key does not "
            "depend on oneiric's nested schema at all, and oneiric's "
            "project model is extra='allow' at the top level."
        ),
    )
    log_level: str = Field(
        default="INFO",
        description="Logging level (DEBUG, INFO, WARNING, ERROR, CRITICAL)",
    )
    llamaindex_chunk_size: int = Field(
        default=1024,
        ge=64,
        le=8192,
        description=(
            "Chunk size (tokens) for the LlamaIndex node parser. "
            "MUST be <= the embedding server's physical batch size "
            "(llama.cpp's n_ubatch, default 512): llama-server rejects any "
            "single embedding input over that limit with HTTP 500 "
            "'input (N tokens) is too large to process'. Raise the server's "
            "--ubatch-size rather than lowering this if you want large "
            "chunks -- the QUERY path embeds the caller's text with no such "
            "bound, so a small chunk size cannot protect the whole pipeline."
        ),
    )
    llamaindex_chunk_overlap: int = Field(
        default=20,
        ge=0,
        le=1024,
        description="Token overlap between adjacent LlamaIndex chunks.",
    )
    llamaindex_embed_batch_size: int = Field(
        default=8,
        ge=1,
        le=100,
        description=(
            "How many chunks go into ONE /v1/embeddings HTTP request. "
            "The invariant is: batch_size * per_chunk_latency < the "
            "embedding client's request timeout. LlamaIndex's default is "
            "100, which on a CPU-only embedding server means a single "
            "request that cannot finish inside the timeout -- the client "
            "then retries the WHOLE batch (max_retries defaults to 10), "
            "so the ingest never completes and never reports an error. "
            "Lower this on slow hardware; raise it on a fast GPU server."
        ),
    )
    llamaindex_embed_max_retries: int = Field(
        default=3,
        ge=0,
        le=10,
        description=(
            "Retries for a failed /v1/embeddings request. LlamaIndex's "
            "default is 10; combined with a request that cannot complete "
            "inside the timeout, that is over an hour of silent retrying."
        ),
    )
    eventbridge: EventBridgeConfig = Field(
        default_factory=EventBridgeConfig,
        description=(
            "Oneiric EventBridge publisher settings. When enabled=True "
            "and dry_run=False, an EventBridgePublisher is constructed "
            "at app startup and wired into the workflow broadcast path."
        ),
    )

    # Repository configuration
    repos_path: str = Field(
        default="settings/ecosystem.yaml",
        description="Path to ecosystem.yaml configuration file",
    )
    allowed_repo_paths: list[str] = Field(
        default_factory=lambda: [str(Path.cwd())],
        description=(
            "List of allowed base paths for repositories (for security). "
            "The default is the server's own checkout, which is the one "
            "repository every install has and the operator necessarily "
            "authorized. A dispatch that isolates a branch in another "
            "repository needs that repository here too."
        ),
    )

    # Concurrency configuration
    max_concurrent_workflows: int = Field(
        default=10,
        ge=1,
        le=100,
        description="Maximum number of concurrent workflows (1-100)",
    )

    # ===== Phase E2 substrate mirror fields (Plan 2) =====
    #
    # These three top-level fields are the canonical Phase E2 contract:
    # every call site that needs the substrate's pool/retry/auth value
    # reads it through ``settings.pool_workers_per_instance`` (etc.)
    # rather than poking ``OneiricSettings.substrate`` directly. The
    # defaults route *exclusively* through ``ONEIRIC__SUBSTRATE__<FIELD>``
    # env vars (atomic per-file rule: never both local default AND
    # substrate). The fallback default in each ``default_factory`` is
    # the substrate's own declared default, so the mirror cannot drift
    # from ``OneiricSettings.substrate`` if the env var is unset.
    #
    # Scope: pool / retry / auth only. Per spec §5.5, Mahavishnu does
    # NOT host the warm/cold/embedding substrates, so there is no
    # local config to migrate for those. Telemetry is also out of
    # scope for this commit — the substrate's
    # ``telemetry__sample_ratio`` is a float and Mahavishnu's
    # ``AgnoAdapterConfig.telemetry_enabled`` is a boolean; a
    # dedicated follow-up can introduce a ``telemetry_sample_ratio``
    # mirror if a consumer materialises.
    pool_workers_per_instance: int = Field(
        default_factory=lambda: _substrate_int(
            "POOL__WORKERS_PER_INSTANCE",
            SubstrateSettings.model_fields["pool__workers_per_instance"].default,
        ),
        ge=1,
        le=64,
        description=(
            "Worker count per substrate-touching instance. Mirrors "
            "``OneiricSettings.substrate.pool__workers_per_instance``; "
            "env override ``ONEIRIC__SUBSTRATE__POOL__WORKERS_PER_INSTANCE``."
        ),
    )
    retry_max_attempts: int = Field(
        default_factory=lambda: _substrate_int(
            "RETRY__MAX_ATTEMPTS",
            SubstrateSettings.model_fields["retry__max_attempts"].default,
        ),
        ge=1,
        le=20,
        description=(
            "Max retry attempts for substrate-backed operations. Mirrors "
            "``OneiricSettings.substrate.retry__max_attempts``; env "
            "override ``ONEIRIC__SUBSTRATE__RETRY__MAX_ATTEMPTS``."
        ),
    )
    auth_enabled: bool = Field(
        default_factory=lambda: _substrate_bool(
            "AUTH__ENABLED",
            SubstrateSettings.model_fields["auth__enabled"].default,
        ),
        description=(
            "Enable the substrate auth gate. Mirrors "
            "``OneiricSettings.substrate.auth__enabled``; env override "
            "``ONEIRIC__SUBSTRATE__AUTH__ENABLED``. Short-circuit "
            "preservation (per ``feedback-bodai-localhost-no-auth.md``): "
            "when False, downstream auth decorators and middleware must "
            "skip their checks; the substrate default of False keeps the "
            "loopback-trusted path the Phase E1 escape hatch."
        ),
    )

    # Admin shell
    shell_enabled: bool = Field(
        default=True,
        description="Enable admin shell (mahavishnu shell command)",
    )

    # Jot inbox (drain sub-plan 3) — see spec §5.8 for field semantics.

    # Cross-project authentication (for Session Buddy integration)
    cross_project_auth_secret: str | None = Field(
        default=None,
        description="Cross-project authentication secret (must be set via environment for Session Buddy integration)",
    )

    # Terminal management (already a nested config from terminal module)
    terminal: TerminalSettings = Field(
        default_factory=TerminalSettings,
        description="Terminal session management settings",
    )

    # A2A (Agent-to-Agent) protocol configuration (optional)
    a2a: A2ASettings | None = None

    # ACP (Agent Client Protocol) configuration (optional, defaults are
    # NOTE (2026-09-27 audit): ``acp`` (root-level ``ACPSettings`` wiring) had
    # no consumer in the Bodai ecosystem — the module-level ``mahavishnu acp
    # serve`` CLI builds its own ``ACPSettings()`` and does not need this
    # top-level wiring. Scaffolded for an ACP service that ships via CLI
    # not settings. Removed.

    # ===== Grouped Configuration =====

    # Prefect adapter configuration
    prefect: PrefectConfig = Field(
        default_factory=PrefectConfig,
        description="Prefect adapter configuration",
    )

    # Pool management
    pools: PoolConfig = Field(
        default_factory=PoolConfig,
        description="Pool management configuration",
    )

    # Tier 1 Phase 6/8: change-point detector on observability metrics.
    # Top-level `changepoint:` block (matches pi_pool:, runpod_pool:,
    # caller_quota:, verification:, worktree_providers: precedent)
    # so the documented env-var name MAHAVISHNU_CHANGEPOINT__<FIELD>
    # actually binds.
    # Req: REQ-MATH-005, REQ-MATH-006, REQ-MATH-009
    changepoint: ChangepointConfig = Field(
        default_factory=ChangepointConfig,
        description="Change-point detection (CUSUM/Page-Hinkley + 3-sigma reference) on observability metrics.",
    )

    # T9 (v1.1 Bodai task system): the orphan sweeper re-links tasks whose
    # handoff back-link to session-buddy failed. It runs as a background
    # asyncio task started/stopped by the MCP server's lifespan hooks (T10).
    # Top-level `task_orphan_sweeper:` block so the documented env-var name
    # MAHAVISHNU_TASK_ORPHAN_SWEEPER__<FIELD> binds.
    task_orphan_sweeper: TaskOrphanSweeperSettings = Field(
        default_factory=TaskOrphanSweeperSettings,
        description="Task-orphan sweeper configuration (T9).",
    )

    caller_quota: CallerQuotaConfig = Field(
        default_factory=CallerQuotaConfig,
        description="Per-caller_kind fixed-window quota for pool_route_execute.",
    )

    persistence: PersistenceConfig = Field(
        default_factory=PersistenceConfig,
        description="Storage-consolidation PostgreSQL connection configuration.",
    )

    # OpenTelemetry ingester
    otel_ingester: OTelIngesterConfig = Field(
        default_factory=OTelIngesterConfig,
        description="OpenTelemetry trace ingester configuration",
    )

    # Model evaluation (Phase 1). Nested Pydantic model; the env var form is
    # MAHAVISHNU_EVAL__<FIELD> (single underscore after the prefix, double
    # before the leaf field name).
    eval: EvalSettings = Field(
        default_factory=EvalSettings,
        description="Model evaluation configuration",
    )

    worktree_cache: WorktreeCacheSettings = Field(
        default_factory=WorktreeCacheSettings,
        description="Worktree multi-tier cache (L1 memory + L2 Redis).",
    )

    # C-1 prep — net-new top-level sections (no-backcompat, no deprecation)
    webhook_intake: WebhookIntakeSettings = Field(
        default_factory=WebhookIntakeSettings,
        description="C-10 simplified ecosystem intake (no HMAC, no DLQ).",
    )
    concurrency_limits: ConcurrencyLimitsSettings = Field(
        default_factory=ConcurrencyLimitsSettings,
        description="Per-TaskCategory concurrency gate (per-process; N*limit effective).",
    )
    markdown_board: MarkdownBoardSettings = Field(
        default_factory=MarkdownBoardSettings,
        description="C-11 markdown board watcher scoped to our jot files.",
    )

    # OpenSearch
    opensearch: OpenSearchConfig = Field(
        default_factory=OpenSearchConfig,
        description="OpenSearch configuration",
    )

    # Dead Letter Queue
    dlq: DLQConfig = Field(
        default_factory=DLQConfig,
        description="Dead Letter Queue configuration",
    )

    # Authentication
    auth: AuthConfig = Field(
        default_factory=AuthConfig,
        description="JWT authentication configuration",
    )

    # Identity channel — which identity the MCP auth gate trusts.
    identity: IdentityConfig = Field(
        default_factory=IdentityConfig,
        description="MCP identity channel configuration",
    )

    # Subscription authentication
    subscription_auth: SubscriptionAuthConfig = Field(
        default_factory=SubscriptionAuthConfig,
        description="Subscription-based authentication configuration",
    )

    # Session-Buddy polling
    session_buddy_polling: SessionBuddyPollingConfig = Field(
        default_factory=SessionBuddyPollingConfig,
        description="Session-Buddy telemetry polling configuration",
    )

    # Quality control
    qc: QualityControlConfig = Field(
        default_factory=QualityControlConfig,
        description="Quality control configuration",
    )

    # Session management
    session: SessionConfig = Field(
        default_factory=SessionConfig,
        description="Session management configuration",
    )

    # Resilience
    resilience: ResilienceConfig = Field(
        default_factory=ResilienceConfig,
        description="Resilience configuration",
    )

    # NOTE (2026-09-27 audit): ``DistillSettings`` and the root ``distill``
    # field were entirely DEAD — the distilled-workflows pipeline reads
    # via ``ReviewerIdentity.from_env`` (env var) instead of settings.
    # Both class and root field are removed.

    # Observability
    observability: ObservabilityConfig = Field(
        default_factory=ObservabilityConfig,
        description="Observability configuration",
    )

    # Monitoring (routing metrics, alerting)
    monitoring: MonitoringConfig = Field(
        default_factory=MonitoringConfig,
        description="Monitoring configuration for routing metrics and alerting",
    )

    # Worker orchestration
    workers: WorkerConfig = Field(
        default_factory=WorkerConfig,
        description="Worker orchestration configuration",
    )

    # Worker registry (capability-bearing worker entries)
    worker_registry: WorkerRegistryConfig = Field(
        default_factory=WorkerRegistryConfig,
        description="Capability-bearing worker registry entries",
    )

    # Adapters
    adapters: AdapterConfig = Field(
        default_factory=AdapterConfig,
        description="Orchestration adapter configuration",
    )

    # LLM configuration
    llm: LLMConfig = Field(
        default_factory=LLMConfig,
        description="LLM configuration for LlamaIndex and Agno",
    )

    # Agno adapter configuration (Phase 1)
    agno: AgnoAdapterConfig = Field(
        default_factory=AgnoAdapterConfig,
        description="Agno multi-agent adapter configuration",
    )

    # Hatchet workflow engine configuration (P10)
    hatchet: HatchetConfig = Field(
        default_factory=HatchetConfig,
        description="Hatchet workflow engine configuration",
    )

    # MCP adapter registry integration (legacy oneiric_mcp settings key)
    oneiric_mcp: OneiricMCPConfig = Field(
        default_factory=OneiricMCPConfig,
        description="MCP adapter registry integration for dynamic adapter discovery",
    )

    # Adapter registry configuration

    # Goal-Driven Teams configuration
    goal_teams: GoalTeamsConfig = Field(
        default_factory=GoalTeamsConfig,
        description="Goal-Driven Teams configuration",
    )

    # Engine enablement (Task 2.7.1) — list of engine_ids to omit from
    # ``mahavishnu.engines.load_engine_registrations``.
    engines: EnginesConfig = Field(
        default_factory=EnginesConfig,
        description="Engine enablement toggles (disabled engine_ids are skipped at registration time)",
    )

    # Health check configuration
    health: HealthConfig = Field(
        default_factory=HealthConfig,
        description="Health check and dependency waiting configuration",
    )

    # Fleet health endpoints. The public YAML key is ``services``; the
    # internal field carries a different name because Oneiric declares
    # ``services`` for its own registry schema. The alias makes both
    # spellings populate this one field.
    fleet_services: FleetServicesConfig = Field(
        default_factory=default_fleet_services,
        validation_alias=AliasChoices("services", "fleet_services"),
        description="Health endpoints of the fleet components the status report probes",
    )

    # Integration feature flags
    integrations: IntegrationConfig = Field(
        default_factory=IntegrationConfig,
        description="Feature flags for external platform integrations",
    )

    # MCP state persistence
    mcp_state: MCPStatePersistenceConfig = Field(
        default_factory=MCPStatePersistenceConfig,
        description="MCP-backed durable state persistence configuration",
    )

    # Unified config validation (soft-launch — off by default)
    unified_validation_enabled: bool = Field(
        default=False,
        description=(
            "Enable strict cross-file config validation on startup. "
            "Override via MAHAVISHNU_UNIFIED_VALIDATION_ENABLED=true or --config-strict CLI flag."
        ),
    )

    # Learning pipeline (Phase 1B)
    learning: LearningConfig = Field(
        default_factory=LearningConfig,
        description="Review-gated learning pipeline configuration",
    )

    # Phase 3a: capability tools kill-switch + scope allow-list
    capability_enabled: bool = False
    capability_scopes: list[str] = Field(default_factory=list)

    # NOTE (2026-09-27 audit): ``legacy_tools`` had no consumer in the
    # Bodai ecosystem — the "Phase 3b: legacy tool deprecation gate" was
    # scaffolded but the legacy-tool code path it gated was not wired
    # through ``MahavishnuSettings``. Removed.

    # Phase 4 (settle-semantic-merge plan): mergiraf opt-in default.
    # ``merge_driver_default`` is the global strategy pick — ``"line"`` (Phase 0/1/2/3
    # default; line-level ``git merge-file``) or ``"mergiraf"`` (entity-aware
    # ``mergiraf merge``; requires the binary on ``$PATH``). The default stays
    # ``"line"`` for the next release cycle; the follow-up plan
    # ``2026-09-10-settle-semantic-merge-default-flip.md`` will flip this once
    # telemetry gate passes. See §9 Decision Rule #6 of the plan.
    #
    # Configurable via env var ``MAHAVISHNU_MERGE_DRIVER_DEFAULT``.
    merge_driver_default: str = Field(
        default="line",
        description=(
            "Global merge driver strategy. 'line' (line-level git merge-file, "
            "Phase 0 default) or 'mergiraf' (entity-aware mergiraf merge, "
            "Phase 2 driver). Stays 'line' for one release cycle; the follow-up "
            "plan flips to 'mergiraf' after 30-day telemetry gate."
        ),
    )

    # Phase 4 (settle-semantic-merge plan REQ-005): when True, the app
    # startup guard in ``MahavishnuApp._init_observability`` hard-fails if
    # ``mergiraf`` is missing. Loud-failure per R3 #2 Critical — operator
    # sees the failure at process start, NOT deferred to first apply.
    #
    # Configurable via env var ``MAHAVISHNU_MERGE_DRIVER_REQUIRED``.
    merge_driver_required: bool = Field(
        default=False,
        description=(
            "Hard-fail at startup if mergiraf is required (per merge_driver_default "
            "or per-binding strategy) but the binary is missing. Loud-failure "
            "semantics: the app refuses to boot rather than crash on first apply."
        ),
    )

    @field_validator("repos_path")
    @classmethod
    def validate_repos_path(cls, v: str) -> str:
        """Expand user path (~) in repos_path."""
        return str(Path(v).expanduser())

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Swap the stock env source for one that fails soft on bad nested vars.

        The stock ``EnvSettingsSource`` raises ``SettingsError`` when a
        ``MAHAVISHNU_SECTION__FIELD`` value cannot be coerced into the target
        model, and the settings load dies with it -- whatever ``get_settings``
        did to the overlay beforehand, because this source runs on every
        construction, including a bare ``MahavishnuSettings()``. Source order
        (and therefore precedence) is unchanged.
        """
        return (
            init_settings,
            _FailSoftEnvSettingsSource(settings_cls),
            dotenv_settings,
            file_secret_settings,
        )

    # 2026-09-29: ``_settings_build_values``
    # has been removed. Mahavishnu's layered config now flows through
    # Oneiric's ``load_settings(project_name="mahavishnu")`` in :func:`get_settings`
    # below. Oneiric's ``_deep_merge`` already implements the right precedence
    # (init > env > XDG-local > XDG-config > repo-local > repo-defaults), which
    # subsumes the 2026-06-29 source-resolution bugfix the dropped methods
    # worked around. See docs/followups/2026-06-29-pydantic-settings-source-resolution.md
    # for the historical context.


# ============================================================================
# Settings factory
# ============================================================================


_settings_cache: MahavishnuSettings | None = None


def get_settings(project_root: str | Path | None = None) -> MahavishnuSettings:
    """Return the process-wide ``MahavishnuSettings`` (lazy module-level cache).

    The first call merges Oneiric's XDG-aware layered config (defaults →
    ``settings/mahavishnu.yaml`` → ``settings/local.yaml`` →
    ``~/.config/mahavishnu/config.yaml`` → ``~/.config/mahavishnu/local.yaml``
    → env vars) and constructs a ``MahavishnuSettings`` from the
    Mahavishnu-relevant fields. Subsequent calls return the cached instance.

    Stateless callers (e.g. FastAPI routers, MCP tool decorators) use this to
    obtain a configured ``MahavishnuSettings`` without depending on a
    particular app instance being available in their scope.

    For tests and app-init code that need a pre-configured settings object,
    use :func:`set_settings` to override the cache, or :func:`reset_settings`
    to clear it.

    Args:
        project_root: Override the default project root used to anchor
            ``settings/{mahavishnu,local}.yaml`` lookups. Defaults to the
            package install directory (``Path(__file__).resolve().parent.parent``).
            Tests pass a hermetic ``tmp_path`` to avoid touching the real
            repo config files. The cache is keyed on this parameter so two
            calls with different ``project_root`` values produce different
            cached instances.

    2026-09-29: Loader rewritten to route through Oneiric's
    ``load_settings(project_name="mahavishnu")`` instead of the previous
    pydantic-settings customiser. Behavioural equivalence:
    - Oneiric's ``_deep_merge`` enforces the same precedence the previous
      ``_settings_build_values`` workaround achieved.
    - ``MAHAVISHNU_*`` env vars are still applied by pydantic-settings
      when ``MahavishnuSettings(**data)`` is constructed.
    - Only Oneiric's ``__pydantic_extra__`` fields are passed to
      ``MahavishnuSettings(**merged)``. Oneiric's declared fields
      (``adapters``, ``services``, ``tasks``, ``workflows``, etc.) are the
      framework's own registry schema and would collide with
      MahavishnuSettings's stricter sub-config models (which use
      ``extra="forbid"``). The extras path is what carries XDG / YAML values
      for Mahavishnu-specific top-level sections like ``opensearch``,
      ``terminal``, ``otel_ingester``, ``adapters``, etc.
    """
    cache_key = Path(project_root).resolve() if project_root else None
    global _settings_cache_root, _settings_cache
    if _settings_cache is None or _settings_cache_root != cache_key:
        from oneiric.core.config import load_settings as _oneiric_load

        anchor = (
            Path(project_root).resolve()
            if project_root
            else Path(__file__).resolve().parents[2]
        )
        merged: dict = {}
        try:
            oneiric_obj = _oneiric_load(
                project_name="mahavishnu",
                project_root=anchor,
            )
            merged: dict = {}
            # Use the class-level model_fields — instance-level access
            # emits a Pydantic 2.11 deprecation warning that will hard-
            # error in Pydantic V3.
            oneiric_declared = set(type(oneiric_obj).model_fields)
            shared_known_keys: dict[str, frozenset[str]] = {}

            # 2026-10-19: pull fields declared on BOTH OneiricSettings and
            # MahavishnuSettings (currently ``adapters``) via
            # ``model_dump(exclude_unset=False)`` so unknown nested keys
            # ride through ``LayerSettings.__pydantic_extra__`` and
            # surface into Mahavishnu's stricter ``AdapterConfig``
            # (extra="forbid"). Without this, Oneiric's ``LayerSettings``
            # silently drops the inner ``hatchet_enabled`` flag during
            # OneiricSettings construction and MahavishnuSettings falls
            # back to the field default. The buggy symptom was
            # ``adapters.hatchet_enabled: true`` in
            # ``~/.config/mahavishnu/local.yaml`` being ignored even
            # though the YAML loader ran.
            for field_name in MahavishnuSettings.model_fields:
                if field_name not in oneiric_declared:
                    continue
                field_val = getattr(oneiric_obj, field_name, None)
                if field_val is None or not hasattr(field_val, "model_dump"):
                    continue
                dumped = field_val.model_dump(mode="python", exclude_unset=False)
                if dumped is not None:
                    merged[field_name] = dumped
                    shared_known_keys[field_name] = frozenset(
                        type(field_val).model_fields
                    )

            # Pydantic v2 stores ``extra="allow"`` additions on a private
            # attr. These are operator-supplied keys Oneiric doesn't
            # declare but Mahavishnu does (opensearch, terminal,
            # otel_ingester, etc.). Shared-declared fields like
            # ``adapters`` are NOT in extras — those flow through the
            # model_dump path above.
            extras = getattr(oneiric_obj, "__pydantic_extra__", None) or {}
            for k, v in extras.items():
                if k not in MahavishnuSettings.model_fields:
                    logger.warning(
                        "Ignoring unknown top-level config key %r "
                        "(not a MahavishnuSettings field)",
                        k,
                    )
                    continue
                if v is not None and k not in merged:
                    merged[k] = v

            # 2026-12-05: the public ``services:`` YAML block (the fleet's
            # health endpoints) lands in Oneiric's own ``services`` layer,
            # because Oneiric declares that field for its registry schema.
            # It is therefore invisible to the extras path above and to
            # the shared-declared path (which skips every field Oneiric
            # declares). Copy the operator's part of that layer - its
            # extras - onto Mahavishnu's own internal field. This is the
            # explicit alias mapping the plan's risk table asks for: the
            # public key stays ``services``, the internal field is
            # ``fleet_services``.
            service_extras = (
                getattr(
                    getattr(oneiric_obj, "services", None), "__pydantic_extra__", None
                )
                or {}
            )
            if service_extras:
                merged["fleet_services"] = dict(service_extras)

            # Per-subconfig key filter: drop keys not declared on the
            # target Pydantic model. The outer `k in MahavishnuSettings
            # .model_fields` filter only checks the top-level field is
            # declared; sub-configs use `extra="forbid"`, so a stray
            # key in the operator's `local.yaml` (or a future-dated
            # key in the committed `settings/mahavishnu.yaml`) would
            # otherwise raise ValidationError on `MahavishnuSettings(
            # **merged)` and crash every CLI command at startup. The
            # filter fails soft: unknown sub-keys are dropped, known
            # keys still take effect.
            for k in list(merged.keys()):
                if k in MahavishnuSettings.model_fields:
                    annotation = MahavishnuSettings.model_fields[k].annotation
                    merged[k] = _filter_subconfig_keys(
                        merged[k],
                        annotation,
                        section=k,
                        suppress=shared_known_keys.get(k),
                    )

            # Apply MAHAVISHNU_* env vars as a final overlay so they win
            # over Oneiric-loaded values where they collide. This
            # preserves the documented precedence
            # (defaults -> YAML -> env -> init) and avoids Oneiric's
            # backward-compat alias ``LOG_LEVEL -> logging.level``
            # (oneiric/core/config.py:702) silently swallowing
            # ``MAHAVISHNU_LOG_LEVEL`` into Oneiric's framework field
            # instead of MahavishnuSettings.log_level.
            #
            # CRITICAL: merge per-key for nested sections. A naive
            # ``merged.update(env_overlay)`` would replace the entire
            # ``opensearch`` sub-dict, clobbering YAML-fed siblings like
            # ``use_ssl`` when only ``MAHAVISHNU_OPENSEARCH__ENDPOINT``
            # is set in the env.
            env_overlay = _mahavishnu_env_overlay()
            _merge_env_overlay(merged, env_overlay)
        except Exception:  # Settings loader — oneiric-loader failures fall back to env-only construction so the factory never raises purely on a missing loader
            # Oneiric unavailable (early import, test setup without the
            # dependency, etc.) — fall back to defaults + env-var-only
            # construction so the factory never raises purely on a
            # missing loader. The ``MAHAVISHNU_*`` env-var overlay is
            # still applied by the code path below; pydantic-settings
            # reads env vars natively via MahavishnuSettings.model_config.
            logger.exception("oneiric_loader_failed_falling_back_to_env")

        _settings_cache = MahavishnuSettings(**merged)
        _settings_cache_root = cache_key
    return _settings_cache


_settings_cache_root: Path | None = None


_ENV_PREFIX = "MAHAVISHNU_"
_ENV_NESTED_DELIMITER = "__"
_JSON_CONTAINER_TYPES = (list, dict, set, frozenset, tuple)
_MAPPING_ORIGINS = (dict, collections.abc.Mapping)


def _declared_field(model_cls: type[BaseModel], name: str) -> tuple[str, Any] | None:
    """Look up a declared field by name, ignoring case.

    Env var names reach us upper-cased (``MAHAVISHNU_A2A__CARD__NAME``) while
    a few declared fields are camelCase (``A2ACapabilitiesSettings.pushNotifications``).
    Returns ``(declared_name, FieldInfo)`` or ``None``.
    """
    lowered = name.lower()
    for field_name, field_info in model_cls.model_fields.items():
        if field_name.lower() == lowered:
            return field_name, field_info
    return None


def _union_members(annotation: Any) -> list[Any] | None:
    """Return the non-``None`` members of a union annotation, else ``None``."""
    if get_origin(annotation) in (Union, types.UnionType):
        return [arg for arg in get_args(annotation) if arg is not type(None)]
    return None


def _is_mapping_annotation(annotation: Any) -> bool:
    """True when ``annotation`` is a free-form mapping (or ``Any``).

    Keys below such a field are operator data, not declared names, so they
    must not be filtered against a model.
    """
    members = _union_members(annotation)
    if members is not None:
        return any(_is_mapping_annotation(member) for member in members)
    return (
        annotation is Any
        or annotation is dict
        or get_origin(annotation) in _MAPPING_ORIGINS
    )


def _mapping_value_model_cls(annotation: Any) -> type[BaseModel] | None:
    """Return the model a keyed mapping holds (``dict[str, Model]``), else ``None``.

    A mapping of models is neither free-form nor a model itself: the segment
    below it is a map *key* (operator data, e.g. a fleet component name), and
    only the segment after that is a declared field again. Telling it apart
    keeps ``FLEET_SERVICES__ENDPOINTS__<name>__URL`` from being read as a
    field named ``<name>`` on the value model.
    """
    members = _union_members(annotation)
    if members is not None:
        for member in members:
            cls = _mapping_value_model_cls(member)
            if cls is not None:
                return cls
        return None
    if get_origin(annotation) not in _MAPPING_ORIGINS:
        return None
    args = get_args(annotation)
    if len(args) != 2:
        return None
    return _resolve_pydantic_model_cls(args[1])


def _is_json_container_annotation(annotation: Any) -> bool:
    """True when an env string for this field must be JSON to be usable.

    Models and list/dict/set/tuple fields are "complex" to pydantic-settings:
    it JSON-decodes the env string and raises when that fails. A union is
    complex only when every member is, so ``str | list[str]`` keeps accepting
    a bare string.
    """
    members = _union_members(annotation)
    if members is not None:
        return bool(members) and all(_is_json_container_annotation(m) for m in members)
    if _resolve_pydantic_model_cls(annotation) is not None:
        return True
    return annotation in _JSON_CONTAINER_TYPES or (
        get_origin(annotation) in _JSON_CONTAINER_TYPES
    )


def _resolve_env_target(
    parts: list[str], value: str
) -> tuple[list[str] | None, Any, str]:
    """Resolve a split ``MAHAVISHNU_*`` name to a declared settings path.

    ``parts`` is the env name after the prefix, split on ``__`` and
    lower-cased. Returns ``(path, decoded_value, reason)``. ``path`` holds the
    *declared* field names (arbitrary depth), and is ``None`` -- with a
    ``reason`` -- when the variable cannot be honoured: an undeclared segment,
    a segment nested under a scalar, or a value that cannot be coerced into a
    model/container field. ``decoded_value`` is the JSON-decoded value for a
    container leaf and the raw string otherwise. The value is never put in a
    ``reason``: env vars routinely carry secrets.
    """
    if not all(parts):
        return None, value, "empty name segment"
    top = _declared_field(MahavishnuSettings, parts[0])
    if top is None:
        return None, value, f"{parts[0]!r} is not a declared setting"
    path = [top[0]]
    annotation = top[1].annotation
    for index, part in enumerate(parts[1:], start=1):
        value_model_cls = _mapping_value_model_cls(annotation)
        if value_model_cls is not None:
            # The segment is a map key: keep it verbatim, then resume field
            # resolution inside the value model.
            path.append(part)
            annotation = value_model_cls
            continue
        model_cls = _resolve_pydantic_model_cls(annotation)
        if model_cls is not None:
            hit = _declared_field(model_cls, part)
            if hit is None:
                return None, value, f"{model_cls.__name__} declares no field {part!r}"
            path.append(hit[0])
            annotation = hit[1].annotation
        elif _is_mapping_annotation(annotation):
            return [*path, *parts[index:]], value, ""
        else:
            return None, value, f"{'.'.join(path)} has no nested fields"
    if not _is_json_container_annotation(annotation):
        return path, value, ""
    try:
        decoded = json.loads(value)
    except ValueError:
        return None, value, f"{'.'.join(path)} needs a JSON value"
    needs_object = (
        _resolve_pydantic_model_cls(annotation) is not None
        or _mapping_value_model_cls(annotation) is not None
    )
    if needs_object and not isinstance(decoded, dict):
        return None, value, f"{'.'.join(path)} needs a JSON object"
    return path, decoded, ""


def _split_env_name(name: str) -> list[str] | None:
    """Split ``MAHAVISHNU_A__B`` into ``["a", "b"]``; ``None`` if not ours."""
    if not name.upper().startswith(_ENV_PREFIX):
        return None
    suffix = name[len(_ENV_PREFIX) :].lower()
    return suffix.split(_ENV_NESTED_DELIMITER) if suffix else None


def _set_nested(target: dict[str, Any], path: list[str], value: Any) -> None:
    """Assign ``value`` at ``path``, replacing any scalar in the way with a dict."""
    node = target
    for key in path[:-1]:
        child = node.get(key)
        if not isinstance(child, dict):
            child = node[key] = {}
        node = child
    node[path[-1]] = value


def _mahavishnu_env_overlay() -> dict[str, Any]:
    """Convert ``MAHAVISHNU_*`` env vars into a nested-dict overlay.

    Mirrors the pydantic-settings source precedence used inside
    ``MahavishnuSettings.model_config`` (``env_prefix="MAHAVISHNU_"``,
    ``env_nested_delimiter="__"``) but bypasses Oneiric's own backward-compat
    aliasing (e.g. ``LOG_LEVEL -> logging.level``) that would misroute env
    vars away from Mahavishnu's top-level fields.

    Names are walked against the declared models to any depth, so
    ``MAHAVISHNU_A2A__CARD__CAPABILITIES__STREAMING`` lands at
    ``a2a.card.capabilities.streaming``. A variable that names an undeclared
    field, or whose value cannot be coerced into a model/container field, is
    dropped with a warning instead of reaching ``MahavishnuSettings(**merged)``
    -- the sub-configs are ``extra="forbid"``, so one bad variable would
    otherwise take down the whole settings load. Undeclared *top-level* names
    are ignored silently, as before.

    Scalar coercion follows pydantic-settings' lazy defaults (``str`` is left
    as a string; downstream validation runs inside
    ``MahavishnuSettings(**merged)``).
    """
    parsed: list[tuple[list[str], Any]] = []
    for key, value in os.environ.items():
        parts = _split_env_name(key)
        if parts is None or _declared_field(MahavishnuSettings, parts[0]) is None:
            continue
        path, decoded, reason = _resolve_env_target(parts, value)
        if path is None:
            logger.warning("Ignoring env var %s: %s", key, reason)
            continue
        parsed.append((path, decoded))

    # Shallow assignments first so a deeper variable refines (rather than is
    # clobbered by) a whole-section JSON value for the same section.
    overlay: dict[str, Any] = {}
    for path, decoded in sorted(parsed, key=lambda item: len(item[0])):
        _set_nested(overlay, path, decoded)

    for section in list(overlay):
        annotation = MahavishnuSettings.model_fields[section].annotation
        overlay[section] = _filter_subconfig_keys(
            overlay[section], annotation, section=section
        )
    return overlay


class _FailSoftEnvSettingsSource(EnvSettingsSource):
    """Env source that drops unusable ``MAHAVISHNU_*`` vars instead of raising.

    ``get_settings`` already screens the env overlay, but pydantic-settings
    parses the same variables again on every ``MahavishnuSettings()`` and
    raises ``SettingsError`` (bad coercion) or ``ValidationError`` (undeclared
    nested key on an ``extra="forbid"`` model) on the ones it cannot place.
    Screening the variables up front with the overlay's own resolver keeps the
    two paths in agreement and leaves sibling variables untouched.
    """

    def _load_env_vars(self) -> Any:
        env_vars = super()._load_env_vars()
        usable: dict[str, str | None] = {}
        for key, value in env_vars.items():
            parts = _split_env_name(key)
            if (
                parts is None
                or value is None
                or _declared_field(MahavishnuSettings, parts[0]) is None
            ):
                usable[key] = value
                continue
            path, _decoded, reason = _resolve_env_target(parts, value)
            if path is None:
                logger.warning("Ignoring env var %s: %s", key.upper(), reason)
                continue
            usable[key] = value
        return usable


def _merge_env_overlay(merged: dict[str, Any], env_overlay: dict[str, Any]) -> None:
    """Merge env-var overlay into ``merged`` with per-key nested-dict semantics.

    Dicts merge recursively, so a single env var like
    ``MAHAVISHNU_OPENSEARCH__ENDPOINT`` (or the deeper
    ``MAHAVISHNU_A2A__CARD__NAME``) overrides only that key, not the whole
    section -- YAML-fed siblings like ``use_ssl`` survive. Anything that is
    not a dict on both sides is replaced by the env value.

    Scalar coercion follows the same rules as ``_mahavishnu_env_overlay``:
    ``str`` values pass through; downstream validation runs in
    ``MahavishnuSettings(**merged)``.
    """
    for key, env_value in env_overlay.items():
        existing = merged.get(key)
        if isinstance(existing, dict) and isinstance(env_value, dict):
            _merge_env_overlay(existing, env_value)
        else:
            merged[key] = env_value


def _resolve_pydantic_model_cls(annotation: Any) -> type[BaseModel] | None:
    """Resolve a Pydantic ``BaseModel`` subclass from a (possibly Optional) annotation.

    Handles ``Optional[X]`` and PEP 604 ``X | None`` (both surface as
    parameterized generics via ``typing.get_args``). Returns ``None`` if
    the annotation is not a Pydantic model — used by
    :func:`_filter_subconfig_keys` to decide whether the sub-dict is
    worth filtering at all. A mapping is never unwrapped to its value
    model: its keys are operator data, so treating ``dict[str, Model]``
    as ``Model`` would filter (or resolve) map keys as field names --
    see :func:`_mapping_value_model_cls`.
    """
    if annotation is None:
        return None
    if get_origin(annotation) in _MAPPING_ORIGINS:
        return None
    try:
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            return annotation
    except TypeError:
        pass
    args = get_args(annotation)
    if args:
        for arg in args:
            cls = _resolve_pydantic_model_cls(arg)
            if cls is not None:
                return cls
    return None


def _filter_subconfig_keys(
    value: Any,
    annotation: Any,
    *,
    section: str = "",
    warn: bool = True,
    suppress: frozenset[str] | None = None,
) -> Any:
    """Drop dict keys that the target Pydantic sub-config does not declare.

    Defensive against operator ``local.yaml`` drift: a stray key
    triggers ``extra="forbid"`` on the sub-config and crashes the
    whole ``MahavishnuSettings(**merged)`` call. We strip it here so
    the loader fails soft (operator's unknown key is dropped, known
    keys still take effect). Recurses into nested sub-models so the same
    holds below the top section (``a2a.card.capabilities``). Returns the
    value unchanged for non-dict inputs and non-Pydantic annotations.

    Each dropped key is logged as a WARNING naming the key and its
    section path, so a typo or a stale key is visible at startup instead
    of silently doing nothing. ``warn=False`` is for callers that already
    report the same drop themselves.
    """
    if not isinstance(value, dict):
        return value
    value_model_cls = _mapping_value_model_cls(annotation)
    if value_model_cls is not None:
        # Keys are operator-chosen names; only each value is a sub-config.
        filtered_map: dict[Any, Any] = {}
        for k, v in value.items():
            child_section = f"{section}.{k}" if section else str(k)
            filtered_map[k] = _filter_subconfig_keys(
                v, value_model_cls, section=child_section, warn=warn
            )
        return filtered_map
    model_cls = _resolve_pydantic_model_cls(annotation)
    if model_cls is None:
        return value
    fields = model_cls.model_fields
    filtered: dict[str, Any] = {}
    for k, v in value.items():
        if k not in fields:
            if warn and (suppress is None or k not in suppress):
                where = section or model_cls.__name__
                logger.warning("Ignoring unknown config key %r in section %r", k, where)
            continue
        child_section = f"{section}.{k}" if section else k
        filtered[k] = _filter_subconfig_keys(
            v, fields[k].annotation, section=child_section, warn=warn
        )
    return filtered


def set_settings(settings: MahavishnuSettings) -> None:
    """Override the cached settings (for app-init and test setup)."""
    global _settings_cache
    _settings_cache = settings


def reset_settings() -> None:
    """Clear the cached settings (for tests that need to re-read env / YAML).

    Clears both ``_settings_cache`` and ``_settings_cache_root`` so the next
    :func:`get_settings` call re-evaluates the Oneiric loader regardless of
    the project_root argument.
    """
    global _settings_cache, _settings_cache_root
    _settings_cache = None
    _settings_cache_root = None


# Phase E2 (Plan 2) substrate-adoption contract: tests and external
# callers can reach the cached MahavishnuSettings via either name.
# ``load_settings`` matches the substrate-spec test harness (see
# ``tests/test_substrate_settings_via_oneiric.py``) and the
# ``oneiric.core.config.load_settings`` precedent; ``get_settings``
# is retained for backward compatibility with the pre-E2 call sites
# in the Mahavishnu CLI, MCP server, and existing test suite. Both
# names share the same module-level cache and the same parameter
# contract (``project_root`` only).
load_settings = get_settings


# ============================================================================
# Exports
# ============================================================================

__all__ = [
    "DEFAULT_FLEET_SERVICES",
    "AdapterConfig",
    "AdapterRegistryConfig",
    "AgnoAdapterConfig",
    "AgnoLLMConfig",
    "AgnoMemoryConfig",
    "AgnoToolsConfig",
    "AuthConfig",
    "CallerQuotaConfig",
    "ChangepointConfig",
    "ConcurrencyLimitSpec",
    "ConcurrencyLimitsSettings",
    "DLQConfig",
    "DependencyConfig",
    "FallbackStrategy",
    "FleetServicesConfig",
    "GoalParsingConfig",
    "GoalTeamsConfig",
    "GoalTeamsFeatureFlags",
    "GoalTeamsLimitsConfig",
    "HNSWIndexConfig",
    "HatchetConfig",
    "HealthConfig",
    "IdempotencySettings",
    "LLMConfig",
    "LLMProvider",
    "LearningConfig",
    "MCPStatePersistenceConfig",
    "MahavishnuSettings",
    "MarkdownBoardSettings",
    "MemoryBackend",
    "OTelIngesterConfig",
    "OTelStorageConfig",
    "ObservabilityConfig",
    "OneiricMCPConfig",
    "OpenSearchConfig",
    "PersistenceConfig",
    "PoolConfig",
    "PrefectConfig",
    "QualityControlConfig",
    "ResilienceConfig",
    "ServiceEndpointConfig",
    "SessionBuddyPollingConfig",
    "SessionConfig",
    "SubscriptionAuthConfig",
    "WebhookIntakeSettings",
    "WorkerConfig",
    "default_fleet_services",
    "get_settings",
    "reset_settings",
    "set_settings",
]
