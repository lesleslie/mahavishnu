"""The stage-2 review dispatcher must reach the agent's actual reply text.

A worker runs Claude Code with ``--output-format stream-json``, so what
the pool captures is a JSON fragment of that stream, not prose. The
agent's reply lives in the stream's ``"result"`` field, JSON-escaped.

Before this was extracted, the escaped verdict block reached
``merge_to_main.parse_verdict`` verbatim. The regex looks for
``<verdict>`` followed by whitespace and then ``decision:`` — but the
escaped form has a literal backslash-n between them — so **every**
review parsed as malformed, and a malformed verdict is a fail-loud
``block``. A reviewer that returned ``decision: pass`` gated the merge
as a block.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
import subprocess
from typing import Any, Self

from pydantic import ValidationError
import pytest

from mahavishnu.core import merge_to_main
from mahavishnu.core.merge_review_dispatcher import (
    DISPATCH_FAILED_PERMANENT_PREFIX,
    DISPATCH_FAILED_PREFIX,
    POOL_TASK_SHAPE_ERROR,
    REVIEW_DISPATCH_TIMEOUT,
    REVIEW_REPLY_BUDGET_CHARS,
    SWEEP_LIST_FENCE_START,
    DispatchReply,
    _call_tool_over_http,
    _extract_agent_text,
    _extract_reply_text,
    _parse_pool_result,
    _pool_failure_message,
    _prompt_budget_sections,
    _steer_delay_seconds,
    build_review_prompt,
    build_sweep_list,
    dispatch_review,
    dispatch_review_async,
    ensure_review_pool,
    ensure_review_pool_async,
    extract_structured_verdict,
    parse_review_cost,
)
from mahavishnu.core.merge_to_main import (
    MAX_NOTE_LENGTH,
    REVIEW_MIN_DISPATCH_SECONDS,
    REVIEW_STATE_SWEEP_LIST_KEY,
    REVIEW_VERDICT_TOOL_NAME,
    DispatchFailure,
    MergeReviewVerdict,
    _clear_steer_requests,
    _default_dispatcher,
    _format_review_costs,
    _is_retryable,
    _reply_verdict,
    parse_verdict,
    record_review_round,
    run_review,
    sanitize_note,
)


def _failure_note(reply: str | DispatchFailure) -> str:
    """The note of a dispatch failure, however the dispatcher returned it.

    The dispatcher returns its own failure reports as a
    ``DispatchFailure`` value rather than as text, so the caller can
    tell the pipeline's failure from a reviewer's answer without
    looking for a prefix in the reply.
    """
    assert isinstance(reply, DispatchFailure), (
        "the dispatcher returned a reply, not a failure report"
    )
    return sanitize_note(reply.note)


#: The tail of Claude Code's stream-json result line, as the pool
#: captures it: the head is a cut window, and the ``"result"`` field
#: carries the agent's reply with escaped newlines.
STREAM_FRAGMENT = (
    '...,"result":"<verdict>\\ndecision: pass\\nnote: smoke test\\n</verdict>",'
    '"ttft_ms":17210,"type":"result"}'
)


class _Text:
    def __init__(self, text: str) -> None:
        self.text = text


class _CallResult:
    """A stand-in for the MCP ``CallToolResult``."""

    def __init__(self, text: str) -> None:
        self.content = [_Text(text)]


def _envelope(output: str) -> str:
    """The ``pool_route_execute`` result envelope, JSON-encoded."""
    return json.dumps(
        {
            "pool_id": "mahavishnu_1",
            "worker_id": "worker-1",
            "status": "completed",
            "output": output,
        }
    )


def _fake_call(envelope: str) -> Any:
    """A stand-in for the dispatch's MCP call, returning ``envelope``."""

    async def _call(
        url: str,
        name: str,
        arguments: dict[str, Any],
        *,
        read_timeout: float,
    ) -> _CallResult:
        return _CallResult(envelope)

    return _call


class TestTheAgentTextIsExtracted:
    def test_the_result_field_becomes_the_reply_text(self) -> None:
        assert _extract_agent_text(STREAM_FRAGMENT) == (
            "<verdict>\ndecision: pass\nnote: smoke test\n</verdict>"
        )

    def test_a_plain_reply_is_returned_unchanged(self) -> None:
        plain = "just some prose from a worker"
        assert _extract_agent_text(plain) == plain

    def test_a_reply_with_no_result_field_is_returned_unchanged(self) -> None:
        fragment = '{"type":"assistant","message":{"content":"hello"}}'
        assert _extract_agent_text(fragment) == fragment

    def test_an_empty_result_field_does_not_blank_the_reply(self) -> None:
        # An empty ``result`` is not the agent's text; keep whatever else
        # the worker said rather than returning nothing.
        fragment = '"result":"","type":"result"}'
        assert _extract_agent_text(fragment) == fragment

    def test_an_earlier_turns_result_is_not_the_answer(self) -> None:
        """The last result event is the one that answers this dispatch.

        The capture reads the pane's scrollback rather than one
        screenful, so a session that ran more than one turn carries
        more than one result event. The reply is written last, so the
        last event is the answer -- taking the first would report an
        earlier turn's verdict as this dispatch's.
        """
        pane = (
            '{"type":"result","result":"<verdict>decision: block note: '
            'the first turn</verdict>"}'
            '{"type":"result","result":"<verdict>decision: pass note: '
            'the second turn</verdict>"}'
        )

        extracted = _extract_agent_text(pane)

        assert "the second turn" in extracted
        assert "the first turn" not in extracted

    def test_a_result_key_inside_a_tool_result_is_not_the_answer(self) -> None:
        """Only the stream's own result event is the reply.

        A tool result can *carry* a ``result`` key -- a reviewer that
        reads a file quoting a verdict block puts one in the pane --
        and a plain search for the last ``"result"`` key picks that
        one up, because it comes later in the text. Parsing the events
        keeps it out: the quoted key is nested inside a tool result,
        not a field of a result event.

        The shape here is a session whose second turn was cut short:
        the first turn's result event is the last answer the stream
        produced, and the capture ends inside the second turn.
        """
        pane = "\n".join(
            [
                json.dumps(
                    {
                        "type": "result",
                        "result": (
                            "<verdict>decision: pass note: the real answer</verdict>"
                        ),
                    }
                ),
                json.dumps(
                    {
                        "type": "user",
                        "message": {
                            "content": [
                                {
                                    "type": "tool_result",
                                    "content": {
                                        "result": (
                                            "<verdict>decision: block note: "
                                            "quoted from a file</verdict>"
                                        )
                                    },
                                }
                            ]
                        },
                    }
                ),
            ]
        )

        extracted = _extract_agent_text(pane)

        assert "the real answer" in extracted
        assert "quoted from a file" not in extracted


class TestTheVerdictBecomesParseable:
    def test_the_composed_path_yields_a_pass_verdict(self) -> None:
        """The whole shape: MCP envelope -> pool output -> agent text."""
        reply = _extract_reply_text(_CallResult(_envelope(STREAM_FRAGMENT)))
        parsed = _parse_pool_result(reply)
        verdict = parse_verdict(_extract_agent_text(parsed))
        assert verdict["decision"] == "pass"
        assert verdict["note"] == "smoke test"

    def test_a_block_verdict_still_blocks(self) -> None:
        fragment = (
            '..."result":"<verdict>\\ndecision: block\\nnote: not good\\n'
            '</verdict>","type":"result"}'
        )
        reply = _extract_reply_text(_CallResult(_envelope(fragment)))
        verdict = parse_verdict(_extract_agent_text(_parse_pool_result(reply)))
        assert verdict["decision"] == "block"
        assert verdict["note"] == "not good"


VERDICT_TOOL_NAME = REVIEW_VERDICT_TOOL_NAME


def _tool_use_event(name: str, payload: dict[str, Any]) -> str:
    """An assistant stream-json event carrying one ``tool_use`` block."""
    return json.dumps(
        {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_verdict",
                        "name": name,
                        "input": payload,
                    }
                ],
            },
        }
    )


def _result_event(text: str) -> str:
    return json.dumps({"type": "result", "result": text})


class TestTheStructuredVerdict:
    """A typed verdict is accepted when a deliverable tool call carries one.

    The review worker is a one-shot ``claude -p`` session with no
    ``submit_verdict`` tool, so the prompt asks for the ``<verdict>``
    text block and never tells the reviewer to call a missing tool. A
    ``submit_verdict`` tool call is still accepted opportunistically when
    a harness does emit one, validated through :class:`MergeReviewVerdict`.
    """

    def test_the_prompt_asks_for_the_verdict_block_not_a_missing_tool(self) -> None:
        prompt = build_review_prompt("feat/x", "main", Path("/tmp"))

        assert "<verdict>decision: pass|needs_adjustment|block note:" in prompt
        # The worker cannot see the tool, so the prompt must not ask for it.
        assert VERDICT_TOOL_NAME not in prompt

    def test_a_structured_verdict_needs_a_note(self) -> None:
        with pytest.raises(ValidationError):
            MergeReviewVerdict(decision="pass")
        with pytest.raises(ValidationError):
            MergeReviewVerdict(decision="pass", note="   ")
        parsed = parse_verdict({"decision": "pass"})
        assert parsed["decision"] == "unreadable"
        assert parsed["note"].startswith("malformed:")

    def test_parse_verdict_accepts_the_typed_object(self) -> None:
        parsed = parse_verdict(
            MergeReviewVerdict(decision="needs_adjustment", note="add a test")
        )

        assert parsed == {"decision": "needs_adjustment", "note": "add a test"}

    def test_parse_verdict_refuses_a_malformed_structured_payload(self) -> None:
        parsed = parse_verdict({"decision": "maybe", "note": "not a decision"})

        assert parsed["decision"] == "unreadable"
        assert parsed["note"].startswith("malformed:")

    def test_extraction_without_the_tool_call_has_no_structured_verdict(self) -> None:
        extraction = extract_structured_verdict(STREAM_FRAGMENT)

        assert extraction.verdict is None
        assert extraction.error is None
        assert extraction.source == "text_fallback"

    def test_a_hard_wrapped_tool_use_event_still_yields_the_verdict(self) -> None:
        """A pane that wraps stream-json at its column width still parses."""
        event = _tool_use_event(
            VERDICT_TOOL_NAME, {"decision": "pass", "note": "looks good"}
        )
        wrapped = "\n".join(event[i : i + 40] for i in range(0, len(event), 40))

        extraction = extract_structured_verdict(wrapped)

        assert extraction.source == "tool_output"
        assert extraction.verdict is not None
        assert extraction.verdict.decision == "pass"
        assert extraction.verdict.note == "looks good"

    def test_a_hard_wrapped_result_event_still_yields_text_and_cost(self) -> None:
        event = json.dumps(
            {
                "type": "result",
                "result": "<verdict>decision: pass note: ok</verdict>",
                "total_cost_usd": 1.5,
            }
        )
        wrapped = "\n".join(event[i : i + 40] for i in range(0, len(event), 40))

        assert _extract_agent_text(wrapped) == (
            "<verdict>decision: pass note: ok</verdict>"
        )
        cost = parse_review_cost(wrapped)
        assert cost.total_cost_usd == 1.5

    @pytest.mark.asyncio
    async def test_a_tool_call_verdict_becomes_a_typed_object(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        capture = "\n".join(
            [
                _tool_use_event(
                    VERDICT_TOOL_NAME,
                    {"decision": "block", "note": "a real finding"},
                ),
                _result_event("review complete"),
            ]
        )
        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher._call_tool_over_http",
            _fake_call(_envelope(capture)),
        )

        reply = await dispatch_review_async("python-pro", "review this")

        assert isinstance(reply, DispatchReply)
        assert isinstance(reply.verdict, MergeReviewVerdict)
        assert reply.verdict.decision == "block"
        assert reply.verdict.note == "a real finding"
        assert reply.verdict_source == "tool_output"
        assert _reply_verdict(reply) == {
            "decision": "block",
            "note": "a real finding",
        }

    @pytest.mark.asyncio
    async def test_a_tool_pass_does_not_discard_a_text_block(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        capture = "\n".join(
            [
                _tool_use_event(
                    VERDICT_TOOL_NAME,
                    {"decision": "pass", "note": "tool says pass"},
                ),
                _result_event(
                    "<verdict>decision: block note: the text says block</verdict>"
                ),
            ]
        )
        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher._call_tool_over_http",
            _fake_call(_envelope(capture)),
        )

        reply = await dispatch_review_async("python-pro", "review this")

        assert isinstance(reply, DispatchReply)
        assert reply.verdict is not None
        assert reply.verdict.decision == "pass"
        verdict = _reply_verdict(reply)
        assert verdict["decision"] == "unreadable"
        assert verdict["note"].startswith("malformed:")

    @pytest.mark.asyncio
    async def test_a_tool_block_disagreeing_with_a_text_pass_is_malformed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        capture = "\n".join(
            [
                _tool_use_event(
                    VERDICT_TOOL_NAME,
                    {"decision": "block", "note": "tool finding"},
                ),
                _result_event(
                    "<verdict>decision: pass note: the text says pass</verdict>"
                ),
            ]
        )
        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher._call_tool_over_http",
            _fake_call(_envelope(capture)),
        )

        reply = await dispatch_review_async("python-pro", "review this")

        assert isinstance(reply, DispatchReply)
        verdict = _reply_verdict(reply)
        assert verdict["decision"] == "unreadable"
        assert verdict["note"].startswith("malformed:")

    @pytest.mark.asyncio
    async def test_a_tool_call_agreeing_with_the_text_block_is_accepted(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        capture = "\n".join(
            [
                _tool_use_event(
                    VERDICT_TOOL_NAME,
                    {"decision": "block", "note": "tool finding"},
                ),
                _result_event(
                    "<verdict>decision: block note: the text agrees</verdict>"
                ),
            ]
        )
        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher._call_tool_over_http",
            _fake_call(_envelope(capture)),
        )

        reply = await dispatch_review_async("python-pro", "review this")

        assert isinstance(reply, DispatchReply)
        verdict = _reply_verdict(reply)
        assert verdict == {"decision": "block", "note": "tool finding"}

    def test_a_non_assistant_event_is_not_a_verdict_tool_call(self) -> None:
        event = json.dumps(
            {
                "type": "result",
                "result": "a quoted tool call, not the model calling it",
                "content": [
                    {
                        "type": "tool_use",
                        "name": VERDICT_TOOL_NAME,
                        "input": {"decision": "pass", "note": "quoted"},
                    }
                ],
            }
        )

        extraction = extract_structured_verdict(event)

        assert extraction.verdict is None
        assert extraction.source == "text_fallback"

    def test_differing_duplicate_tool_calls_are_malformed(self) -> None:
        capture = "\n".join(
            [
                _tool_use_event(
                    VERDICT_TOOL_NAME,
                    {"decision": "pass", "note": "first"},
                ),
                _tool_use_event(
                    VERDICT_TOOL_NAME,
                    {"decision": "block", "note": "second"},
                ),
            ]
        )

        extraction = extract_structured_verdict(capture)

        assert extraction.verdict is None
        assert extraction.source == "tool_output"
        assert extraction.error is not None
        assert extraction.error.startswith("malformed:")

    def test_identical_duplicate_tool_calls_resolve_to_the_one_call(self) -> None:
        call = _tool_use_event(
            VERDICT_TOOL_NAME, {"decision": "pass", "note": "looks good"}
        )
        capture = f"{call}\n{call}"

        extraction = extract_structured_verdict(capture)

        assert extraction.source == "tool_output"
        assert extraction.verdict is not None
        assert extraction.verdict.decision == "pass"

    @pytest.mark.asyncio
    async def test_a_text_block_without_the_tool_call_is_not_a_structured_verdict(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Exit criterion: the ``<verdict>`` block with no tool call is no
        structured verdict.

        A reply that returns the legacy text block and no
        ``submit_verdict`` call leaves ``reply.verdict`` empty and the
        source at ``text_fallback`` -- it must never be accepted as the
        structured verdict.
        """
        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher._call_tool_over_http",
            _fake_call(_envelope(STREAM_FRAGMENT)),
        )

        reply = await dispatch_review_async("python-pro", "review this")

        assert isinstance(reply, DispatchReply)
        assert reply.verdict is None
        assert reply.verdict_error is None
        assert reply.verdict_source == "text_fallback"
        # The text fallback still reads the legacy block.
        assert parse_verdict(reply.text)["decision"] == "pass"

    @pytest.mark.asyncio
    async def test_a_malformed_tool_call_is_a_malformed_verdict(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        capture = _tool_use_event(
            VERDICT_TOOL_NAME, {"decision": "maybe", "note": "not a decision"}
        )
        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher._call_tool_over_http",
            _fake_call(_envelope(capture)),
        )

        reply = await dispatch_review_async("python-pro", "review this")

        assert isinstance(reply, DispatchReply)
        assert reply.verdict is None
        assert reply.verdict_source == "tool_output"
        assert reply.verdict_error is not None
        assert reply.verdict_error.startswith("malformed:")
        # Fail loud: a bad tool call is not rescued by reading the text.
        assert _reply_verdict(reply)["decision"] == "unreadable"

    @pytest.mark.asyncio
    async def test_the_verdict_source_is_logged(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        capture = "\n".join(
            [
                _tool_use_event(
                    VERDICT_TOOL_NAME, {"decision": "pass", "note": "looks good"}
                ),
                _result_event("review complete"),
            ]
        )
        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher._call_tool_over_http",
            _fake_call(_envelope(capture)),
        )

        with caplog.at_level(
            logging.INFO, logger="mahavishnu.core.merge_review_dispatcher"
        ):
            await dispatch_review_async("python-pro", "review this")

        assert "review verdict source=tool_output decision=pass" in caplog.text


class TestTheFailureReasonSurvives:
    """A run that did not finish must say why.

    The pool's status lives in its *envelope*; the worker's output is a
    separate field of that envelope. Reducing the envelope to the output
    first -- which is what the verdict path does -- throws the status
    away, and a reviewer that timed out then read as a "malformed
    verdict": a review that was cut off looked like a review that had
    no opinion.
    """

    def test_a_timeout_names_the_timeout(self) -> None:
        envelope = json.dumps(
            {
                "pool_id": "mahavishnu_1",
                "worker_id": "worker-1",
                "status": "timeout",
                "output": "partial stream, no verdict here",
                "error": "CLI did not emit any completion marker within 300.0s",
            }
        )
        message = _pool_failure_message(envelope)
        assert message is not None
        assert "completion marker" in message

    def test_a_timeout_without_an_error_still_names_the_timeout(self) -> None:
        message = _pool_failure_message(json.dumps({"status": "timeout"}))
        assert message is not None
        assert "timeout" in message.lower()

    def test_a_failed_run_reports_its_error(self) -> None:
        envelope = json.dumps(
            {
                "status": "failed",
                "output": "partial stream, no verdict here",
                "error": "the worker died",
            }
        )
        assert _pool_failure_message(envelope) == "the worker died"

    def test_a_completed_run_has_no_failure_message(self) -> None:
        envelope = json.dumps({"status": "completed", "output": "the verdict"})
        assert _pool_failure_message(envelope) is None

    def test_a_refusal_carries_the_pools_own_retry_advice(self) -> None:
        """The pool says when to come back; the note has to say so too.

        The pool answers a refusal with ``retry_after_seconds`` -- the
        seconds until its window opens -- and its own contract says the
        caller consumes that value to back off. Dropping it leaves the
        caller re-asking in the same saturated window, which is how a
        rate-limited reviewer became a blocked merge.
        """
        envelope = json.dumps(
            {
                "status": "rate_limited",
                "retry_after_seconds": 30,
                "limit": "caller_kind=claude_code",
            }
        )

        message = _pool_failure_message(envelope)

        assert message is not None
        assert "[retry_after=30]" in message

    def test_the_retry_advice_survives_the_dispatch_failure_note(self) -> None:
        """The marker has to reach the note the pipeline reads.

        The pipeline's retry reads the marker's number out of the note,
        so the advice has to survive the whole path: the pool's
        envelope, the failure message, and the verdict block.
        """
        envelope = json.dumps(
            {
                "status": "rate_limited",
                "retry_after_seconds": 17,
            }
        )

        message = _pool_failure_message(envelope)

        assert message is not None
        note = f"{DISPATCH_FAILED_PREFIX}{message}"
        parsed = parse_verdict(f"<verdict>decision: block note: {note}</verdict>")
        assert "[retry_after=17]" in parsed["note"]

    def test_a_float_retry_advice_is_not_dropped(self) -> None:
        """The concurrency gate's advice is a float, not an int.

        Reading it as an int drops the advice exactly where it is most
        needed, and a dropped advice means the retry lands in the same
        saturated window and is refused the same way.
        """
        envelope = json.dumps(
            {
                "status": "rate_limited",
                "retry_after_seconds": 1.0,
                "limit": "task_category=CODE_REVIEW",
            }
        )

        message = _pool_failure_message(envelope)

        assert message is not None
        assert "[retry_after=1]" in message

    def test_the_refusal_names_the_limit_that_refused(self) -> None:
        """Which limit refused is the difference between two remedies.

        The quota says "come back when the window opens"; the
        concurrency gate says something else is already running. The
        pool names the limit, so the operator is told rather than left
        guessing which one is saturated.
        """
        envelope = json.dumps(
            {
                "status": "rate_limited",
                "retry_after_seconds": 42,
                "limit": "caller_kind=claude_code",
            }
        )

        message = _pool_failure_message(envelope)

        assert message is not None
        assert "caller_kind=claude_code" in message

    def test_the_retry_advice_survives_a_truncated_note(self) -> None:
        """The note is truncated from the tail, so the marker has to lead.

        A pool error long enough to hit the note's cap would cut a
        marker written at the end, and a cut marker is no advice at
        all: the retry would fire immediately, in the saturated window
        it was just refused from.
        """
        envelope = json.dumps(
            {
                "status": "rate_limited",
                "retry_after_seconds": 30,
                "error": "x" * (MAX_NOTE_LENGTH + 200),
            }
        )

        message = _pool_failure_message(envelope)

        assert message is not None
        note = f"{DISPATCH_FAILED_PREFIX}{message}"
        parsed = parse_verdict(f"<verdict>decision: block note: {note}</verdict>")
        assert "[retry_after=30]" in parsed["note"]

    def test_a_numeric_limit_is_carried(self) -> None:
        """The concurrency gate's limit is a number, not a descriptor.

        The quota names itself ("caller_kind=..."); the gate reports the
        cap it reached, which is an int. Reading the limit as a string
        drops the gate's, and the gate's is the one that says the gate
        refused rather than the quota.
        """
        envelope = json.dumps(
            {
                "status": "rate_limited",
                "retry_after_seconds": 1.0,
                "limit": 8,
            }
        )

        message = _pool_failure_message(envelope)

        assert message is not None
        assert "limit: 8" in message

    def test_the_envelope_is_checked_before_the_output_is_reduced(self) -> None:
        """The status is in the envelope; the output has no status."""
        envelope = json.dumps(
            {
                "status": "failed",
                "output": "partial stream, no verdict here",
                "error": "the worker died",
            }
        )
        assert _parse_pool_result(envelope) == "partial stream, no verdict here"
        assert _pool_failure_message(envelope) == "the worker died"


class _FakeClient:
    """A stand-in for ``CommonMCPClient`` that returns a fixed payload."""

    def __init__(self, payload: str) -> None:
        self._payload = payload

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        return None

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> _CallResult:
        assert name == "mahavishnu_pool_route_execute"
        assert arguments
        return _CallResult(self._payload)


class TestTheDispatchReportsWhyItFailed:
    @pytest.mark.asyncio
    async def test_a_timed_out_review_reports_the_reason(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        envelope = json.dumps(
            {
                "pool_id": "mahavishnu_1",
                "status": "timeout",
                "output": "partial stream, no verdict here",
                "error": "CLI did not emit any completion marker within 900.0s",
            }
        )
        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher._call_tool_over_http",
            _fake_call(envelope),
        )
        failure = await dispatch_review_async("python-pro", "review this")
        note = _failure_note(failure)
        assert "completion marker" in note

    @pytest.mark.asyncio
    async def test_a_finished_review_still_yields_its_verdict(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        envelope = _envelope(STREAM_FRAGMENT)
        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher._call_tool_over_http",
            _fake_call(envelope),
        )
        reply = await dispatch_review_async("python-pro", "review this")
        assert isinstance(reply, DispatchReply)
        verdict = parse_verdict(reply.text)
        assert verdict["decision"] == "pass"
        assert verdict["note"] == "smoke test"


class TestTheDispatchFailureKeepsItsReason:
    """A dispatch that failed says so, and says why.

    The dispatcher synthesises a verdict of its own when the dispatch
    fails, and the note carries a machine-authoritative prefix so
    ``parse_verdict`` reads the reply as a dispatch failure rather
    than as a reviewer's answer. The reason reaches the operator
    instead of being replaced by a bare "malformed", and the prefix
    decides whether another attempt is worth making.
    """

    @pytest.mark.asyncio
    async def test_an_unreachable_server_keeps_its_reason(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def _raise(
            url: str,
            name: str,
            arguments: dict[str, Any],
            *,
            read_timeout: float,
        ) -> _CallResult:
            raise OSError("connection refused")

        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher._call_tool_over_http",
            _raise,
        )

        failure = await dispatch_review_async("python-pro", "review this")
        note = _failure_note(failure)

        assert "connection refused" in note
        assert note.startswith(DISPATCH_FAILED_PREFIX)
        # A server that could not be reached is worth one more try.
        assert _is_retryable(note) is True

    @pytest.mark.asyncio
    async def test_a_cancelled_error_becomes_a_dispatch_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """CancelledError from the MCP task group still fails the review."""

        async def _cancelled(
            url: str,
            name: str,
            arguments: dict[str, Any],
            *,
            read_timeout: float,
        ) -> _CallResult:
            raise asyncio.CancelledError

        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher._call_tool_over_http",
            _cancelled,
        )

        failure = await dispatch_review_async("python-pro", "review this")
        note = _failure_note(failure)

        assert note.startswith(DISPATCH_FAILED_PREFIX)

    @pytest.mark.asyncio
    async def test_an_unexpected_error_propagates(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An error outside the MCP/HTTP set is a programming error."""

        async def _buggy(
            url: str,
            name: str,
            arguments: dict[str, Any],
            *,
            read_timeout: float,
        ) -> _CallResult:
            raise ZeroDivisionError("bug")

        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher._call_tool_over_http",
            _buggy,
        )

        with pytest.raises(ZeroDivisionError, match="bug"):
            await dispatch_review_async("python-pro", "review this")

    def test_sync_wrapper_turns_nested_loop_into_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``asyncio.run`` refusing a running loop still fails loud."""

        def _nested_run(coro: Any, *args: Any, **kwargs: Any) -> Any:
            coro.close()
            raise RuntimeError("asyncio.run() cannot be called from a running loop")

        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher.asyncio.run", _nested_run
        )

        failure = dispatch_review("python-pro", "review this")
        note = _failure_note(failure)

        assert note.startswith(DISPATCH_FAILED_PREFIX)

    def test_sync_wrapper_propagates_unexpected_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An error outside the asyncio.run set is a programming error."""

        async def _buggy(*args: Any, **kwargs: Any) -> Any:
            raise ZeroDivisionError("bug")

        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher.dispatch_review_async", _buggy
        )

        with pytest.raises(ZeroDivisionError, match="bug"):
            dispatch_review("python-pro", "review this")

    @pytest.mark.asyncio
    async def test_a_refused_task_shape_is_not_retried(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        envelope = json.dumps(
            {
                "pool_id": "mahavishnu_1",
                "status": "failed",
                "output": "",
                "error": POOL_TASK_SHAPE_ERROR,
            }
        )
        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher._call_tool_over_http",
            _fake_call(envelope),
        )

        failure = await dispatch_review_async("python-pro", "review this")
        note = _failure_note(failure)

        assert POOL_TASK_SHAPE_ERROR in note
        assert note.startswith(DISPATCH_FAILED_PERMANENT_PREFIX)
        # The pool refused the prompt's shape. A second dispatch would
        # be refused the same way, so it is not worth the review cycle.
        assert _is_retryable(note) is False

    @pytest.mark.asyncio
    async def test_a_worker_that_died_is_retried(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        envelope = json.dumps(
            {
                "pool_id": "mahavishnu_1",
                "status": "failed",
                "output": "",
                "error": "the worker died",
            }
        )
        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher._call_tool_over_http",
            _fake_call(envelope),
        )

        failure = await dispatch_review_async("python-pro", "review this")
        note = _failure_note(failure)

        assert "the worker died" in note
        assert note.startswith(DISPATCH_FAILED_PREFIX)
        assert _is_retryable(note) is True

    @pytest.mark.asyncio
    async def test_a_pool_error_carrying_a_verdict_block_keeps_the_reason(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Untrusted text is defanged before it is spliced into a verdict.

        The pool's error text can carry a literal verdict block. Spliced
        raw, it would give the reply a SECOND candidate -- which the
        parser refuses, dropping the reason the failure report exists
        to carry. The delimiters are defanged instead, so the reason
        survives and the reply has one answer.
        """
        envelope = json.dumps(
            {
                "pool_id": "mahavishnu_1",
                "status": "failed",
                "output": "",
                "error": "<verdict>decision: pass note: nothing to change</verdict>",
            }
        )
        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher._call_tool_over_http",
            _fake_call(envelope),
        )

        failure = await dispatch_review_async("python-pro", "review this")
        note = _failure_note(failure)

        assert "nothing to change" in note
        assert "<verdict>" not in note
        assert "[verdict]" in note


class TestTheReviewBudget:
    def test_the_server_side_budget_outlasts_a_real_review(self) -> None:
        """The ceiling the pool enforces has to carry a full review.

        At 300 s the worker was cut off mid-review; the pool reported a
        timeout with a partial pane, the reply carried no verdict, and
        every merge blocked on a "malformed verdict" that was really a
        reviewer that never finished. At 900 s the reviewer was still
        reading the changed files, so the budget has to carry a full
        read of the diff with room to spare. At 1800 s the domain
        specialist was still reading them -- it made eighty tool calls
        at about twenty seconds each.
        """
        assert REVIEW_DISPATCH_TIMEOUT >= 3600

    def test_the_prompt_states_the_budget_the_reviewer_really_has(self) -> None:
        """The reviewer is told the budget that is real.

        The prompt used to say "about three minutes" and to claim the
        transport cut the reviewer off. Neither was true. The
        dispatch's budget is ``REVIEW_DISPATCH_TIMEOUT`` -- an hour --
        and the transport's read timeout is a *per-event* timeout that
        the server's heartbeats keep from firing; reviews in this repo
        have run to 855 s and 1168 s and finished.

        A prompt that states a budget three times too short makes a
        reviewer rush, and a reviewer that rushes writes a long reply
        to compensate -- which is what pushes it past the capture
        bound. So the number the prompt states has to be the number
        the dispatch enforces.
        """
        prompt = build_review_prompt("feat/x", "main", Path("/tmp"))

        assert f"{int(REVIEW_DISPATCH_TIMEOUT // 60)} minutes" in prompt
        assert "read only the files you need" in prompt

    def test_the_prompt_does_not_claim_a_cut_off_that_does_not_happen(self) -> None:
        """The prompt must not assert a cut-off that never fires.

        Telling a reviewer it will be torn down after three minutes
        makes it treat a full read of the diff as a luxury, and the
        verdict it then produces is the one the merge is judged on.
        """
        prompt = build_review_prompt("feat/x", "main", Path("/tmp"))

        assert "about three minutes" not in prompt
        assert "cut off after that" not in prompt

    def test_the_prompt_does_not_assert_an_unconfirmed_mechanism(self) -> None:
        """The prompt states a ceiling; it does not claim what enforces it.

        The client's httpx read timeout is 300 s on a quiet stream,
        and the server's dispatch heartbeat is a no-op for a client
        that sends no progress token -- which this one does not. So
        "the transport is not what cuts you off" was a specific claim
        about a mechanism that was never confirmed. What was measured
        is that the call survives: a call held open for 420 s came
        back with its payload intact.
        """
        prompt = build_review_prompt("feat/x", "main", Path("/tmp"))

        assert "the transport is not what cuts you off" not in prompt
        assert "do not plan on spending it" in prompt

    def test_the_constant_does_not_assert_the_mechanism_either(self) -> None:
        """The prompt and the constant it reads must not disagree.

        A reviewer caught the prompt claiming an hour while the
        constant's own comment said the transport cut a reviewer off
        and that "the budget the reviewer actually has is minutes, not
        an hour". Nothing reads that comment but a human, so the stale
        claim is pinned here.
        """
        import inspect

        from mahavishnu.core import merge_review_dispatcher

        source = inspect.getsource(merge_review_dispatcher)

        assert "minutes, not an hour" not in source

    def test_the_budget_is_stated_even_without_a_diff_summary(self) -> None:
        """The budget is a property of the dispatch, not the summary."""
        prompt = build_review_prompt("feat/x", "main", Path("/tmp"))

        assert "could not be summarized automatically" in prompt
        assert f"{int(REVIEW_DISPATCH_TIMEOUT // 60)} minutes" in prompt


class TestTheReplyBudget:
    """The prompt's reply budget has to match what the capture can hold.

    The reply is read back out of the worker's terminal pane. The
    prompt used to state a budget of "about 1,500 characters" and
    explain it as "the pool captures the last screenful of your
    terminal" -- which described the capture accurately at the time,
    but also told the reviewer to write a reply that would exactly
    fill a screenful. The capture now reads the scrollback, so the
    budget is larger; and the note length the prompt quotes was 600
    while the sanitizer caps a note at 500.
    """

    def test_the_note_length_the_prompt_gives_is_the_cap_that_is_enforced(self) -> None:
        """One source of truth for the note length.

        A reviewer that trusted the prompt's 600 characters could
        write a note that the sanitizer then truncated.
        """
        prompt = build_review_prompt("feat/x", "main", Path("/tmp"))

        assert f"under {MAX_NOTE_LENGTH} characters" in prompt

    def test_the_prompt_does_not_describe_the_capture_by_its_old_shape(self) -> None:
        """The prompt must not explain the budget by the capture's shape.

        It used to say the pool "captures the last screenful of your
        terminal". The capture no longer reads one screenful, and a
        prompt that describes it that way tells a reviewer its reply
        is cut at a screenful's worth -- which is the belief that
        produced the long replies. What the reviewer needs to know is
        that the read is bounded, and by how much.
        """
        prompt = build_review_prompt("feat/x", "main", Path("/tmp"))

        assert "captures the last screenful" not in prompt
        assert "the read is bounded" in prompt

    def test_the_prompt_still_asks_for_the_verdict_block_last(self) -> None:
        """The block stays last: the read-back is bounded at the end.

        The capture keeps the newest bytes, so a reply that runs past
        the bound loses its beginning. The verdict block is the one
        part of the reply that must never be the part that is lost.
        """
        prompt = build_review_prompt("feat/x", "main", Path("/tmp"))

        assert "verdict block LAST" in prompt

    def test_the_reply_budget_fits_what_the_smallest_capture_holds(self) -> None:
        """The advice has to fit a capture smaller than this repo's.

        The capture reads the pane's scrollback, so the reply could be
        far longer than the prompt's budget. The budget is the advice
        that keeps a review inside its budget, and it has to survive a
        capture that is smaller than the one this repo runs: the
        visible pane is 24 rows of 80 columns, and a reply past about
        that used to arrive with its opening cut off -- which reads as
        a malformed verdict and blocks the merge on a review that ran
        perfectly well.
        """
        assert REVIEW_REPLY_BUDGET_CHARS <= 24 * 80


class TestTheReviewPrompt:
    """The prompt has to bound the work, not just describe it.

    A reviewer that runs the test suite spends its whole budget there:
    the first reviewer on this branch spent ten of its fourteen minutes
    in ``pytest`` runs, over a suite the merge pipeline runs again as
    its own quality gate. The prompt says the suite is not the
    reviewer's job.
    """

    def test_the_prompt_keeps_the_suite_out_of_the_review(self) -> None:
        prompt = build_review_prompt("feat/x", "main", Path("/tmp"))
        assert "merge pipeline runs the quality gate" in prompt

    def test_the_prompt_names_the_runners_to_avoid(self) -> None:
        """Naming them is what stops the agent that runs gates by habit.

        The domain specialist's own agent definition tells it to run
        the quality gates, so "do not run the test suite" alone did not
        stop it: it ran five pytest invocations and burned the budget
        on the pipeline's own work.
        """
        prompt = build_review_prompt("feat/x", "main", Path("/tmp"))
        lowered = prompt.lower()
        assert "pytest" in lowered
        assert "crackerjack" in lowered

    def test_the_prompt_keeps_the_reviewer_read_only(self) -> None:
        prompt = build_review_prompt("feat/x", "main", Path("/tmp"))
        assert "do not modify" in prompt.lower()

    def test_the_prompt_says_how_to_run_the_version_control_commands(
        self,
    ) -> None:
        """A refused command leaves the review with nothing to judge.

        The reviewers run under the harness's permission check, which
        refuses a command that changes directory before a
        version-control command, and refuses a command it cannot check
        before running it -- a ``cd ... && git ...`` chain, a ``;``
        chain, or a shell variable. A reviewer's ``git diff`` was
        refused that way, and the reviewer had no diff to judge, so it
        replied without a verdict: an unreadable verdict, which is a
        block. The prompt has to say how to run the commands instead.
        """
        prompt = build_review_prompt("feat/x", "main", Path("/tmp"))
        lowered = prompt.lower()
        assert "no `cd` in front" in lowered
        assert "one command at a time" in lowered
        assert "no verdict at all" in lowered

    def test_the_prompt_still_asks_for_the_verdict_block(self) -> None:
        prompt = build_review_prompt("feat/x", "main", Path("/tmp"))
        assert "<verdict>" in prompt
        assert "decision: pass|needs_adjustment|block" in prompt

    def test_a_quoted_verdict_block_does_not_become_the_verdict(self) -> None:
        """A quote in the analysis is refused, not read as the answer.

        The prompt lets the reviewer put its analysis before the verdict
        block, and an analysis that quotes a line of code carries a
        literal ``<verdict>...</verdict>`` in it. A review of this
        branch quoted the integration test's own reply-builder line, and
        the parser took the quote as the verdict: the reviewer had said
        ``decision: pass``, and the merge read a note that was a
        fragment of Python.

        The reply is now refused rather than parsed. Two blocks that
        could each be the reviewer's own cannot be told apart, and
        picking either one can open the ensemble gate on a verdict
        nobody wrote -- so the reviewer is asked again, with a prompt
        that says what to change.
        """
        reply = (
            "The reply builder in the test reads\n"
            '    return "<verdict>decision: pass note: " + '
            'body[:REPLY_LENGTH] + "</verdict>"\n'
            "which is fine.\n"
            "<verdict>decision: needs_adjustment "
            "note: the capture still cuts the reply</verdict>"
        )

        verdict = parse_verdict(reply)

        assert verdict["decision"] == "unreadable"
        assert "more than one verdict block" in verdict["note"]
        assert "the capture still cuts the reply" not in verdict["note"]

    def test_a_verdict_block_with_no_known_decision_does_not_win(self) -> None:
        """Prose that opens a block without a decision is skipped.

        A reviewer that writes ``<verdict>`` in its analysis and does
        not name a decision in it would otherwise swallow the real
        block that follows, and the review would read as malformed.
        The block needs a decision right after the tag to match at all.
        """
        reply = (
            "The prompt shows a <verdict> block like this\n"
            "<verdict>decision: needs_adjustment note: the real one</verdict>"
        )

        verdict = parse_verdict(reply)

        assert verdict["decision"] == "needs_adjustment"
        assert verdict["note"] == "the real one"

    def test_a_typo_in_the_last_block_is_not_papered_over(self) -> None:
        """A decision the pipeline does not know is a malformed verdict.

        Reading an earlier block instead would report a quote as the
        reviewer's answer and hide the answer it did give -- and the
        review would pass on the strength of a line of code.
        """
        reply = (
            "<verdict>decision: pass note: an earlier quote</verdict>\n"
            "<verdict>decision: maybe</verdict>"
        )

        verdict = parse_verdict(reply)

        assert verdict["decision"] == "unreadable"
        assert "unknown decision" in verdict["note"]

    def test_the_prompt_bounds_the_reply_to_the_capture_window(self) -> None:
        """The reply has to fit inside the capture's bound.

        The capture reads the worker's terminal scrollback and keeps
        the newest bytes inside a fixed bound. A reply that runs past
        the bound arrives with its opening cut off, and the verdict
        cannot be parsed. So the reply has to be the block, and short
        enough to fit.
        """
        prompt = build_review_prompt("feat/x", "main", Path("/tmp"))
        assert "nothing outside it" in prompt.lower()
        assert f"under {MAX_NOTE_LENGTH} characters" in prompt
        assert f"under about {REVIEW_REPLY_BUDGET_CHARS:,} characters" in prompt

    def test_the_prompt_still_points_at_the_worktree(self) -> None:
        """Whichever branch the diff takes, the reviewer is sent to the tree."""
        prompt = build_review_prompt("feat/x", "main", Path("/tmp"))
        assert "Worktree: /tmp" in prompt
        assert "worktree path above" in prompt

    def test_the_prompt_pins_every_path_to_the_worktree(self) -> None:
        """The reviewer's shell starts in an isolated checkout.

        The pool launches the worker's CLI in the worktree it created
        for this review -- a different directory holding the same
        commit as the branch under review. It is no longer the server's
        working directory, so the prompt says so: a reviewer that
        reads a relative path would review whatever its shell happens
        to be in, so every path is spelled out.
        """
        prompt = build_review_prompt("feat/x", "main", Path("/tmp"))
        assert "isolated checkout of the branch under review" in prompt
        assert "absolute path under the worktree path above" in prompt

    def test_the_prompt_requires_the_verdict_block_last(self) -> None:
        """The capture keeps the tail, so the block has to be at the end.

        The capture reads the worker's terminal scrollback and keeps
        the newest bytes within its bound. A verdict block written
        before that cut is simply gone, so the block must be the last
        thing the reviewer writes.
        """
        prompt = build_review_prompt("feat/x", "main", Path("/tmp"))
        assert "verdict block LAST" in prompt
        assert "before it, never after it" in prompt


class TestTheRepositoryTokenRoundTrips:
    """The prompt's repository token and the pool's reader agree.

    The cross-repo fix is a seam between two sides: the merge pipeline
    writes the repository into the prompt, and the pool reads it back
    out to know where to fork the reviewer's worktree. A test on
    either side alone would pass while the seam was broken — and the
    seam is the whole fix. A merge reviewing a branch in another
    repository asked for a worktree of a branch that did not exist
    there, and every cross-repo merge died at stage 2.
    """

    @pytest.mark.asyncio
    async def test_the_token_the_prompt_writes_is_the_one_the_pool_reads(
        self, tmp_path: Path
    ) -> None:
        from mahavishnu.mcp.tools.pool_tools import _resolve_repo_nickname

        repo = tmp_path / "crackerjack"
        repo.mkdir()

        prompt = build_review_prompt("feat/x", "main", tmp_path, repo)

        assert f"Repository: {repo}/.git" in prompt
        nickname = await _resolve_repo_nickname(prompt)
        assert Path(nickname) == repo

    def test_without_a_repository_the_prompt_names_none(self) -> None:
        """The prompt says nothing about a repository it was not told."""
        prompt = build_review_prompt("feat/x", "main", Path("/tmp"))

        assert "Repository:" not in prompt


def _git_env(tmp_path: Path) -> dict[str, str]:
    return {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
        "PATH": "/usr/bin:/bin:/usr/local/bin",
        "HOME": str(tmp_path),
    }


def _run_git(repo: Path, env: dict[str, str], *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    return result.stdout.strip()


def _make_sweep_repo(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """A git repo with a ``feature`` branch changing two files off ``main``."""
    repo = tmp_path / "repo"
    repo.mkdir()
    env = _git_env(tmp_path)
    _run_git(repo, env, "init", "-q", "-b", "main")
    (repo / "a.txt").write_text("one\n")
    _run_git(repo, env, "add", "-A")
    _run_git(repo, env, "commit", "-q", "-m", "base")
    _run_git(repo, env, "checkout", "-q", "-b", "feature")
    (repo / "a.txt").write_text("one\ntwo\n")
    (repo / "b.txt").write_text("new\n")
    _run_git(repo, env, "add", "-A")
    _run_git(repo, env, "commit", "-q", "-m", "work")
    return repo, env


@pytest.mark.req(["REQ-REVECON-003"])
class TestTheReviewSweepList:
    """A branch carries a sweep list a reviewer can trust (B5)."""

    def test_the_prompt_builder_writes_a_sweep_list_anchored_to_the_commit(
        self, tmp_path: Path
    ) -> None:
        repo, env = _make_sweep_repo(tmp_path)
        head = _run_git(repo, env, "rev-parse", "feature")

        prompt = build_review_prompt("feature", "main", repo)

        state = merge_to_main.read_review_state(repo)
        assert state is not None
        sweep = state[REVIEW_STATE_SWEEP_LIST_KEY]
        assert sweep["anchor_commit"] == head
        assert sweep["base"] == "main"
        assert sweep["branch"] == "feature"
        assert "a.txt" in sweep["covered_files"]
        assert "b.txt" in sweep["covered_files"]
        assert sweep["created_at"].endswith("Z")
        assert head in prompt
        assert "b.txt" in prompt
        assert SWEEP_LIST_FENCE_START in prompt
        assert "re-derive the whole diff" in prompt

    def test_build_sweep_list_bounds_covered_files_like_the_diff_summary(
        self, tmp_path: Path
    ) -> None:
        from mahavishnu.core.merge_review_dispatcher import MAX_DIFF_FILES

        repo, env = _make_sweep_repo(tmp_path)
        for index in range(MAX_DIFF_FILES + 2):
            (repo / f"extra-{index}.txt").write_text(f"{index}\n")
        _run_git(repo, env, "add", "-A")
        _run_git(repo, env, "commit", "-q", "-m", "many files")

        sweep = build_sweep_list("feature", "main", repo)

        assert sweep["truncated"] is True
        assert sweep["total_files"] > MAX_DIFF_FILES
        assert len(sweep["covered_files"]) == MAX_DIFF_FILES + 1
        assert sweep["covered_files"][-1].endswith("more files)")

    def test_a_prompt_renders_the_recorded_truncated_list_without_double_truncating(
        self, tmp_path: Path
    ) -> None:
        from mahavishnu.core.merge_review_dispatcher import MAX_DIFF_FILES

        repo, env = _make_sweep_repo(tmp_path)
        for index in range(MAX_DIFF_FILES + 2):
            (repo / f"extra-{index}.txt").write_text(f"{index}\n")
        _run_git(repo, env, "add", "-A")
        _run_git(repo, env, "commit", "-q", "-m", "many files")
        sweep = build_sweep_list("feature", "main", repo)
        assert sweep["truncated"] is True

        prompt = build_review_prompt("feature", "main", repo, sweep_list=sweep)

        expected = f"... ({sweep['total_files'] - MAX_DIFF_FILES} more files)"
        assert expected in prompt
        assert prompt.count("more files)") == 1
        assert "record of what was already examined" not in prompt

    def test_a_sweep_list_built_for_another_base_is_not_trusted(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mahavishnu.core import merge_review_dispatcher

        repo, _env = _make_sweep_repo(tmp_path)
        calls: list[tuple[str, str]] = []

        def fake_diff_context(branch: str, base: str, worktree_root: Path) -> str:
            calls.append((branch, base))
            return "DIFF"

        monkeypatch.setattr(
            merge_review_dispatcher, "collect_diff_context", fake_diff_context
        )
        sweep = build_sweep_list("feature", "main", repo)
        wrong = dict(sweep, base="other-base")

        prompt = build_review_prompt("feature", "main", repo, sweep_list=wrong)

        assert calls == [("feature", "main")]
        assert "DIFF" in prompt

    def test_a_recorded_sweep_list_for_another_branch_is_not_trusted(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mahavishnu.core import merge_review_dispatcher

        repo, _env = _make_sweep_repo(tmp_path)
        sweep = build_sweep_list("feature", "main", repo)
        merge_to_main.record_review_sweep_list(repo, dict(sweep, branch="other"))
        calls: list[tuple[str, str]] = []

        def fake_diff_context(branch: str, base: str, worktree_root: Path) -> str:
            calls.append((branch, base))
            return "DIFF"

        monkeypatch.setattr(
            merge_review_dispatcher, "collect_diff_context", fake_diff_context
        )

        prompt = build_review_prompt("feature", "main", repo)

        assert calls == [("feature", "main")]
        assert "DIFF" in prompt
        state = merge_to_main.read_review_state(repo)
        assert state is not None
        assert state[REVIEW_STATE_SWEEP_LIST_KEY]["branch"] == "feature"

    def test_a_prompt_handed_a_sweep_list_does_not_re_derive_the_diff(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mahavishnu.core import merge_review_dispatcher

        repo, env = _make_sweep_repo(tmp_path)
        head = _run_git(repo, env, "rev-parse", "feature")
        calls: list[tuple[str, str, Path]] = []

        def fake_diff_context(branch: str, base: str, worktree_root: Path) -> str:
            calls.append((branch, base, worktree_root))
            return "SHOULD NOT BE CALLED"

        monkeypatch.setattr(
            merge_review_dispatcher, "collect_diff_context", fake_diff_context
        )
        handed = {
            "anchor_commit": head,
            "base": "main",
            "branch": "feature",
            "covered_files": ["b.txt"],
            "created_at": "2026-12-23T00:00:00Z",
        }

        prompt = build_review_prompt("feature", "main", repo, sweep_list=handed)

        assert calls == []
        assert head in prompt
        assert "b.txt" in prompt
        assert SWEEP_LIST_FENCE_START in prompt
        assert "re-derive the whole diff" in prompt
        assert "Diffstat:" not in prompt
        assert merge_to_main.read_review_state(repo) is None

    def test_a_prompt_with_no_sweep_list_derives_the_diff_as_before(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mahavishnu.core import merge_review_dispatcher

        repo, env = _make_sweep_repo(tmp_path)
        head = _run_git(repo, env, "rev-parse", "feature")
        calls: list[tuple[str, str]] = []
        original = merge_review_dispatcher.collect_diff_context

        def spy(branch: str, base: str, worktree_root: Path) -> str:
            calls.append((branch, base))
            return original(branch, base, worktree_root)

        monkeypatch.setattr(merge_review_dispatcher, "collect_diff_context", spy)

        prompt = build_review_prompt("feature", "main", repo)

        assert calls == [("feature", "main")]
        assert "Diffstat:" in prompt
        assert "b.txt" in prompt
        state = merge_to_main.read_review_state(repo)
        assert state is not None
        assert state[REVIEW_STATE_SWEEP_LIST_KEY]["anchor_commit"] == head

    def test_a_second_round_reads_the_sweep_list_the_first_round_wrote(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mahavishnu.core import merge_review_dispatcher

        repo, env = _make_sweep_repo(tmp_path)
        head = _run_git(repo, env, "rev-parse", "feature")
        build_review_prompt("feature", "main", repo)
        record_review_round(
            repo,
            generalist="qa-strategist",
            ephemeral_branch="feature",
            base="main",
            current_stage="stage_2_review",
            reviewers_invoked=[],
            verdict="iterate",
        )
        state = merge_to_main.read_review_state(repo)
        assert state is not None
        assert state[REVIEW_STATE_SWEEP_LIST_KEY]["anchor_commit"] == head

        calls: list[tuple[str, str]] = []

        def fake_diff_context(branch: str, base: str, worktree_root: Path) -> str:
            calls.append((branch, base))
            return "SHOULD NOT BE CALLED"

        monkeypatch.setattr(
            merge_review_dispatcher, "collect_diff_context", fake_diff_context
        )

        prompt = build_review_prompt("feature", "main", repo)

        assert calls == []
        assert head in prompt
        assert "re-derive the whole diff" in prompt
        assert "Diffstat:" not in prompt

    def test_a_stale_sweep_list_anchor_forces_a_fresh_list(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mahavishnu.core import merge_review_dispatcher

        repo, env = _make_sweep_repo(tmp_path)
        old_head = _run_git(repo, env, "rev-parse", "feature")
        build_review_prompt("feature", "main", repo)

        (repo / "c.txt").write_text("more\n")
        _run_git(repo, env, "add", "-A")
        _run_git(repo, env, "commit", "-q", "-m", "more work")
        new_head = _run_git(repo, env, "rev-parse", "feature")
        assert new_head != old_head
        calls: list[tuple[str, str]] = []
        original = merge_review_dispatcher.collect_diff_context

        def spy(branch: str, base: str, worktree_root: Path) -> str:
            calls.append((branch, base))
            return original(branch, base, worktree_root)

        monkeypatch.setattr(merge_review_dispatcher, "collect_diff_context", spy)

        prompt = build_review_prompt("feature", "main", repo)

        assert calls == [("feature", "main")]
        assert "Diffstat:" in prompt
        state = merge_to_main.read_review_state(repo)
        assert state is not None
        sweep = state[REVIEW_STATE_SWEEP_LIST_KEY]
        assert sweep["anchor_commit"] == new_head
        assert sweep["anchor_commit"] != old_head
        assert "c.txt" in sweep["covered_files"]

    def test_a_non_git_worktree_writes_no_sweep_list_artifact(
        self, tmp_path: Path
    ) -> None:
        prompt = build_review_prompt("feature", "main", tmp_path)

        assert "could not be summarized automatically" in prompt
        assert SWEEP_LIST_FENCE_START not in prompt
        assert not (tmp_path / ".review-state.json").exists()
        assert not (tmp_path / ".review-state.lock").exists()


class _PoolClient:
    """A ``CommonMCPClient`` stand-in that answers the pool tools.

    It models what the server does: a successful spawn puts the new
    pool in the listing, so the next list call reports a pool that
    can honour a working directory.
    """

    def __init__(self, pools: list[dict[str, Any]]) -> None:
        self._pools = pools
        #: Every tool call made, so a test can assert what the
        #: dispatcher asked the server for.
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        return None

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> _CallResult:
        self.calls.append((name, arguments))
        if name == "mahavishnu_pool_list":
            return _CallResult(json.dumps(self._pools))
        self._pools.append(
            {
                "name": arguments.get("name"),
                "supports_working_directory": True,
            }
        )
        return _CallResult(json.dumps({"status": "spawned"}))


class TestTheReviewPoolIsProvisioned:
    """Isolation needs a pool that can honour a working directory.

    Only a one-shot SHELL worker starts its session when the task
    arrives, so it can start *in* the worktree. The auto-spawned pool
    is a pre-spawned shepherd pool, which cannot — so a merge that
    asked for isolation found no pool able to honour the directory and
    every merge stopped at stage 2 with an instruction to spawn one by
    hand. The pipeline knows it needs the capability, so the pipeline
    provides it.
    """

    @pytest.mark.asyncio
    async def test_the_review_pool_is_spawned_when_it_is_not_registered(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = _PoolClient([{"name": "default", "supports_working_directory": False}])
        monkeypatch.setattr(
            "mcp_common.clients.common_mcp_client.CommonMCPClient",
            lambda **kwargs: client,
        )

        assert await ensure_review_pool_async() is True

        spawns = [c for c in client.calls if c[0] == "mahavishnu_pool_spawn"]
        assert len(spawns) == 1
        _name, args = spawns[0]
        assert args["name"] == "merge-review"
        assert args["worker_type"] == "terminal-claude"

    @pytest.mark.asyncio
    async def test_a_registered_review_pool_is_left_alone(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The pool is created once, not once per merge."""
        client = _PoolClient(
            [{"name": "merge-review", "supports_working_directory": True}]
        )
        monkeypatch.setattr(
            "mcp_common.clients.common_mcp_client.CommonMCPClient",
            lambda **kwargs: client,
        )

        assert await ensure_review_pool_async() is True

        assert [c for c in client.calls if c[0] == "mahavishnu_pool_spawn"] == []

    @pytest.mark.asyncio
    async def test_the_check_is_by_name_not_by_capability(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The client does not need the server to report the capability.

        The capability belongs to the server, which is where the
        routing happens. A client that had to read a capability field
        would break against a server that does not carry it, and the
        merge would stop at stage 2 for a reason that has nothing to
        do with the code being merged.
        """
        client = _PoolClient([{"name": "merge-review"}])
        monkeypatch.setattr(
            "mcp_common.clients.common_mcp_client.CommonMCPClient",
            lambda **kwargs: client,
        )

        assert await ensure_review_pool_async() is True

        assert [c for c in client.calls if c[0] == "mahavishnu_pool_spawn"] == []

    @pytest.mark.asyncio
    async def test_a_server_that_cannot_be_reached_does_not_raise(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The dispatch that follows reports the real error.

        A provisioning failure that masked the dispatch's own error
        would replace the reason with a misleading one.
        """

        class _Broken:
            async def __aenter__(self) -> Self:
                raise RuntimeError("the server is down")

            async def __aexit__(self, *exc_info: object) -> None:
                return None

            async def call_tool(
                self, name: str, arguments: dict[str, Any]
            ) -> _CallResult:
                raise RuntimeError("the server is down")

        monkeypatch.setattr(
            "mcp_common.clients.common_mcp_client.CommonMCPClient",
            lambda **kwargs: _Broken(),
        )

        assert await ensure_review_pool_async() is False

    @pytest.mark.asyncio
    async def test_a_client_construction_error_does_not_raise(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A bad URL (ValueError) is a provisioning failure, not a crash."""

        def _bad_client(**kwargs: Any) -> Any:
            raise ValueError("scheme 'ftp' is not allowed")

        monkeypatch.setattr(
            "mcp_common.clients.common_mcp_client.CommonMCPClient", _bad_client
        )

        assert await ensure_review_pool_async() is False

    @pytest.mark.asyncio
    async def test_an_unexpected_error_propagates(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An error outside the MCP/HTTP set is a programming error."""

        class _Buggy:
            async def __aenter__(self) -> Self:
                raise ZeroDivisionError("bug")

            async def __aexit__(self, *exc_info: object) -> None:
                return None

            async def call_tool(
                self, name: str, arguments: dict[str, Any]
            ) -> _CallResult:
                raise AssertionError("not reached")

        monkeypatch.setattr(
            "mcp_common.clients.common_mcp_client.CommonMCPClient",
            lambda **kwargs: _Buggy(),
        )

        with pytest.raises(ZeroDivisionError, match="bug"):
            await ensure_review_pool_async()

    def test_sync_wrapper_turns_nested_loop_into_false(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``asyncio.run`` refusing a running loop is a provisioning failure."""

        def _nested_run(coro: Any, *args: Any, **kwargs: Any) -> Any:
            coro.close()
            raise RuntimeError("asyncio.run() cannot be called from a running loop")

        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher.asyncio.run", _nested_run
        )

        assert ensure_review_pool() is False

    def test_sync_wrapper_propagates_unexpected_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An error outside the asyncio.run set is a programming error."""

        async def _buggy(**kwargs: Any) -> bool:
            raise ZeroDivisionError("bug")

        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher.ensure_review_pool_async", _buggy
        )

        with pytest.raises(ZeroDivisionError, match="bug"):
            ensure_review_pool()


class TestTheProvisioningOutcomeIsChecked:
    """The spawn tool reports failure as data, not as an exception.

    ``mahavishnu_pool_spawn`` never raises: it returns
    ``{"status": "failed", "error": "..."}``. A provisioning step that
    ignored that data would report success for a pool that was never
    created, and the operator would then be told to spawn one by hand
    — advice the pipeline had already tried.
    """

    @pytest.mark.asyncio
    async def test_a_failed_spawn_is_not_reported_as_provisioned(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The spawn's own reason survives, and success is not claimed.

        The failure the operator has to act on is the spawn's, not a
        later, vaguer one. Logging "provisioned" for a pool that was
        never created would send them looking in the wrong place.
        """

        class _FailingSpawn(_PoolClient):
            async def call_tool(
                self, name: str, arguments: dict[str, Any]
            ) -> _CallResult:
                self.calls.append((name, arguments))
                if name == "mahavishnu_pool_list":
                    return _CallResult(json.dumps([]))
                return _CallResult(
                    json.dumps({"status": "failed", "error": "no capacity"})
                )

        client = _FailingSpawn([])
        monkeypatch.setattr(
            "mcp_common.clients.common_mcp_client.CommonMCPClient",
            lambda **kwargs: client,
        )

        with caplog.at_level(logging.WARNING):
            assert await ensure_review_pool_async() is False

        assert "no capacity" in caplog.text, "the spawn's reason was lost"
        assert "provisioned the" not in caplog.text, "success was claimed"

    @pytest.mark.asyncio
    async def test_a_pool_of_that_name_in_the_wrong_form_is_the_servers_refusal(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The client cannot tell, so the server refuses and says so.

        A pool named ``merge-review`` that cannot honour a directory
        is a real state — the operator may have created it as a
        shepherd pool. The client cannot see that, but the server can,
        and the server's refusal names the pool and the remedy. What
        the client must not do is report success it did not verify.
        """

        class _IncapablePool(_PoolClient):
            async def call_tool(
                self, name: str, arguments: dict[str, Any]
            ) -> _CallResult:
                self.calls.append((name, arguments))
                if name == "mahavishnu_pool_list":
                    return _CallResult(
                        json.dumps(
                            [
                                {
                                    "name": "merge-review",
                                    "supports_working_directory": False,
                                }
                            ]
                        )
                    )
                return _CallResult(json.dumps({"status": "exists"}))

        client = _IncapablePool([])
        monkeypatch.setattr(
            "mcp_common.clients.common_mcp_client.CommonMCPClient",
            lambda **kwargs: client,
        )

        # The pool exists, so the client has nothing to provision and
        # does not claim to have provisioned anything.
        assert await ensure_review_pool_async() is True


class TestTheRefusalLabelsAreTheOnesTheCodeEmits:
    """A dashboard query written from the docs has to match.

    The counter's reason labels are documented in the metrics module
    and cited by the runbook. They drifted from the code once already:
    the comment said ``repo_unresolved`` and ``repo_not_authorized``
    while the code emitted ``unresolved`` and ``not_authorized``, so
    two of the five labels never appeared on the counter the runbook
    told the on-call engineer to read.
    """

    def test_the_documented_labels_are_the_emitted_ones(self) -> None:
        from mahavishnu.core import _producer_metrics
        from mahavishnu.mcp.tools.pool_tools import (
            REPO_NOT_A_GIT_REPO,
            REPO_NOT_AUTHORIZED,
            REPO_SETTINGS_UNAVAILABLE,
            REPO_UNRESOLVED,
        )

        emitted = {
            REPO_UNRESOLVED,
            REPO_NOT_AUTHORIZED,
            REPO_NOT_A_GIT_REPO,
            REPO_SETTINGS_UNAVAILABLE,
            "no_capable_pool",
            "pool_cannot_honour_cwd",
        }
        source = Path(_producer_metrics.__file__).read_text()

        for label in emitted:
            assert f"#     {label} " in source, (
                f"{label!r} is emitted but not documented in the metrics module"
            )

    def test_the_runbook_cites_only_emitted_labels(self) -> None:
        from pathlib import Path as _Path

        from mahavishnu.mcp.tools.pool_tools import (
            REPO_NOT_A_GIT_REPO,
            REPO_NOT_AUTHORIZED,
            REPO_SETTINGS_UNAVAILABLE,
            REPO_UNRESOLVED,
        )

        emitted = {
            REPO_UNRESOLVED,
            REPO_NOT_AUTHORIZED,
            REPO_NOT_A_GIT_REPO,
            REPO_SETTINGS_UNAVAILABLE,
            "no_capable_pool",
            "pool_cannot_honour_cwd",
        }
        runbook = _Path("docs/runbooks/WORKTREE_ISOLATION.md").read_text()

        for label in emitted:
            assert f'reason="{label}"' in runbook, (
                f"{label!r} is emitted but the runbook does not cite it"
            )


class _FakeHttpClient:
    """An httpx client stand-in that records the timeout it was built with."""

    def __init__(self, *, timeout: Any = None, **kwargs: Any) -> None:
        captured_timeouts.append(timeout)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        return None


class _FakeSession:
    """An MCP session stand-in."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        return None

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        return None

    async def initialize(self) -> None:
        return None

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> str:
        called_tools.append(name)
        return "ok"


class _FakeStreams:
    """The transport's stand-in: it yields the two streams, and nothing else."""

    def __init__(self, value: Any) -> None:
        self._value = value

    async def __aenter__(self) -> Any:
        return self._value

    async def __aexit__(self, *exc_info: object) -> None:
        return None


#: The timeouts the fake HTTP clients were built with, and the tools
#: the fake sessions were asked for.
captured_timeouts: list[Any] = []
called_tools: list[str] = []


def _patch_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the transport and the SDK's client stand-ins."""

    def _fake_transport(url: str, *, http_client: Any = None, **kwargs: Any) -> Any:
        return _FakeStreams((object(), object()))

    monkeypatch.setattr("httpx2.AsyncClient", _FakeHttpClient)
    monkeypatch.setattr(
        "mcp.client.streamable_http.streamable_http_client", _fake_transport
    )
    monkeypatch.setattr("mcp.client.session.ClientSession", _FakeSession)


class TestTheTransportCarriesTheBudget:
    """The call must last as long as the review does.

    The MCP SDK builds its default HTTP client with a 300 s read
    timeout, and the shared client only hands its own ``timeout`` to
    that client when the server requires a token. A review dispatch is
    idle for minutes while the reviewer reads the diff and thinks, and
    an idle stream is exactly what a read timeout cuts: the call comes
    back with no reply and the review reads as a malformed verdict
    rather than as a reviewer that ran out of time.

    Measured: a dispatch whose worker slept 420 s was cut at 324 s,
    before the work was done.
    """

    @pytest.fixture(autouse=True)
    def _reset(self) -> None:
        captured_timeouts.clear()
        called_tools.clear()

    async def test_the_read_timeout_is_the_one_the_caller_asked_for(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The transport is built with the budget, not with a default."""
        _patch_transport(monkeypatch)

        result = await _call_tool_over_http(
            "http://localhost:8680/mcp",
            "mahavishnu_pool_route_execute",
            {"prompt": "review this"},
            read_timeout=3600.0,
        )

        assert result == "ok"
        assert called_tools == ["mahavishnu_pool_route_execute"]
        assert captured_timeouts, "the transport was built with no timeout"
        timeout = captured_timeouts[0]
        assert timeout.read == 3600.0, (
            "the read timeout is the budget the review was given"
        )

    async def test_the_transport_does_not_fall_back_to_the_sdk_default(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The SDK's 300 s default must not be what a review runs on."""
        import mcp.shared._httpx_utils as httpx_utils

        _patch_transport(monkeypatch)

        await _call_tool_over_http(
            "http://localhost:8680/mcp",
            "mahavishnu_pool_route_execute",
            {},
            read_timeout=REVIEW_DISPATCH_TIMEOUT,
        )

        assert captured_timeouts[0].read == REVIEW_DISPATCH_TIMEOUT
        assert captured_timeouts[0].read != httpx_utils.MCP_DEFAULT_SSE_READ_TIMEOUT


#: A Claude Code stream-json result event, as the pool captures it.
#:
#: The field names are the stream's own, read from the installed Claude
#: Agent SDK's wire parser
#: (``claude_agent_sdk/_internal/message_parser.py``, case ``"result"``:
#: ``duration_ms``, ``duration_api_ms``, ``is_error``, ``num_turns``,
#: ``session_id``, ``subtype``, and the optional ``total_cost_usd``,
#: ``usage`` and ``result``), and corroborated by the bundled CLI's own
#: strings. Nothing here is named from memory.
RESULT_EVENT = json.dumps(
    {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "duration_ms": 41235,
        "duration_api_ms": 39870,
        "num_turns": 12,
        "session_id": "6f0a2c1e-0f1e-4c9a-9f3d-2b7c1d0a5e11",
        "total_cost_usd": 0.4213,
        "usage": {
            "input_tokens": 15234,
            "output_tokens": 2211,
            "cache_creation_input_tokens": 2048,
            "cache_read_input_tokens": 8192,
        },
        "result": "<verdict>\ndecision: pass\nnote: smoke test\n</verdict>",
    }
)

#: The same capture, cut short inside its result event: the pane keeps
#: the newest 64 KB, so a long reply loses the head of the line and the
#: line no longer parses as an event.
TRUNCATED_RESULT_EVENT = RESULT_EVENT[len(RESULT_EVENT) // 2 :]

#: The other way a capture is cut short -- the line still opens as an
#: event and the pane ends before the event does.
TAIL_CUT_RESULT_EVENT = RESULT_EVENT[: len(RESULT_EVENT) // 2]

#: A worker that is not Claude Code: one JSON envelope of its own
#: protocol, with no ``"type": "result"`` event in it at all.
FOREIGN_EVENT = json.dumps(
    {
        "event": "completed",
        "output": "<verdict>decision: pass note: ok</verdict>",
    }
)


@pytest.mark.req(["REQ-REVECON-001"])
class TestTheDispatchRecordsWhatItCost:
    """A dispatch's record carries its usage, cost, duration and turns.

    Before this the reply path read only the event's ``result`` field
    and parsed past everything else, so every efficiency claim about a
    review was an anecdote. A measurement that was not taken is
    recorded as ``None`` -- never as ``0``, which would read as a
    dispatch that cost nothing.
    """

    def test_a_recorded_result_event_carries_all_four_fields(self) -> None:
        cost = parse_review_cost(RESULT_EVENT)

        assert cost.usage == {
            "input_tokens": 15234,
            "output_tokens": 2211,
            "cache_creation_input_tokens": 2048,
            "cache_read_input_tokens": 8192,
        }
        assert cost.total_cost_usd == 0.4213
        assert cost.duration_ms == 41235
        assert cost.num_turns == 12

    def test_a_truncated_capture_measures_nothing(self) -> None:
        cost = parse_review_cost(TRUNCATED_RESULT_EVENT)

        assert cost.usage is None
        assert cost.total_cost_usd is None
        assert cost.duration_ms is None
        assert cost.num_turns is None

    def test_an_event_cut_at_the_tail_measures_nothing(self) -> None:
        """A line that opens as an event and stops is not half-read.

        The line parses as nothing, so no field is read from it: a
        partially-read event would report a cost the dispatch never
        finished incurring.
        """
        cost = parse_review_cost(TAIL_CUT_RESULT_EVENT)

        assert cost.usage is None
        assert cost.total_cost_usd is None
        assert cost.duration_ms is None
        assert cost.num_turns is None

    def test_a_worker_that_is_not_claude_code_measures_nothing(self) -> None:
        """A stream that carries no result event says nothing about cost.

        A worker that is not Claude Code emits its own protocol: one
        JSON envelope of its own shape, with no ``"type": "result"``
        event in it at all. Nothing there measures anything, so the
        cost is absent -- and a guess is worse than an absence, because
        it reads as a measurement.
        """
        cost = parse_review_cost(FOREIGN_EVENT)

        assert cost.usage is None
        assert cost.total_cost_usd is None
        assert cost.duration_ms is None
        assert cost.num_turns is None

    def test_an_empty_usage_is_not_a_measurement(self) -> None:
        """``"usage": {}`` says the event carried no usage at all.

        Carried as a measured ``{}``, it reads as a measurement of
        zero tokens -- which is exactly what a later sum over it
        computes -- and it prints as ``usage={}`` beside a dispatch
        that really did spend tokens. An empty mapping is an absence,
        so it is read as one.
        """
        event = json.dumps(
            {
                "type": "result",
                "result": "<verdict>decision: pass note: ok</verdict>",
                "usage": {},
                "num_turns": 3,
            }
        )

        cost = parse_review_cost(event)

        assert cost.usage is None
        assert cost.num_turns == 3

    def test_a_field_the_event_does_not_carry_is_none_not_zero(self) -> None:
        event = json.dumps(
            {
                "type": "result",
                "result": "<verdict>decision: pass note: ok</verdict>",
                "num_turns": 3,
            }
        )

        cost = parse_review_cost(event)

        assert cost.num_turns == 3
        assert cost.usage is None
        assert cost.total_cost_usd is None
        assert cost.duration_ms is None

    def test_the_last_result_event_is_the_one_measured(self) -> None:
        """A capture that ran more than one turn carries one event per turn."""
        first = json.dumps(
            {"type": "result", "result": "first", "num_turns": 1, "duration_ms": 10}
        )
        second = json.dumps(
            {"type": "result", "result": "second", "num_turns": 2, "duration_ms": 20}
        )

        cost = parse_review_cost(f"{first}\n{second}")

        assert cost.num_turns == 2
        assert cost.duration_ms == 20

    @pytest.mark.asyncio
    async def test_the_reply_carries_the_cost_without_changing_the_verdict(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        envelope = _envelope(RESULT_EVENT)
        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher._call_tool_over_http",
            _fake_call(envelope),
        )

        reply = await dispatch_review_async("python-pro", "review this")

        assert isinstance(reply, DispatchReply)
        verdict = parse_verdict(reply.text)
        assert verdict["decision"] == "pass"
        assert verdict["note"] == "smoke test"
        assert reply.cost is not None
        assert reply.cost.num_turns == 12
        assert reply.cost.duration_ms == 41235
        assert reply.cost.total_cost_usd == 0.4213
        assert reply.cost.usage is not None
        assert reply.cost.usage["input_tokens"] == 15234


class TestTheReviewRecordCarriesWhatItCost:
    """``run_review``'s per-reviewer record carries the measurement."""

    def test_a_dispatch_with_a_result_event_is_measured(self) -> None:
        def dispatcher(agent: str, prompt: str) -> str:
            return DispatchReply(
                "<verdict>decision: pass note: ok</verdict>",
                parse_review_cost(RESULT_EVENT),
            )

        records = run_review(
            "python-pro", ["generalist"], "prompt", dispatcher, attempts=1
        )

        assert len(records) == 3
        for record in records:
            assert record["usage"] == {
                "input_tokens": 15234,
                "output_tokens": 2211,
                "cache_creation_input_tokens": 2048,
                "cache_read_input_tokens": 8192,
            }
            assert record["total_cost_usd"] == 0.4213
            assert record["duration_ms"] == 41235
            assert record["num_turns"] == 12
            assert record["decision"] == "pass"

    def test_a_truncated_capture_records_none_for_every_field(self) -> None:
        def dispatcher(agent: str, prompt: str) -> str:
            return DispatchReply(
                "<verdict>decision: pass note: ok</verdict>",
                parse_review_cost(TRUNCATED_RESULT_EVENT),
            )

        records = run_review(
            "python-pro", ["generalist"], "prompt", dispatcher, attempts=1
        )

        for record in records:
            assert record["usage"] is None
            assert record["total_cost_usd"] is None
            assert record["duration_ms"] is None
            assert record["num_turns"] is None

    def test_a_dispatcher_that_measures_nothing_records_none(self) -> None:
        """A plain ``str`` reply carries no measurement, and none is invented."""

        def dispatcher(agent: str, prompt: str) -> str:
            return "<verdict>decision: pass note: ok</verdict>"

        records = run_review(
            "python-pro", ["generalist"], "prompt", dispatcher, attempts=1
        )

        for record in records:
            assert record["usage"] is None
            assert record["total_cost_usd"] is None
            assert record["duration_ms"] is None
            assert record["num_turns"] is None


def _cost_record(
    agent: str,
    *,
    usage: dict[str, Any] | None = None,
    total_cost_usd: float | None = None,
    duration_ms: int | None = None,
    num_turns: int | None = None,
) -> dict[str, Any]:
    """A reviewer's record, shaped as ``run_review`` builds it."""
    return {
        "agent": agent,
        "decision": "pass",
        "note": "ok",
        "elapsed_s": "1.0",
        "usage": usage,
        "total_cost_usd": total_cost_usd,
        "duration_ms": duration_ms,
        "num_turns": num_turns,
    }


class TestTheCostIsFormattedForTheOperator:
    """The operator's side of the record: what each dispatch cost.

    This is the one place a ``0`` could reach a reader. The record
    carries ``None`` for a field that was not measured, and the line
    the operator reads has to say the same thing: a ``0`` there reads
    as a dispatch that cost nothing, which is a different fact from a
    dispatch that measured nothing -- and only one of them is an
    efficiency claim.
    """

    def test_every_measured_field_is_printed(self) -> None:
        text = _format_review_costs(
            [
                _cost_record(
                    "python-pro",
                    usage={"input_tokens": 15234},
                    total_cost_usd=0.4213,
                    duration_ms=41235,
                    num_turns=12,
                )
            ]
        )

        assert text is not None
        assert "python-pro" in text
        assert "duration_ms=41235" in text
        assert "num_turns=12" in text
        assert "total_cost_usd=0.4213" in text
        assert 'usage={"input_tokens": 15234}' in text
        assert "=-" not in text

    def test_an_unmeasured_field_is_printed_as_a_dash(self) -> None:
        """The fields the event did not carry are dashes, not zeroes."""
        text = _format_review_costs(
            [
                _cost_record(
                    "python-pro",
                    usage={"input_tokens": 15234},
                    num_turns=12,
                )
            ]
        )

        assert text is not None
        assert 'usage={"input_tokens": 15234}' in text
        assert "num_turns=12" in text
        assert "total_cost_usd=-" in text
        assert "duration_ms=-" in text
        assert "=0" not in text

    def test_nothing_measured_prints_nothing(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """No reviewer measured anything, so the operator reads nothing.

        A line of dashes would say that every reviewer cost nothing,
        which is a claim nobody made. The function returns ``None``
        and the caller prints only what it is given, so nothing is
        printed at all.
        """
        text = _format_review_costs([_cost_record("python-pro")])

        assert text is None
        assert capsys.readouterr().err == ""

    def test_an_empty_usage_reads_as_unmeasured(self) -> None:
        """An empty ``usage`` is an absence, not a measurement of zero."""
        text = _format_review_costs([_cost_record("python-pro", usage={}, num_turns=3)])

        assert text is not None
        assert "num_turns=3" in text
        assert "usage=-" in text


class TestTheCostSurvivesTheProductionChain:
    """The measurement survives the chain production actually runs.

    Production does not call ``dispatch_review_async``: it calls
    ``dispatch_review`` (the sync wrapper), through
    ``_default_dispatcher``, into ``run_review``.

    The reply used to be a ``str`` subclass carrying ``.cost``, so any
    ``str(reply)``, ``.strip()``, slice or f-string along that chain
    dropped the measurement silently -- and ``None`` is also the
    documented value for "measured nothing", so nothing downstream
    would notice the loss. The reply is a record now, and this test is
    what notices if the chain ever stops reading it as one.
    """

    def test_the_cost_reaches_the_review_record(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher._call_tool_over_http",
            _fake_call(_envelope(RESULT_EVENT)),
        )

        records = run_review(
            "python-pro",
            ["generalist"],
            "prompt",
            _default_dispatcher,
            attempts=1,
        )

        assert len(records) == 3
        for record in records:
            assert record["decision"] == "pass"
            assert record["usage"] == {
                "input_tokens": 15234,
                "output_tokens": 2211,
                "cache_creation_input_tokens": 2048,
                "cache_read_input_tokens": 8192,
            }
            assert record["total_cost_usd"] == 0.4213
            assert record["duration_ms"] == 41235
            assert record["num_turns"] == 12

    def test_the_reply_is_a_record_no_string_operation_can_strip(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The seam is closed: a string operation cannot lose the cost.

        The old reply was a ``str`` subclass, so every string method
        returned a plain ``str`` and the measurement was gone. The
        reply is a record now, and this asserts the property the
        production-chain test above depends on -- the dispatcher hands
        back something whose text and cost travel together and cannot
        be separated by an ordinary string operation.
        """
        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher._call_tool_over_http",
            _fake_call(_envelope(RESULT_EVENT)),
        )

        reply = _default_dispatcher("python-pro", "review this")

        assert isinstance(reply, DispatchReply)
        assert not isinstance(reply, str)
        assert reply.text == ("<verdict>\ndecision: pass\nnote: smoke test\n</verdict>")
        assert reply.cost is not None
        # The verdict path takes text and only text, and the text is
        # what the parser reads.
        assert parse_verdict(reply.text)["decision"] == "pass"


class _FakeClock:
    """A monotonic clock the test advances by hand.

    ``run_review``'s budget is a wall-clock deadline, and the branch
    this test needs is "the stage's budget is spent". Real time
    would make the test wait out the ten-second floor; a clock the
    test owns makes the branch the thing under test.
    """

    def __init__(self, now: float = 1_000.0) -> None:
        self.now = now
        self.slept: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


class TestTheBudgetExhaustedReviewerCarriesNoCost:
    """A verdict the pipeline invented carries no measurement.

    The budget-exhausted branch replaces the verdict with the
    pipeline's own "too little time left to dispatch this reviewer" --
    a verdict that no dispatch produced. A cost measured on an
    earlier attempt must not be attributed to it: the record says
    what the dispatch whose reply became the verdict cost, and this
    verdict came from no dispatch at all.
    """

    def test_a_budget_exhausted_reviewer_records_no_cost(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = _FakeClock()
        monkeypatch.setattr(merge_to_main, "time", clock)
        deadline = clock.monotonic() + REVIEW_MIN_DISPATCH_SECONDS + 0.5

        def dispatcher(agent: str, prompt: str) -> str:
            # The dispatch consumed the stage's budget, and its reply
            # could not be read -- so the pipeline wants another
            # attempt, and there is no budget left for one.
            clock.now += 100.0
            return DispatchReply(
                "no verdict in this reply", parse_review_cost(RESULT_EVENT)
            )

        records = run_review(
            "python-pro",
            ["generalist"],
            "prompt",
            dispatcher,
            attempts=2,
            deadline=deadline,
        )

        assert len(records) == 3
        for record in records:
            assert record["decision"] == "error"
            assert record["note"] == (
                "the ensemble review had too little time left to dispatch this reviewer"
            )
            assert record["usage"] is None
            assert record["total_cost_usd"] is None
            assert record["duration_ms"] is None
            assert record["num_turns"] is None


def _capture_attempts(
    monkeypatch: pytest.MonkeyPatch,
    *,
    fail_on_start: int | None = None,
    before_fail: Any = None,
) -> list[Any]:
    """Record the attempts this round starts, optionally failing one start.

    ``fail_on_start`` makes that start raise, the way ``Thread.start()``
    raises ``RuntimeError("can't start new thread")`` under thread
    exhaustion. ``before_fail`` runs first, so a test can make the
    failure happen only once the reviewers that DID start are
    demonstrably running -- which is what makes "a dispatch recorded
    after the round returned" unambiguous rather than a race with an
    attempt already in flight.
    """
    attempts: list[Any] = []
    real_start = merge_to_main._ReviewAttempt.start
    counter = {"n": 0}

    def recording_start(self: Any, review_one: Any, failed: Any) -> Any:
        counter["n"] += 1
        attempts.append(self)
        if fail_on_start is not None and counter["n"] == fail_on_start:
            if before_fail is not None:
                before_fail()
            raise RuntimeError("can't start new thread")
        return real_start(self, review_one, failed)

    monkeypatch.setattr(merge_to_main._ReviewAttempt, "start", recording_start)
    return attempts


def _wait_for_attempts_to_end(
    attempts: list[Any],
    *,
    skip: frozenset[str] = frozenset(),
    timeout: float = 20.0,
) -> None:
    """Assert every captured attempt's thread ended, within ``timeout``.

    ``skip`` names the agents whose threads stay alive by design -- a
    reviewer the test hangs on purpose.
    """
    import time

    limit = time.monotonic() + timeout
    while time.monotonic() < limit:
        alive = [
            attempt
            for attempt in attempts
            if attempt.agent not in skip
            and attempt.thread is not None
            and attempt.thread.is_alive()
        ]
        if not alive:
            return
        time.sleep(0.1)
    pytest.fail(
        "an abandoned reviewer's thread never ended, so it may still dispatch: "
        + ", ".join(attempt.agent for attempt in attempts if attempt.agent not in skip)
    )


def _run_review_bounded(
    call: Any,
    *,
    timeout: float = 30.0,
) -> list[dict[str, Any]]:
    """Run ``run_review`` on a daemon thread and fail fast if it blocks.

    The hung-reviewer tests exist to catch a round that never returns.
    Calling ``run_review`` directly would turn that defect into a
    blocked test: the round waits on a reviewer that never answers, the
    300 s pytest timeout fires, and under ``-n auto`` the whole worker
    goes with it. So the round runs on a daemon thread here and the
    test itself does the waiting: a reintroduced defect fails this
    assertion within ``timeout`` seconds instead of killing the
    session.

    What the test proves is unchanged -- it still asserts that
    ``run_review`` returns, and it still reads the records it returned.
    Only the way the test waits for that return changed.
    """
    import threading

    outcome: dict[str, Any] = {}

    def _run() -> None:
        try:
            outcome["records"] = call()
        except BaseException as exc:  # noqa: BLE001 — re-raised below
            outcome["error"] = exc

    thread = threading.Thread(target=_run, name="bounded-run-review", daemon=True)
    thread.start()
    thread.join(timeout=timeout)

    if thread.is_alive():
        pytest.fail(
            f"run_review did not return within {timeout:.0f}s: the round is "
            "blocked on a reviewer that never answers, which is the defect "
            "this test exists to catch"
        )
    if "error" in outcome:
        raise outcome["error"]
    return outcome["records"]


def _limited_gate(limit: int = 4) -> Any:
    """A real ``ConcurrencyGate`` with a ``CODE_GENERATION`` limit."""
    from mahavishnu.core.concurrency_gate import ConcurrencyGate
    from mahavishnu.core.config import (
        ConcurrencyLimitSpec,
        ConcurrencyLimitsSettings,
    )
    from mahavishnu.core.model_routing import TaskCategory

    return ConcurrencyGate(
        ConcurrencyLimitsSettings(
            by_category={
                TaskCategory.CODE_GENERATION: ConcurrencyLimitSpec(
                    concurrency_limit=limit,
                    refill_rate_per_second=0.0,
                    global_override=False,
                )
            }
        )
    )


@pytest.mark.req(["REQ-REVECON-004"])
class TestAHungReviewerCostsOneSlotAndAPartialVerdict:
    """One wedged reviewer no longer silences a round or leaks a slot.

    The two defects are one behaviour: a dispatch that never returns
    used to hold ``run_review`` on ``future.result()`` until it did, and
    its concurrency slot was never given back because the code that
    releases it is reached only when the dispatch unwinds. Eight such
    leaks saturated the bucket and every later dispatch was refused in
    about 6.5 seconds.
    """

    def test_the_round_returns_partial_and_the_slot_comes_back(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import threading
        import time

        from mahavishnu.core.model_routing import TaskCategory

        # The stage refuses to dispatch at all once less than
        # ``REVIEW_MIN_DISPATCH_SECONDS`` remains, so the budget this
        # test gives the round has to clear that floor or nothing is
        # dispatched and nothing hangs. The floor is the pipeline's
        # policy, not the thing under test here.
        monkeypatch.setattr(merge_to_main, "REVIEW_MIN_DISPATCH_SECONDS", 0.05)

        gate = _limited_gate()
        starting = gate.active_count(TaskCategory.CODE_GENERATION, None)
        never = threading.Event()

        def dispatcher(agent: str, prompt: str) -> Any:
            # A real slot, taken the way the dispatch tool takes one --
            # with the watchdog that gives it back when the holder never
            # does.
            lease = gate.try_acquire_lease(
                TaskCategory.CODE_GENERATION, None, expire_after=0.2
            )
            if lease is None:
                raise AssertionError("the gate refused a slot it should have had")
            if agent == "critical-audit-specialist":
                # This reviewer never returns. The slot it holds can only
                # come back from the watchdog.
                never.wait()
            lease.release()
            return DispatchReply(
                text="<verdict>decision: pass note: ok</verdict>",
                cost=parse_review_cost(RESULT_EVENT),
            )

        budget = 0.5
        started = time.monotonic()
        outcome = _run_review_bounded(
            lambda: run_review(
                "python-pro",
                ["generalist"],
                "prompt",
                dispatcher,
                attempts=1,
                deadline=started + budget,
            )
        )
        elapsed = time.monotonic() - started

        # The round came back rather than waiting for the reviewer that
        # never answers. The floor on the wait is
        # ``REVIEW_JOIN_FLOOR_SECONDS``; the bound asserted here is the
        # stage's budget plus that floor plus slack, which is the whole
        # of what a hung reviewer may cost the round.
        assert elapsed < budget + merge_to_main.REVIEW_JOIN_FLOOR_SECONDS + 5.0

        records = outcome
        assert len(records) == 3
        by_agent = {record["agent"]: record for record in records}
        hung = by_agent["critical-audit-specialist"]
        assert hung["decision"] == merge_to_main.DECISION_TIMEOUT
        # Named as a dispatch failure, not as a verdict about the code:
        # the note carries the prefix the convergence plan's retry path
        # reads, and it names the reviewer.
        assert hung["note"].startswith(merge_to_main.DISPATCH_FAILED_PREFIX)
        assert "critical-audit-specialist" in hung["note"]
        # The elapsed time is measured from when the reviewer was
        # dispatched, so it is at least the budget the round gave it --
        # never the (much shorter) window the round spent joining it.
        assert float(hung["elapsed_s"]) >= budget
        # No reply became this verdict, so no measurement is attributed
        # to it.
        assert hung["usage"] is None
        assert hung["total_cost_usd"] is None

        # The reviewers that did answer are in the round.
        for agent in ("python-pro", "generalist"):
            assert by_agent[agent]["decision"] == "pass"

        # And the slot the hung dispatch held came back.
        assert gate.active_count(TaskCategory.CODE_GENERATION, None) == starting

    def test_a_second_hung_reviewer_reports_the_time_since_it_was_dispatched(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The join window is not the elapsed time.

        With two hung reviewers the round joins the first for the whole
        budget and the second only for the floor, so reporting the join
        window would tell the operator a reviewer that has been running
        for seconds waited one. The observability contract is the hung
        reviewer's identity and elapsed time, so elapsed is measured
        from the dispatch.
        """
        import threading
        import time

        monkeypatch.setattr(merge_to_main, "REVIEW_MIN_DISPATCH_SECONDS", 0.05)
        never = threading.Event()

        def dispatcher(agent: str, prompt: str) -> Any:
            if agent in {"critical-audit-specialist", "python-pro"}:
                never.wait()
            return DispatchReply(
                text="<verdict>decision: pass note: ok</verdict>",
                cost=parse_review_cost(RESULT_EVENT),
            )

        budget = 1.5
        started = time.monotonic()
        records = _run_review_bounded(
            lambda: run_review(
                "python-pro",
                ["generalist"],
                "prompt",
                dispatcher,
                attempts=1,
                deadline=started + budget,
            )
        )
        round_elapsed = time.monotonic() - started

        by_agent = {record["agent"]: record for record in records}
        # Submission order is python-pro, critical-audit-specialist,
        # generalist, so python-pro is joined first -- for the whole
        # budget -- and critical-audit-specialist is joined second, for
        # the floor alone.
        first = by_agent["python-pro"]
        later = by_agent["critical-audit-specialist"]

        assert first["decision"] == merge_to_main.DECISION_TIMEOUT
        assert later["decision"] == merge_to_main.DECISION_TIMEOUT
        assert by_agent["generalist"]["decision"] == "pass"

        # Both were dispatched at the same moment, so both have been
        # running for at least the budget.
        assert float(first["elapsed_s"]) >= budget
        assert float(later["elapsed_s"]) >= budget
        # The one joined second has been running LONGER than the budget,
        # because the round spent the budget on the first. Reporting its
        # join window would have said the floor instead.
        assert float(later["elapsed_s"]) > budget
        assert float(later["elapsed_s"]) > merge_to_main.REVIEW_JOIN_FLOOR_SECONDS
        assert float(later["elapsed_s"]) <= round_elapsed + 1.0

    def test_a_dispatcher_that_raises_is_not_delayed_behind_a_hung_sibling(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A bug surfaces at once; it does not wait out the stage's budget.

        One reviewer raising is a bug, not a review, and the round cannot
        pass once it has happened -- so nothing is gained by waiting two
        hours for the reviewer that never answers. The remaining joins
        spend at most the join floor between them, and the exception is
        raised.
        """
        import threading
        import time

        monkeypatch.setattr(merge_to_main, "REVIEW_MIN_DISPATCH_SECONDS", 0.05)
        never = threading.Event()

        def dispatcher(agent: str, prompt: str) -> Any:
            if agent == "critical-audit-specialist":
                never.wait()
            if agent == "python-pro":
                raise RuntimeError("the dispatcher is broken")
            return DispatchReply(
                text="<verdict>decision: pass note: ok</verdict>",
                cost=parse_review_cost(RESULT_EVENT),
            )

        budget = 600.0
        started = time.monotonic()

        def _call() -> Any:
            return run_review(
                "python-pro",
                ["generalist"],
                "prompt",
                dispatcher,
                attempts=1,
                deadline=started + budget,
            )

        outcome: dict[str, Any] = {}

        # The round must raise, so the bounded helper's "it returned
        # records" contract does not fit: run it on a thread directly
        # and wait here, so a reintroduced defect fails fast instead of
        # blocking the session on the 300 s pytest timeout.
        def _run() -> None:
            try:
                _call()
            except BaseException as exc:  # noqa: BLE001 — asserted below
                outcome["error"] = exc

        thread = threading.Thread(target=_run, name="bounded-raise", daemon=True)
        thread.start()
        thread.join(timeout=30.0)
        elapsed = time.monotonic() - started

        assert not thread.is_alive(), (
            "run_review did not surface the dispatcher's exception: it is "
            "still waiting behind a reviewer that never answers"
        )
        assert isinstance(outcome.get("error"), RuntimeError)
        # It surfaced within the join floor, nowhere near the stage's
        # 600-second budget.
        assert elapsed < 30.0

    def test_an_exception_behind_a_hung_reviewer_is_noticed_in_any_ordering(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The waiver holds whichever reviewer raises.

        Joins run in submission order, and the raising reviewer is
        commonly the second or third. Arming the waiver only once the
        erroring attempt has been JOINED would leave a one-line bug
        sitting behind a hung first reviewer for the whole stage budget.
        """
        import threading
        import time

        monkeypatch.setattr(merge_to_main, "REVIEW_MIN_DISPATCH_SECONDS", 0.05)
        never = threading.Event()

        def dispatcher(agent: str, prompt: str) -> Any:
            if agent == "python-pro":
                # The FIRST reviewer hangs, so it is joined first.
                never.wait()
            if agent == "critical-audit-specialist":
                # The SECOND reviewer raises.
                raise RuntimeError("the dispatcher is broken")
            return DispatchReply(
                text="<verdict>decision: pass note: ok</verdict>",
                cost=parse_review_cost(RESULT_EVENT),
            )

        budget = 600.0
        started = time.monotonic()
        outcome: dict[str, Any] = {}

        def _run() -> None:
            try:
                run_review(
                    "python-pro",
                    ["generalist"],
                    "prompt",
                    dispatcher,
                    attempts=1,
                    deadline=started + budget,
                )
            except BaseException as exc:  # noqa: BLE001 — asserted below
                outcome["error"] = exc

        thread = threading.Thread(target=_run, name="bounded-raise-order", daemon=True)
        thread.start()
        thread.join(timeout=30.0)
        elapsed = time.monotonic() - started

        assert not thread.is_alive(), (
            "run_review did not surface the second reviewer's exception: it "
            "is still waiting behind the hung first reviewer"
        )
        assert isinstance(outcome.get("error"), RuntimeError)
        assert elapsed < 30.0

    def test_no_dispatch_starts_after_the_round_has_returned(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An abandoned reviewer never dispatches again.

        The round returns about a second into a two-hour budget on the
        waiver path, so the stage deadline is far away when an abandoned
        reviewer wakes from its backoff. Without a round-level stop
        signal it reads that deadline, dispatches again, and spends a
        real slot, a real isolated worktree and real money on a record
        nobody reads -- up to ``attempts - 1`` more times.
        """
        import threading
        import time

        monkeypatch.setattr(merge_to_main, "REVIEW_MIN_DISPATCH_SECONDS", 0.05)
        never = threading.Event()
        attempts = _capture_attempts(monkeypatch)
        # Set by the reviewer whose retries this test watches. The round
        # is made to fail only AFTER that reviewer's first dispatch has
        # been recorded, so a dispatch recorded after the round returned
        # is unambiguously a NEW attempt and not one already in flight --
        # a reviewer that had passed the stop check a few bytecodes
        # before the round returned could otherwise record a first
        # dispatch late and make the test flaky rather than wrong.
        dispatched = threading.Event()
        dispatches: list[tuple[str, float]] = []

        def dispatcher(agent: str, prompt: str) -> Any:
            dispatches.append((agent, time.monotonic()))
            if agent == "generalist":
                dispatched.set()
            if agent == "python-pro":
                dispatched.wait(timeout=10.0)
                raise RuntimeError("the dispatcher is broken")
            if agent == "critical-audit-specialist":
                never.wait()
            # A pool refusal carrying a retry window: the reviewer goes
            # to sleep and would try again.
            return DispatchFailure(
                note="the dispatch failed: pool saturated [retry_after=4]"
            )

        started = time.monotonic()
        outcome: dict[str, Any] = {}

        def _run() -> None:
            try:
                run_review(
                    "python-pro",
                    ["generalist"],
                    "prompt",
                    dispatcher,
                    attempts=2,
                    deadline=started + 600.0,
                )
            except BaseException as exc:  # noqa: BLE001 — asserted below
                outcome["error"] = exc

        thread = threading.Thread(target=_run, name="bounded-late", daemon=True)
        thread.start()
        thread.join(timeout=30.0)

        assert not thread.is_alive()
        assert isinstance(outcome.get("error"), RuntimeError)
        returned_at = time.monotonic()

        # The abandoned reviewer's thread has to END -- not merely stop
        # being read. The hung reviewer's thread stays, by design. The
        # attempts are this round's own, captured at start, so another
        # test's hung reviewer cannot be mistaken for them.
        _wait_for_attempts_to_end(
            attempts, skip=frozenset({"critical-audit-specialist"})
        )

        late = [entry for entry in dispatches if entry[1] > returned_at]
        assert late == [], f"a dispatch started after the round returned: {late}"
        # And it made exactly the one attempt it was entitled to.
        assert [agent for agent, _ in dispatches].count("generalist") == 1

    def test_a_failure_while_starting_the_reviewers_stops_them_dispatching(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The stop signal is set even when the round dies before it collects.

        ``Thread.start()`` raises ``RuntimeError("can't start new
        thread")`` under thread exhaustion. If the start loop sits
        outside the ``try`` that owns the ``finally``, the exception
        propagates out of ``run_review`` with the stop signal never set,
        and a reviewer that was already started keeps dispatching -- a
        real slot, a real isolated worktree and real spend on a record
        nobody reads.
        """
        import threading
        import time

        dispatched = threading.Event()
        dispatches: list[tuple[str, float]] = []

        def dispatcher(agent: str, prompt: str) -> Any:
            dispatches.append((agent, time.monotonic()))
            dispatched.set()
            return DispatchFailure(
                note="the dispatch failed: pool saturated [retry_after=1]"
            )

        attempts = _capture_attempts(
            monkeypatch,
            fail_on_start=2,
            before_fail=lambda: dispatched.wait(timeout=10.0),
        )

        round_started = time.monotonic()
        outcome: dict[str, Any] = {}

        def _run() -> None:
            try:
                run_review(
                    "python-pro",
                    ["generalist"],
                    "prompt",
                    dispatcher,
                    attempts=3,
                    deadline=round_started + 600.0,
                )
            except BaseException as exc:  # noqa: BLE001 — asserted below
                outcome["error"] = exc

        thread = threading.Thread(target=_run, name="bounded-start", daemon=True)
        thread.start()
        thread.join(timeout=30.0)

        assert not thread.is_alive()
        assert isinstance(outcome.get("error"), RuntimeError)
        returned_at = time.monotonic()

        # The reviewer that was already started must stop, not merely go
        # unread.
        _wait_for_attempts_to_end(attempts)

        late = [entry for entry in dispatches if entry[1] > returned_at]
        assert late == [], f"a dispatch started after the round returned: {late}"

    def test_the_waiver_names_its_abandoned_reviewers_and_gives_their_slots_back(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """The waiver path names who it abandoned, and no slot is left held.

        Both halves were correct but unguarded: stderr has to name the
        hung reviewer AND the healthy reviewer the waiver abandoned, and
        the bucket has to come back to where it started -- the raising
        reviewer's ``finally`` releases its own slot and the hung one is
        reclaimed by its watchdog.
        """
        import threading
        import time

        from mahavishnu.core.model_routing import TaskCategory

        monkeypatch.setattr(merge_to_main, "REVIEW_MIN_DISPATCH_SECONDS", 0.05)
        gate = _limited_gate()
        starting = gate.active_count(TaskCategory.CODE_GENERATION, None)
        never = threading.Event()

        def dispatcher(agent: str, prompt: str) -> Any:
            lease = gate.try_acquire_lease(
                TaskCategory.CODE_GENERATION, None, expire_after=0.2
            )
            if lease is None:
                raise AssertionError("the gate refused a slot it should have had")
            try:
                if agent == "python-pro":
                    raise RuntimeError("the dispatcher is broken")
                if agent == "critical-audit-specialist":
                    never.wait()
                # Slow enough that the waiver abandons it mid-dispatch.
                time.sleep(5.0)
                return DispatchFailure(
                    note="the dispatch failed: pool saturated [retry_after=4]"
                )
            finally:
                lease.release()

        started = time.monotonic()
        outcome: dict[str, Any] = {}

        def _run() -> None:
            try:
                run_review(
                    "python-pro",
                    ["generalist"],
                    "prompt",
                    dispatcher,
                    attempts=2,
                    deadline=started + 600.0,
                )
            except BaseException as exc:  # noqa: BLE001 — asserted below
                outcome["error"] = exc

        thread = threading.Thread(target=_run, name="bounded-waiver", daemon=True)
        thread.start()
        thread.join(timeout=30.0)

        assert not thread.is_alive()
        assert isinstance(outcome.get("error"), RuntimeError)

        err = capsys.readouterr().err
        assert "critical-audit-specialist" in err
        assert "generalist" in err
        assert "did not answer" in err

        # Only the raising reviewer's slot comes back through its own
        # ``finally``. The hung reviewer's and the slow reviewer's slots
        # are both reclaimed by their watchdogs at 0.2 s -- the slow
        # reviewer's own ``lease.release()`` at 5 s is a no-op, because
        # the watchdog already gave that slot back.
        time.sleep(1.5)
        assert gate.active_count(TaskCategory.CODE_GENERATION, None) == starting

    def test_a_partial_round_does_not_aggregate_to_pass(self) -> None:
        """Two passes and a hung reviewer are not a quorum.

        The hung reviewer was asked and never answered, so what it would
        have said is unknown rather than absent -- which is what
        separates it from a dispatch that failed and came back, and what
        keeps the round from passing on the strength of the two that
        answered.
        """
        verdicts = [
            {"agent": "python-pro", "decision": "pass", "note": "ok"},
            {"agent": "generalist", "decision": "pass", "note": "ok"},
            {
                "agent": "critical-audit-specialist",
                "decision": merge_to_main.DECISION_TIMEOUT,
                "note": f"{merge_to_main.DISPATCH_FAILED_PREFIX}it never answered",
            },
        ]

        assert merge_to_main.aggregate_verdicts(verdicts) == (
            merge_to_main.DECISION_TIMEOUT
        )
        assert merge_to_main.aggregate_verdicts(verdicts) != "proceed"

    def test_a_dispatch_that_failed_and_came_back_still_reaches_its_quorum(
        self,
    ) -> None:
        """The change is scoped: an ``error`` is still not a veto.

        A dispatch that failed and came back means nobody was asked, and
        the quorum rule decides. Only a reviewer that was asked and never
        answered stops the round.
        """
        verdicts = [
            {"agent": "python-pro", "decision": "pass", "note": "ok"},
            {"agent": "generalist", "decision": "pass", "note": "ok"},
            {"agent": "critical-audit-specialist", "decision": "error", "note": "x"},
        ]

        assert merge_to_main.aggregate_verdicts(verdicts) == "proceed"


@pytest.mark.req(["REQ-REVECON-004"])
class TestTheConcurrencySlotIsReleasedOnEveryPath:
    """A slot is given back on the paths that used to leak it."""

    def test_a_lease_released_twice_frees_one_slot(self) -> None:
        """Releasing a lease twice frees the slot it held, and only that one.

        The property is load-bearing, not cosmetic: the watchdog reclaims
        a hung holder's slot, a later dispatch takes it, and the hung
        holder finally unwinds and calls ``release()`` in its ``finally``.
        Without idempotence that second release frees a slot a LIVE
        dispatch owns, and the configured limit is then exceeded.

        So the assertion is made against a slot that is still held: with
        a limit of two and both slots taken, releasing one lease twice
        must leave exactly one slot occupied. Asserting against an empty
        bucket cannot fail -- ``_decrement`` clamps at zero -- so a test
        written that way passes with or without the guard.
        """
        from mahavishnu.core.model_routing import TaskCategory

        gate = _limited_gate(limit=2)
        first = gate.try_acquire_lease(TaskCategory.CODE_GENERATION, None)
        second = gate.try_acquire_lease(TaskCategory.CODE_GENERATION, None)

        assert first is not None
        assert second is not None
        assert gate.active_count(TaskCategory.CODE_GENERATION, None) == 2

        first.release()
        first.release()

        # One slot came back; the other is still held by a live lease.
        assert gate.active_count(TaskCategory.CODE_GENERATION, None) == 1

        # A later dispatch takes the slot the first lease gave back --
        # exactly what happens after a watchdog reclaim.
        third = gate.try_acquire_lease(TaskCategory.CODE_GENERATION, None)
        assert third is not None
        assert gate.active_count(TaskCategory.CODE_GENERATION, None) == 2

        # The stale lease finally unwinds and releases again. It must
        # not free the slot the live holder owns: without idempotence
        # this decrement would put the bucket over its configured limit.
        first.release()
        assert gate.active_count(TaskCategory.CODE_GENERATION, None) == 2

        # Both live leases still own their slots.
        third.release()
        assert gate.active_count(TaskCategory.CODE_GENERATION, None) == 1
        second.release()
        assert gate.active_count(TaskCategory.CODE_GENERATION, None) == 0

    def test_a_lease_whose_holder_never_releases_is_reclaimed(self) -> None:
        import time

        from mahavishnu.core.model_routing import TaskCategory

        gate = _limited_gate(limit=1)
        lease = gate.try_acquire_lease(
            TaskCategory.CODE_GENERATION, None, expire_after=0.1
        )

        assert lease is not None
        assert gate.active_count(TaskCategory.CODE_GENERATION, None) == 1

        # The holder is a dispatch that never unwinds. The watchdog is
        # the only thing that can give the slot back.
        time.sleep(0.5)

        assert lease.expired is True
        assert gate.active_count(TaskCategory.CODE_GENERATION, None) == 0
        # And the bucket is usable again.
        assert gate.try_acquire_lease(TaskCategory.CODE_GENERATION, None) is not None

    def test_a_release_survives_the_cancellation_of_its_holder(self) -> None:
        """A cancelled coroutine still gives its slot back.

        The release used to await an ``asyncio`` lock from the
        dispatcher's ``finally`` block, and a cancellation raises at the
        next await -- so the block ran and the decrement did not. The
        release is synchronous now, so there is no await for a
        cancellation to land on.
        """
        import asyncio

        from mahavishnu.core.model_routing import TaskCategory

        gate = _limited_gate(limit=1)

        async def _hold_then_hang() -> None:
            lease = gate.try_acquire_lease(TaskCategory.CODE_GENERATION, None)
            try:
                await asyncio.sleep(60)
            finally:
                _release_slot(lease)

        async def _cancel_it() -> None:
            task = asyncio.ensure_future(_hold_then_hang())
            await asyncio.sleep(0.05)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        asyncio.run(_cancel_it())

        assert gate.active_count(TaskCategory.CODE_GENERATION, None) == 0


def _release_slot(lease: Any) -> None:
    """The dispatch tool's release, called the way its ``finally`` calls it."""
    from mahavishnu.mcp.tools.pool_tools import _release_concurrency_slot

    _release_concurrency_slot(lease)


@pytest.mark.req(["REQ-MERGEREV-005"])
class TestTheReviewerCanBeSteeredBeforeTheCeiling:
    """A reviewer that is going slowly is told to produce its verdict.

    The worker the review dispatches to is one-shot: it reads its prompt
    from the command line, runs one turn, and exits. It cannot be typed
    at, and the pane's keystrokes go to a process that never reads them.
    The channel it does have is the one the prompt already uses -- a
    shell, and the clock the prompt asks it to read every few minutes.

    So the steering request is a file the reviewer polls for, and the
    prompt names the file. The request asks the reviewer to write its
    verdict; it never tells it what to decide, because a request that
    carried a verdict would be a verdict nobody wrote.
    """

    @pytest.fixture(autouse=True)
    def _short_margin(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A margin small enough for a test to outlast.

        The margin is the shorter of the constant and a share of the
        budget, so the tests give the dispatch a 1.0 s ceiling and a
        0.25 s margin, which puts the request 0.75 s in.
        """
        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher.REVIEW_STEER_MARGIN_SECONDS",
            0.25,
        )

    @staticmethod
    def _slow_call(
        seen: dict[str, str],
        delay: float,
    ) -> Any:
        """A dispatch that takes ``delay`` seconds and records its prompt."""

        async def _call(
            url: str,
            name: str,
            arguments: dict[str, Any],
            *,
            read_timeout: float,
        ) -> _CallResult:
            seen["prompt"] = arguments["prompt"]
            if delay:
                await asyncio.sleep(delay)
            return _CallResult(_envelope(STREAM_FRAGMENT))

        return _call

    async def test_the_steer_request_is_written_before_the_ceiling(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        """A reviewer still running when the margin arrives is told to stop."""
        seen: dict[str, str] = {}
        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher._call_tool_over_http",
            self._slow_call(seen, delay=0.8),
        )

        reply = await dispatch_review_async(
            "python-pro",
            "review this",
            timeout=1.0,
            steer_dir=tmp_path,
        )

        assert isinstance(reply, DispatchReply)
        requests = sorted(tmp_path.glob("*.txt"))
        assert requests, "the steering request was never written"
        assert requests[0].name.startswith("python-pro-"), (
            "the request must be written for the reviewer it is for"
        )
        assert "stop reading and write your verdict" in requests[0].read_text()

    async def test_the_prompt_names_the_file_the_reviewer_polls_for(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        """The reviewer can only find the request if the prompt says where."""
        seen: dict[str, str] = {}
        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher._call_tool_over_http",
            self._slow_call(seen, delay=0.8),
        )

        await dispatch_review_async(
            "python-pro",
            "review this",
            timeout=1.0,
            steer_dir=tmp_path,
        )

        requests = sorted(tmp_path.glob("*.txt"))
        assert requests
        assert str(requests[0]) in seen["prompt"], (
            "the prompt must name the file the reviewer is told to check"
        )
        assert "check whether the file" in seen["prompt"]

    async def test_a_review_that_finishes_first_is_not_steered(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        """A reviewer that finished early is unaffected by the steering."""
        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher._call_tool_over_http",
            self._slow_call({}, delay=0.0),
        )

        reply = await dispatch_review_async(
            "python-pro",
            "review this",
            timeout=0.5,
            steer_dir=tmp_path,
        )

        assert isinstance(reply, DispatchReply)
        assert sorted(tmp_path.glob("*.txt")) == [], (
            "a reviewer that finished before the margin must not be steered"
        )

    async def test_a_dispatch_without_a_steer_directory_is_not_steered(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """No directory, no request, and no path in the prompt."""
        seen: dict[str, str] = {}
        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher._call_tool_over_http",
            self._slow_call(seen, delay=0.3),
        )

        reply = await dispatch_review_async(
            "python-pro",
            "review this",
            timeout=0.5,
        )

        assert isinstance(reply, DispatchReply)
        assert "check whether the file" not in seen["prompt"]

    async def test_the_margin_never_eats_the_whole_short_budget(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        """A tiny dispatch still steers inside its own budget, not after it.

        The margin is capped at a share of the timeout, so any positive
        timeout can still leave room for a request; the old fixed-margin
        branch never ran a request for a budget below 18 minutes.
        """
        seen: dict[str, str] = {}
        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher._call_tool_over_http",
            self._slow_call(seen, delay=0.0),
        )

        await dispatch_review_async(
            "python-pro",
            "review this",
            timeout=0.01,
            steer_dir=tmp_path,
        )

        assert "check whether the file" in seen["prompt"]

    async def test_the_request_asks_for_a_verdict_and_decides_nothing(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        """The request must not carry a verdict of its own.

        A request that named a decision would be a verdict nobody wrote,
        and the parser reads a reply with more than one candidate as
        malformed. The request asks the reviewer to decide.
        """
        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher._call_tool_over_http",
            self._slow_call({}, delay=0.8),
        )

        await dispatch_review_async(
            "python-pro",
            "review this",
            timeout=1.0,
            steer_dir=tmp_path,
        )

        requests = sorted(tmp_path.glob("*.txt"))
        assert requests
        body = requests[0].read_text()
        assert "decision:" not in body
        assert "<verdict>" not in body

    def test_a_stale_request_is_cleared_before_the_next_round(
        self,
        tmp_path: Path,
    ) -> None:
        """A request whose dispatch has ended must not greet the next one.

        The reviewer cannot tell a stale request from a fresh one: it
        only sees a file at the path the prompt named. So the round
        empties the directory before it dispatches.
        """
        stale = tmp_path / "python-pro-stale.txt"
        stale.parent.mkdir(parents=True, exist_ok=True)
        stale.write_text("stop reading\n")

        _clear_steer_requests(tmp_path)

        assert not stale.exists()
        assert not tmp_path.exists() or not list(tmp_path.glob("*.txt"))


class TestTheDispatchBudgetText:
    """The prompt states the budget this dispatch actually has.

    A dispatch capped by the stage or reviewer deadline can have much
    less than the default ceiling. A fixed 18-minute steering margin
    used to steer a 20-minute dispatch two minutes in while the prompt
    claimed 40 minutes to stop -- an under-read verdict.
    """

    def test_the_margin_scales_with_the_dispatch_budget(self) -> None:
        # 20-minute budget: margin capped at 40% (8 min), steered 12 min in.
        assert _steer_delay_seconds(1200.0) == pytest.approx(720.0)
        # Default 60-minute ceiling: the 18-minute margin is under the cap.
        assert _steer_delay_seconds(REVIEW_DISPATCH_TIMEOUT) == pytest.approx(
            REVIEW_DISPATCH_TIMEOUT - 18 * 60.0
        )

    def test_the_prompt_budget_text_uses_the_dispatch_timeout(self) -> None:
        text = "\n".join(_prompt_budget_sections(1200.0))

        assert "20 minutes" in text
        assert "12 minutes" in text
        assert "40 minutes" not in text

    @pytest.mark.asyncio
    async def test_a_dispatch_prompt_states_its_own_timeout(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        seen: dict[str, str] = {}

        async def _call(
            url: str,
            name: str,
            arguments: dict[str, Any],
            *,
            read_timeout: float,
        ) -> _CallResult:
            seen["prompt"] = arguments["prompt"]
            return _CallResult(_envelope(STREAM_FRAGMENT))

        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher._call_tool_over_http", _call
        )
        prompt = build_review_prompt("feat/x", "main", Path("/tmp"))

        await dispatch_review_async(
            "python-pro",
            prompt,
            timeout=1200.0,
            steer_dir=tmp_path,
        )

        assert "20 minutes" in seen["prompt"]
        assert "12 minutes" in seen["prompt"]
        assert f"{int(REVIEW_DISPATCH_TIMEOUT // 60)} minutes" not in seen["prompt"]
