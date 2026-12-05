"""Verify the webhook receiver persists validated WebhookIngress records.

The receiver used to resolve ``mcp.put`` through a dynamic module lookup
that always returned ``None`` — the name ``mcp`` now resolves to the MCP
Python SDK, which has no ``put``. Every accepted webhook was therefore
discarded and the durable ingress log stayed empty.

These tests use the REAL substrate facade: the store is process-local and
``tests/conftest.py`` clears it around every test, so a write here is
what a replay would read back.
"""

from __future__ import annotations

from datetime import UTC, datetime
import json
from unittest.mock import AsyncMock, MagicMock

from fastapi.testclient import TestClient
import pytest
from structlog.testing import capture_logs

from mahavishnu.core.kv_store import kv_store
from mahavishnu.webhooks import receiver as receiver_module
from mahavishnu.webhooks.receiver import app


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def _valid_payload(webhook_id: str = "evt-123") -> dict[str, object]:
    return {
        "webhook_id": webhook_id,
        "source": "github",
        "received_at": datetime(2026, 8, 10, 12, 0, 0, tzinfo=UTC).isoformat(),
        "payload_hash": "sha256:deadbeef",
        "metadata": {"action": "opened"},
    }


def test_post_webhook_persists_the_record(
    client: TestClient,
    webhook_auth: dict[str, str],
) -> None:
    """Valid payload → 202 + one stored record under the producer's key."""
    response = client.post(
        "/webhook", json=_valid_payload("evt-123"), headers=webhook_auth
    )
    assert response.status_code == 202, response.text

    assert [k for k, _ in kv_store.list_prefix("")] == ["webhook-ingress/evt-123/"]
    stored = json.loads(kv_store.get("webhook-ingress/evt-123/") or "")
    assert stored["webhook_id"] == "evt-123"
    assert stored["source"] == "github"
    assert stored["payload_hash"] == "sha256:deadbeef"


def test_post_webhook_rejects_invalid_payload(
    client: TestClient,
    webhook_auth: dict[str, str],
) -> None:
    """Missing required ``webhook_id`` → 422 + nothing stored."""
    # `source` is present (so the JSON parses) but `webhook_id` is missing,
    # which the substrate treats as a required-field violation.
    response = client.post("/webhook", json={"source": "github"}, headers=webhook_auth)
    assert response.status_code == 422, response.text
    assert not kv_store.list_prefix("")


def test_post_webhook_falls_back_to_in_memory_when_v1_disabled(
    monkeypatch: pytest.MonkeyPatch,
    webhook_auth: dict[str, str],
) -> None:
    """WEBHOOK_DURABLE_V1_ENABLED=false → 202 + warning with reason='v1_disabled'.

    Ensures the rollback lever named in the plan's rollback-signal matrix
    short-circuits persistence before the substrate write.
    """
    monkeypatch.setenv("WEBHOOK_DURABLE_V1_ENABLED", "false")
    client = TestClient(app)

    with capture_logs() as logs:
        response = client.post(
            "/webhook", json=_valid_payload("evt-disabled"), headers=webhook_auth
        )

    assert response.status_code == 202, response.text
    assert response.json() == {"status": "accepted_in_memory_only"}
    assert not kv_store.list_prefix("")

    skipped = [
        entry for entry in logs if entry["event"] == "webhook_persistence_skipped"
    ]
    assert skipped, logs
    assert skipped[-1]["extra"]["reason"] == "v1_disabled"
    assert skipped[-1]["extra"]["webhook_id"] == "evt-disabled"


class TestTheRouteRequiresACredential:
    """The durable ingress fails closed.

    The receiver is a write endpoint: whoever can reach it can put a
    record in the durable store. Every other webhook route in the fleet
    requires the bearer credential (``AuthDep`` → ``validate_auth``), and
    the durable receiver now requires it too — it was the only one that
    did not.

    These tests deliberately do **not** take the ``webhook_auth``
    fixture: the real auth handler must run, and with no credential
    configured it rejects everything.
    """

    def test_a_write_without_a_credential_is_refused(self, client: TestClient) -> None:
        """No ``Authorization`` header → refused, nothing written."""
        response = client.post("/webhook", json=_valid_payload("evt-noauth"))

        assert response.status_code in (401, 422), response.text
        assert not kv_store.list_prefix("")

    def test_a_write_with_a_bad_credential_is_refused(self, client: TestClient) -> None:
        """A bearer token the handler rejects → 401, nothing written."""
        response = client.post(
            "/webhook",
            json=_valid_payload("evt-badauth"),
            headers={"Authorization": "Bearer not-a-valid-token"},
        )

        assert response.status_code == 401, response.text
        assert not kv_store.list_prefix("")

    def test_the_route_accepts_a_real_fleet_credential(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A real JWT is accepted — the credential path, not a mock of it.

        The other tests here stand in for the auth handler. This one
        runs the real ``MultiAuthHandler`` against a real
        ``JWTAuth``, so the credential a sender would actually present
        is exercised end to end.
        """
        from types import SimpleNamespace

        from mahavishnu.core.auth import JWTAuth
        from mahavishnu.core.subscription_auth import MultiAuthHandler

        secret = "s" * 40
        token = JWTAuth(secret=secret, algorithm="HS256").create_token(
            "sender-1", scopes=["write"]
        )
        handler = MultiAuthHandler(
            SimpleNamespace(
                auth=SimpleNamespace(
                    enabled=True, secret=secret, algorithm="HS256", expire_minutes=60
                ),
                subscription_auth=None,
                subscription_auth_enabled=False,
            )
        )
        monkeypatch.setattr(
            "mahavishnu.webhooks.router.get_auth_handler",
            AsyncMock(return_value=handler),
        )

        response = client.post(
            "/webhook",
            json=_valid_payload("evt-real-jwt"),
            headers={"Authorization": f"Bearer {token}"},
        )

        assert response.status_code == 202, response.text
        assert response.json()["status"] == "accepted"

    def test_the_principal_is_unknown_when_the_credential_names_none(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A credential that names no principal logs ``unknown``.

        The auth method decides what the result carries, so the field
        is coerced rather than trusted.
        """
        handler = MagicMock()
        handler.authenticate_request.return_value = {
            "method": "jwt",
            "authenticated": True,
        }
        monkeypatch.setattr(
            "mahavishnu.webhooks.router.get_auth_handler",
            AsyncMock(return_value=handler),
        )
        recorder = MagicMock()
        monkeypatch.setattr(receiver_module, "logger", recorder)

        response = client.post(
            "/webhook",
            json=_valid_payload("evt-nouser"),
            headers={"Authorization": "Bearer t"},
        )

        assert response.status_code == 202, response.text
        assert recorder.info.call_args.kwargs["extra"]["principal"] == "unknown"

    def test_the_logged_fields_are_bounded(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Neither the principal nor the source can flood the log.

        Both are caller-supplied and the schema bounds neither, so the
        log field carries its own bound.
        """
        handler = MagicMock()
        handler.authenticate_request.return_value = {
            "user": "p" * 500,
            "method": "jwt",
            "authenticated": True,
        }
        monkeypatch.setattr(
            "mahavishnu.webhooks.router.get_auth_handler",
            AsyncMock(return_value=handler),
        )
        recorder = MagicMock()
        monkeypatch.setattr(receiver_module, "logger", recorder)

        payload = _valid_payload("evt-bounded")
        payload["source"] = "s" * 500
        response = client.post(
            "/webhook", json=payload, headers={"Authorization": "Bearer t"}
        )

        assert response.status_code == 202, response.text
        extra = recorder.info.call_args.kwargs["extra"]
        assert len(extra["principal"]) == 131
        assert len(extra["source"]) == 131

    def test_an_authenticated_write_records_the_principal(
        self,
        client: TestClient,
        webhook_auth: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The accepted write says who wrote it.

        The logger is intercepted rather than captured: the suite's
        ambient structlog level is not fixed (crackerjack's module-level
        ``structlog.configure`` pins it at WARNING), so a process-wide
        capture does not reliably see an INFO event. Intercepting the
        call tests the same property without depending on the level.
        """
        recorder = MagicMock()
        monkeypatch.setattr(receiver_module, "logger", recorder)

        response = client.post(
            "/webhook", json=_valid_payload("evt-authed"), headers=webhook_auth
        )

        assert response.status_code == 202, response.text
        recorder.info.assert_called()
        extra = recorder.info.call_args.kwargs["extra"]
        assert extra["principal"] == "test-sender"
        assert extra["webhook_id"] == "evt-authed"


class TestTheWritePathGuardsTheId:
    """The write path refuses the ids the read path refuses.

    The ``webhook_id`` arrives in the inbound payload — it is
    caller-supplied, not server-generated — and it is spliced into the
    substrate key ``f"webhook-ingress/{webhook_id}/"``. The read path
    (``mahavishnu.webhooks.replay``) has always guarded that splice; the
    write path did not, so a caller could store a key the sanctioned
    reader would refuse to read, and could shape the key itself.
    """

    @pytest.mark.parametrize(
        "webhook_id",
        [
            "../../pwned",
            "webhook/../other",
            "..",
            ".",
            "evt-1\n",
            "",
            "a" * 129,
        ],
    )
    def test_rejects_an_unusable_id(
        self,
        client: TestClient,
        webhook_auth: dict[str, str],
        webhook_id: str,
    ) -> None:
        """An id that is not a usable key fragment → 422 + nothing stored."""
        response = client.post(
            "/webhook", json=_valid_payload(webhook_id), headers=webhook_auth
        )

        assert response.status_code == 422, response.text
        assert response.json()["detail"]["error_code"] == "WEBHOOK_INVALID_ID"
        assert not kv_store.list_prefix("")

    def test_logs_the_invalid_id_reason(
        self,
        client: TestClient,
        webhook_auth: dict[str, str],
    ) -> None:
        """The rejection is distinguishable from a schema failure."""
        with capture_logs() as logs:
            response = client.post(
                "/webhook", json=_valid_payload("../../pwned"), headers=webhook_auth
            )

        assert response.status_code == 422, response.text
        invalid = [entry for entry in logs if entry["event"] == "invalid_webhook"]
        assert invalid, logs
        assert invalid[-1]["extra"]["reason"] == "invalid_webhook_id"

    def test_bounds_the_logged_id(
        self,
        client: TestClient,
        webhook_auth: dict[str, str],
    ) -> None:
        """A megabyte of id does not become a megabyte of log line.

        The schema places no bound on ``webhook_id``, so the log field
        has to carry its own.
        """
        with capture_logs() as logs:
            response = client.post(
                "/webhook", json=_valid_payload("x" * 5000), headers=webhook_auth
            )

        assert response.status_code == 422, response.text
        invalid = [entry for entry in logs if entry["event"] == "invalid_webhook"]
        assert invalid, logs
        assert len(invalid[-1]["extra"]["webhook_id"]) <= 131
