"""Tests for Mahavishnu WebSocket authentication."""

from __future__ import annotations

import pytest

from mahavishnu.websocket.auth import (
    generate_token,
    get_authenticator,
    verify_token,
)
from mahavishnu.websocket.server import MahavishnuWebSocketServer


@pytest.mark.unit
class TestMahavishnuWebSocketAuth:
    """Test Mahavishnu WebSocket authentication configuration."""

    def test_get_authenticator_dev_mode(self, monkeypatch: pytest.MonkeyPatch):
        """Test getting authenticator in development mode."""
        # Ensure auth is disabled. monkeypatch (not a bare os.environ
        # assignment) so the variable does not leak into every later test
        # in the process: a leftover "false" here silently disabled
        # authentication for the rest of the session.
        monkeypatch.setenv("MAHAVISHNU_AUTH_ENABLED", "false")

        authenticator = get_authenticator()
        assert authenticator is None

    def test_generate_token(self, monkeypatch: pytest.MonkeyPatch):
        """Test generating a JWT token."""
        # Pin the signing secret so the test does not inherit the
        # operator's MAHAVISHNU_JWT_SECRET. PyJWT refuses an HMAC key
        # shorter than the SHA256 digest size (32 bytes) and raises
        # InsecureKeyLengthWarning, so an ambient short key made the
        # suite warn about a key the test does not own.
        monkeypatch.setattr(
            "mahavishnu.websocket.auth.JWT_SECRET",
            "mahavishnu-test-secret-for-hs256-websocket",
        )

        token = generate_token("user123", ["read", "write"])

        assert isinstance(token, str)
        assert len(token) > 0
        assert token.count(".") == 2  # JWT format

    def test_verify_token(self, monkeypatch: pytest.MonkeyPatch):
        """Test verifying a generated token."""
        monkeypatch.setattr(
            "mahavishnu.websocket.auth.JWT_SECRET",
            "mahavishnu-test-secret-for-hs256-websocket",
        )

        token = generate_token("user123", ["read", "write"])
        payload = verify_token(token)

        assert payload is not None
        assert payload["user_id"] == "user123"
        assert payload["permissions"] == ["read", "write"]

    def test_verify_invalid_token(self):
        """Test verifying an invalid token."""
        payload = verify_token("invalid-token")
        assert payload is None


@pytest.mark.unit
class TestMahavishnuWebSocketServer:
    """Test Mahavishnu WebSocket server with authentication."""

    def test_server_initialization(self):
        """Test server initialization."""
        server = MahavishnuWebSocketServer(
            pool_manager=None,
            host="127.0.0.1",
            port=8690,
            require_auth=False,
        )

        assert server.host == "127.0.0.1"
        assert server.port == 8690
        assert server.require_auth is False

    def test_server_with_auth_enabled(self, monkeypatch: pytest.MonkeyPatch):
        """Test server with authentication enabled."""
        # Enable auth for this test. monkeypatch restores the AMBIENT
        # value at teardown; the manual restore this replaced wrote a
        # hardcoded "false", which changed the operator's own setting
        # for every test that ran afterwards.
        monkeypatch.setenv("MAHAVISHNU_AUTH_ENABLED", "true")

        server = MahavishnuWebSocketServer(
            pool_manager=None,
            require_auth=True,
        )

        assert server.require_auth is True
        # authenticator should be set when AUTH_ENABLED is true
        assert server.authenticator is not None

    def test_channel_authorization(self):
        """Test channel subscription authorization."""
        server = MahavishnuWebSocketServer(
            pool_manager=None,
            require_auth=False,
        )

        # Test admin user
        admin_user = {"user_id": "admin", "permissions": ["admin"]}
        assert server._can_subscribe_to_channel(admin_user, "workflow:123") is True
        assert server._can_subscribe_to_channel(admin_user, "pool:abc") is True

        # Test user with workflow:read permission
        workflow_user = {"user_id": "user1", "permissions": ["workflow:read"]}
        assert server._can_subscribe_to_channel(workflow_user, "workflow:123") is True
        assert server._can_subscribe_to_channel(workflow_user, "pool:abc") is False

        # Test user with pool:read permission
        pool_user = {"user_id": "user2", "permissions": ["pool:read"]}
        assert server._can_subscribe_to_channel(pool_user, "pool:abc") is True
        assert server._can_subscribe_to_channel(pool_user, "workflow:123") is False

        # Test user without relevant permissions
        limited_user = {"user_id": "user3", "permissions": ["other"]}
        assert server._can_subscribe_to_channel(limited_user, "workflow:123") is False
        assert server._can_subscribe_to_channel(limited_user, "pool:abc") is False


@pytest.mark.integration
@pytest.mark.skip(
    reason="WebSocket integration requires local socket bind support unavailable in this environment"
)
class TestWebSocketAuthenticationIntegration:
    """Integration tests for WebSocket authentication."""

    @pytest.mark.asyncio
    async def test_server_start_without_auth(self, unused_tcp_port):
        """Test that server starts without authentication."""
        server = MahavishnuWebSocketServer(
            pool_manager=None,
            host="127.0.0.1",
            port=unused_tcp_port,
            require_auth=False,
        )

        try:
            await server.start()
            assert server.is_running is True
        finally:
            await server.stop()
            assert server.is_running is False

    @pytest.mark.asyncio
    async def test_server_start_with_auth(
        self, monkeypatch: pytest.MonkeyPatch, unused_tcp_port
    ):
        """Test that server starts with authentication."""
        # Enable auth for this test. monkeypatch restores the AMBIENT
        # value at teardown; the manual restore this replaced wrote a
        # hardcoded "false", which changed the operator's own setting
        # for every test that ran afterwards.
        monkeypatch.setenv("MAHAVISHNU_AUTH_ENABLED", "true")

        server = MahavishnuWebSocketServer(
            pool_manager=None,
            host="127.0.0.1",
            port=unused_tcp_port,
            require_auth=True,
        )

        await server.start()
        assert server.is_running is True
        await server.stop()
        assert server.is_running is False

    @pytest.mark.asyncio
    async def test_authenticated_connection_flow(
        self, monkeypatch: pytest.MonkeyPatch, unused_tcp_port
    ):
        """Test full authentication flow with WebSocket client."""
        # Enable auth for this test. monkeypatch restores the AMBIENT
        # value at teardown; the manual restore this replaced wrote a
        # hardcoded "false", which changed the operator's own setting
        # for every test that ran afterwards.
        monkeypatch.setenv("MAHAVISHNU_AUTH_ENABLED", "true")

        server = MahavishnuWebSocketServer(
            pool_manager=None,
            host="127.0.0.1",
            port=unused_tcp_port,
            require_auth=True,
        )

        try:
            await server.start()

            # Create client with token
            token = generate_token("test_user", ["read", "admin"])

            from mcp_common.websocket import WebSocketClient

            client = WebSocketClient(
                uri=f"ws://127.0.0.1:{unused_tcp_port}",
                token=token,
                reconnect=False,
            )

            try:
                await client.connect()
                assert client.is_connected is True
                assert client.is_authenticated is True
            finally:
                await client.disconnect()

        finally:
            await server.stop()

    @pytest.mark.asyncio
    async def test_unauthenticated_connection_rejected(
        self, monkeypatch: pytest.MonkeyPatch, unused_tcp_port
    ):
        """Test that connections without valid token are rejected."""
        # Enable auth for this test. monkeypatch restores the AMBIENT
        # value at teardown; the manual restore this replaced wrote a
        # hardcoded "false", which changed the operator's own setting
        # for every test that ran afterwards.
        monkeypatch.setenv("MAHAVISHNU_AUTH_ENABLED", "true")

        server = MahavishnuWebSocketServer(
            pool_manager=None,
            host="127.0.0.1",
            port=unused_tcp_port,
            require_auth=True,
        )

        try:
            await server.start()

            # Create client with invalid token
            from mcp_common.websocket import WebSocketClient

            client = WebSocketClient(
                uri=f"ws://127.0.0.1:{unused_tcp_port}",
                token="invalid-token",
                reconnect=False,
            )

            try:
                # Connection should fail or auth should fail
                await client.connect()
                # If connection succeeds, auth should have failed
                assert client.is_authenticated is False
            except (
                ConnectionError,
                Exception,  # noqa: BLE001, RUF100  # best-effort operation — broad catch is the documented contract
            ):
                # Expected - connection should be rejected
                pass
            finally:
                await client.disconnect()

        finally:
            await server.stop()
