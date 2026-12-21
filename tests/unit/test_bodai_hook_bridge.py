"""Tests for bodai_hook_bridge event handlers.

This file was created in the pool-bootstrap plan (2026-10-09).
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest

from mahavishnu.bodai_hook_bridge import (
    _EVENT_HANDLERS,
    CanonicalEnvelope,
    handle,
    handle_pool_bootstrap,
)
from mahavishnu.mcp.hook_bridge_feed import (
    HOOK_BRIDGE_FEED_STATE_PATH_ENV,
    reset_hook_bridge_feed_state,
)

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture(autouse=True)
def _isolate_hook_bridge_feed_state(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[None]:
    """Keep bridge publish recording out of the real app state directory."""
    monkeypatch.setenv(
        HOOK_BRIDGE_FEED_STATE_PATH_ENV,
        str(tmp_path / "hook_bridge_feed.json"),
    )
    reset_hook_bridge_feed_state()
    yield
    reset_hook_bridge_feed_state()


def _make_env(harness: str = "claude") -> CanonicalEnvelope:
    # CanonicalEnvelope is a @dataclass with required field `cwd`
    # (no default). `payload={}` is NOT a field — the bridge normalizes
    # raw harness JSON into individual fields upstream, not via a
    # `payload` attribute.
    return CanonicalEnvelope(
        event="SessionStart", harness=harness, session_id="test", cwd="/tmp"
    )


def test_handle_pool_bootstrap_emits_telemetry_only() -> None:
    """The bridge handler does NOT call MCP — it only emits telemetry.

    The actual work is in the standalone hook script which calls
    mcp__mahavishnu__mahavishnu_pool_bootstrap (Task 9). This handler is the
    bridge-side audit trail entry.
    """
    env = _make_env()
    with patch("mahavishnu.bodai_hook_bridge.logger") as mock_logger:
        result = handle_pool_bootstrap(env)

    assert result == 0  # SessionStart must never block
    assert mock_logger.info.call_count >= 1
    call_args = mock_logger.info.call_args
    assert "pool_bootstrap" in call_args.args[0]


def test_handle_pool_bootstrap_returns_zero_on_logging_exception() -> None:
    """A caught logging failure is reported via stderr and returns 0."""
    env = _make_env()
    with patch("mahavishnu.bodai_hook_bridge.logger") as mock_logger:
        mock_logger.info.side_effect = RuntimeError("logging broken")

    result = handle_pool_bootstrap(env)
    assert result == 0  # SessionStart must always return 0


def test_event_handlers_accepts_legacy_callable_shape() -> None:
    """Backward-compat: a single Callable entry (not in a list) still works.

    Verifies the dispatch site's `if not isinstance(handlers, list): handlers = [handlers]`
    fallback path. This guards against accidental breakage of any
    external caller that mutates _EVENT_HANDLERS to the legacy shape.
    """
    from mahavishnu.bodai_hook_bridge import handle

    def _legacy_handler(env: CanonicalEnvelope) -> int:
        return 0

    # Temporarily replace the SessionStart entry with a single Callable
    original = _EVENT_HANDLERS["SessionStart"]
    _EVENT_HANDLERS["SessionStart"] = _legacy_handler
    try:
        # Should not raise; the dispatch loop normalizes to a list
        result = handle(event_name="SessionStart", harness="claude", payload={})
        assert result == 0
    finally:
        _EVENT_HANDLERS["SessionStart"] = original


# ---------------------------------------------------------------------------
# Phase A2 — Pax's own event vocabulary
#
# Pax (pydantic-ai-pax 0.80.0) runs shell hooks for four events and
# names them in its own vocabulary rather than Claude's:
# ``before_tool``, ``after_tool``, ``turn_start``, ``turn_end``
# (``pydantic_ai_pax/config/hooks.py:18``). The bridge maps each onto
# the canonical event it corresponds to, so a Pax run's events reach
# the Bodai bus carrying ``harness == "pax"``.
# ---------------------------------------------------------------------------


_PAX_EVENTS: tuple[str, ...] = (
    "before_tool",
    "after_tool",
    "turn_start",
    "turn_end",
)


def _pax_payload(event_name: str) -> dict[str, object]:
    """Build a payload shaped like the one Pax puts on a hook's stdin.

    The common fields come from
    ``pydantic_ai_pax/builtin_plugins/hooks.py:191`` and the
    per-event fields from ``:160`` (``before_tool``), ``:315``
    (``after_tool``), ``:174`` (``turn_start``) and ``:178``
    (``turn_end``).
    """
    payload: dict[str, object] = {
        "event": event_name,
        "session_id": "pax-session",
        "cwd": "/tmp",
    }
    if event_name in ("before_tool", "after_tool"):
        payload["tool_name"] = "read_file"
        payload["args"] = {"path": "/tmp/x.py"}
    if event_name == "after_tool":
        payload["result"] = "ok"
    if event_name in ("turn_start", "turn_end"):
        payload["prompt"] = "hello"
    if event_name == "turn_end":
        payload["outcome"] = "completed"
    return payload


@pytest.mark.parametrize("event_name", _PAX_EVENTS)
def test_pax_event_publishes_envelope_with_pax_harness(event_name: str) -> None:
    """A Pax event reaches the bus with ``harness == "pax"``.

    The bridge publishes the canonical envelope after the handler
    runs, so a subscriber can tell which harness emitted the event.
    The envelope keeps Pax's own event name (spec §4.13.2 passes the
    harness's literal event name through).
    """
    with patch("mahavishnu.bodai_hook_bridge._publish") as pub:
        exit_code = handle(
            event_name,
            harness="pax",
            payload=_pax_payload(event_name),
        )
    assert exit_code == 0
    pub.assert_called_once()
    envelope = pub.call_args.kwargs["envelope"]
    assert envelope.harness == "pax"
    assert envelope.event == event_name


@pytest.mark.parametrize("event_name", _PAX_EVENTS)
def test_pax_event_is_registered_in_event_handlers(event_name: str) -> None:
    """Each Pax event is in ``_EVENT_HANDLERS`` directly.

    Without registration the event would route to ``handle_unknown`` —
    still exit 0 and still published, but the audit feed could not
    tell a Pax event from a forward-compat unknown.
    """
    from mahavishnu.bodai_hook_bridge import handle_unknown

    handlers = _EVENT_HANDLERS.get(event_name)
    assert handlers, (
        f"Pax event {event_name!r} is not registered in _EVENT_HANDLERS — "
        "it would silently route to handle_unknown"
    )
    assert handle_unknown not in handlers


@pytest.mark.parametrize("event_name", _PAX_EVENTS)
def test_pax_event_publishes_to_kebab_case_channel(event_name: str) -> None:
    """Each Pax event publishes under ``bodai.hooks.`` in kebab-case.

    Pax names its events in snake-case; the channel convention (spec
    §4.13.4) is kebab-case, so ``before_tool`` → ``before-tool``.
    """
    with patch("mahavishnu.bodai_hook_bridge._publish") as pub:
        handle(event_name, harness="pax", payload=_pax_payload(event_name))
    channel = pub.call_args.kwargs["channel"]
    assert channel == f"bodai.hooks.{event_name.replace('_', '-')}"


def test_handle_accepts_unknown_harness_string() -> None:
    """``handle()`` keeps accepting a harness string it does not know.

    Rule 3 of ``docs/decisions/2026-11-28-pax-and-bodai-memory.md``
    is explicit: the fix is to name ``pax`` in the vocabulary, not to
    validate the string. Validation would break callers the bridge
    accepts today.
    """
    with patch("mahavishnu.bodai_hook_bridge._publish") as pub:
        exit_code = handle(
            "PostToolUse",
            harness="a-harness-from-the-future",
            payload={"hook_event_name": "PostToolUse"},
        )
    assert exit_code == 0
    pub.assert_called_once()
    envelope = pub.call_args.kwargs["envelope"]
    assert envelope.harness == "a-harness-from-the-future"


def test_handle_docstring_names_pax_harness() -> None:
    """The ``handle()`` docstring names ``pax`` in the vocabulary.

    The docstring is the bridge's published contract for the
    harness vocabulary; Phase A2's exit criterion is that it names
    ``pax``.
    """
    assert '"pax"' in (handle.__doc__ or "")


@pytest.mark.parametrize("event_name", ("before_tool", "after_tool"))
def test_pax_tool_arguments_land_on_tool_input(event_name: str) -> None:
    """Pax's ``args`` reach the envelope's ``tool_input`` field.

    Pax puts a tool's arguments under ``args``
    (``pydantic_ai_pax/builtin_plugins/hooks.py:160`` for
    ``before_tool`` and ``:315`` for ``after_tool``); the canonical
    envelope's field is ``tool_input`` (spec §4.13.2), so the bridge
    maps one onto the other.
    """
    with patch("mahavishnu.bodai_hook_bridge._publish") as pub:
        handle(event_name, harness="pax", payload=_pax_payload(event_name))
    envelope = pub.call_args.kwargs["envelope"]
    assert envelope.tool_input == {"path": "/tmp/x.py"}


def test_empty_tool_input_is_not_replaced_by_the_pax_args_fallback() -> None:
    """An empty ``tool_input`` stays empty for another harness.

    Claude sends ``tool_input: {}`` for a tool that takes no arguments.
    The ``args`` fallback fires only when ``tool_input`` is ``None``,
    and an empty dict is not None — so an empty ``tool_input`` is
    kept as it is.
    """
    with patch("mahavishnu.bodai_hook_bridge._publish") as pub:
        handle(
            "PreToolUse",
            harness="claude",
            payload={"hook_event_name": "PreToolUse", "tool_input": {}},
        )
    envelope = pub.call_args.kwargs["envelope"]
    assert envelope.tool_input == {}


def test_null_tool_input_falls_back_to_args() -> None:
    """An explicit ``tool_input: null`` falls back to ``args``.

    The fallback fires when ``tool_input`` is ``None``, and an
    explicit null IS None — so a payload carrying both
    ``tool_input: null`` and ``args`` lands the ``args`` value on the
    envelope. Pinned because the empty-``{}`` case is not the only
    "no tool_input" shape a payload can have.
    """
    with patch("mahavishnu.bodai_hook_bridge._publish") as pub:
        handle(
            "PreToolUse",
            harness="pax",
            payload={
                "hook_event_name": "PreToolUse",
                "tool_input": None,
                "args": {"path": "/tmp/x.py"},
            },
        )
    envelope = pub.call_args.kwargs["envelope"]
    assert envelope.tool_input == {"path": "/tmp/x.py"}


def test_args_fallback_is_not_gated_on_the_harness() -> None:
    """The ``args`` fallback fires for a non-Pax harness too.

    The bridge stays harness-agnostic, so the fallback is not
    conditioned on ``harness == "pax"``: a Claude payload that
    carries ``args`` and no ``tool_input`` gets the ``args`` value on
    the envelope. Pinned so the ungated behaviour is deliberate rather
    than accidental.
    """
    with patch("mahavishnu.bodai_hook_bridge._publish") as pub:
        handle(
            "PreToolUse",
            harness="claude",
            payload={
                "hook_event_name": "PreToolUse",
                "args": {"path": "/tmp/x.py"},
            },
        )
    envelope = pub.call_args.kwargs["envelope"]
    assert envelope.tool_input == {"path": "/tmp/x.py"}


def test_pax_before_tool_returns_two_when_the_guard_blocks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pax's ``before_tool`` is the one event that can block.

    ``mahavishnu.hook_guards.license_guard`` is a permissive stub that
    returns 0 today, so nothing in the suite can otherwise reach the
    exit-2 path — the contract Pax relies on was asserted in prose
    and pinned by no test. The guard is stubbed to return 2 here, and
    the bridge's exit code is expected to carry that through
    ``handle()``.
    """
    monkeypatch.setattr("mahavishnu.hook_guards.license_guard", lambda env: 2)
    with patch("mahavishnu.bodai_hook_bridge._publish"):
        exit_code = handle(
            "before_tool",
            harness="pax",
            payload=_pax_payload("before_tool"),
        )
    assert exit_code == 2


def test_non_dict_args_is_ignored_and_tool_input_stays_unset() -> None:
    """A non-dict ``args`` is ignored; ``tool_input`` stays unset.

    ``tool_input`` is declared ``dict[str, Any] | None``. A string
    copied onto it would make a guard that calls
    ``env.tool_input.get(...)`` raise AttributeError — and ``handle()``
    swallows that in its per-handler ``except Exception``, so the tool
    call would proceed unblocked with only a log line. The value is
    ignored, and the warning names the type that was ignored.
    """
    with patch("mahavishnu.bodai_hook_bridge.logger") as mock_logger:
        with patch("mahavishnu.bodai_hook_bridge._publish") as pub:
            handle(
                "PreToolUse",
                harness="claude",
                payload={
                    "hook_event_name": "PreToolUse",
                    "args": "not-a-dict",
                },
            )
    envelope = pub.call_args.kwargs["envelope"]
    assert envelope.tool_input is None
    assert mock_logger.warning.call_args_list, "the ignored 'args' must be reported"
    warning = mock_logger.warning.call_args_list[0]
    rendered = warning.args[0] % warning.args[1:]
    assert "args" in rendered
    assert "str" in rendered


def test_dict_args_still_falls_back_to_tool_input() -> None:
    """A dict ``args`` still lands on ``tool_input``.

    The type check on the fallback must not narrow it: a dict ``args``
    with no ``tool_input`` still becomes the envelope's
    ``tool_input``.
    """
    with patch("mahavishnu.bodai_hook_bridge._publish") as pub:
        handle(
            "PreToolUse",
            harness="claude",
            payload={
                "hook_event_name": "PreToolUse",
                "args": {"path": "/tmp/x.py"},
            },
        )
    envelope = pub.call_args.kwargs["envelope"]
    assert envelope.tool_input == {"path": "/tmp/x.py"}


def test_non_dict_tool_input_is_ignored_and_left_unset() -> None:
    """A non-dict ``tool_input`` leaves the envelope's field unset.

    ``tool_input`` is declared ``dict[str, Any] | None``. A string
    copied onto it would make a guard that calls
    ``env.tool_input.get(...)`` raise AttributeError — and ``handle()``
    swallows that in its per-handler ``except Exception``, so the tool
    call would proceed unblocked with only a log line. The value is
    ignored, and the warning names the type that was ignored — never
    the value, which can carry conversation content.
    """
    with patch("mahavishnu.bodai_hook_bridge.logger") as mock_logger:
        with patch("mahavishnu.bodai_hook_bridge._publish") as pub:
            handle(
                "PreToolUse",
                harness="claude",
                payload={
                    "hook_event_name": "PreToolUse",
                    "tool_input": "not-a-dict",
                },
            )
    envelope = pub.call_args.kwargs["envelope"]
    assert envelope.tool_input is None
    assert mock_logger.warning.call_args_list, "'tool_input' must be reported"
    warning = mock_logger.warning.call_args_list[0]
    rendered = warning.args[0] % warning.args[1:]
    assert "tool_input" in rendered
    assert "str" in rendered
    assert "not-a-dict" not in rendered


def test_dict_tool_input_is_unchanged() -> None:
    """A dict ``tool_input`` reaches the envelope exactly as it arrived.

    The type check must not narrow the primary field: a dict
    ``tool_input`` is what every known harness sends.
    """
    with patch("mahavishnu.bodai_hook_bridge._publish") as pub:
        handle(
            "PreToolUse",
            harness="claude",
            payload={
                "hook_event_name": "PreToolUse",
                "tool_input": {"path": "/tmp/x.py"},
            },
        )
    envelope = pub.call_args.kwargs["envelope"]
    assert envelope.tool_input == {"path": "/tmp/x.py"}


def test_rejected_tool_input_does_not_fall_back_to_args() -> None:
    """A rejected ``tool_input`` does not fall back to ``args``.

    The primary field was present and rejected, so the payload is
    unambiguous about which field carries the tool's arguments;
    substituting ``args`` for it would put a value the sender did
    not name on the envelope.
    """
    with patch("mahavishnu.bodai_hook_bridge._publish") as pub:
        handle(
            "PreToolUse",
            harness="claude",
            payload={
                "hook_event_name": "PreToolUse",
                "tool_input": "not-a-dict",
                "args": {"path": "/tmp/x.py"},
            },
        )
    envelope = pub.call_args.kwargs["envelope"]
    assert envelope.tool_input is None


# ---------------------------------------------------------------------------
# transcript_path / prompt_id promotion
# ---------------------------------------------------------------------------


def test_top_level_payload_fields_reach_the_envelope() -> None:
    """A live payload's ``transcript_path`` / ``prompt_id`` are promoted."""
    from mahavishnu.bodai_hook_bridge import _normalize

    env = _normalize(
        "claude",
        {
            "hook_event_name": "UserPromptSubmit",
            "session_id": "s1",
            "transcript_path": "/tmp/t.jsonl",
            "prompt_id": "p-1",
        },
    )
    assert env.transcript_path == "/tmp/t.jsonl"
    assert env.prompt_id == "p-1"


def test_fields_nested_under_raw_are_promoted() -> None:
    """The nested ``raw`` level is read too."""
    from mahavishnu.bodai_hook_bridge import _normalize

    env = _normalize(
        "claude",
        {
            "hook_event_name": "PostToolUse",
            "raw": {"transcript_path": "/tmp/n.jsonl", "prompt_id": "p-2"},
        },
    )
    assert env.transcript_path == "/tmp/n.jsonl"
    assert env.prompt_id == "p-2"


def test_top_level_value_beats_nested_and_none_falls_through() -> None:
    from mahavishnu.bodai_hook_bridge import _normalize

    env = _normalize(
        "claude",
        {
            "transcript_path": "/top.jsonl",
            "prompt_id": None,
            "raw": {"transcript_path": "/nested.jsonl", "prompt_id": "p-3"},
        },
    )
    assert env.transcript_path == "/top.jsonl"
    assert env.prompt_id == "p-3"


def test_payload_without_the_fields_yields_none() -> None:
    """Existing events without the fields still normalise."""
    from mahavishnu.bodai_hook_bridge import _normalize

    env = _normalize("claude", {"hook_event_name": "Stop", "session_id": "s"})
    assert env.transcript_path is None
    assert env.prompt_id is None
    assert env.session_id == "s"
    # A non-dict ``raw`` is ignored rather than raising.
    assert _normalize("claude", {"raw": "x"}).prompt_id is None


def test_promoted_fields_survive_the_bus_serialisation_path() -> None:
    """``_publish`` sends ``envelope.__dict__``; it must carry the fields."""
    import json

    from mahavishnu.bodai_hook_bridge import _normalize

    env = _normalize(
        "claude",
        {"transcript_path": "/tmp/t.jsonl", "prompt_id": "p-4"},
    )
    wire = json.loads(json.dumps(env.__dict__, default=str))
    assert wire["transcript_path"] == "/tmp/t.jsonl"
    assert wire["prompt_id"] == "p-4"
    # Existing fields are unchanged.
    assert {"event", "harness", "session_id", "cwd", "raw"} <= set(wire)


def test_handle_publishes_the_promoted_fields() -> None:
    with patch("mahavishnu.bodai_hook_bridge._publish") as pub:
        handle(
            "UserPromptSubmit",
            harness="claude",
            payload={
                "hook_event_name": "UserPromptSubmit",
                "transcript_path": "/tmp/t.jsonl",
                "prompt_id": "p-5",
            },
        )
    envelope = pub.call_args.kwargs["envelope"]
    assert envelope.transcript_path == "/tmp/t.jsonl"
    assert envelope.prompt_id == "p-5"
