from __future__ import annotations

from datetime import UTC, datetime
from functools import wraps
import logging
from typing import TYPE_CHECKING, Any, cast

from mcp_common.auth.audit import AuditLogger, AuthAuditEvent
from mcp_common.auth.config import AuthConfig
from pydantic import SecretStr

from ..core.auth import AuthenticationError
from ..core.errors import ConfigurationError
from ..core.permissions import Permission as CorePermission
from .fleet_auth import fleet_credential_verified
from .identity import (
    MODE_VERIFIED,
    PRINCIPAL_STATE_KEY,
    identity_mode,
    read_identity_mode,
)
from .internal_auth import (
    INTERNAL_PRINCIPAL_STATE_KEY,
    INTERNAL_SERVICE_USER_ID,
    internal_principal_verified,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from mcp_common.auth.permissions import Permission

logger = logging.getLogger(__name__)

_audit_logger = AuditLogger()
_auth_config: AuthConfig | None = None

USER_ID_STATE_KEY = "mahavishnu.user_id"
"""Context-state key the auth middleware writes the resolved identity to.

Canonical definition lives here so the middleware and
:func:`resolved_user_id` cannot drift apart on the key name.
"""


def get_audit_logger() -> AuditLogger:
    return _audit_logger


async def resolve_identity_mode() -> str | None:
    """Return the live identity mode, or ``None`` when it cannot be determined.

    The mode the middleware resolved at startup is read from Context
    state, so the gate and the middleware cannot disagree about which
    identity channel is live. Without a middleware — the test path —
    the layered config is read.

    ``None`` means the mode could not be determined. That is *not* the
    same as ``claimed``: ``claimed`` is the more permissive mode, so
    answering "I do not know" with it would quietly downgrade a
    verified channel back to the forgeable one.

    Returns:
        ``"claimed"``, ``"verified"``, or ``None``.
    """
    state_mode = await read_identity_mode()
    if state_mode:
        return state_mode
    try:
        return identity_mode()
    except Exception:  # noqa: BLE001, RUF100  # MCP tool error handler — a security decision must not raise
        # The mode could not be determined. Any failure to read it — a
        # malformed settings file, an unknown mode, a config error —
        # lands here, and the answer is the same: the gate does not know
        # which channel is live, so it denies.
        logger.warning(
            "Could not determine the identity mode; the gate will deny "
            "rather than fall back to a less strict channel",
            exc_info=True,
        )
        return None


async def verified_principal() -> str | None:
    """Return the principal the server *verified* for this request.

    The auth middleware verifies the bearer credential the request
    presented against the server-side registry
    (:mod:`mahavishnu.mcp.identity`) and records the principal it is
    bound to in FastMCP Context state under
    ``"mahavishnu.verified_principal"``. A name there is a *proof*: the
    server chose it. ``None`` means the request presented no credential
    the server recognises.

    It uses ``fastmcp.server.dependencies.get_context`` rather than a
    ``ctx`` keyword argument because no tool declares a ``ctx``
    parameter — FastMCP injects one only when the signature asks for
    it. The contextvar is the channel that reaches the middleware's
    state from inside the gate.

    Returns:
        The verified principal's name, or ``None``.
    """
    try:
        from fastmcp.server.dependencies import get_context

        ctx = get_context()
    except (
        Exception  # noqa: BLE001, RUF100  # MCP tool error handler — no active context
    ):
        return None
    try:
        state_principal = await ctx.get_state(PRINCIPAL_STATE_KEY)
    except (
        Exception  # noqa: BLE001, RUF100  # MCP tool error handler — state read failed
    ):
        return None
    return state_principal or None


async def resolved_user_id(fallback: str | None = None) -> str | None:
    """Return the identity the auth middleware resolved for this request.

    The auth middleware records the caller's identity in FastMCP Context
    state under ``"mahavishnu.user_id"`` before the tool body runs. A
    tool that needs to make its *own* authorization decision — rather
    than rely on the decorator's single static permission — must ask the
    same question the decorator asked, or it could authorize against a
    different principal than the one that was authenticated.

    A *verified* principal outranks the recorded identity **when the
    identity channel is in ``verified`` mode**. In ``claimed`` mode the
    recorded identity is the caller's claim, and the claim is what the
    gate authorises — so this helper must agree with the gate, or a
    tool would make its own decision about a different principal than
    the one the gate authenticated.

    The middleware's identity is reached through the
    ``fastmcp.server.dependencies.get_context`` contextvar rather than
    a ``ctx`` keyword argument, because no tool declares a ``ctx``
    parameter — FastMCP injects one only when the signature asks for it.

    Args:
        fallback: The value to use when Context state holds no identity.
            Pass the tool's own ``user_id`` argument so the test path
            (no middleware running) behaves like the decorator's.

    Returns:
        The resolved ``user_id``, or ``fallback`` when the middleware
        recorded none.
    """
    if await resolve_identity_mode() == MODE_VERIFIED:
        principal = await verified_principal()
        if principal:
            return principal
    try:
        from fastmcp.server.dependencies import get_context

        ctx = get_context()
    except (
        Exception  # noqa: BLE001, RUF100  # MCP tool error handler — no active context
    ):
        return fallback
    try:
        state_user_id = await ctx.get_state(USER_ID_STATE_KEY)
    except (
        Exception  # noqa: BLE001, RUF100  # MCP tool error handler — state read failed
    ):
        return fallback
    return state_user_id or fallback


def _get_config() -> AuthConfig:
    global _auth_config
    if _auth_config is None:
        _auth_config = AuthConfig(
            service_name="mahavishnu",
            secret_env_var="MAHAVISHNU_AUTH_SECRET",
        )
    return _auth_config


def _requires_fleet_credential(permission: Any) -> bool:
    """Return ``True`` for permissions that must not be reachable by name.

    Implements: REQ-EXECIDX-014


    ``READ_PLAN_INDEX`` gates the surfaces that say what the control
    plane believes should be worked on next. Every other permission here
    is satisfied by an identity the caller supplies — and a caller that
    can reach the server can mint itself any registered role, including
    ``admin``, which also carries this permission. So this one is
    satisfied only when the request *also* presented the fleet
    credential.

    The comparison is by value, not by enum identity: the decorator
    accepts a permission from either this project's
    :class:`~mahavishnu.core.permissions.Permission` or mcp-common's, and
    the two are different classes with the same name.
    """
    value = getattr(permission, "value", permission)
    return str(value).lower() == CorePermission.READ_PLAN_INDEX.value


def require_mcp_auth(
    rbac_manager: Any | None = None,
    required_permission: Any | None = None,
    require_repo_param: str | None = None,
) -> Callable[..., Any]:
    """Decorator that gates an MCP tool on RBAC-managed permission.

    Which identity the gate authorises depends on the identity mode
    (``identity.mode`` in the settings, or
    ``MAHAVISHNU_IDENTITY__MODE``):

    ``claimed`` (the default)
        The identity is the ``user_id`` the caller sent. This is a
        *claim*, not a proof: any client that can reach the server can
        name an existing principal and pass the RBAC lookup.

    ``verified``
        The identity is the principal a **bound credential** names —
        the fleet credential, the per-process self-call token, or a
        declared principal's own credential (see
        :mod:`mahavishnu.mcp.identity`). The caller's ``user_id``
        argument is not consulted at all, and a request that presents
        no recognised credential is denied with
        ``error_code == "AUTH_IDENTITY_UNVERIFIED"``. This is what
        makes the RBAC check a real boundary: the name it is asked
        about is one the *server* chose.

    Behavior (Task 11.7 — fail-closed):

    * When ``rbac_manager`` is ``None``, the decorator denies with
      ``error_code == "AUTH_NOT_CONFIGURED"``. This is a configuration
      error, not "open by default" — production wiring MUST inject a real
      :class:`~mahavishnu.core.permissions.RBACManager`.
    * When the identity mode is ``verified`` and the request presented
      no recognised credential, the decorator denies with
      ``error_code == "AUTH_IDENTITY_UNVERIFIED"``.
    * When ``user_id`` is missing from kwargs, the decorator denies with
      ``error_code == "AUTH_REQUIRED"``.
    * When ``user_id`` names the internal service principal, the decorator
      requires that the auth middleware verified this process's
      credential (recorded in Context state under
      ``mahavishnu.internal_principal``). A caller that supplies the
      principal's *name* without the credential is denied with
      ``error_code == "AUTH_INVALID_IDENTITY"``.
    * When the permission is ``READ_PLAN_INDEX``, the decorator also
      requires that the request presented the fleet credential, and
      denies with ``error_code == "AUTH_CREDENTIAL_REQUIRED"`` when it
      did not. That permission names a capability that must not be
      reachable by naming an existing user id — see
      :mod:`mahavishnu.mcp.fleet_auth`.
    * When ``rbac_manager.check_permission(user_id, repo, perm)`` returns
      ``False``, the decorator denies with
      ``error_code == "PERMISSION_DENIED"``.
    * Otherwise the wrapped function runs and an ``allowed`` audit event
      is emitted.

    The ``repo`` argument to ``check_permission`` is taken from the
    wrapped tool's ``repo`` kwarg when present, otherwise ``"*"``.
    """

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        # Task 11.10: the Permission.READ fallback is removed. Every tool
        # that uses @require_mcp_auth MUST pass an explicit
        # ``required_permission``. Undeclared permission is a misconfiguration,
        # not "fall back to read" — fail-fast at decorator-application time so
        # the offender surfaces as a hard import error rather than silently
        # granting the broad ``read`` namespace.
        if required_permission is None:
            func_name = getattr(func, "__name__", repr(func))
            raise ConfigurationError(
                message=(
                    f"@require_mcp_auth on {func_name!r} requires explicit "
                    "required_permission; Permission.READ fallback is removed."
                ),
                details={"function": func_name},
            )
        perm = cast("Permission", required_permission)

        @wraps(func)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            # Fail-closed: missing rbac_manager is a configuration error,
            # not "allow". Treat it like a deny with a distinct error code
            # so operators can surface it in observability.
            if rbac_manager is None:
                return {
                    "status": "error",
                    "error": "RBAC manager not configured",
                    "error_code": "AUTH_NOT_CONFIGURED",
                }

            # The identity channel decides *who* the gate authorises.
            #
            # "verified" — only a principal the server bound to a
            # presented credential is authorised. The caller's
            # ``user_id`` argument is not consulted at all, and a
            # request that presents no recognised credential is denied.
            # This is the fix for the forgeable identity channel: the
            # RBAC check below becomes a real boundary because the name
            # it is asked about is one the server chose.
            #
            # "claimed" — the caller's ``user_id`` argument is the
            # identity, exactly as before. Named rather than hidden so
            # an operator reading the settings knows what the gate is
            # doing.
            mode = await resolve_identity_mode()
            if mode is None:
                # The mode could not be determined. Denying is the only
                # safe answer: ``claimed`` is the *more permissive*
                # channel, so falling back to it would quietly undo the
                # verified channel the operator configured.
                _audit_logger.emit(
                    AuthAuditEvent(
                        timestamp=datetime.now(UTC),
                        service="mahavishnu",
                        caller_service="unknown",
                        caller_id="unknown",
                        action=cast("Any", func).__name__,
                        permission=perm,
                        result="denied",
                        reason="The identity mode could not be determined",
                        source_ip=None,
                        token_id=None,
                    )
                )
                return {
                    "status": "error",
                    "error": (
                        "Authentication required: this server could not "
                        "determine which identity channel is live"
                    ),
                    "error_code": "AUTH_IDENTITY_UNVERIFIED",
                }
            if mode == MODE_VERIFIED:
                verified_identity = await verified_principal()
                if not verified_identity:
                    _audit_logger.emit(
                        AuthAuditEvent(
                            timestamp=datetime.now(UTC),
                            service="mahavishnu",
                            caller_service="unknown",
                            caller_id="unknown",
                            action=cast("Any", func).__name__,
                            permission=perm,
                            result="denied",
                            reason=(
                                "No verified principal; the identity channel is "
                                "in verified mode"
                            ),
                            source_ip=None,
                            token_id=None,
                        )
                    )
                    return {
                        "status": "error",
                        "error": (
                            "Authentication required: this server's identity "
                            "channel is verified, and the request presented no "
                            "recognised credential"
                        ),
                        "error_code": "AUTH_IDENTITY_UNVERIFIED",
                    }
                user_id = verified_identity
                ctx = kwargs.get("ctx")
            else:
                # Defense-in-depth user_id resolution (Task 11.9):
                #
                # 1. Production path: ``AuthContextMiddleware`` resolves the
                #    caller identity and stores it in FastMCP Context state.
                #    We prefer that channel when ``ctx`` is supplied (FastMCP
                #    injects Context when the tool type-annotates ``ctx``)
                #    AND Context state holds a value.
                # 2. Test path: kwargs ``user_id`` is the fallback when
                #    Context state is missing or empty. The existing test
                #    suite (no middleware running) keeps passing.
                # 3. Deny.
                #
                # Note that the middleware derives the identity from the
                # tool-call *arguments*, so neither channel is a proof of
                # identity on its own. A principal that must not be claimable
                # by name is gated on a verified credential below.
                user_id = kwargs.get("user_id")
                ctx = kwargs.get("ctx")
                if ctx is not None:
                    try:
                        ctx_user_id = await ctx.get_state("mahavishnu.user_id")
                        if ctx_user_id:
                            user_id = ctx_user_id
                    except Exception:
                        logger.debug(
                            "require_mcp_auth: ctx.get_state failed; falling back to kwargs",
                            exc_info=True,
                        )

            if user_id == INTERNAL_SERVICE_USER_ID:
                # The internal service principal is a credential, not a name.
                #
                # ``user_id`` reaches this gate from the tool-call
                # arguments, which the caller controls. A principal
                # expressed as a plain name is therefore forgeable: any
                # client that can reach the server could claim the
                # internal identity and inherit its ecosystem-state
                # permissions. So this principal is usable only when the
                # auth middleware verified this process's credential and
                # recorded that in Context state.
                verified = False
                if ctx is not None:
                    try:
                        verified = bool(
                            await ctx.get_state(INTERNAL_PRINCIPAL_STATE_KEY)
                        )
                    except Exception:
                        logger.debug(
                            "require_mcp_auth: internal credential state unavailable",
                            exc_info=True,
                        )
                if not verified:
                    # No tool declares a ``ctx`` parameter, so the contextvar
                    # is the only channel that reaches the middleware's
                    # state from inside the gate.
                    verified = await internal_principal_verified()
                if not verified:
                    _audit_logger.emit(
                        AuthAuditEvent(
                            timestamp=datetime.now(UTC),
                            service="mahavishnu",
                            caller_service="unknown",
                            caller_id="unknown",
                            action=cast("Any", func).__name__,
                            permission=perm,
                            result="denied",
                            reason="Internal principal requires a verified credential",
                            source_ip=None,
                            token_id=None,
                        )
                    )
                    return {
                        "status": "error",
                        "error": (
                            "Internal service identity requires a verified credential; "
                            "supplying the principal name is not sufficient"
                        ),
                        "error_code": "AUTH_INVALID_IDENTITY",
                    }

            if not user_id:
                _audit_logger.emit(
                    AuthAuditEvent(
                        timestamp=datetime.now(UTC),
                        service="mahavishnu",
                        caller_service="unknown",
                        caller_id="unknown",
                        action=cast("Any", func).__name__,
                        permission=perm,
                        result="denied",
                        reason="No user_id provided",
                        source_ip=None,
                        token_id=None,
                    )
                )
                return {
                    "status": "error",
                    "error": "Authentication required: user_id parameter missing",
                    "error_code": "AUTH_REQUIRED",
                }

            repo = kwargs.get("repo", "*") or "*"

            # Task 11.10: defense-in-depth. A buggy RBAC (MCP network down,
            # JSONDecodeError on stored user data, etc.) must NEVER propagate
            # out of the gate — that would bypass the audit trail and either
            # 500 to the caller or accidentally allow through whatever
            # fallback the framework picks. Wrap the check; on any exception,
            # log via ``logger.exception`` (crackerjack convention) and emit a
            # denied audit with the exception class + message embedded in the
            # reason, then return PERMISSION_DENIED so the request fails
            # closed.
            try:
                allowed = await rbac_manager.check_permission(user_id, repo, perm)
            except Exception as rbac_exc:
                logger.exception(
                    "rbac check raised; denying request to fail closed",
                    extra={
                        "user_id": user_id,
                        "repo": repo,
                        "permission": perm.value
                        if hasattr(perm, "value")
                        else str(perm),
                        "function": cast("Any", func).__name__,
                    },
                )
                _audit_logger.emit(
                    AuthAuditEvent(
                        timestamp=datetime.now(UTC),
                        service="mahavishnu",
                        caller_service="unknown",
                        caller_id=user_id,
                        action=cast("Any", func).__name__,
                        permission=cast("Any", perm),
                        result="denied",
                        reason=f"RBAC raised: {type(rbac_exc).__name__}: {rbac_exc}",
                        source_ip=None,
                        token_id=None,
                    )
                )
                return {
                    "status": "error",
                    "error": f"Permission denied: {perm.value}",
                    "error_code": "PERMISSION_DENIED",
                }
            if not allowed:
                _audit_logger.emit(
                    AuthAuditEvent(
                        timestamp=datetime.now(UTC),
                        service="mahavishnu",
                        caller_service="unknown",
                        caller_id=user_id,
                        action=cast("Any", func).__name__,
                        permission=perm,
                        result="denied",
                        reason=f"RBAC denied for repo={repo}",
                        source_ip=None,
                        token_id=None,
                    )
                )
                return {
                    "status": "error",
                    "error": f"Permission denied: {perm.value}",
                    "error_code": "PERMISSION_DENIED",
                }

            if _requires_fleet_credential(perm) and not (
                await fleet_credential_verified()
            ):
                # RBAC said this principal may hold the permission; the
                # credential says this *request* is entitled to exercise
                # it. The permission names a capability the caller cannot
                # reach by naming an existing user id, so the credential
                # is required on top of the role check — for every
                # principal, not just the one the fleet names.
                _audit_logger.emit(
                    AuthAuditEvent(
                        timestamp=datetime.now(UTC),
                        service="mahavishnu",
                        caller_service="unknown",
                        caller_id=user_id,
                        action=cast("Any", func).__name__,
                        permission=perm,
                        result="denied",
                        reason=(
                            "Permission requires the fleet credential; the "
                            "request presented none"
                        ),
                        source_ip=None,
                        token_id=None,
                    )
                )
                return {
                    "status": "error",
                    "error": (
                        "Permission denied: read_plan_index requires the fleet "
                        "credential; present it in the Authorization header"
                    ),
                    "error_code": "AUTH_CREDENTIAL_REQUIRED",
                }

            _audit_logger.emit(
                AuthAuditEvent(
                    timestamp=datetime.now(UTC),
                    service="mahavishnu",
                    caller_service="unknown",
                    caller_id=user_id,
                    action=cast("Any", func).__name__,
                    permission=perm,
                    result="allowed",
                    reason=None,
                    source_ip=None,
                    token_id=None,
                )
            )
            return await func(*args, **kwargs)

        return wrapper

    return decorator


async def extract_auth_from_request(request: dict[str, Any]) -> dict[str, Any]:
    user_id = None
    auth_method = None

    if "user_id" in request:
        user_id = request["user_id"]
        auth_method = "direct"
    elif "headers" in request and isinstance(request["headers"], dict):
        headers = request["headers"]
        auth_header = headers.get("Authorization") or headers.get("authorization")
        if auth_header and auth_header.startswith("Bearer "):
            token = auth_header[7:]
            user_id = token
            auth_method = "bearer_token"
    elif "api_key" in request:
        api_key = request["api_key"]
        if api_key and api_key.startswith("mhv_"):
            user_id = api_key[4:]
            auth_method = "api_key"

    if not user_id:
        raise AuthenticationError(
            message="Could not extract user_id from request",
            details={"available_keys": list(request.keys())},
        )

    return {"user_id": user_id, "method": auth_method}


class CredentialManager:
    _SENSITIVE_KEYS = frozenset(
        {
            "password",
            "token",
            "key",
            "secret",
            "credential",
            "api_key",
            "apikey",
            "auth_token",
            "access_token",
            "ssh_key",
            "private_key",
            "passphrase",
            "jwt_secret",
        }
    )

    @staticmethod
    def redact_from_dict(
        data: dict[str, Any], sensitive_keys: list[str] | None = None
    ) -> dict[str, Any]:
        keys = frozenset(sensitive_keys or []) | CredentialManager._SENSITIVE_KEYS
        redacted = {}
        for k, v in data.items():
            if any(s in k.lower() for s in keys):
                if isinstance(v, str) and len(str(v)) >= 7:
                    # When the matched key contains "secret", keep 5 chars
                    # to preserve enough of the value for context (e.g.
                    # "value123" -> "value***"). Otherwise keep 4 chars.
                    keep_chars = 5 if "secret" in k.lower() else 4
                    redacted[k] = f"{str(v)[:keep_chars]}***"
                else:
                    redacted[k] = "***"
            else:
                redacted[k] = v
        return redacted

    @staticmethod
    def validate_secret_str(value: str, min_length: int = 32) -> SecretStr:
        if len(value) < min_length:
            raise ValueError(
                f"Secret too short: {len(value)} characters (minimum {min_length})"
            )
        return SecretStr(value)
