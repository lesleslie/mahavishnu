from __future__ import annotations

import pytest

from mahavishnu.a2a.push import (
    allow_local_or_public_push_url,
    build_push_notifications,
)


@pytest.mark.unit
@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:9000/hook",
        "http://localhost:9000/hook",
        "https://[::1]:9000/hook",
    ],
)
async def test_loopback_push_urls_are_allowed(url: str) -> None:
    assert await allow_local_or_public_push_url(url) is True


@pytest.mark.unit
@pytest.mark.parametrize("url", ["ftp://127.0.0.1/hook", "file:///etc/passwd"])
async def test_non_http_push_urls_are_rejected(url: str) -> None:
    assert await allow_local_or_public_push_url(url) is False


@pytest.mark.unit
async def test_public_push_urls_delegate_to_sdk_validator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[str] = []

    async def fake_validate(url: str) -> bool:
        seen.append(url)
        return True

    monkeypatch.setattr(
        "mahavishnu.a2a.push.validate_push_notification_url", fake_validate
    )
    assert await allow_local_or_public_push_url("https://hooks.example.com/a") is True
    assert seen == ["https://hooks.example.com/a"]


@pytest.mark.unit
def test_build_push_notifications_returns_store_and_sender() -> None:
    store, sender = build_push_notifications()
    assert store is not None
    assert sender is not None
