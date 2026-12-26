"""Push-notification wiring for Mahavishnu's A2A server."""

from __future__ import annotations

from typing import TYPE_CHECKING
import urllib.parse

from a2a.server.tasks import (
    BasePushNotificationSender,
    InMemoryPushNotificationConfigStore,
)
from a2a.utils.push_url_validator import validate_push_notification_url
import httpx

if TYPE_CHECKING:
    from a2a.server.tasks import (
        PushNotificationConfigStore,
        PushNotificationSender,
    )

LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


async def allow_local_or_public_push_url(url: str) -> bool:
    """Allow loopback push URLs (the MCP app binds loopback) or public URLs."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return False
    if (parsed.hostname or "").lower() in LOOPBACK_HOSTS:
        return True
    return await validate_push_notification_url(url)


def build_push_notifications() -> tuple[
    PushNotificationConfigStore, PushNotificationSender
]:
    """Build the SDK push-notification config store and sender."""
    store = InMemoryPushNotificationConfigStore()
    sender = BasePushNotificationSender(
        httpx_client=httpx.AsyncClient(headers={"User-Agent": "mahavishnu-a2a"}),
        config_store=store,
        push_url_validator=allow_local_or_public_push_url,
    )
    return store, sender
