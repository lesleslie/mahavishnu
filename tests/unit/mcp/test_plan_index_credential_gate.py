"""The plan-index surfaces are not reachable by name alone (REQ-EXECIDX-012).

``Permission.READ_PLAN_INDEX`` gates the ranking that says what the
control plane believes should be worked on next. Every other permission
in this codebase is satisfied by an identity the *caller* supplies:
``AuthContextMiddleware`` reads ``user_id`` from the tool-call
arguments, and ``require_mcp_auth``'s own docstring says the RBAC check
"is not by itself an identity proof ... a caller that names an existing
user id would pass it."

A caller that can reach the server can also mint itself any registered
role — ``admin`` carries ``READ_PLAN_INDEX`` too. So the permission is
satisfied only when the request *also* presented the fleet credential.

These tests pin:

* the credential itself (configured in the environment, verified in
  constant time, and absent-means-denied);
* that the gate refuses a caller that names a permitted principal
  without the credential — including ``admin``;
* that the gate allows the principal once the credential is verified;
* that every other permission is unaffected — the credential requirement
  has no blast radius beyond the plan-index surfaces;
* that the principal is registered at startup, so it survives a restart;
* that the middleware records the verification without clobbering the
  caller's claimed identity.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, ClassVar

from key_value.aio.errors import DeserializationError
import pytest

from mahavishnu.core.permissions import Permission, RBACManager
from mahavishnu.mcp.auth import require_mcp_auth
from mahavishnu.mcp.fleet_auth import (
    FLEET_CREDENTIAL_ENV_VAR,
    FLEET_CREDENTIAL_STATE_KEY,
    MIN_FLEET_CREDENTIAL_LENGTH,
    PLAN_READER_USER_ID,
    fleet_credential,
    fleet_credential_verified,
    verify_fleet_credential,
)

CREDENTIAL = "a-fleet-credential-of-at-least-thirty-two-characters"


# =============================================================================
# FIXTURES
# =============================================================================


@pytest.fixture
def configured_credential(monkeypatch: pytest.MonkeyPatch) -> str:
    """Configure the fleet credential in the environment."""
    monkeypatch.setenv(FLEET_CREDENTIAL_ENV_VAR, CREDENTIAL)
    return CREDENTIAL


@pytest.fixture
def rbac() -> RBACManager:
    """A real RBAC manager — real roles, real permission semantics."""
    manager = RBACManager(SimpleNamespace())
    manager.create_user_sync(PLAN_READER_USER_ID, roles=["plan_reader"])
    manager.create_user_sync("admin-principal", roles=["admin"])
    manager.create_user_sync("a-plain-reader", roles=["viewer"])
    return manager


def _plan_index_tool(manager: RBACManager) -> Any:
    decorator = require_mcp_auth(
        rbac_manager=manager, required_permission=Permission.READ_PLAN_INDEX
    )

    @decorator
    async def tool(user_id: str | None = None) -> dict:
        return {"status": "success"}

    return tool


def _other_permission_tool(manager: RBACManager) -> Any:
    decorator = require_mcp_auth(
        rbac_manager=manager, required_permission=Permission.READ_EVENT_BUS
    )

    @decorator
    async def tool(user_id: str | None = None) -> dict:
        return {"status": "success"}

    return tool


async def _async_true() -> bool:
    return True


async def _async_false() -> bool:
    return False


def _set_credential_verified(monkeypatch: pytest.MonkeyPatch, value: bool) -> None:
    monkeypatch.setattr(
        "mahavishnu.mcp.auth.fleet_credential_verified",
        _async_true if value else _async_false,
        raising=True,
    )


# =============================================================================
# THE CREDENTIAL
# =============================================================================


class TestFleetCredential:
    def test_verify_accepts_the_configured_credential(
        self, configured_credential: str
    ) -> None:
        assert verify_fleet_credential(configured_credential) is True

    def test_verify_rejects_a_wrong_credential(
        self, configured_credential: str
    ) -> None:
        assert verify_fleet_credential("not-the-credential") is False

    def test_verify_rejects_none_and_empty(self, configured_credential: str) -> None:
        assert verify_fleet_credential(None) is False
        assert verify_fleet_credential("") is False

    def test_unset_variable_means_no_credential(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Fail-closed: an unset credential grants nothing."""
        monkeypatch.delenv(FLEET_CREDENTIAL_ENV_VAR, raising=False)

        assert fleet_credential() is None
        assert verify_fleet_credential(CREDENTIAL) is False

    def test_short_value_is_treated_as_no_credential(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A truncated secret must not become a usable one."""
        monkeypatch.setenv(FLEET_CREDENTIAL_ENV_VAR, "too-short")

        assert fleet_credential() is None
        assert verify_fleet_credential("too-short") is False

    def test_minimum_length_is_enforced(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(
            FLEET_CREDENTIAL_ENV_VAR, "x" * (MIN_FLEET_CREDENTIAL_LENGTH - 1)
        )
        assert fleet_credential() is None

        monkeypatch.setenv(FLEET_CREDENTIAL_ENV_VAR, "x" * MIN_FLEET_CREDENTIAL_LENGTH)
        assert fleet_credential() is not None


# =============================================================================
# THE ROLE
# =============================================================================


class TestPlanReaderRole:
    def test_role_exists(self) -> None:
        manager = RBACManager(SimpleNamespace())

        assert "plan_reader" in manager.roles

    def test_role_carries_exactly_one_permission(self) -> None:
        manager = RBACManager(SimpleNamespace())
        role = manager.roles["plan_reader"]

        assert role.permissions == [Permission.READ_PLAN_INDEX]

    def test_role_is_not_repo_scoped(self) -> None:
        """The ranking is a read of tracked documents, not of one repo."""
        manager = RBACManager(SimpleNamespace())

        assert manager.roles["plan_reader"].allowed_repos is None

    def test_role_is_narrower_than_admin(self) -> None:
        manager = RBACManager(SimpleNamespace())

        assert len(manager.roles["plan_reader"].permissions) < len(
            manager.roles["admin"].permissions
        )


# =============================================================================
# THE GATE
# =============================================================================


class TestPlanIndexIsNotClaimableByName:
    """The name alone must not be enough."""

    @pytest.mark.asyncio
    async def test_naming_a_permitted_principal_is_denied(
        self, rbac: RBACManager, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """RBAC would resolve the plan reader; the credential must not be there."""
        _set_credential_verified(monkeypatch, False)

        result = await _plan_index_tool(rbac)(user_id=PLAN_READER_USER_ID)

        assert result["status"] == "error"
        assert result["error_code"] == "AUTH_CREDENTIAL_REQUIRED"
        assert "fleet credential" in result["error"]

    @pytest.mark.asyncio
    async def test_admin_is_denied_without_the_credential(
        self, rbac: RBACManager, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``admin`` carries the permission too — the credential still binds.

        This is the property that makes the credential worth having: a
        caller that can mint itself an admin role still cannot read the
        ranking without the secret.
        """
        _set_credential_verified(monkeypatch, False)

        result = await _plan_index_tool(rbac)(user_id="admin-principal")

        assert result["status"] == "error"
        assert result["error_code"] == "AUTH_CREDENTIAL_REQUIRED"

    @pytest.mark.asyncio
    async def test_a_credential_without_the_permission_is_still_denied(
        self, rbac: RBACManager, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The credential does not grant on its own — the role still does."""
        _set_credential_verified(monkeypatch, True)

        result = await _plan_index_tool(rbac)(user_id="a-plain-reader")

        assert result["status"] == "error"
        assert result["error_code"] == "PERMISSION_DENIED"

    @pytest.mark.asyncio
    async def test_a_verified_credential_is_allowed(
        self, rbac: RBACManager, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _set_credential_verified(monkeypatch, True)

        result = await _plan_index_tool(rbac)(user_id=PLAN_READER_USER_ID)

        assert result == {"status": "success"}

    @pytest.mark.asyncio
    async def test_admin_with_the_credential_is_allowed(
        self, rbac: RBACManager, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _set_credential_verified(monkeypatch, True)

        result = await _plan_index_tool(rbac)(user_id="admin-principal")

        assert result == {"status": "success"}

    @pytest.mark.asyncio
    async def test_missing_user_id_still_reports_auth_required(
        self, rbac: RBACManager, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The credential is not an identity — the name is still required."""
        _set_credential_verified(monkeypatch, True)

        result = await _plan_index_tool(rbac)(user_id=None)

        assert result["status"] == "error"
        assert result["error_code"] == "AUTH_REQUIRED"


class TestOtherPermissionsAreUnaffected:
    """The credential requirement has no blast radius beyond the index."""

    @pytest.mark.asyncio
    async def test_other_permission_needs_no_credential(
        self, rbac: RBACManager, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _set_credential_verified(monkeypatch, False)

        result = await _other_permission_tool(rbac)(user_id="a-plain-reader")

        assert result == {"status": "success"}


# =============================================================================
# THE PRINCIPAL IS REGISTERED AT STARTUP
# =============================================================================


class TestBootstrapRegistration:
    def test_principal_is_registered(self) -> None:
        from mahavishnu.core.bootstrap import _register_plan_reader_user

        manager = RBACManager(SimpleNamespace())
        _register_plan_reader_user(manager)

        assert PLAN_READER_USER_ID in manager.users
        assert [role.name for role in manager.users[PLAN_READER_USER_ID].roles] == [
            "plan_reader"
        ]

    def test_registration_is_idempotent(self) -> None:
        from mahavishnu.core.bootstrap import _register_plan_reader_user

        manager = RBACManager(SimpleNamespace())
        _register_plan_reader_user(manager)
        _register_plan_reader_user(manager)

        assert len(manager.users) == 1

    def test_a_missing_registration_does_not_raise(self) -> None:
        """A bootstrap failure must not stop the app from starting."""
        from mahavishnu.core.bootstrap import _register_plan_reader_user

        class _Broken:
            users: ClassVar[dict[str, Any]] = {}

            def create_user_sync(self, *args: Any, **kwargs: Any) -> Any:
                raise ValueError("boom")

        _register_plan_reader_user(_Broken())

    def test_an_unexpected_registration_failure_propagates(self) -> None:
        """Only an invalid principal is swallowed; a defect still surfaces."""
        from mahavishnu.core.bootstrap import _register_plan_reader_user

        class _Defective:
            users: ClassVar[dict[str, Any]] = {}

            def create_user_sync(self, *args: Any, **kwargs: Any) -> Any:
                raise RuntimeError("boom")

        with pytest.raises(RuntimeError, match="boom"):
            _register_plan_reader_user(_Defective())


# =============================================================================
# THE MIDDLEWARE
# =============================================================================


class _FakeFastMCPContext:
    def __init__(self) -> None:
        self.state: dict[str, Any] = {}

    async def set_state(self, key: str, value: Any) -> None:
        self.state[key] = value

    async def get_state(self, key: str) -> Any:
        return self.state.get(key)


class _FakeMiddlewareContext:
    def __init__(self, arguments: dict[str, Any]) -> None:
        self.message = type("Msg", (), {"arguments": arguments})()
        self.fastmcp_context = _FakeFastMCPContext()


async def _noop() -> str:
    return "ok"


class TestMiddlewareRecordsTheCredential:
    @pytest.mark.asyncio
    async def test_verified_credential_is_recorded(
        self, configured_credential: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mahavishnu.mcp.middleware import auth_context as ac

        monkeypatch.setattr(
            ac,
            "request_headers",
            lambda: {"authorization": f"Bearer {configured_credential}"},
        )

        ctx = _FakeMiddlewareContext({"user_id": PLAN_READER_USER_ID})
        await ac.AuthContextMiddleware().on_call_tool(ctx, lambda _c: _noop())

        assert ctx.fastmcp_context.state[FLEET_CREDENTIAL_STATE_KEY] is True

    @pytest.mark.asyncio
    async def test_absent_credential_is_recorded_as_false(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mahavishnu.mcp.middleware import auth_context as ac

        monkeypatch.setattr(ac, "request_headers", dict)

        ctx = _FakeMiddlewareContext({"user_id": PLAN_READER_USER_ID})
        await ac.AuthContextMiddleware().on_call_tool(ctx, lambda _c: _noop())

        assert ctx.fastmcp_context.state[FLEET_CREDENTIAL_STATE_KEY] is False

    @pytest.mark.asyncio
    async def test_the_claimed_identity_is_not_clobbered(
        self, configured_credential: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The fleet sends the credential on every call to this server.

        Substituting it for the caller's claim would change the identity
        that every other tool's gate authorizes against.
        """
        from mahavishnu.mcp.middleware import auth_context as ac

        monkeypatch.setattr(
            ac,
            "request_headers",
            lambda: {"authorization": f"Bearer {configured_credential}"},
        )

        ctx = _FakeMiddlewareContext({"user_id": "someone-else"})
        await ac.AuthContextMiddleware().on_call_tool(ctx, lambda _c: _noop())

        assert ctx.fastmcp_context.state["mahavishnu.user_id"] == "someone-else"


class _StateReadContext:
    """Context stand-in whose state read returns a value or raises."""

    def __init__(self, value: object = None, error: Exception | None = None) -> None:
        self._value = value
        self._error = error

    async def get_state(self, _key: str) -> object:
        if self._error is not None:
            raise self._error
        return self._value


def _raising(error: Exception) -> Any:
    def _raise() -> Any:
        raise error

    return _raise


def _patch_get_context(monkeypatch: pytest.MonkeyPatch, value: Any) -> None:
    from fastmcp.server import dependencies

    monkeypatch.setattr(dependencies, "get_context", value)


class TestFleetCredentialVerifiedFailClosed:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "error",
        [
            ImportError("fastmcp unavailable"),
            RuntimeError("No active context found."),
        ],
    )
    async def test_context_unavailable_is_not_verified(
        self, monkeypatch: pytest.MonkeyPatch, error: Exception
    ) -> None:
        _patch_get_context(monkeypatch, _raising(error))

        assert await fleet_credential_verified() is False

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "error",
        [
            RuntimeError("no session"),
            TypeError("bad state"),
            AttributeError("no get_state"),
            DeserializationError("bad state payload"),
        ],
    )
    async def test_state_read_failure_is_not_verified(
        self, monkeypatch: pytest.MonkeyPatch, error: Exception
    ) -> None:
        _patch_get_context(monkeypatch, lambda: _StateReadContext(error=error))

        assert await fleet_credential_verified() is False

    @pytest.mark.asyncio
    async def test_an_unexpected_failure_propagates(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_get_context(
            monkeypatch, lambda: _StateReadContext(error=ValueError("bug"))
        )

        with pytest.raises(ValueError):
            await fleet_credential_verified()

    @pytest.mark.asyncio
    async def test_verified_state_is_true(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_get_context(monkeypatch, lambda: _StateReadContext(value=True))

        assert await fleet_credential_verified() is True
