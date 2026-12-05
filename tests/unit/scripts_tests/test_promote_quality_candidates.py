"""Tests for scripts/promote-quality-candidates.py — the promotion step.

The harvester gathers candidates and the annotator labels them; this
moves the labelled ones into the corpus. The corpus holds labelled
samples only, so a candidate with no label stays out of it, and a
candidate whose label disagrees with its own dimension scores is
refused rather than quietly written down.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = REPO_ROOT / "scripts" / "promote-quality-candidates.py"
CANDIDATES_PATH = REPO_ROOT / "data" / "ml" / "content-quality-candidates.jsonl"
CORPUS_PATH = REPO_ROOT / "data" / "ml" / "content-quality-samples.jsonl"

pytestmark = pytest.mark.unit


def _load_promoter() -> ModuleType:
    """Load the hyphenated script by path."""
    spec = importlib.util.spec_from_file_location(
        "promote_quality_candidates", SCRIPT_PATH
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PROMOTER = _load_promoter()

DIMENSIONS = ("readability", "depth", "completeness", "accuracy", "relevance")


def _candidate(candidate_id: str = "source-abc123") -> dict:
    """A candidate record, as the harvester writes it."""
    return {
        "id": candidate_id,
        "source": "https://example.com/a",
        "source_type": "webpage",
        "title": "Cache",
        "content": "The cache provides a key for every page.",
        "content_length": 38,
        "word_count": 7,
        "label": None,
        "scores": {},
        "annotator": None,
        "annotated_at": None,
        "notes": "",
        "language": "en",
        "has_code": False,
        "code_languages": [],
        "domain": "example.com",
        "tags": ["python"],
    }


def _labels(candidate_id: str = "source-abc123", **overrides) -> dict:
    """A filled label row, as the annotator writes it."""
    row = {
        "id": candidate_id,
        "source": "https://example.com/a",
        "label": "good",
        "readability": "5",
        "depth": "4",
        "completeness": "4",
        "accuracy": "5",
        "relevance": "5",
        "notes": "Official docs, very clear.",
    }
    row.update(overrides)
    return row


class TestAPromotedCandidate:
    """A labelled candidate becomes a corpus record."""

    def test_it_carries_the_scores_and_the_label(self):
        """The corpus record is the candidate plus its labels."""
        candidates = [_candidate()]
        labels = {"source-abc123": _labels()}

        promoted, refused = PROMOTER.promote(
            candidates, labels, corpus=[], annotator="human:les", now="2026-12-01T00:00:00Z"
        )

        assert refused == []
        assert len(promoted) == 1
        record = promoted[0]
        assert record["scores"] == {
            "readability": 5,
            "depth": 4,
            "completeness": 4,
            "accuracy": 5,
            "relevance": 5,
        }
        assert record["label"] == "good"

    def test_it_carries_the_annotator_and_the_timestamp(self):
        """Who labelled it, and when."""
        candidates = [_candidate()]
        labels = {"source-abc123": _labels()}

        promoted, _ = PROMOTER.promote(
            candidates, labels, corpus=[], annotator="human:les", now="2026-12-01T00:00:00Z"
        )

        assert promoted[0]["annotator"] == "human:les"
        assert promoted[0]["annotated_at"] == "2026-12-01T00:00:00Z"

    def test_it_keeps_the_candidate_content(self):
        """The document travels with its label."""
        candidates = [_candidate()]
        labels = {"source-abc123": _labels()}

        promoted, _ = PROMOTER.promote(
            candidates, labels, corpus=[], annotator="human:les", now="2026-12-01T00:00:00Z"
        )

        assert promoted[0]["content"] == candidates[0]["content"]
        assert promoted[0]["source"] == candidates[0]["source"]


class TestARefusedCandidate:
    """What does not belong in the corpus does not go in."""

    def test_an_unlabelled_candidate_is_left_out(self):
        """A candidate nobody labelled is simply not done."""
        candidates = [_candidate()]
        labels = {
            "source-abc123": _labels(
                label="",
                readability="",
                depth="",
                completeness="",
                accuracy="",
                relevance="",
                notes="",
            )
        }

        promoted, refused = PROMOTER.promote(
            candidates, labels, corpus=[], annotator="human:les", now="2026-12-01T00:00:00Z"
        )

        assert promoted == []
        assert refused == []

    def test_a_label_that_disagrees_with_the_scores_is_refused(self):
        """The corpus's labels agree with their own scores."""
        candidates = [_candidate()]
        labels = {"source-abc123": _labels(label="good", readability="1", depth="1")}

        promoted, refused = PROMOTER.promote(
            candidates, labels, corpus=[], annotator="human:les", now="2026-12-01T00:00:00Z"
        )

        assert promoted == []
        assert refused
        assert "label" in refused[0][1]

    def test_a_row_missing_a_dimension_is_refused(self):
        """A half-filled row is not a label."""
        candidates = [_candidate()]
        labels = {"source-abc123": _labels(depth="")}

        promoted, refused = PROMOTER.promote(
            candidates, labels, corpus=[], annotator="human:les", now="2026-12-01T00:00:00Z"
        )

        assert promoted == []
        assert refused

    def test_a_score_outside_the_scale_is_refused(self):
        """The scale is 1-5."""
        candidates = [_candidate()]
        labels = {"source-abc123": _labels(relevance="7")}

        promoted, refused = PROMOTER.promote(
            candidates, labels, corpus=[], annotator="human:les", now="2026-12-01T00:00:00Z"
        )

        assert promoted == []
        assert refused

    def test_a_candidate_already_in_the_corpus_is_refused(self):
        """The corpus holds each document once."""
        candidates = [_candidate()]
        labels = {"source-abc123": _labels()}
        corpus = [{"id": "source-abc123", "source": "https://example.com/a"}]

        promoted, refused = PROMOTER.promote(
            candidates, labels, corpus=corpus, annotator="human:les", now="2026-12-01T00:00:00Z"
        )

        assert promoted == []
        assert refused
        assert "already" in refused[0][1]

    def test_a_candidate_whose_document_is_already_in_the_corpus_is_refused(self):
        """The corpus holds each document once, whatever the id says.

        The corpus's existing samples carry ULID ids and the harvested
        candidates carry ``source-{hash}`` ids, so an id comparison
        cannot match the two namespaces. The document is the same
        thing either way, and the pool does carry a document the
        corpus already holds.
        """
        candidates = [_candidate()]
        labels = {"source-abc123": _labels()}
        corpus = [
            {
                "id": "01JMQT2ABCDEF5F0R8P2BNV4XYZ",
                "source": "https://example.com/a",
            }
        ]

        promoted, refused = PROMOTER.promote(
            candidates, labels, corpus=corpus, annotator="human:les", now="2026-12-01T00:00:00Z"
        )

        assert promoted == []
        assert refused
        assert "already" in refused[0][1]

    def test_a_row_for_an_unknown_candidate_is_refused(self):
        """A label for a candidate that is not there is not promotable."""
        candidates = [_candidate()]
        labels = {"source-other": _labels(candidate_id="source-other")}

        promoted, refused = PROMOTER.promote(
            candidates, labels, corpus=[], annotator="human:les", now="2026-12-01T00:00:00Z"
        )

        assert promoted == []
        assert refused


class TestTheCorpusHoldsTheSourceDocument:
    """A promoted record carries the document it was harvested from.

    The corpus stores extracted documents in three languages, and the
    spell-checker that gates this repository runs with
    ``--write-changes``. Left unguarded, it rewrites the stored text --
    one language's word turned into another's -- and the corpus stops
    holding what the source served. The scorer measures that text, and
    every label was read against it, so a silent rewrite invalidates the
    whole set.

    The fixture below is Japanese on purpose. A German one gets
    "corrected" by the very hook this guards against, which makes the
    test assert against text that no longer says what it meant.
    """

    def test_a_promoted_record_holds_its_document_verbatim(self):
        """Every corpus record that came from the pool is unchanged."""
        candidates = {
            record["id"]: record for record in PROMOTER.read_jsonl(CANDIDATES_PATH)
        }
        corpus = {record["id"]: record for record in PROMOTER.read_jsonl(CORPUS_PATH)}

        shared = set(candidates) & set(corpus)
        assert shared, "no candidate reached the corpus"

        for candidate_id in shared:
            assert (
                corpus[candidate_id]["content"] == candidates[candidate_id]["content"]
            )

    def test_the_promotion_copies_the_content_it_is_given(self):
        """The promotion step itself does not rewrite the document."""
        candidate = _candidate()
        candidate["content"] = "概要 — 日本語のテキスト"

        promoted, refused = PROMOTER.promote(
            [candidate],
            {"source-abc123": _labels()},
            corpus=[],
            annotator="human:les",
            now="2026-12-01T00:00:00Z",
        )

        assert refused == []
        assert promoted[0]["content"] == "概要 — 日本語のテキスト"
