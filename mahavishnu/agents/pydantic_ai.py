"""Pydantic-AI adapter for structured AI agent orchestration.

Implements OrchestratorAdapter interface for Pydantic-AI integration,
providing type-safe agent execution with structured outputs, native MCP
tool integration, and fallback model support.

Pydantic-AI: https://ai.pydantic.dev/

Every ``Agent`` carries pydantic-ai's ``Instrumentation`` capability, which
emits ``gen_ai.*`` OpenTelemetry attributes (``gen_ai.request.model``,
``gen_ai.provider.name``, ``gen_ai.usage.input_tokens``) for each run.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from enum import StrEnum
from functools import lru_cache
from inspect import isawaitable
import logging
import re
import shutil
import time
from typing import TYPE_CHECKING, Any, TypeVar, cast

import httpx2 as httpx
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

try:
    from oneiric.core.ids import generate_id as generate_config_id
except ImportError:

    def generate_config_id() -> str:
        from uuid import uuid7

        return uuid7().hex


from mahavishnu.core.adapters_contract.base import (
    AdapterCapabilities,
    AdapterType,
    OrchestratorAdapter,
)
from mahavishnu.core.capabilities import (
    Capability,
    CapabilityKind,
    CapabilityState,
    TypeSchema,
)
from mahavishnu.core.errors import (
    AdapterInitializationError,
    ErrorCode,
    MahavishnuError,
)
from mahavishnu.core.paths import STATE_DIR

# Type variables for structured output
OutputT = TypeVar("OutputT", bound=BaseModel)

if TYPE_CHECKING:
    from pathlib import Path

    from pydantic_ai.capabilities import AbstractCapability
    from pydantic_ai.settings import ModelSettings

    from mahavishnu.core.dead_letter_queue import DeadLetterQueue

logger = logging.getLogger(__name__)

# Constants
MAX_AGENTS = 100
MAX_PROMPT_LENGTH = 100000
MCP_SHUTDOWN_TIMEOUT = 10

#: Unified pydantic-ai ``thinking`` levels accepted in ``ModelSettings``.
_THINKING_EFFORTS = frozenset({"low", "medium", "high", "xhigh", "max"})

#: Pool room the run-event bridge broadcasts into.
_POOL_BROADCAST_ID = "pydantic_ai"

#: Maximum size of a tool argument or result payload sent to the broadcaster.
_BROADCAST_CONTENT_LIMIT = 4096

#: Sentinel distinguishing an absent ``server`` attribute from an explicit None.
_UNSET = object()

# HTTP failures shared by every httpx-backed boundary: transport errors and
# malformed URLs (``InvalidURL`` is not an ``HTTPError`` subclass).
_HTTPX_ERRORS: tuple[type[Exception], ...] = (httpx.HTTPError, httpx.InvalidURL)


@lru_cache(maxsize=1)
def _adapter_errors() -> tuple[type[Exception], ...]:
    """Typed failures an adapter execution converts into a FAILED result.

    Covers core errors, HTTP/URL/socket failures (``TimeoutError`` is an
    ``OSError``), lazy provider imports, the ``ExceptionGroup`` anyio raises
    for a failed MCP task group, and pydantic-ai's own error hierarchy
    (``AgentRunError``/``UserError``). Plain ``RuntimeError``, ``TypeError``,
    ``AttributeError`` and ``LookupError`` are bugs and propagate.
    """
    try:
        from pydantic_ai.exceptions import AgentRunError, UserError
    except ImportError:
        pydantic_errors: tuple[type[Exception], ...] = ()
    else:
        pydantic_errors = (AgentRunError, UserError)
    return (
        MahavishnuError,
        *_HTTPX_ERRORS,
        OSError,
        ImportError,
        ExceptionGroup,
        *pydantic_errors,
    )


# Failures while closing one MCP server: transport/teardown errors and the
# anyio task group's ``ExceptionGroup``.
_MCP_CLOSE_ERRORS: tuple[type[Exception], ...] = (
    *_HTTPX_ERRORS,
    OSError,
    RuntimeError,
    ValueError,
    ExceptionGroup,
)

# Failures while constructing one MCP toolset from its transport config.
_MCP_INIT_ERRORS: tuple[type[Exception], ...] = (
    OSError,
    RuntimeError,
    ValueError,
    TypeError,
)


def _total_tokens(result: Any) -> int | None:
    """Return the total token count a pydantic-ai run result reports.

    ``result.usage`` is a pydantic-ai ``RunUsage`` (attribute access), not a
    dict, so a dict-only ``.get`` raises ``AttributeError``.
    """
    usage = getattr(result, "usage", None)
    if usage is None:
        return None
    if isinstance(usage, dict):
        value = usage.get("total_tokens")
    else:
        value = getattr(usage, "total_tokens", None)
    return int(value) if value is not None else None


def _model_settings(config: ModelConfig) -> ModelSettings:
    """Map a ``ModelConfig``'s sampling and timeout knobs to model settings."""
    from pydantic_ai.settings import ModelSettings

    return ModelSettings(
        temperature=config.temperature,
        max_tokens=config.max_tokens,
        timeout=config.timeout,
    )


_MINIMAX_BASE_URL = "https://api.minimax.io/v1"


def _build_model(config: ModelConfig) -> Any:
    """Build the pydantic-ai model for a ``ModelConfig``.

    MiniMax has no first-class pydantic-ai provider: it is an
    ``OpenAICompatibleProvider`` named ``minimax`` (so telemetry reports
    ``gen_ai.provider.name=minimax``) with a pinned profile. Providers that
    declare a ``base_url`` are built through their own provider; the rest use
    the ``provider:model`` string form.
    """
    import os

    if config.provider == "minimax":
        from pydantic_ai.models import ModelProfile
        from pydantic_ai.models.openai import OpenAIChatModel
        from pydantic_ai.providers.openai_compatible import (
            OpenAICompatibleProvider,
        )

        base_url = config.base_url
        if not base_url:
            from mahavishnu.core.routing_defaults import provider_base_url

            base_url = provider_base_url("minimax-openai") or _MINIMAX_BASE_URL
        # Pinned structured-output profile: it is served through an
        # OpenAI-compatible provider, and an explicit profile keeps a renamed
        # model id from silently changing the structured-output mode.
        profile = ModelProfile(
            supports_json_schema_output=True,
            default_structured_output_mode="tool",
        )
        provider = OpenAICompatibleProvider(
            "minimax",
            base_url=base_url,
            api_key=config.api_key or os.getenv("MINIMAX_API_KEY"),
            profile=profile,
        )
        return OpenAIChatModel(config.model_name, provider=provider)
    if config.base_url and config.provider in {"openai", "llama_server"}:
        from pydantic_ai.models.openai import OpenAIChatModel
        from pydantic_ai.providers.openai import OpenAIProvider

        env_key = os.getenv(f"{config.provider.upper()}_API_KEY") or os.getenv(
            "OPENAI_API_KEY"
        )
        provider = OpenAIProvider(
            base_url=config.base_url,
            api_key=config.api_key or env_key or "not-needed",
        )
        return OpenAIChatModel(config.model_name, provider=provider)
    return config.to_model_string()


def default_primary_model_config() -> ModelConfig:
    """Resolve the default pydantic-ai primary model from operator routing config.

    ``settings/models.yaml``'s ``task_routing`` block is the fleet authority
    (via ``resolve_minimax_routing()``), so editing that file changes the
    agent's model without a code change; the built-in routing table is the
    fallback.
    """
    from mahavishnu.core.model_routing import (
        TaskCategory,
        resolve_minimax_routing,
        resolve_provider_setting,
    )

    routing = resolve_minimax_routing()
    model_name = (
        routing.get(TaskCategory.CODE_GENERATION)
        or routing.get(TaskCategory.GENERAL)
        or "MiniMax-M4"
    )
    base_url = (resolve_provider_setting("minimax", "base_url") or "").rstrip("/")
    if not base_url:
        from mahavishnu.core.routing_defaults import provider_base_url

        base_url = provider_base_url("minimax-openai").rstrip("/")
    return ModelConfig(
        provider="minimax",
        model_name=model_name,
        base_url=base_url or None,
    )


async def _close_model(model: Any) -> None:
    """Close the HTTP client owned by a cached pydantic-ai model/provider."""
    provider = getattr(model, "provider", None)
    client = getattr(provider, "client", None) if provider is not None else None
    close = getattr(client, "close", None)
    if not callable(close):
        return
    try:
        result = close()
        if isawaitable(result):
            await result
    except Exception:
        logger.exception("Failed to close cached pydantic-ai model client")


_BROADCAST_REDACTOR: Any | None = None
_BROADCAST_SENSITIVE_KEYS: tuple[str, ...] = ()


def _broadcast_redaction() -> tuple[Any, tuple[str, ...]]:
    """Lazily build the credential redactor used for broadcast payloads."""
    global _BROADCAST_REDACTOR, _BROADCAST_SENSITIVE_KEYS
    if _BROADCAST_REDACTOR is None:
        from mahavishnu.core.secure_logging import (
            CredentialRedactor,
            _default_sensitive_keys,
        )

        _BROADCAST_REDACTOR = CredentialRedactor()
        _BROADCAST_SENSITIVE_KEYS = tuple(_default_sensitive_keys())
    return _BROADCAST_REDACTOR, _BROADCAST_SENSITIVE_KEYS


def _is_sensitive_key(key: str | None, sensitive_keys: tuple[str, ...]) -> bool:
    """True when ``key`` names a credential field to redact wholesale."""
    return key is not None and any(
        fragment in key.lower() for fragment in sensitive_keys
    )


def _bound_text(value: str, budget: int, redactor: Any) -> tuple[Any, int]:
    """Redact ``value``, truncating it to ``budget`` characters and marking the cut."""
    truncated = len(value) > budget
    redacted = redactor.redact_string(value[:budget])
    if len(redacted) > budget:
        redacted = redacted[:budget]
        truncated = True
    if truncated:
        return f"{redacted}…", 0
    return redacted, budget - len(redacted)


def _bound_dict(
    value: dict[Any, Any],
    budget: int,
    redactor: Any,
    sensitive_keys: tuple[str, ...],
) -> tuple[dict[str, Any], int]:
    """Redact and bound a mapping, marking a truncated tail."""
    result: dict[str, Any] = {}
    remaining = budget
    for item_key, item in value.items():
        key_text = str(item_key)
        bounded, remaining = _bound_walk(
            item, remaining, redactor, sensitive_keys, key_text
        )
        result[key_text] = bounded
        if remaining <= 0:
            break
    if len(result) < len(value):
        result["…"] = "truncated"
    return result, remaining


def _bound_sequence(
    value: list[Any] | tuple[Any, ...] | set[Any],
    budget: int,
    redactor: Any,
    sensitive_keys: tuple[str, ...],
) -> tuple[list[Any], int]:
    """Redact and bound a sequence, marking dropped tail items with an ellipsis."""
    bounded_items: list[Any] = []
    remaining = budget
    items = list(value)
    for index, item in enumerate(items):
        bounded, remaining = _bound_walk(
            item, remaining, redactor, sensitive_keys, None
        )
        bounded_items.append(bounded)
        if remaining <= 0:
            if index + 1 < len(items):
                bounded_items.append("…")
            break
    return bounded_items, remaining


def _bound_walk(
    value: Any,
    budget: int,
    redactor: Any,
    sensitive_keys: tuple[str, ...],
    key: str | None,
) -> tuple[Any, int]:
    """Redact and bound one payload value while walking it."""
    if _is_sensitive_key(key, sensitive_keys):
        return "***REDACTED***", max(budget - 16, 0)
    if budget <= 0:
        return "…", 0
    if value is None or isinstance(value, (bool, int, float)):
        return value, budget
    if isinstance(value, str):
        return _bound_text(value, budget, redactor)
    if isinstance(value, dict):
        return _bound_dict(value, budget, redactor, sensitive_keys)
    if isinstance(value, (list, tuple, set)):
        return _bound_sequence(value, budget, redactor, sensitive_keys)
    return _bound_text(repr(value), budget, redactor)


def _bounded_broadcast_value(value: Any) -> Any:
    """Redact and truncate a broadcast payload value to the content limit."""
    redactor, sensitive_keys = _broadcast_redaction()
    bounded, _remaining = _bound_walk(
        value, _BROADCAST_CONTENT_LIMIT, redactor, sensitive_keys, None
    )
    return bounded


def _resolve_context_window(model: Any) -> int | None:
    """Resolve a model's context window for the fraction compaction threshold.

    Accepts a built model (which reports its own profile window) or a
    ``provider:model`` string (looked up in genai-prices). Returns ``None``
    when the window is unknown.
    """
    if model is None:
        return None
    if not isinstance(model, str) and not hasattr(model, "context_window"):
        return None
    try:
        from pydantic_ai_harness.compaction import resolve_context_window
    except ImportError:
        return None
    return resolve_context_window(model)


def _usage_limits(settings: PydanticAISettings) -> Any:
    """Build the per-run request and tool-call limits from adapter settings."""
    from pydantic_ai import UsageLimits

    return UsageLimits(
        request_limit=settings.usage_request_limit,
        tool_calls_limit=settings.usage_tool_calls_limit,
    )


def _component_prefix(name: str) -> str:
    """Normalise an MCP server name to its ``<component>_`` tool prefix."""
    prefix = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    return prefix or "mcp"


def _model_config_name(model: Any) -> str | None:
    """Return the model id a pydantic-ai model object is configured with."""
    for attr in ("model_name", "model_id"):
        value = getattr(model, attr, None)
        if isinstance(value, str) and value:
            return value.split(":", 1)[-1]
    return None


def _json_safe(value: Any) -> Any:
    """Coerce a tool argument or result into a JSON-serialisable value."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    return repr(value)


@lru_cache(maxsize=1)
def _model_error_types() -> tuple[tuple[type[Exception], ...], Any]:
    """Cache pydantic-ai's typed model-error taxonomy for hot-path checks."""
    from pydantic_ai.capabilities import TRANSIENT_MODEL_ERRORS
    from pydantic_ai.exceptions import ModelHTTPError

    return TRANSIENT_MODEL_ERRORS, ModelHTTPError


def _is_transient_model_error(error: Exception) -> bool:
    """Return whether a model error belongs to pydantic-ai's transient taxonomy."""
    transient_errors, http_error = _model_error_types()

    if isinstance(error, transient_errors):
        return True
    if isinstance(error, http_error):
        return error.status_code in {408, 429} or error.status_code >= 500
    return False


def _load_reasoning_effort_policy() -> dict[str, str]:
    """Read the fleet's MiniMax ``reasoning_effort`` policy once per adapter."""
    try:
        from mahavishnu.core.model_routing import resolve_minimax_reasoning_effort

        return resolve_minimax_reasoning_effort()
    except Exception:
        logger.exception("Failed to read reasoning_effort policy")
        return {}


class AgentStatus(StrEnum):
    """Agent execution status."""

    IDLE = "idle"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class FallbackStrategy(StrEnum):
    """Fallback model strategy."""

    DISABLED = "disabled"  # No fallback
    SEQUENTIAL = "sequential"  # Try next model on failure
    PARALLEL = "parallel"  # Race multiple models (not yet implemented)


class ModelConfig(BaseModel):
    """Configuration for an LLM model.

    Uses Pydantic BaseModel for validation and safe serialization.
    API keys are protected from accidental logging.
    """

    model_config = ConfigDict(extra="forbid")

    provider: str = Field(
        description="LLM provider (openai, anthropic, llama_server, etc.)"
    )
    model_name: str = Field(
        description="Model identifier (gpt-4, claude-sonnet-4-5, etc.)"
    )
    api_key: str | None = Field(
        default=None, description="API key (use env var instead)"
    )
    base_url: str | None = Field(default=None, description="Custom API base URL")
    temperature: float = Field(
        default=0.7, ge=0.0, le=2.0, description="Sampling temperature"
    )
    max_tokens: int = Field(
        default=4096, ge=1, le=128000, description="Max output tokens"
    )
    timeout: int = Field(
        default=300, ge=10, le=3600, description="Request timeout in seconds"
    )

    def to_model_string(self) -> str:
        """Convert to Pydantic-AI model string format."""
        provider_prefixes = {
            "openai": "openai",
            "anthropic": "anthropic",
            "llama_server": "openai",  # OpenAI-compatible
            "google": "google",
            "groq": "groq",
            "litellm": "litellm",
        }
        prefix = provider_prefixes.get(self.provider, self.provider)
        return f"{prefix}:{self.model_name}"

    def safe_string(self) -> str:
        """Return safe string for logging (no secrets)."""
        return f"{self.provider}:{self.model_name}"

    def __repr__(self) -> str:
        """Safe representation that hides API key."""
        api_key_display = "***" if self.api_key else "None"
        return (
            f"ModelConfig(provider={self.provider!r}, model_name={self.model_name!r}, "
            f"api_key={api_key_display}, temperature={self.temperature}, "
            f"max_tokens={self.max_tokens}, timeout={self.timeout})"
        )


class MCPToolConfig(BaseModel):
    """Configuration for an MCP tool integration."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(description="Tool name for reference")
    command: str = Field(description="Command to execute")
    args: list[str] = Field(default_factory=list, description="Command arguments")
    env: dict[str, str] = Field(
        default_factory=dict,
        description="Environment variables (may contain secrets)",
    )
    enabled: bool = Field(default=True, description="Whether tool is enabled")

    def __repr__(self) -> str:
        """Safe representation that hides env secrets."""
        env_display = f"{{{len(self.env)} vars}}" if self.env else "{}"
        return (
            f"MCPToolConfig(name={self.name!r}, command={self.command!r}, "
            f"args={self.args!r}, env={env_display}, enabled={self.enabled})"
        )


class AgentResult(BaseModel):
    """Standard result from Pydantic-AI agent execution."""

    model_config = ConfigDict(extra="forbid")

    execution_id: str = Field(description="UUID7 execution identifier")
    status: AgentStatus = Field(description="Execution status")
    output: str | None = Field(default=None, description="Agent output text")
    structured_output: dict[str, Any] | None = Field(
        default=None, description="Structured Pydantic model output"
    )
    model_used: str = Field(description="Model that produced the output")
    tokens_used: int | None = Field(default=None, description="Total tokens consumed")
    latency_ms: int = Field(default=0, description="Execution latency in milliseconds")
    error: str | None = Field(default=None, description="Error message if failed")
    fallback_triggered: bool = Field(
        default=False, description="Whether fallback model was used"
    )
    timestamp: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        description="Execution timestamp",
    )


# Messages a sliding-window trim keeps besides its retained tail: the
# compaction note, the preserved first user message and the pending request.
_TRIM_OVERHEAD_MESSAGES = 3


class ContextTrimmingSettings(BaseModel):
    """Thresholds for the adapter's zero-LLM context-trimming tier (Phase T).

    Every tier these settings enable is zero-LLM: old tool results are blanked
    in place, a history past ``max_messages`` is trimmed down to
    ``effective_keep_messages`` with tool-call / tool-return pairs preserved,
    and oversized tool returns are spilled then truncated. No summariser is
    called.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(
        default=True, description="Enable the zero-LLM trimming capabilities"
    )
    max_messages: int = Field(
        default=40,
        ge=4,
        description=(
            "Message-count threshold; a triggered trim leaves the tail at "
            "keep_messages so the trigger has hysteresis"
        ),
    )
    keep_messages: int | None = Field(
        default=None,
        ge=1,
        description=(
            "Tail retained after a message-count trim; defaults to half of "
            "max_messages, capped to leave room below the trigger"
        ),
    )
    max_tokens: int | None = Field(
        default=None,
        ge=1,
        description="Token threshold; takes precedence over max_fraction",
    )
    max_fraction: float = Field(
        default=0.8,
        gt=0.0,
        le=1.0,
        description="Share of the context window that triggers compaction",
    )
    context_window: int | None = Field(
        default=None,
        ge=1,
        description="Context-window override for the max_fraction threshold",
    )
    keep_tool_result_pairs: int = Field(
        default=3,
        ge=0,
        description="Most recent tool-call / tool-return pairs left uncleared",
    )
    tool_output_max_chars: int = Field(
        default=10_000,
        ge=1,
        description="Tool-return size that triggers spill-then-truncate",
    )

    @model_validator(mode="after")
    def _keep_below_trigger(self) -> ContextTrimmingSettings:
        limit = self.max_messages - _TRIM_OVERHEAD_MESSAGES
        if self.keep_messages is not None and self.keep_messages > limit:
            raise ValueError(
                f"keep_messages must be at most {limit} "
                f"(max_messages - {_TRIM_OVERHEAD_MESSAGES})"
            )
        return self

    @property
    def effective_keep_messages(self) -> int:
        """Tail kept after a trim, leaving room below ``max_messages``."""
        if self.keep_messages is not None:
            return self.keep_messages
        ceiling = self.max_messages - _TRIM_OVERHEAD_MESSAGES
        return max(1, min(self.max_messages // 2, ceiling))


class PydanticAISettings(BaseModel):
    """Settings for Pydantic-AI adapter."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(default=True, description="Enable Pydantic-AI adapter")
    primary_model: ModelConfig | None = Field(
        default=None, description="Primary LLM model configuration"
    )
    fallback_models: list[ModelConfig] = Field(
        default_factory=list, description="Fallback model configurations"
    )
    fallback_strategy: FallbackStrategy = Field(
        default=FallbackStrategy.SEQUENTIAL, description="Fallback strategy"
    )
    mcp_tools: list[MCPToolConfig] = Field(
        default_factory=list, description="MCP tool configurations"
    )
    max_concurrent_agents: int = Field(
        default=5, ge=1, le=50, description="Maximum concurrent agent executions"
    )
    default_timeout: int = Field(
        default=300, ge=30, le=3600, description="Default execution timeout"
    )
    enable_structured_output: bool = Field(
        default=True, description="Enable structured Pydantic output"
    )
    usage_request_limit: int = Field(
        default=50, ge=1, description="Maximum model requests per agent run"
    )
    usage_tool_calls_limit: int = Field(
        default=20, ge=1, description="Maximum tool calls per agent run"
    )
    retry_max_attempts: int = Field(
        default=3,
        ge=1,
        le=10,
        description="Attempts per model for a transient model error before falling back",
    )
    retry_initial_delay: float = Field(
        default=1.0,
        ge=0.0,
        description="Seconds before the first retry of a transient model error",
    )
    context_trimming: ContextTrimmingSettings = Field(
        default_factory=ContextTrimmingSettings,
        description="Zero-LLM context-trimming thresholds",
    )

    @field_validator("fallback_strategy")
    @classmethod
    def validate_fallback_strategy(cls, v: FallbackStrategy) -> FallbackStrategy:
        """Warn if PARALLEL strategy selected (not yet implemented)."""
        if v == FallbackStrategy.PARALLEL:
            logger.warning(
                "PARALLEL fallback strategy not yet implemented, falling back to SEQUENTIAL"
            )
            return FallbackStrategy.SEQUENTIAL
        return v


class PydanticAIAdapterError(MahavishnuError):
    """Pydantic-AI adapter specific errors."""

    def __init__(
        self,
        message: str,
        code: ErrorCode = ErrorCode.INTERNAL_ERROR,
        details: dict[str, Any] | None = None,
    ):
        super().__init__(message, code, recovery=None, details=details)

    @property
    def code(self) -> ErrorCode:
        """Alias for error_code for test compatibility."""
        return self.error_code


class PydanticAIAdapter[OutputT: BaseModel](OrchestratorAdapter):
    """Pydantic-AI orchestration adapter.

    Provides type-safe agent execution with:
    - Structured outputs via Pydantic models
    - Native MCP tool integration
    - Fallback model support with configurable strategies
    - Agent chaining and hand-off patterns
    - Thread-safe initialization and execution

    Architecture:
    ┌──────────────────────────────────┐
    │   Mahavishnu                     │
    │  • Agent Manager                 │
    │  • Fallback Coordinator          │
    │  • MCP Tool Registry             │
    └──────────────┬───────────────────┘
                   │
                   ↓
         ┌──────────────────────┐
         │   Pydantic-AI        │
         │  • Agent Execution   │
         │  • Structured Output │
         │  • Tool Calling      │
         │  • Model Fallbacks   │
         └──────────────────────┘
                   │
                   ↓
        ┌────────────────────┐
        │   LLM Providers    │
        │  • OpenAI          │
        │  • Anthropic       │
        │  • llama_server    │
        │  • LiteLLM         │
        └────────────────────┘

    Example:
        >>> from mahavishnu.agents.pydantic_ai import (
        ...     PydanticAIAdapter, PydanticAISettings, ModelConfig
        ... )
        >>> from pydantic import BaseModel
        >>>
        >>> class TaskResult(BaseModel):
        ...     summary: str
        ...     confidence: float
        >>>
        >>> settings = PydanticAISettings(
        ...     primary_model=ModelConfig(provider="openai", model_name="gpt-4"),
        ...     fallback_models=[
        ...         ModelConfig(provider="anthropic", model_name="claude-sonnet-4-5")
        ...     ]
        ... )
        >>> adapter = PydanticAIAdapter[TaskResult](settings)
        >>> await adapter.initialize()
        >>> result = await adapter.execute(
        ...     task={"prompt": "Analyze this code", "context": "..."},
        ...     repos=["/path/to/repo"]
        ... )
    """

    def __init__(
        self,
        settings: PydanticAISettings | None = None,
        output_type: type[OutputT] | None = None,
        *,
        dead_letter_queue: DeadLetterQueue | None = None,
        event_broadcaster: Any | None = None,
    ):
        """Initialize Pydantic-AI adapter.

        Args:
            settings: Adapter configuration (uses defaults if None)
            output_type: Optional Pydantic model for structured output
            dead_letter_queue: DLQ receiving failed tool executions (optional)
            event_broadcaster: Pool WebSocket broadcaster receiving run events
        """
        self.settings = settings or PydanticAISettings()
        self.output_type = output_type
        self._agents: dict[str, Any] = {}  # Agent cache
        self._mcp_servers: dict[str, Any] = {}  # MCP server instances
        self._failed_mcp_servers: list[str] = []  # Track failed MCP initializations
        self._semaphore = asyncio.Semaphore(self.settings.max_concurrent_agents)
        self._init_lock = asyncio.Lock()
        self._initialized = False
        self._pydantic_ai_available = False
        self._dead_letter_queue = dead_letter_queue
        self._event_broadcaster = event_broadcaster
        self._tool_started_at: dict[str, float] = {}
        self._reasoning_effort_policy: dict[str, str] | None = None
        self._withheld_warned: set[str] = set()
        self._component_prefixes_cache: tuple[str, ...] | None = None
        self._model_cache: dict[tuple[str, str, str | None], Any] = {}
        self._broadcast_tasks: set[asyncio.Task[Any]] = set()
        self._overflow_store: Any | None = None
        self._overflow_store_dir: Path | None = None

        # Check if pydantic-ai is available
        try:
            import pydantic_ai  # noqa: F401  # optional dependency for pydantic AI adapter
        except ImportError:
            self._pydantic_ai_available = False
            logger.warning(
                "pydantic-ai not installed. Install with: pip install pydantic-ai"
            )
        else:
            self._pydantic_ai_available = True

        primary_model_str = (
            self.settings.primary_model.safe_string()
            if self.settings.primary_model
            else "None"
        )
        logger.info(
            "PydanticAIAdapter created (available=%s, primary_model=%s)",
            self._pydantic_ai_available,
            primary_model_str,
        )

    def bind_runtime(
        self,
        *,
        dead_letter_queue: DeadLetterQueue | None = None,
        event_broadcaster: Any | None = None,
    ) -> None:
        """Attach the app-owned DLQ and pool broadcaster once they exist."""
        if dead_letter_queue is not None:
            self._dead_letter_queue = dead_letter_queue
        if event_broadcaster is not None:
            self._event_broadcaster = event_broadcaster

    def _get_model(self, config: ModelConfig) -> Any:
        """Return the cached pydantic-ai model for ``config``, building once."""
        key = (config.provider, config.model_name, config.base_url)
        model = self._model_cache.get(key)
        if model is None:
            model = _build_model(config)
            self._model_cache[key] = model
        return model

    @property
    def adapter_type(self) -> AdapterType:
        return AdapterType.PYDANTIC_AI

    @property
    def name(self) -> str:
        return "pydantic_ai"

    @property
    def capabilities(self) -> AdapterCapabilities:
        """Return supported capabilities.

        Note: can_cancel_workflows is False until cancellation is implemented.
        """
        return AdapterCapabilities(
            can_deploy_flows=True,  # Can create agents
            can_monitor_execution=True,  # Execution tracking
            can_cancel_workflows=False,  # Not yet implemented
            can_sync_state=False,  # No RunContext/deps_type: runs cannot sync state
            supports_batch_execution=True,  # Multiple agent executions
            supports_multi_agent=True,  # Agent chaining/hand-offs
            has_cloud_ui=False,  # No cloud UI
        )

    @property
    def provides(self) -> list[Capability]:
        """Capabilities this engine exposes to the conductor.

        Surfaces Pydantic-AI's typed agent runtime so the worker-registry-capability-refactor
        conductor (Phase 3a) can route typed-tool-call workloads here. The
        ``ai`` dependency group is optional, but this property is defined at
        class body (no pydantic_ai runtime call) so it's safe to access on
        lean installs once the module is importable.
        """
        return [
            Capability(
                id="engine:pydantic-ai-agent",
                kind=CapabilityKind.ENGINE,
                description="Type-safe Pydantic-AI agent runtime with structured outputs",
                io_in=TypeSchema(),
                io_out=TypeSchema(),
                state=CapabilityState.EPHEMERAL,
            ),
            Capability(
                id="engine:typed-tool-call",
                kind=CapabilityKind.ENGINE,
                description="Native typed tool calling via Pydantic-AI with MCP integration",
                io_in=TypeSchema(),
                io_out=TypeSchema(),
                state=CapabilityState.EPHEMERAL,
            ),
        ]

    async def _ensure_initialized(self) -> None:
        """Ensure adapter is initialized before operations.

        Raises:
            PydanticAIAdapterError: If adapter not initialized
        """
        if not self.settings.enabled:
            raise PydanticAIAdapterError(
                "PydanticAIAdapter is disabled (adapters.pydantic_ai_enabled=false)",
                code=ErrorCode.CONFIGURATION_ERROR,
            )

        async with self._init_lock:
            if not self._initialized:
                raise PydanticAIAdapterError(
                    "PydanticAIAdapter not initialized. Call initialize() first.",
                    code=ErrorCode.CONFIGURATION_ERROR,
                )

    async def _ensure_pydantic_ai_available(self) -> None:
        """Ensure pydantic-ai package is available.

        Raises:
            PydanticAIAdapterError: If pydantic-ai not installed
        """
        if not self._pydantic_ai_available:
            raise PydanticAIAdapterError(
                "pydantic-ai package not installed. Install with: pip install pydantic-ai",
                code=ErrorCode.CONFIGURATION_ERROR,
            )

    def _validate_task_input(self, task: dict[str, Any]) -> str:
        """Validate task input parameters.

        Args:
            task: Task specification to validate

        Returns:
            Validated prompt string

        Raises:
            PydanticAIAdapterError: If validation fails
        """
        prompt = task.get("prompt", "")

        if not prompt or not prompt.strip():
            raise PydanticAIAdapterError(
                "Task prompt cannot be empty",
                code=ErrorCode.VALIDATION_ERROR,
                details={"field": "prompt"},
            )

        if len(prompt) > MAX_PROMPT_LENGTH:
            raise PydanticAIAdapterError(
                f"Prompt exceeds maximum length ({MAX_PROMPT_LENGTH} chars)",
                code=ErrorCode.VALIDATION_ERROR,
                details={"max_length": MAX_PROMPT_LENGTH, "actual_length": len(prompt)},
            )

        return prompt

    def _sanitize_error_message(self, error: Exception) -> str:
        """Sanitize error message for safe external consumption.

        Removes potentially sensitive information like file paths.

        Args:
            error: Exception to sanitize

        Returns:
            Sanitized error message
        """
        msg = str(error)
        # Remove absolute file paths
        msg = re.sub(r"/[\w/.-]+", "[PATH]", msg)
        # Truncate long messages
        return msg[:500] if len(msg) > 500 else msg

    async def initialize(self) -> None:
        """Initialize Pydantic-AI adapter.

        Sets up:
        - Primary and fallback model clients
        - MCP tool servers
        - Agent registry

        Raises:
            AdapterInitializationError: If initialization fails
        """
        async with self._init_lock:
            if self._initialized:
                logger.warning("PydanticAIAdapter already initialized")
                return

            if not self._pydantic_ai_available:
                raise AdapterInitializationError(
                    adapter_name="pydantic_ai",
                    message="pydantic-ai package not installed. "
                    "Install with: pip install pydantic-ai",
                )

            try:
                # Resolve the reasoning_effort policy once off the event loop
                # instead of running sync file I/O on every model request.
                self._reasoning_effort_policy = await asyncio.to_thread(
                    _load_reasoning_effort_policy
                )
                # Initialize MCP servers if configured
                await self._initialize_mcp_servers()
                self._component_prefixes_cache = None

                # Validate model configurations
                if self.settings.primary_model:
                    await self._validate_model_config(self.settings.primary_model)

                for model in self.settings.fallback_models:
                    await self._validate_model_config(model)

                self._initialized = True
                logger.info("PydanticAIAdapter initialized successfully")

            except AdapterInitializationError:
                raise
            except Exception as e:  # Adapter init wraps every underlying failure as AdapterInitializationError after cleanup
                # Cleanup any partially initialized resources
                await self._cleanup_mcp_servers()
                raise AdapterInitializationError(
                    adapter_name="pydantic_ai",
                    message=f"Failed to initialize PydanticAIAdapter: {e}",
                ) from e

    async def execute(
        self,
        task: dict[str, Any],
        repos: list[str],
    ) -> dict[str, Any]:
        """Execute an agent task.

        Args:
            task: Task specification with keys:
                - prompt: str - User prompt/instruction (required)
                - system_prompt: str | None - System instructions
                - context: dict | None - Additional context
                - output_type: type[BaseModel] | None - Override output type
                - tools: list[str] | None - Tool names to enable
                - model: str | None - Override model
                - timeout_seconds: int | float | None - Per-run timeout
            repos: List of repository paths (passed as context)

        Returns:
            Execution result with AgentResult structure

        Raises:
            PydanticAIAdapterError: If not initialized or validation fails
        """
        await self._ensure_initialized()

        # Validate input
        self._validate_task_input(task)

        async with self._semaphore:
            execution_id = generate_config_id()
            start_time = datetime.now(UTC)

            try:
                result = await self._execute_with_fallback(
                    execution_id=execution_id,
                    task=task,
                    repos=repos,
                )

                latency_ms = int(
                    (datetime.now(UTC) - start_time).total_seconds() * 1000
                )
                result.latency_ms = latency_ms

                return result.model_dump()

            except PydanticAIAdapterError:
                raise
            except _adapter_errors() as e:  # return a FAILED result
                logger.error(
                    "Agent execution failed: %s", self._sanitize_error_message(e)
                )
                return AgentResult(
                    execution_id=execution_id,
                    status=AgentStatus.FAILED,
                    output=None,
                    model_used=self.settings.primary_model.safe_string()
                    if self.settings.primary_model
                    else "unknown",
                    error=self._sanitize_error_message(e),
                ).model_dump()

    async def get_health(self) -> dict[str, Any]:
        """Get adapter health status.

        Returns:
            Dict with 'status' key and health details
        """
        if not self._pydantic_ai_available:
            return {
                "status": "unhealthy",
                "details": {
                    "reason": "pydantic-ai package not installed",
                    "install_command": "pip install pydantic-ai",
                },
            }

        async with self._init_lock:
            if not self._initialized:
                return {
                    "status": "degraded",
                    "details": {
                        "reason": "Adapter not initialized",
                        "action": "Call initialize() before use",
                    },
                }

        health_details = {
            "primary_model": self.settings.primary_model.safe_string()
            if self.settings.primary_model
            else None,
            "fallback_models": len(self.settings.fallback_models),
            "mcp_tools": len(self.settings.mcp_tools),
            "mcp_servers_active": len(self._mcp_servers),
            "mcp_servers_failed": len(self._failed_mcp_servers),
            "agents_cached": len(self._agents),
            "max_concurrent_agents": self.settings.max_concurrent_agents,
            "structured_output_enabled": self.settings.enable_structured_output,
        }

        # Check primary model health
        model_healthy = self.settings.primary_model is not None

        # Determine overall status
        status = (
            "degraded" if not model_healthy or self._failed_mcp_servers else "healthy"
        )

        return {
            "status": status,
            "details": health_details,
        }

    def _get_overflow_store(self) -> Any:
        """Return the adapter-owned spill store, creating it on first use.

        One store serves every agent and fallback attempt the adapter builds,
        so a handle spilled in one attempt stays readable from another. Its
        spills live in a per-adapter directory pruned in ``shutdown()``.
        """
        if self._overflow_store is None:
            from pydantic_ai_harness.tool_output_limits import LocalFileOverflowStore

            spill_dir = STATE_DIR / "tool-output-spills" / generate_config_id()
            self._overflow_store = LocalFileOverflowStore(base_dir=spill_dir)
            self._overflow_store_dir = spill_dir
        return self._overflow_store

    async def _prune_overflow_store(self) -> None:
        """Remove this adapter's spilled tool-output files on shutdown."""
        spill_dir = self._overflow_store_dir
        self._overflow_store = None
        self._overflow_store_dir = None
        if spill_dir is None:
            return
        await asyncio.to_thread(shutil.rmtree, spill_dir, True)
        logger.debug("Pruned tool-output spill directory: %s", spill_dir)

    def _context_trimming_capabilities(
        self, model: Any = None
    ) -> list[AbstractCapability[Any]]:
        """Build the zero-LLM context-trimming capabilities for a new agent.

        Returns an empty list when trimming is disabled, or when the harness
        package is not installed, so the adapter still runs untrimmed. The
        model's context window feeds the fraction threshold when settings
        carry no explicit ``context_window`` override.
        """
        if not self.settings.context_trimming.enabled:
            return []
        try:
            from mahavishnu.agents.pydantic_ai_context import (
                build_context_trimming_capabilities,
            )
        except ImportError:
            logger.warning(
                "pydantic-ai-harness not installed; context trimming disabled"
            )
            return []
        return build_context_trimming_capabilities(
            self.settings.context_trimming,
            overflow_store=self._get_overflow_store(),
            context_window=_resolve_context_window(model),
        )

    async def create_agent(
        self,
        name: str,
        instructions: str,
        output_type: type[BaseModel] | None = None,
        tools: list[str] | None = None,
        model: str | None = None,
    ) -> str:
        """Create a named agent with configuration.

        Args:
            name: Agent name for reference
            instructions: System instructions for the agent
            output_type: Optional Pydantic model for structured output
            tools: List of tool names to enable
            model: Override model string

        Returns:
            Agent ID (UUID7)

        Raises:
            PydanticAIAdapterError: If not initialized, rate limit exceeded, or creation fails
        """
        await self._ensure_initialized()
        await self._ensure_pydantic_ai_available()

        # Rate limiting
        if len(self._agents) >= MAX_AGENTS:
            raise PydanticAIAdapterError(
                f"Maximum agent limit ({MAX_AGENTS}) reached",
                code=ErrorCode.RATE_LIMIT_EXCEEDED,
                details={"max_agents": MAX_AGENTS, "current_count": len(self._agents)},
            )

        from pydantic_ai import Agent

        agent_id = generate_config_id()
        if model is not None:
            model_arg: Any = model
            model_label = model
        elif self.settings.primary_model is not None:
            model_arg = self._get_model(self.settings.primary_model)
            model_label = self.settings.primary_model.to_model_string()
        else:
            model_arg = "openai:gpt-4"
            model_label = model_arg

        # Build tool list
        agent_tools = []
        if tools:
            for tool_name in tools:
                if tool_name in self._mcp_servers:
                    agent_tools.append(self._mcp_servers[tool_name])

        try:
            agent = Agent(  # ty: ignore[no-matching-overload]
                model=model_arg,
                system_prompt=instructions,
                output_type=output_type or self.output_type or str,
                toolsets=agent_tools if agent_tools else None,
                capabilities=[
                    *self._build_capabilities(),
                    *self._context_trimming_capabilities(model_arg),
                ],
            )

            self._agents[agent_id] = {
                "name": name,
                "agent": agent,
                "instructions": instructions,
                "output_type": output_type,
                "model": model_label,
                "model_config": self.settings.primary_model if model is None else None,
                "created_at": datetime.now(UTC).isoformat(),
            }

            logger.info("Created agent '%s' with ID: %s", name, agent_id)
            return agent_id

        except Exception as e:  # Adapter create_agent wraps every failure as a typed PydanticAIAdapterError
            raise PydanticAIAdapterError(
                f"Failed to create agent: {self._sanitize_error_message(e)}",
                code=ErrorCode.INTERNAL_ERROR,
            ) from e

    async def execute_agent(
        self,
        agent_id: str,
        prompt: str,
        context: dict[str, Any] | None = None,
    ) -> AgentResult:
        """Execute a pre-configured agent.

        Args:
            agent_id: Agent ID from create_agent()
            prompt: User prompt
            context: Optional execution context (reserved for future use)

        Returns:
            AgentResult with execution details

        Raises:
            PydanticAIAdapterError: If agent not found or execution fails
        """
        result, _ = await self._run_agent(
            agent_id=agent_id, prompt=prompt, context=context
        )
        return result

    async def _run_agent(
        self,
        agent_id: str,
        prompt: str,
        *,
        context: dict[str, Any] | None = None,
        message_history: list[Any] | None = None,
    ) -> tuple[AgentResult, list[Any]]:
        """Run one agent and return its result plus the pydantic-ai messages.

        ``message_history`` is passed through to ``Agent.run`` so a chained
        agent sees the prior conversation instead of a concatenated prompt.
        """
        await self._ensure_initialized()

        if agent_id not in self._agents:
            raise PydanticAIAdapterError(
                f"Agent not found: {agent_id}",
                code=ErrorCode.RESOURCE_NOT_FOUND,
                details={
                    "agent_id": agent_id,
                    "available_agents": list(self._agents.keys()),
                },
            )

        # Validate prompt
        if not prompt or not prompt.strip():
            raise PydanticAIAdapterError(
                "Prompt cannot be empty",
                code=ErrorCode.VALIDATION_ERROR,
            )

        execution_id = generate_config_id()
        start_time = datetime.now(UTC)
        agent_info = self._agents[agent_id]
        agent = agent_info["agent"]
        model_config = agent_info.get("model_config")

        async with self._semaphore:
            try:
                # Execute agent
                result = await agent.run(
                    prompt,
                    message_history=message_history,
                    model_settings=(
                        _model_settings(model_config)
                        if isinstance(model_config, ModelConfig)
                        else None
                    ),
                    usage_limits=_usage_limits(self.settings),
                )

                latency_ms = int(
                    (datetime.now(UTC) - start_time).total_seconds() * 1000
                )

                # Extract output
                output = result.output
                structured_output = None

                if isinstance(output, BaseModel):
                    structured_output = output.model_dump()
                    output_str = str(output)
                else:
                    output_str = str(output)

                return (
                    AgentResult(
                        execution_id=execution_id,
                        status=AgentStatus.COMPLETED,
                        output=output_str,
                        structured_output=structured_output,
                        model_used=agent_info["model"],
                        latency_ms=latency_ms,
                        tokens_used=_total_tokens(result),
                    ),
                    list(result.all_messages()),
                )

            except _adapter_errors() as e:  # return a FAILED result
                logger.error(
                    "Agent execution failed: %s", self._sanitize_error_message(e)
                )
                return (
                    AgentResult(
                        execution_id=execution_id,
                        status=AgentStatus.FAILED,
                        model_used=agent_info["model"],
                        error=self._sanitize_error_message(e),
                    ),
                    [],
                )

    async def chain_agents(
        self,
        agent_ids: list[str],
        initial_prompt: str,
        context: dict[str, Any] | None = None,
    ) -> list[AgentResult]:
        """Chain multiple agents in sequence.

        Each agent receives the output of the previous agent.

        Args:
            agent_ids: List of agent IDs to chain
            initial_prompt: Starting prompt
            context: Optional shared context (reserved for future use)

        Returns:
            List of AgentResult for each agent

        Raises:
            PydanticAIAdapterError: If validation fails
        """
        await self._ensure_initialized()

        if not agent_ids:
            raise PydanticAIAdapterError(
                "Agent IDs list cannot be empty",
                code=ErrorCode.VALIDATION_ERROR,
            )

        if not initial_prompt or not initial_prompt.strip():
            raise PydanticAIAdapterError(
                "Initial prompt cannot be empty",
                code=ErrorCode.VALIDATION_ERROR,
            )

        results = []
        current_prompt = initial_prompt
        message_history: list[Any] | None = None

        for agent_id in agent_ids:
            result, message_history = await self._run_agent(
                agent_id=agent_id,
                prompt=current_prompt,
                context=context,
                message_history=message_history,
            )
            results.append(result)

            if result.status == AgentStatus.FAILED:
                logger.warning(
                    "Agent chain stopped at %s: %s",
                    agent_id,
                    result.error,
                )
                break

            # Carry the run's messages into the next agent's history
            current_prompt = result.output or ""

        return results

    async def list_agents(self) -> list[dict[str, Any]]:
        """List all cached agents.

        Returns:
            List of agent metadata dictionaries
        """
        await self._ensure_initialized()

        return [
            {
                "agent_id": agent_id,
                "name": info["name"],
                "model": info["model"],
                "created_at": info["created_at"],
                "has_output_type": info["output_type"] is not None,
            }
            for agent_id, info in self._agents.items()
        ]

    async def cleanup(self) -> None:
        """Cleanup adapter resources."""
        await self.shutdown()

    async def shutdown(self) -> None:
        """Shutdown adapter and cleanup resources.

        Closes MCP servers and cached model clients with timeout protection
        and clears the agent cache.
        """
        async with self._init_lock:
            if self._broadcast_tasks:
                for task in list(self._broadcast_tasks):
                    task.cancel()
                await asyncio.gather(*self._broadcast_tasks, return_exceptions=True)
                self._broadcast_tasks.clear()
            await self._cleanup_mcp_servers()
            models = list(self._model_cache.values())
            self._model_cache.clear()
            for model in models:
                await _close_model(model)

            self._agents.clear()
            self._initialized = False
            await self._prune_overflow_store()

            logger.info("PydanticAIAdapter shut down")

    async def _cleanup_mcp_servers(self) -> None:
        """Cleanup MCP servers with timeout protection."""
        failed_servers = []

        for name, server in list(self._mcp_servers.items()):
            try:
                async with asyncio.timeout(MCP_SHUTDOWN_TIMEOUT):
                    if hasattr(server, "close"):
                        await server.close()
                    elif hasattr(server, "cleanup"):
                        await server.cleanup()
                logger.info("Closed MCP server: %s", name)
            except TimeoutError:
                logger.error("MCP server %s cleanup timed out", name)
                failed_servers.append(name)
            except _MCP_CLOSE_ERRORS as e:  # keep closing the rest
                logger.warning("Error closing MCP server %s: %s", name, e)
                failed_servers.append(name)

        if failed_servers:
            logger.warning("Servers with cleanup issues: %s", failed_servers)

        self._mcp_servers.clear()
        self._failed_mcp_servers.clear()

    # Private methods

    def _build_hooks(self) -> Any:
        """Build the lifecycle hooks every adapter agent carries."""
        from pydantic_ai.capabilities import Hooks

        return Hooks(
            prepare_model_request=self._prepare_model_request,
            prepare_tools=self._prepare_tools,
            before_tool_execute=self._before_tool_execute,
            tool_execute_error=self._on_tool_execute_error,
            event=self._on_run_event,
        )

    def _build_capabilities(self) -> list[Any]:
        """Build the pydantic-ai capabilities every adapter agent carries.

        ``RetryOnModelErrors`` retries only pydantic-ai's typed transient
        taxonomy (a 503 is retried, a 401 is not);
        ``RaiseContentFilterError`` turns a content-filtered response into a
        ``ContentFilterError``; the hooks enforce the component-prefix
        convention and record tool failures.
        """
        from pydantic_ai.capabilities import (
            Instrumentation,
            RaiseContentFilterError,
            RetryOnModelErrors,
        )

        return [
            Instrumentation(),
            RetryOnModelErrors(
                max_attempts=self.settings.retry_max_attempts,
                initial_delay=self.settings.retry_initial_delay,
            ),
            RaiseContentFilterError(),
            self._build_hooks(),
        ]

    async def _prepare_model_request(self, ctx: Any, request_context: Any) -> Any:
        """Inject the per-model ``reasoning_effort`` policy into ModelSettings.

        The policy's ``adaptive`` sentinel sends no effort at all; every other
        level becomes pydantic-ai's unified ``thinking`` setting, which maps to
        the provider's wire ``reasoning_effort``. An explicit setting already
        on the request wins over the policy.
        """
        model_name = _model_config_name(getattr(request_context, "model", None))
        if model_name is None:
            return request_context
        settings = request_context.model_settings or {}
        if "thinking" in settings or "openai_reasoning_effort" in settings:
            return request_context
        if self._reasoning_effort_policy is None:
            self._reasoning_effort_policy = await asyncio.to_thread(
                _load_reasoning_effort_policy
            )
        effort = self._reasoning_effort_for(model_name)
        if effort is None:
            return request_context
        return replace(request_context, model_settings={**settings, "thinking": effort})

    def _reasoning_effort_for(self, model_name: str) -> str | None:
        """Return the wire thinking effort for a model, or None for adaptive."""
        level = (self._reasoning_effort_policy or {}).get(model_name)
        if level is None or level == "adaptive":
            return None
        if level not in _THINKING_EFFORTS:
            logger.warning(
                "Unknown reasoning_effort level %r for model %s; skipping",
                level,
                model_name,
            )
            return None
        return level

    def _component_prefixes(self) -> tuple[str, ...]:
        """Return the normalised component prefixes of configured MCP servers."""
        if self._component_prefixes_cache is None:
            names = {c.name for c in self.settings.mcp_tools if c.enabled}
            names.update(self._mcp_servers)
            self._component_prefixes_cache = tuple(
                sorted({_component_prefix(n) for n in names if n})
            )
        return self._component_prefixes_cache

    def _warn_withheld_tool(self, key: str, message: str, *args: Any) -> None:
        """Log a withheld-tool warning once per adapter instance."""
        if key in self._withheld_warned:
            return
        self._withheld_warned.add(key)
        logger.warning(message, *args)

    async def _prepare_tools(self, ctx: Any, tool_defs: list[Any]) -> list[Any]:
        """Enforce the component-prefix convention on model-facing tools.

        A tool whose name does not carry its component prefix is withheld from
        the request and logged once. Output tools and structured-output tools
        pass through untouched. With no MCP component configured there is no
        convention to judge the list against, so it passes through unchanged.
        """
        prefixes = self._component_prefixes()
        if not prefixes:
            return tool_defs
        prepared: list[Any] = []
        for tool_def in tool_defs:
            name = getattr(tool_def, "name", "")
            if (
                getattr(tool_def, "kind", "function") == "output"
                or name == "final_result"
            ):
                prepared.append(tool_def)
                continue
            metadata = getattr(tool_def, "metadata", None) or {}
            component = metadata.get("component")
            prefix: str | None = None
            if isinstance(component, str):
                candidate = _component_prefix(component)
                if candidate not in prefixes:
                    self._warn_withheld_tool(
                        f"component:{name}:{component}",
                        "Withholding tool %r: component %r is not a configured prefix",
                        name,
                        component,
                    )
                    continue
                prefix = candidate
            if prefix is None:
                prefix = next((p for p in prefixes if name.startswith(f"{p}_")), None)
            if prefix is None or not name.startswith(f"{prefix}_"):
                self._warn_withheld_tool(
                    f"prefix:{name}",
                    "Withholding tool %r: name lacks a configured component prefix",
                    name,
                )
                continue
            prepared.append(tool_def)
        return prepared

    async def _before_tool_execute(
        self, ctx: Any, *, call: Any, tool_def: Any, args: Any
    ) -> Any:
        """Record the call start so a later failure can carry its duration."""
        call_id = getattr(call, "tool_call_id", None)
        if isinstance(call_id, str):
            if len(self._tool_started_at) >= 256:
                self._tool_started_at.clear()
            self._tool_started_at[call_id] = time.monotonic()
        return args

    async def _on_tool_execute_error(
        self,
        ctx: Any,
        *,
        call: Any,
        tool_def: Any,
        args: Any,
        error: Exception,
    ) -> Any:
        """Record a tool failure in the DLQ, then propagate the error.

        Returning a value here would suppress the error and use it as the
        tool result; the failure is routed to the DLQ and re-raised instead.
        """
        call_id = getattr(call, "tool_call_id", None)
        started = (
            self._tool_started_at.pop(call_id, None)
            if isinstance(call_id, str)
            else None
        )
        await self._record_tool_failure(
            ctx=ctx,
            call=call,
            tool_def=tool_def,
            args=args,
            error=error,
            started=started,
        )
        raise error

    async def _record_tool_failure(
        self,
        *,
        ctx: Any,
        call: Any,
        tool_def: Any,
        args: Any,
        error: Exception,
        started: float | None,
    ) -> None:
        """Best-effort enqueue of a ``FailedTask`` for a failed tool call."""
        dlq = self._dead_letter_queue
        tool_name = getattr(tool_def, "name", None) or getattr(
            call, "tool_name", "unknown"
        )
        call_id = getattr(call, "tool_call_id", None) or "unknown"
        run_id = getattr(ctx, "run_id", None)
        if dlq is None:
            logger.warning("Tool %s failed: %s", tool_name, error)
            return
        from mahavishnu.core.dead_letter_queue import RetryPolicy

        safe_args = _json_safe(args)
        metadata: dict[str, Any] = {
            "tool_name": tool_name,
            "tool_call_id": call_id,
            "agent_run_id": run_id,
            "tool_args": safe_args,
        }
        if started is not None:
            metadata["duration_ms"] = int((time.monotonic() - started) * 1000)
        task = {
            "type": "pydantic_ai_tool_failure",
            "tool_name": tool_name,
            "args": safe_args,
            "agent_run_id": run_id,
        }
        try:
            await dlq.enqueue(
                task_id=f"pydantic_ai:tool:{run_id or 'run'}:{call_id}",
                task=task,
                repos=[],
                error=str(error),
                retry_policy=RetryPolicy.NEVER,
                max_retries=0,
                metadata=metadata,
                error_category="tool_execution",
                adapter="pydantic_ai",
            )
        except Exception:
            logger.exception("Failed to enqueue tool failure for %s", tool_name)

    async def _on_run_event(self, ctx: Any, event: Any) -> None:
        """Bridge pydantic-ai stream events into the pool broadcaster."""
        broadcaster = self._event_broadcaster
        if broadcaster is None or getattr(broadcaster, "server", _UNSET) is None:
            return
        kind = getattr(event, "event_kind", None)
        if kind not in ("function_tool_call", "function_tool_result"):
            return
        part = getattr(event, "part", None)
        if part is None:
            return
        run_id = getattr(ctx, "run_id", None)
        worker_id = str(run_id) if run_id else _POOL_BROADCAST_ID
        payload: dict[str, Any] = {
            "tool_name": getattr(part, "tool_name", None),
            "tool_call_id": getattr(part, "tool_call_id", None),
            "run_id": run_id,
        }
        if kind == "function_tool_call":
            payload["args"] = _bounded_broadcast_value(getattr(part, "args", None))
        else:
            payload["content"] = _bounded_broadcast_value(
                getattr(part, "content", None)
            )
        task = asyncio.create_task(
            self._broadcast_run_event(broadcaster, kind, worker_id, payload)
        )
        self._broadcast_tasks.add(task)
        task.add_done_callback(self._broadcast_tasks.discard)

    async def _broadcast_run_event(
        self,
        broadcaster: Any,
        kind: str,
        worker_id: str,
        payload: dict[str, Any],
    ) -> None:
        """Send one bridged run event without blocking the agent run."""
        try:
            if kind == "function_tool_call":
                await broadcaster.broadcast_task_assigned(
                    _POOL_BROADCAST_ID, worker_id, payload
                )
            else:
                await broadcaster.broadcast_task_completed(
                    _POOL_BROADCAST_ID, worker_id, payload
                )
        except Exception:
            logger.exception("Failed to broadcast pydantic-ai run event %s", kind)

    def _wrap_component_toolset(self, name: str, toolset: Any) -> Any:
        """Wrap a client-side MCP toolset in the component-prefix convention."""
        from pydantic_ai.toolsets import PrefixedToolset, SetMetadataToolset

        component = _component_prefix(name)
        return SetMetadataToolset(
            PrefixedToolset(toolset, prefix=component),
            metadata={"component": component},
        )

    async def _initialize_mcp_servers(self) -> None:
        """Initialize configured MCP tool servers."""
        if not self.settings.mcp_tools:
            return

        from fastmcp.client.transports import StdioTransport
        from pydantic_ai.mcp import MCPToolset

        for tool_config in self.settings.mcp_tools:
            if not tool_config.enabled:
                continue

            try:
                server = self._wrap_component_toolset(
                    tool_config.name,
                    MCPToolset(
                        StdioTransport(
                            command=tool_config.command,
                            args=tool_config.args,
                            env=tool_config.env if tool_config.env else None,
                        ),
                    ),
                )

                self._mcp_servers[tool_config.name] = server
                logger.info("Initialized MCP server: %s", tool_config.name)

            except _MCP_INIT_ERRORS as e:  # record failure, continue
                logger.warning(
                    "Failed to initialize MCP server %s: %s",
                    tool_config.name,
                    self._sanitize_error_message(e),
                )
                self._failed_mcp_servers.append(tool_config.name)

    async def _validate_model_config(self, config: ModelConfig) -> bool:
        """Validate model configuration.

        Args:
            config: Model configuration to validate

        Returns:
            True if valid

        Raises:
            AdapterInitializationError: If configuration is invalid
        """
        # Check for required API keys based on provider
        if config.provider in ("openai", "anthropic", "google", "minimax"):
            import os

            key_env = f"{config.provider.upper()}_API_KEY"
            if not config.api_key and not os.getenv(key_env):
                logger.warning(
                    f"Provider '{config.provider}' is not authenticated. Set the '{key_env}' variable to enable it."
                )

        return True

    def _override_model(self, override_value: str) -> ModelConfig:
        """Parse a task model override (``provider:model`` or a bare model name)."""
        provider, separator, model_name = override_value.partition(":")
        if separator and model_name:
            return ModelConfig(provider=provider, model_name=model_name)
        default_provider = (
            self.settings.primary_model.provider
            if self.settings.primary_model
            else "openai"
        )
        return ModelConfig(provider=default_provider, model_name=override_value)

    def _model_chain_for_task(self, task: dict[str, Any]) -> list[ModelConfig]:
        """Build the model chain for a task; a task override replaces the configured chain."""
        models: list[ModelConfig] = []
        model_override = task.get("model")
        if isinstance(model_override, str) and model_override.strip():
            models.append(self._override_model(model_override.strip()))
        else:
            if self.settings.primary_model:
                models.append(self.settings.primary_model)

            if self.settings.fallback_strategy != FallbackStrategy.DISABLED:
                models.extend(self.settings.fallback_models)

        if not models:
            raise PydanticAIAdapterError(
                "No models configured",
                code=ErrorCode.CONFIGURATION_ERROR,
            )
        return models

    def _tools_for_names(self, tool_names: Any) -> list[Any]:
        """Resolve a task's tool names against the configured MCP servers."""
        return [
            self._mcp_servers[name] for name in tool_names if name in self._mcp_servers
        ]

    @staticmethod
    def _run_timeout_seconds(timeout_seconds: Any) -> float | None:
        """Return a positive numeric timeout in seconds, or None."""
        if isinstance(timeout_seconds, (int, float)) and timeout_seconds > 0:
            return float(timeout_seconds)
        return None

    @staticmethod
    def _prompt_with_repos(prompt: str, repos: list[str]) -> str:
        """Append the working-directory context to a prompt when repos are named."""
        if not repos:
            return prompt
        repo_context = f"\n\nWorking directories: {', '.join(repos)}"
        return f"{prompt}{repo_context}"

    @staticmethod
    def _output_parts(output: Any) -> tuple[str, dict[str, Any] | None]:
        """Return task output as text, plus a structured dump for a BaseModel output."""
        if isinstance(output, BaseModel):
            return str(output), output.model_dump()
        return str(output), None

    async def _execute_with_fallback(
        self,
        execution_id: str,
        task: dict[str, Any],
        repos: list[str],
    ) -> AgentResult:
        """Execute task with fallback model support.

        Args:
            execution_id: Execution identifier
            task: Task specification
            repos: Repository paths

        Returns:
            AgentResult from execution

        Raises:
            PydanticAIAdapterError: If no models configured
        """
        from pydantic_ai import Agent

        # Build model list based on fallback strategy; an explicit task model
        # override replaces the configured chain.
        models = self._model_chain_for_task(task)

        # Get task configuration
        prompt = task.get("prompt", "")
        system_prompt = task.get("system_prompt")
        output_type = task.get("output_type") or self.output_type or str
        run_timeout = self._run_timeout_seconds(task.get("timeout_seconds"))

        # Build tool list
        tools = self._tools_for_names(task.get("tools", []))

        system_prompt_arg: Any = (
            [system_prompt] if isinstance(system_prompt, str) else system_prompt or []
        )
        last_error: Exception | None = None

        for i, model_config in enumerate(models):
            try:
                model_obj = self._get_model(model_config)
                agent = Agent(
                    model=model_obj,
                    system_prompt=system_prompt_arg,
                    output_type=output_type,
                    toolsets=cast("Any", tools) if tools else None,
                    capabilities=[
                        *self._build_capabilities(),
                        *self._context_trimming_capabilities(model_obj),
                    ],
                )

                result = await agent.run(
                    self._prompt_with_repos(prompt, repos),
                    model_settings=_model_settings(model_config),
                    usage_limits=_usage_limits(self.settings),
                    timeout=run_timeout,
                )

                # Extract output
                output_str, structured_output = self._output_parts(result.output)

                return AgentResult(
                    execution_id=execution_id,
                    status=AgentStatus.COMPLETED,
                    output=output_str,
                    structured_output=structured_output,
                    model_used=model_config.safe_string(),
                    fallback_triggered=i > 0,
                    tokens_used=_total_tokens(result),
                )

            except _adapter_errors() as e:  # fall back only on a transient failure
                last_error = e
                logger.warning(
                    "Model %s failed: %s",
                    model_config.safe_string(),
                    self._sanitize_error_message(e),
                )

                # A non-transient failure (e.g. a 401) is neither retried nor
                # moved to a fallback model; only TRANSIENT_MODEL_ERRORS are.
                if _is_transient_model_error(e) and i < len(models) - 1:
                    continue
                break

        # All models failed
        error_msg = (
            self._sanitize_error_message(last_error) if last_error else "Unknown error"
        )
        return AgentResult(
            execution_id=execution_id,
            status=AgentStatus.FAILED,
            model_used=models[0].safe_string() if models else "unknown",
            error=error_msg,
        )


__all__ = [
    "AgentResult",
    "AgentStatus",
    "ContextTrimmingSettings",
    "FallbackStrategy",
    "MCPToolConfig",
    "ModelConfig",
    "PydanticAIAdapter",
    "PydanticAIAdapterError",
    "PydanticAISettings",
]
