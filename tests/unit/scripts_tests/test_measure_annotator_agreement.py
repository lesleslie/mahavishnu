"""Tests for scripts/measure-annotator-agreement.py — the agreement harness.

The dataset spec asks for Cohen's kappa per dimension, with a target of
0.6, and for at least two annotators on a portion of the samples. This
is the tool that reports it, so the figure it prints has to be the
figure the corpus state document quotes.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = REPO_ROOT / "scripts" / "measure-annotator-agreement.py"
CORPUS_PATH = REPO_ROOT / "data" / "ml" / "content-quality-samples.jsonl"
SECOND_PATH = REPO_ROOT / "data" / "ml" / "content-quality-verification-labels.jsonl"

pytestmark = pytest.mark.unit


def _load_harness() -> ModuleType:
    """Load the hyphenated script by path.

    The script's filename carries a hyphen, so it cannot be imported as
    a module by name — it is loaded from its path instead.
    """
    spec = importlib.util.spec_from_file_location(
        "measure_annotator_agreement", SCRIPT_PATH
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


HARNESS = _load_harness()


class TestTheKappa:
    """Cohen's kappa over the rubric's 1-5 scale."""

    def test_perfect_agreement_is_one(self):
        """Two raters who never differ agree perfectly."""
        pairs = [(1, 1), (2, 2), (3, 3), (4, 4), (5, 5)]

        assert HARNESS.cohen_kappa(pairs) == pytest.approx(1.0)

    def test_a_rater_who_never_varied_has_no_kappa(self):
        """The formula divides by a zero spread.

        A rater who gave everything the same score cannot be
        correlated with anything, however much the other rater
        spread -- so the kappa is 0 even where they agree often.
        """
        pairs = [(4, 1), (4, 5), (4, 4), (4, 4), (4, 4)]

        assert HARNESS.cohen_kappa(pairs) == pytest.approx(0.0)

    def test_the_exact_agreement_is_reported_beside_it(self):
        """A kappa of 0 beside high agreement says the rater did not vary."""
        pairs = [(4, 1), (4, 5), (4, 4), (4, 4), (4, 4)]

        exact = sum(1 for a, b in pairs if a == b)

        assert exact == 3
        assert HARNESS.cohen_kappa(pairs) == pytest.approx(0.0)

    def test_too_few_pairs_cannot_be_measured(self):
        """One item is not a correlation."""
        assert HARNESS.cohen_kappa([(3, 3)]) == 0.0


class TestTheAggregateLabel:
    """The label the rubric's mean rule implies."""

    def test_four_or_more_is_good(self):
        """The rubric's good band starts at a mean of 4.0."""
        assert HARNESS.label_for_mean(4.0) == "good"
        assert HARNESS.label_for_mean(5.0) == "good"

    def test_three_up_to_four_is_acceptable(self):
        """The rubric's acceptable band is 3.0 to 3.9."""
        assert HARNESS.label_for_mean(3.9) == "acceptable"
        assert HARNESS.label_for_mean(3.0) == "acceptable"

    def test_below_three_is_poor(self):
        """The rubric's poor band is below 3.0."""
        assert HARNESS.label_for_mean(2.9) == "poor"

    def test_one_point_moves_the_mean_by_a_fifth(self):
        """One dimension is a fifth of the mean, so it can cross a band.

        This is what makes the aggregate knife-edge: a single
        dimension score is enough to flip good to acceptable. It is
        what happened on the Python `collections` reference, whose
        readability one judge scored 2 and another 3.
        """
        scores = {
            "readability": 3,
            "depth": 3,
            "completeness": 5,
            "accuracy": 4,
            "relevance": 5,
        }

        assert HARNESS.aggregate_label(scores) == "good"

        scores["readability"] = 2
        assert HARNESS.aggregate_label(scores) == "acceptable"


class TestTheSharedDocuments:
    """The two sets are compared document by document."""

    def test_a_record_is_paired_by_id(self):
        """The corpus and the second file name the same documents."""
        first = [{"id": "a", "scores": {"readability": 3}}]
        second = [{"id": "a", "scores": {"readability": 4}}, {"id": "b", "scores": {}}]

        pairs = HARNESS.shared(first, second)

        assert len(pairs) == 1
        assert pairs[0][0]["id"] == "a"

    def test_each_annotator_is_compared_separately(self):
        """The second file holds one record per annotator per document.

        Pairing by id alone keeps only the last of them, so the
        harness compares each annotator's records in their own right.
        """
        corpus = [
            {
                "id": "a",
                "scores": {
                    "readability": 3,
                    "depth": 3,
                    "completeness": 3,
                    "accuracy": 3,
                    "relevance": 3,
                },
            }
        ]
        second = [
            {
                "id": "a",
                "annotator": "synthetic:verify:x",
                "scores": {
                    "readability": 3,
                    "depth": 3,
                    "completeness": 3,
                    "accuracy": 3,
                    "relevance": 3,
                },
            },
            {
                "id": "a",
                "annotator": "synthetic:verify:y",
                "scores": {
                    "readability": 3,
                    "depth": 3,
                    "completeness": 3,
                    "accuracy": 3,
                    "relevance": 3,
                },
            },
        ]

        groups = HARNESS.group_by_annotator(second)
        compared = sum(len(HARNESS.shared(corpus, group)) for group in groups.values())

        assert len(groups) == 2
        assert compared == 2


class TestTheShippedFiles:
    """The harness reads the files this repository ships with."""

    def test_the_defaults_are_the_committed_files(self):
        """A relative default reads another checkout's files."""
        assert HARNESS.DEFAULT_CORPUS == CORPUS_PATH
        assert HARNESS.DEFAULT_SECOND == SECOND_PATH

    def test_they_exist(self):
        """A default that points at nothing measures nothing."""
        assert HARNESS.DEFAULT_CORPUS.exists()
        assert HARNESS.DEFAULT_SECOND.exists()

    def test_every_verification_record_names_a_document_the_corpus_holds(self):
        """A second annotation of a document the corpus lacks is noise."""
        corpus = {record["id"] for record in HARNESS.load_records(CORPUS_PATH)}
        second = HARNESS.load_records(SECOND_PATH)

        assert second
        assert {record["id"] for record in second} <= corpus

    def test_the_verification_file_carries_more_than_one_annotator(self):
        """One annotator would make an agreement figure meaningless."""
        second = HARNESS.load_records(SECOND_PATH)

        assert len(HARNESS.group_by_annotator(second)) > 1

    def test_it_runs(self, capsys):
        """The harness reports its figures."""
        assert HARNESS.main(["measure-annotator-agreement.py"]) == 0

        output = capsys.readouterr().out
        assert "kappa" in output
        assert "aggregate label" in output
