"""Unit tests for workflow execution module.

These tests use self-contained mocks and do not rely on external projects.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mahavishnu.core.errors import AdapterError, ConfigurationError, ValidationError
from mahavishnu.core.metrics_schema import AdapterType, TaskType
from mahavishnu.core.task_envelope import TaskControlParams, TaskEnvelope, TaskParams
import mahavishnu.core.workflow_execution as we
from mahavishnu.core.workflow_execution import (
    cancel_workflow,
    check_dependency_health,
    create_session_checkpoint,
    execute_parallel_workflow,
    execute_workflow_batch,
    execute_workflow_with_fallback,
    execute_workflow_with_routing,
    finalize_workflow_execution,
    get_workflow_status,
    handle_workflow_execution_error,
    initialize_workflow_state,
    prepare_execution,
    validate_pre_execution_qc,
)

# ============================================================================
# Fixtures - Mock App Builder
# ============================================================================


def _make_mock_app(overrides=None):
    """Build a self-contained mock app for testing workflow execution functions."""
    app = MagicMock()

    # Config mock with nested attribute access
    app.config = MagicMock()
    app.config.qc.enabled = True
    app.config.session.enabled = True
    app.config.max_concurrent_workflows = 10

    # Workflow state manager mock
    app.workflow_state_manager = AsyncMock()
    app.workflow_state_manager.create = AsyncMock(
        return_value={"id": "wf_123", "status": "pending"}
    )
    app.workflow_state_manager.update = AsyncMock(return_value=None)
    app.workflow_state_manager.add_result = AsyncMock(return_value=1)
    app.workflow_state_manager.add_error = AsyncMock(return_value=None)
    app.workflow_state_manager.get_completed_count = AsyncMock(return_value=0)
    app.workflow_state_manager.update_progress = AsyncMock(return_value=None)

    # Active workflows set
    app.active_workflows = set()

    # Gauge update mock
    app._update_workflow_runtime_gauges = MagicMock()

    # OpenSearch integration mock
    app.opensearch_integration = AsyncMock()
    app.opensearch_integration.log_workflow_start = AsyncMock(return_value=None)
    app.opensearch_integration.log_workflow_completion = AsyncMock(return_value=None)
    app.opensearch_integration.log_error = AsyncMock(return_value=None)

    # QC mock
    app.qc = AsyncMock()
    app.qc.validate_pre_execution = AsyncMock(return_value=True)
    app.qc.validate_post_execution = AsyncMock(return_value=True)
    app.qc.is_healthy = AsyncMock(return_value=True)

    # Session buddy mock
    app.session_buddy = AsyncMock()
    app.session_buddy.create_checkpoint = AsyncMock(return_value="checkpoint_123")
    app.session_buddy.update_checkpoint = AsyncMock(return_value=None)
    app.session_buddy.is_healthy = AsyncMock(return_value=True)

    # Adapter mock
    mock_adapter = AsyncMock()
    mock_adapter.execute = AsyncMock(return_value={"status": "ok", "repo": "test-repo"})
    app.adapters = {"prefect": mock_adapter}

    # Circuit breaker mock
    app.circuit_breaker = MagicMock()
    app.circuit_breaker.call = AsyncMock(
        return_value={"status": "completed", "output": "ok"}
    )
    app.circuit_breaker.record_failure = MagicMock()

    # Observability mock
    app.observability = MagicMock()
    app.observability.record_repo_processing_time = MagicMock()
    app.observability.start_leg_trace = MagicMock()
    app.observability.start_leg_trace.return_value.__enter__ = MagicMock()
    app.observability.start_leg_trace.return_value.__exit__ = MagicMock(
        return_value=False
    )
    app.observability.create_workflow_counter = MagicMock()
    app.observability.create_repo_counter = MagicMock()
    app.observability.create_error_counter = MagicMock()
    app.observability.end_workflow_trace = MagicMock()

    # Semaphore mock
    app.semaphore = asyncio.Semaphore(5)

    # RBAC manager mock
    app.rbac_manager = AsyncMock()
    app.rbac_manager.check_permission = AsyncMock(return_value=True)

    # Apply any overrides
    if overrides:
        for key, value in overrides.items():
            parts = key.split(".")
            obj = app
            for part in parts[:-1]:
                obj = getattr(obj, part)
            setattr(obj, parts[-1], value)

    return app


class TestNotifyWorkflowCompletion:
    """Completion hooks are isolated per observer."""

    @pytest.mark.asyncio
    async def test_expected_hook_error_is_isolated(self, monkeypatch) -> None:
        """An observer failure is logged and the remaining hooks still run."""
        calls: list[str] = []

        async def failing_hook(workflow_id, status, outcome):
            calls.append("failing")
            raise OSError("observer unreachable")

        async def succeeding_hook(workflow_id, status, outcome):
            calls.append("succeeding")

        monkeypatch.setattr(
            we, "_WORKFLOW_COMPLETION_HOOKS", [failing_hook, succeeding_hook]
        )
        await we.notify_workflow_completion(
            "wf_1", "completed", {"status": "completed"}
        )
        assert calls == ["failing", "succeeding"]

    @pytest.mark.asyncio
    async def test_unexpected_hook_error_propagates(self, monkeypatch) -> None:
        """A programming error in a hook is not mistaken for an observer fault."""

        async def buggy_hook(workflow_id, status, outcome):
            raise ZeroDivisionError("programming bug")

        monkeypatch.setattr(we, "_WORKFLOW_COMPLETION_HOOKS", [buggy_hook])
        with pytest.raises(ZeroDivisionError):
            await we.notify_workflow_completion(
                "wf_1", "completed", {"status": "completed"}
            )


# ============================================================================
# initialize_workflow_state Tests
# ============================================================================


class TestInitializeWorkflowState:
    """Test workflow state initialization."""

    @pytest.mark.asyncio
    async def test_creates_workflow_id(self):
        """initialize_workflow_state creates a workflow ID and returns it.

        The id suffix is the BOUNDED routing type, never the caller's
        operation. The operation is a free-form string the adapters use as
        a behaviour selector; the id is spliced into substrate key paths,
        so a caller-supplied fragment there is a traversal and an
        unreadable record (consolidation plan §4.11).
        """
        app = _make_mock_app()
        task = {"type": "code_review", "id": "task_1"}
        adapter_name = "prefect"
        validated_repos = ["/repo/a"]

        workflow_id = await initialize_workflow_state(
            app, task, adapter_name, validated_repos
        )

        assert workflow_id is not None
        assert workflow_id.startswith("wf_")
        assert workflow_id.endswith("_ai_task")
        assert "code_review" not in workflow_id

    @pytest.mark.asyncio
    async def test_creates_workflow_state(self):
        """initialize_workflow_state calls workflow_state_manager.create."""
        app = _make_mock_app()
        task = {"type": "check"}
        adapter_name = "prefect"
        validated_repos = ["/repo/a"]

        await initialize_workflow_state(app, task, adapter_name, validated_repos)

        app.workflow_state_manager.create.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_adds_to_active_workflows(self):
        """initialize_workflow_state adds workflow_id to active_workflows set."""
        app = _make_mock_app()
        task = {"type": "check"}
        adapter_name = "prefect"
        validated_repos = ["/repo/a"]

        workflow_id = await initialize_workflow_state(
            app, task, adapter_name, validated_repos
        )

        assert workflow_id in app.active_workflows

    @pytest.mark.asyncio
    async def test_updates_workflow_status_to_running(self):
        """initialize_workflow_state updates status to 'running'."""
        app = _make_mock_app()
        task = {"type": "check"}
        adapter_name = "prefect"
        validated_repos = ["/repo/a"]

        await initialize_workflow_state(app, task, adapter_name, validated_repos)

        app.workflow_state_manager.update.assert_awaited()
        call_args = app.workflow_state_manager.update.call_args
        assert call_args.kwargs.get("status") == "running"

    @pytest.mark.asyncio
    async def test_logs_workflow_start(self):
        """initialize_workflow_state logs workflow start."""
        app = _make_mock_app()
        task = {"type": "check"}
        adapter_name = "prefect"
        validated_repos = ["/repo/a"]

        await initialize_workflow_state(app, task, adapter_name, validated_repos)

        app.opensearch_integration.log_workflow_start.assert_awaited_once()


# ============================================================================
# validate_pre_execution_qc Tests
# ============================================================================


class TestValidatePreExecutionQC:
    """Test pre-execution QC validation."""

    @pytest.mark.asyncio
    async def test_returns_early_when_qc_disabled(self):
        """Returns without checking when qc.enabled is False."""
        app = _make_mock_app()
        app.config.qc.enabled = False

        # Should not raise
        await validate_pre_execution_qc(app, "wf_123", ["/repo/a"])

    @pytest.mark.asyncio
    async def test_passes_when_qc_returns_true(self):
        """No error when QC check passes."""
        app = _make_mock_app()
        app.qc.validate_pre_execution = AsyncMock(return_value=True)

        # Should not raise
        await validate_pre_execution_qc(app, "wf_123", ["/repo/a"])

    @pytest.mark.asyncio
    async def test_raises_validation_error_when_qc_fails(self):
        """Raises ValidationError when QC check fails."""
        app = _make_mock_app()
        app.qc.validate_pre_execution = AsyncMock(return_value=False)
        app.workflow_state_manager.update = AsyncMock(return_value=None)

        with pytest.raises(Exception) as exc_info:
            await validate_pre_execution_qc(app, "wf_123", ["/repo/a"])

        # Should be ValidationError
        assert "Pre-execution QC check failed" in str(exc_info.value)


# ============================================================================
# create_session_checkpoint Tests
# ============================================================================


class TestCreateSessionCheckpoint:
    """Test session checkpoint creation."""

    @pytest.mark.asyncio
    async def test_returns_none_when_session_disabled(self):
        """Returns None when session.enabled is False."""
        app = _make_mock_app()
        app.config.session.enabled = False

        result = await create_session_checkpoint(
            app, {"id": "task_1"}, "prefect", ["/repo/a"]
        )

        assert result is None

    @pytest.mark.asyncio
    async def test_creates_checkpoint_when_session_enabled(self):
        """Creates checkpoint when session.enabled is True."""
        app = _make_mock_app()
        app.config.session.enabled = True

        result = await create_session_checkpoint(
            app, {"id": "task_1", "type": "check"}, "prefect", ["/repo/a", "/repo/b"]
        )

        app.session_buddy.create_checkpoint.assert_awaited_once()
        assert result == "checkpoint_123"

    @pytest.mark.asyncio
    async def test_checkpoint_includes_task_and_adapter_info(self):
        """Checkpoint state includes task, adapter and repos."""
        app = _make_mock_app()
        app.config.session.enabled = True

        await create_session_checkpoint(
            app,
            {"id": "task_1", "type": "check"},
            "prefect",
            ["/repo/a", "/repo/b"],
            workflow_id="wf_123",
        )

        call_args = app.session_buddy.create_checkpoint.call_args
        state = call_args.kwargs.get("state", {})
        assert state["task"]["id"] == "task_1"
        assert state["adapter"] == "prefect"
        assert state["repos"] == ["/repo/a", "/repo/b"]
        assert state["status"] == "started"
        assert call_args.kwargs["workflow_id"] == "wf_123"


# ============================================================================
# check_dependency_health Tests
# ============================================================================


class TestCheckDependencyHealth:
    """Test dependency health checking."""

    @pytest.mark.asyncio
    async def test_passes_when_all_dependencies_healthy(self):
        """No error when QC and Session-Buddy are healthy."""
        app = _make_mock_app()
        app.qc.is_healthy = AsyncMock(return_value=True)
        app.session_buddy.is_healthy = AsyncMock(return_value=True)
        app.config.qc.enabled = True
        app.config.session.enabled = True

        # Should not raise
        await check_dependency_health(app)

    @pytest.mark.asyncio
    async def test_passes_when_qc_disabled(self):
        """No error when QC is disabled even if unhealthy."""
        app = _make_mock_app()
        app.config.qc.enabled = False

        # Should not raise
        await check_dependency_health(app)

    @pytest.mark.asyncio
    async def test_passes_when_session_disabled(self):
        """No error when session is disabled even if unhealthy."""
        app = _make_mock_app()
        app.config.session.enabled = False

        # Should not raise
        await check_dependency_health(app)

    @pytest.mark.asyncio
    async def test_raises_external_service_error_when_qc_unhealthy(self):
        """Raises ExternalServiceError when QC is unhealthy and enabled."""
        app = _make_mock_app()
        app.config.qc.enabled = True
        app.qc.is_healthy = AsyncMock(return_value=False)
        app.session_buddy.is_healthy = AsyncMock(return_value=True)

        with pytest.raises(Exception) as exc_info:
            await check_dependency_health(app)

        assert "QC service is unreachable" in str(exc_info.value)


# ============================================================================
# prepare_execution Tests
# ============================================================================


class TestPrepareExecution:
    """Test execution preparation."""

    @pytest.mark.asyncio
    async def test_raises_error_for_unknown_adapter(self):
        """Raises ValidationError when adapter not found."""
        app = _make_mock_app()
        app.adapters = {"prefect": MagicMock()}

        with pytest.raises(Exception) as exc_info:
            await prepare_execution(app, "unknown_adapter", {}, None, None)

        assert "Adapter not found" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_validates_repository_paths(self):
        """Validates each repo path before execution."""
        app = _make_mock_app()

        with patch("mahavishnu.core.workflow_execution.validate_path") as mock_validate:
            mock_validate.return_value = "/validated/repo"

            _, validated_repos = await prepare_execution(
                app, "prefect", {"type": "check"}, ["/repo/a"], None
            )

            assert mock_validate.call_count == 1
            assert validated_repos == ["/validated/repo"]


# ============================================================================
# execute_parallel_workflow Tests
# ============================================================================


class TestExecuteParallelWorkflow:
    """Test parallel workflow execution."""

    @pytest.mark.asyncio
    async def test_runs_all_repos_concurrently(self):
        """Executes tasks for all repos concurrently."""
        app = _make_mock_app()
        adapter = AsyncMock()
        adapter.execute = AsyncMock(return_value={"status": "ok"})
        task = {"type": "check"}
        adapter_name = "prefect"
        workflow_id = "wf_123"
        validated_repos = ["/repo/a", "/repo/b", "/repo/c"]
        app.workflow_state_manager.get_completed_count = AsyncMock(return_value=0)

        execution_time, results, errors = await execute_parallel_workflow(
            app, adapter, task, adapter_name, workflow_id, validated_repos
        )

        assert execution_time >= 0
        assert len(results) == 3
        assert len(errors) == 0

    @pytest.mark.asyncio
    async def test_returns_results_and_errors(self):
        """Returns tuple of (execution_time, successful_results, errors)."""
        app = _make_mock_app()
        adapter = AsyncMock()
        adapter.execute = AsyncMock(return_value={"status": "ok"})
        task = {"type": "check"}
        adapter_name = "prefect"
        workflow_id = "wf_123"
        validated_repos = ["/repo/a"]
        app.workflow_state_manager.get_completed_count = AsyncMock(return_value=1)

        execution_time, results, errors = await execute_parallel_workflow(
            app, adapter, task, adapter_name, workflow_id, validated_repos
        )

        assert isinstance(execution_time, float)
        assert isinstance(results, list)
        assert isinstance(errors, list)

    @pytest.mark.asyncio
    async def test_batches_per_repo_state_writes(self, tmp_path):
        """A wave of per-repo results commits with one state write."""
        from unittest.mock import Mock

        import mahavishnu.core.workflow.state as workflow_state

        app = _make_mock_app()
        adapter = AsyncMock()
        adapter.execute = AsyncMock(return_value={"status": "ok"})
        state_dir = tmp_path / "workflow_state"
        app.workflow_state_manager = workflow_state.StateManager(state_dir=state_dir)
        await app.workflow_state_manager.create(
            "wf_batch", {"type": "check"}, ["/repo/a", "/repo/b", "/repo/c"]
        )
        write_mock = Mock(wraps=workflow_state.atomic_write_text)
        with patch.object(workflow_state, "atomic_write_text", write_mock):
            _, results, errors = await execute_parallel_workflow(
                app,
                adapter,
                {"type": "check"},
                "prefect",
                "wf_batch",
                ["/repo/a", "/repo/b", "/repo/c"],
            )

        assert len(results) == 3
        assert errors == []
        assert write_mock.call_count == 1
        stored = await workflow_state.StateManager(state_dir=state_dir).get("wf_batch")
        assert stored is not None
        assert len(stored["results"]) == 3


# ============================================================================
# finalize_workflow_execution Tests
# ============================================================================


class TestFinalizeWorkflowExecution:
    """Test workflow execution finalization."""

    @pytest.mark.asyncio
    async def test_updates_workflow_status_to_completed(self):
        """Updates workflow status to 'completed' when no errors."""
        app = _make_mock_app()
        app.active_workflows.add("wf_123")

        await finalize_workflow_execution(
            app=app,
            workflow_id="wf_123",
            adapter_name="prefect",
            task={"type": "check"},
            validated_repos=["/repo/a"],
            execution_time=1.5,
            successful_results=[{"status": "ok"}],
            errors=[],
            checkpoint_id="cp_123",
        )

        app.workflow_state_manager.update.assert_awaited()
        call_args = app.workflow_state_manager.update.call_args
        assert call_args.kwargs.get("status") == "completed"

    @pytest.mark.asyncio
    async def test_updates_workflow_status_to_partial(self):
        """Updates workflow status to 'partial' when some errors occurred."""
        app = _make_mock_app()
        app.active_workflows.add("wf_123")

        await finalize_workflow_execution(
            app=app,
            workflow_id="wf_123",
            adapter_name="prefect",
            task={"type": "check"},
            validated_repos=["/repo/a", "/repo/b"],
            execution_time=1.5,
            successful_results=[{"status": "ok"}],
            errors=[{"repo": "/repo/b", "error": "failed"}],
            checkpoint_id="cp_123",
        )

        call_args = app.workflow_state_manager.update.call_args
        assert call_args.kwargs.get("status") == "partial"

    @pytest.mark.asyncio
    async def test_removes_workflow_from_active_workflows(self):
        """Removes workflow_id from active_workflows set."""
        app = _make_mock_app()
        app.active_workflows.add("wf_123")

        await finalize_workflow_execution(
            app=app,
            workflow_id="wf_123",
            adapter_name="prefect",
            task={"type": "check"},
            validated_repos=["/repo/a"],
            execution_time=1.5,
            successful_results=[{"status": "ok"}],
            errors=[],
            checkpoint_id="cp_123",
        )

        assert "wf_123" not in app.active_workflows

    @pytest.mark.asyncio
    async def test_logs_workflow_completion(self):
        """Logs workflow completion to OpenSearch."""
        app = _make_mock_app()

        await finalize_workflow_execution(
            app=app,
            workflow_id="wf_123",
            adapter_name="prefect",
            task={"type": "check"},
            validated_repos=["/repo/a"],
            execution_time=1.5,
            successful_results=[{"status": "ok"}],
            errors=[],
            checkpoint_id=None,
        )

        app.opensearch_integration.log_workflow_completion.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_returns_result_dict_with_stats(self):
        """Returns dict with workflow statistics."""
        app = _make_mock_app()

        result = await finalize_workflow_execution(
            app=app,
            workflow_id="wf_123",
            adapter_name="prefect",
            task={"type": "check"},
            validated_repos=["/repo/a", "/repo/b"],
            execution_time=2.5,
            successful_results=[{"status": "ok"}, {"status": "ok"}],
            errors=[{"repo": "/repo/c", "error": "failed"}],
            checkpoint_id="cp_123",
        )

        assert result["workflow_id"] == "wf_123"
        assert result["status"] == "partial"
        assert result["successful_repos"] == 2
        assert result["failed_repos"] == 1
        assert result["execution_time_seconds"] == 2.5

    @pytest.mark.asyncio
    async def test_records_workflow_outcome_with_completed_status(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """When no errors, record_workflow_outcome is called with the canonical 'completed' status."""
        fake_record = AsyncMock()
        monkeypatch.setattr(
            "mahavishnu.core.workflow_execution.record_workflow_outcome",
            fake_record,
        )
        app = _make_mock_app()
        app.active_workflows.add("wf_123")

        await finalize_workflow_execution(
            app=app,
            workflow_id="wf_123",
            adapter_name="prefect",
            task={"type": "check"},
            validated_repos=["/repo/a"],
            execution_time=1.5,
            successful_results=[{"status": "ok"}],
            errors=[],
            checkpoint_id="cp_123",
        )

        assert fake_record.call_count == 1
        call_kwargs = fake_record.call_args.kwargs
        assert call_kwargs["workflow_id"] == "wf_123"
        assert call_kwargs["status"] == "completed"
        # started_at is derived from finished_at - execution_time
        finished_at = call_kwargs["finished_at"]
        started_at = call_kwargs["started_at"]
        assert (finished_at - started_at).total_seconds() == 1.5

    @pytest.mark.asyncio
    async def test_records_workflow_outcome_with_failed_status(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """When errors and no successes, status maps to 'failed'."""
        fake_record = AsyncMock()
        monkeypatch.setattr(
            "mahavishnu.core.workflow_execution.record_workflow_outcome",
            fake_record,
        )
        app = _make_mock_app()
        app.active_workflows.add("wf_456")

        await finalize_workflow_execution(
            app=app,
            workflow_id="wf_456",
            adapter_name="prefect",
            task={"type": "check"},
            validated_repos=["/repo/a"],
            execution_time=1.5,
            successful_results=[],
            errors=[{"repo": "/repo/a", "error": "boom"}],
            checkpoint_id=None,
        )

        assert fake_record.call_count == 1
        assert fake_record.call_args.kwargs["status"] == "failed"
        assert fake_record.call_args.kwargs["workflow_id"] == "wf_456"

    @pytest.mark.asyncio
    async def test_records_workflow_outcome_with_partial_status_for_partial(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """When partial (some errors, some successes), status maps to 'partial'."""
        fake_record = AsyncMock()
        monkeypatch.setattr(
            "mahavishnu.core.workflow_execution.record_workflow_outcome",
            fake_record,
        )
        app = _make_mock_app()
        app.active_workflows.add("wf_789")

        await finalize_workflow_execution(
            app=app,
            workflow_id="wf_789",
            adapter_name="prefect",
            task={"type": "check"},
            validated_repos=["/repo/a", "/repo/b"],
            execution_time=1.5,
            successful_results=[{"status": "ok"}],
            errors=[{"repo": "/repo/b", "error": "failed"}],
            checkpoint_id="cp_789",
        )

        assert fake_record.call_count == 1
        assert fake_record.call_args.kwargs["status"] == "partial"

    @pytest.mark.asyncio
    async def test_record_workflow_outcome_failure_does_not_propagate(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """If record_workflow_outcome raises a payload error, finalize returns (G6 contract)."""
        fake_record = AsyncMock(side_effect=ValueError("invalid outcome payload"))
        monkeypatch.setattr(
            "mahavishnu.core.workflow_execution.record_workflow_outcome",
            fake_record,
        )
        app = _make_mock_app()
        app.active_workflows.add("wf_xyz")

        result = await finalize_workflow_execution(
            app=app,
            workflow_id="wf_xyz",
            adapter_name="prefect",
            task={"type": "check"},
            validated_repos=["/repo/a"],
            execution_time=1.0,
            successful_results=[{"status": "ok"}],
            errors=[],
            checkpoint_id=None,
        )

        assert result["workflow_id"] == "wf_xyz"
        assert result["status"] == "completed"

    @pytest.mark.asyncio
    async def test_record_workflow_outcome_unexpected_error_propagates(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """An error outside msgspec validation is a programming error."""
        fake_record = AsyncMock(side_effect=RuntimeError("programming bug"))
        monkeypatch.setattr(
            "mahavishnu.core.workflow_execution.record_workflow_outcome",
            fake_record,
        )
        app = _make_mock_app()
        app.active_workflows.add("wf_xyz")

        with pytest.raises(RuntimeError, match="programming bug"):
            await finalize_workflow_execution(
                app=app,
                workflow_id="wf_xyz",
                adapter_name="prefect",
                task={"type": "check"},
                validated_repos=["/repo/a"],
                execution_time=1.0,
                successful_results=[{"status": "ok"}],
                errors=[],
                checkpoint_id=None,
            )


# ============================================================================
# handle_workflow_execution_error Tests
# ============================================================================


class TestHandleWorkflowExecutionError:
    """Test error handling in workflow execution."""

    @pytest.mark.asyncio
    async def test_updates_workflow_status_to_failed(self):
        """Updates workflow status to 'failed' on error (then re-raises)."""
        app = _make_mock_app()
        app.active_workflows.add("wf_123")

        error = RuntimeError("Adapter failed")
        with pytest.raises(Exception):  # Expected to raise AdapterError
            await handle_workflow_execution_error(
                app=app,
                workflow_id="wf_123",
                adapter_name="prefect",
                task={"type": "check"},
                validated_repos=["/repo/a"],
                error=error,
                checkpoint_id=None,
            )

        app.workflow_state_manager.update.assert_awaited()
        call_args = app.workflow_state_manager.update.call_args
        assert call_args.kwargs.get("status") == "failed"

    @pytest.mark.asyncio
    async def test_failure_enqueues_in_dlq_with_adapter(self):
        from mahavishnu.core.dead_letter_queue import (
            DeadLetterQueue,
            DeadLetterStatus,
            RetryPolicy,
        )
        from mahavishnu.core.dlq_integration import DLQIntegration
        from mahavishnu.core.resilience import ErrorCategory

        app = _make_mock_app()
        dlq = DeadLetterQueue()
        app.dlq = dlq
        app.error_recovery_manager = MagicMock()
        app.error_recovery_manager.classify_error = AsyncMock(
            return_value=ErrorCategory.TRANSIENT
        )
        app.config.dlq_default_max_retries = 3
        app.dlq_integration = DLQIntegration(app, dlq)

        with pytest.raises(AdapterError):
            await handle_workflow_execution_error(
                app=app,
                workflow_id="wf_dlq",
                adapter_name="prefect",
                task={"type": "check"},
                validated_repos=["/repo/a"],
                error=RuntimeError("connection timeout"),
                checkpoint_id=None,
            )

        tasks = await dlq.list_tasks(status=DeadLetterStatus.PENDING)
        assert len(tasks) == 1
        assert tasks[0].task_id == "wf_dlq"
        assert tasks[0].adapter == "prefect"
        assert tasks[0].retry_policy == RetryPolicy.EXPONENTIAL

    @pytest.mark.asyncio
    async def test_logs_error_to_opensearch(self):
        """Logs error to OpenSearch (then re-raises)."""
        app = _make_mock_app()

        error = RuntimeError("Adapter failed")
        with pytest.raises(Exception):  # Expected to raise AdapterError
            await handle_workflow_execution_error(
                app=app,
                workflow_id="wf_123",
                adapter_name="prefect",
                task={"type": "check"},
                validated_repos=["/repo/a"],
                error=error,
                checkpoint_id=None,
            )

        app.opensearch_integration.log_error.assert_awaited()

    @pytest.mark.asyncio
    async def test_removes_workflow_from_active_workflows_on_error(self):
        """Removes workflow from active_workflows set on error."""
        app = _make_mock_app()
        app.active_workflows.add("wf_123")

        error = RuntimeError("Adapter failed")
        try:
            await handle_workflow_execution_error(
                app=app,
                workflow_id="wf_123",
                adapter_name="prefect",
                task={"type": "check"},
                validated_repos=["/repo/a"],
                error=error,
                checkpoint_id=None,
            )
        except Exception:  # best-effort operation — broad catch is the documented contract  # noqa: BLE001, RUF100, S110
            pass  # Expected - error is re-raised

        assert "wf_123" not in app.active_workflows


# ============================================================================
# Error Handling Edge Cases
# ============================================================================


class TestWorkflowExecutionErrorHandling:
    """Test error handling edge cases."""

    @pytest.mark.asyncio
    async def test_validation_error_contains_details(self):
        """ValidationError includes details dict for debugging."""
        app = _make_mock_app()
        app.qc.validate_pre_execution = AsyncMock(return_value=False)

        with pytest.raises(Exception) as exc_info:
            await validate_pre_execution_qc(app, "wf_123", ["/repo/a"])

        error = exc_info.value
        # Error should have message about QC failure
        assert "Pre-execution QC check failed" in str(error)

    @pytest.mark.asyncio
    async def test_prepare_execution_raises_for_missing_adapter(self):
        """prepare_execution raises clear error for unknown adapter."""
        app = _make_mock_app()
        app.adapters = {}

        with pytest.raises(Exception) as exc_info:
            await prepare_execution(
                app, "missing", {"type": "check"}, ["/repo/a"], None
            )

        error_message = str(exc_info.value)
        assert "Adapter not found" in error_message
        assert "missing" in error_message


class TestWorkflowExecutionCoverageAdditions:
    @pytest.mark.asyncio
    async def test_prepare_execution_uses_get_repos_and_checks_permissions(
        self, monkeypatch
    ):
        app = _make_mock_app()
        app.get_repos = MagicMock(return_value=["/repo/a"])
        app.rbac_manager.check_permission = AsyncMock(return_value=True)

        monkeypatch.setattr(
            we, "validate_path", lambda path, allowed: Path(path), raising=True
        )
        monkeypatch.setattr(
            we, "check_dependency_health", AsyncMock(return_value=None), raising=True
        )

        adapter, validated_repos = await prepare_execution(
            app, "prefect", {"type": "check"}, None, "user-1"
        )

        assert adapter is app.adapters["prefect"]
        assert validated_repos == ["/repo/a"]

    @pytest.mark.asyncio
    async def test_prepare_execution_invalid_repo_path(self, monkeypatch):
        app = _make_mock_app()

        def boom(*args, **kwargs):
            raise ValidationError(message="bad path", details={})

        monkeypatch.setattr(we, "validate_path", boom, raising=True)

        with pytest.raises(ValidationError, match="Invalid repository path"):
            await prepare_execution(app, "prefect", {"type": "check"}, ["/bad"], None)

    @pytest.mark.asyncio
    async def test_prepare_execution_permission_denied(self, monkeypatch):
        app = _make_mock_app()
        app.rbac_manager.check_permission = AsyncMock(return_value=False)
        monkeypatch.setattr(
            we, "validate_path", lambda path, allowed: Path(path), raising=True
        )

        with pytest.raises(ValidationError, match="does not have permission"):
            await prepare_execution(
                app, "prefect", {"type": "check"}, ["/repo/a"], "user-1"
            )

    @pytest.mark.asyncio
    async def test_check_dependency_health_session_warning(self, caplog):
        app = _make_mock_app()
        app.session_buddy.is_healthy = AsyncMock(return_value=False)
        app.qc.is_healthy = AsyncMock(return_value=True)

        await check_dependency_health(app)
        assert "degraded mode" in caplog.text

    @pytest.mark.asyncio
    async def test_process_single_repo_success_and_error(self):
        app = _make_mock_app()
        adapter = MagicMock()
        workflow_id = "wf_123"
        semaphore = asyncio.Semaphore(1)
        progress_calls: list[tuple[int, int, str]] = []

        def progress_callback(done, total, repo):
            progress_calls.append((done, total, repo))

        result = await we.process_single_repo(
            app=app,
            adapter=adapter,
            task={"type": "check"},
            adapter_name="prefect",
            workflow_id=workflow_id,
            repo_path="/repo/a",
            total_repos=1,
            semaphore=semaphore,
            progress_callback=progress_callback,
        )

        assert result["terminal_state"] == "completed"
        assert result["adapter"] == "prefect"
        assert result["execution_id"] == workflow_id
        assert result["session_id"]
        assert result["exit_code"] is None
        assert result["payload"]["status"] == "completed"
        assert result["permission_mode_opt_in"] is False
        assert progress_calls == [(1, 1, "/repo/a")]

        app.circuit_breaker.call = AsyncMock(side_effect=RuntimeError("boom"))
        with pytest.raises(RuntimeError):
            await we.process_single_repo(
                app=app,
                adapter=adapter,
                task={"type": "check"},
                adapter_name="prefect",
                workflow_id=workflow_id,
                repo_path="/repo/b",
                total_repos=1,
                semaphore=semaphore,
            )

    @pytest.mark.asyncio
    async def test_execute_parallel_workflow_collects_errors(self, monkeypatch):
        app = _make_mock_app()
        app.observability = MagicMock()
        app.observability.create_workflow_counter = MagicMock(return_value=None)
        app.observability.create_repo_counter = MagicMock(return_value=None)
        app.observability.create_error_counter = MagicMock(
            return_value=MagicMock(add=MagicMock())
        )
        app.observability.start_workflow_trace = MagicMock()
        app.observability.start_workflow_trace.return_value.__enter__ = MagicMock()
        app.observability.start_workflow_trace.return_value.__exit__ = MagicMock()

        async def fake_process_single_repo(**kwargs):
            if kwargs["repo_path"] == "/repo/b":
                return RuntimeError("boom")
            return {"repo": kwargs["repo_path"]}

        monkeypatch.setattr(
            we, "process_single_repo", fake_process_single_repo, raising=True
        )

        execution_time, results, errors = await execute_parallel_workflow(
            app,
            adapter=MagicMock(),
            task={"type": "check"},
            adapter_name="prefect",
            workflow_id="wf_123",
            validated_repos=["/repo/a", "/repo/b"],
        )

        assert execution_time >= 0
        assert len(results) == 1
        assert len(errors) == 1

    @pytest.mark.asyncio
    async def test_finalize_workflow_execution_with_checkpoint_and_qc(self):
        app = _make_mock_app()
        app.qc.validate_post_execution = AsyncMock(return_value=False)
        app.session_buddy.update_checkpoint = AsyncMock(return_value=None)

        result = await finalize_workflow_execution(
            app=app,
            workflow_id="wf_123",
            adapter_name="prefect",
            task={"type": "check"},
            validated_repos=["/repo/a"],
            execution_time=1.0,
            successful_results=[{"status": "ok"}],
            errors=[],
            checkpoint_id="cp_123",
        )

        assert result["status"] == "completed"
        app.session_buddy.update_checkpoint.assert_awaited_once()
        checkpoint_call = app.session_buddy.update_checkpoint.call_args
        assert checkpoint_call.kwargs["workflow_id"] == "wf_123"
        assert checkpoint_call.kwargs["workflow_state"]["status"] == "completed"

    @pytest.mark.asyncio
    async def test_finalize_failed_workflow_enqueues_in_dlq(self):
        from mahavishnu.core.dead_letter_queue import (
            DeadLetterQueue,
            DeadLetterStatus,
        )
        from mahavishnu.core.dlq_integration import DLQIntegration
        from mahavishnu.core.resilience import ErrorCategory

        app = _make_mock_app()
        dlq = DeadLetterQueue()
        app.dlq = dlq
        app.error_recovery_manager = MagicMock()
        app.error_recovery_manager.classify_error = AsyncMock(
            return_value=ErrorCategory.TRANSIENT
        )
        app.config.dlq_default_max_retries = 3
        app.dlq_integration = DLQIntegration(app, dlq)

        result = await finalize_workflow_execution(
            app=app,
            workflow_id="wf_failed",
            adapter_name="prefect",
            task={"type": "check"},
            validated_repos=["/repo/a"],
            execution_time=1.0,
            successful_results=[],
            errors=[{"repo": "/repo/a", "error": "boom", "type": "RuntimeError"}],
            checkpoint_id=None,
        )

        assert result["status"] == "failed"
        tasks = await dlq.list_tasks(status=DeadLetterStatus.PENDING)
        assert [task.task_id for task in tasks] == ["wf_failed"]
        assert tasks[0].adapter == "prefect"

    @pytest.mark.asyncio
    async def test_handle_workflow_execution_error_updates_checkpoint(self):
        app = _make_mock_app()
        app.session_buddy.update_checkpoint = AsyncMock(return_value=None)

        with pytest.raises(AdapterError):
            await handle_workflow_execution_error(
                app=app,
                workflow_id="wf_123",
                adapter_name="prefect",
                task={"type": "check"},
                validated_repos=["/repo/a"],
                error=RuntimeError("boom"),
                checkpoint_id="cp_123",
            )

        app.session_buddy.update_checkpoint.assert_awaited_once()
        checkpoint_call = app.session_buddy.update_checkpoint.call_args
        assert checkpoint_call.kwargs["workflow_id"] == "wf_123"
        assert checkpoint_call.kwargs["workflow_state"]["status"] == "failed"

    @pytest.mark.asyncio
    async def test_execute_workflow_with_fallback_success_and_failure(
        self, monkeypatch
    ):
        app = _make_mock_app()
        app._persist_workflow_start = MagicMock()
        app._persist_workflow_end = MagicMock()
        fake_router = MagicMock()
        fake_router.generate_fallback_chain.return_value = [
            AdapterType.AGNO,
            AdapterType.PREFECT,
        ]
        monkeypatch.setattr(we, "TaskRouter", lambda: fake_router, raising=True)
        app.execute_workflow_parallel = AsyncMock(
            side_effect=[RuntimeError("boom"), {"ok": True}]
        )

        result = await execute_workflow_with_fallback(
            app, {"type": "ai_task"}, ["/repo/a"]
        )
        assert result["success"] is True
        assert result["adapter_used"] == AdapterType.PREFECT.value

        app.execute_workflow_parallel = AsyncMock(
            side_effect=[RuntimeError("boom"), RuntimeError("oops")]
        )
        result = await execute_workflow_with_fallback(
            app, {"type": "ai_task"}, ["/repo/a"]
        )
        assert result["success"] is False
        assert len(result["errors"]) == 2

    @pytest.mark.asyncio
    async def test_execute_workflow_with_fallback_unexpected_error_propagates(
        self, monkeypatch
    ):
        """An error outside the service set is not swallowed by the fallback."""
        app = _make_mock_app()
        app._persist_workflow_start = MagicMock()
        app._persist_workflow_end = MagicMock()
        fake_router = MagicMock()
        fake_router.generate_fallback_chain.return_value = [
            AdapterType.AGNO,
            AdapterType.PREFECT,
        ]
        monkeypatch.setattr(we, "TaskRouter", lambda: fake_router, raising=True)
        app.execute_workflow_parallel = AsyncMock(
            side_effect=ZeroDivisionError("programming bug")
        )

        with pytest.raises(ZeroDivisionError, match="programming bug"):
            await execute_workflow_with_fallback(app, {"type": "ai_task"}, ["/repo/a"])
        app._persist_workflow_end.assert_not_called()

    @pytest.mark.asyncio
    async def test_execute_workflow_with_routing_switches_paths(self, monkeypatch):
        app = _make_mock_app()
        app.execute_workflow_with_fallback = AsyncMock(return_value={"success": True})
        app.execute_workflow_parallel = AsyncMock(return_value={"success": True})

        result = await execute_workflow_with_routing(
            app,
            {"type": "ai_task"},
            ["/repo/a"],
            routing_strategy="balanced",
            enable_fallback=True,
        )
        assert result["success"] is True
        app.execute_workflow_with_fallback.assert_awaited_once()

        fake_router = MagicMock()
        fake_router.select_adapter = AsyncMock(return_value=AdapterType.PREFECT)
        monkeypatch.setattr(we, "TaskRouter", lambda: fake_router, raising=True)

        result = await execute_workflow_with_routing(
            app,
            {"type": "ai_task"},
            ["/repo/a"],
            routing_strategy="balanced",
            enable_fallback=False,
        )
        assert result["adapter_used"] == AdapterType.PREFECT.value

    @pytest.mark.asyncio
    async def test_execute_workflow_parallel_success(self, monkeypatch):
        app = _make_mock_app()
        app._prepare_execution = AsyncMock(return_value=(MagicMock(), ["/repo/a"]))

        monkeypatch.setattr(
            we,
            "initialize_workflow_state",
            AsyncMock(return_value="wf_123"),
            raising=True,
        )
        monkeypatch.setattr(
            we, "validate_pre_execution_qc", AsyncMock(return_value=None), raising=True
        )
        monkeypatch.setattr(
            we,
            "create_session_checkpoint",
            AsyncMock(return_value="cp_123"),
            raising=True,
        )
        monkeypatch.setattr(
            we,
            "execute_parallel_workflow",
            AsyncMock(return_value=(1.5, [{"ok": True}], [])),
            raising=True,
        )
        monkeypatch.setattr(
            we,
            "finalize_workflow_execution",
            AsyncMock(return_value={"workflow_id": "wf_123", "status": "completed"}),
            raising=True,
        )

        result = await we.execute_workflow_parallel(
            app=app,
            task={"type": "check"},
            adapter_name="prefect",
            repos=["/repo/a"],
        )

        assert result["status"] == "completed"

    @pytest.mark.asyncio
    async def test_execute_workflow_parallel_error_path(self, monkeypatch):
        app = _make_mock_app()
        app._prepare_execution = AsyncMock(return_value=(MagicMock(), ["/repo/a"]))

        monkeypatch.setattr(
            we,
            "initialize_workflow_state",
            AsyncMock(return_value="wf_123"),
            raising=True,
        )
        monkeypatch.setattr(
            we, "validate_pre_execution_qc", AsyncMock(return_value=None), raising=True
        )
        monkeypatch.setattr(
            we,
            "create_session_checkpoint",
            AsyncMock(return_value="cp_123"),
            raising=True,
        )
        monkeypatch.setattr(
            we,
            "execute_parallel_workflow",
            AsyncMock(side_effect=RuntimeError("boom")),
            raising=True,
        )
        handle_error = AsyncMock(return_value=None)
        monkeypatch.setattr(
            we, "handle_workflow_execution_error", handle_error, raising=True
        )

        result = await we.execute_workflow_parallel(
            app=app,
            task={"type": "check"},
            adapter_name="prefect",
            repos=["/repo/a"],
        )

        assert result is None
        handle_error.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_execute_workflow_parallel_unexpected_error_propagates(
        self, monkeypatch
    ):
        """An error outside the service set bypasses the error handler."""
        app = _make_mock_app()
        app._prepare_execution = AsyncMock(return_value=(MagicMock(), ["/repo/a"]))

        monkeypatch.setattr(
            we,
            "initialize_workflow_state",
            AsyncMock(return_value="wf_123"),
            raising=True,
        )
        monkeypatch.setattr(
            we, "validate_pre_execution_qc", AsyncMock(return_value=None), raising=True
        )
        monkeypatch.setattr(
            we,
            "create_session_checkpoint",
            AsyncMock(return_value="cp_123"),
            raising=True,
        )
        monkeypatch.setattr(
            we,
            "execute_parallel_workflow",
            AsyncMock(side_effect=ZeroDivisionError("programming bug")),
            raising=True,
        )
        handle_error = AsyncMock(return_value=None)
        monkeypatch.setattr(
            we, "handle_workflow_execution_error", handle_error, raising=True
        )

        with pytest.raises(ZeroDivisionError, match="programming bug"):
            await we.execute_workflow_parallel(
                app=app,
                task={"type": "check"},
                adapter_name="prefect",
                repos=["/repo/a"],
            )
        handle_error.assert_not_awaited()


# ============================================================================
# The fan-out is not multiplied by the scope
# ============================================================================


class TestTheWorkflowLaneDoesNotMultiplyTheFanOut:
    """One dispatch per repo, one worker per dispatch.

    The workflow lane fans the task out across the scope: it dispatches
    once per repo. A ``count`` on the task was computed against the
    whole scope, so honouring it in each per-repo dispatch mints one
    fleet per repo -- ``count`` workers for every repo, ``count x repos``
    workers for the task. The plan's fan-out row forbids exactly that
    ("one worker per task, never per repo x task"), so the per-repo
    dispatch pins the count to one.

    The count is absent from the task today (no builder sets it), which
    is why the adapter's own default -- one worker, because the adapter
    is handed a one-element repo list -- is what runs. This pins the
    lane so the first builder that does set a count cannot change the
    fleet size by a factor of the scope.
    """

    @pytest.mark.asyncio
    async def test_a_count_on_the_task_does_not_multiply_the_fleet(self) -> None:
        """Each per-repo dispatch mints one worker, not ``count`` of them."""
        app = _make_mock_app()
        adapter = AsyncMock()
        adapter.execute = AsyncMock(return_value={"status": "ok"})

        # The circuit breaker forwards to the adapter, so the dispatched
        # task is observable.
        async def _forward(fn, *args, **kwargs):
            return await fn(*args, **kwargs)

        app.circuit_breaker.call = AsyncMock(side_effect=_forward)
        repos = ["/repo/a", "/repo/b", "/repo/c"]

        await execute_parallel_workflow(
            app,
            adapter,
            {"type": "check", "count": 3},
            "worker",
            "wf_123",
            repos,
        )

        assert adapter.execute.await_count == 3
        for dispatched in adapter.execute.await_args_list:
            task, dispatched_repos = dispatched.args[0], dispatched.args[1]
            assert task["count"] == 1
            assert len(dispatched_repos) == 1


# ============================================================================
# Batch, status and cancel ports from UnifiedOrchestrator
# ============================================================================


def _batch_app(adapters):
    app = _make_mock_app({"adapters": adapters})
    app.workflow_state_manager.get = AsyncMock()
    app.workflow_state_manager.update_adapter_state = AsyncMock(return_value=None)
    return app


def _envelope(
    task_id: str = "t1",
    routing_type: TaskType = TaskType.WORKFLOW,
    repos: list[str] | None = None,
    preference_order: list[str] | None = None,
) -> TaskEnvelope:
    return TaskEnvelope(
        routing_type=routing_type,
        id=task_id,
        params=TaskParams(operation="code_sweep"),
        control=TaskControlParams(repos=repos or [], preference_order=preference_order),
    )


class TestExecuteWorkflowBatch:
    async def test_batch_mints_one_id_and_records_each_task(self) -> None:
        prefect = AsyncMock()
        prefect.execute = AsyncMock(return_value={"execution_id": "exec-1"})
        agno = AsyncMock()
        agno.execute = AsyncMock(return_value={"success": True, "result": "exec-2"})
        app = _batch_app({"prefect": prefect, "agno": agno})
        tasks = [
            _envelope("t1", TaskType.WORKFLOW, repos=["/repo/a"]),
            _envelope("t2", TaskType.AI_TASK, repos=["/repo/a", "/repo/b"]),
        ]

        workflow_id = await execute_workflow_batch(app, tasks, workflow_name="my-batch")

        assert workflow_id.startswith("wf_")
        assert workflow_id.endswith("_workflow")
        app.workflow_state_manager.create.assert_awaited_once()
        create_kwargs = app.workflow_state_manager.create.await_args.kwargs
        assert create_kwargs["workflow_id"] == workflow_id
        assert create_kwargs["task"]["workflow_name"] == "my-batch"
        assert create_kwargs["task"]["task_count"] == 2
        assert create_kwargs["repos"] == ["/repo/a", "/repo/b"]
        assert prefect.execute.await_count == 1
        assert agno.execute.await_count == 1
        assert app.workflow_state_manager.add_result.await_count == 2
        recorded = [
            call.args[1]
            for call in app.workflow_state_manager.add_result.await_args_list
        ]
        assert [entry["task_id"] for entry in recorded] == ["t1", "t2"]
        assert [entry["adapter"] for entry in recorded] == ["prefect", "agno"]
        adapter_state_calls = (
            app.workflow_state_manager.update_adapter_state.await_args_list
        )
        assert {call.kwargs["adapter_type"] for call in adapter_state_calls} == {
            "prefect",
            "agno",
        }
        final_update = app.workflow_state_manager.update.await_args_list[-1].kwargs
        assert final_update["status"] == "completed"

    async def test_batch_falls_back_per_task(self) -> None:
        failing = AsyncMock()
        failing.execute = AsyncMock(side_effect=RuntimeError("boom"))
        good = AsyncMock()
        good.execute = AsyncMock(return_value={"execution_id": "ok"})
        app = _batch_app({"prefect": failing, "agno": good})

        await execute_workflow_batch(app, [_envelope("t1")])

        assert failing.execute.await_count == 1
        assert good.execute.await_count == 1
        entry = app.workflow_state_manager.add_result.await_args.args[1]
        assert entry["adapter"] == "agno"
        assert entry["fallback_chain"] == ["prefect", "agno"]

    async def test_batch_failure_marks_failed_and_raises(self) -> None:
        failing = AsyncMock()
        failing.execute = AsyncMock(side_effect=RuntimeError("all down"))
        app = _batch_app({"prefect": failing})

        with pytest.raises(ConfigurationError, match="All adapters failed for task t1"):
            await execute_workflow_batch(app, [_envelope("t1")])

        app.workflow_state_manager.add_error.assert_awaited_once()
        failed_update = next(
            call.kwargs
            for call in app.workflow_state_manager.update.await_args_list
            if call.kwargs.get("status") == "failed"
        )
        assert "Workflow execution failed" in failed_update["error"]

    async def test_batch_unexpected_error_propagates(self) -> None:
        buggy = AsyncMock()
        buggy.execute = AsyncMock(side_effect=ZeroDivisionError("bug"))
        app = _batch_app({"prefect": buggy})

        with pytest.raises(ZeroDivisionError, match="bug"):
            await execute_workflow_batch(app, [_envelope("t1")])

    async def test_empty_batch_creates_one_record(self) -> None:
        app = _batch_app({})

        workflow_id = await execute_workflow_batch(app, [])

        assert workflow_id.endswith("_workflow")
        app.workflow_state_manager.create.assert_awaited_once()
        final_update = app.workflow_state_manager.update.await_args_list[-1].kwargs
        assert final_update["status"] == "completed"


class TestGetWorkflowStatus:
    async def test_found_and_not_found(self) -> None:
        app = _make_mock_app()
        app.workflow_state_manager.get = AsyncMock(return_value={"workflow_id": "wf-1"})
        assert await get_workflow_status(app, "wf-1") == {"workflow_id": "wf-1"}

        app.workflow_state_manager.get = AsyncMock(return_value=None)
        with pytest.raises(ConfigurationError, match="not found"):
            await get_workflow_status(app, "missing")


class TestCancelWorkflow:
    async def test_cancel_updates_state_only(self) -> None:
        adapter = MagicMock()
        adapter.cancel_workflow = AsyncMock()
        app = _batch_app({"agno": adapter})
        app.workflow_state_manager.get = AsyncMock(return_value={"workflow_id": "wf-3"})

        assert await cancel_workflow(app, "wf-3") is True

        kwargs = app.workflow_state_manager.update.await_args.kwargs
        assert kwargs["status"] == "cancelled"
        assert "cancelled_at" in kwargs
        adapter.cancel_workflow.assert_not_awaited()

    async def test_cancel_missing_raises(self) -> None:
        app = _make_mock_app()
        app.workflow_state_manager.get = AsyncMock(return_value=None)

        with pytest.raises(ConfigurationError, match="not found"):
            await cancel_workflow(app, "missing")
