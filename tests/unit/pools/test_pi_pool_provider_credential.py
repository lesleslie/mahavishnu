"""Provider-credential forwarding for the PiPool subprocess environment.

Pi now calls MiniMax directly. The Bifrost gateway that fronted it was
deleted on 2026-11-29, and ``~/.pi/agent/models.json`` declares
``apiKey: "$MINIMAX_API_KEY"`` for the ``minimax`` provider. Pi
interpolates that from *its own* environment, so the pool has to hand
the key over.

Where the key comes from: the parent environment. The fleet's launcher
(``mcp_common.server.launcher.launch``) merges ``~/.config/secrets.env``
into ``os.environ`` before any server starts, so a launchd-spawned
Mahavishnu carries it and an interactive shell carries it through
``~/.zshenv``. The pool reads no credential store of its own -- the
gateway's reader went with the gateway.

These tests are hermetic: they set and unset the parent environment, and
no credential store is read.
"""

from __future__ import annotations

import pytest

from mahavishnu.pools import pi_pool
from mahavishnu.pools.pi_pool import (
    _ALLOWED_ENV_EXCEPTIONS,
    _build_subprocess_env,
)


def test_the_provider_key_reaches_the_subprocess(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The one credential Pi needs is forwarded from the parent env."""
    monkeypatch.setenv(pi_pool.PROVIDER_KEY_ENV, "sk-minimax-from-parent-env")

    env = _build_subprocess_env(env_allowlist=(pi_pool.PROVIDER_KEY_ENV,))

    assert env[pi_pool.PROVIDER_KEY_ENV] == "sk-minimax-from-parent-env"


def test_an_absent_provider_key_is_simply_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No credential in the parent means no key — and no crash."""
    monkeypatch.delenv(pi_pool.PROVIDER_KEY_ENV, raising=False)

    env = _build_subprocess_env(env_allowlist=("PATH",))

    assert pi_pool.PROVIDER_KEY_ENV not in env


def test_the_provider_key_is_exempt_from_the_denylist_by_exact_name() -> None:
    """The exemption is by name, and the name is the provider credential.

    The credential's name matches a denied prefix, so the exemption has
    to exist. It is one exact name, not a prefix carve-out.
    """
    assert pi_pool.PROVIDER_KEY_ENV in _ALLOWED_ENV_EXCEPTIONS
    assert len(_ALLOWED_ENV_EXCEPTIONS) == 1


def test_other_minimax_vars_are_still_denied(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pi is given the provider's key, not the provider's whole environment.

    Every other ``MINIMAX_``-prefixed var stays behind the denylist,
    even when a caller allowlists it explicitly.
    """
    siblings = {
        "MINIMAX_BASE_URL": "https://example.invalid/v1",
        "MINIMAX_API_HOST": "https://example.invalid",
    }
    with pytest.MonkeyPatch.context() as mp:
        for name, value in siblings.items():
            mp.setenv(name, value)
        env = _build_subprocess_env(env_allowlist=tuple(siblings))

    for name in siblings:
        assert name not in env, f"{name} leaked to subprocess env: {sorted(env)}"


def test_denylisted_prefixes_still_win_over_an_explicit_allowlist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A denylisted parent var is dropped even when explicitly allowlisted."""
    monkeypatch.setenv("ZAI_API_KEY", "sk-zai-secret")

    env = _build_subprocess_env(env_allowlist=("ZAI_API_KEY",))

    assert "ZAI_API_KEY" not in env


def test_the_default_allowlist_carries_the_provider_key() -> None:
    """The pool's own allowlist names the provider credential.

    A caller that supplies no allowlist gets the pool's default, and
    that default has to include the key Pi needs — otherwise the
    subprocess has no credential and every task fails authentication.
    """
    pool = pi_pool.PiPool(
        pi_pool.PoolConfig(name="pi-credential-probe", pool_type="pi", max_workers=1)
    )
    assert pi_pool.PROVIDER_KEY_ENV in pool._env_allowlist
