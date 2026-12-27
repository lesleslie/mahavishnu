"""Async live probes for worker capability evaluation."""

from __future__ import annotations

import asyncio
import ipaddress
import os
import shutil
from typing import TYPE_CHECKING
from urllib.parse import urlparse

import httpx2 as httpx

from mahavishnu.core.routing_defaults import (
    provider_api_key_env,
    provider_models_url,
)

from ._safe import safe_error_for_user
from ._states import WorkerCheck

if TYPE_CHECKING:
    from mahavishnu.core.config import MahavishnuSettings


def _is_loopback(hostname: str | None) -> bool:
    """True for hosts that never leave the machine."""
    if not hostname:
        return False
    if hostname.lower() in {"localhost", "localhost.localdomain"}:
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def _check_endpoint_scheme(endpoint: str, *, has_secret: bool) -> str | None:
    """Return an error reason when the endpoint is http:// and a secret is in use.

    Sending a bearer token over plain http:// leaks it in cleartext. Operators
    must use https:// for token-bearing requests.

    Loopback is exempt: traffic to 127.0.0.1 never crosses a network, so there
    is nothing to eavesdrop on.
    """
    if not endpoint or not has_secret:
        return None
    try:
        parsed = urlparse(endpoint)
    except ValueError:
        return None
    if parsed.scheme != "http":
        return None
    if _is_loopback(parsed.hostname):
        return None
    return "insecure_endpoint"


async def _probe_openclaw_cli(binary: str) -> WorkerCheck:
    if shutil.which(binary) is None:
        return WorkerCheck("openclaw_cli", "fail", f"missing:{binary}")
    try:
        p = await asyncio.create_subprocess_exec(
            binary,
            "--version",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, _ = await asyncio.wait_for(p.communicate(), 5)
    except (TimeoutError, OSError) as exc:
        return WorkerCheck("openclaw_cli", "fail", type(exc).__name__)
    return WorkerCheck(
        "openclaw_cli",
        "pass" if p.returncode == 0 else "fail",
        safe_error_for_user(out.decode().strip() or "ok")
        if p.returncode == 0
        else "non_zero_exit",
    )


async def _probe_container_daemon(runtime: str) -> WorkerCheck:
    if shutil.which(runtime) is None:
        return WorkerCheck("container_daemon", "fail", f"missing:{runtime}")
    try:
        p = await asyncio.create_subprocess_exec(
            runtime,
            "version",
            "--format",
            "{{.Server.Version}}",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, _ = await asyncio.wait_for(p.communicate(), 5)
    except (TimeoutError, OSError) as exc:
        return WorkerCheck("container_daemon", "fail", type(exc).__name__)
    return WorkerCheck(
        "container_daemon",
        "pass" if p.returncode == 0 else "fail",
        safe_error_for_user(out.decode().strip() or "ok")
        if p.returncode == 0
        else "daemon_unreachable",
    )


async def _probe_auth_presence(names: list[str]) -> WorkerCheck:
    missing = [n for n in names if not os.environ.get(n)]
    return WorkerCheck(
        "auth", "fail" if missing else "pass", ",".join(missing) if missing else "ok"
    )


def _probe_auth_headers(
    provider: str, env_var: str, endpoint: str
) -> tuple[dict[str, str] | None, str]:
    """Build the headers for a direct-provider probe, or explain why we cannot.

    Returns ``(headers, "")`` on success and ``(None, reason)`` when the
    required credential is absent.
    """
    token = os.environ.get(env_var)
    if not token:
        return None, "missing"
    return {"Authorization": f"Bearer {token}"}, ""


async def _probe_provider_request(
    provider: str, env_var: str, endpoint: str
) -> WorkerCheck:
    headers, reason = _probe_auth_headers(provider, env_var, endpoint)
    if headers is None:
        return WorkerCheck(f"{provider}_auth", "fail", reason)
    scheme_error = _check_endpoint_scheme(endpoint, has_secret=True)
    if scheme_error is not None:
        return WorkerCheck(f"{provider}_auth", "fail", scheme_error)
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            r = await client.get(endpoint, headers=headers)
            r.raise_for_status()
    except httpx.HTTPError as exc:
        return WorkerCheck(
            f"{provider}_auth", "fail", safe_error_for_user(type(exc).__name__)
        )
    return WorkerCheck(f"{provider}_auth", "pass", "ok")


PROBES = {
    "openclaw_cli": _probe_openclaw_cli,
    "container_daemon": _probe_container_daemon,
    "auth_presence": _probe_auth_presence,
    "provider_request": _probe_provider_request,
}


def resolve_probe_endpoint(
    provider: str,
    settings: MahavishnuSettings | None = None,
) -> str:
    """Return the direct provider endpoint for ``provider``.

    The retired Bifrost gateway is no longer consulted; probes always use
    the direct provider endpoint from ``PROVIDER_PROBES``.  The ``settings``
    parameter is preserved for API stability.
    """
    del settings
    return PROVIDER_PROBES[provider][1]


PROVIDER_PROBES = {
    "minimax": (
        provider_api_key_env("minimax-openai") or "MINIMAX_API_KEY",
        provider_models_url("minimax-openai"),
    ),
    "anthropic": (
        provider_api_key_env("minimax-anthropic") or "ANTHROPIC_API_KEY",
        provider_models_url("minimax-anthropic"),
    ),
    "openai": (
        provider_api_key_env("openai") or "OPENAI_API_KEY",
        provider_models_url("openai"),
    ),
    "qwen": (
        "QWEN_API_KEY",
        f"{os.environ.get('QWEN_BASE_URL', '').rstrip('/')}/v1/models",
    ),
}
