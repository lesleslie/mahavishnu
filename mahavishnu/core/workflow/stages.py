"""Stage table and pure resolver for the on-demand workflow stage pilot.

The pilot defines one workflow, ``pax-then-local``, as data: each stage
names its position, the pool type and worker type it requires, and the
payload shape its worker contract expects. The ``pax`` stage runs on a
pool spawned with ``worker_type="terminal-pax"`` and takes a ``prompt``;
the ``local`` stage runs on a ``terminal-shepherd`` pool and takes an
``echo`` command carrying the explicit input text.

``resolve_stage`` is pure: it reads the table below and never touches a
pool or the store. An unknown workflow, an unknown stage, or a blank
input yields a structured error dict naming the stages that do exist, so
the caller dispatches nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
import shlex
from typing import Any, Literal

#: Upper bound for one stage task. Matches the worker manager's 300s
#: default so a hung worker cannot hold the MCP request open forever.
STAGE_TASK_TIMEOUT_SECONDS = 300.0

StagePayloadKind = Literal["prompt", "echo_command"]


@dataclass(frozen=True, slots=True)
class StageSpec:
    """One named stage of a defined workflow."""

    name: str
    index: int
    pool_type: str
    worker_type: str
    payload_kind: StagePayloadKind
    requires_text_input: bool = True


WORKFLOW_STAGES: dict[str, tuple[StageSpec, ...]] = {
    "pax-then-local": (
        StageSpec(
            name="pax",
            index=0,
            pool_type="mahavishnu",
            worker_type="terminal-pax",
            payload_kind="prompt",
        ),
        StageSpec(
            name="local",
            index=1,
            pool_type="mahavishnu",
            worker_type="terminal-shepherd",
            payload_kind="echo_command",
        ),
    ),
}


def workflow_stage_names(workflow: str) -> list[str]:
    """Return the stage names declared for ``workflow`` (empty if unknown)."""
    return [stage.name for stage in WORKFLOW_STAGES.get(workflow, ())]


def stage_count(workflow: str) -> int:
    """Return the number of stages declared for ``workflow``."""
    return len(WORKFLOW_STAGES.get(workflow, ()))


def _stage_error(
    *,
    error_code: str,
    error: str,
    workflow: str,
    stage: str,
    available_stages: list[str],
    available_workflows: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "status": "error",
        "error_code": error_code,
        "error": error,
        "workflow": workflow,
        "stage": stage,
        "available_stages": available_stages,
    }
    if available_workflows is not None:
        payload["available_workflows"] = available_workflows
    return payload


def resolve_stage(workflow: str, stage: str, text: str) -> StageSpec | dict[str, Any]:
    """Resolve ``(workflow, stage)`` and validate its explicit text input.

    Returns the matching :class:`StageSpec`, or a structured error dict
    that names the stages that exist. The workflow and stage are resolved
    before the input is checked, so an unknown name never masks a blank
    input (or the other way round) in a caller's error handling.
    """
    stages = WORKFLOW_STAGES.get(workflow)
    if stages is None:
        known = {
            name: [entry.name for entry in entries]
            for name, entries in WORKFLOW_STAGES.items()
        }
        all_stages = sorted(
            {entry.name for entries in WORKFLOW_STAGES.values() for entry in entries}
        )
        return _stage_error(
            error_code="unknown_workflow",
            error=(f"Unknown workflow {workflow!r}; known workflows: {sorted(known)}"),
            workflow=workflow,
            stage=stage,
            available_stages=all_stages,
            available_workflows=known,
        )

    names = [entry.name for entry in stages]
    matching = next((entry for entry in stages if entry.name == stage), None)
    if matching is None:
        return _stage_error(
            error_code="unknown_stage",
            error=(
                f"Unknown stage {stage!r} for workflow {workflow!r}; "
                f"available stages: {names}"
            ),
            workflow=workflow,
            stage=stage,
            available_stages=names,
        )

    if matching.requires_text_input and not text.strip():
        return _stage_error(
            error_code="blank_input",
            error=(
                f"Stage {stage!r} of workflow {workflow!r} requires "
                "non-blank explicit input text"
            ),
            workflow=workflow,
            stage=stage,
            available_stages=names,
        )

    return matching


def build_stage_task(stage: StageSpec, text: str) -> dict[str, Any]:
    """Build the single task payload for ``stage`` from explicit input text.

    The ``pax`` stage carries the text as the ``prompt`` field its
    one-shot worker requires. The ``local`` stage runs on a
    ``terminal-shepherd`` pool, whose contract is an ``echo`` command
    with ``shlex.quote``. Both payloads carry the stage task's
    ``timeout`` so a hung worker is bounded.
    """
    task: dict[str, Any] = {"timeout": STAGE_TASK_TIMEOUT_SECONDS}
    if stage.payload_kind == "echo_command":
        task["command"] = f"echo {shlex.quote(text)}"
    else:
        task["prompt"] = text
    return task
