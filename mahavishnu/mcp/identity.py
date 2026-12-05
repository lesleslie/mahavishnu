"""The verified identity channel — a credential bound to a principal.

Why this module exists
----------------------
Every permission in mahavishnu used to be satisfied by an identity the
*caller* supplied. :class:`mahavishnu.mcp.middleware.auth_context.AuthContextMiddleware`
read ``user_id`` out of the tool-call arguments, and
:func:`mahavishnu.mcp.auth.require_mcp_auth` read it from the same
place. The RBAC check that followed was a *lookup*, not an
authentication: it answered "may this user id exercise this permission",
and a caller that named an existing user id passed it.

So a gate built on a name is theatre — see
``docs/decisions/2026-12-04-verified-identity-channel.md``.

This module is the other half of the fix. A **credential** is bound to a
**principal** in a registry the *server* holds:

===========================  ====================================
Credential                   Principal it names
===========================  ====================================
the per-process self-call    ``mahavishnu-internal``
token
the fleet credential         ``mahavishnu-plan-reader``
(``MAHAVISHNU_FLEET_CREDENTIAL``)
a declared principal's       that principal's own name
credential env var
===========================  ====================================

The binding lives server-side, so the name the gate authorises is a name
the *server* chose. The caller's ``user_id`` argument is a claim; the
binding is a proof.

Two factors, not one
---------------------
A credential is a *capability*: it says "this request is entitled to
act". A principal is an *identity*: it says "this request is acting as
the fleet reader" or "as the operator". They are independent, and a
permission worth guarding needs both — the credential proves the
speaker may speak, the role decides what the speaker may do.

The seam, and why it is here rather than in mcp-common
-------------------------------------------------------
The verification produces an ``mcp_common.auth.principal.Principal`` and
resolves through ``mcp_common.auth.provider.IdentityProvider``'s shape,
so mcp-common's ``BearerTokenMiddleware`` remains a drop-in
replacement. It is not installed here today, for three reasons that
were checked against the code rather than assumed:

1. ``BearerTokenMiddleware.on_request`` re-raises ``AuthError``, so an
   unregistered credential kills the request with a JSON-RPC error
   instead of the house's denial envelope. A tool that never runs
   cannot return the envelope its output schema promises.
2. It would reject the internal self-call token, which is a per-process
   random secret rather than a JWT. A JWT-only provider set makes the
   KV substrate — the tools mahavishnu uses on itself — unusable.
3. It is all-or-nothing: the first client that presents an
   unregistered credential breaks every gated tool at once.

The provider set for a future swap is therefore built here, but the
*verification* is mahavishnu's, in
:mod:`mahavishnu.mcp.middleware.auth_context`.

Rotation
--------
The bindings are rebuilt from the environment and the principals file on
every resolution, so rotating a credential is one edit plus — for the
environment — no restart at all. The declared-principals file is cached
against its mtime and size, so a policy change is picked up without a
restart too.
"""

from __future__ import annotations

from dataclasses import dataclass
import hmac
import logging
import os
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from mahavishnu.core.config import MahavishnuSettings
    from mahavishnu.core.principals import PrincipalSpec

logger = logging.getLogger(__name__)

__all__ = [
    "PRINCIPAL_STATE_KEY",
    "CredentialBinding",
    "build_credential_bindings",
    "identity_mode",
    "resolve_credential",
]

PRINCIPAL_STATE_KEY = "mahavishnu.verified_principal"
"""Context-state key the auth middleware writes the verified principal to.

``None`` (or absent) means "this request presented no credential the
server recognises". A principal name means "the server verified a
credential that is bound to this principal" — the identity is a proof,
not a claim.

The canonical definition lives here so the middleware and
:func:`mahavishnu.mcp.auth.verified_principal` cannot drift apart on
the key name.
"""

MODE_CLAIMED = "claimed"
"""The identity channel is a claim: the caller's ``user_id`` is trusted.

This is the default, and it is the behaviour mahavishnu has always had.
It is named rather than hidden so that an operator reading the setting
knows exactly what the gate is doing.
"""

MODE_VERIFIED = "verified"
"""The identity channel is verified: only a bound credential names a caller.

In this mode the gate ignores the caller's ``user_id`` argument and
authorises the principal the server bound to the presented credential. A
request that presents no credential is denied.
"""

#: The minimum length a bound credential must have.
#:
#: Same floor as :data:`mahavishnu.mcp.fleet_auth.MIN_FLEET_CREDENTIAL_LENGTH`:
#: a truncated or placeholder value must not become a usable secret, and
#: it must not silently bind a principal to nothing.
MIN_CREDENTIAL_LENGTH = 32


@dataclass(frozen=True)
class CredentialBinding:
    """One credential and the principal it names.

    Attributes:
        credential: The secret value. Compared with
            :func:`hmac.compare_digest`; never logged, never printed.
        principal: The principal name the credential is bound to.
        source: Where the binding came from — a short label naming the
            credential's origin, for the audit trail and the CLI.
    """

    credential: str
    principal: str
    source: str

    def __repr__(self) -> str:
        """Redact the credential.

        A binding is a secret, and a ``repr`` reaches logs, tracebacks
        and test failures. Only the principal and the source are safe
        to show.
        """
        return (
            f"CredentialBinding(principal={self.principal!r}, "
            f"source={self.source!r}, credential=<redacted>)"
        )


def _declared_principals() -> list[PrincipalSpec]:
    """Read the declared principals, or an empty list when they cannot be read.

    A malformed file must not stop the server: the identity channel
    degrades to the built-in bindings and the operator sees the warning
    in the log.

    Returns:
        The declared principals, or ``[]``.
    """
    from mahavishnu.core.principals import read_principals

    try:
        return read_principals()
    except Exception:  # noqa: BLE001, RUF100  # a bad policy file must not stop the server
        logger.warning(
            "Could not read the declared principals; the identity channel "
            "is limited to the built-in bindings",
            exc_info=True,
        )
        return []


def _declared_bindings() -> list[CredentialBinding]:
    """One binding per declared principal that names a credential.

    A declared principal names the *environment variable* that holds
    its credential, never the credential itself — the policy file is
    readable by the operator and rotatable without rewriting it.

    A principal whose credential variable is unset, blank or shorter
    than :data:`MIN_CREDENTIAL_LENGTH` contributes no binding: it is
    not bound to anything, so it stays reachable by name only.

    Returns:
        The bindings the declared principals contribute.
    """
    bindings: list[CredentialBinding] = []
    for principal in _cached_principals():
        variable = principal.credential_env_var
        if not variable:
            continue
        value = os.environ.get(variable, "").strip()
        if len(value) < MIN_CREDENTIAL_LENGTH:
            logger.warning(
                "Declared principal %s names credential %s, but that "
                "variable is unset or shorter than %d characters; it is "
                "bound to no credential",
                principal.user_id,
                variable,
                MIN_CREDENTIAL_LENGTH,
            )
            continue
        bindings.append(
            CredentialBinding(
                credential=value,
                principal=principal.user_id,
                source=f"declared:{variable}",
            )
        )
    return bindings


def build_credential_bindings() -> list[CredentialBinding]:
    """Build the credential→principal registry.

    The registry is rebuilt on every resolution so that a rotated
    credential takes effect without a restart. The environment is read
    each time; the declared-principals file is cached against its mtime
    and size (see :func:`_cached_principals`).

    Returns:
        Every binding the server holds.
    """
    from mahavishnu.mcp.fleet_auth import PLAN_READER_USER_ID, fleet_credential
    from mahavishnu.mcp.internal_auth import (
        INTERNAL_SERVICE_USER_ID,
        get_internal_token,
    )

    bindings: list[CredentialBinding] = []

    internal = get_internal_token()
    if len(internal) >= MIN_CREDENTIAL_LENGTH:
        bindings.append(
            CredentialBinding(
                credential=internal,
                principal=INTERNAL_SERVICE_USER_ID,
                source="internal",
            )
        )

    fleet = fleet_credential()
    if fleet:
        bindings.append(
            CredentialBinding(
                credential=fleet,
                principal=PLAN_READER_USER_ID,
                source="fleet",
            )
        )

    bindings.extend(_declared_bindings())
    return bindings


_principals_cache: tuple[Path, int, int, list[PrincipalSpec]] | None = None


def _cached_principals() -> list[PrincipalSpec]:
    """Read the declared principals, cached against the file's mtime and size.

    The file changes when the operator provisions a principal, which is
    rare; the request path is not. Re-reading a small YAML file on every
    MCP call would put a filesystem read in front of every tool
    invocation, so the parse is cached and invalidated when the file's
    mtime or size changes.

    Returns:
        The declared principals, or ``[]`` when there are none.
    """
    global _principals_cache

    from mahavishnu.core.principals import default_principals_path

    path = default_principals_path()
    try:
        info = path.stat()
    except OSError:
        _principals_cache = None
        return []

    cached = _principals_cache
    if cached is not None and cached[0] == path and cached[1] == info.st_mtime_ns:
        if cached[2] == info.st_size:
            return cached[3]

    principals = _declared_principals()
    _principals_cache = (path, info.st_mtime_ns, info.st_size, principals)
    return principals


def resolve_credential(
    token: str | None,
    bindings: list[CredentialBinding] | None = None,
) -> CredentialBinding | None:
    """Resolve a presented bearer credential to the principal it names.

    Every candidate is compared with :func:`hmac.compare_digest`, and
    **every** candidate is compared — the loop does not stop at the
    first match. An early exit would make the time taken depend on
    which binding matched, which is an oracle for the credential's
    position in the registry.

    Args:
        token: The bearer token the caller presented, or ``None``.
        bindings: The registry to search. Defaults to
            :func:`build_credential_bindings`.

    Returns:
        The binding the credential matched, or ``None`` when it matched
        nothing.
    """
    if not token:
        return None
    candidates = bindings if bindings is not None else build_credential_bindings()
    if not candidates:
        return None

    presented = token.encode()
    matched: CredentialBinding | None = None
    for binding in candidates:
        if hmac.compare_digest(presented, binding.credential.encode()):
            matched = binding
    return matched


def _coerce_mode(mode: object) -> str:
    """Return a mode this module understands.

    The settings model types the mode as a ``Literal``, so an unknown
    value cannot reach here from the layered config. This is the
    belt-and-braces path for a caller that hands in a hand-built
    settings object: an unrecognised mode falls back to ``claimed``,
    the behaviour that already exists, and says so.

    Args:
        mode: The value read from the settings.

    Returns:
        ``"claimed"`` or ``"verified"``.
    """
    if mode == MODE_VERIFIED:
        return MODE_VERIFIED
    if mode == MODE_CLAIMED:
        return MODE_CLAIMED
    if mode is not None:
        logger.warning(
            "Unknown identity mode %r; falling back to %r", mode, MODE_CLAIMED
        )
    return MODE_CLAIMED


def identity_mode(settings: MahavishnuSettings | None = None) -> str:
    """Return the live identity mode: ``"claimed"`` or ``"verified"``.

    Args:
        settings: The loaded settings, when the caller has them. The
            server passes its own so the gate and the middleware agree
            on one answer; anything else reads the layered config.

    Returns:
        The mode. ``"claimed"`` when the settings cannot be read — the
        safe default, because it is the behaviour that already exists.
    """
    if settings is not None:
        identity = getattr(settings, "identity", None)
        return _coerce_mode(getattr(identity, "mode", None))
    try:
        from mahavishnu.core.config import get_settings

        identity = getattr(get_settings(), "identity", None)
        return _coerce_mode(getattr(identity, "mode", None))
    except Exception:  # noqa: BLE001, RUF100  # a config read must not break the gate
        logger.warning(
            "Could not read the identity mode; falling back to %r",
            MODE_CLAIMED,
            exc_info=True,
        )
    return MODE_CLAIMED
