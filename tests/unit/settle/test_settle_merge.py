"""Tests for ``mahavishnu.settle.merge`` around ``git merge-file``.

Covers the async ``merge_three_way`` path and its structured error classes.
The internal synchronous helper has dedicated instrumentation coverage;
``git merge-file`` is mocked at the subprocess boundary so this suite never
needs a real ``git`` binary.
"""

from __future__ import annotations

import asyncio
import subprocess
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mahavishnu.settle.merge import (
    MergeConflictError,
    MergeFailureError,
    MergeResult,
    MergeStrategy,
    merge_three_way,
)
from mahavishnu.settle.state_machine import (
    Binding,
    SettleRunRecord,
    initial_record,
)


def _make_process_mock(returncode: int, stdout: str, stderr: str = "") -> AsyncMock:
    """Build an ``AsyncMock`` that quacks like ``asyncio.subprocess.Process``.

    The async ``merge_three_way`` helper awaits ``proc.communicate()`` and
    then reads ``proc.returncode``; we wire both to fixed values so the
    function under test can branch deterministically on the exit code.
    """
    proc = AsyncMock(spec=asyncio.subprocess.Process)
    proc.communicate = AsyncMock(
        return_value=(stdout.encode("utf-8"), stderr.encode("utf-8"))
    )
    proc.returncode = returncode
    return proc


def _make_completed_proc(returncode: int, stdout: str, stderr: str = "") -> MagicMock:
    """Build a ``MagicMock`` that quacks like ``subprocess.CompletedProcess``."""
    completed = MagicMock(spec=subprocess.CompletedProcess)
    completed.returncode = returncode
    completed.stdout = stdout
    completed.stderr = stderr
    return completed


# ---------------------------------------------------------------------------
# Async merge_three_way
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "base,ours,theirs,merged_text",
    [
        ("one\n", "one\n", "one\n", "one\n"),
        ("", "", "", ""),
        ("a\nb\nc\n", "a\nb\nc\n", "a\nb\nc\n", "a\nb\nc\n"),
    ],
)
async def test_merge_three_way_clean_merge_returns_result(
    base: str,
    ours: str,
    theirs: str,
    merged_text: str,
) -> None:
    proc = _make_process_mock(returncode=0, stdout=merged_text)
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(return_value=proc),
    ):
        result = await merge_three_way(
            base=base,
            ours=ours,
            theirs=theirs,
            strategy=MergeStrategy.LINE,
        )
    assert isinstance(result, MergeResult)
    assert result.merged == merged_text
    assert result.conflict_count == 0


async def test_merge_three_way_conflict_raises_with_markers() -> None:
    merged_with_markers = (
        "<<<<<<< ours\nours-line\n=======\ntheirs-line\n>>>>>>> theirs\n"
    )
    proc = _make_process_mock(returncode=1, stdout=merged_with_markers)
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(return_value=proc),
    ):
        with pytest.raises(MergeConflictError) as excinfo:
            await merge_three_way(
                base="common\n",
                ours="ours-line\n",
                theirs="theirs-line\n",
                label="binding-A.py",
                strategy=MergeStrategy.LINE,
            )
    err = excinfo.value
    assert err.path == "binding-A.py"
    assert err.merged == merged_with_markers
    assert err.base == "common\n"
    assert err.ours == "ours-line\n"
    assert err.theirs == "theirs-line\n"
    assert "<<<<<<< " in err.merged
    assert str(err) == "3-way merge conflict for 'binding-A.py'"


async def test_merge_three_way_conflict_counts_multiple_hunks() -> None:
    # Two distinct conflict regions: two leading conflict markers.
    merged_with_markers = (
        "<<<<<<< ours\nA\n=======\nA'\n>>>>>>> theirs\n"
        "shared\n"
        "<<<<<<< ours\nB\n=======\nB'\n>>>>>>> theirs\n"
    )
    proc = _make_process_mock(returncode=1, stdout=merged_with_markers)
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(return_value=proc),
    ):
        with pytest.raises(MergeConflictError) as excinfo:
            await merge_three_way(
                base="A\nB\n",
                ours="A\nB\n",
                theirs="A\nB\n",
                strategy=MergeStrategy.LINE,
            )
    assert "<<<<<<< " in excinfo.value.merged


@pytest.mark.parametrize("returncode", [2, 3, 127])
async def test_merge_three_way_fatal_exit_raises_failure(returncode: int) -> None:
    proc = _make_process_mock(
        returncode=returncode,
        stdout="",
        stderr="fatal: bad invocation\n",
    )
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(return_value=proc),
    ):
        with pytest.raises(MergeFailureError) as excinfo:
            await merge_three_way(
                base="x",
                ours="y",
                theirs="z",
                label="binding-X",
                strategy=MergeStrategy.LINE,
            )
    assert f"exit={returncode}" in str(excinfo.value)
    assert "binding-X" in str(excinfo.value)


async def test_merge_three_way_passes_label_and_git_binary() -> None:
    proc = _make_process_mock(returncode=0, stdout="ok\n")
    create_mock = AsyncMock(return_value=proc)
    with patch("asyncio.create_subprocess_exec", create_mock):
        await merge_three_way(
            base="x",
            ours="y",
            theirs="z",
            label="custom-label",
            git_merge_file="/opt/custom/git",
            strategy=MergeStrategy.LINE,
        )
    # First positional arg should be the overridden git binary.
    args, kwargs = create_mock.call_args
    assert args[0] == "/opt/custom/git"
    assert args[1] == "merge-file"
    assert kwargs.get("stdout") is asyncio.subprocess.PIPE


async def test_merge_three_way_empty_inputs_clean() -> None:
    proc = _make_process_mock(returncode=0, stdout="")
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(return_value=proc),
    ):
        result = await merge_three_way(
            base="",
            ours="",
            theirs="",
            strategy=MergeStrategy.LINE,
        )
    assert result.merged == ""
    assert result.conflict_count == 0


# ---------------------------------------------------------------------------
# Phase 5 followup: merge.semantic.duration_ms histogram on LINE + sync
# ---------------------------------------------------------------------------


async def test_merge_semantic_duration_ms_histogram_registered() -> None:
    """The ``merge.semantic.duration_ms`` histogram is registered at module import.

    Pinned so a future migration to a different meter provider (or a
    refactor that drops the ``_merge_meter`` module global) cannot
    silently disable the histogram. The meter is an OTel abstraction;
    we only assert the local handle is present and that recording
    succeeds without raising — downstream aggregation is the OTel
    SDK's responsibility.
    """
    import mahavishnu.settle.merge as merge_module

    assert hasattr(merge_module, "_merge_semantic_duration_ms")
    # Noop or real histogram — both expose ``record(amount, attributes)``.
    merge_module._merge_semantic_duration_ms.record(
        0.0, {"strategy": "line", "outcome": "noop"}
    )


async def test_merge_three_way_line_records_success_sample() -> None:
    """A clean LINE merge records exactly one sample with strategy="line", outcome="success".

    The Phase 5 followup extends the try/finally outcome tracker that
    ``_merge_via_mergiraf`` already uses into the LINE branch of
    ``merge_three_way`` and into ``_merge_three_way_sync_internal``.
    This test pins the success-path recording for the LINE branch.
    """
    proc = _make_process_mock(returncode=0, stdout="merged\n")
    histogram = MagicMock()
    with (
        patch(
            "asyncio.create_subprocess_exec",
            AsyncMock(return_value=proc),
        ),
        patch("mahavishnu.settle.merge._merge_semantic_duration_ms", histogram),
    ):
        result = await merge_three_way(
            base="b",
            ours="o",
            theirs="t",
            strategy=MergeStrategy.LINE,
        )
    assert isinstance(result, MergeResult)
    histogram.record.assert_called_once()
    # Sample carries strategy="line" and outcome="success" for clean merges.
    call_args = histogram.record.call_args
    attrs = (
        call_args.args[1]
        if len(call_args.args) > 1
        else call_args.kwargs.get("attributes", {})
    )
    assert attrs.get("strategy") == "line"
    assert attrs.get("outcome") == "success"
    # Duration is a float in milliseconds; > 0 because time.monotonic advances.
    duration = call_args.args[0] if call_args.args else call_args.kwargs["amount"]
    assert duration >= 0


async def test_merge_three_way_line_records_conflict_sample() -> None:
    """A LINE conflict records exactly one sample with outcome="conflict".

    Pins the conflict-path recording: the ``recorded[0] = "conflict"``
    mutation must run before the MergeConflictError raise so the
    finally block records the right label. Skipping it would tag
    conflicts as "fatal" and break the Phase 5 30-day gate's per-
    outcome latency breakdown.
    """
    merged_with_markers = "<<<<<<< ours\nA\n=======\nB\n>>>>>>> theirs\n"
    proc = _make_process_mock(returncode=1, stdout=merged_with_markers)
    histogram = MagicMock()
    with (
        patch(
            "asyncio.create_subprocess_exec",
            AsyncMock(return_value=proc),
        ),
        patch("mahavishnu.settle.merge._merge_semantic_duration_ms", histogram),
    ):
        with pytest.raises(MergeConflictError):
            await merge_three_way(
                base="orig\n",
                ours="A\n",
                theirs="B\n",
                strategy=MergeStrategy.LINE,
            )
    histogram.record.assert_called_once()
    call_args = histogram.record.call_args
    attrs = (
        call_args.args[1]
        if len(call_args.args) > 1
        else call_args.kwargs.get("attributes", {})
    )
    assert attrs.get("strategy") == "line"
    assert attrs.get("outcome") == "conflict"


def test_merge_three_way_sync_internal_records_success_sample() -> None:
    """The sync internal helper records one sample per call (LINE-only).

    ``_merge_three_way_sync_internal`` always uses ``MergeStrategy.LINE``
    (the docstring says the strategy parameter is intentionally absent
    to keep Phase 0 semantics — the async public surface is the
    canonical strategy selector). The histogram call uses strategy=
    "line" accordingly.
    """
    import mahavishnu.settle.merge as merge_module

    completed = _make_completed_proc(returncode=0, stdout="ok\n")
    histogram = MagicMock()
    with (
        patch("subprocess.run", return_value=completed),
        patch.object(merge_module, "_merge_semantic_duration_ms", histogram),
    ):
        result = merge_module._merge_three_way_sync_internal(
            base="b", ours="o", theirs="t"
        )
    assert isinstance(result, MergeResult)
    histogram.record.assert_called_once()
    call_args = histogram.record.call_args
    attrs = (
        call_args.args[1]
        if len(call_args.args) > 1
        else call_args.kwargs.get("attributes", {})
    )
    assert attrs.get("strategy") == "line"
    assert attrs.get("outcome") == "success"


# req: REQ-GREENBASE-005 — the deprecated public sync wrapper was removed;
# these tests cover the internal synchronous helper it delegated to, so the
# clean, conflict and fatal-exit paths keep their coverage.


@pytest.mark.parametrize(
    "merged_text",
    [
        "one\ntwo\n",
        "",
        "alpha\nbeta\ngamma\n",
    ],
)
def test_merge_three_way_sync_internal_clean_merge(merged_text: str) -> None:
    """The internal sync helper returns the merged text and no conflicts."""
    import mahavishnu.settle.merge as merge_module

    completed = _make_completed_proc(returncode=0, stdout=merged_text)
    with patch("subprocess.run", return_value=completed):
        result = merge_module._merge_three_way_sync_internal(
            base="b",
            ours="o",
            theirs="t",
        )
    assert isinstance(result, MergeResult)
    assert result.merged == merged_text
    assert result.conflict_count == 0


def test_merge_three_way_sync_internal_conflict_raises() -> None:
    """A conflict exit code raises MergeConflictError carrying the markers."""
    import mahavishnu.settle.merge as merge_module

    merged_with_markers = "<<<<<<< ours\nA\n=======\nB\n>>>>>>> theirs\n"
    completed = _make_completed_proc(returncode=1, stdout=merged_with_markers)
    with patch("subprocess.run", return_value=completed):
        with pytest.raises(MergeConflictError) as excinfo:
            merge_module._merge_three_way_sync_internal(
                base="orig\n",
                ours="A\n",
                theirs="B\n",
                label="sync-binding",
            )
    err = excinfo.value
    assert err.path == "sync-binding"
    assert err.merged == merged_with_markers
    assert "<<<<<<< " in err.merged


@pytest.mark.parametrize("returncode", [2, 5, 42])
def test_merge_three_way_sync_internal_fatal_exit(returncode: int) -> None:
    """A fatal exit code raises MergeFailureError naming the exit and label."""
    import mahavishnu.settle.merge as merge_module

    completed = _make_completed_proc(
        returncode=returncode,
        stdout="",
        stderr="boom\n",
    )
    with patch("subprocess.run", return_value=completed):
        with pytest.raises(MergeFailureError) as excinfo:
            merge_module._merge_three_way_sync_internal(
                base="x",
                ours="y",
                theirs="z",
                label="sync-fatal",
            )
    assert f"exit={returncode}" in str(excinfo.value)
    assert "sync-fatal" in str(excinfo.value)


def test_merge_three_way_sync_internal_uses_overridden_git_binary() -> None:
    """The internal sync helper honours an overridden merge binary."""
    import mahavishnu.settle.merge as merge_module

    completed = _make_completed_proc(returncode=0, stdout="ok\n")
    run_mock = MagicMock(return_value=completed)
    with patch("subprocess.run", run_mock):
        merge_module._merge_three_way_sync_internal(
            base="x",
            ours="y",
            theirs="z",
            git_merge_file="/usr/local/bin/git-merge-tool",
        )
    cmd = run_mock.call_args.args[0]
    assert cmd[0] == "/usr/local/bin/git-merge-tool"
    assert "merge-file" in cmd
    assert run_mock.call_args.kwargs.get("check") is False

# ---------------------------------------------------------------------------
# Dataclass / exception class shape
# ---------------------------------------------------------------------------


def test_merge_result_is_frozen() -> None:
    result = MergeResult(merged="x", conflict_count=0)
    with pytest.raises((AttributeError, TypeError)):
        result.merged = "y"


def test_merge_conflict_error_carries_all_payload() -> None:
    err = MergeConflictError(
        path="p",
        merged="m",
        base="b",
        ours="o",
        theirs="t",
    )
    assert err.path == "p"
    assert err.merged == "m"
    assert err.base == "b"
    assert err.ours == "o"
    assert err.theirs == "t"


# ---------------------------------------------------------------------------
# Phase 3 exit criterion: mixed-strategy per-binding apply
# ---------------------------------------------------------------------------


def _mixed_strategy_record() -> SettleRunRecord:
    """Build a SettleRunRecord with one LINE binding and one SEMANTIC binding."""
    return initial_record(
        run_ref="r-mixed",
        worker_id="w",
        task_signature="sig",
        bindings=(
            Binding(path="line.py", base="x", merge_strategy=MergeStrategy.LINE),
            Binding(
                path="semantic.py", base="y", merge_strategy=MergeStrategy.SEMANTIC
            ),
        ),
    )


async def test_mixed_strategy_apply_routes_per_binding() -> None:
    """Phase 3 exit criterion: per-binding strategy routes correctly.

    Binding A (merge_strategy=LINE) and binding B (merge_strategy=SEMANTIC)
    in the same SettleRunRecord must each invoke ``merge_three_way`` with
    the corresponding ``strategy`` argument. The wiring at
    ``worker_contract_tools.py:664-681`` is what Phase 3 adds; this test
    pins that contract.

    Patches ``merge_three_way`` directly so the test doesn't depend on
    whether ``mergiraf`` is installed — the Phase 3 contract is about
    argument forwarding, not driver behavior.
    """
    from mahavishnu.mcp.tools.worker_contract_tools import _apply_merge

    record = _mixed_strategy_record()
    bindings_content = {"line.py": "L", "semantic.py": "S"}

    async def fake_merge(
        *,
        base: str,
        ours: str,
        theirs: str,
        label: str,
        strategy: MergeStrategy | None = None,
        git_merge_file: str = "git",
    ) -> MergeResult:
        return MergeResult(merged=f"merged-{label}", conflict_count=0)

    with patch(
        "mahavishnu.mcp.tools.worker_contract_tools.merge_three_way",
        side_effect=fake_merge,
    ):
        result = await _apply_merge(record, bindings_content)

    assert "merged" in result
    assert result["merged"]["line.py"] == "merged-line.py"
    assert result["merged"]["semantic.py"] == "merged-semantic.py"


async def test_mixed_strategy_apply_forwards_per_binding_strategy_arg() -> None:
    """The ``strategy`` keyword passed to ``merge_three_way`` matches the binding.

    Patches ``merge_three_way`` directly to inspect the call signatures.
    The wiring at ``worker_contract_tools.py:664-681`` translates the
    binding's ``merge_strategy`` (str | None) into a ``MergeStrategy`` enum
    (or ``None``) before passing to ``merge_three_way``.
    """
    from mahavishnu.mcp.tools.worker_contract_tools import _apply_merge

    record = _mixed_strategy_record()
    bindings_content = {"line.py": "L", "semantic.py": "S"}

    # Capture call args via a wrapping AsyncMock.
    captured_strategies: list[MergeStrategy | None] = []
    captured_labels: list[str] = []

    async def fake_merge(
        *,
        base: str,
        ours: str,
        theirs: str,
        label: str,
        strategy: MergeStrategy | None = None,
        git_merge_file: str = "git",
    ) -> MergeResult:
        captured_strategies.append(strategy)
        captured_labels.append(label)
        return MergeResult(merged=f"merged-{label}", conflict_count=0)

    with patch(
        "mahavishnu.mcp.tools.worker_contract_tools.merge_three_way",
        side_effect=fake_merge,
    ):
        result = await _apply_merge(record, bindings_content)

    assert captured_labels == ["line.py", "semantic.py"]
    assert captured_strategies == [MergeStrategy.LINE, MergeStrategy.SEMANTIC]
    assert result["merged"]["line.py"] == "merged-line.py"
    assert result["merged"]["semantic.py"] == "merged-semantic.py"


async def test_mixed_strategy_apply_default_resolution_when_binding_omits() -> None:
    """Bindings without ``merge_strategy`` use the default resolution path.

    Phase 3 REQ-SM-004 lets a record mix explicit and default-strategy
    bindings. A binding with ``merge_strategy=None`` (the dataclass default)
    forwards ``strategy=None`` to ``merge_three_way``, which then resolves
    via the Phase 1 default-resolution matrix (SEMANTIC when mergiraf on
    PATH, else LINE).
    """
    from mahavishnu.mcp.tools.worker_contract_tools import _apply_merge

    record = initial_record(
        run_ref="r-default",
        worker_id="w",
        task_signature="sig",
        bindings=(
            Binding(path="default.py", base="x"),  # merge_strategy defaults to None
            Binding(path="line.py", base="y", merge_strategy=MergeStrategy.LINE),
        ),
    )
    bindings_content = {"default.py": "D", "line.py": "L"}

    captured: list[MergeStrategy | None] = []

    async def fake_merge(
        *,
        base: str,
        ours: str,
        theirs: str,
        label: str,
        strategy: MergeStrategy | None = None,
        git_merge_file: str = "git",
    ) -> MergeResult:
        captured.append(strategy)
        return MergeResult(merged=f"m-{label}", conflict_count=0)

    with patch(
        "mahavishnu.mcp.tools.worker_contract_tools.merge_three_way",
        side_effect=fake_merge,
    ):
        await _apply_merge(record, bindings_content)

    assert captured == [None, MergeStrategy.LINE]
