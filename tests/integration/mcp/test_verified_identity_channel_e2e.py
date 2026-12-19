"""End-to-end proof of the verified identity channel.

The unit tests pin the registry and the gate's branches in isolation.
This suite pins the **wiring**: a real FastMCP server, the real
``AuthContextMiddleware``, the real ``@require_mcp_auth`` decorator, and
a real MCP client session — so the credential the client presents
reaches the middleware, the middleware records the principal it is
bound to, and the gate authorises *that* principal rather than the name
the caller sent.

The proof is one comparison. The same tool, the same ``user_id``
argument, called twice:

* with a credential the server has bound to a principal → ``ok``;
* with no credential → ``AUTH_IDENTITY_UNVERIFIED``.

Without the fix, both calls would have been authorised by the claim.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from fastmcp import Client, FastMCP
import pytest

from mahavishnu.core.permissions import Permission
from mahavishnu.core.principals import PrincipalSpec, write_principals
import mahavishnu.mcp.auth as mcp_auth
from mahavishnu.mcp.auth import require_mcp_auth
from mahavishnu.mcp.identity import MODE_VERIFIED
from mahavishnu.mcp.middleware.auth_context import AuthContextMiddleware

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

CREDENTIAL_ENV_VAR = "MAHAVISHNU_E2E_CREDENTIAL"
CREDENTIAL = "e2e-credential-value-that-is-long-enough-0000"


class _SpyRBAC:
    """An RBAC manager that records the identity it was asked about."""

    def __init__(self) -> None:
        self.asked_about: list[str] = []

    async def check_permission(
        self, user_id: str, repo: str, permission: Permission
    ) -> bool:
        self.asked_about.append(user_id)
        return True


@pytest.fixture
def verified(monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    """Pin the identity mode to ``verified`` on both sides of the wire.

    The middleware reads the mode from the settings it is given; the
    gate reads it from the module. Both have to agree, so both are
    pinned here.
    """
    settings = SimpleNamespace(identity=SimpleNamespace(mode=MODE_VERIFIED))
    monkeypatch.setattr(mcp_auth, "identity_mode", lambda *a, **k: MODE_VERIFIED)
    monkeypatch.setattr(
        "mahavishnu.mcp.middleware.auth_context.identity_mode",
        lambda *a, **k: MODE_VERIFIED,
    )
    yield settings


def _build_server(
    settings: Any,
    rbac: _SpyRBAC,
    headers: dict[str, str] | None,
) -> FastMCP:
    """Build a server with the real middleware and the real gate."""
    mcp = FastMCP(name="identity-channel-e2e")
    mcp.add_middleware(
        AuthContextMiddleware(
            settings=settings,
            headers_source=lambda: headers,
        )
    )

    @mcp.tool(name="gated")
    @require_mcp_auth(rbac_manager=rbac, required_permission=Permission.READ_REPO)
    async def gated(user_id: str | None = None) -> dict:
        """A tool whose identity comes from the credential, not the claim."""
        return {"status": "success"}

    return mcp


async def _call(mcp: FastMCP, user_id: str | None) -> dict:
    """Call the gated tool and unwrap the envelope."""
    async with Client(mcp) as client:
        result = await client.call_tool("gated", {"user_id": user_id})
    structured = result.structured_content or {}
    payload = structured.get("result", structured)
    assert isinstance(payload, dict)
    return payload


@pytest.mark.asyncio
async def test_a_credential_names_the_principal_the_gate_authorises(
    verified: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The claim says one thing; the credential says another; the credential wins."""
    principals_file = tmp_path / "principals.yaml"
    monkeypatch.setenv("MAHAVISHNU_PRINCIPALS_FILE", str(principals_file))
    monkeypatch.setenv(CREDENTIAL_ENV_VAR, CREDENTIAL)
    write_principals(
        [
            PrincipalSpec(
                user_id="mahavishnu-e2e-operator",
                roles=["admin"],
                credential_env_var=CREDENTIAL_ENV_VAR,
            )
        ],
        principals_file,
    )

    rbac = _SpyRBAC()
    mcp = _build_server(
        verified,
        rbac,
        {"Authorization": f"Bearer {CREDENTIAL}"},
    )

    payload = await _call(mcp, user_id="admin")

    assert payload["status"] == "success"
    assert rbac.asked_about == ["mahavishnu-e2e-operator"]


@pytest.mark.asyncio
async def test_a_claim_without_a_credential_is_denied(
    verified: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A name on its own no longer reaches the tool.

    Before the fix this call was authorised, because the RBAC lookup was
    asked about the name the caller wrote. Now the gate asks about a
    principal the server verified, and there is none.
    """
    principals_file = tmp_path / "principals.yaml"
    monkeypatch.setenv("MAHAVISHNU_PRINCIPALS_FILE", str(principals_file))
    monkeypatch.setenv(CREDENTIAL_ENV_VAR, CREDENTIAL)
    write_principals(
        [
            PrincipalSpec(
                user_id="mahavishnu-e2e-operator",
                roles=["admin"],
                credential_env_var=CREDENTIAL_ENV_VAR,
            )
        ],
        principals_file,
    )

    rbac = _SpyRBAC()
    mcp = _build_server(verified, rbac, None)

    payload = await _call(mcp, user_id="admin")

    assert payload["status"] == "error"
    assert payload["error_code"] == "AUTH_IDENTITY_UNVERIFIED"
    assert rbac.asked_about == [], (
        "the RBAC lookup must not run for an unverified caller"
    )


@pytest.mark.asyncio
async def test_an_unregistered_credential_is_denied(
    verified: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A credential the server does not recognise is not a way in.

    It is not a downgrade to the claim either: presenting a bad
    credential is a refusal, not an invitation to fall back.
    """
    principals_file = tmp_path / "principals.yaml"
    monkeypatch.setenv("MAHAVISHNU_PRINCIPALS_FILE", str(principals_file))
    monkeypatch.setenv(CREDENTIAL_ENV_VAR, CREDENTIAL)
    write_principals(
        [
            PrincipalSpec(
                user_id="mahavishnu-e2e-operator",
                roles=["admin"],
                credential_env_var=CREDENTIAL_ENV_VAR,
            )
        ],
        principals_file,
    )

    rbac = _SpyRBAC()
    mcp = _build_server(
        verified,
        rbac,
        {"Authorization": "Bearer not-the-registered-credential"},
    )

    payload = await _call(mcp, user_id="admin")

    assert payload["status"] == "error"
    assert payload["error_code"] == "AUTH_IDENTITY_UNVERIFIED"
    assert rbac.asked_about == []
