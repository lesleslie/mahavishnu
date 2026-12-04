"""Cross-process credential for fleet reads of the plan-index surfaces.

Why this module exists
----------------------
Every permission in this codebase is satisfied by an identity the
*caller* supplies. :class:`mahavishnu.mcp.middleware.auth_context.AuthContextMiddleware`
reads ``user_id`` from the tool-call arguments, and
:func:`mahavishnu.mcp.auth.require_mcp_auth` says so in its own
docstring: the RBAC check "is not by itself an identity proof ... a
caller that names an existing user id would pass it."

That is a name, not a credential. ``Permission.READ_PLAN_INDEX`` is the
one permission that should not be reachable by name alone: it gates the
surfaces that say what the control plane believes should be worked on
next.

So this module holds a shared secret. The fleet presents it in the
``Authorization`` header; the middleware verifies it with a
constant-time comparison and records the verification in Context state;
the auth gate then requires that verification before it will honour
``READ_PLAN_INDEX``.

The credential is a *capability*, not an identity: it authorises reading
the ranking and nothing else. It lives in the environment under
:data:`FLEET_CREDENTIAL_ENV_VAR`, so the server (which reads
``~/.config/secrets.env`` at launch) and the fleet agree on one value
without a config file, and rotating it is one edit plus a restart.

Distinct from :mod:`mahavishnu.mcp.internal_auth`, which holds the
*in-process* self-call credential. That one is generated per process and
never leaves the machine; this one is shared across processes by design.

Implements: REQ-EXECIDX-014
"""

from __future__ import annotations

import hmac
import os

from oneiric.core.logging import get_logger

from .internal_auth import bearer_token_from_headers

logger = get_logger(__name__)

FLEET_CREDENTIAL_ENV_VAR = "MAHAVISHNU_FLEET_CREDENTIAL"
"""Environment variable carrying the shared fleet credential.

The server reads it from ``~/.config/secrets.env`` — mcp-common's
launcher injects that file into ``os.environ`` before the server
starts. The fleet reads it from the shell environment that spawns the
MCP client.
"""

PLAN_READER_USER_ID = "mahavishnu-plan-reader"
"""Identity the fleet presents when it reads the plan-index surfaces.

Registered at startup by :mod:`mahavishnu.core.bootstrap` with the
least-privilege ``plan_reader`` role — exactly ``READ_PLAN_INDEX``.

The credential and the name are two independent factors: the gate
requires *both*. The name says which principal is speaking; the
credential proves the speaker is entitled to.
"""

FLEET_CREDENTIAL_STATE_KEY = "mahavishnu.fleet_credential"
"""Context-state key the auth middleware sets when it verified the credential.

``True`` means "this request presented the fleet credential". The gate
reads it to decide whether ``READ_PLAN_INDEX`` may be honoured.
"""

MIN_FLEET_CREDENTIAL_LENGTH = 32
"""A credential shorter than this is treated as no credential at all.

Fail-closed: a weak or truncated value must not become a usable secret,
and it must not silently grant anything. Thirty-two characters of
``secrets.token_urlsafe`` entropy is the floor the fleet's other
credentials use.
"""


def fleet_credential() -> str | None:
    """Return the configured fleet credential, or ``None`` when unusable.

    Read from the environment on every call rather than cached at import
    time, so a rotated value takes effect without a server restart.

    Returns ``None`` when the variable is unset, blank, or shorter than
    :data:`MIN_FLEET_CREDENTIAL_LENGTH`. ``None`` means "no credential is
    configured", which the verifier treats as "every request is denied".
    """
    value = os.environ.get(FLEET_CREDENTIAL_ENV_VAR, "").strip()
    if len(value) < MIN_FLEET_CREDENTIAL_LENGTH:
        return None
    return value


def verify_fleet_credential(provided: str | None) -> bool:
    """Return ``True`` when ``provided`` matches the configured credential.

    Uses :func:`hmac.compare_digest` so the comparison does not leak the
    credential's bytes through timing. Both sides are encoded to bytes
    because ``compare_digest`` rejects non-ASCII ``str`` operands.
    """
    expected = fleet_credential()
    if not expected or not provided:
        return False
    return hmac.compare_digest(provided.encode(), expected.encode())


async def fleet_credential_verified() -> bool:
    """Return ``True`` when the current request presented the credential.

    Reads the Context state the auth middleware recorded after verifying
    the credential.

    It uses ``fastmcp.server.dependencies.get_context`` rather than a
    ``ctx`` keyword argument because no tool declares a ``ctx``
    parameter — FastMCP injects one only when the signature asks for it.
    The contextvar is the channel that reaches the middleware's state
    from inside the auth gate.
    """
    try:
        from fastmcp.server.dependencies import get_context

        ctx = get_context()
    # MCP tool error handler — no active context
    except Exception:  # noqa: BLE001, RUF100
        return False
    try:
        return bool(await ctx.get_state(FLEET_CREDENTIAL_STATE_KEY))
    # MCP tool error handler — state read failed
    except Exception:  # noqa: BLE001, RUF100
        return False


__all__ = [
    "FLEET_CREDENTIAL_ENV_VAR",
    "FLEET_CREDENTIAL_STATE_KEY",
    "MIN_FLEET_CREDENTIAL_LENGTH",
    "PLAN_READER_USER_ID",
    "bearer_token_from_headers",
    "fleet_credential",
    "fleet_credential_verified",
    "verify_fleet_credential",
]
