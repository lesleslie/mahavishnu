"""Auth-context middleware — resolves the caller identity into Context state.

Two identity sources, in priority order:

1. **The internal self-call credential.** The substrate client runs in
   this same process and presents a per-process token in the
   ``Authorization`` header. When that token verifies, the request
   carries the internal service principal, and the middleware records
   the verification in Context state under
   ``"mahavishnu.internal_principal"``.
2. **The tool-call arguments.** Otherwise the middleware falls back to
   :func:`mahavishnu.mcp.auth.extract_auth_from_request`, which reads the
   ``user_id`` / ``Authorization`` / ``api_key`` field the caller sent as
   the tool's input. This is a *claim*, not a proof — it is why the
   internal principal additionally requires source 1.

Separately from identity, the middleware also verifies the **fleet
credential** — a shared secret the fleet presents in the
``Authorization`` header (see :mod:`mahavishnu.mcp.fleet_auth`). It is
not an identity source: it does not replace the claimed ``user_id``.
It is recorded on its own Context-state key so the auth gate can demand
it for the permissions that must not be reachable by name alone.

The resolved ``user_id`` is stored in FastMCP Context state under the
namespaced key ``"mahavishnu.user_id"``. The
:func:`mahavishnu.mcp.auth.require_mcp_auth` decorator reads this state
at gate time (preferred over kwargs, kwargs is the fallback for test
paths). On extraction failure (no identity in the arguments), state is
set to ``None`` and the decorator's AUTH_REQUIRED branch fires when both
Context state and kwargs are empty.

FastMCP 4.0.3 API (resolved through ``mcp_common.fastmcp`` — Plan 7
Phase 2 centralized FastMCP re-export surface):

* :class:`Middleware` lives at ``mcp_common.fastmcp.Middleware``
  (re-export of ``fastmcp.server.middleware.middleware.Middleware``).
* Override :meth:`Middleware.on_call_tool`; ``call_next`` is a coroutine
  taking the same ``MiddlewareContext`` object.
* The FastMCP ``Context`` (with ``set_state`` / ``get_state``) is
  exposed at ``context.fastmcp_context``, not ``context.context``.
* The active HTTP request (and therefore its headers) comes from
  ``fastmcp.server.dependencies.get_http_request``.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

# Centralized FastMCP re-export — Plan 7 Phase 2 contract. Direct upstream
# ``fastmcp.server.middleware.middleware`` imports break
# ``tests/unit/test_mcp_common_fastmcp_imports.py``; the ``mcp_common``
# re-export lets us swap the pinned FastMCP version in one place.
from mcp_common.fastmcp import Middleware

from mahavishnu.core.errors import AuthenticationError
from mahavishnu.mcp.auth import USER_ID_STATE_KEY, extract_auth_from_request
from mahavishnu.mcp.fleet_auth import (
    FLEET_CREDENTIAL_STATE_KEY,
    verify_fleet_credential,
)
from mahavishnu.mcp.identity import (
    MODE_STATE_KEY,
    MODE_VERIFIED,
    PRINCIPAL_STATE_KEY,
    identity_mode,
    resolve_credential,
)
from mahavishnu.mcp.internal_auth import (
    INTERNAL_PRINCIPAL_STATE_KEY,
    INTERNAL_SERVICE_USER_ID,
    bearer_token_from_headers,
    request_headers,
    verify_internal_token,
)

if TYPE_CHECKING:
    # TYPE_CHECKING-only imports stay on the upstream path because they
    # never run at import time (no runtime attribute lookup happens for
    # them) and ``mcp_common.fastmcp`` only re-exports the runtime
    # symbols. The forward reference via ``"`` quotes still resolves
    # through :mod:`mcp_common.fastmcp` at type-check time.
    from collections.abc import Callable, Mapping

    from fastmcp.server.context import Context
    from fastmcp.server.middleware.middleware import CallNext, MiddlewareContext

    from mahavishnu.core.config import MahavishnuSettings

logger = logging.getLogger(__name__)

# Re-exported for callers that import the state key from the middleware.
# The canonical definition lives in ``mahavishnu.mcp.auth`` so the
# middleware and :func:`mahavishnu.mcp.auth.resolved_user_id` cannot
# drift apart on the key name.
__all__ = ["USER_ID_STATE_KEY", "AuthContextMiddleware"]

#: What :func:`extract_auth_from_request` can raise: no identity in the
#: arguments (``AuthenticationError``), or a non-string credential value
#: (``AttributeError`` for an int-like value, ``TypeError`` for bytes whose
#: ``startswith`` argument is a ``str``).
_AUTH_EXTRACT_ERRORS: tuple[type[Exception], ...] = (
    AuthenticationError,
    AttributeError,
    TypeError,
)


class AuthContextMiddleware(Middleware):
    """FastMCP middleware that resolves the caller identity into Context state.

    Runs in the ``on_call_tool`` hook (per FastMCP 4.0.3 docs) — fires
    AFTER tool dispatch but BEFORE the tool function executes. Sets
    the Context state under the namespaced key so the auth decorator
    picks it up.

    The internal self-call credential is checked first; only a request
    that presents it is recorded as carrying the internal principal.

    Two identity sources, and which one wins depends on the identity
    mode:

    * ``claimed`` (the default) — the argument-derived ``user_id`` is
      the identity, exactly as before. This is a *claim*, not a proof.
    * ``verified`` — the identity is the principal a **bound
      credential** names (see :mod:`mahavishnu.mcp.identity`). The
      argument-derived name is not consulted at all, and a request
      that presents no recognised credential records no identity, so
      the gate denies it.

    The verified principal is recorded under its own Context-state key
    (``mahavishnu.verified_principal``) in *both* modes, so the gate
    can always tell a verified identity from a claimed one.
    """

    def __init__(
        self,
        settings: MahavishnuSettings | None = None,
        headers_source: Callable[[], Mapping[str, str] | None] | None = None,
    ) -> None:
        """Build the middleware.

        Args:
            settings: The server's loaded settings, when it has them.
                The mode is read from them so the middleware and the
                gate agree on one answer; without them the layered
                config is read.

                A settings object naming a mode this build does not
                know raises :class:`~mahavishnu.core.errors.ConfigurationError`
                rather than falling back to a mode. The server
                constructs this middleware at startup, so an unusable
                configuration stops the server instead of quietly
                choosing a less strict identity channel.
            headers_source: Where the request's headers come from.
                Defaults to the active HTTP request's headers. It is a
                seam rather than a convenience: the in-process FastMCP
                client has no HTTP request, so the only way to prove
                the middleware-to-gate wiring end to end is to be able
                to hand it a header set.

        Raises:
            ConfigurationError: The settings name an unknown identity
                mode.
        """
        super().__init__()
        self._mode = identity_mode(settings)
        self._headers_source = (
            headers_source if headers_source is not None else request_headers
        )

    @property
    def mode(self) -> str:
        """The identity mode this middleware resolves against."""
        return self._mode

    async def on_call_tool(
        self,
        context: MiddlewareContext[Any],
        call_next: CallNext[Any, Any],
    ) -> Any:
        request = getattr(context.message, "arguments", None) or {}
        # ``arguments`` is the tool-call argument dict — what the caller
        # sent as the tool's input. Production callers may embed the
        # ``Authorization`` header here in some transports; falling back
        # to a top-level ``request`` attribute keeps us tolerant of any
        # future wire shape FastMCP might introduce.
        request_dict: dict[str, Any] = (
            dict(request) if isinstance(request, dict) else {}
        )
        if "request" in request_dict and isinstance(request_dict["request"], dict):
            request_dict = request_dict["request"]

        user_id: str | None = None
        internal_verified = False
        fleet_verified = False
        verified_principal: str | None = None

        # Internal self-call credential check — runs FIRST, and outranks
        # the argument-derived identity below.
        #
        # The substrate client lives in this same process and presents a
        # per-process token in the ``Authorization`` header. Verifying it
        # here is what makes the internal principal unforgeable: the
        # argument-derived path treats ``user_id`` as the caller's claim,
        # so a caller that supplies the principal's *name* reaches the
        # branch below but never this one.
        token = bearer_token_from_headers(self._headers_source())
        if verify_internal_token(token):
            user_id = INTERNAL_SERVICE_USER_ID
            internal_verified = True
            # The internal token is a bound credential like any other,
            # so the internal principal is a *verified* identity.
            verified_principal = INTERNAL_SERVICE_USER_ID
        else:
            # Any other bound credential — the fleet credential, or a
            # declared principal's own credential. The registry lives
            # server-side, so the principal it names is a name the
            # *server* chose, not one the caller wrote.
            binding = resolve_credential(token)
            if binding is not None:
                verified_principal = binding.principal

            try:
                extracted = await extract_auth_from_request(request_dict)
                user_id = extracted["user_id"]
            except _AUTH_EXTRACT_ERRORS:  # no identity extracted
                user_id = None

            if self._mode == MODE_VERIFIED and verified_principal is not None:
                # The verified principal replaces the claim. The claim is
                # not consulted at all in this mode — that is the point.
                user_id = verified_principal

            # The fleet credential is an *additional* signal, not a
            # replacement for the claimed identity. The fleet presents it
            # on every call to this server — it rides in the
            # ``Authorization`` header the MCP client sends — so
            # substituting it for the caller's claim would change the
            # identity that every other tool's gate authorizes against.
            fleet_verified = verify_fleet_credential(token)

        fastmcp_ctx: Context | None = getattr(context, "fastmcp_context", None)
        if fastmcp_ctx is not None:
            try:
                await fastmcp_ctx.set_state(USER_ID_STATE_KEY, user_id)
                await fastmcp_ctx.set_state(
                    INTERNAL_PRINCIPAL_STATE_KEY, internal_verified
                )
                await fastmcp_ctx.set_state(FLEET_CREDENTIAL_STATE_KEY, fleet_verified)
                await fastmcp_ctx.set_state(PRINCIPAL_STATE_KEY, verified_principal)
                # The mode the middleware resolved at startup, so the gate
                # reads the same answer rather than re-deriving it per
                # request — and so a config it cannot read cannot make
                # the two disagree.
                await fastmcp_ctx.set_state(MODE_STATE_KEY, self._mode)
            except (
                Exception
            ):  # MCP tool error handler — broad catch is the documented contract
                logger.debug(
                    "AuthContextMiddleware: failed to persist user_id to Context state",
                    exc_info=True,
                )

        return await call_next(context)
