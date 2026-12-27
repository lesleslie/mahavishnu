"""Model selection and executable readiness for opt-in Pax workers."""

from collections.abc import Callable
import json
import logging
import os
from pathlib import Path
import shutil
from urllib.parse import urlsplit

from mahavishnu.core.errors import ValidationError

PAX_WORKER_TYPE = "terminal-pax"
PAX_EXECUTABLE = "pydantic-ai-pax"
PAX_DATABASE_ENV = "MAHAVISHNU_PAX_DATABASE"
PAX_HOME_ENV = "MAHAVISHNU_PAX_HOME"
PAX_POLICY_PLUGIN = "mahavishnu_worker_policy"
PAX_REPO_CONTEXT_PLUGIN = "repo_context"
PAX_MCP_PLUGIN = "mcp"

#: The operator's own Session-Buddy instance, which the fleet worker shares.
#:
#: There is one Session-Buddy on the machine, and the operator decided on
#: 2026-12-18 that the fleet worker uses it: full two-way memory sharing, so
#: the worker reads *and* writes the operator's reflections. A second,
#: restricted instance cannot give both directions -- DuckDB takes an
#: exclusive file lock, so only the operator's own server can write the store.
SHARED_SESSION_BUDDY_PORT = 8678
OPERATOR_SESSION_BUDDY_URL = f"http://localhost:{SHARED_SESSION_BUDDY_PORT}/mcp"
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
PaxModelResolver = Callable[[str], str | None]
logger = logging.getLogger(__name__)


def resolve_pax_model(
    prompt: str, model: str | None, resolver: PaxModelResolver | None = None
) -> str:
    """Require an explicit or resolved model; never inherit Pax's saved model."""
    if not prompt.strip() or prompt == "-" or "\x00" in prompt:
        raise ValidationError("terminal-pax needs a non-empty text prompt (not stdin)")
    if model is None and resolver is not None:
        model = resolver(prompt)
    if (
        not isinstance(model, str)
        or not model
        or model.startswith("-")
        or any(char.isspace() or char == "\x00" for char in model)
    ):
        raise ValidationError(
            "terminal-pax needs an explicit model or a usable model route"
        )
    return model


def resolve_catalogue_pax_model(prompt: str) -> str | None:
    """Translate a usable Oneiric route to the installed Pax MiniMax provider.

    Pax resolves its own credentials and endpoint. Refuse routes that the
    plugin cannot represent instead of silently changing egress.
    """
    from oneiric.routing import (
        Surface,
        load_catalogue,
        resolve_provider,
        resolve_task_model,
    )
    from yaml import YAMLError

    from mahavishnu.core.model_routing import classify_task_scored

    try:
        catalogue = load_catalogue()
        classification = classify_task_scored(prompt)
        unmatched = classification.top_score == 0
        task_key = "FALLBACK" if unmatched else classification.category.value
        route_source = "keyword-unmatched" if unmatched else "keyword"
        model = resolve_task_model(task_key, catalogue)
        if model is None:
            return None
        provider = resolve_provider(model, Surface.OPENAI, catalogue)
    except LookupError:
        return None
    except (OSError, TypeError, ValueError, YAMLError) as exc:
        # Configuration errors can include the original credential-bearing input.
        logger.warning("pax_routing_config_invalid: %s", type(exc).__name__)
        return None
    if provider.name != "minimax-openai":
        return None

    # This is the installed Pax plugin's fallback, not a routing default.
    endpoint = os.environ.get("MINIMAX_BASE_URL", "https://api.minimax.io/v1")
    key = os.environ.get("MINIMAX_API_KEY")
    if (
        not provider.base_url
        or provider.base_url.rstrip("/") != endpoint.rstrip("/")
        or not key
        or provider.api_key.get_secret_value() != key
    ):
        return None
    logger.info(
        "pax_routing_resolved source=%s task=%s model=%s",
        route_source,
        task_key,
        model,
    )
    return f"minimax:{model}"


def require_pax_database() -> str:
    """Never load the service account's ambient Pax profile.

    The database must sit inside the profile root, and the policy plugin must
    be in the drop-in plugins folder Pax derives from it -- the database's
    parent plus ``plugins``. A database in a subdirectory derives a different
    plugins folder, so the policy plugin never loads, the worker's read-only
    enforcement never runs, and a denied tool call is reported as a success.
    Both paths are resolved first, so a symlink cannot point the worker at
    another tree, and the resolved database is what the worker is given.
    """
    raw = os.environ.get(PAX_DATABASE_ENV, "")
    path = Path(raw)
    if not raw or not path.is_absolute() or not path.is_file():
        raise ValidationError(
            f"terminal-pax requires an existing absolute {PAX_DATABASE_ENV}"
        )
    home = Path(require_pax_home())
    resolved = path.resolve()
    if home not in resolved.parents:
        raise ValidationError(
            f"terminal-pax requires {PAX_DATABASE_ENV} ({resolved}) inside "
            f"{PAX_HOME_ENV} ({home})"
        )
    plugins = resolved.parent / "plugins"
    if not (plugins / f"{PAX_POLICY_PLUGIN}.py").is_file():
        raise ValidationError(
            f"terminal-pax requires the {PAX_POLICY_PLUGIN} plugin in {plugins}"
        )
    require_operator_session_buddy_mount(resolved.parent / "mcp.json")
    return str(resolved)


def _endpoint(url: str) -> tuple[str, int, str]:
    """Reduce a URL to host, port and path so spellings of one endpoint agree."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host in _LOOPBACK_HOSTS:
        host = "localhost"
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        port = -1
    return host, port, parts.path.rstrip("/")


def require_operator_session_buddy_mount(mcp_config: Path) -> None:
    """Refuse a profile whose Session-Buddy mount is not the operator's instance.

    The fleet worker shares the operator's Session-Buddy by the operator's
    decision (full two-way memory sharing). That means the worker reaches the
    operator's reflections and the operator's tool surface: the instance runs
    profile ``full``, and ``run.permissions=read-only`` does not reach an MCP
    server. The worker policy plugin narrows the Session-Buddy surface to its
    memory allowlist, but a poisoned ``AGENTS.md`` still reaches whatever the
    plugin does not block. What this check buys is recognition: a server that
    is Session-Buddy (by name, or by sitting on the shared port) must be the
    operator's own endpoint, not some other instance nobody vetted. A
    Session-Buddy server with no URL, or an ``mcp.json`` that cannot be read, is
    refused rather than guessed at. A profile with no Session-Buddy mount, or no
    ``mcp.json``, passes.
    """
    if not mcp_config.is_file():
        return
    try:
        servers = json.loads(mcp_config.read_text()).get("servers", {})
        if not isinstance(servers, dict):
            raise TypeError("servers is not an object")
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        raise ValidationError(
            f"terminal-pax cannot read {mcp_config} to check its Session-Buddy mount"
        ) from exc
    allowed = _endpoint(OPERATOR_SESSION_BUDDY_URL)
    for name, server in servers.items():
        url = str(server.get("url", "")) if isinstance(server, dict) else ""
        named = "session-buddy" in name.lower() or "session_buddy" in name.lower()
        shared = bool(url) and _endpoint(url)[1] == SHARED_SESSION_BUDDY_PORT
        if (named or shared) and (not url or _endpoint(url) != allowed):
            raise ValidationError(
                f"terminal-pax: MCP server {name!r} in {mcp_config} is not the "
                f"operator's Session-Buddy ({OPERATOR_SESSION_BUDDY_URL}). The fleet "
                "worker shares the operator's instance -- its reflections and its "
                "Session-Buddy tool surface -- and may mount no other Session-Buddy "
                "(see docs/llm-routing.md)"
            )


def require_pax_home() -> str:
    """The profile root the worker runs under, as its XDG_CONFIG_HOME.

    ``--database`` moves the settings database and the drop-in plugins folder
    beside it, but not the MCP server mounts: ``MCPStore`` reads
    ``config_dir()``. A separate XDG_CONFIG_HOME keeps the worker's whole Pax
    *config* tree -- settings, plugins, MCP servers, logs -- its own. The
    state directory (``XDG_STATE_HOME``) is the operator's and stays shared.
    """
    raw = os.environ.get(PAX_HOME_ENV, "")
    path = Path(raw)
    if not raw or not path.is_absolute() or not path.is_dir():
        raise ValidationError(
            f"terminal-pax requires an existing absolute {PAX_HOME_ENV}"
        )
    return str(path.resolve())


def require_pax_executable() -> str:
    """Use the coding CLI, not the system's bare pax archiver."""
    executable = shutil.which(PAX_EXECUTABLE)
    if executable is None:
        raise ValidationError(f"terminal-pax requires {PAX_EXECUTABLE} on PATH")
    return executable
