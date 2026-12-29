"""Zero-LLM context-trimming tier for the pydantic-ai adapter.

The adapter's ``message_history=`` is upstream ``ModelMessage``, so the
trimming is delegated to pydantic-ai-harness's zero-LLM compaction strategies
instead of a fleet-authored message filter:

- ``ClearToolResults`` blanks old tool *results* in place while keeping the
  most recent pairs;
- ``SlidingWindowCompaction`` drops the oldest whole messages down to a tail,
  preserving tool-call / tool-return pairing;
- ``ToolOutputLimits`` reduces an oversized tool return once, spilling the full
  payload and falling back to truncation when the store fails.

Two triggers decide *when* compaction runs: pydantic-ai's
``CompactionThreshold`` for token and context-window thresholds, and a history
processor for a message-count threshold. The message threshold sits above the
retained tail so a trimmed history does not immediately re-trigger. Every trim
emits a structured log line and increments the fleet's context-trim counters.
No tier here makes an LLM call.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import TYPE_CHECKING, Any

from pydantic_ai.capabilities import (
    AbstractCapability,
    CompactionThreshold,
    ProcessHistory,
    WrapperCapability,
)

# Runtime imports: pydantic-ai resolves the history processor's annotations to
# detect the ``RunContext`` calling convention, so neither may live in a
# TYPE_CHECKING block.
from pydantic_ai.messages import ModelMessage  # noqa: TC002
from pydantic_ai.tools import RunContext  # noqa: TC002
from pydantic_ai_harness.compaction import (
    ClearToolResults,
    SlidingWindowCompaction,
    estimate_token_count,
)
from pydantic_ai_harness.tool_output_limits import (
    Band,
    LocalFileOverflowStore,
    Spill,
    ToolOutputLimits,
    Truncate,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from pydantic_ai.capabilities import CompactionRequest, CompactionResult
    from pydantic_ai_harness.tool_output_limits import OverflowStore

    from mahavishnu.agents.pydantic_ai import ContextTrimmingSettings

logger = logging.getLogger(__name__)

__all__ = ["build_context_trimming_capabilities"]


def _message_count_trigger(
    max_messages: int,
) -> Callable[[RunContext[Any], list[ModelMessage]], list[ModelMessage]]:
    """Return a history processor that requests compaction past ``max_messages``.

    pydantic-ai's ``CompactionThreshold`` triggers on tokens or a fraction of
    the context window, not on message count; requesting compaction from
    ``process_history`` is served by the step's first attempt, where the
    configured strategies decide how to trim.
    """

    def _trigger(
        ctx: RunContext[Any], messages: list[ModelMessage]
    ) -> list[ModelMessage]:
        if len(messages) > max_messages:
            ctx.request_compaction(reason="threshold")
        return messages

    return _trigger


def _record_trim(
    *,
    handler: str,
    reason: str,
    messages_dropped: int,
    tokens_saved: int,
) -> None:
    """Log one trim and increment the fleet's context-trim counters."""
    logger.info(
        "Context trim: handler=%s reason=%s messages_dropped=%d tokens_saved=%d",
        handler,
        reason,
        messages_dropped,
        tokens_saved,
    )
    from mahavishnu.core.routing_metrics import get_routing_metrics

    get_routing_metrics().record_context_trim(
        handler=handler,
        reason=reason,
        messages_dropped=messages_dropped,
        tokens_saved=tokens_saved,
    )


@dataclass
class _TrimTelemetry(WrapperCapability[Any]):
    """Records a wrapped strategy's trim counts, then returns its result."""

    handler: str = ""

    async def compact_history(
        self, ctx: RunContext[Any], request: CompactionRequest
    ) -> CompactionResult | None:
        result = await self.wrapped.compact_history(ctx, request)
        if result is None:
            return None
        tokens_saved = max(
            0,
            estimate_token_count(request.messages)
            - estimate_token_count(result.messages),
        )
        _record_trim(
            handler=self.handler,
            reason=request.reason,
            messages_dropped=max(0, len(request.messages) - len(result.messages)),
            tokens_saved=tokens_saved,
        )
        return result


def build_context_trimming_capabilities(
    settings: ContextTrimmingSettings,
    *,
    overflow_store: OverflowStore | None = None,
    context_window: int | None = None,
) -> list[AbstractCapability[Any]]:
    """Build the zero-LLM trimming capabilities for one agent's ``capabilities=``.

    Args:
        settings: Trimming thresholds and the retained tail size.
        overflow_store: Store for spilled tool output; the adapter owns one
            instance and passes it so spills stay readable across attempts.
        context_window: The model's context window, used when ``settings``
            carries no explicit override for the fraction threshold.
    """
    if not settings.enabled:
        return []

    window = (
        settings.context_window
        if settings.context_window is not None
        else context_window
    )
    capabilities: list[AbstractCapability[Any]] = []
    if settings.max_tokens is not None:
        capabilities.append(CompactionThreshold(tokens=settings.max_tokens))
    else:
        capabilities.append(
            CompactionThreshold(fraction=settings.max_fraction, context_window=window)
        )
    capabilities.append(
        ProcessHistory(processor=_message_count_trigger(settings.max_messages))
    )
    # Cheap first: clear old tool results in place (pairs stay intact), then
    # drop the oldest whole messages once nothing is left to clear.
    capabilities.append(
        _TrimTelemetry(
            wrapped=ClearToolResults(keep_pairs=settings.keep_tool_result_pairs),
            handler="clear_tool_results",
        )
    )
    capabilities.append(
        _TrimTelemetry(
            wrapped=SlidingWindowCompaction(
                keep_messages=settings.effective_keep_messages
            ),
            handler="sliding_window",
        )
    )
    capabilities.append(
        ToolOutputLimits(
            bands=[
                Band(
                    over=settings.tool_output_max_chars,
                    action=Spill(then=Truncate()),
                )
            ],
            # Spill needs a store: no workspace is attached to these agents, so
            # the host-local store keeps spills readable by read_tool_result.
            store=overflow_store
            if overflow_store is not None
            else LocalFileOverflowStore(),
        )
    )
    return capabilities
