"""Shared task routing logic for workers.

Task classification + per-provider model routing shared by CloudWorker.

Task routing works in two layers:
1. classify_task() - regex-based prompt classification into TaskCategory
2. Model routing - maps TaskCategory to the best model for the provider

Each provider (MiniMax, llama_server, etc.) has its own model routing config.
"""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field
from enum import StrEnum
from functools import lru_cache
import logging
import os
from pathlib import Path
import re
import time
from typing import Any, Final, cast

import yaml

logger = logging.getLogger(__name__)


@dataclass
class RateLimitConfig:
    """Sliding-window rate limit for a single key (model or user).

    Scope: single-process, advisory-only. Not consistent across pool replicas.
    """

    limit: int
    window_seconds: float = 60.0


@dataclass
class _SlidingWindow:
    """Internal per-key state for a sliding window rate limiter."""

    timestamps: deque[float] = field(default_factory=deque)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class RateLimiter:
    """Async sliding-window rate limiter keyed by (model, user).

    Single-process, advisory-only — not consistent across pool replicas.
    """

    def __init__(self, config: RateLimitConfig) -> None:
        self._config = config
        self._windows: dict[str, _SlidingWindow] = {}

    def _window_for(self, key: str) -> _SlidingWindow:
        if key not in self._windows:
            self._windows[key] = _SlidingWindow()
        return self._windows[key]

    async def check_and_record(self, model: str, user: str | None = None) -> bool:
        """Return True if the request is allowed; False if rate-limited.

        Also records the request timestamp on success.
        """
        key = f"{model}:{user or '*'}"
        window = self._window_for(key)
        now = time.monotonic()
        cutoff = now - self._config.window_seconds

        async with window.lock:
            while window.timestamps and window.timestamps[0] < cutoff:
                window.timestamps.popleft()
            if len(window.timestamps) >= self._config.limit:
                return False
            window.timestamps.append(now)
            return True


# Module-level rate limiter; None until configured via configure_rate_limiter().
_rate_limiter: RateLimiter | None = None


def configure_rate_limiter(config: RateLimitConfig) -> None:
    """Install a module-level rate limiter (replaces any existing instance)."""
    global _rate_limiter
    _rate_limiter = RateLimiter(config)


def get_rate_limiter() -> RateLimiter | None:
    """Return the module-level rate limiter, or None if not configured."""
    return _rate_limiter


class TaskCategory(StrEnum):
    """Categories for task classification."""

    CODE_GENERATION = "code_generation"
    CODE_REVIEW = "code_review"
    DEBUGGING = "debugging"
    REFACTORING = "refactoring"
    DOCUMENTATION = "documentation"
    TESTING = "testing"
    REASONING = "reasoning"
    CREATIVE = "creative"
    ANALYSIS = "analysis"
    VISION = "vision"
    EMBEDDING = "embedding"
    GENERAL = "general"
    SWARM = "swarm"
    QUICK = "quick"
    ML_INFERENCE = "ml_inference"  # GPU-required ML inference (routes to RunPod)
    AGENT_LOOP = "agent_loop"


# Task classification patterns - keywords and patterns for each category
TASK_PATTERNS: dict[TaskCategory, list[str]] = {
    TaskCategory.CODE_GENERATION: [
        r"\b(write|create|implement|build|generate|code|function|class|module)\b",
        r"\b(add|new|feature|component)\b.*\b(code|function|class)\b",
        r"\bprogram\b",
        r"\bapi\b.*\bendpoint\b",
        r"\bscript\b",
    ],
    TaskCategory.CODE_REVIEW: [
        r"\b(review|check|audit|inspect|examine)\b.*\b(code|implementation)\b",
        r"\bcode\s*review\b",
        r"\bpull\s*request\b",
        r"\bpr\b.*\breview\b",
    ],
    TaskCategory.DEBUGGING: [
        r"\b(debug|fix|solve|resolve|troubleshoot|diagnose)\b",
        r"\b(error|bug|issue|problem|exception|crash)\b",
        r"\bnot\s*working\b",
        r"\bfailing\b",
        r"\btraceback\b",
        r"\bstack\s*trace\b",
    ],
    TaskCategory.REFACTORING: [
        r"\b(refactor|restructure|reorganize|clean\s*up|improve)\b",
        r"\boptimize\b.*\b(code|performance)\b",
        r"\bsimplify\b",
        r"\bremove\s*duplicate\b",
    ],
    TaskCategory.DOCUMENTATION: [
        r"\b(document|docs|readme|comment|explain|describe)\b",
        r"\bdocstring\b",
        r"\btype\s*hint\b",
        r"\bannotation\b",
        r"\buser\s*guide\b",
        r"\bapi\s*documentation\b",
    ],
    TaskCategory.TESTING: [
        r"\b(test|spec|unit\s*test|integration\s*test|pytest|unittest)\b",
        r"\bcoverage\b",
        r"\bmock\b",
        r"\bfixture\b",
        r"\bassert\b",
    ],
    TaskCategory.REASONING: [
        r"\b(why|explain|reason|compare|contrast|analyze)\b",
        r"\bhow\s*does\b",
        r"\bwhat\s*is\s*the\s*difference\b",
        r"\bpros\s*and\s*cons\b",
        r"\btrade\s*off\b",
        r"\barchitecture\b.*\bdecision\b",
    ],
    TaskCategory.CREATIVE: [
        r"\b(creative|brainstorm|design|imagine|suggest|ideate)\b",
        r"\bidea\b",
        r"\bnovel\b",
        r"\binnovative\b",
        r"\bprototype\b",
    ],
    TaskCategory.ANALYSIS: [
        r"\b(analyze|assess|evaluate|examine|investigate)\b",
        r"\bmetrics?\b",
        r"\bstatistics?\b",
        r"\bperformance\b.*\banalysis\b",
        r"\bdata\b.*\banalysis\b",
    ],
    TaskCategory.VISION: [
        r"\b(image|picture|photo|screenshot|visual|see|look)\b",
        r"\bdescribe\b.*\bimage\b",
        r"\bocr\b",
        r"\bwhat\b.*\bthis\b.*\bimage\b",
    ],
    TaskCategory.EMBEDDING: [
        r"\b(embed|embedding|vector|similarity)\b",
        r"\bsemantic\s*search\b",
        r"\bvectorize\b",
    ],
    TaskCategory.ML_INFERENCE: [
        r"\b(inference|infer|predict|classify|detect)\b",
        r"\b(model|checkpoint|weights)\b.*\b(run|load|serve)\b",
        r"\bml\s*inference\b",
        r"\bgpu\b.*\btask\b",
    ],
    TaskCategory.AGENT_LOOP: [
        r"\b(agent\s*loop|agentic|autonomous\s*workflow)\b",
        r"\b(multi[-\s]?step\s*(agent|workflow|task))\b",
        r"\bdurable\b.*\b(workflow|task|loop)\b",
        r"\bhatchet\b",
        r"\bwait\s*for\s*approval\b",
        r"\bhuman[-\s]in[-\s]the[-\s]loop\b",
    ],
    TaskCategory.SWARM: [
        r"\b(swarm|parallel|batch|bulk|scale)\b",
        r"\bmultiple\s*(tasks|workers|agents)\b",
    ],
    TaskCategory.QUICK: [
        r"\b(quick|fast|simple|brief|short|summarize)\b",
    ],
}


# Default model routing for llama-server (Qwen3 8B — single model, all categories)
DEFAULT_LLAMA_SERVER_ROUTING: dict[TaskCategory, str] = dict.fromkeys(
    TaskCategory, "qwen3-8b-q4_k_m"
)

# Default model routing for MiniMax cloud provider
# Kept in sync with settings/models.yaml `minimax.task_routing`.
# Latency-sensitive categories (SWARM, QUICK, AGENT_LOOP, CREATIVE, GENERAL)
# route to MiniMax-M3.1-Flash — a fast preview model added 2026-10-19
# (verified available on the MiniMax API; advertised as 1M context +
# multimodal input). The remaining categories stay on MiniMax-M4, the deep
# production model (shipped 2026-12-03; 1M context, multimodal, tool
# calling, always-on reasoning with a live reasoning_effort dial).
# MiniMax highspeed does not exist (verified 2026-09-16, error 2013);
# do not reintroduce that name. M2.7 / M2.7-highspeed are retired
# (MiniMax closes them to new users 2026-10-19 and retires them
# 2026-11-18), so the fallback chain is M4 / M3 / M3.1-Flash with the local
# llama_server provider as the last resort.
DEFAULT_MINIMAX_ROUTING: dict[TaskCategory, str] = {
    TaskCategory.CODE_GENERATION: "MiniMax-M4",
    TaskCategory.CODE_REVIEW: "MiniMax-M4",
    TaskCategory.DEBUGGING: "MiniMax-M4",
    TaskCategory.REFACTORING: "MiniMax-M4",
    TaskCategory.DOCUMENTATION: "MiniMax-M4",
    TaskCategory.TESTING: "MiniMax-M4",
    TaskCategory.REASONING: "MiniMax-M4",
    TaskCategory.ANALYSIS: "MiniMax-M4",
    TaskCategory.VISION: "MiniMax-M4",
    TaskCategory.EMBEDDING: "MiniMax-M4",
    TaskCategory.ML_INFERENCE: "MiniMax-M4",
    TaskCategory.SWARM: "MiniMax-M3.1-Flash",
    TaskCategory.QUICK: "MiniMax-M3.1-Flash",
    TaskCategory.AGENT_LOOP: "MiniMax-M3.1-Flash",
    TaskCategory.CREATIVE: "MiniMax-M3.1-Flash",
    TaskCategory.GENERAL: "MiniMax-M3.1-Flash",
}


# Default model routing for RunPod Public Endpoints (cloud, REST substrate).
# Public endpoints host a *single* model each (``moonshot-kimi`` is the
# Kimi family, ``granite-4-0-h-small`` is Granite 4 H Small) — the routing
# layer can't change the model on the endpoint side, so the placeholder
# ``"endpoint-default"`` is treated as "use whatever the endpoint
# serves" by the FallbackChain. This is the built-in fallback;
# ``settings/models.yaml::runpod_public.task_routing`` is authoritative
# when present.
DEFAULT_RUNPOD_PUBLIC_ROUTING: dict[TaskCategory, str] = dict.fromkeys(
    TaskCategory, "endpoint-default"
)

#: Model id the cloud worker falls back to when a task category has no
#: routing entry. Mirrors ``CloudWorkerConfig.model`` so the resolver and
#: the worker agree on the same default.
DEFAULT_WORKER_MODEL: Final[str] = "MiniMax-M4"

#: Environment variable that overrides the operator routing config path.
MODELS_CONFIG_PATH_ENV: Final[str] = "MAHAVISHNU_MODELS_PATH"

#: Default operator routing config, beside the installed package.
#:
#: ``settings/models.yaml`` is the operator's source of truth for
#: task-to-model routing whenever the file is present. The
#: ``DEFAULT_*_ROUTING`` tables above are the built-in fallback: they serve
#: deployments that do not ship the file (a wheel install) and they fill
#: in any category the operator config omits.
#:
#: Exactly one copy of the operator config exists. It is deliberately not
#: shipped in the wheel -- a packaged copy would be a second file free to
#: drift from the repo one, which is the failure this design removes.
#:
#: req: REQ-YAML-006, REQ-YAML-008
MODELS_CONFIG_PATH: Final[Path] = (
    Path(__file__).resolve().parent.parent.parent / "settings" / "models.yaml"
)


def _resolve_models_config_path() -> Path | None:
    """Locate the operator routing config, or ``None`` when there is none.

    ``MAHAVISHNU_MODELS_PATH`` wins when set. Otherwise the repo-relative
    ``settings/models.yaml`` is used. ``None`` means "no operator config",
    which is a supported deployment -- the built-in tables serve unchanged.

    req: REQ-YAML-004
    """
    override = os.environ.get(MODELS_CONFIG_PATH_ENV)
    if override:
        candidate = Path(override).expanduser()
        if candidate.is_file():
            return candidate
        logger.warning(
            "%s=%s does not name a readable file; using built-in model routing",
            MODELS_CONFIG_PATH_ENV,
            candidate,
        )
        return None
    if MODELS_CONFIG_PATH.is_file():
        return MODELS_CONFIG_PATH
    logger.debug(
        "No operator model routing config at %s; using built-in tables",
        MODELS_CONFIG_PATH,
    )
    return None


def _task_category_for_key(key: str) -> TaskCategory | None:
    """Map an operator config key onto a :class:`TaskCategory`.

    The operator config uses enum *names* (``CODE_GENERATION``) while the
    enum's *values* are lowercase (``code_generation``); both spellings are
    accepted so an operator can write either. Operator meta-keys such as
    ``FALLBACK`` name no category and return ``None``.
    """
    candidate = key.strip()
    try:
        return TaskCategory[candidate.upper()]
    except KeyError:
        pass
    try:
        return TaskCategory(candidate.lower())
    except ValueError:
        return None


def _config_stamp(path: Path | None) -> tuple[int, int] | None:
    """Return a cheap change-detector for the operator config.

    ``(st_mtime_ns, st_size)`` changes whenever the operator edits the
    file. It is what lets an edit take effect on the next dispatch without
    a restart, without re-parsing the YAML on every call.
    """
    if path is None:
        return None
    try:
        stat_result = path.stat()
    except OSError:
        return None
    return (stat_result.st_mtime_ns, stat_result.st_size)


@lru_cache(maxsize=4)
def _operator_config_for(
    path_str: str | None,
    stamp: tuple[int, int] | None,
) -> dict[str, Any]:
    """Read and parse the operator config. Cached per (path, change-detector).

    The cache key carries the change-detector, so editing the file
    produces a new entry and the next call re-parses. ``path_str`` is
    ``None`` when there is no operator config at all.

    The raw mapping is cached rather than the derived tables so that the
    routing tables and the thinking-depth policy are read from a single
    parse of a single file.

    req: REQ-YAML-003
    """
    if path_str is None:
        return {}
    path = Path(path_str)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        logger.warning("Could not read model routing config %s: %s", path, exc)
        return {}
    if not isinstance(data, dict):
        logger.warning("Model routing config %s is not a mapping", path)
        return {}
    return cast("dict[str, Any]", data)


@lru_cache(maxsize=4)
def _operator_routing_for(
    path_str: str | None,
    stamp: tuple[int, int] | None,
) -> dict[str, dict[TaskCategory, str]]:
    """Derive the per-provider routing tables from the operator config.

    Cached per (path, change-detector), so an operator who edits
    ``settings/models.yaml`` sees the change on the next dispatch without
    restarting the process, and a malformed entry is reported once per
    config version rather than once per dispatch.

    req: REQ-YAML-003
    """
    data = _operator_config_for(path_str, stamp)
    if not data:
        return {}
    path = Path(path_str) if path_str else None
    tables: dict[str, dict[TaskCategory, str]] = {}
    for provider, block in data.items():
        if not isinstance(block, dict):
            continue
        routing = cast("dict[str, Any]", block).get("task_routing")
        if not isinstance(routing, dict):
            continue
        table: dict[TaskCategory, str] = {}
        for key, model in cast("dict[str, Any]", routing).items():
            category = _task_category_for_key(str(key))
            if category is None:
                continue
            if not isinstance(model, str) or not model:
                logger.warning(
                    "Model routing config %s: provider %r category %r has an empty "
                    "or non-string model id; ignoring that entry",
                    path,
                    provider,
                    key,
                )
                continue
            table[category] = model
        if table:
            tables[provider] = table
    logger.info("Model routing: loaded %d provider table(s) from %s", len(tables), path)
    return tables


@lru_cache(maxsize=4)
def _operator_reasoning_effort_for(
    path_str: str | None,
    stamp: tuple[int, int] | None,
) -> dict[str, dict[str, str]]:
    """Derive the per-provider thinking-depth policies from the operator config.

    Each provider block may carry a ``reasoning_effort`` mapping of
    *resolved model id* to effort level. The levels themselves are not
    interpreted here: oneiric's ``ProviderConfig`` owns the permitted
    vocabulary and rejects anything outside it, so an invalid level
    fails loudly at chain-build time instead of being silently dropped
    here (a dropped entry would put ``MiniMax-M3.1-Flash`` back on its
    ``max`` provider default -- the slowest and most expensive tier --
    with only a log line to say so).

    A malformed *shape* (the block is not a mapping, a value is not a
    string) is warned about and ignored: there is no safe built-in
    fallback for a thinking-depth policy, so the operator is told rather
    than the worker being taken down for a YAML typo.

    Cached per (path, change-detector), like the routing tables.
    """
    data = _operator_config_for(path_str, stamp)
    if not data:
        return {}
    path = Path(path_str) if path_str else None
    policies: dict[str, dict[str, str]] = {}
    for provider, block in data.items():
        if not isinstance(block, dict):
            continue
        effort_map = cast("dict[str, Any]", block).get("reasoning_effort")
        if effort_map is None:
            continue
        if not isinstance(effort_map, dict):
            logger.warning(
                "Model routing config %s: provider %r reasoning_effort is not a "
                "mapping; ignoring that policy",
                path,
                provider,
            )
            continue
        policy: dict[str, str] = {}
        for model, effort in cast("dict[str, Any]", effort_map).items():
            if not isinstance(effort, str) or not effort:
                logger.warning(
                    "Model routing config %s: provider %r reasoning_effort entry %r "
                    "has an empty or non-string level; ignoring that entry",
                    path,
                    provider,
                    model,
                )
                continue
            policy[str(model)] = effort
        if policy:
            policies[provider] = policy
    return policies


def _operator_routing() -> dict[str, dict[TaskCategory, str]]:
    """Read the operator routing config into per-provider tables.

    The parse is cached per (path, change-detector), so an operator who
    edits ``settings/models.yaml`` sees the change on the next dispatch
    without restarting the process.
    """
    path = _resolve_models_config_path()
    return _operator_routing_for(str(path) if path else None, _config_stamp(path))


def _operator_reasoning_effort() -> dict[str, dict[str, str]]:
    """Read the operator thinking-depth policies into per-provider maps."""
    path = _resolve_models_config_path()
    return _operator_reasoning_effort_for(
        str(path) if path else None, _config_stamp(path)
    )


def _effective_routing(
    provider: str,
    builtin: dict[TaskCategory, str],
) -> dict[TaskCategory, str]:
    """Overlay the operator config on the built-in routing table.

    The operator config wins per category; a category the operator omits
    keeps its built-in route, so an incomplete config never silently drops
    routing.

    req: REQ-YAML-001, REQ-YAML-002
    """
    operator = _operator_routing().get(provider)
    if not operator:
        return dict(builtin)
    merged = dict(builtin)
    merged.update(operator)
    return merged


def resolve_minimax_routing() -> dict[TaskCategory, str]:
    """Effective MiniMax routing: operator config over the built-in table."""
    return _effective_routing("minimax", DEFAULT_MINIMAX_ROUTING)


def resolve_llama_server_routing() -> dict[TaskCategory, str]:
    """Effective llama-server routing: operator config over the built-in table."""
    return _effective_routing("llama_server", DEFAULT_LLAMA_SERVER_ROUTING)


def resolve_runpod_public_routing() -> dict[TaskCategory, str]:
    """Effective RunPod Public routing: operator config over the built-in table."""
    return _effective_routing("runpod_public", DEFAULT_RUNPOD_PUBLIC_ROUTING)


def resolve_provider_setting(provider: str, key: str) -> str | None:
    """Read one string setting from a provider block in the operator config."""
    path = _resolve_models_config_path()
    data = _operator_config_for(str(path) if path else None, _config_stamp(path))
    block = data.get(provider)
    if not isinstance(block, dict):
        return None
    value = cast("dict[str, Any]", block).get(key)
    if isinstance(value, str) and value:
        return value
    return None


def resolve_minimax_reasoning_effort() -> dict[str, str]:
    """The MiniMax thinking-depth policy: resolved model id to effort level.

    Sourced from ``minimax.reasoning_effort`` in the operator config
    (``settings/models.yaml``). An absent policy returns an empty map,
    which oneiric reads as "this provider has no thinking-depth policy" --
    not as a misconfiguration, so no warning is logged for it.

    There is deliberately no built-in default: the thinking depth of a
    model is an operator decision, and the provider defaults differ
    between models (``MiniMax-M3.1-Flash`` defaults to ``max``).
    """
    return dict(_operator_reasoning_effort().get("minimax", {}))


def _reset_routing_cache() -> None:
    """Drop the parsed operator config.

    The config re-parses itself when the file changes; this exists so the
    test suite can start from a deterministic cache.
    """
    _operator_config_for.cache_clear()
    _operator_routing_for.cache_clear()
    _operator_reasoning_effort_for.cache_clear()


def routing_to_task_map(routing: dict[TaskCategory, str]) -> dict[str, str]:
    """Convert a TaskCategory→model dict to the string-keyed format FallbackChain expects."""
    return {cat.value: model for cat, model in routing.items()}


@dataclass(frozen=True)
class TaskClassification:
    """Task category with the match score and margin behind it."""

    category: TaskCategory
    top_score: int
    margin: int


def classify_task_scored(
    prompt: str, context: dict[str, Any] | None = None
) -> TaskClassification:
    """Classify a task and expose the score margin behind the category."""
    if not prompt:
        return TaskClassification(TaskCategory.GENERAL, 0, 0)

    prompt_lower = prompt.lower()

    # Check for vision tasks first (usually have image context)
    if context:
        if context.get("has_image") or context.get("file_type", "").startswith(
            "image/"
        ):
            return TaskClassification(TaskCategory.VISION, 1, 1)
        if context.get("embedding") or context.get("vector"):
            return TaskClassification(TaskCategory.EMBEDDING, 1, 1)

    # Score each category based on pattern matches
    scores: dict[TaskCategory, int] = dict.fromkeys(TaskCategory, 0)

    for category, patterns in TASK_PATTERNS.items():
        for pattern in patterns:
            if re.search(pattern, prompt_lower):
                scores[category] += 1

    # Find the category with the highest score
    max_score = max(scores.values())
    if max_score == 0:
        return TaskClassification(TaskCategory.GENERAL, 0, 0)

    # Return the first category in TaskCategory declaration order with the highest score.
    # Tie-breaking is intentional: enum declaration order defines routing priority.
    # On ties, categories declared earlier (e.g. CODE_GENERATION) beat later ones
    # (e.g. QUICK, GENERAL). Add pattern specificity to avoid unwanted ties.
    for category, score in scores.items():
        if score == max_score:
            runner_up = max(
                (
                    other_score
                    for other_category, other_score in scores.items()
                    if other_category is not category
                ),
                default=0,
            )
            return TaskClassification(category, max_score, max_score - runner_up)

    return TaskClassification(TaskCategory.GENERAL, 0, 0)


def classify_task(prompt: str, context: dict[str, Any] | None = None) -> TaskCategory:
    """Classify a task based on prompt content."""
    return classify_task_scored(prompt, context).category


def get_model_for_task(
    prompt: str,
    model_routing: dict[TaskCategory, str],
    default_model: str,
    context: dict[str, Any] | None = None,
) -> tuple[str, TaskCategory]:
    """Select the best model for a given task using provider-specific routing.

    Args:
        prompt: The task prompt
        model_routing: Provider-specific category-to-model mapping
        default_model: Fallback model when no routing match
        context: Optional additional context

    Returns:
        Tuple of (model_name, task_category)
    """
    category = classify_task(prompt, context)
    model = model_routing.get(category, default_model)
    logger.debug("Task classified as %s, using model %s", category.value, model)
    return model, category


def _configured_model_ids(config_path: Path) -> set[str] | None:
    """Return every model id named by a ``task_routing`` block.

    Args:
        config_path: The routing configuration file to read.

    Returns:
        The set of configured model ids, or ``None`` when the file could
        not be read or parsed. "Unknown" is not the same as "not
        configured", so a read failure must not be reported as drift.
    """
    try:
        data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        logger.warning("Could not read model routing config %s: %s", config_path, exc)
        return None
    if data is None:
        return set()
    if not isinstance(data, dict):
        logger.warning("Model routing config %s is not a mapping", config_path)
        return None
    providers = cast("dict[str, Any]", data)
    model_ids: set[str] = set()
    for provider in providers.values():
        if not isinstance(provider, dict):
            continue
        routing = cast("dict[str, Any]", provider).get("task_routing")
        if not isinstance(routing, dict):
            continue
        model_ids.update(
            str(model) for model in cast("dict[str, str]", routing).values()
        )
    return model_ids


def resolve_model_id(
    category: TaskCategory,
    config_path: Path | None = None,
) -> str:
    """Return the model id the worker should use for a task category.

    The worker routes on the *effective* MiniMax routing table -- the
    operator's ``settings/models.yaml`` when that file is present, the
    built-in ``DEFAULT_MINIMAX_ROUTING`` otherwise. The cloud worker's own
    lookup (``CloudWorkerConfig.get_model_for_category``) resolves the same
    table unless a caller overrides ``model_routing``. The resolved id is
    cross-checked against the model ids some provider block names: a model
    id no provider names cannot be served, so the mismatch is logged as a
    warning -- the routing decision itself still stands.

    Args:
        category: The classified task category.
        config_path: Override for the routing configuration file. Defaults
            to the operator config beside the installed package.

    Returns:
        The model id the worker should use for ``category``.
    """
    model = resolve_minimax_routing().get(category, DEFAULT_WORKER_MODEL)
    path = config_path if config_path is not None else _resolve_models_config_path()
    if path is None:
        return model
    configured = _configured_model_ids(path)
    if configured is not None and model not in configured:
        logger.warning(
            "Model %r for task category %s is not present in the routing configured in %s",
            model,
            category.value,
            path,
        )
    return model


def gateway_openai_base_url(resolved: str) -> str:
    """The gateway base URL for an OpenAI-compatible client.

    The oneiric Bifrost router hands back the gateway's OpenAI-compatible
    root, and OpenAI-compatible clients expect that root to end in
    ``/v1`` (``https://api.openai.com/v1``).

    The suffix is applied *idempotently*. The router's own default is
    ``http://127.0.0.1:8471/v1`` (oneiric cd59122, 2026-10-19), but it
    used to be the bare gateway root, and an operator may override it
    with either form. Appending unconditionally produced
    ``http://127.0.0.1:8471/v1/v1`` -- a path the gateway does not
    serve, so the check is "does it already end in /v1?" rather than
    "assume it does not".

    Measured against the running gateway on 2026-11-02: a ``POST`` to
    the doubled path returns ``405 Method Not Allowed``. A ``GET`` would
    not have shown the problem -- Bifrost's dashboard serves its SPA
    fallback for *any* unmatched path, so every unmatched ``GET``
    returns ``200`` with the dashboard HTML. That is why the original
    bug survived a probe: nothing about the doubled path looks broken
    unless the request is the one an LLM client actually makes.

    Args:
        resolved: The URL the router resolved, with or without a
            trailing slash and with or without the ``/v1`` suffix.

    Returns:
        The URL with exactly one trailing ``/v1``.
    """
    base = resolved.rstrip("/")
    if not base.endswith("/v1"):
        base += "/v1"
    return base


__all__ = [
    "DEFAULT_LLAMA_SERVER_ROUTING",
    "DEFAULT_MINIMAX_ROUTING",
    "DEFAULT_RUNPOD_PUBLIC_ROUTING",
    "DEFAULT_WORKER_MODEL",
    "MODELS_CONFIG_PATH",
    "TASK_PATTERNS",
    "RateLimitConfig",
    "RateLimiter",
    "TaskCategory",
    "TaskClassification",
    "classify_task",
    "classify_task_scored",
    "configure_rate_limiter",
    "gateway_openai_base_url",
    "get_model_for_task",
    "get_rate_limiter",
    "resolve_model_id",
    "routing_to_task_map",
]
