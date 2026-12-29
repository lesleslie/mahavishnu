"""Tests for the pydantic-ai adapter's zero-LLM context-trimming tier (Phase T).

Covers the trimming configuration, the capability set the adapter attaches to
its agents, the runtime behaviours the exit criteria name (threshold triggers,
tool-call / tool-return pair preservation, absence of summariser calls,
``Spill(then=Truncate())`` tool-output reduction), hysteresis above the
retained tail, store ownership and pruning, default context-window resolution,
and trim telemetry.
"""

from __future__ import annotations

import re

from pydantic import BaseModel, ValidationError
import pytest

from mahavishnu.agents.pydantic_ai import (
    ContextTrimmingSettings,
    ModelConfig,
    PydanticAIAdapter,
    PydanticAISettings,
)

pytest.importorskip("pydantic_ai")
pytest.importorskip("pydantic_ai_harness")

from prometheus_client import REGISTRY
from pydantic_ai import Agent
from pydantic_ai.capabilities import (
    CompactionThreshold,
    ProcessHistory,
    WrapperCapability,
)
from pydantic_ai.messages import (
    CompactionPart,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai_harness.compaction import ClearToolResults, SlidingWindowCompaction
from pydantic_ai_harness.tool_output_limits import (
    LocalFileOverflowStore,
    Spill,
    ToolOutputLimits,
    Truncate,
)

from mahavishnu.agents.pydantic_ai_context import (
    build_context_trimming_capabilities,
)


def _text_history(turns: int, repeat: int = 1) -> list[ModelMessage]:
    """Build alternating user/assistant text messages."""
    messages: list[ModelMessage] = []
    for index in range(turns):
        messages.append(
            ModelRequest(parts=[UserPromptPart(content=f"question {index} " * repeat)])
        )
        messages.append(
            ModelResponse(parts=[TextPart(content=f"answer {index} " * repeat)])
        )
    return messages


def _pair_history(pairs: int) -> list[ModelMessage]:
    """Build a history whose turns each carry one paired tool call and result."""
    messages: list[ModelMessage] = []
    for index in range(pairs):
        messages.append(ModelRequest(parts=[UserPromptPart(content=f"q{index}")]))
        messages.append(
            ModelResponse(
                parts=[
                    ToolCallPart(
                        tool_name="lookup",
                        args={"i": index},
                        tool_call_id=f"c{index}",
                    )
                ]
            )
        )
        messages.append(
            ModelRequest(
                parts=[
                    ToolReturnPart(
                        tool_name="lookup",
                        content=f"res{index}",
                        tool_call_id=f"c{index}",
                    )
                ]
            )
        )
        messages.append(ModelResponse(parts=[TextPart(content=f"a{index}")]))
    return messages


def _call_and_return_ids(
    messages: list[ModelMessage],
) -> tuple[list[str], list[str]]:
    """Return the tool-call ids and tool-return ids still present in a history."""
    calls: list[str] = []
    returns: list[str] = []
    for message in messages:
        if isinstance(message, ModelResponse):
            calls.extend(
                part.tool_call_id
                for part in message.parts
                if isinstance(part, ToolCallPart)
            )
        elif isinstance(message, ModelRequest):
            returns.extend(
                part.tool_call_id
                for part in message.parts
                if isinstance(part, ToolReturnPart)
            )
    return calls, returns


def _strategy_map(caps: list[object]) -> dict[str, object]:
    """Map each capability's own or wrapped class name to that strategy."""
    strategies: dict[str, object] = {}
    for cap in caps:
        wrapped = getattr(cap, "wrapped", None)
        strategy = wrapped if wrapped is not None else cap
        strategies[type(strategy).__name__] = strategy
    return strategies


def _telemetry_handlers(caps: list[object]) -> set[str]:
    handlers: set[str] = set()
    for cap in caps:
        if isinstance(cap, WrapperCapability):
            handler = getattr(cap, "handler", None)
            if isinstance(handler, str):
                handlers.add(handler)
    return handlers


class TestContextTrimmingSettings:
    """Defaults and validation of the trimming configuration."""

    def test_defaults(self) -> None:
        settings = ContextTrimmingSettings()

        assert settings.enabled is True
        assert settings.max_messages == 40
        assert settings.keep_messages is None
        assert settings.effective_keep_messages == 20
        assert settings.max_tokens is None
        assert settings.max_fraction == 0.8
        assert settings.context_window is None
        assert settings.keep_tool_result_pairs == 3
        assert settings.tool_output_max_chars == 10_000

    def test_rejects_unknown_fields(self) -> None:
        with pytest.raises(ValidationError):
            ContextTrimmingSettings.model_validate({"max_turns": 5})

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"max_messages": 0},
            {"max_messages": 3},
            {"keep_messages": 0},
            {"max_tokens": 0},
            {"max_fraction": 0.0},
            {"max_fraction": 1.5},
            {"context_window": 0},
            {"keep_tool_result_pairs": -1},
            {"tool_output_max_chars": 0},
        ],
    )
    def test_rejects_out_of_range_values(self, kwargs: dict[str, object]) -> None:
        with pytest.raises(ValidationError):
            ContextTrimmingSettings.model_validate(kwargs)

    @pytest.mark.parametrize(
        ("max_messages", "expected"),
        [(4, 1), (5, 2), (6, 3), (8, 4), (40, 20)],
    )
    def test_effective_keep_leaves_room_below_trigger(
        self, max_messages: int, expected: int
    ) -> None:
        settings = ContextTrimmingSettings(max_messages=max_messages)

        assert settings.effective_keep_messages == expected
        assert settings.effective_keep_messages <= max_messages - 3

    def test_explicit_keep_messages_is_used(self) -> None:
        settings = ContextTrimmingSettings(max_messages=10, keep_messages=3)

        assert settings.effective_keep_messages == 3

    def test_rejects_keep_messages_erasing_hysteresis(self) -> None:
        with pytest.raises(ValidationError):
            ContextTrimmingSettings(max_messages=10, keep_messages=8)

        # 10 - 3 is the largest tail that leaves room below the trigger.
        assert ContextTrimmingSettings(max_messages=10, keep_messages=7)


class TestBuildContextTrimmingCapabilities:
    """The capability set the adapter hands to each new agent."""

    def test_disabled_returns_no_capabilities(self) -> None:
        assert (
            build_context_trimming_capabilities(ContextTrimmingSettings(enabled=False))
            == []
        )

    def test_registers_zero_llm_tier_only(self) -> None:
        settings = ContextTrimmingSettings(
            max_messages=12,
            max_tokens=4_000,
            keep_tool_result_pairs=2,
        )
        caps: list[object] = list(build_context_trimming_capabilities(settings))
        strategies = _strategy_map(caps)

        assert set(strategies) == {
            "CompactionThreshold",
            "ProcessHistory",
            "ClearToolResults",
            "SlidingWindowCompaction",
            "ToolOutputLimits",
        }
        assert isinstance(strategies["ProcessHistory"], ProcessHistory)
        assert isinstance(strategies["CompactionThreshold"], CompactionThreshold)
        slider = strategies["SlidingWindowCompaction"]
        assert isinstance(slider, SlidingWindowCompaction)
        assert slider.keep_messages == settings.effective_keep_messages
        assert slider.keep_messages < settings.max_messages
        clearer = strategies["ClearToolResults"]
        assert isinstance(clearer, ClearToolResults)
        assert clearer.keep_pairs == 2
        assert _telemetry_handlers(caps) == {
            "clear_tool_results",
            "sliding_window",
        }

    def test_max_tokens_takes_precedence_over_fraction(self) -> None:
        caps = build_context_trimming_capabilities(
            ContextTrimmingSettings(
                max_tokens=2_500,
                max_fraction=0.5,
                context_window=99_999,
            )
        )
        threshold = next(c for c in caps if isinstance(c, CompactionThreshold))

        assert threshold.tokens == 2_500
        assert threshold.fraction is None
        assert threshold.context_window is None

    def test_fraction_threshold_carries_context_window_override(self) -> None:
        caps = build_context_trimming_capabilities(
            ContextTrimmingSettings(max_fraction=0.5, context_window=2_000),
            context_window=128_000,
        )
        threshold = next(c for c in caps if isinstance(c, CompactionThreshold))

        assert threshold.tokens is None
        assert threshold.fraction == 0.5
        assert threshold.context_window == 2_000

    def test_fraction_threshold_uses_resolved_model_window(self) -> None:
        caps = build_context_trimming_capabilities(
            ContextTrimmingSettings(max_fraction=0.5),
            context_window=128_000,
        )
        threshold = next(c for c in caps if isinstance(c, CompactionThreshold))

        assert threshold.context_window == 128_000

    def test_tool_output_limits_spills_then_truncates(self, tmp_path) -> None:
        store = LocalFileOverflowStore(base_dir=tmp_path / "spills")
        caps = build_context_trimming_capabilities(
            ContextTrimmingSettings(tool_output_max_chars=512),
            overflow_store=store,
        )
        limits = next(c for c in caps if isinstance(c, ToolOutputLimits))

        assert len(limits.bands) == 1
        band = limits.bands[0]
        assert band.over == 512
        assert isinstance(band.action, Spill)
        assert isinstance(band.action.then, Truncate)
        assert limits.store is store

    def test_default_store_is_local_file_store(self) -> None:
        caps = build_context_trimming_capabilities(
            ContextTrimmingSettings(tool_output_max_chars=512)
        )
        limits = next(c for c in caps if isinstance(c, ToolOutputLimits))

        assert isinstance(limits.store, LocalFileOverflowStore)


class TestTrimmingBehaviour:
    """Real ``Agent.run()`` against ``TestModel`` with the built capabilities."""

    async def test_max_messages_trigger_trims_without_summariser_calls(self) -> None:
        caps = build_context_trimming_capabilities(
            ContextTrimmingSettings(max_messages=8, max_tokens=50_000)
        )
        history = _text_history(6)

        result = await Agent(TestModel(), capabilities=caps).run(
            "new prompt", message_history=history
        )

        messages = result.all_messages()
        assert len(messages) < len(history) + 1
        # The trim lands at or below the trigger, so the next step will not
        # re-request compaction: the threshold has hysteresis.
        assert len(messages) <= 8
        assert any(
            isinstance(part, CompactionPart)
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
        )
        # The trimmer is zero-LLM: only the run's own model request was made.
        assert result.usage.requests == 1

    async def test_message_trigger_does_not_refire_on_next_step(self) -> None:
        caps = build_context_trimming_capabilities(
            ContextTrimmingSettings(max_messages=8, max_tokens=50_000)
        )
        agent = Agent(TestModel(), capabilities=caps)

        @agent.tool_plain
        def lookup() -> str:
            return "value"

        result = await agent.run("new prompt", message_history=_text_history(6))

        assert len(result.all_messages()) <= 8
        assert len(result.compactions) == 1

    async def test_token_threshold_clears_old_tool_results_keeping_pairs(self) -> None:
        caps = build_context_trimming_capabilities(
            ContextTrimmingSettings(
                max_messages=40, max_tokens=5, keep_tool_result_pairs=1
            )
        )

        result = await Agent(TestModel(), capabilities=caps).run(
            "new prompt", message_history=_pair_history(3)
        )

        messages = result.all_messages()
        calls, returns = _call_and_return_ids(messages)
        assert calls == ["c0", "c1", "c2"]
        assert returns == ["c0", "c1", "c2"]
        contents = [
            part.content
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        assert contents[:2] == ["[tool result cleared]", "[tool result cleared]"]
        assert contents[2] == "res2"
        assert result.usage.requests == 1

    async def test_sliding_window_preserves_tool_call_result_pairs(self) -> None:
        caps = build_context_trimming_capabilities(
            ContextTrimmingSettings(
                max_messages=8, max_tokens=5, keep_tool_result_pairs=10
            )
        )
        history = _pair_history(3)

        result = await Agent(TestModel(), capabilities=caps).run(
            "new prompt", message_history=history
        )

        messages = result.all_messages()
        assert len(messages) < len(history) + 1
        assert len(messages) <= 8
        calls, returns = _call_and_return_ids(messages)
        assert calls == returns
        assert calls
        assert result.usage.requests == 1

    async def test_fraction_threshold_with_context_window_override_trims(self) -> None:
        caps = build_context_trimming_capabilities(
            ContextTrimmingSettings(
                max_messages=40,
                max_fraction=0.5,
                context_window=8,
                keep_tool_result_pairs=1,
            )
        )

        # 13 messages keeps the message-count trigger quiet, so only the
        # context-window fraction threshold can request this compaction.
        result = await Agent(TestModel(), capabilities=caps).run(
            "new prompt", message_history=_pair_history(3)
        )

        messages = result.all_messages()
        contents = [
            part.content
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        assert contents == ["[tool result cleared]", "[tool result cleared]", "res2"]
        calls, returns = _call_and_return_ids(messages)
        assert calls == returns == ["c0", "c1", "c2"]
        assert result.usage.requests == 1

    async def test_trim_emits_log_and_metrics(self, caplog) -> None:
        caps = build_context_trimming_capabilities(
            ContextTrimmingSettings(max_messages=8, max_tokens=500_000)
        )
        before_events = (
            REGISTRY.get_sample_value(
                "mahavishnu_context_trim_events_total",
                {
                    "server": "mahavishnu",
                    "handler": "sliding_window",
                    "reason": "threshold",
                },
            )
            or 0.0
        )
        before_dropped = (
            REGISTRY.get_sample_value(
                "mahavishnu_context_trim_messages_dropped_total",
                {"server": "mahavishnu", "handler": "sliding_window"},
            )
            or 0.0
        )
        before_tokens = (
            REGISTRY.get_sample_value(
                "mahavishnu_context_trim_tokens_saved_total",
                {"server": "mahavishnu", "handler": "sliding_window"},
            )
            or 0.0
        )

        with caplog.at_level("INFO", logger="mahavishnu.agents.pydantic_ai_context"):
            await Agent(TestModel(), capabilities=caps).run(
                "new prompt", message_history=_text_history(6, repeat=20)
            )

        trim_logs = [
            record
            for record in caplog.records
            if "Context trim: handler=sliding_window" in record.getMessage()
        ]
        assert trim_logs
        assert "messages_dropped=" in trim_logs[0].getMessage()
        assert "tokens_saved=" in trim_logs[0].getMessage()
        after_events = REGISTRY.get_sample_value(
            "mahavishnu_context_trim_events_total",
            {
                "server": "mahavishnu",
                "handler": "sliding_window",
                "reason": "threshold",
            },
        )
        after_dropped = REGISTRY.get_sample_value(
            "mahavishnu_context_trim_messages_dropped_total",
            {"server": "mahavishnu", "handler": "sliding_window"},
        )
        after_tokens = REGISTRY.get_sample_value(
            "mahavishnu_context_trim_tokens_saved_total",
            {"server": "mahavishnu", "handler": "sliding_window"},
        )
        assert after_events is not None and after_events > before_events
        assert after_dropped is not None and after_dropped > before_dropped
        assert after_tokens is not None and after_tokens > before_tokens

    async def test_oversized_tool_return_is_spilled(self, tmp_path) -> None:
        store = LocalFileOverflowStore(base_dir=tmp_path / "spills")
        caps = build_context_trimming_capabilities(
            ContextTrimmingSettings(
                max_messages=40, max_tokens=500_000, tool_output_max_chars=50
            ),
            overflow_store=store,
        )
        agent = Agent(TestModel(), capabilities=caps)

        @agent.tool_plain
        def big_tool() -> str:
            return "x" * 500

        result = await agent.run("go")

        returns = [
            part.content
            for message in result.all_messages()
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart) and part.tool_name == "big_tool"
        ]
        assert returns
        assert str(returns[0]).startswith("[Tool output too large (500 chars)")
        assert "stored to handle" in str(returns[0])

    async def test_spilled_handle_is_readable_by_read_tool_result(
        self, tmp_path
    ) -> None:
        store = LocalFileOverflowStore(base_dir=tmp_path / "spills")
        caps = build_context_trimming_capabilities(
            ContextTrimmingSettings(
                max_messages=40, max_tokens=500_000, tool_output_max_chars=50
            ),
            overflow_store=store,
        )

        def script(messages, _info):
            returns = [
                part
                for message in messages
                if isinstance(message, ModelRequest)
                for part in message.parts
                if isinstance(part, ToolReturnPart)
            ]
            big = [part for part in returns if part.tool_name == "big_tool"]
            read = [part for part in returns if part.tool_name == "read_tool_result"]
            if not big:
                return ModelResponse(
                    parts=[ToolCallPart(tool_name="big_tool", args={})]
                )
            if not read:
                match = re.search(r"handle='([^']+)'", str(big[0].content))
                assert match is not None
                return ModelResponse(
                    parts=[
                        ToolCallPart(
                            tool_name="read_tool_result",
                            args={"handle": match.group(1)},
                        )
                    ]
                )
            return ModelResponse(parts=[TextPart(content="done")])

        agent = Agent(FunctionModel(script), capabilities=caps)

        @agent.tool_plain
        def big_tool() -> str:
            return "x" * 500

        result = await agent.run("go")

        read_returns = [
            str(part.content)
            for message in result.all_messages()
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart) and part.tool_name == "read_tool_result"
        ]
        assert read_returns
        assert "No stored tool result" not in read_returns[0]
        assert "xxxxxxxx" in read_returns[0]


class TestAdapterIntegration:
    """The adapter attaches the trimming tier to the agents it constructs."""

    async def test_create_agent_wires_trimming_capabilities(self) -> None:
        class Output(BaseModel):
            text: str

        adapter = PydanticAIAdapter(
            PydanticAISettings(
                primary_model=ModelConfig(provider="openai", model_name="gpt-6-luna"),
                context_trimming=ContextTrimmingSettings(
                    max_messages=8, max_tokens=4_000
                ),
            )
        )
        adapter._pydantic_ai_available = True
        adapter._initialized = True

        agent_id = await adapter.create_agent(
            "trim", "instructions", output_type=Output, model="test"
        )
        agent = adapter._agents[agent_id]["agent"]
        caps = agent.root_capability.capabilities
        names = {type(cap).__name__ for cap in caps}
        strategies = _strategy_map(caps)

        assert {
            "CompactionThreshold",
            "ProcessHistory",
            "ClearToolResults",
            "SlidingWindowCompaction",
            "ToolOutputLimits",
        } <= set(strategies)
        assert "_TrimTelemetry" in names
        assert isinstance(
            strategies["SlidingWindowCompaction"], SlidingWindowCompaction
        )

    async def test_defaults_context_window_from_model_profile(self) -> None:
        class Output(BaseModel):
            text: str

        adapter = PydanticAIAdapter(
            PydanticAISettings(
                primary_model=ModelConfig(
                    provider="minimax",
                    model_name="MiniMax-M4",
                    base_url="https://api.minimax.io/v1",
                    api_key="test-key",
                ),
            )
        )
        adapter._pydantic_ai_available = True
        adapter._initialized = True

        agent_id = await adapter.create_agent(
            "trim-window", "instructions", output_type=Output
        )
        agent = adapter._agents[agent_id]["agent"]
        threshold = next(
            cap
            for cap in agent.root_capability.capabilities
            if isinstance(cap, CompactionThreshold)
        )

        assert threshold.fraction == 0.8
        assert threshold.context_window == 1_000_000

    async def test_overflow_store_is_shared_and_pruned_on_shutdown(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import mahavishnu.agents.pydantic_ai as adapter_module

        monkeypatch.setattr(adapter_module, "STATE_DIR", tmp_path)
        adapter = PydanticAIAdapter(PydanticAISettings())
        adapter._pydantic_ai_available = True
        adapter._initialized = True

        first = adapter._context_trimming_capabilities()
        second = adapter._context_trimming_capabilities()
        first_limits = next(c for c in first if isinstance(c, ToolOutputLimits))
        second_limits = next(c for c in second if isinstance(c, ToolOutputLimits))
        assert first_limits.store is second_limits.store

        spill_dir = adapter._overflow_store_dir
        assert spill_dir is not None
        store = first_limits.store
        assert isinstance(store, LocalFileOverflowStore)
        await store.write("handle", b"payload")
        assert (spill_dir / "handle").exists()

        await adapter.shutdown()

        assert adapter._overflow_store is None
        assert adapter._overflow_store_dir is None
        assert not spill_dir.exists()

    def test_disabled_trimming_returns_no_capabilities(self) -> None:
        adapter = PydanticAIAdapter(
            PydanticAISettings(context_trimming=ContextTrimmingSettings(enabled=False))
        )

        assert adapter._context_trimming_capabilities() == []

    def test_missing_harness_returns_no_capabilities(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import sys

        adapter = PydanticAIAdapter(PydanticAISettings())
        monkeypatch.setitem(sys.modules, "mahavishnu.agents.pydantic_ai_context", None)

        assert adapter._context_trimming_capabilities() == []
