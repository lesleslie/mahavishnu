"""Tests for raw recall-corpus parsing."""

from __future__ import annotations

import json

import pytest

from mahavishnu.benchmarks.recall import corpus


def test_longmemeval_corpus_extracts_haystack_session_ids() -> None:
    payload = [
        {
            "question_id": "q1",
            "haystack_session_ids": ["s-1", "s-2"],
            "haystack_sessions": [
                [
                    {"role": "user", "content": "hello"},
                    {"role": "assistant", "content": "hi"},
                ],
                "plain session text",
            ],
        },
        {
            "question_id": "q2",
            "haystack_session_ids": ["s-1"],
            "haystack_sessions": [{"content": "duplicate ignored"}],
        },
    ]

    documents = corpus.parse_longmemeval_corpus(payload)

    assert [doc.id for doc in documents] == ["s-1", "s-2"]
    assert "user: hello" in documents[0].content
    assert documents[1].content == "plain session text"
    assert documents[0].metadata["question_id"] == "q1"


def test_locomo_corpus_extracts_dia_ids_from_nested_conversation() -> None:
    payload = [
        {
            "sample_id": "conv-26",
            "conversation": {
                "speaker_a": "Caroline",
                "session_1": [
                    {"speaker": "Caroline", "dia_id": "D1:1", "text": "hello"},
                    {"speaker": "Melanie", "dia_id": "D1:2", "text": "hi there"},
                ],
            },
        }
    ]

    documents = corpus.parse_locomo_corpus(payload)

    assert [doc.id for doc in documents] == ["conv-26:D1:1", "conv-26:D1:2"]
    assert documents[0].content == "Caroline: hello"
    assert documents[0].metadata["sample_id"] == "conv-26"
    assert documents[0].metadata["dia_id"] == "D1:1"


def test_locomo_corpus_does_not_collide_dia_ids_across_samples() -> None:
    payload = [
        {
            "sample_id": "conv-1",
            "conversation": {"session_1": [{"dia_id": "D1:1", "text": "first sample"}]},
        },
        {
            "sample_id": "conv-2",
            "conversation": {
                "session_1": [{"dia_id": "D1:1", "text": "second sample"}]
            },
        },
    ]

    documents = corpus.parse_locomo_corpus(payload)

    assert [doc.id for doc in documents] == ["conv-1:D1:1", "conv-2:D1:1"]
    assert [doc.content for doc in documents] == ["first sample", "second sample"]


def test_load_corpus_jsonl_and_rejects_unknown_shape(tmp_path) -> None:
    path = tmp_path / "corpus.json"
    path.write_text(json.dumps([{"question_id": "q", "unknown": 1}]))
    with pytest.raises(corpus.CorpusLoadError, match="unrecognized"):
        corpus.load_corpus(path)

    jsonl = tmp_path / "corpus.jsonl"
    jsonl.write_text(
        json.dumps(
            {
                "question_id": "q",
                "haystack_session_ids": ["s-1"],
                "haystack_sessions": ["content"],
            }
        )
        + "\n"
    )
    documents = corpus.load_corpus(jsonl)
    assert [doc.id for doc in documents] == ["s-1"]
