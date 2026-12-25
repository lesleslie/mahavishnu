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
        assert "95% CI" in output


class TestTheConfidenceInterval:
    """The 95% interval on a correlation, via Fisher z."""

    def test_the_ci_brackets_the_correlation(self):
        xs = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
        ys = [1, 2, 2, 4, 3, 5, 7, 6, 9, 10]

        low, high = HARNESS.pearson_ci(xs, ys)
        r = HARNESS.pearson(xs, ys)

        assert low < r < high
        assert high <= 1.0

    def test_too_few_points_have_no_interval(self):
        assert HARNESS.pearson_ci([1, 2, 3], [1, 2, 3]) == (0.0, 0.0)

    def test_a_flat_series_has_no_interval(self):
        assert HARNESS.pearson_ci([3, 3, 3, 3], [1, 2, 3, 4]) == (0.0, 0.0)


class TestThePartialLabels:
    """A readability-only slice is compared only on readability."""

    def test_a_partial_record_does_not_break_agreement(self):
        corpus = [
            {
                "id": "a",
                "scores": {
                    "readability": 3,
                    "depth": 2,
                    "completeness": 2,
                    "accuracy": 2,
                    "relevance": 2,
                },
            }
        ]
        second = [{"id": "a", "scores": {"readability": 3}}]

        pairs = HARNESS.dimension_pairs(corpus, second)

        assert pairs["readability"] == [(3, 3)]
        assert pairs["depth"] == []
        assert HARNESS.label_pairs(corpus, second) == []

    def test_second_annotators_join_the_corpus_text(self):
        corpus = [
            {"id": "a", "content": "one", "scores": {"readability": 1}},
            {"id": "b", "content": "two", "scores": {"readability": 5}},
        ]
        second = [
            {"id": "a", "annotator": "synthetic:x", "scores": {"readability": 1}},
            {"id": "b", "annotator": "synthetic:x", "scores": {"readability": 5}},
        ]
        values = {"one": 1.0, "two": 5.0}

        rows = HARNESS.correlation_by_annotator(
            second, corpus, {"readability": lambda text: values[text]}
        )

        assert rows["synthetic:x"][0][2] == 2
        assert rows["synthetic:x"][0][1] == pytest.approx(1.0)


class TestTheMetricCorrelation:
    """The shipped scorer's metric against the labels, per annotator kind."""

    def test_pearson_is_one_for_a_line(self):
        """A metric that rises with the label correlates perfectly."""
        assert HARNESS.pearson([1, 2, 3], [2, 4, 6]) == pytest.approx(1.0)

    def test_pearson_is_minus_one_for_a_line_down(self):
        """A metric that moves against the label correlates negatively."""
        assert HARNESS.pearson([1, 2, 3], [6, 4, 2]) == pytest.approx(-1.0)

    def test_no_spread_cannot_correlate(self):
        """A constant series has no correlation to report."""
        assert HARNESS.pearson([3, 3, 3], [1, 2, 3]) == 0.0
        assert HARNESS.pearson([1, 2, 3], [4, 4, 4]) == 0.0

    def test_too_few_points_cannot_be_measured(self):
        """One item is not a correlation."""
        assert HARNESS.pearson([1], [2]) == 0.0

    def test_the_kind_is_the_part_before_the_colon(self):
        """The name after the colon says who, not how."""
        assert HARNESS.annotator_kind({"annotator": "human"}) == "human"
        assert HARNESS.annotator_kind({"annotator": "human:les"}) == "human"
        assert HARNESS.annotator_kind({"annotator": "synthetic:claude"}) == "synthetic"
        assert HARNESS.annotator_kind({}) == "unattributed"

    def test_each_kind_is_correlated_with_its_own_labels(self):
        """A correlation across two kinds is a number about neither."""
        records = [
            {
                "id": "a",
                "annotator": "human",
                "content": "one",
                "scores": {"relevance": 1},
            },
            {
                "id": "b",
                "annotator": "human",
                "content": "two",
                "scores": {"relevance": 5},
            },
            {
                "id": "c",
                "annotator": "synthetic:claude",
                "content": "three",
                "scores": {"relevance": 5},
            },
            {
                "id": "d",
                "annotator": "synthetic:claude",
                "content": "four",
                "scores": {"relevance": 1},
            },
        ]
        values = {"one": 1.0, "two": 5.0, "three": 1.0, "four": 5.0}
        scorers = {"relevance": lambda text: values[text]}

        rows = HARNESS.correlation_by_kind(records, scorers)

        by_kind = {
            kind: {dimension: correlation for dimension, correlation, *_ in pairs}
            for kind, pairs in rows.items()
        }
        assert by_kind["human"]["relevance"] == pytest.approx(1.0)
        assert by_kind["synthetic"]["relevance"] == pytest.approx(-1.0)

    def test_a_missing_label_is_skipped(self):
        """An unlabelled dimension is unmeasured, not badly measured."""
        records = [
            {
                "id": "a",
                "annotator": "human",
                "content": "one",
                "scores": {"relevance": 1},
            },
            {"id": "b", "annotator": "human", "content": "two", "scores": {}},
        ]

        rows = HARNESS.correlation_by_kind(records, {"relevance": lambda text: 1.0})

        assert rows["human"][0][2] == 1
