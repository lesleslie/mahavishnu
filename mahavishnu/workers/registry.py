"""Worker type registry with command templates and configurations.

This module defines all available worker types and their configurations,
making it easy to add new worker types without modifying core code.

Capability-driven lookup (added in Task 2.5):

- ``get_worker_entry(worker_type, *, settings=None) -> WorkerEntry`` —
  look up a :class:`mahavishnu.core.config.WorkerEntry` by id; raises
  :class:`MahavishnuError` (code ``RESOURCE_NOT_FOUND``) on miss, never
  ``KeyError``.
- ``list_worker_types(category=None, *, settings=None) -> list[str]`` —
  merged capability-driven + legacy lookup. When ``settings`` is
  supplied the capability-driven registry is used; otherwise the legacy
  ``WORKER_REGISTRY`` dict is consulted (preserving the ``category=``
  filter for back-compat).

Two registries with separate jobs (Phase 3 task 4): the legacy
``WORKER_REGISTRY`` dict is the dispatch source of truth (43 entries,
unconditionally populated, including codes the settings YAML does not
carry); the settings ``worker_registry.entries`` block is capability
metadata and validation. Collapsing them into one source is a larger
project.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from enum import Enum
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from mahavishnu.core.errors import ErrorCode, MahavishnuError
from mahavishnu.workers.pax_launch import (
    PAX_DATABASE_ENV,
    PAX_HOME_ENV,
    PAX_MCP_PLUGIN,
    PAX_POLICY_PLUGIN,
    PAX_REPO_CONTEXT_PLUGIN,
)

if TYPE_CHECKING:
    from mahavishnu.core.config import MahavishnuSettings, WorkerEntry


#: Registry name for the isolated syscall-jail worker.
TERMINAL_SHEPHERD_WORKER_TYPE = "terminal-shepherd"


class AuthKind(Enum):
    """Authentication mechanism required by a worker."""

    NONE = "none"
    API_KEY = "api_key"
    CLI_SUBSCRIPTION = "cli_subscription"
    MCP_CREDENTIAL = "mcp_credential"
    BEARER_TOKEN = "bearer_token"
    OAUTH = "oauth"


class RuntimeKind(Enum):
    """Runtime that hosts a worker process."""

    NONE = "none"
    SHELL = "shell"
    APPLE_CONTAINER = "apple-container"
    E2B = "e2b"


class WorkerCategory(Enum):
    """Categories of workers for organization."""

    AI_ASSISTANT = "ai_assistant"  # AI coding assistants
    SHELL = "shell"  # Shell/REPL environments
    CONTAINER = "container"  # Container-based execution
    REMOTE = "remote"  # Remote execution (SSH)
    APPLICATION = "application"  # Desktop applications via MCP
    GATEWAY = "gateway"  # Remote gateway workers (HTTP/RPC)


@dataclass
class WorkerConfig:
    """Configuration for a worker type.

    Attributes:
        name: Human-readable name
        worker_type: Unique identifier (e.g., "terminal-claude")
        command: Command template to start the worker
        category: Worker category for grouping
        description: What this worker does
        completion_markers: Strings that indicate task completion
        error_markers: Strings that indicate errors
        stream_format: Output format ("json", "text", "line-delimited")
        supports_interactive: Whether worker supports interactive mode
        default_timeout: Default timeout in seconds
        requires_tool: External tool that must be installed
        mcp_server: Optional MCP server name for application workers
        complete_on_valid_json: Stop when the stream yields valid JSON
        required_env: Environment variable names the worker depends on
        required_settings: Mahavishnu settings keys the worker depends on
        auth_kind: Authentication mechanism required to use this worker
        runtime_kind: Runtime that hosts the worker process
        one_shot: Whether the worker runs a single task and exits
        endpoint: Static base URL if the worker is a remote HTTP/RPC service
        permission_mode: The agent's approval/sandbox mode, substituted into
            ``command`` at the ``{permission_mode}`` placeholder. ``None``
            for workers whose CLI has no such flag.
    """

    name: str
    worker_type: str
    command: str
    category: WorkerCategory
    description: str = ""
    completion_markers: list[str] = field(default_factory=list)
    error_markers: list[str] = field(
        default_factory=lambda: ["error:", "Error:", "ERROR:", "Exception:"]
    )
    stream_format: str = "text"
    supports_interactive: bool = True
    default_timeout: int = 300
    requires_tool: str | None = None
    mcp_server: str | None = None
    complete_on_valid_json: bool = False
    required_env: list[str] = field(default_factory=list)
    required_settings: list[str] = field(default_factory=list)
    auth_kind: AuthKind = AuthKind.NONE
    runtime_kind: RuntimeKind = RuntimeKind.NONE
    one_shot: bool = False
    endpoint: str | None = None
    permission_mode: str | None = None


#: Allowed approval/sandbox modes per CLI, keyed by ``requires_tool``.
#:
#: The values are the CLIs' own enumerations, read from their ``--help``
#: output -- they differ per tool and are not interchangeable. Claude Code
#: has no ``default`` mode (it is ``manual``/``dontAsk``); Qwen uses
#: ``--approval-mode`` with a different vocabulary again; Codex uses
#: ``--sandbox`` with ``read-only``/``workspace-write``/``danger-full-access``.
#:
#: An operator-supplied mode is validated against this before it reaches a
#: command line, so a settings value cannot smuggle a flag into the CLI.
PERMISSION_MODES: dict[str, frozenset[str]] = {
    "claude": frozenset({"acceptEdits", "auto", "manual", "dontAsk", "plan"}),
    # Pax's own permission vocabulary (no --permission-mode flag; the
    # worker profile's policy plugin enforces the read-only turn).
    "pydantic-ai-pax": frozenset({"full", "auto", "read-only"}),
    "qwen": frozenset({"plan", "default", "auto-edit", "auto", "yolo"}),
    "codex": frozenset({"read-only", "workspace-write"}),
    "clai": frozenset({"plan", "default", "auto-edit", "auto", "yolo"}),
    "deepagents-cli": frozenset({"plan", "default", "auto-edit", "auto", "yolo"}),
}

#: Claude's ``bypassPermissions`` and Codex's ``danger-full-access`` are
#: deliberately **absent** from the allowlists above.
#:
#: Those two modes exist precisely to remove the enforcement boundary: one
#: skips every permission check, the other removes the sandbox. They are
#: strictly more permissive than any registry default, so letting a single
#: settings line reach them would mean a config file could disable a
#: worker's protections outright.
#:
#: There is deliberately no opt-in flag for them. If a deployment genuinely
#: needs an unrestricted agent, the boundary has to come from outside the
#: agent -- a container, a jail, a disposable VM -- and the way to arrange
#: that is the registry, which is code and gets reviewed. A boolean in a
#: YAML file is not a boundary.

#: Environment variable carrying the prompt for one-shot workers.
#:
#: The prompt is *data*, so it travels as an environment variable and the
#: registry command reads it as ``"$MAHAVISHNU_PROMPT"``. It used to be
#: interpolated into the command string, which is a shell-injection vector:
#: the command reaches tmux as a single string that tmux runs via
#: ``/bin/sh -c``, so a prompt containing ``;`` or ``$(...)`` would execute.
PROMPT_ENV_VAR = "MAHAVISHNU_PROMPT"

#: Environment variable carrying the *path* of the file holding the prompt.
#:
#: The prompt cannot travel in ``PROMPT_ENV_VAR`` directly: the session is
#: launched by passing the environment to ``tmux new-session -e KEY=VALUE``,
#: so tmux reads the value out of its own **argv**. tmux caps that command
#: at roughly 16-24 KB -- measured on this host, 16 KB succeeded and 24 KB
#: failed with "command too long" -- and a prompt that big is entirely
#: ordinary (a task brief plus a couple of file contents). The session then
#: never starts and the dispatch fails with a message that says nothing
#: about the prompt.
#:
#: So the prompt is written to a file and only its *path* rides the argv.
#: The rendered command reads the file back into ``PROMPT_ENV_VAR`` before
#: the CLI starts. The content still never reaches a shell as text: it is
#: captured by command substitution into a variable and expanded quoted.
PROMPT_FILE_ENV_VAR = "MAHAVISHNU_PROMPT_FILE"

#: Environment variable carrying the path of the generated launcher's
#: readiness/fidelity record. The launcher writes ``__MAHAVISHNU_READY__``
#: (byte count + prompt digest) there immediately before it ``exec``s the
#: registry command, so the worker polls a local file at ~25 ms instead of
#: capturing the tmux pane at 1 s.
LAUNCH_READY_ENV_VAR = "MAHAVISHNU_LAUNCH_READY_FILE"

#: Environment variable carrying the path of a worker CLI's structured
#: result file. The ``terminal-pax`` worker policy plugin writes the final
#: text, usage and exit reason there; the worker treats a missing or
#: non-success result as a failure even when the process exited 0.
RESULT_FILE_ENV_VAR = "MAHAVISHNU_RESULT_FILE"


#: Environment variable overriding the per-machine worker overlay path.
LOCAL_WORKERS_ENV_VAR = "MAHAVISHNU_LOCAL_WORKERS"

#: Per-machine worker overlay.
#:
#: The tracked registry below ships in the ``mahavishnu`` source
#: distribution, so it carries the public fleet only. A worker for a
#: private project belongs in this gitignored file instead: the project
#: name then stays on the operator's machine rather than reaching every
#: install.
LOCAL_WORKERS_PATH = Path(
    os.environ.get(LOCAL_WORKERS_ENV_VAR)
    or Path(__file__).resolve().parents[2] / "settings" / "workers.local.yaml"
)


def _worker_config_from_mapping(raw: dict[str, Any]) -> WorkerConfig:
    """Build a :class:`WorkerConfig` from a plain mapping.

    The mapping uses the field names of :class:`WorkerConfig` verbatim, so
    the overlay file reads like the registry it extends. The three enum
    fields take their lowercase value.

    Raises:
        ValueError: If the mapping names a field the registry does not
            have, or a value the registry cannot represent.
    """
    known = {field.name for field in dataclasses.fields(WorkerConfig)}
    unknown = sorted(set(raw) - known)
    if unknown:
        raise ValueError(
            f"unknown worker field(s) {unknown}; expected a subset of {sorted(known)}"
        )
    values = dict(raw)
    values["category"] = WorkerCategory(values["category"])
    values["auth_kind"] = AuthKind(values["auth_kind"])
    values["runtime_kind"] = RuntimeKind(values["runtime_kind"])
    return WorkerConfig(**values)


def _load_local_workers(path: Path = LOCAL_WORKERS_PATH) -> dict[str, WorkerConfig]:
    """Worker entries declared in the per-machine overlay file.

    A missing file is not an error: a machine with no private workers
    simply has no overlay.

    Args:
        path: The overlay file to read.

    Returns:
        The overlay's worker entries, keyed by worker type.

    Raises:
        ValueError: If an entry names a field the registry does not have.
            A malformed overlay fails loudly rather than silently dropping
            a worker the operator asked for.
    """
    if not path.is_file():
        return {}
    data = yaml.safe_load(path.read_text()) or {}
    entries: dict[str, WorkerConfig] = {}
    for raw in data.get("workers") or []:
        config = _worker_config_from_mapping(raw)
        entries[config.worker_type] = config
    return entries


# Worker type registry - all available workers
WORKER_REGISTRY: dict[str, WorkerConfig] = {
    # AI Assistants
    "terminal-claude": WorkerConfig(
        name="Claude Code",
        worker_type="terminal-claude",
        # One-shot: the prompt rides the command line
        # and the shell prints the completion marker when the CLI exits.
        #
        # ``-p`` (print mode) is what makes that true. Without it the
        # CLI starts an INTERACTIVE session (its own help says "starts an
        # interactive session by default, use -p/--print for
        # non-interactive output") and ignores the prompt it was handed
        # on the command line -- it waits for a human to type one. The
        # worker then had to type the prompt into the TUI over tmux
        # keystrokes, which depends on the CLI being ready to read it
        # and on its Enter semantics: both of which the tmux keystroke
        # path got wrong, leaving the prompt sitting unsubmitted in the
        # input buffer until the dispatch timed out. ``-p`` removes the
        # TUI from the contract entirely -- the CLI reads the prompt,
        # runs it, and exits, and the shell prints the marker.
        command=(
            "sh -lc 'claude -p --verbose --output-format stream-json "
            '--permission-mode {permission_mode} "$MAHAVISHNU_PROMPT" '
            '2>>"${MAHAVISHNU_STDERR_PATH:-/dev/null}"; '
            'printf "\\n__MAHAVISHNU_DONE__ rc=%s\\n" "$?"; read -r _\''
        ),
        category=WorkerCategory.AI_ASSISTANT,
        description="Claude Code CLI for complex reasoning and coding",
        completion_markers=["__MAHAVISHNU_DONE__"],
        stream_format="json",
        requires_tool="claude",
        required_env=[],
        auth_kind=AuthKind.CLI_SUBSCRIPTION,
        runtime_kind=RuntimeKind.SHELL,
        one_shot=True,
        endpoint=None,
        permission_mode="acceptEdits",
    ),
    "terminal-pax": WorkerConfig(
        name="Pax",
        worker_type="terminal-pax",
        # repo_context puts the repository's AGENTS.md and the operator's
        # global instruction files in the worker's context; mcp offers the
        # profile's own MCP servers (Session-Buddy) on demand. The policy
        # plugin reads the profile's permission mode and fails a turn that is
        # not read-only.
        command=(
            'set --; case "$MAHAVISHNU_PAX_MODEL" in minimax:*) set -- -x minimax;; esac; '
            f'"$MAHAVISHNU_PAX_EXECUTABLE" --database "$MAHAVISHNU_PAX_DATABASE" '
            f"--minimal -x {PAX_REPO_CONTEXT_PLUGIN} -x {PAX_MCP_PLUGIN} "
            f'-x {PAX_POLICY_PLUGIN} "$@" -m "$MAHAVISHNU_PAX_MODEL" '
            '"-p=$MAHAVISHNU_PROMPT" 2>>"${MAHAVISHNU_STDERR_PATH:-/dev/null}"; '
            'printf "\\n__MAHAVISHNU_DONE__ rc=%s\\n" "$?"; read -r _'
        ),
        category=WorkerCategory.AI_ASSISTANT,
        description="Pax one-shot CLI with an explicitly selected model",
        completion_markers=["__MAHAVISHNU_DONE__"],
        stream_format="text",
        requires_tool="pydantic-ai-pax",
        required_env=[PAX_HOME_ENV, PAX_DATABASE_ENV],
        auth_kind=AuthKind.CLI_SUBSCRIPTION,
        runtime_kind=RuntimeKind.SHELL,
        one_shot=True,
    ),
    "terminal-crow": WorkerConfig(
        name="crow-cli ACP",
        worker_type="terminal-crow",
        # HTTP-ACP worker — no shell command. The agent is a separate
        # process speaking the Agent Client Protocol; the worker class
        # (mahavishnu/workers/acp_backend.py) owns the launch, the
        # session, and the prompt/response cycle.
        command="",
        category=WorkerCategory.AI_ASSISTANT,
        description=(
            "crow-cli ACP agent — autonomous multi-step reasoning. "
            "For PTY pass-through use GenericShellWorker with CrowTerminalAdapter."
        ),
        completion_markers=[],
        complete_on_valid_json=True,  # ACP protocol returns structured JSON responses
        default_timeout=300,
        # The executable is ``crow-cli``; there is no binary called
        # ``crow``. The row checked for one, so every availability probe
        # reported the worker as unconfigured and the factory's "tool not
        # on PATH" error named a tool the operator does not have.
        # Repaired 2026-12-16 — see
        # docs/decisions/2026-12-14-pax-only-worker-surfaces.md.
        requires_tool="crow-cli",
        required_env=[],
        auth_kind=AuthKind.MCP_CREDENTIAL,
        runtime_kind=RuntimeKind.NONE,
        one_shot=False,
        endpoint=None,
    ),
    # Phase 4 (v2 plan): OS-level syscall-jail backend. Requires the
    # optional ``shepherd-ai`` package (PEP 735 ``shepherd`` group).
    # Macros: Seatbelt on macOS, Landlock on Linux (privileged container),
    # copy / FUSE advisory fallback elsewhere. ``ShepherdBackendWorker``
    # is fail-closed — host that cannot enforce ``placement="jail"``
    # raises :class:`ShepherdJailUnavailable` instead of silently
    # falling back to a less-secure runtime.
    "terminal-shepherd": WorkerConfig(
        name="Terminal Shepherd OS-jail",
        worker_type=TERMINAL_SHEPHERD_WORKER_TYPE,
        command="",  # Handled by ShepherdBackendWorker
        category=WorkerCategory.CONTAINER,
        description=(
            "Shepherd OS-level syscall jail (Seatbelt on macOS, Landlock on "
            "Linux). Bodyless task signatures, settle operations via the "
            "substrate's WorkspaceRun.changeset(). Fail-closed."
        ),
        supports_interactive=False,
        required_env=[],
        auth_kind=AuthKind.NONE,
        runtime_kind=RuntimeKind.NONE,
        one_shot=True,
        endpoint=None,
    ),
}


# The per-machine overlay is merged in here. An overlay worker replaces a tracked
# entry of the same type, so an operator can also adjust a public worker on their
# own machine.
WORKER_REGISTRY.update(_load_local_workers())


def get_worker_config(worker_type: str) -> WorkerConfig | None:
    """Get configuration for a worker type.

    Args:
        worker_type: Worker type identifier

    Returns:
        WorkerConfig or None if not found
    """
    return WORKER_REGISTRY.get(worker_type)


def resolve_worker_type(
    worker_type: str,
    task_type: str | None = None,
    prompt: str = "",
) -> str:
    """Pure intent-routing helper.

    Returns the worker type unchanged. Historical env-var inference that
    swapped terminal-* workers into a gateway is removed; callers pick
    the worker type explicitly.
    """
    return worker_type


#: Worker types the ACP worker factory builds.
#:
#: ``terminal-crow`` is an HTTP-ACP worker: it carries no shell command
#: because the agent is a separate process speaking the Agent Client
#: Protocol. :class:`~mahavishnu.workers.acp_backend.AcpWorker` owns the
#: launch, the session, and the prompt/response cycle.
#:
#: It is deliberately not in :func:`pool_capable_worker_types`: the pool
#: layer routes the SHELL-runtime rows and ``terminal-shepherd``, and an ACP agent
#: is neither. It is also host-privileged -- the agent runs with the
#: operator's credentials and no approval gate -- so the CLI's
#: ``--allow-host-agent`` gate covers it.
ACP_WORKER_TYPES: frozenset[str] = frozenset({"terminal-crow"})


def pool_capable_worker_types() -> frozenset[str]:
    """Worker types that can back a Mahavishnu pool.

    Derived from the registry so it cannot drift from what the worker
    factory can actually construct — the CLI's spawn allowlist and the
    MCP ``pool_spawn`` tool both read this instead of carrying their own
    hand-maintained list.

    The two groups:

    - every ``RuntimeKind.SHELL`` entry routes to ``ShellWorker``
      (``workers/shell_backend.py``), which is the prompt-carrying
      substrate. After the row review of 2026-12-15 that is
      ``terminal-claude`` and ``terminal-pax`` (opt-in; Task 17).
    - ``terminal-shepherd`` is the surviving isolated worker
      (``workers/shepherd_backend.py``) per the 2026-09-24 decision.

    ``terminal-crow`` is an ACP worker with no shell command. The worker
    factory builds it (``mahavishnu/workers/acp_backend.py``), but the
    pool layer routes the SHELL-runtime rows and ``terminal-shepherd``, so
    Crow stays outside the pool allowlist.

    """
    # Implements: REQ-WORKERTYPE-002
    shell_types = frozenset(
        worker_type
        for worker_type, config in WORKER_REGISTRY.items()
        if config.runtime_kind is RuntimeKind.SHELL
    )
    return shell_types | {TERMINAL_SHEPHERD_WORKER_TYPE}


def list_worker_types(
    category: WorkerCategory | None = None,
    *,
    settings: MahavishnuSettings | None = None,
) -> list[str]:
    """List available worker types, optionally filtered by category.

    The capability-driven lookup (added in Task 2.5) is selected when
    ``settings`` is supplied — the function then enumerates
    ``settings.worker_registry.entries``. Otherwise it falls back to the
    legacy ``WORKER_REGISTRY`` dict so existing callers keep working.

    The ``category`` kwarg is honored on the legacy path only, since the
    capability-driven ``WorkerEntry`` model does not carry a category
    field. Unknown categories simply yield an empty list rather than
    raising, which preserves the documented contract.

    Args:
        category: Optional category filter (legacy ``WORKER_REGISTRY`` path).
        settings: Optional :class:`MahavishnuSettings` instance. When
            supplied, the capability-driven registry is used and
            ``category`` is ignored.

    Returns:
        List of worker type identifiers (empty when nothing matches).
    """
    if settings is None:
        # Legacy path: WORKER_REGISTRY dict supports the ``category`` filter.
        if category is None:
            return list(WORKER_REGISTRY.keys())
        return [wt for wt, cfg in WORKER_REGISTRY.items() if cfg.category == category]
    # Capability-driven path: enumerate WorkerEntry.worker_type strings.
    return [entry.worker_type for entry in settings.worker_registry.entries]


# wired: re-exported in mahavishnu/workers/__init__.py (line 46) and listed in
# __all__ (line 86). Tests at tests/unit/test_workers_registry.py and
# tests/unit/test_command_palette.py reference the public name.
def get_workers_by_category() -> dict[WorkerCategory, list[WorkerConfig]]:
    """Get all workers grouped by category.

    Returns:
        Dictionary mapping categories to worker configs
    """
    result: dict[WorkerCategory, list[WorkerConfig]] = {
        cat: [] for cat in WorkerCategory
    }
    for cfg in WORKER_REGISTRY.values():
        result[cfg.category].append(cfg)
    return result


# wired: re-exported in mahavishnu/workers/__init__.py (line 49) and listed in
# __all__ (line 91). Kept as compatibility wrapper per
# docs/specs/2026-07-21-worker-readiness-design.md:298.
def validate_worker_dependencies() -> dict[str, bool]:
    """Check if required tools for workers are installed.

    Returns:
        Dictionary mapping worker types to availability status
    """
    import shutil

    results = {}
    for worker_type, config in WORKER_REGISTRY.items():
        if config.requires_tool:
            results[worker_type] = shutil.which(config.requires_tool) is not None
        else:
            results[worker_type] = True  # No external dependency
    return results


__all__ = [
    "ACP_WORKER_TYPES",
    "TERMINAL_SHEPHERD_WORKER_TYPE",
    "WORKER_REGISTRY",
    "AuthKind",
    "RuntimeKind",
    "WorkerCategory",
    "WorkerConfig",
    "get_worker_config",
    "get_worker_entry",
    "get_workers_by_category",
    "list_worker_types",
    "validate_worker_dependencies",
]


def get_worker_entry(
    worker_type: str,
    *,
    settings: MahavishnuSettings | None = None,
) -> WorkerEntry:
    """Look up a :class:`WorkerEntry` by its ``worker_type`` identifier.

    The lookup is capability-driven: it enumerates
    ``settings.worker_registry.entries`` (the Oneiric-loaded registry)
    and returns the first entry whose ``worker_type`` matches. When no
    ``settings`` is supplied a fresh :class:`MahavishnuSettings` is
    constructed so caller-side configuration is preserved.

    Fallback: if the Oneiric registry doesn't carry the requested
    ``worker_type``, we project the legacy :data:`WORKER_REGISTRY`
    into a :class:`WorkerEntry` so the public contract stays uniform
    (built-in rows stay reachable without manual YAML entries).

    Args:
        worker_type: Unique worker-type identifier (e.g.,
            ``"terminal-claude"``).
        settings: Optional :class:`MahavishnuSettings` instance. When
            ``None``, a default-constructed settings object is used.

    Returns:
        The matching :class:`WorkerEntry`.

    Raises:
        MahavishnuError: When no entry exists for ``worker_type``,
            carrying ``ErrorCode.RESOURCE_NOT_FOUND``. ``KeyError`` is
            never raised — short-circuits on the public contract.
    """
    if settings is None:
        from mahavishnu.core.config import MahavishnuSettings as _Settings

        settings = _Settings()
    canonical = worker_type
    for entry in settings.worker_registry.entries:
        if entry.worker_type == canonical:
            return entry
    # Fallback: project the legacy in-code registry into a WorkerEntry so
    # capability-driven lookups find every worker registered in code, not
    # just those redeclared in settings/mahavishnu.yaml.
    legacy = WORKER_REGISTRY.get(canonical)
    if legacy is not None:
        return _legacy_config_to_entry(legacy)
    raise MahavishnuError(
        f"worker_type {worker_type!r} not found in registry",
        ErrorCode.RESOURCE_NOT_FOUND,
    )


def _command_argv_from_legacy(command: str) -> list[str]:
    """Project a legacy command string into the YAML ``command_argv`` shape.

    The settings YAML spells shell commands as ``["sh", "-lc", "<script>"]``;
    the legacy registry stores some commands as an already-wrapped
    ``sh -lc '<script>'`` string. Unwrap that form so both registries
    agree on a three-element argv.
    """
    if not command:
        return []
    prefix = "sh -lc '"
    if command.startswith(prefix) and command.endswith("'"):
        command = command[len(prefix) : -1]
    return ["sh", "-lc", command]


def _legacy_config_to_entry(cfg: WorkerConfig) -> WorkerEntry:
    """Project a legacy :class:`WorkerConfig` into a :class:`WorkerEntry`.

    Used only by :func:`get_worker_entry`'s fallback path. Only the
    fields :class:`WorkerEntry` knows about are populated; extra metadata
    on the legacy config (e.g. ``mcp_server``, ``complete_on_valid_json``,
    ``endpoint``) is intentionally dropped because the unified schema
    doesn't carry it.
    """
    from mahavishnu.core.config import WorkerEntry as _Entry

    return _Entry(
        worker_type=cfg.worker_type,
        name=cfg.name,
        description=cfg.description,
        command_argv=_command_argv_from_legacy(cfg.command),
        completion_markers=list(cfg.completion_markers),
        requires_tool=cfg.requires_tool,
        required_env=list(cfg.required_env),
        auth_kind=cfg.auth_kind.value,
        runtime_kind=cfg.runtime_kind.value,
        one_shot=cfg.one_shot,
        default_timeout=cfg.default_timeout,
    )
