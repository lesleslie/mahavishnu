"""Tests for the technical precision metric.

The rubric's ACCURACY dimension asks whether a document's code is
valid, precise and current. Whether the *prose* is factually right is a
different question — it needs a fact-checking service or a human, not a
lexical scorer. This module measures the mechanical half: does the code
the document carries parse?

A code block that does not parse is unambiguously wrong. The reader
cannot run it, and a retrieval system that surfaces it hands the reader
something broken.
"""

from __future__ import annotations

import pytest

from mahavishnu.ingesters import code_precision
from mahavishnu.ingesters.quality_scorer import ContentQualityScorer, QualityMetric

VALID = """```python
def compute(key: str) -> str:
    return key.upper()
```"""

BROKEN = """```python
def compute(key: str)
    return key.upper()
```"""

UNTAGGED = """```
def compute(key: str)
    return key.upper()
```"""

PROSE = "This document has no code in it at all."


@pytest.mark.unit
class TestExtractCodeBlocks:
    """The extractor finds the fenced blocks that declare a language."""

    def test_a_tagged_block_is_extracted_with_its_language(self) -> None:
        blocks = code_precision.extract_code_blocks(VALID)

        assert len(blocks) == 1
        assert blocks[0].language == "python"
        assert "def compute" in blocks[0].source

    def test_an_untagged_block_is_not_extracted(self) -> None:
        """An untagged block cannot be parsed safely.

        A SQL sample read as Python reports a syntax error that is not
        there, so a block with no language is left alone rather than
        measured wrongly.
        """
        assert code_precision.extract_code_blocks(UNTAGGED) == []

    def test_prose_has_no_blocks(self) -> None:
        assert code_precision.extract_code_blocks(PROSE) == []

    def test_the_language_is_lowercased(self) -> None:
        blocks = code_precision.extract_code_blocks("```Python\nx = 1\n```")

        assert blocks[0].language == "python"

    def test_a_versioned_python_tag_is_recognised(self) -> None:
        """Python's own documentation tags its blocks ``python3``.

        A tag the extractor does not know is a block it cannot
        measure, and the language a document most often carries is
        the one most often tagged with a version.
        """
        blocks = code_precision.extract_code_blocks("```python3\nx = 1\n```")

        assert len(blocks) == 1
        assert blocks[0].language == "python3"
        assert code_precision.score_technical_precision("```python3\nx = 1\n```") == 1.0

    def test_a_broken_python3_block_is_measured_too(self) -> None:
        """The version tag does not make the block unmeasurable."""
        assert code_precision.score_technical_precision("```python3\ndef (:  #\n```") == 0.0

    def test_a_longer_fence_holds_a_body_that_contains_a_fence(self) -> None:
        """A block whose own text contains a fence needs a longer fence.

        CommonMark closes a fence with a run of backticks at least as
        long as the one that opened it, so a document that shows
        markdown inside a code block fences it with four backticks. The
        extractor has to read that, or it reads the rest of the block
        as prose and the block reads as unparsable when it is not.
        """
        blocks = code_precision.extract_code_blocks("````python\nx = ```\ny = 2\n````")

        assert len(blocks) == 1
        assert blocks[0].language == "python"
        assert "x = ```" in blocks[0].source
        assert "y = 2" in blocks[0].source

    def test_the_ordinary_fence_is_read_as_before(self) -> None:
        """The common case is unchanged by the closing rule."""
        blocks = code_precision.extract_code_blocks(VALID)

        assert len(blocks) == 1
        assert blocks[0].language == "python"
        assert "def compute" in blocks[0].source

    def test_a_three_backtick_run_does_not_close_a_four_backtick_fence(self) -> None:
        """Only a run at least as long closes the fence."""
        blocks = code_precision.extract_code_blocks("````python\nx = ```\nstill the body\n````")

        assert len(blocks) == 1
        assert "still the body" in blocks[0].source


@pytest.mark.unit
class TestScoreTechnicalPrecision:
    """The score is the share of the measurable code that parses."""

    def test_valid_code_scores_one(self) -> None:
        assert code_precision.score_technical_precision(VALID) == 1.0

    def test_code_that_does_not_parse_scores_zero(self) -> None:
        assert code_precision.score_technical_precision(BROKEN) == 0.0

    def test_the_score_is_the_share_that_parses(self) -> None:
        text = f"{VALID}\n\nsome prose between them\n\n{BROKEN}"

        assert code_precision.score_technical_precision(text) == 0.5

    def test_a_document_with_no_code_is_not_measurable(self) -> None:
        """Nothing to measure is not a score of zero.

        A prose document has no code to be imprecise about, and
        reporting zero would say the document is broken when it has no
        code in it at all.
        """
        assert code_precision.score_technical_precision(PROSE) is None

    def test_an_untagged_block_is_not_measured(self) -> None:
        assert code_precision.score_technical_precision(UNTAGGED) is None

    def test_a_language_with_no_parser_is_not_measured(self) -> None:
        """A language the scorer cannot parse is left alone."""
        text = """```rust
fn main() { let x: i32 = "not an integer"; }
```"""

        assert code_precision.score_technical_precision(text) is None

    def test_a_language_with_no_parser_is_skipped_not_counted(self) -> None:
        """An unmeasurable block does not drag the score down.

        A document with one good Python block and one Rust block the
        scorer cannot parse is measured on the Python block alone.
        """
        text = f"{VALID}\n\n```rust\nfn main() {{}}\n```"

        assert code_precision.score_technical_precision(text) == 1.0


@pytest.mark.unit
class TestTechnicalPrecisionInTheReport:
    """The metric reaches the report, where a gate reads it."""

    def test_the_report_carries_the_metric_when_it_is_measurable(self) -> None:
        report = ContentQualityScorer().score(VALID, content_id="doc-1")

        names = [metric.name for metric in report.metrics]
        assert QualityMetric.TECHNICAL_PRECISION.value in names

    def test_the_report_omits_the_metric_when_it_is_not_measurable(self) -> None:
        """A document with no code carries no technical precision score."""
        report = ContentQualityScorer().score(PROSE, content_id="doc-2")

        names = [metric.name for metric in report.metrics]
        assert QualityMetric.TECHNICAL_PRECISION.value not in names

    def test_the_metric_is_not_weighted_into_the_overall_score(self) -> None:
        """The overall score is the weighted mix of the other three.

        The weights are calibrated against the content-quality dataset,
        and the corpus has no code-labelled samples to calibrate this
        metric against, so it is reported and left out of the score.
        """
        report = ContentQualityScorer().score(VALID, content_id="doc-1")
        metrics = {metric.name: metric.score for metric in report.metrics}

        expected = (
            0.30 * metrics["readability"]
            + 0.40 * metrics["technical_depth"]
            + 0.30 * metrics["completeness"]
        )

        assert report.score == round(expected, 3)


@pytest.mark.unit
class TestTheParserSetIsTheRepos:
    """A document declares its own language, and the tag reaches the scorer.

    The set of tags the scorer will act on is this repo's: a page
    cannot widen it by naming something else, and it cannot make the
    scorer reach a module of its choosing.
    """

    def test_a_page_declared_tag_never_reaches_the_importer(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Only the repo's own tags are ever imported."""
        imported: list[str] = []

        def fake_import(name: str, *args: object, **kwargs: object) -> object:
            imported.append(name)
            raise ImportError(name)

        monkeypatch.setattr(code_precision.importlib, "import_module", fake_import)

        code_precision.score_technical_precision("```os\nx = 1\n```")
        code_precision.score_technical_precision("```pathlib\nx = 1\n```")

        assert imported == []


@pytest.mark.unit
class TestTheParserModuleMustSupplyALanguage:
    """A parser module that cannot name its language is not measured.

    The scorer reads the language pointer out of the module it imported.
    A module that does not supply one is not a parser this repo can use,
    and the failure has to be quiet for the same reason a missing
    dependency is quiet: an unmeasurable language is not a broken
    document.
    """

    def test_a_module_without_a_language_pointer_is_not_measured(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class _WithoutAPointer:
            """A module that is importable but names no language."""

        monkeypatch.setattr(
            code_precision.importlib,
            "import_module",
            lambda *args, **kwargs: _WithoutAPointer(),
        )

        assert code_precision.score_technical_precision("```python\nx = 1\n```") is None


@pytest.mark.unit
class TestAccuracyRemainsUnimplemented:
    """ACCURACY is still the truth half, and it is still empty."""

    def test_the_enum_member_still_exists(self) -> None:
        assert QualityMetric.ACCURACY.value == "accuracy"

    def test_nothing_reports_an_accuracy_score(self) -> None:
        """No metric is published under the accuracy name.

        Whether a claim is factually right needs a fact-checking
        service or a human judgement. Publishing a lexical score under
        that name would claim a truth the scorer cannot establish.
        """
        report = ContentQualityScorer().score(VALID, content_id="doc-1")

        names = [metric.name for metric in report.metrics]
        assert QualityMetric.ACCURACY.value not in names
