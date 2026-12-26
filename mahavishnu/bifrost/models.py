"""Per-harness descriptors for the Bifrost client toggles.

req: REQ-BIFROST-025

``scripts/bifrost-toggle-claude-url`` and ``scripts/bifrost-toggle-qwen-url``
were near-duplicates -- the Qwen one's own docstring said it "mirrors" the
Claude one. The only things that actually vary between harnesses are captured
here as data; :mod:`mahavishnu.bifrost.toggles` holds the single state machine.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field as dataclasses_field
from pathlib import Path

from .paths import BIFROST_BACKUP_DIR, DEFAULT_BIFROST_HOST, DEFAULT_BIFROST_PORT

VIRTUAL_KEY_HEADER = "x-bf-vk"

#: Header the gateway's CEL routing rules match on to pin a harness to one
#: provider. Bifrost evaluates routing rules against request headers, and
#: ``ANTHROPIC_CUSTOM_HEADERS`` is how Claude Code sends them.
ROUTE_HEADER = "x-bf-route"

#: Route value that pins Claude Code to the Anthropic-native MiniMax path.
#:
#: The gateway config defines two providers that both claim ``MiniMax-M3``:
#: ``minimax-anthropic`` (base type ``anthropic`` -> MiniMax's own
#: ``/anthropic/v1/messages``, which returns genuine Anthropic responses with
#: signed thinking blocks) and ``minimax-openai`` (base type ``openai`` ->
#: MiniMax's ``/v1/chat/completions``, which returns reasoning *inline* in
#: the assistant text, because only Bifrost's native ``minimax`` provider
#: sends ``reasoning_split``). Bare model-name resolution cannot choose
#: between them -- this header makes the choice explicit.
ROUTE_ANTHROPIC_NATIVE = "anthropic_native"

#: The retired response-cache bucket header.
#:
#: The gateway's semantic cache is gone with decision rule 1 in
#: ``docs/decisions/2026-11-27-native-llm-routing-service.md``, so the
#: toggle never writes this header. The name is kept only so the toggle can
#: recognise and strip a bucket header an earlier version left in a
#: harness's settings.
CACHE_KEY_HEADER = "x-bf-cache-key"

#: Env var holding the Bifrost virtual key. Never inlined into settings.
VIRTUAL_KEY_ENV = "BIFROST_VIRTUAL_KEY"

#: Claude Code's per-slot model defaults, and the id each slot falls back
#: to when the harness talks to MiniMax directly.
#:
#: The gateway's alias table maps ``claude-*-5-5`` onto MiniMax, so a
#: Claude id is a request the GATEWAY understands and the upstream does
#: not: MiniMax's own endpoint knows ``MiniMax-M4``, ``MiniMax-M3`` and
#: ``MiniMax-M3.1-Flash`` and nothing else. Point the harness back at
#: the upstream with a Claude id still in place and every request is
#: refused.
#:
#: The slot ids are kept distinct because they are not interchangeable:
#: the fleet serves ``MiniMax-M4`` for the opus slot, ``MiniMax-M3`` for the
#: sonnet slot and ``MiniMax-M3.1-Flash`` for the haiku slot, so a haiku slot
#: pointed at ``MiniMax-M4`` would move the fast slot onto the heavy model.
#: (Updated 2026-12-06 — MiniMax-M4 shipped 2026-12-03 and took the opus
#: slot; M3 became the mid tier. This map is what the harness writes into
#: ``~/.claude/settings.json``, so leaving it on M3 would revert the
#: operator's slot on the next harness write.)
CC_MODEL_SLOTS: dict[str, str] = {
    "ANTHROPIC_DEFAULT_OPUS_MODEL": "MiniMax-M4",
    "ANTHROPIC_DEFAULT_SONNET_MODEL": "MiniMax-M3",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL": "MiniMax-M3.1-Flash",
}

#: The Claude ids the gateway aliases onto MiniMax. A harness holding one
#: of these is holding a gateway-only id: valid in front of the gateway,
#: refused by the upstream.
CC_GATEWAY_ONLY_MODEL_IDS: frozenset[str] = frozenset(
    {
        "claude-opus-5-5",
        "claude-opus-5.5",
        "claude-opus-4-6",
        "claude-sonnet-5-5",
        "claude-sonnet-4-6",
        "claude-sonnet-4.6",
        "claude-haiku-5-5",
        "claude-haiku-4-5",
        "claude-fable-5-1",
        "claude-mythos-5-1",
    }
)


@dataclass(frozen=True)
class HarnessDescriptor:
    """Everything that differs between a client harness.

    Attributes:
        key: CLI-facing short name (``cc`` / ``qwen``).
        label: Human-readable harness name for help text.
        settings_path: Harness settings file the toggle reads and writes.
        url_env_var: Env key inside ``settings["env"]`` holding the base URL.
        url_suffix: Path appended to ``http://<host>:<port>`` for Bifrost.
        credential_sink: Where the virtual-key header belongs for this
            harness -- ``env`` for Claude Code (``ANTHROPIC_CUSTOM_HEADERS``)
            or ``model`` for Qwen Code (``model.generationConfig``). The
            latter pairs with the runtime-model style this toggle uses: Qwen's
            docs state that ``customHeaders`` under ``model`` applies to
            runtime models with no matching ``modelProviders`` entry, and the
            two levels do not merge.
        restart_note: Harness-specific post-toggle reminder.
        route_header: ``(header, value)`` written alongside the virtual key to
            pin this harness to one gateway provider. ``None`` means the
            harness follows the gateway's own model-name resolution.
    """

    key: str
    label: str
    settings_path: Path
    url_env_var: str
    url_suffix: str
    credential_sink: str
    restart_note: str
    route_header: tuple[str, str] | None = None
    #: The settings keys (inside ``settings["env"]``) holding this
    #: harness's per-slot model defaults, and the upstream-valid id for
    #: each slot. Empty means the harness has no such slot -- Qwen Code
    #: carries its model in a different shape and has no per-slot
    #: default to rewrite.
    #:
    #: The gateway resolves a ``claude-*-5-5`` id onto MiniMax through
    #: its alias table; the upstream provider does not know that id. So
    #: the id is only valid while the gateway is in front, and the
    #: toggle has to put the upstream-valid one back when it is not.
    model_slots: dict[str, str] = dataclasses_field(default_factory=dict)

    @property
    def backup_path(self) -> Path:
        """Path holding this harness's pre-toggle URL and credential."""
        return BIFROST_BACKUP_DIR / f"{self.key}-url-backup.txt"

    def bifrost_url(
        self, host: str = DEFAULT_BIFROST_HOST, port: int = DEFAULT_BIFROST_PORT
    ) -> str:
        """Return the Bifrost base URL for this harness."""
        return f"http://{host}:{port}{self.url_suffix}"


CC_HARNESS = HarnessDescriptor(
    key="cc",
    label="Claude Code",
    settings_path=Path.home() / ".claude" / "settings.json",
    url_env_var="ANTHROPIC_BASE_URL",
    url_suffix="/anthropic",
    credential_sink="env",
    restart_note="restart any running Claude Code session for this to take effect",
    # Claude Code's three model slots. The gateway serves the MiniMax ids
    # unchanged, so the standing default works in front of the gateway
    # and needs no rewrite there; the ids are restored when the harness
    # is pointed back at the upstream, where a gateway-only Claude id
    # would be refused.
    model_slots=CC_MODEL_SLOTS,
    # Claude Code speaks the Anthropic Messages protocol, so it must reach
    # MiniMax over MiniMax's Anthropic-native endpoint to get genuine
    # Anthropic responses. The route header tells the gateway which provider
    # to use; without it the bare model name is ambiguous.
    route_header=(ROUTE_HEADER, ROUTE_ANTHROPIC_NATIVE),
)

QWEN_HARNESS = HarnessDescriptor(
    key="qwen",
    label="Qwen Code",
    settings_path=Path.home() / ".qwen" / "settings.json",
    url_env_var="OPENAI_BASE_URL",
    url_suffix="/v1",
    credential_sink="model",
    restart_note="restart any running Qwen Code session for this to take effect",
    # Qwen's active model resolves to the ``anthropic`` provider entry, so
    # the toggle points that entry at the gateway's Anthropic surface --
    # which is what gets it MiniMax's Anthropic-native responses with
    # signed thinking blocks, rather than the OpenAI-compatible surface
    # where the reasoning arrives inline. The route header then makes the
    # provider choice explicit instead of leaving it to bare model-name
    # resolution.
    route_header=(ROUTE_HEADER, ROUTE_ANTHROPIC_NATIVE),
)

HARNESSES: dict[str, HarnessDescriptor] = {
    CC_HARNESS.key: CC_HARNESS,
    QWEN_HARNESS.key: QWEN_HARNESS,
}

#: Acceptable aliases so ``claude`` and ``qwen`` work as well as ``cc``.
_ALIASES: dict[str, str] = {
    "cc": "cc",
    "claude": "cc",
    "claude-code": "cc",
    "qwen": "qwen",
    "qwen-code": "qwen",
}


def resolve_harness(name: str) -> HarnessDescriptor:
    """Return the descriptor for ``name``.

    req: REQ-BIFROST-025

    Args:
        name: Harness short name or alias.

    Returns:
        The matching descriptor.

    Raises:
        KeyError: If ``name`` is not a known harness or alias.
    """
    try:
        return HARNESSES[_ALIASES[name.lower()]]
    except KeyError:
        raise KeyError(name) from None
