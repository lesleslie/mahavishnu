"""Unit tests for the pilot stage table and pure resolver."""

from __future__ import annotations

import shlex
from typing import Any

import pytest

from mahavishnu.core.workflow.stages import (
    STAGE_TASK_TIMEOUT_SECONDS,
    WORKFLOW_STAGES,
    StageSpec,
    build_stage_task,
    resolve_stage,
    stage_count,
    workflow_stage_names,
)

pytestmark = pytest.mark.unit


class TestStageTable:
    """The table declares the pax-then-local stages as data."""

    def test_pax_then_local_declares_both_stages_in_order(self) -> None:
        stages = WORKFLOW_STAGES["pax-then-local"]
        assert [stage.name for stage in stages] == ["pax", "local"]
        assert [stage.index for stage in stages] == [0, 1]
        assert stage_count("pax-then-local") == 2
        assert workflow_stage_names("pax-then-local") == ["pax", "local"]

    def test_pax_stage_targets_terminal_pax_pool(self) -> None:
        stage = WORKFLOW_STAGES["pax-then-local"][0]
        assert stage.pool_type == "mahavishnu"
        assert stage.worker_type == "terminal-pax"
        assert stage.payload_kind == "prompt"
        assert stage.requires_text_input is True

    def test_local_stage_targets_terminal_shepherd_pool(self) -> None:
        stage = WORKFLOW_STAGES["pax-then-local"][1]
        assert stage.pool_type == "mahavishnu"
        assert stage.worker_type == "terminal-shepherd"
        assert stage.payload_kind == "echo_command"
        assert stage.requires_text_input is True

    def test_unknown_workflow_has_no_stage_names(self) -> None:
        assert workflow_stage_names("not-a-workflow") == []
        assert stage_count("not-a-workflow") == 0


class TestResolveStage:
    """resolve_stage resolves valid names and rejects invalid input purely."""

    def test_resolves_pax_stage(self) -> None:
        resolved = resolve_stage("pax-then-local", "pax", "run this")
        assert isinstance(resolved, StageSpec)
        assert resolved.name == "pax"
        assert resolved.worker_type == "terminal-pax"

    def test_resolves_local_stage(self) -> None:
        resolved = resolve_stage("pax-then-local", "local", "stage pilot")
        assert isinstance(resolved, StageSpec)
        assert resolved.name == "local"
        assert resolved.worker_type == "terminal-shepherd"

    def test_unknown_workflow_returns_structured_error(self) -> None:
        resolved = resolve_stage("does-not-exist", "local", "text")
        assert not isinstance(resolved, StageSpec)
        payload: dict[str, Any] = resolved
        assert payload["status"] == "error"
        assert payload["error_code"] == "unknown_workflow"
        assert payload["available_stages"] == ["local", "pax"]
        assert payload["available_workflows"] == {"pax-then-local": ["pax", "local"]}
        assert "pax-then-local" in payload["error"]

    def test_unknown_stage_returns_structured_error(self) -> None:
        resolved = resolve_stage("pax-then-local", "nope", "text")
        assert not isinstance(resolved, StageSpec)
        payload: dict[str, Any] = resolved
        assert payload["status"] == "error"
        assert payload["error_code"] == "unknown_stage"
        assert payload["available_stages"] == ["pax", "local"]
        assert "nope" in payload["error"]

    @pytest.mark.parametrize("stage", ["pax", "local"])
    @pytest.mark.parametrize("text", ["", "   ", "\n\t"])
    def test_blank_input_returns_structured_error(self, stage: str, text: str) -> None:
        resolved = resolve_stage("pax-then-local", stage, text)
        assert not isinstance(resolved, StageSpec)
        payload: dict[str, Any] = resolved
        assert payload["status"] == "error"
        assert payload["error_code"] == "blank_input"
        assert payload["available_stages"] == ["pax", "local"]


class TestBuildStageTask:
    """Each stage's payload honours its worker's input contract."""

    def test_pax_stage_carries_prompt_field(self) -> None:
        stage = resolve_stage("pax-then-local", "pax", "hello pax")
        assert isinstance(stage, StageSpec)
        assert build_stage_task(stage, "hello pax") == {
            "prompt": "hello pax",
            "timeout": STAGE_TASK_TIMEOUT_SECONDS,
        }

    @pytest.mark.parametrize(
        "text", ["stage pilot", "it's $HOME; rm -rf /", "a b c", 'quote"d']
    )
    def test_local_stage_carries_quoted_echo_command(self, text: str) -> None:
        stage = resolve_stage("pax-then-local", "local", text)
        assert isinstance(stage, StageSpec)
        task = build_stage_task(stage, text)
        assert set(task) == {"command", "timeout"}
        assert task["command"].startswith("echo ")
        assert shlex.split(task["command"]) == ["echo", text]
        assert task["timeout"] == STAGE_TASK_TIMEOUT_SECONDS

    @pytest.mark.parametrize("stage_name", ["pax", "local"])
    def test_stage_task_carries_bounded_timeout(self, stage_name: str) -> None:
        stage = resolve_stage("pax-then-local", stage_name, "stage pilot")
        assert isinstance(stage, StageSpec)
        task = build_stage_task(stage, "stage pilot")
        assert task["timeout"] == STAGE_TASK_TIMEOUT_SECONDS
        assert task["timeout"] > 0
