"""Pax MCP configuration serialization and profile activation.

Native writer for Pydantic AI Pax's MCP configuration files. Project scope
writes ``<repo>/.pax/mcp_servers.json`` (Pax-native ``{"servers": {...}}``,
with optional ``trusted_projects`` preserved verbatim); user scope writes
``pydantic-ai-pax/mcp.json`` under ``XDG_CONFIG_HOME`` or ``~/.config``. The
legacy ``.clai`` location is never written and no other harness is managed.

Owned entries are names in ``config/mcp/servers.yaml``; every other entry in
the target file is preserved untouched. Active profile state lives in
``STATE_DIR/mcp/pax_profiles.json`` keyed by resolved target path so
``mahavishnu mcp sync`` can re-apply the profile idempotently.

Every real write is preceded by a ``<file>.bak`` backup, uses
:func:`mahavishnu.core.atomic.atomic_write_text`, logs ``mcp.config.written``
and increments ``mcp_config_writes_total``. Dry runs, no-op runs and errors
write nothing and do not increment the counter.

# req: REQ-MCP-004, REQ-MCP-005
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
import shutil
from typing import TYPE_CHECKING, Annotated, Any, Literal
from urllib.parse import urlparse

from oneiric.core.logging import get_logger
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    TypeAdapter,
    field_validator,
)
from pydantic import (
    ValidationError as PydanticValidationError,
)

from mahavishnu.core.atomic import atomic_write_text
from mahavishnu.core.errors import ConfigurationError, ValidationError
from mahavishnu.core.paths import get_state_path

if TYPE_CHECKING:
    from mahavishnu.mcp.registry import McpRegistry, McpServer

logger = get_logger(__name__)

try:
    from prometheus_client import REGISTRY

    PROMETHEUS_AVAILABLE = True
except ImportError:
    PROMETHEUS_AVAILABLE = False

    REGISTRY = None  # ty: ignore[invalid-assignment]

SERVER_NAME_PATTERN = r"^[A-Za-z][A-Za-z0-9-]{0,63}$"
PAX_CLIENT = "pax"
VALID_SCOPES = ("project", "user")

ServerName = Annotated[str, StringConstraints(pattern=SERVER_NAME_PATTERN)]


class _PaxServerBase(BaseModel):
    """Options shared by every Pax MCP server entry."""

    model_config = ConfigDict(extra="forbid")

    description: str | None = None
    timeout: float | None = None
    defer_loading: bool | None = None


class PaxHttpServer(_PaxServerBase):
    """Pax HTTPServer entry. ``env`` is deliberately forbidden by Pax."""

    type: Literal["http"]
    url: str
    headers: dict[str, str] | None = None

    @field_validator("url")
    @classmethod
    def _validate_url(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError(f"url must be an absolute http(s) URL: {value!r}")
        return value


class PaxStdioServer(_PaxServerBase):
    """Pax stdio server entry."""

    type: Literal["stdio"]
    command: str
    args: list[str] | None = None
    env: dict[str, str] | None = None
    cwd: str | None = None

    @field_validator("command")
    @classmethod
    def _validate_command(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("command must not be empty")
        return value


PaxServer = Annotated[PaxHttpServer | PaxStdioServer, Field(discriminator="type")]


class PaxConfig(BaseModel):
    """Validated Pax MCP configuration document."""

    model_config = ConfigDict(extra="forbid")

    servers: dict[ServerName, PaxServer] = Field(default_factory=dict)
    trusted_projects: dict[str, str] | None = None


class ActivePaxProfile(BaseModel):
    """Activatable profile recorded for one resolved Pax config target."""

    model_config = ConfigDict(extra="forbid")

    profile: str
    managed_servers: list[str] = Field(default_factory=list)
    target: str


class PaxProfilesState(BaseModel):
    """Persisted active-profile state, keyed by resolved target path."""

    model_config = ConfigDict(extra="forbid")

    targets: dict[str, ActivePaxProfile] = Field(default_factory=dict)


@dataclass
class _PaxDocument:
    """Existing Pax document with unowned invalid entries preserved raw."""

    servers: dict[str, Any]
    trusted_projects: dict[str, str] | None
    extras: dict[str, Any]
    raw: dict[str, Any]


@dataclass(frozen=True)
class FieldChange:
    """One changed field on an updated Pax entry."""

    field: str
    old: Any
    new: Any


@dataclass(frozen=True)
class EntryChange:
    """Entry-level change between the existing and desired Pax config."""

    name: str
    kind: Literal["added", "updated", "removed"]
    fields: tuple[FieldChange, ...] = ()


@dataclass(frozen=True)
class ConfigDiff:
    """Entry-level diff printed by dry runs and applied writes."""

    entries: tuple[EntryChange, ...] = ()

    @property
    def added(self) -> list[str]:
        return [entry.name for entry in self.entries if entry.kind == "added"]

    @property
    def updated(self) -> list[str]:
        return [entry.name for entry in self.entries if entry.kind == "updated"]

    @property
    def removed(self) -> list[str]:
        return [entry.name for entry in self.entries if entry.kind == "removed"]

    @property
    def is_empty(self) -> bool:
        return not self.entries

    def render(self) -> list[str]:
        """Render human-readable entry-level diff lines."""
        lines: list[str] = []
        for entry in self.entries:
            if entry.kind == "added":
                lines.append(f"+ {entry.name}")
            elif entry.kind == "removed":
                lines.append(f"- {entry.name}")
            else:
                if not entry.fields:
                    lines.append(f"~ {entry.name}")
                for change in entry.fields:
                    lines.append(
                        f"~ {entry.name}.{change.field}: "
                        f"{change.old!r} -> {change.new!r}"
                    )
        return lines


@dataclass(frozen=True)
class ActivationResult:
    """Outcome of ``use`` or ``sync`` against one Pax target."""

    target: Path
    profile: str
    diff: ConfigDiff
    changed: bool
    backup_path: Path | None
    warnings: tuple[str, ...] = ()


_MCP_CONFIG_WRITES_COUNTER: Any = None


def _config_writes_counter() -> Any | None:
    """Lazily register the ``mcp_config_writes_total`` counter."""
    global _MCP_CONFIG_WRITES_COUNTER
    if not PROMETHEUS_AVAILABLE:
        return None
    if _MCP_CONFIG_WRITES_COUNTER is None:
        from prometheus_client import Counter

        try:
            _MCP_CONFIG_WRITES_COUNTER = Counter(
                "mcp_config_writes_total",
                "Total MCP client config writes",
                ["client", "profile"],
            )
        except ValueError:
            collectors = getattr(REGISTRY, "_names_to_collectors", {})
            _MCP_CONFIG_WRITES_COUNTER = collectors.get("mcp_config_writes_total")
    return _MCP_CONFIG_WRITES_COUNTER


def _increment_config_writes(*, client: str, profile: str) -> None:
    counter = _config_writes_counter()
    if counter is not None:
        counter.labels(client=client, profile=profile).inc()


def default_state_path() -> Path:
    """Return ``STATE_DIR/mcp/pax_profiles.json``."""
    return get_state_path("mcp", "pax_profiles.json")


def resolve_pax_target(
    *,
    scope: str,
    project_dir: Path | None = None,
    home: Path | None = None,
    xdg_config_home: str | Path | None = None,
) -> Path:
    """Resolve the Pax MCP config path for ``scope``.

    Project scope is the default and targets ``<project>/.pax/mcp_servers.json``.
    User scope is opt-in and targets
    ``$XDG_CONFIG_HOME/pydantic-ai-pax/mcp.json`` when set, otherwise
    ``~/.config/pydantic-ai-pax/mcp.json``.
    """
    if scope == "project":
        base = project_dir if project_dir is not None else Path.cwd()
        return base / ".pax" / "mcp_servers.json"
    if scope == "user":
        if xdg_config_home is not None and str(xdg_config_home):
            config_root = Path(xdg_config_home)
        else:
            home_dir = home if home is not None else Path.home()
            config_root = home_dir / ".config"
        return config_root / "pydantic-ai-pax" / "mcp.json"
    raise ValidationError(
        f"Unknown MCP scope: {scope!r}. Expected one of: {', '.join(VALID_SCOPES)}",
        details={"scope": scope},
    )


def _validate_target_path(
    target: Path, *, scope: str, project_dir: Path | None = None
) -> None:
    """Reject symlink targets and symlinked ``.pax``/``.clai`` parents."""
    if target.is_symlink():
        raise ConfigurationError(
            f"Refusing to write symlinked Pax config target: {target}",
            details={"target": str(target)},
        )
    if target.parent.is_symlink():
        raise ConfigurationError(
            f"Refusing to write into symlinked Pax config directory: {target.parent}",
            details={"target": str(target), "parent": str(target.parent)},
        )
    if scope == "project":
        base = project_dir if project_dir is not None else target.parent.parent
        for name in (".pax", ".clai"):
            candidate = base / name
            if candidate.is_symlink():
                raise ConfigurationError(
                    f"Refusing to write into symlinked {name} directory: {candidate}",
                    details={"target": str(target), "parent": str(candidate)},
                )


def load_pax_config(path: Path) -> PaxConfig:
    """Load and validate a Pax config, treating a missing target as empty."""
    if not path.exists():
        return PaxConfig()
    if path.is_symlink():
        raise ConfigurationError(
            f"Refusing to read symlinked Pax config target: {path}",
            details={"path": str(path)},
        )
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigurationError(
            f"Failed to parse Pax config {path}: {exc}",
            details={"path": str(path)},
        ) from exc
    return validate_pax_config(raw, path=path)


def validate_pax_config(raw: Any, *, path: Path | None = None) -> PaxConfig:
    """Validate a Pax config document with clear error context."""
    try:
        return PaxConfig.model_validate(raw)
    except PydanticValidationError as exc:
        where = f" {path}" if path is not None else ""
        raise ConfigurationError(
            f"Invalid Pax config{where}: {exc}",
            details={
                "path": str(path) if path is not None else None,
                "errors": exc.errors(include_url=False),
            },
        ) from exc


def serialize_pax_config(config: PaxConfig) -> str:
    """Serialize a Pax config deterministically as indented JSON."""
    payload = config.model_dump(mode="json", exclude_none=True)
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def _read_pax_raw_object(path: Path) -> dict[str, Any]:
    """Read a Pax config target as a JSON object, refusing symlinks."""
    if path.is_symlink():
        raise ConfigurationError(
            f"Refusing to read symlinked Pax config target: {path}",
            details={"path": str(path)},
        )
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigurationError(
            f"Failed to parse Pax config {path}: {exc}",
            details={"path": str(path)},
        ) from exc
    if not isinstance(raw, dict):
        raise ConfigurationError(
            f"Invalid Pax config {path}: expected a JSON object",
            details={"path": str(path)},
        )
    return raw


def _raw_servers_mapping(raw: dict[str, Any], *, path: Path) -> dict[str, Any]:
    """Return the document's ``servers`` mapping, rejecting non-objects."""
    raw_servers = raw.get("servers", {})
    if raw_servers is None:
        raw_servers = {}
    if not isinstance(raw_servers, dict):
        raise ConfigurationError(
            f"Invalid Pax config {path}: 'servers' must be an object",
            details={"path": str(path)},
        )
    return raw_servers


def _load_pax_servers(
    raw_servers: dict[str, Any], *, path: Path, managed_names: set[str]
) -> dict[str, Any]:
    """Validate server entries; preserve invalid unowned entries verbatim."""
    adapter = TypeAdapter(PaxServer)
    servers: dict[str, Any] = {}
    for name, entry in raw_servers.items():
        if not isinstance(name, str) or re.fullmatch(SERVER_NAME_PATTERN, name) is None:
            if name in managed_names:
                raise ConfigurationError(
                    f"Invalid Pax server name {name!r} in {path}",
                    details={"path": str(path), "server": name},
                )
            servers[name] = entry
            continue
        try:
            servers[name] = adapter.validate_python(entry)
        except PydanticValidationError as exc:
            if name in managed_names:
                raise ConfigurationError(
                    f"Invalid Pax config entry {name!r} in {path}: {exc}",
                    details={"path": str(path), "server": name},
                ) from exc
            servers[name] = entry
    return servers


def _validate_trusted_projects(trusted: Any, *, path: Path) -> dict[str, str] | None:
    """Validate ``trusted_projects`` maps paths to digests."""
    if trusted is None:
        return None
    if isinstance(trusted, dict) and all(
        isinstance(key, str) and isinstance(value, str)
        for key, value in trusted.items()
    ):
        return trusted
    raise ConfigurationError(
        f"Invalid Pax config {path}: trusted_projects must map paths to digests",
        details={"path": str(path)},
    )


def _load_pax_document(path: Path, *, managed_names: set[str]) -> _PaxDocument:
    """Load a Pax config for update, keeping unowned entries untouched.

    Registry-owned entries (``managed_names``) are validated strictly so an
    invalid owned entry fails before a write. Unowned entries that the strict
    Pax schema rejects (for example an underscore-named foreign server or an
    unmodeled field) and unknown top-level keys are preserved verbatim rather
    than aborting activation.
    """
    if not path.exists():
        return _PaxDocument(servers={}, trusted_projects=None, extras={}, raw={})
    raw = _read_pax_raw_object(path)
    raw_servers = _raw_servers_mapping(raw, path=path)
    servers = _load_pax_servers(raw_servers, path=path, managed_names=managed_names)
    trusted = _validate_trusted_projects(raw.get("trusted_projects"), path=path)
    extras = {
        key: value
        for key, value in raw.items()
        if key not in {"servers", "trusted_projects"}
    }
    return _PaxDocument(
        servers=servers,
        trusted_projects=trusted,
        extras=extras,
        raw=raw,
    )


def _document_payload(document: _PaxDocument) -> dict[str, Any]:
    """Serialize a document payload, preserving raw unowned entries/extras."""
    servers_payload: dict[str, Any] = {}
    for name, entry in document.servers.items():
        if isinstance(entry, (PaxHttpServer, PaxStdioServer)):
            servers_payload[name] = entry.model_dump(mode="json", exclude_none=True)
        else:
            servers_payload[name] = entry
    payload: dict[str, Any] = {"servers": servers_payload}
    if document.trusted_projects is not None:
        payload["trusted_projects"] = document.trusted_projects
    payload.update(document.extras)
    return payload


def load_profiles_state(state_file: Path) -> PaxProfilesState:
    """Load active-profile state; a missing file is an empty state."""
    if not state_file.exists():
        return PaxProfilesState()
    try:
        raw = json.loads(state_file.read_text(encoding="utf-8"))
        return PaxProfilesState.model_validate(raw)
    except (OSError, json.JSONDecodeError, PydanticValidationError) as exc:
        raise ConfigurationError(
            f"Failed to read Pax profile state {state_file}: {exc}",
            details={"path": str(state_file)},
        ) from exc


def _save_profiles_state(state_file: Path, state: PaxProfilesState) -> None:
    state_file.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(state.model_dump(mode="json", exclude_none=True), indent=2) + "\n"
    atomic_write_text(state_file, text)


def _validate_server_name(name: str) -> None:
    """Validate a registry server name against Pax's ServerName pattern."""
    if re.fullmatch(SERVER_NAME_PATTERN, name) is None:
        raise ValidationError(
            f"Invalid Pax server name {name!r}; must match {SERVER_NAME_PATTERN}",
            details={"server": name, "pattern": SERVER_NAME_PATTERN},
        )


def pax_entry_for_server(
    server: McpServer, existing: PaxServer | None = None
) -> PaxServer:
    """Build the Pax entry for one registry server.

    Existing non-transport Pax-only options (``description``, ``timeout``,
    ``defer_loading`` and stdio ``cwd``) are carried over. Registry ``env`` is
    never copied onto an http entry because Pax's HTTPServer forbids it.
    """
    description = existing.description if existing is not None else None
    timeout = existing.timeout if existing is not None else None
    defer_loading = existing.defer_loading if existing is not None else None
    _validate_server_name(server.name)
    if server.transport == "http":
        if server.url is None:
            raise ValidationError(f"http server {server.name!r} requires 'url'")
        return PaxHttpServer(
            type="http",
            url=server.url,
            headers=dict(server.headers) if server.headers else None,
            description=description,
            timeout=timeout,
            defer_loading=defer_loading,
        )
    if server.command is None:
        raise ValidationError(f"stdio server {server.name!r} requires 'command'")
    cwd = existing.cwd if isinstance(existing, PaxStdioServer) else None
    return PaxStdioServer(
        type="stdio",
        command=server.command,
        args=list(server.args) if server.args else None,
        env=dict(server.env) if server.env else None,
        cwd=cwd,
        description=description,
        timeout=timeout,
        defer_loading=defer_loading,
    )


def _diff_servers(
    before: dict[str, PaxServer],
    after: dict[str, PaxServer],
    *,
    managed_names: set[str],
) -> ConfigDiff:
    entries: list[EntryChange] = []
    for name in sorted(managed_names | (set(before) & set(after))):
        old = before.get(name)
        new = after.get(name)
        if old is None and new is not None:
            entries.append(EntryChange(name=name, kind="added"))
        elif old is not None and new is None:
            entries.append(EntryChange(name=name, kind="removed"))
        elif old is not None and new is not None and old != new:
            old_data = old.model_dump(mode="json", exclude_none=True)
            new_data = new.model_dump(mode="json", exclude_none=True)
            fields = tuple(
                FieldChange(
                    field=field,
                    old=old_data.get(field),
                    new=new_data.get(field),
                )
                for field in sorted(set(old_data) | set(new_data))
                if old_data.get(field) != new_data.get(field)
            )
            entries.append(EntryChange(name=name, kind="updated", fields=fields))
    return ConfigDiff(entries=tuple(entries))


def _duplicate_mcp_json_warnings(
    project_dir: Path, registry: McpRegistry
) -> tuple[str, ...]:
    path = project_dir / ".mcp.json"
    if not path.is_file():
        return ()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, json.JSONDecodeError:
        return ()
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        return ()
    overlap = sorted(set(registry.servers) & set(servers))
    if not overlap:
        return ()
    message = (
        f"WARNING: {path} also defines registry server(s) "
        f"{', '.join(overlap)}; Pax loads both .pax/mcp_servers.json and "
        ".mcp.json, and only the target chosen here is managed."
    )
    return (message,)


def _validate_profile_name(profile_name: str, registry: McpRegistry) -> None:
    """Reject a profile name the registry does not know."""
    if profile_name not in registry.profiles:
        raise ValidationError(
            f"Unknown MCP profile: {profile_name}. "
            f"Known profiles: {', '.join(sorted(registry.profiles))}",
            details={"profile": profile_name, "known": sorted(registry.profiles)},
        )


def _apply_profile_servers(
    profile_servers: list[Any],
    existing_doc: _PaxDocument,
    removals: set[str],
) -> dict[str, Any]:
    """Return the merged server map for the desired profile."""
    new_servers: dict[str, Any] = dict(existing_doc.servers)
    for server in profile_servers:
        existing_entry = existing_doc.servers.get(server.name)
        existing = (
            existing_entry
            if isinstance(existing_entry, (PaxHttpServer, PaxStdioServer))
            else None
        )
        new_servers[server.name] = pax_entry_for_server(server, existing)
    for name in removals:
        new_servers.pop(name, None)
    return new_servers


def _server_models(raw_servers: dict[str, Any]) -> dict[str, Any]:
    """Keep only strictly-typed Pax server models from a server map."""
    return {
        name: entry
        for name, entry in raw_servers.items()
        if isinstance(entry, (PaxHttpServer, PaxStdioServer))
    }


def _write_pax_target(
    target: Path, serialized: str, *, profile_name: str, diff: ConfigDiff
) -> Path | None:
    """Back up and atomically write the target; return the backup path."""
    backup_path: Path | None = None
    if target.exists():
        backup_path = target.with_name(target.name + ".bak")
        shutil.copy2(target, backup_path)
        backup_path.chmod(0o600)
    target.parent.mkdir(parents=True, exist_ok=True)
    mode = 0o600
    if target.exists():
        mode = target.stat().st_mode & 0o777
    atomic_write_text(target, serialized, mode=mode)
    logger.info(
        "mcp.config.written",
        client=PAX_CLIENT,
        profile=profile_name,
        servers_added=diff.added,
        servers_removed=diff.removed,
        servers_updated=diff.updated,
        target=str(target),
    )
    _increment_config_writes(client=PAX_CLIENT, profile=profile_name)
    return backup_path


def _record_active_profile(
    state_file: Path, *, target_key: str, profile_name: str, desired_names: list[str]
) -> None:
    """Persist the active profile for the target when it changed."""
    state = load_profiles_state(state_file)
    new_state_entry = ActivePaxProfile(
        profile=profile_name,
        managed_servers=sorted(desired_names),
        target=target_key,
    )
    if state.targets.get(target_key) != new_state_entry:
        state.targets[target_key] = new_state_entry
        _save_profiles_state(state_file, state)


def _compute_and_apply(
    profile_name: str,
    *,
    registry: McpRegistry,
    scope: str,
    project_dir: Path,
    state_file: Path,
    home: Path | None,
    xdg_config_home: str | Path | None,
    dry_run: bool,
    prior_managed: set[str],
) -> ActivationResult:
    _validate_profile_name(profile_name, registry)
    raw_target = resolve_pax_target(
        scope=scope,
        project_dir=project_dir,
        home=home,
        xdg_config_home=xdg_config_home,
    )
    _validate_target_path(raw_target, scope=scope, project_dir=project_dir)
    resolved_target = raw_target.resolve()
    target_key = str(resolved_target)

    profile_servers = registry.servers_in_profile(profile_name)
    desired_names = [server.name for server in profile_servers]
    managed_names = set(registry.servers) | prior_managed
    removals = (prior_managed & set(registry.servers)) - set(desired_names)

    existing_doc = _load_pax_document(resolved_target, managed_names=managed_names)
    new_servers = _apply_profile_servers(profile_servers, existing_doc, removals)

    new_doc = _PaxDocument(
        servers=new_servers,
        trusted_projects=existing_doc.trusted_projects,
        extras=existing_doc.extras,
        raw={},
    )
    new_payload = _document_payload(new_doc)
    serialized = json.dumps(new_payload, indent=2, ensure_ascii=False) + "\n"
    diff = _diff_servers(
        _server_models(existing_doc.servers),
        _server_models(new_servers),
        managed_names=managed_names,
    )
    warnings = (
        _duplicate_mcp_json_warnings(project_dir, registry)
        if scope == "project"
        else ()
    )
    changed = new_payload != existing_doc.raw

    if dry_run:
        return ActivationResult(
            target=resolved_target,
            profile=profile_name,
            diff=diff,
            changed=changed,
            backup_path=None,
            warnings=warnings,
        )

    backup_path: Path | None = None
    if changed:
        backup_path = _write_pax_target(
            resolved_target, serialized, profile_name=profile_name, diff=diff
        )
    _record_active_profile(
        state_file,
        target_key=target_key,
        profile_name=profile_name,
        desired_names=desired_names,
    )

    return ActivationResult(
        target=resolved_target,
        profile=profile_name,
        diff=diff,
        changed=changed,
        backup_path=backup_path,
        warnings=warnings,
    )


def activate_profile(
    profile_name: str,
    *,
    registry: McpRegistry,
    scope: str = "project",
    project_dir: Path | None = None,
    state_file: Path | None = None,
    home: Path | None = None,
    xdg_config_home: str | Path | None = None,
    dry_run: bool = False,
) -> ActivationResult:
    """Write ``profile_name``'s members into Pax config for ``scope``."""
    project = project_dir if project_dir is not None else Path.cwd()
    resolved_state_file = state_file if state_file is not None else default_state_path()
    state = load_profiles_state(resolved_state_file)
    raw_target = resolve_pax_target(
        scope=scope,
        project_dir=project,
        home=home,
        xdg_config_home=xdg_config_home,
    )
    _validate_target_path(raw_target, scope=scope, project_dir=project)
    target_key = str(raw_target.resolve())
    previous = state.targets.get(target_key)
    prior_managed = set(previous.managed_servers) if previous is not None else set()
    return _compute_and_apply(
        profile_name,
        registry=registry,
        scope=scope,
        project_dir=project,
        state_file=resolved_state_file,
        home=home,
        xdg_config_home=xdg_config_home,
        dry_run=dry_run,
        prior_managed=prior_managed,
    )


def sync_active_profile(
    *,
    registry: McpRegistry,
    scope: str = "project",
    project_dir: Path | None = None,
    state_file: Path | None = None,
    home: Path | None = None,
    xdg_config_home: str | Path | None = None,
    dry_run: bool = False,
) -> ActivationResult:
    """Re-apply the profile recorded as active for the resolved target."""
    project = project_dir if project_dir is not None else Path.cwd()
    resolved_state_file = state_file if state_file is not None else default_state_path()
    state = load_profiles_state(resolved_state_file)
    raw_target = resolve_pax_target(
        scope=scope,
        project_dir=project,
        home=home,
        xdg_config_home=xdg_config_home,
    )
    _validate_target_path(raw_target, scope=scope, project_dir=project)
    target_key = str(raw_target.resolve())
    active = state.targets.get(target_key)
    if active is None:
        raise ConfigurationError(
            f"No active MCP profile recorded for {raw_target}; "
            "run 'mahavishnu mcp use <profile>' first.",
            details={"target": target_key},
        )
    return _compute_and_apply(
        active.profile,
        registry=registry,
        scope=scope,
        project_dir=project,
        state_file=resolved_state_file,
        home=home,
        xdg_config_home=xdg_config_home,
        dry_run=dry_run,
        prior_managed=set(active.managed_servers),
    )


__all__ = [
    "PAX_CLIENT",
    "SERVER_NAME_PATTERN",
    "VALID_SCOPES",
    "ActivationResult",
    "ActivePaxProfile",
    "ConfigDiff",
    "EntryChange",
    "FieldChange",
    "PaxConfig",
    "PaxHttpServer",
    "PaxProfilesState",
    "PaxStdioServer",
    "activate_profile",
    "default_state_path",
    "load_pax_config",
    "load_profiles_state",
    "pax_entry_for_server",
    "resolve_pax_target",
    "serialize_pax_config",
    "sync_active_profile",
    "validate_pax_config",
]
