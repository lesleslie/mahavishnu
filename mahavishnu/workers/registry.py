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

if TYPE_CHECKING:
    from mahavishnu.core.config import MahavishnuSettings, WorkerEntry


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
        worker_type: Unique identifier (e.g., "terminal-shell")
        command: Command template to start the worker
        category: Worker category for grouping
        description: What this worker does
        completion_markers: Strings that indicate task completion
        error_markers: Strings that indicate errors
        stream_format: Output format ("json", "text", "line-delimited")
        supports_interactive: Whether worker supports interactive mode
        default_timeout: Default timeout in seconds
        env_vars: Environment variables to set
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
    env_vars: dict[str, str] = field(default_factory=dict)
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
    "terminal-qwen": WorkerConfig(
        name="Qwen AI",
        worker_type="terminal-qwen",
        # One-shot: the prompt goes out on the command line, and the shell
        # prints the completion marker when the CLI exits. Typing the
        # prompt into the interactive TUI instead would depend on the CLI
        # being ready to read it and on its Enter semantics -- both of
        # which the tmux keystroke path got wrong.
        command=(
            "sh -lc 'qwen -o stream-json --approval-mode {permission_mode} "
            '"$MAHAVISHNU_PROMPT" 2>>"${MAHAVISHNU_STDERR_PATH:-/dev/null}"; printf "\\n__MAHAVISHNU_DONE__ rc=%s\\n" "$?"; read -r _\''
        ),
        category=WorkerCategory.AI_ASSISTANT,
        description="Fast local AI coding assistant with Qwen model",
        completion_markers=["__MAHAVISHNU_DONE__"],
        stream_format="json",
        requires_tool="qwen",
        required_env=[],
        auth_kind=AuthKind.CLI_SUBSCRIPTION,
        runtime_kind=RuntimeKind.SHELL,
        one_shot=True,
        endpoint=None,
        permission_mode="yolo",
    ),
    "terminal-claude": WorkerConfig(
        name="Claude Code",
        worker_type="terminal-claude",
        # One-shot, like terminal-qwen: the prompt rides the command line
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
        command=(
            'set --; case "$MAHAVISHNU_PAX_MODEL" in minimax:*) set -- -x minimax;; esac; '
            '"$MAHAVISHNU_PAX_EXECUTABLE" --database "$MAHAVISHNU_PAX_DATABASE" '
            '--minimal -x mahavishnu_worker_policy "$@" -m "$MAHAVISHNU_PAX_MODEL" '
            '"-p=$MAHAVISHNU_PROMPT" 2>>"${MAHAVISHNU_STDERR_PATH:-/dev/null}"; '
            'printf "\\n__MAHAVISHNU_DONE__ rc=%s\\n" "$?"; read -r _'
        ),
        category=WorkerCategory.AI_ASSISTANT,
        description="Pax one-shot CLI with an explicitly selected model",
        completion_markers=["__MAHAVISHNU_DONE__"],
        stream_format="text",
        requires_tool="pydantic-ai-pax",
        auth_kind=AuthKind.CLI_SUBSCRIPTION,
        runtime_kind=RuntimeKind.SHELL,
        one_shot=True,
    ),
    "terminal-codex": WorkerConfig(
        name="Codex CLI",
        worker_type="terminal-codex",
        command=(
            "sh -lc 'codex exec --json --sandbox {permission_mode} "
            '"$MAHAVISHNU_PROMPT" 2>>"${MAHAVISHNU_STDERR_PATH:-/dev/null}"; printf "\\n__MAHAVISHNU_DONE__ rc=%s\\n" "$?"; read -r _\''
        ),
        category=WorkerCategory.AI_ASSISTANT,
        description="Codex CLI one-shot execution with marker-based completion",
        completion_markers=["__MAHAVISHNU_DONE__"],
        stream_format="text",
        requires_tool="codex",
        required_env=[],
        auth_kind=AuthKind.CLI_SUBSCRIPTION,
        runtime_kind=RuntimeKind.SHELL,
        one_shot=True,
        endpoint=None,
        permission_mode="workspace-write",
    ),
    "terminal-deepagents": WorkerConfig(
        name="DeepAgents CLI",
        worker_type="terminal-deepagents",
        command=(
            'sh -lc \'deepagents-cli --non-interactive "$MAHAVISHNU_PROMPT" '
            '--quiet --no-stream 2>>"${MAHAVISHNU_STDERR_PATH:-/dev/null}"; printf "\\n__MAHAVISHNU_DONE__ rc=%s\\n" "$?"; read -r _\''
        ),
        category=WorkerCategory.AI_ASSISTANT,
        description="DeepAgents CLI one-shot execution with marker-based completion",
        completion_markers=["__MAHAVISHNU_DONE__"],
        stream_format="text",
        requires_tool="deepagents-cli",
        required_env=[],
        auth_kind=AuthKind.CLI_SUBSCRIPTION,
        runtime_kind=RuntimeKind.SHELL,
        one_shot=True,
        endpoint=None,
    ),
    "terminal-clai": WorkerConfig(
        name="CLAI",
        worker_type="terminal-clai",
        command=(
            'sh -lc \'clai --no-stream "$MAHAVISHNU_PROMPT" '
            '2>>"${MAHAVISHNU_STDERR_PATH:-/dev/null}"; '
            'printf "\\n__MAHAVISHNU_DONE__ rc=%s\\n" "$?"; read -r _\''
        ),
        category=WorkerCategory.AI_ASSISTANT,
        description="CLAI one-shot execution with marker-based completion",
        completion_markers=["__MAHAVISHNU_DONE__"],
        stream_format="text",
        requires_tool="clai",
        required_env=[],
        auth_kind=AuthKind.CLI_SUBSCRIPTION,
        runtime_kind=RuntimeKind.SHELL,
        one_shot=True,
        endpoint=None,
    ),
    "terminal-crow": WorkerConfig(
        name="crow-cli ACP",
        worker_type="terminal-crow",
        command="",  # HTTP-ACP worker — no shell command
        category=WorkerCategory.AI_ASSISTANT,
        description=(
            "crow-cli ACP agent — autonomous multi-step reasoning. "
            "For PTY pass-through use GenericShellWorker with CrowTerminalAdapter."
        ),
        completion_markers=[],
        complete_on_valid_json=True,  # ACP protocol returns structured JSON responses
        default_timeout=300,
        requires_tool="crow",
        required_env=[],
        auth_kind=AuthKind.MCP_CREDENTIAL,
        runtime_kind=RuntimeKind.NONE,
        one_shot=False,
        endpoint=None,
    ),
    "gateway-openclaw": WorkerConfig(
        name="OpenClaw Gateway",
        worker_type="gateway-openclaw",
        command="",  # Handled by OpenClawGatewayWorker
        category=WorkerCategory.GATEWAY,
        description="OpenClaw gateway worker via HTTP JSON-RPC",
        supports_interactive=False,
        default_timeout=300,
        required_env=["OPENCLAW_GATEWAY_URL"],
        auth_kind=AuthKind.BEARER_TOKEN,
        runtime_kind=RuntimeKind.NONE,
        one_shot=True,
        endpoint=None,  # read from env (OPENCLAW_GATEWAY_URL) at runtime
    ),
    # Shell/REPL Environments
    "terminal-shell": WorkerConfig(
        name="Bash Shell",
        worker_type="terminal-shell",
        command="bash --noediting",
        category=WorkerCategory.SHELL,
        description="Basic bash shell for general command execution",
        completion_markers=["$"],  # Prompt indicates ready
        stream_format="text",
        requires_tool="bash",
        default_timeout=60,
        required_env=[],
        auth_kind=AuthKind.NONE,
        runtime_kind=RuntimeKind.SHELL,
        one_shot=False,
        endpoint=None,
    ),
    "terminal-python": WorkerConfig(
        name="Python REPL",
        worker_type="terminal-python",
        command="python3 -iq",
        category=WorkerCategory.SHELL,
        description="Python REPL for data processing and scripting",
        completion_markers=[">>>", "..."],
        stream_format="text",
        requires_tool="python3",
        required_env=[],
        auth_kind=AuthKind.NONE,
        runtime_kind=RuntimeKind.SHELL,
        one_shot=False,
        endpoint=None,
    ),
    "terminal-ipython": WorkerConfig(
        name="IPython",
        worker_type="terminal-ipython",
        command="ipython --no-banner",
        category=WorkerCategory.SHELL,
        description="Enhanced Python REPL with rich features",
        completion_markers=["In [", "Out ["],
        stream_format="text",
        requires_tool="ipython",
        required_env=[],
        auth_kind=AuthKind.NONE,
        runtime_kind=RuntimeKind.SHELL,
        one_shot=False,
        endpoint=None,
    ),
    "terminal-node": WorkerConfig(
        name="Node.js REPL",
        worker_type="terminal-node",
        command="node -i",
        category=WorkerCategory.SHELL,
        description="Node.js REPL for JavaScript/TypeScript tasks",
        completion_markers=[">"],
        stream_format="text",
        requires_tool="node",
        required_env=[],
        auth_kind=AuthKind.NONE,
        runtime_kind=RuntimeKind.SHELL,
        one_shot=False,
        endpoint=None,
    ),
    # Remote Execution
    "terminal-ssh": WorkerConfig(
        name="SSH Remote",
        worker_type="terminal-ssh",
        command="ssh {host}",  # Requires host parameter
        category=WorkerCategory.REMOTE,
        description="SSH connection for remote command execution",
        completion_markers=["$", "#", "%"],
        stream_format="text",
        requires_tool="ssh",
        default_timeout=600,
        required_env=[],
        required_settings=["workers.remote.hosts"],
        auth_kind=AuthKind.BEARER_TOKEN,
        runtime_kind=RuntimeKind.SHELL,
        one_shot=False,
        endpoint=None,
    ),
    # Database Workers
    "terminal-mysql": WorkerConfig(
        name="MySQL CLI",
        worker_type="terminal-mysql",
        command="mysql -u {user} -p{password} -h {host} {database}",
        category=WorkerCategory.SHELL,
        description="MySQL database CLI for SQL operations",
        completion_markers=["mysql>", "->"],
        stream_format="text",
        requires_tool="mysql",
        default_timeout=300,
        required_env=["MYSQL_PASSWORD"],
        auth_kind=AuthKind.BEARER_TOKEN,
        runtime_kind=RuntimeKind.SHELL,
        one_shot=False,
        endpoint=None,
    ),
    "terminal-psql": WorkerConfig(
        name="PostgreSQL CLI",
        worker_type="terminal-psql",
        command="psql -U {user} -h {host} -d {database}",
        category=WorkerCategory.SHELL,
        description="PostgreSQL database CLI for SQL operations",
        completion_markers=["=>", "->"],
        stream_format="text",
        requires_tool="psql",
        default_timeout=300,
        required_env=["PGPASSWORD"],
        auth_kind=AuthKind.BEARER_TOKEN,
        runtime_kind=RuntimeKind.SHELL,
        one_shot=False,
        endpoint=None,
    ),
    "terminal-turso": WorkerConfig(
        name="Turso CLI",
        worker_type="terminal-turso",
        command="turso db shell {database}",
        category=WorkerCategory.SHELL,
        description="Turso/libSQL database CLI for edge database operations",
        completion_markers=["turso> ", "...>"],
        stream_format="text",
        requires_tool="turso",
        default_timeout=300,
        required_env=["TURSO_AUTH_TOKEN"],
        auth_kind=AuthKind.BEARER_TOKEN,
        runtime_kind=RuntimeKind.SHELL,
        one_shot=False,
        endpoint=None,
    ),
    "terminal-redis": WorkerConfig(
        name="Redis CLI",
        worker_type="terminal-redis",
        command="redis-cli -h {host} -p {port}",
        category=WorkerCategory.SHELL,
        description="Redis CLI for cache and data structure operations",
        completion_markers=[">"],
        stream_format="text",
        requires_tool="redis-cli",
        default_timeout=120,
        required_env=[],
        auth_kind=AuthKind.BEARER_TOKEN,
        runtime_kind=RuntimeKind.SHELL,
        one_shot=False,
        endpoint=None,
    ),
    # WebAssembly Workers
    "terminal-wasmtime": WorkerConfig(
        name="Wasmtime Runtime",
        worker_type="terminal-wasmtime",
        command="wasmtime",
        category=WorkerCategory.SHELL,
        description="WebAssembly runtime using Wasmtime",
        completion_markers=[">", "$"],
        stream_format="text",
        requires_tool="wasmtime",
        required_env=[],
        auth_kind=AuthKind.NONE,
        runtime_kind=RuntimeKind.SHELL,
        one_shot=False,
        endpoint=None,
    ),
    "terminal-wasmer": WorkerConfig(
        name="Wasmer Runtime",
        worker_type="terminal-wasmer",
        command="wasmer",
        category=WorkerCategory.SHELL,
        description="WebAssembly runtime using Wasmer",
        completion_markers=[">", "$"],
        stream_format="text",
        requires_tool="wasmer",
        required_env=[],
        auth_kind=AuthKind.NONE,
        runtime_kind=RuntimeKind.SHELL,
        one_shot=False,
        endpoint=None,
    ),
    # Isolated execution (auto-tiered microVMs; Docker/Podman removed 2026-07)
    "container": WorkerConfig(
        name="Isolated Executor (legacy alias)",
        worker_type="container",
        command="",  # Handled by WorkerManager._create_isolated_worker
        category=WorkerCategory.CONTAINER,
        description="Legacy alias for container-executor (auto-tiered microVM isolation)",
        supports_interactive=False,
        required_env=[],
        auth_kind=AuthKind.NONE,
        runtime_kind=RuntimeKind.NONE,
        one_shot=True,
        endpoint=None,
    ),
    "container-executor": WorkerConfig(
        name="Isolated Executor (auto-tier)",
        worker_type="container-executor",
        command="",  # Handled by WorkerManager._create_isolated_worker
        category=WorkerCategory.CONTAINER,
        description="Auto-tiered microVM isolation: Apple container locally, E2B sandbox fallback",
        supports_interactive=False,
        required_env=[],
        auth_kind=AuthKind.NONE,
        # Tier resolved at worker creation time, not statically known here
        runtime_kind=RuntimeKind.NONE,
        one_shot=True,
        endpoint=None,
    ),
    "apple-container": WorkerConfig(
        name="Apple Container (microVM)",
        worker_type="apple-container",
        command="",  # Handled by AppleContainerWorker
        category=WorkerCategory.CONTAINER,
        description="Apple `container` microVM per task (Apple silicon; E2B fallback otherwise)",
        supports_interactive=False,
        requires_tool="container",
        required_env=[],
        auth_kind=AuthKind.NONE,
        runtime_kind=RuntimeKind.APPLE_CONTAINER,
        one_shot=True,
        endpoint=None,
    ),
    "e2b-sandbox": WorkerConfig(
        name="E2B Cloud Sandbox",
        worker_type="e2b-sandbox",
        command="",  # Handled by E2BSandboxWorker
        category=WorkerCategory.CONTAINER,
        description="E2B Firecracker cloud sandbox for isolated execution",
        supports_interactive=False,
        required_env=["E2B_API_KEY"],
        auth_kind=AuthKind.NONE,
        runtime_kind=RuntimeKind.E2B,
        one_shot=True,
        endpoint=None,
    ),
    # Phase 4 (v2 plan): OS-level syscall-jail backend. Requires the
    # optional ``shepherd-ai`` package (PEP 735 ``shepherd`` group).
    # Macros: Seatbelt on macOS, Landlock on Linux (privileged container),
    # copy / FUSE advisory fallback elsewhere. ``ShepherdBackendWorker``
    # is fail-closed — host that cannot enforce ``placement="jail"``
    # raises :class:`ShepherdJailUnavailable` instead of silently
    # falling back to a less-secure runtime.
    "shepherd": WorkerConfig(
        name="Shepherd OS-jail",
        worker_type="shepherd",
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
    # Application Workers (via MCP)
    "application-gimp": WorkerConfig(
        name="GIMP Image Editor",
        worker_type="application-gimp",
        command="",  # Handled via MCP
        category=WorkerCategory.APPLICATION,
        description="GIMP image editing via MCP server",
        mcp_server="gimp-mcp",
        supports_interactive=False,
        required_env=[],
        auth_kind=AuthKind.MCP_CREDENTIAL,
        runtime_kind=RuntimeKind.NONE,
        one_shot=False,
        endpoint=None,
    ),
    "application-inkscape": WorkerConfig(
        name="Inkscape Vector Graphics",
        worker_type="application-inkscape",
        command="inkscape --shell",  # Interactive shell mode
        category=WorkerCategory.APPLICATION,
        description="Inkscape SVG editor with shell mode for automation",
        completion_markers=[">"],
        stream_format="text",
        requires_tool="inkscape",
        required_env=[],
        auth_kind=AuthKind.NONE,
        runtime_kind=RuntimeKind.SHELL,
        one_shot=False,
        endpoint=None,
    ),
    "application-blender": WorkerConfig(
        name="Blender 3D",
        worker_type="application-blender",
        command="",  # Handled via MCP
        category=WorkerCategory.APPLICATION,
        description="Blender 3D modeling and rendering via MCP server",
        mcp_server="blender-mcp",
        supports_interactive=False,
        required_env=[],
        auth_kind=AuthKind.MCP_CREDENTIAL,
        runtime_kind=RuntimeKind.NONE,
        one_shot=False,
        endpoint=None,
    ),
    "application-vscode": WorkerConfig(
        name="VS Code",
        worker_type="application-vscode",
        command="",  # Handled via MCP
        category=WorkerCategory.APPLICATION,
        description="VS Code IDE automation via MCP server",
        mcp_server="vscode-mcp",
        supports_interactive=False,
        required_env=[],
        auth_kind=AuthKind.MCP_CREDENTIAL,
        runtime_kind=RuntimeKind.NONE,
        one_shot=False,
        endpoint=None,
    ),
    "application-penpot": WorkerConfig(
        name="Penpot Design",
        worker_type="application-penpot",
        command="",  # Handled via MCP
        category=WorkerCategory.APPLICATION,
        description="Penpot design and prototyping via MCP server",
        mcp_server="penpot",
        supports_interactive=False,
        required_env=[],
        auth_kind=AuthKind.MCP_CREDENTIAL,
        runtime_kind=RuntimeKind.NONE,
        one_shot=False,
        endpoint=None,
    ),
    "application-grafana": WorkerConfig(
        name="Grafana",
        worker_type="application-grafana",
        command="",  # Handled via MCP
        category=WorkerCategory.APPLICATION,
        description="Grafana dashboards and monitoring via MCP server",
        mcp_server="grafana",
        supports_interactive=False,
        required_env=[],
        auth_kind=AuthKind.MCP_CREDENTIAL,
        runtime_kind=RuntimeKind.NONE,
        one_shot=False,
        endpoint=None,
    ),
    # New MCP Server Workers
    "application-porkbun-dns": WorkerConfig(
        name="Porkbun DNS",
        worker_type="application-porkbun-dns",
        command="",  # Handled via MCP
        category=WorkerCategory.APPLICATION,
        description="Porkbun DNS record management via MCP server",
        mcp_server="porkbun-dns-mcp",
        supports_interactive=False,
        required_env=[],
        auth_kind=AuthKind.MCP_CREDENTIAL,
        runtime_kind=RuntimeKind.NONE,
        one_shot=False,
        endpoint=None,
    ),
    "application-porkbun-domain": WorkerConfig(
        name="Porkbun Domain",
        worker_type="application-porkbun-domain",
        command="",  # Handled via MCP
        category=WorkerCategory.APPLICATION,
        description="Porkbun domain management via MCP server",
        mcp_server="porkbun-domain-mcp",
        supports_interactive=False,
        required_env=[],
        auth_kind=AuthKind.MCP_CREDENTIAL,
        runtime_kind=RuntimeKind.NONE,
        one_shot=False,
        endpoint=None,
    ),
    "application-synxis-crs": WorkerConfig(
        name="SynXis CRS",
        worker_type="application-synxis-crs",
        command="",  # Handled via MCP
        category=WorkerCategory.APPLICATION,
        description="SynXis Central Reservation System via MCP server",
        mcp_server="synxis-crs-mcp",
        supports_interactive=False,
        required_env=[],
        auth_kind=AuthKind.MCP_CREDENTIAL,
        runtime_kind=RuntimeKind.NONE,
        one_shot=False,
        endpoint=None,
    ),
    "application-synxis-pms": WorkerConfig(
        name="SynXis PMS",
        worker_type="application-synxis-pms",
        command="",  # Handled via MCP
        category=WorkerCategory.APPLICATION,
        description="SynXis Property Management System via MCP server",
        mcp_server="synxis-pms-mcp",
        supports_interactive=False,
        required_env=[],
        auth_kind=AuthKind.MCP_CREDENTIAL,
        runtime_kind=RuntimeKind.NONE,
        one_shot=False,
        endpoint=None,
    ),
    "application-graphics": WorkerConfig(
        name="Graphics",
        worker_type="application-graphics",
        command="",  # Handled via MCP
        category=WorkerCategory.APPLICATION,
        description="Image manipulation via Pillow/pilkit MCP server",
        mcp_server="graphics-mcp",
        supports_interactive=False,
        required_env=[],
        auth_kind=AuthKind.MCP_CREDENTIAL,
        runtime_kind=RuntimeKind.NONE,
        one_shot=False,
        endpoint=None,
    ),
    "application-neo4j": WorkerConfig(
        name="Neo4j Graph",
        worker_type="application-neo4j",
        command="",  # Handled via MCP
        category=WorkerCategory.APPLICATION,
        description="Neo4j graph database via MCP server",
        mcp_server="neo4j-mcp",
        supports_interactive=False,
        required_env=[],
        auth_kind=AuthKind.MCP_CREDENTIAL,
        runtime_kind=RuntimeKind.NONE,
        one_shot=False,
        endpoint=None,
    ),
    # IDE Workers (via MCP)
    "application-pycharm": WorkerConfig(
        name="PyCharm IDE",
        worker_type="application-pycharm",
        command="",  # Handled via MCP
        category=WorkerCategory.APPLICATION,
        description="PyCharm IDE automation via JetBrains MCP server",
        mcp_server="jetbrains",
        supports_interactive=False,
        default_timeout=60,
        required_env=[],
        auth_kind=AuthKind.MCP_CREDENTIAL,
        runtime_kind=RuntimeKind.NONE,
        one_shot=False,
        endpoint=None,
    ),
    # DevOps/Infrastructure Workers
    "terminal-sqlite": WorkerConfig(
        name="SQLite CLI",
        worker_type="terminal-sqlite",
        command="sqlite3 {database}",
        category=WorkerCategory.SHELL,
        description="SQLite database CLI for local database operations",
        completion_markers=["sqlite>", "...>"],
        stream_format="text",
        requires_tool="sqlite3",
        default_timeout=120,
        required_env=[],
        auth_kind=AuthKind.NONE,
        runtime_kind=RuntimeKind.SHELL,
        one_shot=False,
        endpoint=None,
    ),
    "terminal-mongo": WorkerConfig(
        name="MongoDB Shell",
        worker_type="terminal-mongo",
        command="mongosh --quiet",
        category=WorkerCategory.SHELL,
        description="MongoDB shell for document database operations",
        completion_markers=[">", "test>"],
        stream_format="text",
        requires_tool="mongosh",
        default_timeout=300,
        required_env=[],
        auth_kind=AuthKind.BEARER_TOKEN,
        runtime_kind=RuntimeKind.SHELL,
        one_shot=False,
        endpoint=None,
    ),
    "terminal-kubectl": WorkerConfig(
        name="Kubernetes CLI",
        worker_type="terminal-kubectl",
        command="kubectl",
        category=WorkerCategory.SHELL,
        description="Kubernetes CLI for cluster management",
        completion_markers=["$"],
        stream_format="text",
        requires_tool="kubectl",
        default_timeout=300,
        required_env=[],
        auth_kind=AuthKind.CLI_SUBSCRIPTION,
        runtime_kind=RuntimeKind.SHELL,
        one_shot=False,
        endpoint=None,
    ),
    "terminal-terraform": WorkerConfig(
        name="Terraform CLI",
        worker_type="terminal-terraform",
        command="terraform",
        category=WorkerCategory.SHELL,
        description="Terraform CLI for infrastructure as code",
        completion_markers=["$"],
        stream_format="text",
        requires_tool="terraform",
        default_timeout=600,
        required_env=[],
        auth_kind=AuthKind.CLI_SUBSCRIPTION,
        runtime_kind=RuntimeKind.SHELL,
        one_shot=False,
        endpoint=None,
    ),
    "openhands": WorkerConfig(
        name="OpenHands",
        worker_type="openhands",
        command="",  # GATEWAY worker — HTTP API, no shell command
        category=WorkerCategory.GATEWAY,
        description="OpenHands autonomous dev agent v1.7.0 — REST+WebSocket API",
        completion_markers=[],
        default_timeout=600,
        requires_tool="openhands",
        required_env=["OPENHANDS_API_KEY"],
        auth_kind=AuthKind.API_KEY,
        runtime_kind=RuntimeKind.NONE,
        one_shot=True,
        endpoint=None,  # resolved from settings at runtime
    ),
    "a2a": WorkerConfig(
        name="A2A Gateway",
        worker_type="a2a",
        command="",  # GATEWAY worker — HTTP/SSE API, no shell command
        category=WorkerCategory.GATEWAY,
        description=(
            "Google A2A protocol — routes tasks to external agents by name. "
            "Agent URLs resolved from settings only (SSRF-safe)."
        ),
        requires_tool=None,
        required_env=[],
        auth_kind=AuthKind.API_KEY,
        runtime_kind=RuntimeKind.NONE,
        one_shot=True,
        endpoint=None,  # credential resolved from a2a.agents[*].api_key settings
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
    swapped terminal-* workers into gateway-openclaw is removed; callers
    pick the gateway explicitly when they want it.
    """
    return worker_type


def pool_capable_worker_types() -> frozenset[str]:
    """Worker types that can back a Mahavishnu pool.

    Derived from the registry so it cannot drift from what the worker
    factory can actually construct — the CLI's spawn allowlist and the
    MCP ``pool_spawn`` tool both read this instead of carrying their own
    hand-maintained list.

    The three groups:

    - every ``RuntimeKind.SHELL`` entry routes to ``ShellWorker``
      (``workers/shell_backend.py``), which is the prompt-carrying
      substrate: ``terminal-claude``, ``terminal-qwen``, ``terminal-codex``
      and the rest of the AI-CLI terminals.
    - ``shepherd`` is the surviving isolated worker
      (``workers/shepherd_backend.py``) per the 2026-09-24 decision.
    - ``gateway-openclaw`` is the other supported substrate; it is
      env-gated on ``OPENCLAW_GATEWAY_URL``.

    Everything else in the registry is either a retired backend whose
    module was deleted (``apple-container``, ``e2b-sandbox``,
    ``container-executor``) or an application entry the worker factory
    cannot construct.

    """
    # Implements: REQ-WORKERTYPE-002
    shell_types = frozenset(
        worker_type
        for worker_type, config in WORKER_REGISTRY.items()
        if config.runtime_kind is RuntimeKind.SHELL
    )
    return shell_types | {"shepherd", "gateway-openclaw"}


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
    (legacy ``application-pycharm`` and friends continue to be
    reachable without manual YAML entries).

    Args:
        worker_type: Unique worker-type identifier (e.g.,
            ``"terminal-shell"``).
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
    for entry in settings.worker_registry.entries:
        if entry.worker_type == worker_type:
            return entry
    # Fallback: project the legacy in-code registry into a WorkerEntry so
    # capability-driven lookups find every worker registered in code, not
    # just those redeclared in settings/mahavishnu.yaml.
    legacy = WORKER_REGISTRY.get(worker_type)
    if legacy is not None:
        return _legacy_config_to_entry(legacy)
    raise MahavishnuError(
        f"worker_type {worker_type!r} not found in registry",
        ErrorCode.RESOURCE_NOT_FOUND,
    )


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
        command_argv=[cfg.command] if cfg.command else [],
        completion_markers=list(cfg.completion_markers),
        requires_tool=cfg.requires_tool,
        required_env=list(cfg.required_env),
        auth_kind=cfg.auth_kind.value,
        runtime_kind=cfg.runtime_kind.value,
        one_shot=cfg.one_shot,
        default_timeout=cfg.default_timeout,
    )
