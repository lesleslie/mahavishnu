"""Tests for scripts/measure-quality-signals.py — the correlation harness.

The harness measures the shipped scorer against the labelled corpus and
reports the correlation per dimension. The corpus it reads by default
has to be this repository's, resolved from the script's own location:
a path that moves with the working directory reads another checkout's
corpus when the command is run from elsewhere, and the figures it
prints are then about a different dataset.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = REPO_ROOT / "scripts" / "measure-quality-signals.py"
CORPUS_PATH = REPO_ROOT / "data" / "ml" / "content-quality-samples.jsonl"

pytestmark = pytest.mark.unit


def _load_harness() -> ModuleType:
    """Load the hyphenated script by path.

    The script's filename carries a hyphen, so it cannot be imported as
    a module by name — it is loaded from its path instead.
    """
    spec = importlib.util.spec_from_file_location(
        "measure_quality_signals", SCRIPT_PATH
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


HARNESS = _load_harness()


class TestTheDefaultCorpus:
    """The corpus the harness measures against when it is given none."""

    def test_it_is_this_repositorys_corpus(self):
        """The corpus the repo ships with is the corpus it measures."""
        assert HARNESS.DEFAULT_CORPUS == CORPUS_PATH

    def test_it_is_resolved_from_the_script_not_the_working_directory(self):
        """A relative default reads whatever checkout the caller is in."""
        assert HARNESS.DEFAULT_CORPUS.is_absolute()
        assert HARNESS.REPO_ROOT == REPO_ROOT

    def test_it_exists(self):
        """A default that points at nothing measures nothing."""
        assert HARNESS.DEFAULT_CORPUS.exists()


#: A paragraph that asserts things about its nouns, so the metrics the
#: harness measures have something to measure.
DENSE_TEXT = (
    "The cache provides a key for every rendered page. The lookup "
    "returns a stored entry when the map holds one. The eviction "
    "policy drops the oldest entry once the map exceeds its capacity "
    "limit. The route request carries an estimate of the task "
    "duration, and the selector uses that estimate to choose a pool."
)


def _labelled(annotator: str, scores: dict[str, int]) -> dict:
    """A labelled sample shaped like the corpus's own."""
    return {
        "id": f"sample-{annotator}",
        "annotator": annotator,
        "content": DENSE_TEXT,
        "scores": scores,
    }


class TestTheAnnotatorKind:
    """The corpus holds labels from more than one kind of annotator.

    A correlation measured across two kinds is a number about neither,
    so the annotator behind a label has to be readable from the label
    itself.
    """

    def test_a_named_annotator_is_split_at_the_colon(self):
        """``human:les`` and ``synthetic:claude`` name two kinds."""
        assert HARNESS.annotator_kind({"annotator": "human:les"}) == "human"

    def test_a_bare_annotator_is_its_own_kind(self):
        """``human`` names a kind with nobody behind it."""
        assert HARNESS.annotator_kind({"annotator": "synthetic"}) == "synthetic"

    def test_a_record_with_no_annotator_is_unattributed(self):
        """An unlabelled record belongs to no kind of annotator."""
        assert HARNESS.annotator_kind({}) == "unattributed"


class TestTheCorrelationIsMeasuredPerKind:
    """A figure that blends two kinds of annotator is a figure about neither."""

    def test_samples_are_grouped_by_the_kind_of_annotator(self):
        """Two kinds in the corpus means two groups."""
        samples = [
            _labelled("human:les", {"readability": 5}),
            _labelled("synthetic:claude", {"readability": 2}),
            _labelled("human:les", {"readability": 4}),
        ]

        groups = HARNESS.group_by_annotator_kind(samples)

        assert set(groups) == {"human", "synthetic"}
        assert len(groups["human"]) == 2
        assert len(groups["synthetic"]) == 1

    def test_the_human_figure_uses_only_the_human_samples(self):
        """The human correlation is not moved by the synthetic labels."""
        samples = [
            _labelled("human:les", {"readability": 5}),
            _labelled("human:les", {"readability": 3}),
            _labelled("synthetic:claude", {"readability": 1}),
        ]

        groups = HARNESS.group_by_annotator_kind(samples)
        auto, human = HARNESS.collect_series(groups["human"])

        assert len(human["readability"]) == 2
        assert len(auto["readability"]) == 2


class TestAMissingLabelIsNotAZero:
    """A dimension nobody labelled is unmeasured, not badly measured."""

    def test_an_unlabelled_dimension_is_left_out_of_the_series(self):
        """Scoring it zero would drag the correlation down for nothing."""
        samples = [_labelled("human:les", {"readability": 5})]

        _auto, human = HARNESS.collect_series(samples)

        assert human["readability"] == [5.0]
        assert human["depth"] == []

    def test_the_two_series_stay_paired(self):
        """Pearson pairs its inputs, so they must be the same length."""
        samples = [_labelled("human:les", {"readability": 5})]

        auto, human = HARNESS.collect_series(samples)

        for dimension in HARNESS.DIMENSIONS:
            assert len(auto[dimension]) == len(human[dimension])

    def test_the_corpus_carries_no_unlabelled_sample(self):
        """Every sample in the shipped corpus has all five dimensions."""
        samples = HARNESS.load_samples(CORPUS_PATH)[0]

        assert samples
        assert all(
            sample.get("scores", {}).get(dimension) is not None
            for sample in samples
            for dimension in HARNESS.DIMENSIONS
        )


class TestRawCorrelation:
    """The harness reports raw 0.0-1.0 correlations alongside buckets.

    Rounding to the rubric's 1-5 scale discards ordering, so a raw
    correlation is the figure an exit criterion on the metric itself
    needs.
    """

    def test_raw_scores_keep_fractional_values(self):
        """A raw score is not rounded before the correlation sees it."""
        samples = [_labelled("human:les", {"depth": 2})]

        raw = HARNESS.score_raw_samples(samples)

        assert set(raw["sample-human:les"]) == set(HARNESS.DIMENSIONS)
        assert all(0.0 <= value <= 1.0 for value in raw["sample-human:les"].values())

    def test_bucket_scores_converts_raw_values_to_the_rubric(self):
        """The existing bucketed report still rounds the same way."""
        bucketed = HARNESS.bucket_scores({"s": {"depth": 0.31}})

        assert bucketed == {"s": {"depth": HARNESS.to_five(0.31)}}

    def test_raw_correlation_uses_fractional_values_per_kind(self):
        """Each annotator kind keeps its own raw ordering and correlation."""
        samples = [
            {
                "id": "h1",
                "annotator": "human:les",
                "scores": {"depth": 1},
            },
            {
                "id": "h2",
                "annotator": "human:les",
                "scores": {"depth": 3},
            },
            {
                "id": "s1",
                "annotator": "synthetic:claude",
                "scores": {"depth": 5},
            },
        ]
        raw_scores = {
            "h1": {"depth": 0.10},
            "h2": {"depth": 0.30},
            "s1": {"depth": 0.90},
        }
        groups = HARNESS.group_by_annotator_kind(samples)

        human_auto, human_labels = HARNESS.collect_series(groups["human"], raw_scores)

        assert human_auto["depth"] == [0.10, 0.30]
        assert HARNESS.pearson(human_auto["depth"], human_labels["depth"]) == (
            pytest.approx(1.0)
        )

    def test_the_corpus_raw_series_keeps_fractional_depth_scores(self):
        """The shipped corpus has raw scores beyond 1-5 bucket boundaries."""
        samples = HARNESS.load_samples(CORPUS_PATH)[0]
        raw_scores = HARNESS.score_raw_samples(samples)
        groups = HARNESS.group_by_annotator_kind(samples)

        for kind in ("human", "synthetic"):
            raw_auto, raw_labels = HARNESS.collect_series(groups[kind], raw_scores)
            assert len(raw_auto["depth"]) == len(groups[kind])
            assert len(raw_labels["depth"]) == len(groups[kind])
            assert any(value % 0.2 for value in raw_auto["depth"])


class TestTheCommittedCorpusNamesItsAnnotators:
    """The corpus holds labels from more than one kind of annotator."""

    def test_every_sample_names_its_annotator(self):
        """An unnamed annotator belongs to no column of the report."""
        samples = HARNESS.load_samples(CORPUS_PATH)[0]

        assert samples
        assert all(sample.get("annotator") for sample in samples)

    def test_the_corpus_holds_more_than_one_kind(self):
        """One kind would mean the split has nothing to split."""
        samples = HARNESS.load_samples(CORPUS_PATH)[0]

        kinds = {HARNESS.annotator_kind(sample) for sample in samples}

        assert len(kinds) > 1

    def test_the_human_samples_are_kept_separate(self):
        """A machine-drafted label is never filed as a human one."""
        samples = HARNESS.load_samples(CORPUS_PATH)[0]

        for sample in samples:
            kind = HARNESS.annotator_kind(sample)
            raw = str(sample.get("annotator", ""))
            if kind == "human":
                assert raw.startswith("human")
            else:
                assert not raw.startswith("human")
