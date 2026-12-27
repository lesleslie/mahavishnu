"""Catalogue-backed defaults for model IDs and provider endpoints.

The operator's promise is that models and provider endpoints live in YAML.
This module is the small lookup seam used by production modules that need a
default without embedding a model id or a provider URL in Python.
"""

from __future__ import annotations

import os

from oneiric.routing import ProviderSpec, Surface, load_catalogue, resolve_task_model

from mahavishnu.core import model_routing


def _catalogue_provider(name: str) -> ProviderSpec | None:
    catalogue = load_catalogue()
    return next(
        (provider for provider in catalogue.providers if provider.name == name), None
    )


def default_model(task: str = "CODE_GENERATION") -> str:
    """Return the catalogue's model for ``task``.

    Falls back to Mahavishnu's operator routing table when the catalogue
    has no match, then to any enabled catalogue model.
    """
    catalogue = load_catalogue()
    model = resolve_task_model(task, catalogue)
    if model:
        return model
    category = getattr(model_routing.TaskCategory, task.upper(), None)
    if category is not None:
        routed = model_routing.resolve_minimax_routing().get(category)
        if routed:
            return routed
    for provider in catalogue.providers:
        if provider.enabled and provider.models:
            return next(iter(provider.models.values()))
    raise LookupError("Oneiric routing catalogue defines no model")


def provider_base_url(name: str) -> str:
    """Return the configured base URL for a provider.

    ``llama_server`` is local and therefore not in the routing catalogue; its
    endpoint is read from Mahavishnu's operator settings. A missing value
    returns an empty string so callers can apply their own explicit override
    or health-check path.
    """
    if name == "llama_server":
        local = model_routing.resolve_provider_setting("llama_server", "base_url")
        if local:
            return local.rstrip("/")
        return os.environ.get("LLAMA_SERVER_URL", "").rstrip("/")
    provider = _catalogue_provider(name)
    if provider is None or not provider.base_url or provider.base_url.startswith("${"):
        return ""
    return str(provider.base_url).rstrip("/")


def provider_model(name: str, label: str = "local") -> str:
    """Return a provider's declared model id, or an empty string if absent."""
    if name == "llama_server":
        routing = model_routing.resolve_llama_server_routing()
        model = routing.get(model_routing.TaskCategory.CODE_GENERATION)
        if model:
            return model
        configured = model_routing.resolve_provider_setting("llama_server", "model")
        return configured or ""
    provider = _catalogue_provider(name)
    if provider is None or not provider.models:
        return ""
    return provider.models.get(label) or next(iter(provider.models.values()))


def provider_api_key_env(name: str) -> str:
    """Return a provider's declared API-key environment variable name."""
    if name == "llama_server":
        return ""
    provider = _catalogue_provider(name)
    return (provider.api_key_env or "") if provider is not None else ""


def provider_models_url(name: str) -> str:
    """Return the provider's model-listing URL, or an empty string."""
    base = provider_base_url(name)
    if not base:
        return ""
    provider = _catalogue_provider(name)
    suffix = (
        "/v1/models"
        if provider is not None and provider.wire_format is Surface.ANTHROPIC
        else "/models"
    )
    return f"{base}{suffix}"
