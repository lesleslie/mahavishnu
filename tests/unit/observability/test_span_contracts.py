"""Phase 3 span contract tests for mahavishnu-owned telemetry vocabulary.

Pins the span names and attribute keys listed in §4.6 of
``docs/plans/2026-11-22-pytest-otel-integration.md`` that no other test
asserts. Every test drives the production seam through the shared
private ``TracerProvider`` fixture, so a renamed span name or a dropped
attribute fails here without touching the process-global provider or
the network.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from mahavishnu.core.observability import ObservabilityManager
from mahavishnu.mcp.tool_call_enricher import enrich_tool_call_span
from mahavishnu.observability.changepoint.cusum import (
    ChangePointResult,
    CUSUMDetector,
)
from mahavishnu.observability.sampler import MetricSampler

if TYPE_CHECKING:
    from tests.fixtures.otel_fixtures import InMemorySpanProvider

pytestmark = pytest.mark.unit

_DRIFT_SPAN_NAME = "mahavishnu.observability.drift_detected"


def test_workflow_trace_pins_span_name_and_attributes(
    in_memory_span_provider: InMemorySpanProvider,
) -> None:
    """``workflow.{workflow_id}`` carries the workflow contract attributes."""
    manager = ObservabilityManager.__new__(ObservabilityManager)
    manager.tracer = in_memory_span_provider.tracer("mahavishnu.core.observability")
    manager.workflow_performance = {}

    with manager.start_workflow_trace("wf-123", "agno", "workflow"):
        pass

    spans = in_memory_span_provider.exporter.get_finished_spans()
    assert [span.name for span in spans] == ["workflow.wf-123"]
    attributes = dict(spans[0].attributes or {})
    assert attributes["workflow.id"] == "wf-123"
    assert attributes["workflow.adapter"] == "agno"
    assert attributes["workflow.task_type"] == "workflow"
    assert "workflow.start_time" in attributes


def test_repo_process_trace_pins_span_name_and_attributes(
    in_memory_span_provider: InMemorySpanProvider,
) -> None:
    """``repo.process.{basename}`` carries the repository and leg contract attributes."""
    manager = ObservabilityManager.__new__(ObservabilityManager)
    manager.tracer = in_memory_span_provider.tracer("mahavishnu.core.observability")

    with manager.start_leg_trace("/tmp/some/myrepo", "wf-123", "agno") as span:
        span.set_attribute("terminal_state", "completed")
        span.set_attribute("exit_code", "")

    spans = in_memory_span_provider.exporter.get_finished_spans()
    assert [span.name for span in spans] == ["repo.process.myrepo"]
    attributes = dict(spans[0].attributes or {})
    assert attributes["repo.path"] == "/tmp/some/myrepo"
    assert attributes["workflow.id"] == "wf-123"
    assert attributes["workflow.adapter"] == "agno"
    assert attributes["adapter"] == "agno"
    assert attributes["terminal_state"] == "completed"
    assert attributes["exit_code"] == ""
    assert attributes["input_derived"] is False


def test_enrich_tool_call_span_writes_both_task_class_spellings(
    in_memory_span_provider: InMemorySpanProvider,
) -> None:
    """Tool-call enrichment dual-writes ``task.class`` and ``task_class``."""
    tracer = in_memory_span_provider.tracer("mahavishnu.mcp.tool_call_enricher")
    with tracer.start_as_current_span("mcp.tools/call") as span:
        enrich_tool_call_span(
            span,
            tool_name="run_workflow",
            status="success",
            duration_ms=12.5,
        )

    spans = in_memory_span_provider.exporter.get_finished_spans()
    assert [span.name for span in spans] == ["mcp.tools/call"]
    attributes = dict(spans[0].attributes or {})
    assert attributes["task.class"] == "mcp_tool_call"
    assert attributes["task_class"] == "mcp_tool_call"
    assert attributes["selector"] == "run_workflow"
    assert attributes["outcome"] == "success"
    assert attributes["duration_ms"] == 12.5


def test_drift_detected_pins_span_name_and_attributes(
    in_memory_span_provider: InMemorySpanProvider,
) -> None:
    """``mahavishnu.observability.drift_detected`` keeps its contract shape."""
    manager = ObservabilityManager.__new__(ObservabilityManager)
    manager._metric_sampler = MetricSampler()
    manager.tracer = in_memory_span_provider.tracer("mahavishnu.core.observability")
    manager._changepoint_detector = CUSUMDetector(
        target_mean=0.0, slack=0.25, threshold=4.0, two_sided=True
    )
    result = ChangePointResult(
        detected=True,
        score_high=5.5,
        score_low=0.0,
        score=5.5,
        threshold=4.0,
        samples_since_reset=12,
        direction="up",
    )

    manager._on_drift_detected("pool_queue_depth", 12.5, result)

    spans = in_memory_span_provider.exporter.get_finished_spans()
    assert [span.name for span in spans] == [_DRIFT_SPAN_NAME]
    attributes = dict(spans[0].attributes or {})
    required = {
        "metric_name",
        "detector",
        "changepoint.detector",
        "score_high",
        "score_low",
        "score",
        "threshold",
        "samples_since_reset",
        "direction",
        "severity",
        "current_value",
        "baseline_mean",
        "baseline_std",
        "host",
        "instance_id",
        "trace_id",
        "runbook_url",
    }
    assert required <= attributes.keys()
    assert attributes["metric_name"] == "pool_queue_depth"
    assert attributes["detector"] == "cusum"
    assert attributes["changepoint.detector"] == "cusum"
    assert attributes["score_high"] == 5.5
    assert attributes["score_low"] == 0.0
    assert attributes["score"] == 5.5
    assert attributes["threshold"] == 4.0
    assert attributes["samples_since_reset"] == 12
    assert attributes["direction"] == "up"
    assert attributes["severity"] == "minor"
    assert attributes["current_value"] == 12.5
    assert attributes["baseline_mean"] == 0.0
    assert attributes["baseline_std"] == 0.0
    assert isinstance(attributes["host"], str) and attributes["host"]
    assert isinstance(attributes["instance_id"], str)
    assert isinstance(attributes["trace_id"], str)
    assert attributes["runbook_url"] == "docs/runbooks/MAHAVISHNU_DRIFT_DETECTION.md"
