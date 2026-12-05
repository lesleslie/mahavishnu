"""Durable webhook receiver.

Validates inbound webhook payloads against the locally-owned
:class:`mahavishnu.core.models.persistence.WebhookIngress` schema and
persists the typed record via :func:`mahavishnu.core.substrate.put` so
downstream consumers (M-WEBHOOK-DURABLE) can pick it up durably.

This module is intentionally separate from :mod:`mahavishnu.webhooks.router`
(OpenClaw-typed sweep / workflow endpoints) — the receiver accepts an
untyped JSON body, validates it against the cross-system durable schema,
and returns a 202 once the record is enqueued. The router keeps its
typed-Pydantic contract for OpenClaw's per-endpoint payload shapes.

The route requires the fleet's bearer credential, the same
``AuthDep`` → ``validate_auth`` dependency the OpenClaw webhook routes
carry, and it guards ``webhook_id`` against the key-fragment allowlist
the read path uses. The two halves of one contract have to agree on
what an id is, and an ingress that anyone can write to is not an
ingress.

Substrate contract: ``substrate.put(...)`` is synchronous at the call
boundary; internal async behavior (MemoryOutbox flush,
PostgresBackendLock resolution) is the substrate's concern and is
invisible to callers. See
``mcp/docs/specs/2026-08-10-substrate-call-boundary-contract.md``
for the cross-portfolio rationale.
"""

from __future__ import annotations

import os
from typing import Any

from fastapi import FastAPI, HTTPException, status
from fastapi.responses import JSONResponse
import msgspec
from oneiric.core.logging import get_logger

# req: REQ-SUBSTR-001
from mahavishnu.core import substrate
from mahavishnu.core._producer_metrics import COUNTERS
from mahavishnu.core.models.persistence import WebhookIngress
from mahavishnu.mcp.tools._workflow_id_guard import validate_webhook_id

# TC001 would move this into a TYPE_CHECKING block, but FastAPI resolves
# the annotation when it registers the route, and the name has to be
# reachable in the module globals at that moment.
from mahavishnu.webhooks.router import AuthDep  # noqa: TC001

# Producer name used for Prometheus label cardinality.
_PRODUCER_NAME = "webhook_receiver"


def _webhook_durable_v1_enabled() -> bool:
    """Read the WEBHOOK_DURABLE_V1_ENABLED feature flag (default true).

    Returns:
        ``False`` when the operator has set ``WEBHOOK_DURABLE_V1_ENABLED=false``
        (case-insensitive). All other values — including unset — resolve to
        ``True`` so existing deployments default to the durable path.
    """
    return os.environ.get("WEBHOOK_DURABLE_V1_ENABLED", "true").lower() != "false"


logger = get_logger(__name__)

app = FastAPI(
    title="Mahavishnu Webhook Receiver",
    description="Durable ingest endpoint for cross-system webhook payloads.",
    version="1.0.0",
)

# C-10 simplified ecosystem intake (REQ-016) — single endpoint, allowlist,
# JSON→sanitize→safe_publish. Mounted alongside the durable /webhook route
# so both surfaces share the same FastAPI app.
from mahavishnu.webhooks.ecosystem_intake import router as ecosystem_intake_router

app.include_router(ecosystem_intake_router)


# wired: FastAPI route registered on `app` via the @app.post(...) decorator
# immediately above. Mounted at POST /durable-webhooks/webhook by
# mahavishnu/webhooks/__init__.py::mount_durable_webhooks, which mounts
# `app` as a Starlette sub-app at /durable-webhooks on the parent
# FastAPI app. Covered by tests/unit/test_webhooks_mount.py. The audit's
# DECORATOR_REGISTRATION_PATTERN matches `app.command` / `tool` but not
# `app.post`, so it cannot see this wiring.
@app.post("/webhook", status_code=status.HTTP_202_ACCEPTED, response_model=None)
def receive_webhook(
    payload: dict[str, object],
    # req: REQ-WEBHOOK-004
    auth: AuthDep,
) -> JSONResponse | dict[str, str]:
    """Validate ``payload`` as a ``WebhookIngress`` and persist via the substrate.

    Returns:
        On the durable path: ``{"status": "accepted", "webhook_id": <id>}``.
        On the in-memory fallback path (``WEBHOOK_DURABLE_V1_ENABLED=false`` or
        ``mcp.put`` unbound): a 202 ``JSONResponse`` with
        ``{"status": "accepted_in_memory_only"}`` and a structured
        ``webhook_persistence_skipped`` warning log entry.

    Raises:
        HTTPException: 401 when the bearer credential is present but not
            accepted (raised by the ``AuthDep`` dependency, before this
            function runs). A **missing** ``Authorization`` header is
            FastAPI's own 422 — the header is declared required, so
            FastAPI's request-validation shape answers, not this
            handler's. 422 from this handler when the payload fails
            schema validation, or when its ``webhook_id`` is not a
            usable key fragment. The underlying
            :class:`msgspec.ValidationError` is logged with the
            ``invalid_webhook`` event key (no exception message in
            ``extra``).
    """
    try:
        validated: WebhookIngress = msgspec.convert(payload, WebhookIngress)  # ty: ignore[invalid-assignment]
    except msgspec.ValidationError:
        logger.warning(
            "invalid_webhook",
            extra={"source": _safe_source(payload)},
        )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "error_code": "WEBHOOK_VALIDATION_ERROR",
                "message": "payload failed WebhookIngress validation",
            },
        ) from None

    # The registry returns a WebhookIngress for name='webhook_ingress';
    # msgspec.Struct is duck-typed so we read fields directly without an
    # isinstance check (bandit B101 forbids asserts in production).
    webhook_id = validated.webhook_id

    # The id is caller-supplied — it comes from the inbound payload, not
    # from a server-generated value — and it is spliced into the
    # substrate key below. The read path already refuses an id that is
    # not a usable key fragment; the write path has to refuse the same
    # set, or a caller can write a record the sanctioned reader will not
    # read back, and can shape the key itself. The two halves of one
    # contract must agree on what an id is.
    # req: REQ-WEBHOOK-003
    if not validate_webhook_id(webhook_id):
        logger.warning(
            "invalid_webhook",
            extra={
                "reason": "invalid_webhook_id",
                "webhook_id": _bounded(webhook_id),
            },
        )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "error_code": "WEBHOOK_INVALID_ID",
                "message": "webhook_id is not a usable key fragment",
            },
        ) from None

    if not _webhook_durable_v1_enabled():
        logger.warning(
            "webhook_persistence_skipped",
            extra={
                "reason": "v1_disabled",
                "webhook_id": webhook_id,
            },
        )
        return JSONResponse(
            {"status": "accepted_in_memory_only"},
            status_code=status.HTTP_202_ACCEPTED,
        )

    # The substrate is in-process and always bound, so the write is
    # attempted unconditionally; whether it *landed* is what the counters
    # and the warning below report.
    COUNTERS.attempted.labels(producer=_PRODUCER_NAME).inc()
    if substrate.put(f"webhook-ingress/{webhook_id}/", validated):
        COUNTERS.succeeded.labels(producer=_PRODUCER_NAME).inc()
    else:
        # The receipt did not land. The HTTP contract is still "accepted"
        # — the webhook was received and validated — but the missing
        # record is an audit gap, so it is counted and warned about
        # rather than reported as a durable success.
        COUNTERS.skipped.labels(producer=_PRODUCER_NAME).inc()
        logger.warning(
            "webhook_persistence_skipped",
            extra={
                "reason": "substrate_write_failed",
                "webhook_id": webhook_id,
            },
        )

    logger.info(
        "webhook_ingress_recorded",
        extra={
            "webhook_id": webhook_id,
            "source": _bounded(validated.source),
            "principal": _safe_principal(auth),
        },
    )
    return {"status": "accepted", "webhook_id": webhook_id}


def _safe_source(payload: dict[str, object]) -> str:
    """Return ``payload['source']`` coerced to ``str`` for log-only use.

    Validation has already failed by the time we log, so we cannot trust
    the payload shape; coerce defensively and fall back to ``"unknown"``
    rather than letting a TypeError mask the original error path. The
    value is bounded too — ``source`` is caller-supplied and the schema
    places no limit on it, exactly like ``webhook_id``.
    """
    raw = payload.get("source") if isinstance(payload, dict) else None
    return _bounded(raw) if isinstance(raw, str) else "unknown"


#: Longest caller-supplied value echoed into a log line. The id arrives
#: untrusted on this path, and the schema places no bound on it, so a
#: single request could otherwise put megabytes into the log.
_MAX_LOGGED_CHARS: int = 128


def _bounded(value: str) -> str:
    """Return ``value`` truncated to the log-field bound."""
    if len(value) <= _MAX_LOGGED_CHARS:
        return value
    return f"{value[:_MAX_LOGGED_CHARS]}..."


def _safe_principal(auth: dict[str, Any]) -> str:
    """Return the authenticated principal, bounded, for a log field.

    ``validate_auth`` returns the caller identity under ``user``. It may
    be absent or not a string depending on the auth method that
    succeeded, so it is coerced rather than trusted.
    """
    raw = auth.get("user")
    if not isinstance(raw, str) or not raw:
        return "unknown"
    return _bounded(raw)


__all__ = ["app", "receive_webhook"]
