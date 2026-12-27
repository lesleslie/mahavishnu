"""Unit tests for the gateway credential helpers.

req: REQ-BIFROST-035, REQ-BIFROST-037

The helpers live in :mod:`mahavishnu.core.gateway_auth` since Plan #9 Task 9
deleted the retired gateway's control-plane package, which used to hold them.
The behaviour is unchanged:

- ``x-bf-vk`` carries the gateway virtual key. The gateway rejects a provider
  key with ``401 - virtual key is required``.
- the key is read from the environment first and from the operator
  credential store (``~/.config/secrets.env``) second, because a
  launchd-started process inherits no interactive environment;
- it is withheld from a target that is neither ``https`` nor loopback,
  since it can spend money through the gateway's provider keys and must
  not cross a network hop in cleartext.

The semantic cache is retired with decision rule 1 in
``docs/decisions/2026-11-27-native-llm-routing-service.md``: its hit rate
never topped 2%. The ``x-bf-cache-*`` headers, the cache-bucket derivation
and the eviction sweep went with it; what is left is the credential, which
these tests cover.
"""

from __future__ import annotations

from typing import Any

import pytest

from mahavishnu.core import gateway_auth
from mahavishnu.core.gateway_auth import (
    VIRTUAL_KEY_HEADER,
    build_gateway_headers,
    gateway_host_is_trusted,
    resolve_virtual_key,
)

pytestmark = pytest.mark.unit

#: The gateway's own deployment address: loopback, so it may carry the
#: virtual key over plain HTTP.
LOOPBACK_URL = "http://127.0.0.1:8471/v1"


@pytest.fixture
def no_credential_store(monkeypatch: pytest.MonkeyPatch):
    """Make the operator credential store unreadable.

    Without this the tests reach the real ``~/.config/secrets.env``, which
    on a developer machine holds a live virtual key -- so a test that
    expects "no key" would depend on the machine it runs on.
    """

    def _boom(*_args: Any, **_kwargs: Any) -> dict[str, str]:
        raise OSError("no credential store in this test")

    monkeypatch.setattr(gateway_auth, "_load_secrets_env", _boom)


def test_resolve_virtual_key_prefers_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The environment wins over the credential store."""
    monkeypatch.setenv("BIFROST_VIRTUAL_KEY", "sk-bf-from-env")
    assert resolve_virtual_key() == "sk-bf-from-env"


def test_resolve_virtual_key_is_none_when_unavailable(
    monkeypatch: pytest.MonkeyPatch, no_credential_store: None
) -> None:
    """No virtual key anywhere means ``None``, not an empty string."""
    monkeypatch.delenv("BIFROST_VIRTUAL_KEY", raising=False)
    assert resolve_virtual_key() is None


def test_resolve_virtual_key_falls_back_to_the_credential_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A launchd-started process inherits no environment, so the file is read."""
    monkeypatch.delenv("BIFROST_VIRTUAL_KEY", raising=False)
    monkeypatch.setattr(
        gateway_auth,
        "_load_secrets_env",
        lambda keys: {"BIFROST_VIRTUAL_KEY": "sk-bf-from-file"},
    )
    assert resolve_virtual_key() == "sk-bf-from-file"


def test_resolve_virtual_key_reads_only_the_virtual_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The reader is narrowed to the one key the caller asked for."""
    monkeypatch.delenv("BIFROST_VIRTUAL_KEY", raising=False)
    asked: list[tuple[str, ...]] = []

    def _record(keys: tuple[str, ...]) -> dict[str, str]:
        asked.append(keys)
        return {}

    monkeypatch.setattr(gateway_auth, "_load_secrets_env", _record)
    assert resolve_virtual_key() is None
    assert asked == [("BIFROST_VIRTUAL_KEY",)]


def test_the_credential_store_reader_unquotes_and_filters(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """Assignments are unquoted in place; nothing else is returned."""
    store = tmp_path / "secrets.env"
    store.write_text(
        "# a comment\n"
        "\n"
        'BIFROST_VIRTUAL_KEY="sk-bf-quoted"\n'
        "export OTHER_KEY='sk-other'\n"
        "not an assignment\n"
        "EMPTY=\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(gateway_auth, "SECRETS_ENV", store)

    found = gateway_auth._load_secrets_env(
        ("BIFROST_VIRTUAL_KEY", "OTHER_KEY", "EMPTY")
    )

    assert found == {
        "BIFROST_VIRTUAL_KEY": "sk-bf-quoted",
        "OTHER_KEY": "sk-other",
    }


def test_the_credential_store_reader_returns_nothing_when_absent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """An absent store is not an error; it holds nothing."""
    monkeypatch.setattr(gateway_auth, "SECRETS_ENV", tmp_path / "absent.env")
    assert gateway_auth._load_secrets_env(("BIFROST_VIRTUAL_KEY",)) == {}


def test_gateway_headers_carry_the_virtual_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """A gateway-routed request must carry ``x-bf-vk``.

    The gateway rejects a provider key with ``401 - virtual key is required``.
    """
    monkeypatch.setenv("BIFROST_VIRTUAL_KEY", "sk-bf-test-key")
    headers = build_gateway_headers(LOOPBACK_URL)
    assert headers[VIRTUAL_KEY_HEADER] == "sk-bf-test-key"


def test_gateway_headers_carry_no_cache_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The retired semantic cache contributes no header any more."""
    monkeypatch.setenv("BIFROST_VIRTUAL_KEY", "sk-bf-test-key")
    headers = build_gateway_headers(LOOPBACK_URL)
    assert not [name for name in headers if name.startswith("x-bf-cache")]


def test_gateway_headers_are_empty_without_a_credential(
    monkeypatch: pytest.MonkeyPatch, no_credential_store: None
) -> None:
    """A missing credential means no header set at all.

    The retired cache headers used to travel without the credential, so
    that ``cache_mode: off`` could not be inverted by a missing key. With
    the cache gone there is nothing left to send.
    """
    monkeypatch.delenv("BIFROST_VIRTUAL_KEY", raising=False)
    headers = build_gateway_headers(LOOPBACK_URL)
    assert headers == {}


def test_virtual_key_is_withheld_from_an_untrusted_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A plain-HTTP remote host does not get the gateway credential.

    The virtual key can spend money through the gateway's provider keys;
    sending it in cleartext across a network hop would expose it.
    """
    monkeypatch.setenv("BIFROST_VIRTUAL_KEY", "sk-bf-test-key")
    headers = build_gateway_headers("http://remote.internal:8471/v1")
    assert VIRTUAL_KEY_HEADER not in headers


@pytest.mark.parametrize(
    ("url", "trusted"),
    [
        ("http://127.0.0.1:8471/v1", True),
        ("http://localhost:8471/v1", True),
        ("http://[::1]:8471/v1", True),
        ("https://gateway.example.com/v1", True),
        ("http://gateway.example.com/v1", False),
        ("https://", False),
    ],
)
def test_gateway_host_is_trusted(url: str, trusted: bool) -> None:
    """Only https, and plain http on loopback, may carry the credential."""
    assert gateway_host_is_trusted(url) is trusted
