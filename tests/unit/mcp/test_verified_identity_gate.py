"""Tests for the auth gate's verified-identity branch.

The gate used to answer "may this user id exercise this permission"
about a name the *caller* wrote into the tool-call arguments. A caller
that named an existing principal passed the RBAC lookup, so every
permission in the system was reachable by claiming a name.

These tests pin the two modes:

``claimed``
    The behaviour that already exists — the claim is the identity.

``verified``
    The gate authorises only the principal the *server* bound to the
    credential the request presented. The claim is not consulted, and a
    request with no recognised credential is denied.

The assertion that matters is the one on the spy: the RBAC lookup is
asked about the verified principal, so the name the gate authorises is
one the server chose.
"""

from __future__ import annotations

import pytest

import mahavishnu.mcp.auth as mcp_auth
from mahavishnu.core.errors import ConfigurationError
from mahavishnu.core.permissions import Permission
from mahavishnu.mcp.auth import require_mcp_auth, resolved_user_id
from mahavishnu.mcp.identity import MODE_CLAIMED, MODE_VERIFIED


class _SpyRBAC:
    """An RBAC manager that records the identity it was asked about."""

    def __init__(self, allowed: bool = True) -> None:
        self.allowed = allowed
        self.asked_about: str | None = None
        self.calls = 0

    async def check_permission(
        self, user_id: str, repo: str, permission: Permission
    ) -> bool:
        self.asked_about = user_id
        self.calls += 1
        return self.allowed


@pytest.fixture
def claimed_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin the identity mode to ``claimed``."""
    monkeypatch.setattr(mcp_auth, "identity_mode", lambda *a, **k: MODE_CLAIMED)


@pytest.fixture
def verified_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin the identity mode to ``verified``."""
    monkeypatch.setattr(mcp_auth, "identity_mode", lambda *a, **k: MODE_VERIFIED)


def _pin_principal(monkeypatch: pytest.MonkeyPatch, principal: str | None) -> None:
    """Pin what the middleware verified for this request."""
    monkeypatch.setattr(
        mcp_auth,
        "verified_principal",
        _async_return(principal),
    )


def _async_return(value: str | None):
    async def _inner() -> str | None:
        return value

    return _inner


class TestClaimedModeIsUnchanged:
    """The default mode behaves exactly as it always has."""

    @pytest.mark.asyncio
    async def test_the_claim_is_the_identity(
        self, claimed_mode: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _pin_principal(monkeypatch, None)
        rbac = _SpyRBAC()
        decorator = require_mcp_auth(
            rbac_manager=rbac, required_permission=Permission.READ_REPO
        )

        @decorator
        async def tool(user_id: str | None = None) -> dict:
            return {"status": "success"}

        result = await tool(user_id="alice")
        assert result["status"] == "success"
        assert rbac.asked_about == "alice"

    @pytest.mark.asyncio
    async def test_a_missing_claim_is_still_auth_required(
        self, claimed_mode: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _pin_principal(monkeypatch, None)
        rbac = _SpyRBAC()
        decorator = require_mcp_auth(
            rbac_manager=rbac, required_permission=Permission.READ_REPO
        )

        @decorator
        async def tool(user_id: str | None = None) -> dict:
            return {"status": "success"}

        result = await tool()
        assert result["error_code"] == "AUTH_REQUIRED"


class TestVerifiedMode:
    """The verified mode authorises what the server verified."""

    @pytest.mark.asyncio
    async def test_the_verified_principal_is_authorised(
        self, verified_mode: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _pin_principal(monkeypatch, "mahavishnu-operator")
        rbac = _SpyRBAC()
        decorator = require_mcp_auth(
            rbac_manager=rbac, required_permission=Permission.READ_REPO
        )

        @decorator
        async def tool(user_id: str | None = None) -> dict:
            return {"status": "success"}

        result = await tool(user_id="alice")
        assert result["status"] == "success"
        assert rbac.asked_about == "mahavishnu-operator"

    @pytest.mark.asyncio
    async def test_the_claim_cannot_impersonate_a_privileged_principal(
        self, verified_mode: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The whole point: a claim cannot name a privileged principal.

        The caller claims ``admin``; the server verified a credential
        bound to a different principal, so the RBAC lookup is asked
        about the verified one and the claim is never consulted.
        """
        _pin_principal(monkeypatch, "mahavishnu-plan-reader")
        rbac = _SpyRBAC()
        decorator = require_mcp_auth(
            rbac_manager=rbac, required_permission=Permission.READ_REPO
        )

        @decorator
        async def tool(user_id: str | None = None) -> dict:
            return {"status": "success"}

        result = await tool(user_id="admin")
        assert result["status"] == "success"
        assert rbac.asked_about == "mahavishnu-plan-reader"
        assert rbac.asked_about != "admin"

    @pytest.mark.asyncio
    async def test_no_credential_is_denied(
        self, verified_mode: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A request with no recognised credential cannot reach the tool.

        It cannot reach it by naming a principal either — the claim is
        not consulted, so the gate denies before the RBAC lookup runs.
        """
        _pin_principal(monkeypatch, None)
        rbac = _SpyRBAC()
        decorator = require_mcp_auth(
            rbac_manager=rbac, required_permission=Permission.READ_REPO
        )

        @decorator
        async def tool(user_id: str | None = None) -> dict:
            return {"status": "success"}

        result = await tool(user_id="admin")
        assert result["status"] == "error"
        assert result["error_code"] == "AUTH_IDENTITY_UNVERIFIED"
        assert rbac.calls == 0, "the RBAC lookup must not run for an unverified caller"

    @pytest.mark.asyncio
    async def test_a_denied_permission_still_denies(
        self, verified_mode: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verification is not authorisation.

        A verified principal that the RBAC manager refuses is still
        refused — the credential proves who is speaking, the role
        decides what the speaker may do.
        """
        _pin_principal(monkeypatch, "mahavishnu-plan-reader")
        rbac = _SpyRBAC(allowed=False)
        decorator = require_mcp_auth(
            rbac_manager=rbac, required_permission=Permission.READ_REPO
        )

        @decorator
        async def tool(user_id: str | None = None) -> dict:
            return {"status": "success"}

        result = await tool(user_id="admin")
        assert result["error_code"] == "PERMISSION_DENIED"
        assert rbac.asked_about == "mahavishnu-plan-reader"


class TestAnUndeterminableModeDenies:
    """Uncertainty must not be answered with the more permissive mode."""

    @pytest.mark.asyncio
    async def test_an_unreadable_mode_denies(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The gate does not know which channel is live, so it denies.

        ``claimed`` is the more permissive channel. A gate that answered
        "I do not know" with it would quietly downgrade a verified
        channel back to the forgeable one — so the answer is a denial.
        """

        def _explode(*_args: object, **_kwargs: object) -> str:
            raise ConfigurationError("the settings could not be read")

        monkeypatch.setattr(mcp_auth, "identity_mode", _explode)
        _pin_principal(monkeypatch, None)
        rbac = _SpyRBAC()
        decorator = require_mcp_auth(
            rbac_manager=rbac, required_permission=Permission.READ_REPO
        )

        @decorator
        async def tool(user_id: str | None = None) -> dict:
            return {"status": "success"}

        result = await tool(user_id="admin")
        assert result["status"] == "error"
        assert result["error_code"] == "AUTH_IDENTITY_UNVERIFIED"
        assert rbac.calls == 0, (
            "the RBAC lookup must not run when the identity channel is unknown"
        )

    @pytest.mark.asyncio
    async def test_a_verified_principal_does_not_rescue_an_unknown_mode(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A credential does not make an unknown channel safe.

        The mode says *which* channel is live. If the server cannot say,
        a verified principal is not a licence to guess — the gate still
        denies.
        """

        def _explode(*_args: object, **_kwargs: object) -> str:
            raise ConfigurationError("the settings could not be read")

        monkeypatch.setattr(mcp_auth, "identity_mode", _explode)
        _pin_principal(monkeypatch, "mahavishnu-operator")
        rbac = _SpyRBAC()
        decorator = require_mcp_auth(
            rbac_manager=rbac, required_permission=Permission.READ_REPO
        )

        @decorator
        async def tool(user_id: str | None = None) -> dict:
            return {"status": "success"}

        result = await tool(user_id="admin")
        assert result["error_code"] == "AUTH_IDENTITY_UNVERIFIED"
        assert rbac.calls == 0


class TestResolvedUserIdAgreesWithTheGate:
    """A tool that authorises in its own body must use the same identity."""

    @pytest.mark.asyncio
    async def test_verified_mode_prefers_the_verified_principal(
        self, verified_mode: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _pin_principal(monkeypatch, "mahavishnu-operator")
        assert await resolved_user_id("alice") == "mahavishnu-operator"

    @pytest.mark.asyncio
    async def test_claimed_mode_keeps_the_claim(
        self, claimed_mode: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """In claimed mode the recorded identity is the caller's claim.

        The helper and the gate must answer the same question, or a
        tool would authorise against a different principal than the one
        the gate authenticated.
        """
        _pin_principal(monkeypatch, "mahavishnu-operator")
        assert await resolved_user_id("alice") == "alice"
