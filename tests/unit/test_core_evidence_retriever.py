"""Unit tests for mahavishnu/core/evidence_retriever.py.

Phase 3 (REQ-004): mocked at the CommonMCPClient.call_tool boundary
instead of httpx2.AsyncClient.post.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from mcp.types import CallToolResult, TextContent
import pytest

from mahavishnu.core.evidence_retriever import (
    EvidenceCluster,
    EvidenceRetriever,
    RetrievalContext,
    RetrievedEvidence,
    _extract_keywords,
)
from mahavishnu.core.skill_governance import LearningEvidence

pytestmark = pytest.mark.unit


# ============================== Fixtures ==============================


@pytest.fixture
def retriever() -> EvidenceRetriever:
    """Default retriever instance with localhost URLs."""
    return EvidenceRetriever(
        akosha_url="http://akosha.local",
        session_buddy_url="http://sb.local",
        timeout_seconds=5,
    )


@pytest.fixture
def sample_evidence() -> LearningEvidence:
    """A sample LearningEvidence used as the query base."""
    return LearningEvidence(
        evidence_id="le_sample",
        session_id="sess1",
        goal="Add pgvector index for HNSW",
        outcome="success",
        repo_paths=["/repo/a"],
        observations=["used CREATE INDEX", "verified plan"],
    )


@pytest.fixture
def akosha_success_payload() -> dict:
    """The Akosha payload inside the ``CommonMCPClient`` result envelope.

    ``CommonMCPClient.call_tool`` returns ``mcp.types.CallToolResult`` (not a
    bare dict); ``_patch_common_mcp_client`` wraps this payload in that real
    envelope by default.
    """
    return {
        "results": [
            {
                "id": "ev-1",
                "score": 0.91,
                "text": "Add HNSW index",
                "outcome": "success",
                "observations": ["x", "y"],
            },
            {
                "id": "ev-2",
                "score": 0.55,
                "text": "Tune ef_search",
                "outcome": "partial_success",
                "observations": [],
            },
        ]
    }


def _call_tool_result(payload: Any, *, structured: bool = True) -> CallToolResult:
    """Build a real MCP ``CallToolResult`` carrying ``payload``."""
    text = json.dumps(payload)
    if structured:
        return CallToolResult(
            content=[TextContent(type="text", text=text)],
            structuredContent=payload,
        )
    return CallToolResult(content=[TextContent(type="text", text=text)])


def _patch_common_mcp_client(
    payload: Any,
    *,
    fail: bool = False,
    fail_calls: int | None = None,
    raise_error: BaseException | None = None,
    envelope: bool = True,
    structured: bool = True,
) -> MagicMock:
    """Patch ``CommonMCPClient`` to return a stub instance with a canned
    payload (or raise ``MCPServerError``).

    ``envelope=True`` (the default) returns a real ``CallToolResult``, matching
    what ``CommonMCPClient.call_tool`` returns under the installed SDK.
    """
    call_count = 0

    async def call_tool(name: str, arguments: dict[str, Any]) -> Any:
        nonlocal call_count
        call_count += 1
        if raise_error is not None:
            raise raise_error
        if fail or (fail_calls is not None and call_count <= fail_calls):
            from mcp_common.exceptions import MCPServerError

            raise MCPServerError("upstream down")
        if envelope:
            return _call_tool_result(payload, structured=structured)
        return payload

    instance = MagicMock()
    instance.call_tool = AsyncMock(side_effect=call_tool)
    instance.aclose = AsyncMock()
    return MagicMock(return_value=instance)


# ============================== Pydantic models ==============================


class TestRetrievedEvidence:
    """RetrievedEvidence model."""

    def test_required_fields(self):
        ev = RetrievedEvidence(
            evidence_id="x",
            similarity=0.5,
            goal="goal",
            outcome="success",
        )
        assert ev.source == "akosha"
        assert ev.observations == []

    def test_custom_source(self):
        ev = RetrievedEvidence(
            evidence_id="x",
            similarity=0.5,
            goal="g",
            outcome="o",
            source="session_buddy",
        )
        assert ev.source == "session_buddy"


class TestEvidenceCluster:
    """EvidenceCluster model."""

    def test_construction(self):
        c = EvidenceCluster(
            cluster_id="cl_1",
            representative_goal="goal",
            repo_paths=["/r"],
            member_count=3,
            success_rate=0.66,
            evidence_ids=["a", "b", "c"],
        )
        assert c.cluster_id == "cl_1"
        assert c.member_count == 3


class TestRetrievalContext:
    """RetrievalContext model."""

    def test_default_retrieved_at(self):
        ctx = RetrievalContext(query="hello")
        assert ctx.similar_evidence == []
        assert ctx.clusters == []
        assert isinstance(ctx.retrieved_at, datetime)
        assert ctx.query == "hello"


# ============================== Keyword extraction ==============================


class TestExtractKeywords:
    """The private _extract_keywords helper."""

    def test_filters_stopwords(self):
        out = _extract_keywords("the quick brown fox")
        # `the` is a stopword, the rest are kept
        assert "the" not in out
        assert {"quick", "brown", "fox"}.issubset(out)

    def test_filters_short_words(self):
        out = _extract_keywords("a an it")
        # Words <= 2 chars are excluded
        assert out == set()

    def test_lowercases(self):
        out = _extract_keywords("HELLO World")
        assert "hello" in out
        assert "world" in out

    def test_empty_string(self):
        assert _extract_keywords("") == set()


# ============================== Retriever init / URL handling ==============================


class TestRetrieverInit:
    """URL normalization on init."""

    def test_strips_trailing_slash(self):
        r = EvidenceRetriever(
            akosha_url="http://akosha.local/",
            session_buddy_url="http://sb.local/",
        )
        assert r._akosha_url == "http://akosha.local"
        assert r._session_buddy_url == "http://sb.local"

    def test_timeout_default(self):
        r = EvidenceRetriever("http://a", "http://b")
        assert r._timeout == 15

    def test_custom_timeout(self):
        r = EvidenceRetriever("http://a", "http://b", timeout_seconds=30)
        assert r._timeout == 30


# ============================== find_similar ==============================


class TestFindSimilar:
    """Tests for find_similar via Akosha and fallback."""

    async def test_akosha_success(
        self,
        retriever: EvidenceRetriever,
        sample_evidence: LearningEvidence,
        akosha_success_payload: dict,
    ):
        with patch(
            "mahavishnu.core.evidence_retriever.CommonMCPClient",
            _patch_common_mcp_client(akosha_success_payload),
        ):
            results = await retriever.find_similar(sample_evidence, limit=10)

        assert len(results) == 2
        # Sorted by similarity descending
        assert results[0].similarity >= results[1].similarity
        assert results[0].source == "akosha"

    async def test_akosha_failure_falls_back_to_session_buddy(
        self, retriever: EvidenceRetriever, sample_evidence: LearningEvidence
    ):
        # When _search_akosha raises, _search_session_buddy is called
        with (
            patch.object(
                retriever, "_search_akosha", side_effect=RuntimeError("offline")
            ),
            patch.object(
                retriever,
                "_search_session_buddy",
                AsyncMock(
                    return_value=[
                        RetrievedEvidence(
                            evidence_id="sb-1",
                            similarity=0.7,
                            goal="from sb",
                            outcome="success",
                            source="session_buddy",
                        )
                    ]
                ),
            ) as mock_sb,
        ):
            results = await retriever.find_similar(sample_evidence)

        assert mock_sb.await_count == 1
        assert results[0].source == "session_buddy"

    async def test_cancelled_error_falls_back_to_session_buddy(
        self, retriever: EvidenceRetriever, sample_evidence: LearningEvidence
    ) -> None:
        """The MCP task-group CancelledError falls back instead of escaping."""
        fallback = RetrievedEvidence(
            evidence_id="sb-cancelled",
            similarity=0.7,
            goal="from sb",
            outcome="success",
            source="session_buddy",
        )
        with (
            patch.object(
                retriever,
                "_search_akosha",
                side_effect=asyncio.CancelledError("Cancelled via cancel scope"),
            ),
            patch.object(
                retriever,
                "_search_session_buddy",
                AsyncMock(return_value=[fallback]),
            ) as mock_sb,
        ):
            results = await retriever.find_similar(sample_evidence)

        assert mock_sb.await_count == 1
        assert [r.evidence_id for r in results] == ["sb-cancelled"]

    async def test_limit_truncates_results(
        self,
        retriever: EvidenceRetriever,
        sample_evidence: LearningEvidence,
        akosha_success_payload: dict,
    ):
        with patch(
            "mahavishnu.core.evidence_retriever.CommonMCPClient",
            _patch_common_mcp_client(akosha_success_payload),
        ):
            results = await retriever.find_similar(sample_evidence, limit=1)

        assert len(results) == 1


# ============================== _search_akosha ==============================


class TestSearchAkosha:
    """Direct unit tests for the private _search_akosha helper."""

    async def test_http_error_returns_empty(self, retriever: EvidenceRetriever):
        with patch(
            "mahavishnu.core.evidence_retriever.CommonMCPClient",
            _patch_common_mcp_client(payload=None, fail=True),
        ):
            results = await retriever._search_akosha("query", 5)
        assert results == []

    async def test_cancelled_error_returns_empty(self, retriever: EvidenceRetriever):
        """Closed Akosha raises CancelledError from the MCP task group."""
        with patch(
            "mahavishnu.core.evidence_retriever.CommonMCPClient",
            _patch_common_mcp_client(
                payload=None,
                raise_error=asyncio.CancelledError("Cancelled via cancel scope"),
            ),
        ):
            results = await retriever._search_akosha("query", 5)
        assert results == []

    async def test_aclose_failure_does_not_mask_results(
        self, retriever: EvidenceRetriever
    ) -> None:
        payload = {
            "results": [
                {"conversation_id": "conv-close", "content": "kept", "similarity": 0.5}
            ]
        }
        factory = _patch_common_mcp_client(payload)
        factory.return_value.aclose = AsyncMock(side_effect=AssertionError("half-open"))
        with patch(
            "mahavishnu.core.evidence_retriever.CommonMCPClient",
            factory,
        ):
            results = await retriever._search_akosha("q", 5)
        assert [r.evidence_id for r in results] == ["conv-close"]

    async def test_calls_prefixed_tool_and_parses_akosha_content(
        self, retriever: EvidenceRetriever
    ) -> None:
        payload = {
            "results": [
                {
                    "conversation_id": "conv-1",
                    "content": "Add HNSW index",
                    "similarity": 0.91,
                }
            ]
        }
        factory = _patch_common_mcp_client(payload)
        with patch(
            "mahavishnu.core.evidence_retriever.CommonMCPClient",
            factory,
        ):
            results = await retriever._search_akosha("q", 5)
        assert len(results) == 1
        assert results[0].evidence_id == "conv-1"
        assert results[0].goal == "Add HNSW index"
        assert results[0].similarity == 0.91
        assert results[0].source == "akosha"
        factory.return_value.call_tool.assert_awaited_once_with(
            "akosha_search_all_systems", {"query": "q", "limit": 5}
        )

    async def test_handles_content_key_fallback(self, retriever: EvidenceRetriever):
        # Production code falls back to ``content`` when ``results`` is missing.
        # Bare-dict payloads still pass through for older callers/tests.
        payload = {
            "content": [{"id": "c1", "score": 0.3, "text": "foo", "outcome": "success"}]
        }
        with patch(
            "mahavishnu.core.evidence_retriever.CommonMCPClient",
            _patch_common_mcp_client(payload, envelope=False),
        ):
            results = await retriever._search_akosha("q", 5)
        assert len(results) == 1
        assert results[0].evidence_id == "c1"

    async def test_parses_json_text_without_structured_content(
        self, retriever: EvidenceRetriever
    ) -> None:
        payload = {
            "results": [
                {
                    "conversation_id": "conv-json",
                    "content": "From JSON text",
                    "similarity": 0.8,
                }
            ]
        }
        with patch(
            "mahavishnu.core.evidence_retriever.CommonMCPClient",
            _patch_common_mcp_client(payload, structured=False),
        ):
            results = await retriever._search_akosha("q", 5)
        assert [r.evidence_id for r in results] == ["conv-json"]
        assert results[0].similarity == 0.8

    async def test_skips_live_akosha_fallback_row(
        self, retriever: EvidenceRetriever
    ) -> None:
        # Exact live shape from akosha_search_all_systems when no rows are indexed.
        payload = {
            "query": "review probe",
            "total_results": 1,
            "results": [
                {
                    "system_id": "mahavishnu",
                    "conversation_id": "none",
                    "content": (
                        "No websocket invocations indexed yet. Ensure the "
                        "WebSocketInvocationsSubscriber is enabled and "
                        "Mahavishnu has emitted audit rows."
                    ),
                    "similarity": None,
                    "timestamp": "2026-12-21T12:54:07.390860+00:00",
                }
            ],
            "mode": "fallback",
        }
        with patch(
            "mahavishnu.core.evidence_retriever.CommonMCPClient",
            _patch_common_mcp_client(payload),
        ):
            results = await retriever._search_akosha("review probe", 2)
        assert results == []

    async def test_skips_null_similarity_row_without_crashing(
        self, retriever: EvidenceRetriever
    ) -> None:
        payload = {
            "results": [
                {
                    "conversation_id": "conv-null",
                    "content": "unscored row",
                    "similarity": None,
                }
            ]
        }
        with patch(
            "mahavishnu.core.evidence_retriever.CommonMCPClient",
            _patch_common_mcp_client(payload),
        ):
            results = await retriever._search_akosha("q", 5)
        assert results == []

    async def test_handles_metadata_observations(self, retriever: EvidenceRetriever):
        payload = {
            "results": [
                {
                    "id": "x",
                    "score": 0.5,
                    "goal": "g",
                    "metadata": {
                        "outcome": "failure",
                        "observations": ["a", "b"],
                    },
                }
            ]
        }
        with patch(
            "mahavishnu.core.evidence_retriever.CommonMCPClient",
            _patch_common_mcp_client(payload),
        ):
            results = await retriever._search_akosha("q", 5)
        assert results[0].outcome == "failure"
        assert results[0].observations == ["a", "b"]

    async def test_returns_empty_on_tool_error_envelope(
        self, retriever: EvidenceRetriever
    ) -> None:
        error = CallToolResult(
            content=[TextContent(type="text", text="boom")], isError=True
        )
        with patch(
            "mahavishnu.core.evidence_retriever.CommonMCPClient",
            _patch_common_mcp_client(error, envelope=False),
        ):
            results = await retriever._search_akosha("q", 5)
        assert results == []


# ============================== _search_session_buddy ==============================


class TestSearchSessionBuddy:
    """Direct unit tests for _search_session_buddy."""

    async def test_unwraps_call_tool_result_envelope(
        self, retriever: EvidenceRetriever
    ) -> None:
        payload = {
            "conversations": [
                {
                    "id": "sb-env",
                    "summary": "wrapped evidence",
                    "score": 0.8,
                    "metadata": {
                        "artifact_type": "learning_evidence",
                        "outcome": "success",
                        "observations": ["o1"],
                    },
                }
            ]
        }
        with patch(
            "mahavishnu.core.evidence_retriever.CommonMCPClient",
            _patch_common_mcp_client(payload),
        ):
            results = await retriever._search_session_buddy("q", 10)

        assert [r.evidence_id for r in results] == ["sb-env"]
        assert results[0].source == "session_buddy"

    async def test_returns_only_learning_evidence(self, retriever: EvidenceRetriever):
        payload = {
            "conversations": [
                {
                    "id": "sb1",
                    "summary": "real evidence",
                    "score": 0.8,
                    "metadata": {
                        "artifact_type": "learning_evidence",
                        "outcome": "success",
                        "observations": ["o1"],
                    },
                },
                {
                    "id": "sb2",
                    "summary": "not evidence",
                    "metadata": {"artifact_type": "chat"},
                },
            ]
        }
        with patch(
            "mahavishnu.core.evidence_retriever.CommonMCPClient",
            _patch_common_mcp_client(payload, envelope=False),
        ):
            results = await retriever._search_session_buddy("q", 10)

        assert len(results) == 1
        assert results[0].evidence_id == "sb1"
        assert results[0].source == "session_buddy"

    async def test_http_error_returns_empty(self, retriever: EvidenceRetriever):
        with patch(
            "mahavishnu.core.evidence_retriever.CommonMCPClient",
            _patch_common_mcp_client(payload=None, fail=True),
        ):
            results = await retriever._search_session_buddy("q", 10)
        assert results == []

    async def test_cancelled_error_returns_empty(self, retriever: EvidenceRetriever):
        with patch(
            "mahavishnu.core.evidence_retriever.CommonMCPClient",
            _patch_common_mcp_client(
                payload=None,
                raise_error=asyncio.CancelledError("Cancelled via cancel scope"),
            ),
        ):
            results = await retriever._search_session_buddy("q", 10)
        assert results == []

    async def test_error_envelope_returns_empty(self, retriever: EvidenceRetriever):
        error = CallToolResult(
            content=[TextContent(type="text", text="boom")], isError=True
        )
        with patch(
            "mahavishnu.core.evidence_retriever.CommonMCPClient",
            _patch_common_mcp_client(error, envelope=False),
        ):
            results = await retriever._search_session_buddy("q", 10)
        assert results == []

    async def test_exception_returns_empty(self, retriever: EvidenceRetriever):
        with patch(
            "mahavishnu.core.evidence_retriever.CommonMCPClient",
            side_effect=RuntimeError("boom"),
        ):
            results = await retriever._search_session_buddy("q", 10)
        assert results == []


# ============================== cluster_by_pattern ==============================


class TestClusterByPattern:
    """Tests for cluster_by_pattern."""

    async def test_empty_returns_empty(self, retriever: EvidenceRetriever):
        out = await retriever.cluster_by_pattern([])
        assert out == []

    async def test_single_member_excluded(self, retriever: EvidenceRetriever):
        ev = LearningEvidence(
            session_id="s", goal="solo goal", outcome="success", repo_paths=["/r1"]
        )
        out = await retriever.cluster_by_pattern([ev])
        # min_cluster_size=2 by default → solo not clustered
        assert out == []

    async def test_clusters_by_repo_and_keywords(self, retriever: EvidenceRetriever):
        e1 = LearningEvidence(
            session_id="s",
            goal="install pgvector index hnsw",
            outcome="success",
            repo_paths=["/r1"],
        )
        e2 = LearningEvidence(
            session_id="s",
            goal="install pgvector index hnsw",
            outcome="failure",
            repo_paths=["/r1"],
        )
        out = await retriever.cluster_by_pattern([e1, e2], min_cluster_size=2)
        assert len(out) == 1
        assert out[0].member_count == 2
        # 1 of 2 has 'success' → 0.5 success rate
        assert out[0].success_rate == 0.5
        # cluster_id is deterministic by repo + keyword hash
        assert out[0].cluster_id.startswith("cl_")

    async def test_unclassified_when_no_repo_paths(self, retriever: EvidenceRetriever):
        e1 = LearningEvidence(
            session_id="s", goal="alpha beta", outcome="success", repo_paths=[]
        )
        e2 = LearningEvidence(
            session_id="s", goal="alpha beta", outcome="success", repo_paths=[]
        )
        out = await retriever.cluster_by_pattern([e1, e2], min_cluster_size=2)
        assert len(out) == 1


# ============================== get_retrieval_context ==============================


class TestGetRetrievalContext:
    """End-to-end shape test for get_retrieval_context."""

    async def test_context_returns_results(self, retriever: EvidenceRetriever):
        fake_similar = [
            RetrievedEvidence(
                evidence_id=f"ev-{i}",
                similarity=0.9 - i * 0.05,
                goal="install pgvector index hnsw",
                outcome="success",
                observations=[],
            )
            for i in range(3)
        ]
        with patch.object(
            retriever, "find_similar", AsyncMock(return_value=fake_similar)
        ):
            ctx = await retriever.get_retrieval_context(
                "install pgvector index hnsw", ["/r"]
            )
        assert isinstance(ctx, RetrievalContext)
        assert ctx.query == "install pgvector index hnsw"
        assert len(ctx.similar_evidence) == 3

    async def test_context_with_empty_similar(self, retriever: EvidenceRetriever):
        with patch.object(retriever, "find_similar", AsyncMock(return_value=[])):
            ctx = await retriever.get_retrieval_context("goal", [])
        assert ctx.similar_evidence == []
        assert ctx.clusters == []
