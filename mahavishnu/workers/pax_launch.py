"""Model selection and executable readiness for opt-in Pax workers."""

from collections.abc import Callable
import logging
import os
from pathlib import Path
import shutil

from mahavishnu.core.errors import ValidationError

PAX_WORKER_TYPE = "terminal-pax"
PAX_EXECUTABLE = "pydantic-ai-pax"
PAX_DATABASE_ENV = "MAHAVISHNU_PAX_DATABASE"
PAX_POLICY_PLUGIN = "mahavishnu_worker_policy"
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

    from mahavishnu.core.model_routing import classify_task

    try:
        catalogue = load_catalogue()
        model = resolve_task_model(classify_task(prompt).value, catalogue)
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
    return f"minimax:{model}"


def require_pax_database() -> str:
    """Never load the service account's ambient Pax profile."""
    path = Path(os.environ.get(PAX_DATABASE_ENV, ""))
    if not path.is_absolute() or not path.is_file():
        raise ValidationError(
            f"terminal-pax requires an existing absolute {PAX_DATABASE_ENV}"
        )
    return str(path)


def require_pax_executable() -> str:
    """Use the coding CLI, not the system's bare pax archiver."""
    executable = shutil.which(PAX_EXECUTABLE)
    if executable is None:
        raise ValidationError(f"terminal-pax requires {PAX_EXECUTABLE} on PATH")
    return executable
