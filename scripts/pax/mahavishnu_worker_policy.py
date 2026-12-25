"""Drop-in policy for the dedicated headless Pax worker profile."""

from __future__ import annotations

import dataclasses
import json
import os
import sys
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlsplit

from pydantic_ai.messages import ModelRequest, ToolReturnPart
from pydantic_ai_harness.guardrails import (
    GuardrailResult,
    ToolBlocked,
    ToolCallInfo,
    ToolGuardrail,
)
from pydantic_ai_pax.plugins import DepsT, NoSettings, Plugin, TurnEnd, TurnStart

if TYPE_CHECKING:
    from pydantic_ai.capabilities import AgentCapability

#: Session-Buddy tools a worker may call. The worker shares the operator's
#: Session-Buddy instance, so this is the least-privilege memory surface: read
#: past context and write durable memories, never mutate sessions, tasks,
#: hooks, skills, pools or the reflection database itself.
WORKER_SESSION_BUDDY_TOOLS: frozenset[str] = frozenset(
    {
        "session_buddy_store_reflection",
        "session_buddy_extract_and_store_memory_tool",
        "session_buddy_record_fix_success",
        "session_buddy_quick_search",
        "session_buddy_search_summary",
        "session_buddy_get_more_results",
        "session_buddy_search_by_file",
        "session_buddy_search_by_concept",
        "session_buddy_search_by_source",
        "session_buddy_search_by_source_session",
        "session_buddy_search_errors",
        "session_buddy_search_temporal",
        "session_buddy_search_code",
        "session_buddy_search_distilled_skills",
        "session_buddy_search_similar_patterns",
        "session_buddy_search_entities",
        "session_buddy_search_conversations",
        "session_buddy_search_team_knowledge",
        "session_buddy_query_similar_errors",
        "session_buddy_reflection_stats",
        "session_buddy_get_reflection_health",
        "session_buddy_memory_lineage",
        "session_buddy_peer_context",
        "session_buddy_causal_chain",
        "session_buddy_get_causal_chain",
        "session_buddy_session_learning_report",
        "session_buddy_distilled_skill_health",
        "session_buddy_progressive_search",
    }
)

_SESSION_BUDDY_MARKER = "session_buddy_"

#: Path the worker gives the policy plugin for its structured result file
#: (final text, usage, exit reason). Unset outside a Mahavishnu dispatch, in
#: which case the plugin writes no result file and existing behavior is
#: unchanged.
RESULT_FILE_ENV_VAR = "MAHAVISHNU_RESULT_FILE"


class WorkerPolicy(Plugin[NoSettings, DepsT]):
    """Make permission denials fail the worker, even if the model recovers."""

    def get_capabilities(self) -> Sequence[AgentCapability[DepsT]]:
        return (ToolGuardrail(guard=_guard_session_buddy),)

    async def on_turn_start(self, event: TurnStart) -> None:
        if self.host.setting("run.permissions") != "read-only":
            event.cancel("Vishnu requires read-only Pax worker permissions")

    async def on_turn_end(self, event: TurnEnd) -> None:
        if event.outcome != "completed" or event.result is None:
            if event.outcome == "completed":
                message = "Vishnu Pax turn completed without a structured result"
                _write_result(event, "failed", RuntimeError(message))
                _fail(event, message)
                return
            _write_result(event, event.outcome, event.error)
            return
        # Pax reports exceptions in end hooks but carries on, so the turn is
        # marked failed before the history is inspected: a broken inspection
        # fails closed rather than passing a task nobody verified.
        try:
            denied = _denied(event)
        except Exception as exc:
            message = f"Vishnu could not verify Pax tool outcomes: {exc}"
            _write_result(event, "failed", RuntimeError(message))
            _fail(event, message)
            return
        if denied:
            message = "Vishnu Pax tool permission denied"
            _write_result(event, "failed", RuntimeError(message))
            _fail(event, message)
        else:
            _write_result(event, "completed", None)
            _mark(event, "completed", None)


def _guard_session_buddy(call: ToolCallInfo) -> GuardrailResult:
    """Allow only the worker's Session-Buddy memory surface."""
    tool = _session_buddy_tool(call.name)
    if tool is None or tool in WORKER_SESSION_BUDDY_TOOLS:
        return GuardrailResult.allow()
    raise ToolBlocked(
        call.name,
        "Vishnu worker may only use Session-Buddy memory tools; "
        f"{tool} is outside that surface",
    )


def _session_buddy_tool(name: str) -> str | None:
    """The Session-Buddy tool name, including when a custom server key prefixes it."""
    marker = name.rfind(_SESSION_BUDDY_MARKER)
    if marker >= 0:
        return name[marker:]
    for prefix in _session_buddy_prefixes():
        if name.startswith(prefix):
            return name[len(prefix) :]
    return None


@lru_cache(maxsize=1)
def _session_buddy_prefixes() -> tuple[str, ...]:
    """Server key prefixes in this profile whose server is the operator's Session-Buddy."""
    config_home = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    path = config_home / "pydantic-ai-pax" / "mcp.json"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ()
    try:
        data = json.loads(text)
    except ValueError:
        return ()
    if not isinstance(data, dict):
        return ()
    servers = data.get("servers", {})
    if not isinstance(servers, dict):
        return ()
    prefixes = []
    for key, config in servers.items():
        if not isinstance(key, str) or not isinstance(config, dict):
            continue
        url = config.get("url", "")
        named = "session-buddy" in key.lower() or "session_buddy" in key.lower()
        if named or _is_operator_session_buddy_url(url):
            prefixes.append(f"{key}_")
    return tuple(prefixes)


def _is_operator_session_buddy_url(url: object) -> bool:
    """Whether a server URL is the operator's Session-Buddy endpoint."""
    if not isinstance(url, str) or not url:
        return False
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        return False
    return (
        parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        and port == 8678
        and parsed.path.rstrip("/") == "/mcp"
    )


def _denied(event: TurnEnd) -> bool:
    """Whether any tool call in this turn was denied."""
    assert event.result is not None
    return any(
        isinstance(part, ToolReturnPart) and part.outcome == "denied"
        for message in event.result.new_messages()
        if isinstance(message, ModelRequest)
        for part in message.parts
    )


def _write_result(
    event: TurnEnd,
    outcome: str,
    error: BaseException | None,
) -> None:
    """Write the plugin's structured result contract when the worker asks.

    The result file is the forward contract (2026-12-15 decision): final
    text, usage and exit reason, plus an explicit ``is_error`` flag so a
    process that exits 0 with a failed turn is never read as success.
    """
    path = os.environ.get(RESULT_FILE_ENV_VAR)
    if not path:
        return
    payload = {
        "schema": "mahavishnu.pax-result/1",
        "worker_type": "terminal-pax",
        "status": outcome,
        "subtype": "success" if outcome == "completed" else "error",
        "exit_reason": outcome,
        "is_error": outcome != "completed",
        "final_text": _final_text(event),
        "output": _final_text(event),
        "usage": _usage(event),
        "error": str(error) if error is not None else None,
    }
    try:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, default=str)
    except OSError as exc:
        print(
            f"mahavishnu worker policy could not write result file: {exc}",
            file=sys.stderr,
        )


def _final_text(event: TurnEnd) -> str:
    """The turn's final textual output, empty when the turn produced none."""
    result = event.result
    if result is None:
        return ""
    output = result.output
    if isinstance(output, str):
        return output
    try:
        return json.dumps(output, ensure_ascii=False, default=str)
    except TypeError, ValueError:
        return str(output)


def _usage(event: TurnEnd) -> dict[str, object]:
    """The turn's usage as a JSON-friendly mapping, or ``{}`` when absent."""
    result = event.result
    if result is None:
        return {}
    try:
        usage = result.usage
    except AttributeError:
        return {}
    if callable(usage) and not hasattr(usage, "input_tokens"):
        try:
            usage = usage()
        except Exception:
            return {}
    if usage is None:
        return {}
    model_dump = getattr(usage, "model_dump", None)
    if callable(model_dump):
        try:
            data = model_dump(mode="json")
        except Exception:
            data = {}
    else:
        data = {}
    if not data:
        try:
            data = dataclasses.asdict(usage)
        except TypeError:
            data = {
                field: getattr(usage, field)
                for field in (
                    "input_tokens",
                    "output_tokens",
                    "requests",
                    "total_tokens",
                    "cost",
                )
                if hasattr(usage, field)
            }
    return data if isinstance(data, dict) else {}


def _fail(event: TurnEnd, message: str) -> None:
    """Fail the turn, however this Pax build allows a plugin to fail one.

    Pax 0.81 hands the plugin a mutable ``TurnEnd``, so the turn is marked
    failed there. Pax 0.82 froze it: a plugin can no longer change a finished
    turn, and the plugin loader reports a hook's exception and carries on, so
    a denied tool call would be reported as a successful task. ``SystemExit``
    is not an ``Exception``, so the loader does not swallow it, and the worker
    exits non-zero -- the failure the fleet reads.
    """
    try:
        event.outcome = "failed"
        event.error = RuntimeError(message)
    except AttributeError:
        # FrozenInstanceError is an AttributeError, so this covers both the
        # frozen event of Pax 0.82 and anything else that refuses the write.
        print(message, file=sys.stderr)
        raise SystemExit(1) from None


def _mark(
    event: TurnEnd, outcome: Literal["completed", "failed"], message: str | None
) -> None:
    """Set the turn's outcome, where the event still lets a plugin set it."""
    try:
        event.outcome = outcome
        event.error = RuntimeError(message) if message else None
    except AttributeError:
        # The event is frozen; nothing to mark, and nothing to undo.
        pass
