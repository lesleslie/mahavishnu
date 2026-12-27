"""Tests for the recall corpus feeder."""

from __future__ import annotations

import json
from typing import Any

import pytest

from mahavishnu.benchmarks.recall.corpus import CorpusDocument
from mahavishnu.benchmarks.recall.feeder import (
    AKOSHA_CANONICAL_SYSTEM_ID,
    feed_akosha,
    feed_session_buddy,
)


def _doc(doc_id: str = "doc-1") -> CorpusDocument:
    return CorpusDocument(doc_id, "document content long enough", {"dataset": "toy"})


@pytest.mark.asyncio
async def test_feed_akosha_uses_canonical_id_and_system() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def call_tool(tool: str, arguments: dict[str, Any]) -> Any:
        calls.append((tool, arguments))
        if tool == "akosha_generate_embedding":
            return {"embedding": [0.1, 0.2]}
        if tool == "akosha_store_memory":
            return {"status": "stored", "memory_id": arguments["memory_id"]}
        raise AssertionError(tool)

    result = await feed_akosha([_doc()], call_tool)

    assert result["stored"] == 1
    assert result["failed"] == 0
    assert calls[0][0] == "akosha_generate_embedding"
    store_args = calls[1][1]
    assert store_args["memory_id"] == "doc-1"
    assert store_args["metadata"]["source"] == AKOSHA_CANONICAL_SYSTEM_ID
    assert store_args["metadata"]["corpus_id"] == "doc-1"


@pytest.mark.asyncio
async def test_feed_akosha_clips_embedding_input_but_stores_full_text() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def call_tool(tool: str, arguments: dict[str, Any]) -> Any:
        calls.append((tool, arguments))
        if tool == "akosha_generate_embedding":
            return {"embedding": [0.1]}
        return {"status": "stored", "memory_id": arguments["memory_id"]}

    long_doc = CorpusDocument("doc-long", "x" * 12_000, {"dataset": "toy"})
    result = await feed_akosha([long_doc], call_tool)

    assert result["stored"] == 1
    embed_args = calls[0][1]
    store_args = calls[1][1]
    assert len(embed_args["text"]) == 10_000
    assert store_args["text"] == "x" * 12_000


@pytest.mark.asyncio
async def test_feed_akosha_dry_run_and_failure() -> None:
    async def unused(tool: str, arguments: dict[str, Any]) -> Any:
        raise AssertionError("tool called during dry run")

    dry = await feed_akosha([_doc()], unused, dry_run=True)
    assert dry == {
        "target": "akosha",
        "dry_run": True,
        "documents": 1,
        "ids": ["doc-1"],
    }

    async def failing(tool: str, arguments: dict[str, Any]) -> Any:
        if tool == "akosha_generate_embedding":
            return {"embedding": [0.1]}
        return {"status": "failed", "error": "store down"}

    result = await feed_akosha([_doc()], failing)
    assert result["failed"] == 1
    assert result["failures"][0]["error"] == "store down"


@pytest.mark.asyncio
async def test_feed_session_buddy_forwards_explicit_conversation_id() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def call_tool(tool: str, arguments: dict[str, Any]) -> Any:
        calls.append((tool, arguments))
        return "✅ Conversation stored successfully!\n📝 Conversation ID: doc-1"

    result = await feed_session_buddy([_doc()], call_tool)

    assert result["stored"] == 1
    assert calls[0][0] == "session_buddy_store_conversation"
    args = calls[0][1]
    assert args["conversation_id"] == "doc-1"
    assert args["metadata"]["corpus_id"] == "doc-1"


@pytest.mark.asyncio
async def test_feed_session_buddy_accepts_result_wrapper() -> None:
    async def call_tool(tool: str, arguments: dict[str, Any]) -> Any:
        return {"result": "✅ Conversation stored successfully!"}

    result = await feed_session_buddy([_doc()], call_tool)
    assert result["stored"] == 1
    assert result["failed"] == 0


@pytest.mark.asyncio
async def test_feed_session_buddy_records_failure() -> None:
    async def failing(tool: str, arguments: dict[str, Any]) -> Any:
        return "❌ Failed to store conversation: disk full"

    result = await feed_session_buddy([_doc()], failing)
    assert result["failed"] == 1
    assert "disk full" in result["failures"][0]["error"]


def test_cli_dry_run(tmp_path, capsys: pytest.CaptureFixture[str]) -> None:
    from scripts.feed_recall_corpus import main

    path = tmp_path / "corpus.json"
    path.write_text(
        json.dumps(
            {
                "conversations": [
                    {
                        "sample_id": "s",
                        "conversation": {
                            "turn": {"dia_id": "D1:1", "text": "hello world"}
                        },
                    }
                ]
            }
        )
    )

    code = main(["--dataset", str(path), "--target", "session-buddy", "--dry-run"])

    assert code == 0
    output = json.loads(capsys.readouterr().out)
    assert output["ids"] == ["D1:1"]
