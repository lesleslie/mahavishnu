"""The review dispatch must name its own quota bucket.

A dispatch that omits ``caller_kind`` lands in ``CallerKind.UNKNOWN`` --
the bucket every unclassified caller shares. A merge review is then
refused because the fleet is busy dispatching other work; the refusal
reads as an unreadable verdict, and the pipeline spends its retry budget
on it. Two review rounds in this session stopped exactly there.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from mahavishnu.core.merge_review_dispatcher import dispatch_review_async
from mahavishnu.pools.manager import CallerKind


class TestTheReviewDispatchNamesItsQuotaBucket:
    """``dispatch_review_async`` says what kind of caller it is."""

    @pytest.mark.asyncio
    async def test_the_dispatch_names_the_merge_review_bucket(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The dispatch's quota is counted against the review's own bucket."""
        seen: dict[str, Any] = {}

        async def _call(url: str, name: str, args: dict[str, Any], **_: Any) -> Any:
            seen["name"] = name
            seen["args"] = args
            return {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            {"result": "<verdict>decision: pass note: ok</verdict>"}
                        ),
                    }
                ]
            }

        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher._call_tool_over_http", _call
        )

        await dispatch_review_async("python-pro", "judge this", mcp_url="http://x/mcp")

        assert seen["name"] == "mahavishnu_pool_route_execute"
        assert seen["args"]["caller_kind"] == CallerKind.CLI.value
        assert seen["args"]["caller_kind"] != CallerKind.UNKNOWN.value
