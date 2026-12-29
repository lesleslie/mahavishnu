"""Tests for scripts/eval-content-quality.py — the dataset evaluation harness.

The harness must measure the scorer the product ships. It used to score
relevance with a placeholder of its own that returned a constant, so the
harness's relevance column had nothing to do with the metric the
ingestion path reports — and the agreement figure at the end of a run
was computed over a dimension nothing measured.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

from mahavishnu.ingesters.quality_scorer import ContentQualityScorer

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = REPO_ROOT / "scripts" / "eval-content-quality.py"
CORPUS_PATH = REPO_ROOT / "data" / "ml" / "content-quality-samples.jsonl"

pytestmark = pytest.mark.unit


def _load_harness() -> ModuleType:
    """Load the hyphenated script by path.

    The script's filename carries a hyphen, so it cannot be imported as
    a module by name — it is loaded from its path instead.
    """
    spec = importlib.util.spec_from_file_location("eval_content_quality", SCRIPT_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


HARNESS = _load_harness()

#: A paragraph that asserts things about its nouns, so the relevance
#: metric has something to measure.
DENSE_TEXT = (
    "The cache provides a key for every rendered page. The lookup "
    "returns a stored entry when the map holds one. The eviction "
    "policy drops the oldest entry once the map exceeds its capacity "
    "limit. The route request carries an estimate of the task "
    "duration, and the selector uses that estimate to choose a pool."
)


def _sample(text: str = DENSE_TEXT) -> dict:
    """A sample record shaped like the corpus's own."""
    return {
        "id": "sample-1",
        "source": "https://example.com/post",
        "source_type": "webpage",
        "title": "Cache",
        "content": text,
        "content_length": len(text),
        "word_count": len(text.split()),
        "label": "good",
        "scores": {
            "readability": 4,
            "depth": 4,
            "completeness": 4,
            "accuracy": 4,
            "relevance": 4,
        },
        "annotator": "human",
        "annotated_at": "2026-12-01T00:00:00Z",
        "notes": "fixture",
    }


class TestTheHarnessRunsWithoutAPath:
    """The documented command carries no path.

    CORPUS_STATE.md and the dataset spec both name the harness
    without a path, and the measurement script beside it defaults to
    the corpus it ships with. A harness that refuses its own
    documented invocation is a harness nobody runs.
    """

    def test_the_default_is_the_committed_corpus(self):
        """With no path, the harness reads the corpus it ships with."""
        assert HARNESS.parse_args([]).jsonl_path == CORPUS_PATH

    def test_a_given_path_still_wins(self):
        """Any other dataset can still be evaluated."""
        args = HARNESS.parse_args(["/tmp/other.jsonl"])

        assert args.jsonl_path == Path("/tmp/other.jsonl")


class TestTheHarnessMeasuresTheShippedScorer:
    """The harness's numbers are the product's numbers."""

    def test_relevance_comes_from_the_scorer(self):
        """The relevance column carries the shipped metric's value."""
        scorer = ContentQualityScorer()

        scores = HARNESS.automated_scores(_sample(), scorer)

        report = scorer.score(DENSE_TEXT, content_id="sample-1")
        metrics = {m.name: m.score for m in report.metrics}
        assert scores["relevance"] == round(metrics["relevance"] * 5)

    def test_the_relevance_column_is_not_a_constant(self):
        """A placeholder returns the same value for every sample.

        This is what a stub looks like from the outside, so the
        assertion is on the value rather than on the plumbing.
        """
        scorer = ContentQualityScorer()

        scores = HARNESS.automated_scores(_sample(), scorer)

        assert scores["relevance"] != 3

    def test_the_measured_dimensions_come_from_the_scorer(self):
        """Readability, depth and completeness are the scorer's own values."""
        scorer = ContentQualityScorer()

        scores = HARNESS.automated_scores(_sample(), scorer)

        report = scorer.score(DENSE_TEXT, content_id="sample-1")
        metrics = {m.name: m.score for m in report.metrics}
        assert scores["readability"] == round(metrics["readability"] * 5)
        assert scores["depth"] == round(metrics["technical_depth"] * 5)
        assert scores["completeness"] == round(metrics["completeness"] * 5)


class TestAnUnmeasuredDimensionIsNotANumber:
    """Nothing produces accuracy, so the harness does not report one."""

    def test_accuracy_is_reported_as_unmeasured(self):
        """The dimension with no producer is blank."""
        scorer = ContentQualityScorer()

        scores = HARNESS.automated_scores(_sample(), scorer)

        assert scores["accuracy"] is None

    def test_the_aggregate_label_comes_from_the_measured_dimensions(self):
        """A constant must not drag every sample's mean down equally.

        Four dimensions averaging 4.0 is a `good` label; the constant
        the placeholder used to supply would have pulled the mean to
        3.8 and called it `acceptable`.
        """
        scores = {
            "readability": 4,
            "depth": 4,
            "completeness": 4,
            "relevance": 4,
            "accuracy": None,
        }

        assert HARNESS.predicted_label(scores) == "good"

    def test_a_poor_sample_is_still_poor(self):
        """The aggregate still separates the weak samples from the good ones."""
        scores = {
            "readability": 1,
            "depth": 1,
            "completeness": 1,
            "relevance": 1,
            "accuracy": None,
        }

        assert HARNESS.predicted_label(scores) == "poor"

    def test_no_dimension_is_scored_by_a_placeholder(self):
        """The placeholder scorers are gone once the real scorer ships.

        They returned a constant, which is the same defect as a metric
        that scores everything the same: it looks like a measurement
        and is not one.
        """
        assert not hasattr(HARNESS, "SCORE_FUNCS")
        assert not hasattr(HARNESS, "score_relevance")
        assert not hasattr(HARNESS, "score_accuracy")


class TestTheMeasuredThresholdsComeFromTheCorpus:
    """The four measured dimensions use thresholds derived from the corpus."""

    def test_the_measured_thresholds_are_the_corpus_derived_values(self):
        """The thresholds are the midpoints of the four-dimension bands."""
        assert HARNESS.MEASURED_LABEL_THRESHOLDS == {
            "good": 3.75,
            "acceptable": 2.625,
            "poor": 0.0,
        }

    def test_a_weighted_mean_of_3_75_or_more_is_good(self):
        """The weighted aggregate at or above 3.75 is good."""
        scores = {
            "readability": 4,
            "depth": 4,
            "completeness": 3,
            "relevance": 1,
            "accuracy": None,
        }

        # 0.42*4 + 0.39*4 + 0.19*3 = 3.81; relevance is not weighted.
        assert HARNESS.predicted_label(scores) == "good"

    def test_relevance_is_reported_but_not_weighted_in_the_aggregate(self):
        """Relevance does not move the predicted label, as in the scorer."""
        base = {
            "readability": 4,
            "depth": 3,
            "completeness": 3,
            "accuracy": None,
        }

        assert HARNESS.predicted_label(
            {**base, "relevance": 5}
        ) == HARNESS.predicted_label({**base, "relevance": 1})

    def test_the_harness_mirrors_the_scorers_overall_weights(self):
        """The harness weights equal the scorer's derived overall weights."""
        from mahavishnu.ingesters import quality_scorer

        assert HARNESS.OVERALL_WEIGHTS == {
            "readability": quality_scorer._OVERALL_READABILITY_WEIGHT,
            "depth": quality_scorer._OVERALL_DEPTH_WEIGHT,
            "completeness": quality_scorer._OVERALL_COMPLETENESS_WEIGHT,
        }

    def test_the_five_dimension_human_rule_still_starts_at_four(self):
        """The human five-dimension mean keeps its 4.0/3.0 thresholds."""
        assert HARNESS.label_for_mean(4.0) == "good"
        assert HARNESS.label_for_mean(3.9) == "acceptable"


class TestTheHarnessRunsAgainstTheRealCorpus:
    """The harness still does the job it is named for."""

    def test_it_loads_the_committed_corpus_and_scores_it(self, capsys):
        """The committed corpus loads, and every sample is scored."""
        samples = HARNESS.load_samples(CORPUS_PATH)

        assert samples
        HARNESS.run_automated_scoring(samples)

        output = capsys.readouterr().out
        assert "Automated Scoring" in output
        assert "Accuracy is not measured" in output


class TestTheDatasetChecks:
    """The checks the dataset spec names the harness for.

    The spec says the harness flags samples whose dimension scores
    disagree with their aggregate label, and samples whose scores say
    everything is fine without a note saying why. Neither check
    existed.
    """

    def test_a_sample_whose_dimensions_disagree_with_its_label_is_flagged(self):
        """The mean of the five human scores must map to the aggregate label."""
        sample = _sample()
        sample["label"] = "good"
        sample["scores"] = {
            "readability": 1,
            "depth": 1,
            "completeness": 1,
            "accuracy": 1,
            "relevance": 1,
        }

        assert HARNESS.flag_label_mismatches([sample]) == ["sample-1"]

    def test_a_consistent_sample_is_not_flagged(self):
        """A sample whose scores agree with its label passes."""
        assert HARNESS.flag_label_mismatches([_sample()]) == []

    def test_an_all_fives_sample_without_a_note_is_flagged(self):
        """Perfect scores need a reason."""
        sample = _sample()
        sample["scores"] = {
            "readability": 5,
            "depth": 5,
            "completeness": 5,
            "accuracy": 5,
            "relevance": 5,
        }
        sample["notes"] = "   "

        assert HARNESS.flag_missing_justification([sample]) == ["sample-1"]

    def test_an_all_fives_sample_with_a_note_is_not_flagged(self):
        """Perfect scores with a justification pass."""
        sample = _sample()
        sample["scores"] = {
            "readability": 5,
            "depth": 5,
            "completeness": 5,
            "accuracy": 5,
            "relevance": 5,
        }

        assert HARNESS.flag_missing_justification([sample]) == []

    def test_the_committed_corpus_passes_both_checks(self):
        """The corpus as it stands is consistent."""
        samples = HARNESS.load_samples(CORPUS_PATH)

        assert samples
        assert HARNESS.flag_label_mismatches(samples) == []
        assert HARNESS.flag_missing_justification(samples) == []


class TestTheAgreementIsSplitByAnnotatorKind:
    """The corpus holds labels from more than one kind of annotator.

    A human read and a machine-drafted label are not the same
    evidence, so an agreement figure that blends them is a figure
    about neither.
    """

    def test_a_named_annotator_is_split_at_the_colon(self):
        """``human:les`` and ``synthetic:claude`` name two kinds."""
        assert HARNESS.annotator_kind({"annotator": "human:les"}) == "human"

    def test_a_record_with_no_annotator_is_unattributed(self):
        """An unlabelled record belongs to no kind of annotator."""
        assert HARNESS.annotator_kind({}) == "unattributed"

    def test_each_kind_of_annotator_gets_its_own_agreement(self, capsys):
        """The report names the kind each figure belongs to."""
        samples = [
            {**_sample(), "id": "human-1", "annotator": "human:les"},
            {**_sample(), "id": "synthetic-1", "annotator": "synthetic:claude"},
        ]

        HARNESS.run_automated_scoring(samples)

        output = capsys.readouterr().out
        assert "human (n=1)" in output
        assert "synthetic (n=1)" in output

    def test_the_combined_figure_is_marked_as_mixed(self, capsys):
        """The figure over every label says what it mixes."""
        samples = [
            {**_sample(), "id": "human-1", "annotator": "human:les"},
            {**_sample(), "id": "synthetic-1", "annotator": "synthetic:claude"},
        ]

        HARNESS.run_automated_scoring(samples)

        output = capsys.readouterr().out
        assert "mixed" in output
