"""Give disk-loaded sub-agents the tools their ``tools:`` frontmatter names.

Pax's stock Coder plugin builds its ``SubAgents`` capability without a
``tool_resolver``, so every agent definition under ``.agents/agents/``,
``.claude/agents/`` or ``~/.agents/agents/`` runs with no tools of its own:
the harness reads ``tools:``/``allowed-tools:`` frontmatter only when a
resolver is present.

This drop-in plugin supplies one. ``SubAgents._disk_toolsets`` is wrapped at
class level so it installs the resolver on any ``SubAgents`` instance that
has none, the first time a definition names tools. A wrapper is needed
rather than a second ``SubAgents(tool_resolver=...)`` capability because
Pax's Coder plugin loads before drop-in plugins — its SubAgents instance
already exists — and ``SubAgents.combine`` refuses two instances that
disagree on ``tool_resolver``. A ``tool_resolver`` set by a caller is left
alone.

``SubAgents`` attaches a resolver's toolsets with ``Agent(toolsets=...)``,
but ``FileSystem`` and ``Shell`` tools emit capability events, which Pydantic
AI accepts only from tools a capability contributes (otherwise the first
``list_files``/``shell`` call ends the sub-agent run with a ``UserError``).
So the harness module's ``Agent`` is bridged too: toolsets it is given are
collected into a ``Capability(toolsets=...)`` in ``capabilities=``, which
stamps the tools with that capability's id.

Accepted frontmatter tool names
-------------------------------
Pax harness names and Claude Code built-ins both map to the default Pax
toolsets (``FileSystem`` read_file / write_file / edit_file / list_files /
grep, and ``Shell`` shell)::

    read_file / Read    -> read_file
    write_file / Write  -> write_file
    edit_file / Edit    -> edit_file
    list_files / Glob   -> list_files
    grep / Grep         -> grep
    shell / Bash        -> shell
    all / *             -> every one of them

``Bash(<command>:*)`` (or ``Bash(<command>)``) passes the first token as a
``Shell(allowed_commands=[...])`` allow-list. ``mcp__<server>__<tool>`` names
resolve to no toolsets without a warning: MCP toolsets are async and
session-scoped, so they cannot be resolved here; use the ``self`` delegate
for a sub-agent that needs them. Any other unknown name returns ``None``,
which the harness skips with a warning.

The FileSystem toolset mirrors the stock harness ``Coder`` composition
(``content_hashes=False``, ``max_read_chars=50_000``, ``max_retries=5``,
``max_image_side=1024``) with the Coder plugin's saved
``unrestricted_filesystem`` setting, defaulting to unrestricted as Pax's
shipped `coder` declaration sets it. Shell mirrors Coder's ``shell`` tool
settings.
"""

from __future__ import annotations

from dataclasses import replace
import re
import sys
from typing import TYPE_CHECKING

from pydantic_ai.capabilities import AgentCapability, Capability
from pydantic_ai_harness import FileSystem, Shell
from pydantic_ai_harness.coder import MAX_IMAGE_SIDE
from pydantic_ai_harness.shell import MAX_FOREGROUND_WAIT
from pydantic_ai_harness.sub_agents import SubAgents
from pydantic_ai_pax.plugins import Plugin

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from pydantic_ai.toolsets import AgentToolset

#: The file tools the harness ``Coder`` registers with ``FileSystem``.
_FILE_TOOLS: tuple[str, ...] = (
    "read_file",
    "write_file",
    "edit_file",
    "list_files",
    "grep",
)

_TOOL_ALIASES: dict[str, str] = {
    "read": "read_file",
    "read_file": "read_file",
    "write": "write_file",
    "write_file": "write_file",
    "edit": "edit_file",
    "edit_file": "edit_file",
    "glob": "list_files",
    "list_files": "list_files",
    "grep": "grep",
    "bash": "shell",
    "shell": "shell",
    "all": "",
    "*": "",
}

_TOOL_NAME_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_-]*)\s*(?:\((.*)\))?\s*$")

#: Prefixes of served MCP tools written in the `.agents/agents` spelling
#: (``mahavishnu_mahavishnu_pool_health``). Like ``mcp__*`` names they resolve
#: to no toolsets without a warning.
_SERVER_PREFIXES: tuple[str, ...] = (
    "mahavishnu_",
    "akosha_",
    "crackerjack_",
    "session_buddy_",
    "oneiric_",
)


def _command_prefix(argument: str) -> tuple[str, ...]:
    """The executable a ``Bash(cmd:*)`` entry allows, if it names one."""
    prefix = argument.split(":", 1)[0].strip()
    token = prefix.split()[0] if prefix else ""
    return (token,) if token and token != "*" else ()


def _file_system_toolset(
    tools: Sequence[str], *, unrestricted: bool
) -> AgentToolset[object]:
    capability = FileSystem[object](
        content_hashes=False,
        max_read_chars=50_000,
        tools=tuple(tools),
        max_retries=5,
        max_image_side=MAX_IMAGE_SIDE,
    )
    if unrestricted:
        capability = replace(capability, root_dir="/", read_only_patterns=[])
    return capability.get_toolset()


def _shell_toolset(*, allowed_commands: Sequence[str] = ()) -> AgentToolset[object]:
    capability = Shell[object](
        allowed_commands=tuple(allowed_commands),
        denied_commands=[],
        default_timeout=MAX_FOREGROUND_WAIT,
        allow_interactive=True,
        tools=("shell",),
    )
    return capability.get_toolset()


def resolve_tool(
    name: str, *, unrestricted: bool = True
) -> Sequence[AgentToolset[object]] | None:
    """Toolsets for one frontmatter tool name, or ``None`` for an unknown name."""
    match = _TOOL_NAME_RE.match(name or "")
    if match is None:
        return None
    base = match.group(1).lower()
    argument = (match.group(2) or "").strip()
    if base.startswith("mcp__") or base.startswith(_SERVER_PREFIXES):
        return ()
    if base not in _TOOL_ALIASES:
        return None
    target = _TOOL_ALIASES[base]
    if target == "shell":
        return [_shell_toolset(allowed_commands=_command_prefix(argument))]
    if not target:
        return [
            _file_system_toolset(_FILE_TOOLS, unrestricted=unrestricted),
            _shell_toolset(),
        ]
    return [_file_system_toolset((target,), unrestricted=unrestricted)]


_ORIGINAL_ATTR = "_pax_agent_tools_original_disk_toolsets"
_ORIGINAL_AGENT_ATTR = "_pax_agent_tools_original_agent"
_CAPABILITY_ID = "pax.agent_tools.disk_toolsets"


def _install_agent_bridge() -> None:
    """Route disk-agent ``toolsets=`` through a capability in the harness module.

    ``SubAgents._build_disk_agent`` passes the resolver's toolsets as
    ``Agent(toolsets=...)``; capability-emitting tools (``FileSystem``,
    ``Shell``) need to come from a capability. Idempotent across reloads.
    """
    module = sys.modules.get(SubAgents.__module__)
    if module is None or not hasattr(module, "Agent"):
        return
    original = getattr(module, _ORIGINAL_AGENT_ATTR, None)
    if original is None:
        original = module.Agent
        setattr(module, _ORIGINAL_AGENT_ATTR, original)

    def Agent(*args, **kwargs):  # noqa: N802 - stands in for the harness module's Agent
        toolsets = kwargs.pop("toolsets", None)
        if toolsets:
            capabilities = list(kwargs.get("capabilities") or ())
            capabilities.append(Capability(toolsets=list(toolsets), id=_CAPABILITY_ID))
            kwargs["capabilities"] = capabilities
        return original(*args, **kwargs)

    module.Agent = Agent


def install(resolver: Callable[[str], Sequence[AgentToolset[object]] | None]) -> None:
    """Wrap ``SubAgents._disk_toolsets`` so an unset resolver gets ``resolver``.

    Also bridges the harness module's ``Agent`` so those toolsets reach the
    agent as a capability. Idempotent across reloads: the unwrapped method
    and Agent are kept and each install wraps them again.
    """
    original = getattr(SubAgents, _ORIGINAL_ATTR, None)
    if original is None:
        original = SubAgents._disk_toolsets
        setattr(SubAgents, _ORIGINAL_ATTR, original)

    def _disk_toolsets(
        self: SubAgents[object],
        name: str,
        tool_names: Sequence[str],
        *,
        authority: str,
    ) -> list[AgentToolset[object]] | None:
        if self.tool_resolver is None and tool_names:
            self.tool_resolver = resolver
        return original(self, name, tool_names, authority=authority)

    SubAgents._disk_toolsets = _disk_toolsets
    _install_agent_bridge()


def _coder_unrestricted(plugin: Plugin) -> bool:
    """The ``coder`` plugin's saved ``unrestricted_filesystem``; True if unreadable."""
    try:
        from pydantic_ai_pax.builtin_plugins.coder import CoderSettings
        from pydantic_ai_pax.plugins import enabled_settings

        plugins = getattr(plugin.host, "plugins", None)
        settings = enabled_settings(plugins, "coder", CoderSettings)
    except ImportError, AttributeError, KeyError, TypeError, ValueError:
        return True
    return True if settings is None else settings.unrestricted_filesystem


class AgentTools(Plugin):
    """Map sub-agent ``tools:`` frontmatter to the default Pax file and shell toolsets."""

    def get_capabilities(self) -> Sequence[AgentCapability[None]]:
        unrestricted = _coder_unrestricted(self)

        def resolver(name: str) -> Sequence[AgentToolset[object]] | None:
            return resolve_tool(name, unrestricted=unrestricted)

        install(resolver)
        return ()
