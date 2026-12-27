"""Gateway credential handling for gateway-routed requests.

The retired Bifrost control plane carried this module's logic inside its own
package; Plan #9 Task 9 deletes that package, and the credential half moves
here because three production callers still need it -- the Agno adapter, the
cloud worker and the worker capability probes.

What survives from the gateway era is the credential itself -- the gateway
rejects a provider key with ``401 virtual key is required`` -- and the rule
that decides whether that credential may cross a network hop. The semantic
cache went earlier, with decision rule 1 in
``docs/decisions/2026-11-27-native-llm-routing-service.md``: its hit rate
never topped 2%, so the ``x-bf-cache-*`` headers, the cache-bucket derivation
and the eviction sweep went with it.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
from urllib.parse import urlparse

from oneiric.core.logging import get_logger

logger = get_logger(__name__)

#: Header carrying the gateway virtual key. The gateway rejects a provider
#: key with ``401 virtual key is required``.
VIRTUAL_KEY_HEADER = "x-bf-vk"

#: Env var holding the gateway virtual key. Never inlined into settings.
VIRTUAL_KEY_ENV = "BIFROST_VIRTUAL_KEY"

#: The port the gateway listens on in this deployment (loopback). The
#: capability probes use it to recognise a gateway endpoint.
DEFAULT_BIFROST_PORT = 8471

#: Hosts that are trusted with the gateway virtual key over plain HTTP.
#:
#: The virtual key can spend money through the gateway's provider keys, so
#: it must not cross a network hop in cleartext. Loopback is the deployment
#: this project ships (the gateway listens on 127.0.0.1:8471); everything
#: else needs TLS.
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})

#: ``~/.config/secrets.env`` -- the operator's credential store. Read directly
#: because a process launched by launchd inherits no interactive environment.
#: Oneiric's ``SecretsHook`` is not a substitute here: it reads
#: ``~/.config/oneiric/local.yaml``, not this file.
SECRETS_ENV: Path = Path.home() / ".config" / "secrets.env"

_ASSIGNMENT = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")

#: Errors that mean "the operator credential store is not readable".
#:
#: Held in a tuple constant rather than written inline: ruff-format on
#: Python 3.14 rewrites ``except (A, B):`` into the unparenthesised
#: PEP 758 form, which semgrep cannot parse. The constant form is left
#: alone.
_CREDENTIAL_ERRORS = (ImportError, OSError, RuntimeError, TypeError, ValueError)


def _load_secrets_env(keys: tuple[str, ...]) -> dict[str, str]:
    """Read selected assignments from ``~/.config/secrets.env``.

    Values are unquoted in place -- the operator's convention is that shell
    rc files source this file, so quotes are shell syntax, not part of the
    value. Both quoted and bare forms are accepted and normalised here.

    Args:
        keys: The only variable names to return.

    Returns:
        The assignments found, keyed by name. Empty when the store is absent.
    """
    found: dict[str, str] = {}
    if not SECRETS_ENV.exists():
        return found
    for raw in SECRETS_ENV.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = _ASSIGNMENT.match(line)
        if match is None:
            continue
        name, value = match.group(1), match.group(2)
        if name in keys:
            unquoted = value.strip()
            if (
                len(unquoted) >= 2
                and unquoted[0] == unquoted[-1]
                and unquoted[0] in "\"'"
            ):
                unquoted = unquoted[1:-1]
            if unquoted:
                found[name] = unquoted
    return found


def resolve_virtual_key() -> str | None:
    """Return the gateway virtual key, or ``None`` when it is unavailable.

    Read from the environment first, then from the operator credential
    store (``~/.config/secrets.env``) -- a process launched by launchd
    inherits no interactive environment.

    Returns:
        The virtual key, or ``None``.
    """
    value = os.environ.get(VIRTUAL_KEY_ENV, "").strip()
    if value:
        return value
    try:
        # Narrowed to the one key: the loader parses the whole file
        # regardless, but returning only this key keeps the other
        # credentials out of the caller's hands.
        value = _load_secrets_env((VIRTUAL_KEY_ENV,)).get(VIRTUAL_KEY_ENV, "").strip()
    except _CREDENTIAL_ERRORS:
        logger.debug("Could not read the operator credential store", exc_info=True)
        return None
    return value or None


def gateway_host_is_trusted(base_url: str) -> bool:
    """True when ``base_url`` is safe to carry a gateway credential to.

    The virtual key can spend money through the gateway's provider keys.
    Sending it over plain HTTP to a non-local host would put it on the wire
    in cleartext, so that combination is refused. HTTPS is trusted
    regardless of host; plain HTTP is trusted only for loopback, which is
    the deployment the gateway ships in.

    Args:
        base_url: The gateway base URL the request will be sent to.

    Returns:
        True when the credential may be attached to this URL.
    """
    try:
        parsed = urlparse(base_url)
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    if not host:
        # A URL with no host is malformed; it cannot be a trustworthy
        # destination for a credential.
        return False
    scheme = (parsed.scheme or "").lower()
    if scheme == "https":
        return True
    return scheme == "http" and host in LOOPBACK_HOSTS


def build_gateway_headers(base_url: str) -> dict[str, str]:
    """Build the header set for a gateway-routed request.

    Carries the gateway virtual key when one is available and the transport
    can carry it. The gateway rejects a provider key with ``401 virtual key
    is required``.

    The retired semantic cache contributed the ``x-bf-cache-*`` headers
    here; it is gone, so this returns the credential and nothing else.

    Args:
        base_url: The gateway base URL the request will be sent to. Used
            to decide whether the credential may cross this hop.

    Returns:
        Headers to attach to the outbound request.
    """
    virtual_key = resolve_virtual_key()
    if not virtual_key:
        logger.warning(
            "No Bifrost virtual key is available (set %s); the request will "
            "not carry x-bf-vk and the gateway will reject it",
            VIRTUAL_KEY_ENV,
        )
        return {}

    if not gateway_host_is_trusted(base_url):
        logger.error(
            "Refusing to send the Bifrost virtual key to %s: the target is "
            "neither https nor loopback, so the credential would cross the "
            "network in cleartext",
            base_url,
        )
        return {}

    return {VIRTUAL_KEY_HEADER: virtual_key}


__all__ = [
    "DEFAULT_BIFROST_PORT",
    "LOOPBACK_HOSTS",
    "VIRTUAL_KEY_ENV",
    "VIRTUAL_KEY_HEADER",
    "build_gateway_headers",
    "gateway_host_is_trusted",
    "resolve_virtual_key",
]
