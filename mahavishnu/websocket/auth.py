"""WebSocket authentication configuration for Mahavishnu.

This module provides JWT authentication configuration for the Mahavishnu
WebSocket server, using environment variables for secure credential management.
"""

from __future__ import annotations

import logging
import os

from mcp_common.websocket.auth import WebSocketAuthenticator

logger = logging.getLogger(__name__)


# Get JWT secret from environment - REQUIRED in production
# No default for security - must be explicitly set
# req: REQ-GREENBASE-005 — PyJWT refuses to sign or verify with an HMAC
# key shorter than the SHA256 digest size (32 bytes) and raises
# ``InsecureKeyLengthWarning``. The default dev secret is therefore at
# least 32 bytes long.
_DEFAULT_DEV_SECRET = "dev-secret-change-in-production-now"
JWT_SECRET = os.getenv("MAHAVISHNU_JWT_SECRET", _DEFAULT_DEV_SECRET)

# Get token expiry from environment (default: 1 hour)
TOKEN_EXPIRY = int(os.getenv("MAHAVISHNU_TOKEN_EXPIRY", "3600"))


def _auth_enabled() -> bool:
    return os.getenv("MAHAVISHNU_AUTH_ENABLED", "true").lower() == "true"


# Warn if using insecure defaults
_INSECURE_CONFIG = JWT_SECRET == _DEFAULT_DEV_SECRET or not _auth_enabled()
if _INSECURE_CONFIG:
    logger.warning(
        "⚠️  SECURITY WARNING: WebSocket using insecure configuration! "
        "Set MAHAVISHNU_JWT_SECRET and MAHAVISHNU_AUTH_ENABLED=true for production."
    )


def get_authenticator() -> WebSocketAuthenticator | None:
    """Get configured WebSocket authenticator.

    Returns:
        WebSocketAuthenticator instance if JWT secret is configured,
        None for development mode
    """
    if not _auth_enabled():
        logger.info("WebSocket authentication disabled (development mode)")
        return None

    if JWT_SECRET == "dev-secret-change-in-production-now":
        logger.warning(
            "Using default JWT secret - please set MAHAVISHNU_JWT_SECRET "
            "environment variable in production"
        )

    return WebSocketAuthenticator(
        secret=JWT_SECRET,
        algorithm="HS256",
        token_expiry=TOKEN_EXPIRY,
    )


def generate_token(user_id: str, permissions: list[str] | None = None) -> str:
    """Generate a JWT token for testing or development.

    Args:
        user_id: User identifier
        permissions: List of permissions (default: ["read"])

    Returns:
        JWT token string

    Example:
        >>> token = generate_token("user123", ["read", "write"])
        >>> print(f"Token: {token}")
    """
    authenticator = get_authenticator()
    if authenticator is None:
        # Development mode - create a temporary authenticator
        authenticator = WebSocketAuthenticator(
            secret=JWT_SECRET,
            algorithm="HS256",
            token_expiry=TOKEN_EXPIRY,
        )

    return authenticator.create_token(
        {
            "user_id": user_id,
            "permissions": permissions or ["read"],
        }
    )


def verify_token(token: str) -> dict[str, object] | None:
    """Verify a JWT token.

    Args:
        token: JWT token to verify

    Returns:
        Token payload if valid, None otherwise
    """
    authenticator = get_authenticator()
    if authenticator is None:
        # Development mode - create a temporary authenticator
        authenticator = WebSocketAuthenticator(
            secret=JWT_SECRET,
            algorithm="HS256",
            token_expiry=TOKEN_EXPIRY,
        )

    return authenticator.verify_token(token)
