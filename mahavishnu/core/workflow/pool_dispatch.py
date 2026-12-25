"""Pool-dispatch workflow records — workflow identity for the pool lane.

A pool dispatch writes one record per workflow under the substrate
namespace ``pool-dispatch/v1/{workflow_id}/``. One dict insert per
dispatch, no whole-document rewrite, no lock: this is the pool lane's
half of the workflow identity Phase 5 gives it, and it is deliberately
*not* written to ``StateManager``'s whole-file store (the engine lane's
store).

The record carries the fields ``mahavishnu_get_workflow_status`` reads
(``task.type``, ``results``, terminal ``status``), plus a **redacted
summary** of the dispatch: prompt length, prompt digest, task class and
caller kind. The prompt itself is never persisted — it routinely carries
repo contents, diffs and file bodies.

The id is validated with :func:`mahavishnu.core.workflow.id_guard.validate_workflow_id`
before it is spliced into the key path, and minted by
:func:`mint_pool_workflow_id` (``wf_<hex>_pool_dispatch``), which is
pattern-safe under the shared two-repo workflow-id contract.
"""

from __future__ import annotations

from collections import OrderedDict
from datetime import UTC, datetime
import hashlib
import threading
from typing import Any, Final
from uuid import uuid4

from oneiric.core.logging import get_logger

from mahavishnu.core import substrate  # req: REQ-SUBSTR-001
from mahavishnu.core.status import ExecutionLifecycle
from mahavishnu.core.workflow.id_guard import validate_workflow_id

logger = get_logger(__name__)

#: Substrate namespace for per-dispatch pool workflow records.
POOL_DISPATCH_NAMESPACE: Final[str] = "pool-dispatch/v1/"

#: The workflow task type a pool dispatch reports. Also the routing-decision
#: audit's ``task_class`` once a dispatch task carries ``type``.
POOL_DISPATCH_TASK_TYPE: Final[str] = "pool_dispatch"

#: Lifetime of a pool dispatch record, in seconds. The record is bounded so
#: the substrate namespace does not grow without limit across dispatches.
POOL_DISPATCH_RECORD_TTL_SECONDS: Final[int] = 24 * 60 * 60

#: Terminal status reported for a dispatch rejected before it started.
POOL_DISPATCH_REJECTED_STATUS: Final[str] = "rejected"

#: How much of a pool error is kept in the record. Errors are diagnostic, not
#: payloads; a bounded string cannot smuggle a whole prompt into the record.
_MAX_ERROR_CHARS: Final[int] = 500

#: Bounded in-process ledger for dispatches rejected BEFORE they started.
#:
#: Rejected dispatches must NOT write a record (no substrate write, no
#: state-store rewrite): minting an id is free, and a refusal never
#: dispatched any work. The ledger still lets ``get_workflow_status``
#: answer a rejected id with a terminal status instead of ``not_found``.
#: It is bounded like the KV store so it cannot grow without limit.
_REJECTED_LEDGER_LIMIT: Final[int] = 1024
_rejected_dispatches: OrderedDict[str, dict[str, Any]] = OrderedDict()
_rejected_lock = threading.Lock()


def pool_dispatch_key(workflow_id: str) -> str:
    """Return the substrate key for ``workflow_id``'s pool-dispatch record."""
    return f"{POOL_DISPATCH_NAMESPACE}{workflow_id}/"


def mint_pool_workflow_id() -> str:
    """Mint a workflow id for a pool dispatch.

    Shape ``wf_<8 hex>_pool_dispatch`` — matches the engine lane's
    ``wf_<hex>_<routing_type>`` shape and the shared two-repo pattern
    ``^[A-Za-z0-9._-]{1,128}$`` with no dot-segment. Any shape change
    requires a coordinated session-buddy change.
    """
    return f"wf_{uuid4().hex[:8]}_{POOL_DISPATCH_TASK_TYPE}"


def prompt_summary(prompt: str, *, task_class: str, caller_kind: str) -> dict[str, Any]:
    """Return the redacted summary persisted for a pool dispatch.

    The prompt is reduced to its length and SHA-256 digest; it is never
    stored verbatim.
    """
    return {
        "prompt_length": len(prompt),
        "prompt_digest": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        "task_class": task_class,
        "caller_kind": caller_kind,
    }


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _task_record(summary: dict[str, Any]) -> dict[str, Any]:
    return {"type": POOL_DISPATCH_TASK_TYPE, **summary}


def write_pool_dispatch_record(workflow_id: str, record: dict[str, Any]) -> bool:
    """Write ``record`` at ``pool-dispatch/v1/{workflow_id}/`` with a TTL.

    Validates the id BEFORE splicing it into the key path, exactly as an
    outcome writer must. An invalid id is logged and skipped rather than
    raising: a bad key must never reach the store, and the dispatch that
    already ran must not fail at its completion boundary because of it.
    """
    if not validate_workflow_id(workflow_id):
        logger.warning(
            "pool_dispatch_record_invalid_workflow_id",
            extra={"workflow_id_length": len(workflow_id)},
        )
        return False
    payload = {"workflow_id": workflow_id, "id": workflow_id, **record}
    with _rejected_lock:
        _rejected_dispatches.pop(workflow_id, None)
    return substrate.put(
        pool_dispatch_key(workflow_id),
        payload,
        ttl=POOL_DISPATCH_RECORD_TTL_SECONDS,
    )


def record_pool_dispatch_rejected(
    workflow_id: str,
    *,
    reason: str,
    summary: dict[str, Any],
    created_at: str | None = None,
) -> bool:
    """Remember the terminal status for a dispatch rejected before it started.

    **No record is written** — not to the state store and not to the
    substrate: the dispatch never started, so there is no dispatch record
    to write. A bounded in-process ledger carries the terminal
    ``rejected`` status (with its ``reason`` and redacted summary) so
    ``get_workflow_status`` answers "rejected", not ``not_found`` (which
    reads as "never existed"). An invalid id is logged and skipped.
    """
    if not validate_workflow_id(workflow_id):
        logger.warning(
            "pool_dispatch_rejection_invalid_workflow_id",
            extra={"workflow_id_length": len(workflow_id)},
        )
        return False
    now = _now_iso()
    record = {
        "workflow_id": workflow_id,
        "id": workflow_id,
        "status": POOL_DISPATCH_REJECTED_STATUS,
        "reason": reason,
        "task": _task_record(summary),
        "repos": [],
        "progress": 0,
        "results": [],
        "errors": [],
        "created_at": created_at or now,
        "updated_at": now,
        "completed_at": now,
        "execution_time_seconds": 0.0,
    }
    with _rejected_lock:
        _rejected_dispatches[workflow_id] = record
        _rejected_dispatches.move_to_end(workflow_id)
        while len(_rejected_dispatches) > _REJECTED_LEDGER_LIMIT:
            _rejected_dispatches.popitem(last=False)
    return True


def _terminal_status(pool_status: Any) -> str:
    """Map a pool result's status onto the workflow store's vocabulary."""
    value = str(pool_status or "").strip().lower()
    if value in {"completed", "success", "succeeded"}:
        return ExecutionLifecycle.COMPLETED.value
    if value == ExecutionLifecycle.TIMEOUT.value:
        return ExecutionLifecycle.TIMEOUT.value
    if value == ExecutionLifecycle.CANCELLED.value:
        return ExecutionLifecycle.CANCELLED.value
    if value == ExecutionLifecycle.PARTIAL.value:
        return ExecutionLifecycle.PARTIAL.value
    return ExecutionLifecycle.FAILED.value


def _result_entry(result: dict[str, Any]) -> dict[str, Any]:
    """The redacted result entry recorded for one pool dispatch.

    The worker's ``output`` is deliberately omitted: it can echo the
    prompt, and the summary rule is that the record never holds the
    prompt or its contents.
    """
    entry: dict[str, Any] = {}
    for key in (
        "pool_id",
        "worker_id",
        "status",
        "exit_code",
        "duration",
        "duration_seconds",
    ):
        value = result.get(key)
        if value is not None:
            entry[key] = value
    return entry


def record_pool_dispatch_result(
    workflow_id: str,
    result: dict[str, Any],
    *,
    summary: dict[str, Any],
    repos: list[str],
    created_at: str,
    execution_time_seconds: float,
) -> bool:
    """Write the terminal pool-dispatch record for a completed dispatch."""
    now = _now_iso()
    status = _terminal_status(result.get("status"))
    errors: list[dict[str, Any]] = []
    error = result.get("error")
    if error:
        errors.append({"error": str(error)[:_MAX_ERROR_CHARS]})
    elif status != ExecutionLifecycle.COMPLETED.value:
        errors.append({"error": f"pool reported status {result.get('status')!r}"})
    record: dict[str, Any] = {
        "status": status,
        "task": _task_record(summary),
        "repos": list(repos),
        "progress": 100,
        "results": [_result_entry(result)],
        "errors": errors,
        "created_at": created_at,
        "updated_at": now,
        "completed_at": now,
        "execution_time_seconds": round(max(0.0, execution_time_seconds), 6),
    }
    pool_id = result.get("pool_id")
    if isinstance(pool_id, str):
        record["pool_id"] = pool_id
    return write_pool_dispatch_record(workflow_id, record)


def record_pool_dispatch_failure(
    workflow_id: str,
    *,
    status: str,
    reason: str,
    summary: dict[str, Any],
    created_at: str,
    execution_time_seconds: float,
    repos: list[str] | None = None,
) -> bool:
    """Write the terminal record when a dispatch raised before a result."""
    now = _now_iso()
    terminal = _terminal_status(status)
    return write_pool_dispatch_record(
        workflow_id,
        {
            "status": terminal,
            "reason": reason,
            "task": _task_record(summary),
            "repos": list(repos or []),
            "progress": 100,
            "results": [],
            "errors": [{"error": reason[:_MAX_ERROR_CHARS]}],
            "created_at": created_at,
            "updated_at": now,
            "completed_at": now,
            "execution_time_seconds": round(max(0.0, execution_time_seconds), 6),
        },
    )


async def read_pool_dispatch_record(workflow_id: str) -> dict[str, Any] | None:
    """Read the pool-dispatch record for ``workflow_id``, or ``None``.

    Substrate first (accepted dispatches), then the bounded in-process
    rejection ledger (dispatches refused before they started). An invalid
    id reads as absent without touching the substrate.
    """
    if not validate_workflow_id(workflow_id):
        return None
    payload = await substrate.get(pool_dispatch_key(workflow_id))
    if isinstance(payload, dict):
        return payload
    with _rejected_lock:
        rejected = _rejected_dispatches.get(workflow_id)
        return dict(rejected) if rejected is not None else None


def list_pool_dispatch_records() -> list[dict[str, Any]]:
    """Every live pool-dispatch record, for ``aggregate_results`` surfacing."""
    records = substrate.list_prefix(POOL_DISPATCH_NAMESPACE)
    return [record for record in records if isinstance(record, dict)]


__all__ = [
    "POOL_DISPATCH_NAMESPACE",
    "POOL_DISPATCH_RECORD_TTL_SECONDS",
    "POOL_DISPATCH_REJECTED_STATUS",
    "POOL_DISPATCH_TASK_TYPE",
    "list_pool_dispatch_records",
    "mint_pool_workflow_id",
    "pool_dispatch_key",
    "prompt_summary",
    "read_pool_dispatch_record",
    "record_pool_dispatch_failure",
    "record_pool_dispatch_rejected",
    "record_pool_dispatch_result",
    "write_pool_dispatch_record",
]
