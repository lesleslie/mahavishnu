"""Checked-in MCP server registry and profile loader.

``config/mcp/servers.yaml`` is the single source of truth for the MCP
server fleet and ``config/mcp/profiles.yaml`` groups those servers into
task-shaped profiles. This module validates both files at load time and
emits one structured INFO log line (``registry.loaded``).

# req: REQ-MCP-001, REQ-MCP-002, REQ-MCP-006, REQ-MCP-009
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from oneiric.core.logging import get_logger
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)
from pydantic import (
    ValidationError as PydanticValidationError,
)
import yaml
from yaml.constructor import ConstructorError

from mahavishnu.core.errors import ConfigurationError, ValidationError

logger = get_logger(__name__)

DEFAULT_REGISTRY_DIR = Path(__file__).resolve().parents[2] / "config" / "mcp"


class _UniqueKeyLoader(yaml.SafeLoader):
    """YAML safe loader that rejects duplicate mapping keys."""


def _construct_unique_mapping(
    loader: _UniqueKeyLoader, node: yaml.MappingNode, deep: bool = False
) -> dict[Any, Any]:
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"found duplicate key {key!r}",
                key_node.start_mark,
            )
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_unique_mapping,
)


def _validate_http_url(value: str, *, field_name: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"{field_name} must be an absolute http(s) URL: {value!r}")
    return value


class HealthSpec(BaseModel):
    """Health-probe expectation for one server."""

    model_config = ConfigDict(extra="forbid")

    url: str | None = None
    expect_status: int | None = Field(default=None, ge=100, le=599)

    @model_validator(mode="after")
    def _validate_url(self) -> HealthSpec:
        if self.url is not None:
            _validate_http_url(self.url, field_name="health.url")
        return self


class LauncherSpec(BaseModel):
    """Launchd launcher metadata for one http server."""

    model_config = ConfigDict(extra="forbid")

    module: str
    priority: int = Field(default=3, ge=1, le=3)
    process_type: Literal["Background", "Standard"] = "Background"
    service: str | None = None
    checkout: str | None = None

    @model_validator(mode="after")
    def _validate_names(self) -> LauncherSpec:
        if not self.module.strip():
            raise ValueError("launcher.module must not be empty")
        if self.service is not None and not self.service.strip():
            raise ValueError("launcher.service must not be empty")
        return self


class McpServer(BaseModel):
    """One MCP server entry in the registry."""

    model_config = ConfigDict(extra="forbid")

    name: str
    transport: Literal["http", "stdio"]
    url: str | None = None
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    enabled_by_default: bool = True
    health: HealthSpec | None = None
    harnesses: list[str] = Field(default_factory=list)
    launcher: LauncherSpec | None = None

    @model_validator(mode="after")
    def _validate_transport_fields(self) -> McpServer:
        if not self.name.strip():
            raise ValueError("server name must not be empty")
        if self.transport == "http":
            if self.url is None:
                raise ValueError(f"http server {self.name!r} requires 'url'")
            if self.command is not None:
                raise ValueError(f"http server {self.name!r} must not set 'command'")
            _validate_http_url(self.url, field_name="url")
            if self.launcher is not None and self.launcher_port is None:
                raise ValueError(
                    f"launcher server {self.name!r} requires a url with an "
                    "explicit port"
                )
        else:
            if self.command is None or not self.command.strip():
                raise ValueError(f"stdio server {self.name!r} requires 'command'")
            if self.url is not None:
                raise ValueError(f"stdio server {self.name!r} must not set 'url'")
            if self.health is not None:
                raise ValueError(f"stdio server {self.name!r} must not set 'health'")
            if self.launcher is not None:
                raise ValueError(f"stdio server {self.name!r} must not set 'launcher'")
        return self

    @property
    def health_url(self) -> str | None:
        """URL the status probe should GET, or ``None`` for stdio servers."""
        if self.transport != "http":
            return None
        if self.health is not None and self.health.url is not None:
            return self.health.url
        return self.url

    @property
    def expected_health_status(self) -> int | None:
        """Exact HTTP status required by the health spec, if any."""
        if self.health is None:
            return None
        return self.health.expect_status

    def allowed_in(self, harness: str) -> bool:
        """Whether this server's harness allow-list admits ``harness``."""
        if not self.harnesses:
            return True
        return "*" in self.harnesses or harness in self.harnesses

    @property
    def launcher_service(self) -> str:
        """Service key used by the launcher: ``launcher.service`` or the name."""
        if self.launcher is not None and self.launcher.service is not None:
            return self.launcher.service
        return self.name

    @property
    def launcher_port(self) -> int | None:
        """Explicit port from the server URL, or ``None`` when absent/invalid."""
        if self.transport != "http" or not self.url:
            return None
        try:
            return urlparse(self.url).port
        except ValueError:
            return None

    @property
    def tool_profile(self) -> str | None:
        """Value of the first ``*_TOOL_PROFILE`` env entry, if any."""
        for key, value in self.env.items():
            if key.endswith("_TOOL_PROFILE"):
                return value
        return None


class McpProfile(BaseModel):
    """Named group of MCP server entries."""

    model_config = ConfigDict(extra="forbid")

    description: str = ""
    servers: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_unique_members(self) -> McpProfile:
        seen: set[str] = set()
        for member in self.servers:
            if member in seen:
                raise ValueError(f"profile lists server {member!r} more than once")
            seen.add(member)
        return self


class _ServersFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    servers: list[McpServer]


class _ProfilesFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profiles: dict[str, McpProfile]


@dataclass(frozen=True)
class McpRegistry:
    """Validated view of ``servers.yaml`` and ``profiles.yaml``."""

    servers: dict[str, McpServer]
    profiles: dict[str, McpProfile]

    def servers_in_profile(self, profile_name: str) -> list[McpServer]:
        """Resolve a profile name to its member server entries."""
        profile = self.profiles.get(profile_name)
        if profile is None:
            raise ValidationError(
                f"Unknown MCP profile: {profile_name}",
                details={"profile": profile_name, "known": sorted(self.profiles)},
            )
        return [self.servers[member] for member in profile.servers]

    def profiles_for_server(self, server_name: str) -> list[str]:
        """Return the names of every profile that includes ``server_name``."""
        return [
            name
            for name, profile in self.profiles.items()
            if server_name in profile.servers
        ]


def _load_yaml(path: Path) -> Any:
    if not path.is_file():
        raise ConfigurationError(
            f"MCP registry file not found: {path}",
            details={"path": str(path)},
        )
    try:
        text = path.read_text(encoding="utf-8")
        return yaml.load(text, Loader=_UniqueKeyLoader)
    except (OSError, yaml.YAMLError) as exc:
        logger.exception(
            "mcp.registry.parse_failed",
            path=str(path),
            error=str(exc),
        )
        raise ConfigurationError(
            f"Failed to parse MCP registry file {path}: {exc}",
            details={"path": str(path)},
        ) from exc


def _validate_model(model_type: type[Any], data: Any, *, path: Path) -> Any:
    try:
        return model_type.model_validate(data)
    except PydanticValidationError as exc:
        logger.exception(
            "mcp.registry.validation_failed",
            path=str(path),
            errors=exc.error_count(),
        )
        raise ValidationError(
            f"Invalid MCP registry file {path}: {exc}",
            details={"path": str(path), "errors": exc.errors(include_url=False)},
        ) from exc


def _load_servers(path: Path) -> dict[str, McpServer]:
    raw = _load_yaml(path)
    parsed: _ServersFile = _validate_model(_ServersFile, raw, path=path)
    servers: dict[str, McpServer] = {}
    for server in parsed.servers:
        if server.name in servers:
            raise ValidationError(
                f"Duplicate MCP server name: {server.name}",
                details={"server": server.name, "path": str(path)},
            )
        servers[server.name] = server
    return servers


def _load_profiles(path: Path, servers: dict[str, McpServer]) -> dict[str, McpProfile]:
    raw = _load_yaml(path)
    parsed: _ProfilesFile = _validate_model(_ProfilesFile, raw, path=path)
    for profile_name, profile in parsed.profiles.items():
        if not profile_name.strip():
            raise ValidationError(
                "MCP profile name must not be empty",
                details={"path": str(path)},
            )
        missing = [member for member in profile.servers if member not in servers]
        if missing:
            raise ValidationError(
                f"MCP profile {profile_name!r} references unknown server(s): "
                + ", ".join(missing),
                details={
                    "profile": profile_name,
                    "missing": missing,
                    "path": str(path),
                },
            )
    return dict(parsed.profiles)


def load_registry(
    servers_path: Path | None = None,
    profiles_path: Path | None = None,
) -> McpRegistry:
    """Load and validate the checked-in MCP server registry and profiles.

    Raises :class:`ConfigurationError` for missing/unparsable files and
    :class:`ValidationError` for schema, duplicate-name, URL, or unresolved
    profile-member errors.
    """
    servers_file = servers_path or DEFAULT_REGISTRY_DIR / "servers.yaml"
    profiles_file = profiles_path or DEFAULT_REGISTRY_DIR / "profiles.yaml"
    servers = _load_servers(servers_file)
    profiles = _load_profiles(profiles_file, servers)
    registry = McpRegistry(servers=servers, profiles=profiles)
    logger.info(
        "registry.loaded",
        servers=len(registry.servers),
        profiles=len(registry.profiles),
    )
    return registry
