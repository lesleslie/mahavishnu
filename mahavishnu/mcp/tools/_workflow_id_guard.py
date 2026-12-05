"""Conservative path-traversal guard for caller-supplied workflow IDs.

Caller-provided ``workflow_id`` is spliced into
``f"workflow-results/{workflow_id}/"`` by the workflow-outcome reader
(``mahavishnu.mcp.tools.workflow_tools.workflow_get_outcome``), so it
MUST match a conservative identifier pattern before touching MCP. On
mismatch, callers should return
``{"workflow_id": workflow_id, "status": "invalid_workflow_id"}`` so MCP
callers see a consistent error shape and MCP is never touched with a
tainted key.

Mirrors the legacy ``uuid4()`` shape: 1-128 chars, alphanumeric plus dot,
dash, and underscore. Anything outside this regex must be rejected BEFORE
the value is spliced into a MCP key path, otherwise a caller can read
or write ``workflow-results/../../etc/...`` on the persist layer.
"""

from __future__ import annotations

import re

WORKFLOW_ID_PATTERN: re.Pattern[str] = re.compile(r"^[A-Za-z0-9._-]{1,128}$")

#: Path-traversal segments. The character class above admits "." and
#: ".." — both match it — but a workflow id is spliced into a substrate
#: key path (``workflow-results/{workflow_id}/``), where a dot-segment
#: would traverse out of it. They are rejected separately.
#:
#: The same rule is applied on the session-buddy side, which is the
#: other end of the contract:
#: ``session_buddy.mcp.tools.tasks_models.WORKFLOW_ID_FORBIDDEN_SEGMENTS``.
FORBIDDEN_WORKFLOW_ID_SEGMENTS = frozenset({".", ".."})


def validate_workflow_id(workflow_id: str) -> bool:
    """Return True iff ``workflow_id`` is a safe MCP key fragment.

    ``fullmatch`` rather than ``match``: the pattern is anchored with
    ``$``, which Python also accepts immediately before a trailing
    newline, so ``re.match`` would let ``"wf_abc\\n"`` through — and
    that value is spliced into a key path.
    """
    if workflow_id in FORBIDDEN_WORKFLOW_ID_SEGMENTS:
        return False
    return bool(WORKFLOW_ID_PATTERN.fullmatch(workflow_id))


def validate_approval_id(approval_id: str) -> bool:
    """Check ``approval_id`` against the per-id allowlist pattern.

    Mirrors :func:`validate_workflow_id`. Used at the read path in
    :func:`mahavishnu.cli.approval_cli.list_approval_history` before
    splicing into ``f"approval-history/{approval_id}/"``.

    The producer side is server-generated (see
    :mod:`mahavishnu.core.approval_manager`); this guard exists so the
    consumer side rejects caller-supplied traversal attempts before the
    value reaches the MCP key path.
    """
    return bool(WORKFLOW_ID_PATTERN.match(approval_id))


#: The dot-segment rule, under the name the webhook contract uses. Same
#: set, same reason: the pattern's character class admits ``.`` and
#: ``..``, and a dot-segment spliced into a key path traverses out of it.
FORBIDDEN_WEBHOOK_ID_SEGMENTS: frozenset[str] = FORBIDDEN_WORKFLOW_ID_SEGMENTS


def validate_webhook_id(webhook_id: str) -> bool:
    """Check ``webhook_id`` against the per-id allowlist pattern.

    Mirrors :func:`validate_workflow_id` exactly: the pattern is matched
    with ``fullmatch`` rather than ``match`` — ``$`` also matches just
    before a trailing newline, so ``match`` would let ``"evt\\n"``
    through, and that value is spliced into a key path — and the
    dot-segments are rejected separately, because the character class
    admits both.

    Used at **both** ends of the durable-webhook contract: the read
    path in :func:`mahavishnu.webhooks.replay.webhook_replay` and the
    write path in :func:`mahavishnu.webhooks.receiver.receive_webhook`.
    The id is caller-supplied on both sides — the producer takes it from
    the inbound payload, not from a server-generated value — so a guard
    on one side only would let a caller write a record that the
    sanctioned reader refuses to read, and would write a key whose
    shape depends on what the caller typed.
    """
    if webhook_id in FORBIDDEN_WEBHOOK_ID_SEGMENTS:
        return False
    return bool(WORKFLOW_ID_PATTERN.fullmatch(webhook_id))


# Back-compat aliases preserved so existing call sites keep compiling during
# the extraction window. New code should import ``WORKFLOW_ID_PATTERN``,
# ``validate_workflow_id``, ``validate_approval_id``, and
# ``validate_webhook_id`` from this module directly.
_WORKFLOW_ID_PATTERN = WORKFLOW_ID_PATTERN
_validate_workflow_id = validate_workflow_id
