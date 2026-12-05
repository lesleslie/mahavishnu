"""Permissions and RBAC module for Mahavishnu."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING

import jwt
from pydantic import BaseModel, Field

from .errors import ConfigurationError

if TYPE_CHECKING:
    from .config import MahavishnuSettings


class Permission(StrEnum):
    READ_REPO = "read_repo"
    WRITE_REPO = "write_repo"
    EXECUTE_WORKFLOW = "execute_workflow"
    MANAGE_WORKFLOWS = "manage_workflows"
    LIST_WORKFLOWS = "list_workflows"
    VIEW_WORKFLOW_STATUS = "view_workflow_status"
    CANCEL_WORKFLOW = "cancel_workflow"
    READ_ADAPTERS = "read_adapters"
    MANAGE_TERMINALS = "manage_terminals"
    READ_APPROVAL = "read_approval"
    READ_WEBHOOK = "read_webhook"
    READ_PLAN_INDEX = "read_plan_index"
    # Phase 3 of MCP MCP retirement — durable ecosystem service/event records
    # (see ``docs/plans/2026-09-16-mcp-mcp-retirement-plan.md``). ``READ_*``
    # gates ``mahavishnu_get_service`` / ``mahavishnu_list_services`` /
    # ``mahavishnu_list_events``; ``WRITE_*`` gates ``mahavishnu_upsert_service``
    # / ``mahavishnu_record_event``.
    READ_ECOSYSTEM_STATE = "read_ecosystem_state"
    WRITE_ECOSYSTEM_STATE = "write_ecosystem_state"
    # Gates ``mahavishnu_get_bodai_status`` — reads the Oneiric EventBridge
    # stream (Redis Streams) and groups the envelopes by publishing source.
    # See ``docs/plans/2026-11-28-slash-command-consolidation.md``.
    READ_EVENT_BUS = "read_event_bus"
    # Gates ``mahavishnu_merge_to_main`` — runs the trunk-based merge cycle
    # (review → gate → squash → consolidation gate → cleanup). The identity
    # is caller-supplied, so this permission documents the capability
    # rather than authorising it; the tool refuses to push at all, for the
    # same reason. See
    # ``docs/plans/2026-11-28-slash-command-consolidation.md``.
    EXECUTE_MERGE_PIPELINE = "execute_merge_pipeline"


class Role(BaseModel):
    name: str
    # ``permissions`` accepts both ``Permission`` enum instances and
    # string permission names (e.g. ``"read"``, ``"write"``). The latter
    # are how ``mcp_common.auth.permissions.Permission`` values are
    # forwarded through ``@require_mcp_auth``: the decorator passes the
    # string value, the role holds it as a string, and ``check_permission``
    # compares by ``.value`` (or by string equality) so both enums can
    # co-exist in the same role's permission set without Pydantic
    # rejecting foreign-enum instances. Per-repository scoping is still
    # enforced via ``allowed_repos``.
    permissions: list[Permission | str]
    allowed_repos: list[str] | None = None  # None = all repos


class User(BaseModel):
    user_id: str
    roles: list[Role]
    email: str | None = None
    name: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class RBACManager:
    """Role-Based Access Control manager for Mahavishnu."""

    def __init__(self, config: MahavishnuSettings):
        self.config = config
        self.users: dict[str, User] = {}
        self.roles: dict[str, Role] = {}

        # Initialize default roles
        self._init_default_roles()

    def _init_default_roles(self):
        """Initialize default roles for the system."""
        # Admin role - full access. The mcp_common Permission values
        # ('read', 'write', 'delete', 'admin') are added as string
        # entries so admin grants satisfy BOTH the project-local
        # ``@require_mcp_auth`` checks (which forward string permission
        # values from mcp_common) AND the in-app ``RBACManager`` checks.
        # Per-repository scoping (``allowed_repos=None`` for admin means
        # "all repos") is preserved as the only blanket grant.
        admin_role = Role(
            name="admin",
            permissions=list(Permission) + ["read", "write", "delete", "admin"],
            allowed_repos=None,  # All repos
        )
        self.roles["admin"] = admin_role

        # Developer role - limited access
        developer_role = Role(
            name="developer",
            permissions=[
                Permission.READ_REPO,
                Permission.EXECUTE_WORKFLOW,
                Permission.LIST_WORKFLOWS,
                Permission.VIEW_WORKFLOW_STATUS,
                Permission.READ_EVENT_BUS,
                Permission.EXECUTE_MERGE_PIPELINE,
            ],
            allowed_repos=[],  # Will be set per user
        )
        self.roles["developer"] = developer_role

        # Viewer role - read-only access
        viewer_role = Role(
            name="viewer",
            permissions=[
                Permission.READ_REPO,
                Permission.LIST_WORKFLOWS,
                Permission.VIEW_WORKFLOW_STATUS,
                Permission.READ_EVENT_BUS,
            ],
            allowed_repos=[],
        )
        self.roles["viewer"] = viewer_role

        # Plan reader role — the identity the fleet presents when it reads
        # the plan-index surfaces (the execution-index ranking and its
        # siblings). It carries exactly one permission: the ranking is a
        # read of tracked documents, and the surface that names what the
        # control plane believes should be worked on next is the one worth
        # guarding.
        #
        # Implements: REQ-EXECIDX-014
        #
        # The role alone is not enough. ``admin`` also carries
        # ``READ_PLAN_INDEX``, and a caller that can reach the server can
        # mint itself any registered role — so the gate additionally
        # demands the fleet credential (see ``mahavishnu.mcp.fleet_auth``).
        # Name plus credential are two independent factors.
        plan_reader_role = Role(
            name="plan_reader",
            permissions=[Permission.READ_PLAN_INDEX],
            allowed_repos=None,
        )
        self.roles["plan_reader"] = plan_reader_role

        # Internal service role — the identity mahavishnu's own substrate
        # client presents on its self-call to the KV tools
        # (``mahavishnu_kv_*``). Granted exactly the ecosystem-state
        # permissions those tools gate on and nothing more: the self-call
        # reads and writes the substrate, it does not administer the
        # fleet. `allowed_repos=None` because the substrate is not
        # repo-scoped.
        #
        # ``READ_PLAN_INDEX`` is here because the plan-index producer
        # reads and writes the ``plan_index/`` namespace through the KV
        # surface, and that namespace now needs the same permission the
        # plan-index tools already demand. It is the narrowest grant that
        # keeps the producer working: the producer is the only thing
        # inside this process that reads the plan index.
        internal_service_role = Role(
            name="internal_service",
            permissions=[
                Permission.READ_ECOSYSTEM_STATE,
                Permission.WRITE_ECOSYSTEM_STATE,
                Permission.READ_PLAN_INDEX,
            ],
            allowed_repos=None,
        )
        self.roles["internal_service"] = internal_service_role

    async def create_user(
        self, user_id: str, roles: list[str], allowed_repos: list[str] | None = None
    ) -> User:
        """Create a new user with specified roles."""
        return self._build_user(user_id, roles, allowed_repos)

    def create_user_sync(
        self, user_id: str, roles: list[str], allowed_repos: list[str] | None = None
    ) -> User:
        """Synchronous :meth:`create_user`.

        ``create_user`` is async by interface convention but performs no
        awaiting, so a caller that runs outside an event loop (the app
        bootstrap, which registers the internal service principal) needs
        a way to register a principal without one. Both paths share
        :meth:`_build_user`, so there is one implementation.
        """
        return self._build_user(user_id, roles, allowed_repos)

    def _build_user(
        self, user_id: str, roles: list[str], allowed_repos: list[str] | None
    ) -> User:
        """Build and record a user from its role names."""
        role_objects = []
        for role_name in roles:
            if role_name in self.roles:
                # Create a copy of the role with user-specific repo permissions
                role_copy = self.roles[role_name].model_copy()
                role_copy.allowed_repos = allowed_repos
                role_objects.append(role_copy)

        user = User(user_id=user_id, roles=role_objects)
        self.users[user_id] = user
        return user

    async def check_permission(
        self, user_id: str, repo: str, permission: Permission
    ) -> bool:
        """Check if user has permission for repo.

        Normalizes the requested permission to a canonical string value
        so the ``in`` check works across BOTH the project-local
        ``Permission`` enum (``READ_REPO`` = 'read_repo') and the
        ``mcp_common.auth.permissions.Permission`` enum (``READ`` = 'read').
        The two are different classes; Python ``in`` compares by identity,
        so without value-comparison the admin role's permissions are
        invisible to the other enum's checks. Per-repository scoping is
        still enforced via ``role.allowed_repos`` so the audit trail and
        per-repo ACLs are preserved.
        """
        if isinstance(permission, str):
            perm_value = permission.lower()
        elif hasattr(permission, "value"):
            perm_value = str(permission.value).lower()
        else:
            perm_value = str(permission).lower()

        if user_id not in self.users:
            return False

        user = self.users[user_id]

        has_permission = False
        for role in user.roles:
            # Compare by string value so both ``Permission.READ_REPO``
            # (value 'read_repo') and ``MCPPermission.READ`` (value 'read')
            # pass for an admin whose role grants both via the widened
            # permission list. Allowed_repos still gates per-repo.
            role_perm_values = {
                (p.value if isinstance(p, Permission) else str(p)).lower()  # ty: ignore[missing-attribute]
                for p in role.permissions
            }
            if perm_value in role_perm_values and (
                role.allowed_repos is None or repo in role.allowed_repos
            ):
                has_permission = True
                break

        return has_permission

    async def get_user_permissions(self, user_id: str, repo: str) -> list[Permission]:
        """Get all permissions for a user on a specific repo."""
        if user_id not in self.users:
            return []

        user = self.users[user_id]
        permissions: set[Permission] = set()

        for role in user.roles:
            # If role allows all repos or user has access to this specific repo
            if role.allowed_repos is None or repo in role.allowed_repos:
                # role.permissions is list[Permission | str] (the str entries
                # are bridge values from mcp_common's widened permission model;
                # this method's return type is the canonical Permission enum).
                permissions.update(
                    p for p in role.permissions if isinstance(p, Permission)
                )

        return list(permissions)

    async def filter_repos_by_permission(
        self, user_id: str, permission: Permission
    ) -> list[str]:
        """Get all repos a user has a specific permission for."""
        if user_id not in self.users:
            return []

        user = self.users[user_id]
        repos = set()

        for role in user.roles:
            if permission in role.permissions:
                if role.allowed_repos is None:
                    # This is a special case - we can't return "all repos" without knowing the full repo list
                    # In practice, this would need to be handled differently
                    continue
                else:
                    repos.update(role.allowed_repos)

        return list(repos)


class JWTManager:
    """JWT token management for authentication."""

    # Minimum entropy requirements for JWT secrets
    MIN_SECRET_LENGTH = 32  # characters

    def __init__(self, config: MahavishnuSettings):
        self.config = config

        # Critical security: Never use hardcoded secrets
        if not config.auth.secret:
            raise ConfigurationError(
                "MAHAVISHNU_AUTH_SECRET environment variable must be set. "
                "Generate a secure secret with: python -c 'import secrets; print(secrets.token_urlsafe(32))'"
            )

        # Validate minimum entropy (length check as proxy for entropy)
        if len(config.auth.secret) < self.MIN_SECRET_LENGTH:
            raise ConfigurationError(
                f"JWT secret must be at least {self.MIN_SECRET_LENGTH} characters long. "
                f"Current length: {len(config.auth.secret)} characters. "
                "Generate a secure secret with: python -c 'import secrets; print(secrets.token_urlsafe(32))'"
            )

        self.secret = config.auth.secret
        self.algorithm = config.auth.algorithm
        self.expire_minutes = config.auth.expire_minutes

    def create_token(self, user_id: str, additional_claims: dict | None = None) -> str:
        """Create a JWT token for a user."""
        payload = {
            "user_id": user_id,
            "exp": datetime.now(tz=UTC) + timedelta(minutes=self.expire_minutes),
            "iat": datetime.now(tz=UTC),
            "type": "access",
        }

        if additional_claims:
            payload.update(additional_claims)

        token = jwt.encode(payload, self.secret, algorithm=self.algorithm)
        return token

    def verify_token(self, token: str) -> dict:
        """Verify a JWT token and return the payload."""
        try:
            payload = jwt.decode(token, self.secret, algorithms=[self.algorithm])
            return payload
        except jwt.ExpiredSignatureError as e:
            raise ValueError("Token has expired") from e
        except jwt.InvalidTokenError as e:
            raise ValueError("Invalid token") from e

    def refresh_token(self, token: str) -> str:
        """Refresh an existing token."""
        payload = self.verify_token(token)
        # Remove exp to create fresh expiration
        if "exp" in payload:
            del payload["exp"]

        payload["exp"] = datetime.now(tz=UTC) + timedelta(minutes=self.expire_minutes)
        payload["refreshed_at"] = datetime.now(tz=UTC).isoformat()

        return jwt.encode(payload, self.secret, algorithm=self.algorithm)


class CrossProjectAuth:
    """Shared authentication for cross-project communication."""

    def __init__(self, shared_secret: str):
        self.shared_secret = shared_secret

    def sign_message(self, message: dict) -> str:
        """HMAC-SHA256 signature for cross-project messages"""
        import hashlib
        import hmac
        import json

        message_str = json.dumps(message, sort_keys=True)
        hmac_obj = hmac.new(
            self.shared_secret.encode(), message_str.encode(), hashlib.sha256
        )
        return hmac_obj.hexdigest()

    def verify_message(self, message: dict, signature: str) -> bool:
        """Verify message signature"""
        import hmac

        expected = self.sign_message(message)
        return hmac.compare_digest(expected, signature)
