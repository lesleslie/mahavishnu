"""Terminal management configuration."""

from __future__ import annotations

import logging
from typing import Any

from pydantic import BaseModel, Field, model_validator

logger = logging.getLogger(__name__)


class TerminalSettings(BaseModel):
    """Terminal manager settings.

    Configuration for terminal session management including
    concurrency limits, output capture settings, backend
    preferences, and connection pooling.
    """

    enabled: bool = Field(
        default=True,
        description=(
            "Enable terminal management features. The spawn path "
            "(mahavishnu_pool_spawn, terminal manager) requires this; disabling "
            "it makes pool spawn fail with 'terminal_manager is not "
            "available'. Default ``True`` because ``backend_preference`` "
            "defaults to ``mock`` — the manager has no real side effects "
            "unless an operator explicitly opts in to a real backend "
            "(tmux, crow)."
        ),
    )
    default_columns: int = Field(
        default=120,
        ge=40,
        le=300,
        description="Default terminal width in characters",
    )
    default_rows: int = Field(
        default=40,
        ge=10,
        le=200,
        description="Default terminal height in lines",
    )
    capture_lines: int = Field(
        default=100,
        ge=1,
        le=10000,
        description="Default number of lines to capture from output",
    )
    poll_interval: float = Field(
        default=0.5,
        ge=0.1,
        le=10.0,
        description="Polling interval in seconds for output capture",
    )
    max_concurrent_sessions: int = Field(
        default=20,
        ge=1,
        le=100,
        description="Maximum number of concurrent terminal sessions",
    )
    backend_preference: str = Field(
        default="mock",
        description="Preferred backend: mock, tmux, crow, or auto. Default mock is safe — no external dependencies until iTerm2/tmux/crow is explicitly configured.",
    )
    # NOTE (2026-09-27 audit): ``fallback_on_probe_failure`` had no consumer
    # in the Bodai ecosystem — the terminal manager either fails startup or
    # uses ``backend_preference`` directly. Removed.
    # Crow backend (bundled bodai-crow HTTP server). Defaults to disabled because
    # the shipped settings/mahavishnu.yaml sets backend_preference="tmux" and the
    # CLI callers don't yet construct an mcp_client. Operators opt in by setting
    # crow_enabled=true (and providing an mcp_client at the CLI layer).
    # See: docs/followups/2026-06-29-crow-mcp-client-wiring.md
    crow_enabled: bool = Field(
        default=False,
        description=(
            "Enable the bundled crow terminal backend. When false and "
            "backend_preference='crow', the manager falls through to the mock "
            "backend rather than crashing with ConfigurationError. Requires "
            "mcp_client construction at the CLI layer when set to true."
        ),
    )
    crow_http_host: str = Field(
        default="127.0.0.1",
        description="Hostname for the bundled crow HTTP server (used when crow_enabled is true)",
    )
    crow_http_port: int = Field(
        default=8693,
        ge=1,
        le=65535,
        description=(
            "Port for the bundled crow HTTP server (used when crow_enabled is "
            "true). 8693 is reserved in AGENTS.md portmap; 8675 is occupied by "
            "Prefect's local uvicorn."
        ),
    )

    @model_validator(mode="before")
    @classmethod
    def _warn_deprecated_adapter_preference(cls, data: Any) -> Any:
        """Warn when a config still carries the pre-rename ``adapter_preference``.

        The key became ``backend_preference`` (Plan 6 Phase 3). It is not
        honoured: the model falls back to the default, loudly. The settings
        loader in ``mahavishnu.core.config`` warns for the YAML path, which
        filters the unknown key before this model is constructed.
        """
        if isinstance(data, dict) and "adapter_preference" in data:
            logger.warning(
                "terminal.adapter_preference is deprecated; use terminal.backend_preference"
            )
        return data
