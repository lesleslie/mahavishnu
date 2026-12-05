"""Guard tests for the durable webhook receiver's production mount.

The receiver (:mod:`mahavishnu.webhooks.receiver`) was mounted from
inside ``_register_a2a_routes_block``, so the shipped configuration
(``a2a.enabled: false``) skipped the mount and the receiver was never
reachable. These tests assert the *effect* — the receiver answers on the
production HTTP app — rather than that a call site looks right, so they
fail if the mount drifts back behind the A2A gate.

Two invariants are locked here:

1. The durable receiver is mounted **regardless** of ``a2a.enabled``.
2. The durable mount is declared **before** the A2A catch-all ``/``.
   Starlette resolves mounts in declaration order, so a catch-all
   declared first swallows ``/durable-webhooks/webhook``.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Mount
from starlette.testclient import TestClient

from mahavishnu.mcp import bootstrap

pytestmark = pytest.mark.unit

# A valid WebhookIngress payload per the receiver's contract.
_VALID_PAYLOAD: dict[str, Any] = {
    "webhook_id": "wh-mount-guard",
    "source": "openclaw",
    "received_at": "2026-12-05T12:00:00Z",
    "payload_hash": "sha256:deadbeef",
    "metadata": {},
}


def _server(a2a_enabled: bool) -> SimpleNamespace:
    """Build a server whose ``http_app`` returns a real Starlette app.

    The mount blocks read ``server.app.config`` and patch
    ``server.server.http_app``; a real Starlette app is what lets the
    test observe the resulting route table and answer a request.
    """
    starlette_app = Starlette()
    return SimpleNamespace(
        server=SimpleNamespace(http_app=lambda **kwargs: starlette_app),
        app=SimpleNamespace(
            config=SimpleNamespace(
                a2a=SimpleNamespace(enabled=a2a_enabled),
                auth=SimpleNamespace(enabled=False, secret=None),
            ),
            _worker_manager=None,
        ),
        terminal_manager=None,
        mcp_client=None,
    )


def _mount_paths(app: Starlette) -> list[str]:
    """Return the declared paths of the app's Mount routes, in order."""
    return [route.path for route in app.routes if isinstance(route, Mount)]


@pytest.mark.req(["REQ-WEBHOOK-001"])
@pytest.mark.parametrize("a2a_enabled", [False, True])
async def test_durable_receiver_is_mounted_regardless_of_a2a(
    a2a_enabled: bool,
    monkeypatch: pytest.MonkeyPatch,
    webhook_auth: dict[str, str],
) -> None:
    """The durable receiver answers on the HTTP app with A2A off or on.

    This is the guard against the mount drifting back behind the
    ``a2a.enabled`` gate: with A2A disabled — the shipped configuration —
    the receiver must still be mounted and must answer a POST.
    """
    from mahavishnu.a2a import server as a2a_server

    async def _a2a_stub(scope: Any, receive: Any, send: Any) -> None:
        await PlainTextResponse("A2A")(scope, receive, send)

    monkeypatch.setattr(
        a2a_server, "build_a2a_router", lambda *args, **kwargs: _a2a_stub
    )

    server = _server(a2a_enabled=a2a_enabled)
    await bootstrap._register_optional_tools(server, set())

    app = server.server.http_app()
    response = TestClient(app).post(
        "/durable-webhooks/webhook", json=_VALID_PAYLOAD, headers=webhook_auth
    )

    assert response.status_code == 202, response.text
    assert response.json()["status"] in {"accepted", "accepted_in_memory_only"}


@pytest.mark.req(["REQ-WEBHOOK-002"])
async def test_durable_mount_is_declared_before_the_a2a_catch_all(
    monkeypatch: pytest.MonkeyPatch,
    webhook_auth: dict[str, str],
) -> None:
    """The durable mount precedes the A2A catch-all in the route table.

    Starlette resolves mounts in declaration order. A catch-all ``/``
    declared first would swallow ``/durable-webhooks/webhook``, so the
    route order is the contract, not an implementation detail.
    """
    from mahavishnu.a2a import server as a2a_server

    async def _a2a_stub(scope: Any, receive: Any, send: Any) -> None:
        await PlainTextResponse("A2A")(scope, receive, send)

    monkeypatch.setattr(
        a2a_server, "build_a2a_router", lambda *args, **kwargs: _a2a_stub
    )

    server = _server(a2a_enabled=True)
    await bootstrap._register_optional_tools(server, set())

    app = server.server.http_app()
    paths = _mount_paths(app)

    assert "/durable-webhooks" in paths, paths
    assert "" in paths, paths
    assert paths.index("/durable-webhooks") < paths.index(""), paths


@pytest.mark.req(["REQ-WEBHOOK-002"])
async def test_a2a_catch_all_does_not_swallow_the_durable_receiver(
    monkeypatch: pytest.MonkeyPatch,
    webhook_auth: dict[str, str],
) -> None:
    """With A2A enabled, the durable POST still reaches the receiver."""
    from mahavishnu.a2a import server as a2a_server

    async def _a2a_stub(scope: Any, receive: Any, send: Any) -> None:
        await PlainTextResponse("A2A")(scope, receive, send)

    monkeypatch.setattr(
        a2a_server, "build_a2a_router", lambda *args, **kwargs: _a2a_stub
    )

    server = _server(a2a_enabled=True)
    await bootstrap._register_optional_tools(server, set())

    app = server.server.http_app()
    response = TestClient(app).post(
        "/durable-webhooks/webhook", json=_VALID_PAYLOAD, headers=webhook_auth
    )

    assert response.status_code == 202, response.text
    assert response.json()["status"] in {"accepted", "accepted_in_memory_only"}
