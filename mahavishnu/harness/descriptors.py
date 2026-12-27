"""One module writes a harness's gateway base URL, auth token and model slots.

req: REQ-ROUTING-016

:func:`write_harness` is the single writer. The descriptor it writes through
is the one the retired gateway package's ``models.py`` used to define under a
retired name; the slot map moved here with it, and the gateway-era subclass
went when Plan #9 Task 9 deleted that package. Nothing here imports it.

**Forward scope is Pax.** What installed Pax reads, verified on 2026-12-26
against ``pydantic-ai-pax 1.0.1.dev301`` and its bundled docs:

* **Base URL and token.** Pax builds a provider from the process environment,
  or from a ``.env`` in the *launch directory*, which it loads once with
  ``python-dotenv`` (``pydantic_ai_pax/dotenv_loading.py``). For a core
  provider the keys are that provider's own -- ``OPENAI_BASE_URL`` /
  ``OPENAI_API_KEY`` for an OpenAI-compatible gateway on ``/v1``. The
  operator's drop-in ``minimax:`` plugin reads ``MINIMAX_BASE_URL`` /
  ``MINIMAX_API_KEY`` instead.
* **A saved per-model endpoint is not a substitute.** ``base_url`` and
  ``api_key`` rows in ``~/.config/pydantic-ai-pax/config.db`` are applied to
  *core* providers only (``models/key_profiles.py``); a plugin provider is
  refused with "has no endpoint to override" (``models/resolver.py``). The
  saved ``api_key`` names a ``/keys`` entry whose value lives encrypted in
  ``credentials-api-keys.enc``, which this module cannot write.
* **Model.** ``-m PROVIDER:NAME`` outranks ``PAX_MODEL``, which outranks the
  saved ``model`` setting. Plan #9 Task 17 passes ``-m``, so the Pax
  descriptor carries no model slots.
* **Two hazards for whoever launches the worker.** The ``.env`` loads only for
  a trusted launch directory, and a headless ``pax -p`` never asks -- a
  repository whose trust was never decided leaves it unloaded. Variables
  already exported take precedence, so exporting them in the launcher (Task
  17) is the robust route, and then this file changes nothing.

The transitional Claude Code descriptor stays while ``terminal-claude``
exists: protocol-regression coverage for the Anthropic surface, not a forward
target. No Qwen, Codex or other harness descriptor is defined here.

Plan: ``docs/plans/2026-11-28-native-llm-routing-service-implementation.md``
(Task 16).
"""

from __future__ import annotations

# ``Mapping`` stays importable at runtime: the descriptor is public data, so
# its annotations stay resolvable (``typing.get_type_hints``) rather than only
# for a type checker.
from collections.abc import Mapping  # noqa: TC003
from dataclasses import dataclass
import json
import logging
from pathlib import Path
import re
from typing import Any, Literal
from urllib.parse import urlsplit

from mahavishnu.core.errors import ConfigurationError, ValidationError
from mahavishnu.core.routing_defaults import provider_model

logger = logging.getLogger(__name__)

#: Loopback origin of the native Oneiric routing gateway.
NATIVE_GATEWAY_ORIGIN = "http://127.0.0.1:8473"

__all__ = [
    "CC_MODEL_SLOTS",
    "CLAUDE_CODE_HARNESS",
    "NATIVE_GATEWAY_ORIGIN",
    "HarnessDescriptor",
    "pax_descriptor",
    "write_harness",
]

#: Claude Code's per-slot model defaults, and the id each slot falls back
#: to when the harness talks to MiniMax directly.
#:
#: The slot ids are kept distinct because they are not interchangeable:
#: the fleet serves ``MiniMax-M4`` for the opus slot, ``MiniMax-M3.1-Flash``
#: for the sonnet and haiku slots. (Updated 2026-12-06 -- MiniMax-M4 shipped
#: 2026-12-03 and took the opus slot; updated 2026-12-26 -- the sonnet slot
#: moved to ``MiniMax-M3.1-Flash`` on 2026-12-13 to match the operator's live
#: ``~/.claude/settings.json``, which this map must not downgrade on a harness
#: write.)
#:
#: Transitional only. The fleet's own Claude harness slots are not this map.
CC_MODEL_SLOTS: dict[str, str] = {
    "ANTHROPIC_DEFAULT_OPUS_MODEL": provider_model("minimax-anthropic", "deep"),
    "ANTHROPIC_DEFAULT_SONNET_MODEL": provider_model("minimax-anthropic", "fast"),
    "ANTHROPIC_DEFAULT_HAIKU_MODEL": provider_model("minimax-anthropic", "fast"),
}


@dataclass(frozen=True)
class HarnessDescriptor:
    """Everything that differs between a client harness.

    Attributes:
        label: Human-readable harness name.
        settings_path: File this harness's configuration is written to.
        base_url_key: Key in that file holding the gateway base URL --
            ``ANTHROPIC_BASE_URL`` or ``OPENAI_BASE_URL``.
        auth_token_key: Key holding the gateway's bearer token, or ``None``
            when the harness has none.
        custom_headers_key: Key holding this harness's custom headers, or
            ``None``. :func:`write_harness` does not write it: the native
            gateway needs no routing header, and the token belongs in
            ``auth_token_key``.
        model_slots: Settings key -> model id, written verbatim. Empty for a
            harness whose model travels on argv, as Pax's does.
        settings_format: ``"json-env"`` for a JSON settings file with an
            ``env`` object (Claude Code's ``~/.claude/settings.json``);
            ``"dotenv"`` for ``KEY="value"`` lines (Pax's launch-directory
            ``.env``).
    """

    label: str
    settings_path: Path
    base_url_key: str
    auth_token_key: str | None
    custom_headers_key: str | None
    model_slots: Mapping[str, str]
    settings_format: Literal["json-env", "dotenv"] = "json-env"


#: Transitional Claude Code harness, kept while ``terminal-claude`` exists.
#: Its ``base_url_key`` and ``auth_token_key`` are the two keys the operator's
#: live settings already carry; ``custom_headers_key`` is the retired
#: gateway's header sink, recorded here and written by nothing.
CLAUDE_CODE_HARNESS = HarnessDescriptor(
    label="Claude Code",
    settings_path=Path.home() / ".claude" / "settings.json",
    base_url_key="ANTHROPIC_BASE_URL",
    auth_token_key="ANTHROPIC_AUTH_TOKEN",
    custom_headers_key="ANTHROPIC_CUSTOM_HEADERS",
    model_slots=CC_MODEL_SLOTS,
)


def pax_descriptor(launch_dir: Path) -> HarnessDescriptor:
    """Return the descriptor for a Pax session launched in ``launch_dir``.

    Pax reads its provider's base URL and key from the environment, and the
    only file it reads them from is a ``.env`` in the directory it is launched
    in -- there is no operator-level file for them. So the descriptor is built
    per launch directory rather than declared once. Read the module docstring
    for what that file does and does not reach.

    Args:
        launch_dir: The directory ``pydantic-ai-pax`` is started in.
    """
    return HarnessDescriptor(
        label="Pax",
        settings_path=Path(launch_dir) / ".env",
        base_url_key="OPENAI_BASE_URL",
        auth_token_key="OPENAI_API_KEY",
        custom_headers_key=None,
        model_slots={},
        settings_format="dotenv",
    )


def write_harness(descriptor: HarnessDescriptor, base_url: str, token: str) -> None:
    """Write the base URL, the auth token and the model slots.

    Everything else in the target file is left as it was, and nothing is
    written at all when the request cannot be honoured.

    Args:
        descriptor: The harness to configure.
        base_url: Gateway base URL: ``http://`` or ``https://`` with a host.
        token: The gateway's bearer token. Unused when the descriptor has no
            ``auth_token_key``.

    Raises:
        ValidationError: The base URL, the token, a model slot or the
            descriptor's keys cannot be written as given.
        ConfigurationError: The target file exists and cannot be updated
            without losing what it holds.
    """
    values = _values_to_write(descriptor, base_url, token)
    if descriptor.settings_format == "dotenv":
        _write_dotenv(descriptor.settings_path, values)
    else:
        _write_json_env(descriptor.settings_path, values)
    logger.info(
        "routing.harness.configured",
        extra={
            "harness": descriptor.label,
            "base_url": base_url,
            "model_slots": dict(descriptor.model_slots),
        },
    )


def _values_to_write(
    descriptor: HarnessDescriptor, base_url: str, token: str
) -> dict[str, str]:
    """Return the key -> value pairs to write, refusing what cannot be written."""
    _check_base_url(base_url)
    keys = [descriptor.base_url_key, *descriptor.model_slots]
    if descriptor.auth_token_key is not None:
        if not token:
            raise ValidationError(f"{descriptor.label}: the gateway token is empty")
        keys.append(descriptor.auth_token_key)
    if not all(keys) or len(set(keys)) != len(keys):
        raise ValidationError(
            f"{descriptor.label}: configuration keys must be non-empty and distinct"
        )
    for slot, model_id in descriptor.model_slots.items():
        if not model_id:
            raise ValidationError(
                f"{descriptor.label}: model slot {slot!r} names no model"
            )
    values = {descriptor.base_url_key: base_url}
    if descriptor.auth_token_key is not None:
        values[descriptor.auth_token_key] = token
    values.update(descriptor.model_slots)
    return values


def _check_base_url(base_url: str) -> None:
    """Refuse a URL no client could send a request to."""
    parts = urlsplit(base_url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValidationError(
            f"base URL must be an http:// or https:// URL with a host: {base_url!r}"
        )
    if any(char.isspace() or not char.isprintable() for char in base_url):
        raise ValidationError(
            "base URL must not contain whitespace or control characters"
        )


def _read_json_object(path: Path) -> dict[str, Any]:
    """Load a JSON settings file, treating absence as an empty object."""
    if not path.exists():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ConfigurationError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(loaded, dict):
        raise ConfigurationError(f"{path} is not a JSON object")
    return loaded


def _write_json_env(path: Path, values: Mapping[str, str]) -> None:
    """Merge ``values`` into the ``env`` object of a JSON settings file."""
    settings = _read_json_object(path)
    env = settings.setdefault("env", {})
    if not isinstance(env, dict):
        raise ConfigurationError(f"{path}: settings 'env' is not an object")
    env.update(values)
    _write_private(path, json.dumps(settings, indent=2) + "\n")


#: The escapes ``python-dotenv`` decodes inside a double-quoted value
#: (``dotenv/parser.py``); every other character is taken literally.
_DOTENV_ESCAPES = {
    "\\": "\\\\",
    '"': '\\"',
    "\a": "\\a",
    "\b": "\\b",
    "\f": "\\f",
    "\n": "\\n",
    "\r": "\\r",
    "\t": "\\t",
    "\v": "\\v",
}


def _write_dotenv(path: Path, values: Mapping[str, str]) -> None:
    """Replace this module's keys in a ``.env``, leaving other lines alone.

    A line that binds one of ``values`` is dropped rather than appended to:
    ``python-dotenv`` lets the last binding win, so a stale line above ours
    would be harmless but a stale line below it would not.
    """
    for key, value in values.items():
        if "${" in value:
            raise ValidationError(
                f"{key}: a .env value cannot contain '${{' -- python-dotenv "
                "expands it and offers no escape, so Pax would read another value"
            )
    try:
        existing = path.read_text(encoding="utf-8", newline="") if path.exists() else ""
    except UnicodeDecodeError as exc:
        raise ConfigurationError(f"{path} is not UTF-8 text: {exc}") from exc
    lines = [line for line in existing.split("\n") if not _binds(line, values)]
    if lines and lines[-1] == "":
        lines.pop()
    lines.extend(f"{key}={_quote(value)}" for key, value in values.items())
    _write_private(path, "\n".join(lines) + "\n", newline="")


def _binds(line: str, keys: Mapping[str, str]) -> bool:
    """Whether ``line`` assigns one of ``keys``, as ``python-dotenv`` reads it."""
    return any(
        re.match(rf"\s*(?:export\s+)?(?:'{re.escape(key)}'|{re.escape(key)})\s*=", line)
        for key in keys
    )


def _quote(value: str) -> str:
    """Return ``value`` as a double-quoted ``.env`` value that decodes back."""
    escaped = "".join(_DOTENV_ESCAPES.get(char, char) for char in value)
    return f'"{escaped}"'


def _write_private(path: Path, text: str, *, newline: str | None = None) -> None:
    """Write ``text``, creating the file readable only by its owner.

    The file holds a token. An existing file keeps the mode its owner chose.
    ``newline=""`` writes ``text`` as it stands, which the ``.env`` writer
    needs so that a line it does not own keeps its own line ending.
    """
    created = not path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline=newline)
    if created:
        path.chmod(0o600)
